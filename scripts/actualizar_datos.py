#!/usr/bin/env python3
"""
Baja las métricas de Meta Ads y Google Ads de cada cliente de clientes.json
y escribe site/data/<slug>.json, que es lo que lee el dashboard.

Credenciales por variables de entorno (en GitHub van como Secrets):
  META_ACCESS_TOKEN               token de usuario del sistema (no caduca)
  GOOGLE_ADS_DEVELOPER_TOKEN
  GOOGLE_ADS_CLIENT_ID
  GOOGLE_ADS_CLIENT_SECRET
  GOOGLE_ADS_REFRESH_TOKEN
  GOOGLE_ADS_LOGIN_CUSTOMER_ID    ID del MCC desde el que accedes (sin guiones)
Opcionales:
  META_API_VERSION     (por defecto v24.0)
  GOOGLE_ADS_API_VERSION (por defecto v26)
  DIAS_HISTORIAL       (por defecto 95: cubre "mes pasado" contra el anterior)
  URL_SITIO            URL pública del dashboard; si una plataforma falla se reutilizan sus últimos datos

Uso:
  python scripts/actualizar_datos.py                # todos los clientes
  python scripts/actualizar_datos.py --solo basko   # un cliente
"""
import argparse
import datetime as dt
import json
import os
import re
import sys
import time
from pathlib import Path

import requests

RAIZ = Path(__file__).resolve().parent.parent
SALIDA = RAIZ / "site" / "data"

META_VER = os.environ.get("META_API_VERSION", "v24.0")
GADS_VER = os.environ.get("GOOGLE_ADS_API_VERSION", "v26")
DIAS = int(os.environ.get("DIAS_HISTORIAL", "95"))

# Qué cuenta como "resultado" en Meta según el objetivo del cliente.
# "lead" ya agrupa formularios instantáneos y leads del píxel; no se suman otras para no duplicar.
META_ACCIONES = {
    "leads": ["lead"],
    "ventas": ["purchase"],
    "mensajes": ["onsite_conversion.messaging_conversation_started_7d"],
    "registros": ["complete_registration"],
}
ETIQUETAS = {
    "leads": ("Leads", "lead"),
    "ventas": ("Ventas", "venta"),
    "mensajes": ("Conversaciones", "conversación"),
    "registros": ("Registros", "registro"),
}


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def env(nombre):
    """Lee una credencial quitando espacios y saltos invisibles que se cuelan al copiar y pegar."""
    return os.environ[nombre].strip().strip("\u2028\u2029\ufeff\u200b").strip()


def ocultar(texto):
    """Nunca deja credenciales en los logs (Meta repite el token en algunos errores)."""
    for k in ("META_ACCESS_TOKEN", "GOOGLE_ADS_REFRESH_TOKEN", "GOOGLE_ADS_CLIENT_SECRET", "GOOGLE_ADS_DEVELOPER_TOKEN"):
        v = os.environ.get(k, "").strip()
        if len(v) > 8:
            texto = texto.replace(v.strip("\u2028\u2029\ufeff\u200b"), "***")
    return re.sub(r"EAA[A-Za-z0-9]{20,}", "***", texto)


def http(method, url, reintentos=2, **kw):
    for i in range(reintentos):
        r = requests.request(method, url, timeout=90, **kw)
        transitorio = r.status_code in (429, 500, 502, 503) or (
            r.status_code == 400 and '"code":2,' in r.text or '"code":1,' in r.text or '"code":17,' in r.text)
        if transitorio and i < reintentos - 1:
            time.sleep(5)
            continue
        if r.status_code >= 400:
            raise RuntimeError(f"{r.status_code} {url.split('?')[0]}: {ocultar(r.text[:400])}")
        return r.json()


# ------------------------------------------------------- tipo de cambio
_tasas = {}


def tasa(de, a):
    """Tipo de cambio del día (open.er-api.com, sin llave). None si no se pudo obtener."""
    if de == a:
        return 1.0
    if de not in _tasas:
        try:
            r = requests.get(f"https://open.er-api.com/v6/latest/{de}", timeout=30).json()
            _tasas[de] = r.get("rates", {}) if r.get("result") == "success" else {}
        except (requests.RequestException, ValueError):
            _tasas[de] = {}
    return _tasas[de].get(a)


# ---------------------------------------------------------------- Meta Ads
def meta_get_todo(url, params):
    """GET con paginación de la Graph API."""
    datos, params = [], dict(params)
    while url:
        res = http("GET", url, params=params)
        datos += res.get("data", [])
        url = res.get("paging", {}).get("next")
        params = None  # la URL "next" ya trae todo
    return datos


def suma_acciones(lista, tipos):
    return sum(num(a.get("value")) for a in (lista or []) if a.get("action_type") in tipos)


def meta(cliente, desde, hasta, ads_desde):
    token = env("META_ACCESS_TOKEN")
    cuenta = cliente["meta_account_id"]
    if not cuenta.startswith("act_"):
        cuenta = "act_" + cuenta
    base = f"https://graph.facebook.com/{META_VER}"
    tipos = cliente.get("meta_acciones") or META_ACCIONES[cliente.get("resultado", "leads")]
    tipos_valor = cliente.get("meta_acciones_valor") or ["purchase"]
    campos = "campaign_id,campaign_name,spend,impressions,inline_link_clicks,actions,action_values"

    # Por tramos de 14 días; si Meta no aguanta un tramo (cuentas grandes), se parte en dos
    def tramo(ini, fin):
        try:
            return meta_get_todo(f"{base}/{cuenta}/insights", {
                "access_token": token, "level": "campaign", "time_increment": 1,
                "time_range": json.dumps({"since": ini.isoformat(), "until": fin.isoformat()}),
                "fields": campos, "limit": 200,
            })
        except RuntimeError:
            if fin <= ini:
                raise
            medio = ini + (fin - ini) // 2
            return tramo(ini, medio) + tramo(medio + dt.timedelta(days=1), fin)

    filas_api, ini = [], dt.date.fromisoformat(desde)
    fin_total = dt.date.fromisoformat(hasta)
    while ini <= fin_total:
        fin = min(ini + dt.timedelta(days=13), fin_total)
        filas_api += tramo(ini, fin)
        ini = fin + dt.timedelta(days=1)
    moneda = http("GET", f"{base}/{cuenta}", params={"access_token": token, "fields": "currency"}).get("currency")
    estados = {c["id"]: c.get("effective_status", "") for c in meta_get_todo(
        f"{base}/{cuenta}/campaigns",
        {"access_token": token, "fields": "id,effective_status", "limit": 500})}

    filas, campanas = [], {}
    for f in filas_api:
        k = "m:" + f["campaign_id"]
        campanas[k] = {"n": f.get("campaign_name", ""), "e": estado_meta(estados.get(f["campaign_id"], ""))}
        filas.append({
            "d": f["date_start"], "p": "m", "k": k,
            "s": round(num(f.get("spend")), 2),
            "i": int(num(f.get("impressions"))),
            "c": int(num(f.get("inline_link_clicks"))),
            "r": round(suma_acciones(f.get("actions"), tipos), 2),
            "v": round(suma_acciones(f.get("action_values"), tipos_valor), 2),
        })

    # Anuncios: agregados del periodo reciente, con miniatura del creativo
    ads_api = meta_get_todo(f"{base}/{cuenta}/insights", {
        "access_token": token, "level": "ad",
        "time_range": json.dumps({"since": ads_desde, "until": hasta}),
        "fields": "ad_id,ad_name,campaign_name,spend,impressions,inline_link_clicks,actions,action_values",
        "limit": 500,
    })
    ads_api.sort(key=lambda a: num(a.get("spend")), reverse=True)
    ads_api = ads_api[:24]
    miniaturas = {}
    if ads_api:
        try:
            res = meta_get_todo(f"{base}/{cuenta}/ads", {
                "access_token": token, "limit": 50,
                "fields": "id,creative{thumbnail_url,image_url,title,body}",
                "filtering": json.dumps([{"field": "id", "operator": "IN",
                                          "value": [a["ad_id"] for a in ads_api]}]),
            })
            for info in res:
                cr = info.get("creative", {})
                miniaturas[info["id"]] = (cr.get("image_url") or cr.get("thumbnail_url"), cr.get("title") or cr.get("body"))
        except RuntimeError as e:  # sin miniaturas el dashboard sigue funcionando
            log(f"  aviso: no se pudieron leer las miniaturas ({ocultar(str(e))[:160]})")
    ads = []
    for a in ads_api:
        img, texto = miniaturas.get(a["ad_id"], (None, None))
        ads.append({
            "p": "m", "n": a.get("ad_name", ""), "cp": a.get("campaign_name", ""),
            "t": (texto or "")[:140], "img": img,
            "s": round(num(a.get("spend")), 2), "i": int(num(a.get("impressions"))),
            "c": int(num(a.get("inline_link_clicks"))),
            "r": round(suma_acciones(a.get("actions"), tipos), 2),
            "v": round(suma_acciones(a.get("action_values"), tipos_valor), 2),
        })
    return filas, campanas, ads, moneda


def estado_meta(s):
    s = (s or "").upper()
    if s == "ACTIVE":
        return "activa"
    if s in ("PAUSED", "CAMPAIGN_PAUSED", "ADSET_PAUSED"):
        return "pausada"
    if s in ("DELETED", "ARCHIVED"):
        return "archivada"
    return "otra"


# -------------------------------------------------------------- Google Ads
_token_cache = {}


def gads_token():
    if "t" not in _token_cache:
        res = http("POST", "https://oauth2.googleapis.com/token", data={
            "client_id": env("GOOGLE_ADS_CLIENT_ID"),
            "client_secret": env("GOOGLE_ADS_CLIENT_SECRET"),
            "refresh_token": env("GOOGLE_ADS_REFRESH_TOKEN"),
            "grant_type": "refresh_token",
        })
        _token_cache["t"] = res["access_token"]
    return _token_cache["t"]


def gaql(cid, query):
    headers = {
        "Authorization": "Bearer " + gads_token(),
        "developer-token": env("GOOGLE_ADS_DEVELOPER_TOKEN"),
    }
    login = os.environ.get("GOOGLE_ADS_LOGIN_CUSTOMER_ID", "").replace("-", "")
    if login:
        headers["login-customer-id"] = login
    url = f"https://googleads.googleapis.com/{GADS_VER}/customers/{cid}/googleAds:searchStream"
    lotes = http("POST", url, headers=headers, json={"query": query})
    return [fila for lote in lotes for fila in lote.get("results", [])]


def google(cliente, desde, hasta, ads_desde):
    cid = str(cliente["google_customer_id"]).replace("-", "")
    filas_api = gaql(cid, f"""
        SELECT segments.date, campaign.id, campaign.name, campaign.status,
               metrics.cost_micros, metrics.impressions, metrics.clicks,
               metrics.conversions, metrics.conversions_value
        FROM campaign
        WHERE segments.date BETWEEN '{desde}' AND '{hasta}' AND metrics.impressions > 0""")
    filas, campanas = [], {}
    for f in filas_api:
        c, m = f["campaign"], f.get("metrics", {})
        k = "g:" + str(c["id"])
        campanas[k] = {"n": c.get("name", ""), "e": estado_google(c.get("status"))}
        filas.append({
            "d": f["segments"]["date"], "p": "g", "k": k,
            "s": round(num(m.get("costMicros")) / 1e6, 2),
            "i": int(num(m.get("impressions"))),
            "c": int(num(m.get("clicks"))),
            "r": round(num(m.get("conversions")), 2),
            "v": round(num(m.get("conversionsValue")), 2),
        })

    ads_api = gaql(cid, f"""
        SELECT ad_group_ad.ad.id, ad_group_ad.ad.name, ad_group_ad.ad.type,
               ad_group_ad.ad.responsive_search_ad.headlines, campaign.name,
               metrics.cost_micros, metrics.impressions, metrics.clicks,
               metrics.conversions, metrics.conversions_value
        FROM ad_group_ad
        WHERE segments.date BETWEEN '{ads_desde}' AND '{hasta}' AND metrics.impressions > 0""")
    agg = {}
    for f in ads_api:
        ad, m = f["adGroupAd"]["ad"], f.get("metrics", {})
        titulares = [h.get("text", "") for h in ad.get("responsiveSearchAd", {}).get("headlines", [])]
        a = agg.setdefault(ad["id"], {
            "p": "g", "n": ad.get("name") or (titulares[0] if titulares else "Anuncio " + str(ad["id"])),
            "cp": f["campaign"].get("name", ""), "t": " | ".join(titulares[:3])[:140], "img": None,
            "s": 0, "i": 0, "c": 0, "r": 0, "v": 0})
        a["s"] += num(m.get("costMicros")) / 1e6
        a["i"] += int(num(m.get("impressions")))
        a["c"] += int(num(m.get("clicks")))
        a["r"] += num(m.get("conversions"))
        a["v"] += num(m.get("conversionsValue"))
    ads = sorted(agg.values(), key=lambda a: a["s"], reverse=True)[:24]
    for a in ads:
        for x in ("s", "r", "v"):
            a[x] = round(a[x], 2)
    cur = gaql(cid, "SELECT customer.currency_code FROM customer")
    moneda = cur[0]["customer"]["currencyCode"] if cur else None
    return filas, campanas, ads, moneda


def estado_google(s):
    return {"ENABLED": "activa", "PAUSED": "pausada", "REMOVED": "archivada"}.get(s or "", "otra")


# -------------------------------------------------------------------- main
def procesar(cliente, hoy):
    desde = (hoy - dt.timedelta(days=DIAS)).isoformat()
    hasta = hoy.isoformat()
    ads_desde = (hoy - dt.timedelta(days=29)).isoformat()
    filas, campanas, ads, avisos, fallidas, conversiones = [], {}, [], [], [], []

    for nombre, fuente, clave in (("Meta Ads", meta, "meta_account_id"),
                                  ("Google Ads", google, "google_customer_id")):
        if not cliente.get(clave):
            continue
        try:
            f, c, a, moneda = fuente(cliente, desde, hasta, ads_desde)
            destino_mon = cliente.get("moneda", "USD")
            if moneda and moneda != destino_mon:
                t = tasa(moneda, destino_mon)
                if t is None:
                    raise RuntimeError(f"sin tipo de cambio {moneda}→{destino_mon}")
                for x in f + a:
                    x["s"] = round(x["s"] * t, 2)
                    x["v"] = round(x["v"] * t, 2)
                conversiones.append({"p": "m" if clave == "meta_account_id" else "g", "de": moneda,
                                     "a": destino_mon, "tasa": round(t, 6)})
                log(f"  {nombre}: convertido de {moneda} a {destino_mon} (tasa {t:.4f})")
            filas += f
            campanas.update(c)
            ads += a
            log(f"  {nombre}: {len(f)} filas, {len(a)} anuncios")
        except Exception as e:  # un fallo de una plataforma no tumba la otra
            log(f"  ERROR {nombre}: {ocultar(str(e))}")
            avisos.append(f"Los datos de {nombre} no se pudieron actualizar en la última sincronización.")
            fallidas.append("m" if clave == "meta_account_id" else "g")

    etiqueta, singular = ETIQUETAS.get(cliente.get("resultado", "leads"), ETIQUETAS["leads"])
    return {
        "version": 1,
        "generado": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "cliente": {
            "nombre": cliente["nombre"],
            "moneda": cliente.get("moneda", "USD"),
            "logo": cliente.get("logo"),
            "locale": cliente.get("locale"),
            "resultado": etiqueta,
            "resultado_singular": singular,
            "muestra_roas": cliente.get("resultado") == "ventas",
            "plataformas": [p for p, k in (("m", "meta_account_id"), ("g", "google_customer_id")) if cliente.get(k)],
        },
        "filas": sorted(filas, key=lambda f: (f["d"], f["p"], f["k"])),
        "campanas": campanas,
        "anuncios": ads,
        "avisos": avisos,
        "conversiones": conversiones,
        "_fallidas": fallidas,
    }


def conservar_anteriores(datos, destino):
    """Si una plataforma falló, mantiene sus últimos datos buenos en vez de mostrarla vacía."""
    fallidas = datos.pop("_fallidas")
    if not fallidas:
        return
    viejo = None
    try:
        if destino.exists():
            viejo = json.loads(destino.read_text(encoding="utf-8"))
        elif os.environ.get("URL_SITIO"):  # en GitHub Actions: se toma la versión publicada
            r = requests.get(os.environ["URL_SITIO"].rstrip("/") + "/data/" + destino.name, timeout=30)
            viejo = r.json() if r.ok else None
    except (ValueError, requests.RequestException):
        viejo = None
    if not viejo:
        return
    for p in fallidas:
        datos["filas"] += [f for f in viejo.get("filas", []) if f["p"] == p]
        datos["anuncios"] += [a for a in viejo.get("anuncios", []) if a["p"] == p]
        datos["campanas"].update({k: v for k, v in viejo.get("campanas", {}).items() if k.startswith(p + ":")})
    datos["filas"].sort(key=lambda f: (f["d"], f["p"], f["k"]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--solo", help="slug de un cliente")
    ap.add_argument("--clientes", default=str(RAIZ / "clientes.json"))
    args = ap.parse_args()

    clientes = json.loads(Path(args.clientes).read_text(encoding="utf-8"))
    if args.solo:
        clientes = [c for c in clientes if c["slug"] == args.solo]
    SALIDA.mkdir(parents=True, exist_ok=True)
    hoy = dt.date.today()
    fallos = 0
    for c in clientes:
        log(f"→ {c['nombre']} ({c['slug']})")
        datos = procesar(c, hoy)
        destino = SALIDA / f"{c['slug']}.json"
        conservar_anteriores(datos, destino)
        destino.write_text(json.dumps(datos, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        fallos += bool(datos["avisos"])
    log(f"Listo. Clientes con avisos: {fallos}")


if __name__ == "__main__":
    main()
