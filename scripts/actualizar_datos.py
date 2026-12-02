#!/usr/bin/env python3
"""
Baja las métricas de Meta Ads, Google Ads y GA4 de cada cliente de clientes.json
y escribe site/data/<slug>.json, que es lo que lee el dashboard.

Credenciales por variables de entorno (en GitHub van como Secrets):
  META_ACCESS_TOKEN               token de usuario del sistema (no caduca)
  GOOGLE_ADS_DEVELOPER_TOKEN
  GOOGLE_ADS_CLIENT_ID            (también se usa para GA4)
  GOOGLE_ADS_CLIENT_SECRET
  GOOGLE_ADS_REFRESH_TOKEN        autorizado con permisos de Google Ads y Analytics
  GOOGLE_ADS_LOGIN_CUSTOMER_ID    ID del MCC desde el que accedes (sin guiones)
Opcionales:
  META_API_VERSION       (por defecto v24.0)
  GOOGLE_ADS_API_VERSION (por defecto v26)
  DIAS_HISTORIAL         (por defecto 430: 13 meses + margen para comparar con el año anterior)
  URL_SITIO              URL pública del dashboard: se reutilizan los datos ya publicados y solo
                         se vuelven a bajar los últimos días (y una plataforma que falle conserva lo anterior)

Uso:
  python scripts/actualizar_datos.py                # todos los clientes
  python scripts/actualizar_datos.py --solo basko   # un cliente
  python scripts/actualizar_datos.py --completo     # ignora lo ya publicado y baja todo el historial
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
DIAS = int(os.environ.get("DIAS_HISTORIAL", "430"))
REFRESCO = 35          # días que se vuelven a bajar siempre (las plataformas ajustan atribución)
DIAS_PRODUCTOS = 90    # historial de productos de GA4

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
# Embudo del píxel de Meta y métricas de video (se guardan solo si son > 0)
META_EMBUDO = {"lp": ["landing_page_view"], "atc": ["add_to_cart"], "ic": ["initiate_checkout"]}
META_VIDEO = {"vp": "video_play_actions", "q25": "video_p25_watched_actions", "q50": "video_p50_watched_actions",
              "q75": "video_p75_watched_actions", "q100": "video_p100_watched_actions",
              "tp": "video_thruplay_watched_actions"}


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def env(nombre):
    """Lee una credencial quitando espacios y saltos invisibles que se cuelan al copiar y pegar."""
    return os.environ[nombre].strip().strip("  ﻿​").strip()


def ocultar(texto):
    """Nunca deja credenciales en los logs (Meta repite el token en algunos errores)."""
    for k in ("META_ACCESS_TOKEN", "GOOGLE_ADS_REFRESH_TOKEN", "GOOGLE_ADS_CLIENT_SECRET", "GOOGLE_ADS_DEVELOPER_TOKEN"):
        v = os.environ.get(k, "").strip().strip("  ﻿​")
        if len(v) > 8:
            texto = texto.replace(v, "***")
    return re.sub(r"(EAA[A-Za-z0-9]{20,}|ya29\.[A-Za-z0-9_\-.]{20,})", "***", texto)


def http(method, url, reintentos=2, **kw):
    for i in range(reintentos):
        r = requests.request(method, url, timeout=90, **kw)
        transitorio = r.status_code in (429, 500, 502, 503) or (
            r.status_code == 400 and ('"code":2,' in r.text or '"code":1,' in r.text or '"code":17,' in r.text))
        if transitorio and i < reintentos - 1:
            time.sleep(5)
            continue
        if r.status_code >= 400:
            raise RuntimeError(f"{r.status_code} {url.split('?')[0]}: {ocultar(r.text[:400])}")
        return r.json()


def limpiar(fila):
    """Quita claves en cero para que el archivo pese menos."""
    return {k: v for k, v in fila.items() if v not in (0, 0.0) or k in ("s", "i", "c", "r", "v")}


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
    datos, params = [], dict(params)
    while url:
        res = http("GET", url, params=params)
        datos += res.get("data", [])
        url = res.get("paging", {}).get("next")
        params = None
    return datos


def suma_acciones(lista, tipos):
    return sum(num(a.get("value")) for a in (lista or []) if a.get("action_type") in tipos)


def suma_video(lista):
    return sum(num(a.get("value")) for a in (lista or []))


def meta(cliente, desde, hasta, ads_desde):
    token = env("META_ACCESS_TOKEN")
    cuenta = cliente["meta_account_id"]
    if not cuenta.startswith("act_"):
        cuenta = "act_" + cuenta
    base = f"https://graph.facebook.com/{META_VER}"
    tipos = cliente.get("meta_acciones") or META_ACCIONES[cliente.get("resultado", "leads")]
    tipos_valor = cliente.get("meta_acciones_valor") or ["purchase"]
    campos = ("campaign_id,campaign_name,spend,impressions,inline_link_clicks,actions,action_values,"
              + ",".join(META_VIDEO.values()))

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
        f"{base}/{cuenta}/campaigns", {"access_token": token, "fields": "id,effective_status", "limit": 500})}

    filas, campanas = [], {}
    for f in filas_api:
        k = "m:" + f["campaign_id"]
        campanas[k] = {"n": f.get("campaign_name", ""), "e": estado_meta(estados.get(f["campaign_id"], ""))}
        fila = {
            "d": f["date_start"], "p": "m", "k": k,
            "s": round(num(f.get("spend")), 2),
            "i": int(num(f.get("impressions"))),
            "c": int(num(f.get("inline_link_clicks"))),
            "r": round(suma_acciones(f.get("actions"), tipos), 2),
            "v": round(suma_acciones(f.get("action_values"), tipos_valor), 2),
        }
        for clave, acciones in META_EMBUDO.items():
            fila[clave] = int(suma_acciones(f.get("actions"), acciones))
        for clave, campo in META_VIDEO.items():
            fila[clave] = int(suma_video(f.get(campo)))
        filas.append(limpiar(fila))

    ads_api = meta_get_todo(f"{base}/{cuenta}/insights", {
        "access_token": token, "level": "ad",
        "time_range": json.dumps({"since": ads_desde, "until": hasta}),
        "fields": "ad_id,ad_name,campaign_name,spend,impressions,inline_link_clicks,actions,action_values,"
                  "video_play_actions,video_thruplay_watched_actions",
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
        except RuntimeError as e:
            log(f"  aviso: no se pudieron leer las miniaturas ({ocultar(str(e))[:160]})")
    ads = []
    for a in ads_api:
        img, texto = miniaturas.get(a["ad_id"], (None, None))
        ads.append(limpiar({
            "p": "m", "n": a.get("ad_name", ""), "cp": a.get("campaign_name", ""),
            "t": (texto or "")[:140], "img": img,
            "s": round(num(a.get("spend")), 2), "i": int(num(a.get("impressions"))),
            "c": int(num(a.get("inline_link_clicks"))),
            "r": round(suma_acciones(a.get("actions"), tipos), 2),
            "v": round(suma_acciones(a.get("action_values"), tipos_valor), 2),
            "vp": int(suma_video(a.get("video_play_actions"))),
            "tp": int(suma_video(a.get("video_thruplay_watched_actions"))),
        }))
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


# ------------------------------------------------------- Google (OAuth)
_token_cache = {}


def google_token():
    if "t" not in _token_cache:
        res = http("POST", "https://oauth2.googleapis.com/token", data={
            "client_id": env("GOOGLE_ADS_CLIENT_ID"),
            "client_secret": env("GOOGLE_ADS_CLIENT_SECRET"),
            "refresh_token": env("GOOGLE_ADS_REFRESH_TOKEN"),
            "grant_type": "refresh_token",
        })
        _token_cache["t"] = res["access_token"]
    return _token_cache["t"]


# -------------------------------------------------------------- Google Ads
def gaql(cid, query):
    headers = {"Authorization": "Bearer " + google_token(),
               "developer-token": env("GOOGLE_ADS_DEVELOPER_TOKEN")}
    login = os.environ.get("GOOGLE_ADS_LOGIN_CUSTOMER_ID", "").replace("-", "").strip()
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
    filas, campanas, idx = [], {}, {}
    for f in filas_api:
        c, m = f["campaign"], f.get("metrics", {})
        k = "g:" + str(c["id"])
        campanas[k] = {"n": c.get("name", ""), "e": estado_google(c.get("status"))}
        fila = {
            "d": f["segments"]["date"], "p": "g", "k": k,
            "s": round(num(m.get("costMicros")) / 1e6, 2),
            "i": int(num(m.get("impressions"))),
            "c": int(num(m.get("clicks"))),
            "r": round(num(m.get("conversions")), 2),
            "v": round(num(m.get("conversionsValue")), 2),
        }
        filas.append(fila)
        idx[(fila["d"], k)] = fila

    # Video (YouTube / Demand Gen / PMax con video). Si la versión de la API no lo admite, se omite.
    for campo_vistas in ("metrics.video_trueview_views", "metrics.video_views"):
        try:
            vid = gaql(cid, f"""
                SELECT segments.date, campaign.id, metrics.impressions, {campo_vistas},
                       metrics.video_quartile_p25_rate, metrics.video_quartile_p50_rate,
                       metrics.video_quartile_p75_rate, metrics.video_quartile_p100_rate
                FROM campaign
                WHERE segments.date BETWEEN '{desde}' AND '{hasta}' AND {campo_vistas} > 0""")
        except RuntimeError:
            continue
        clave_api = "videoTrueviewViews" if "trueview" in campo_vistas else "videoViews"
        for f in vid:
            m = f.get("metrics", {})
            fila = idx.get((f["segments"]["date"], "g:" + str(f["campaign"]["id"])))
            if not fila:
                continue
            imp = num(m.get("impressions"))
            fila["vp"] = int(num(m.get(clave_api)))
            for q in ("25", "50", "75", "100"):
                fila["q" + q] = int(round(num(m.get(f"videoQuartileP{q}Rate")) * imp))
        break
    filas = [limpiar(f) for f in filas]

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


# --------------------------------------------------------------------- GA4
CANALES = {
    "Organic Search": "Búsqueda orgánica", "Direct": "Directo", "Organic Social": "Redes orgánicas",
    "Referral": "Referidos", "Email": "Email", "Organic Shopping": "Shopping orgánico",
    "Organic Video": "Video orgánico", "Unassigned": "Sin asignar", "Affiliates": "Afiliados",
    "SMS": "SMS", "Mobile Push Notifications": "Notificaciones", "Audio": "Audio",
}
RE_META = re.compile(r"(facebook|instagram|^fb$|^ig$|^meta|\.fb|messenger|threads)", re.I)
RE_GOOGLE = re.compile(r"(google|youtube)", re.I)
PAGO = ("Paid Social", "Paid Search", "Paid Shopping", "Paid Video", "Display", "Cross-network", "Paid Other")


def canal_ga4(grupo, fuente, medio):
    pagado = grupo in PAGO or (medio or "").lower() in ("cpc", "paid", "ppc", "paid_social", "paidsocial")
    if pagado and RE_META.search(fuente or ""):
        return "Meta Ads"
    if pagado and RE_GOOGLE.search(fuente or ""):
        return "Google Ads"
    if pagado:
        return "Otros pagados"
    return CANALES.get(grupo, grupo or "Sin asignar")


def ga4_report(pid, cuerpo):
    url = f"https://analyticsdata.googleapis.com/v1beta/properties/{pid}:runReport"
    filas, offset = [], 0
    while True:
        res = http("POST", url, headers={"Authorization": "Bearer " + google_token()},
                   json={**cuerpo, "limit": 100000, "offset": offset})
        dims = [d["name"] for d in res.get("dimensionHeaders", [])]
        mets = [m["name"] for m in res.get("metricHeaders", [])]
        for r in res.get("rows", []):
            fila = {n: v["value"] for n, v in zip(dims, r.get("dimensionValues", []))}
            fila.update({n: num(v["value"]) for n, v in zip(mets, r.get("metricValues", []))})
            filas.append(fila)
        offset += 100000
        if offset >= res.get("rowCount", 0):
            return filas, res.get("metadata", {}).get("currencyCode")


def fecha_ga4(s):
    return f"{s[:4]}-{s[4:6]}-{s[6:]}"


def ga4(cliente, desde, hasta):
    pid = str(cliente["ga4_property_id"])
    met = [{"name": n} for n in ("sessions", "addToCarts", "checkouts", "ecommercePurchases", "purchaseRevenue")]
    filas_api, moneda = ga4_report(pid, {
        "dateRanges": [{"startDate": desde, "endDate": hasta}],
        "dimensions": [{"name": "date"}, {"name": "sessionDefaultChannelGroup"},
                       {"name": "sessionSource"}, {"name": "sessionMedium"}],
        "metrics": met})
    agg = {}
    for f in filas_api:
        clave = (fecha_ga4(f["date"]), canal_ga4(f["sessionDefaultChannelGroup"], f["sessionSource"], f["sessionMedium"]))
        a = agg.setdefault(clave, {"d": clave[0], "ch": clave[1], "se": 0, "a": 0, "k": 0, "co": 0, "v": 0.0})
        a["se"] += int(f["sessions"])
        a["a"] += int(f["addToCarts"])
        a["k"] += int(f["checkouts"])
        a["co"] += int(f["ecommercePurchases"])
        a["v"] += f["purchaseRevenue"]
    canales = sorted(({**a, "v": round(a["v"], 2)} for a in agg.values()), key=lambda x: (x["d"], x["ch"]))

    # Productos: últimos 90 días, por día y por tipo de canal (Meta, Google, resto)
    p_desde = max(desde, (dt.date.fromisoformat(hasta) - dt.timedelta(days=DIAS_PRODUCTOS - 1)).isoformat())
    met_p = [{"name": n} for n in ("itemsViewed", "itemsAddedToCart", "itemsCheckedOut", "itemsPurchased", "itemRevenue")]
    por_canal = True
    try:
        prod_api, _ = ga4_report(pid, {
            "dateRanges": [{"startDate": p_desde, "endDate": hasta}],
            "dimensions": [{"name": "date"}, {"name": "itemName"}, {"name": "itemCategory"},
                           {"name": "sessionSource"}, {"name": "sessionMedium"}],
            "metrics": met_p})
    except RuntimeError as e:
        log(f"  GA4: productos sin desglose por canal ({ocultar(str(e))[:120]})")
        por_canal = False
        prod_api, _ = ga4_report(pid, {
            "dateRanges": [{"startDate": p_desde, "endDate": hasta}],
            "dimensions": [{"name": "date"}, {"name": "itemName"}, {"name": "itemCategory"}],
            "metrics": met_p})
    items, idx_items, aggp = [], {}, {}
    for f in prod_api:
        nombre = f["itemName"] if f["itemName"] not in ("(not set)", "") else "Sin nombre"
        cat = f["itemCategory"] if f["itemCategory"] not in ("(not set)", "") else "Sin categoría"
        if (nombre, cat) not in idx_items:
            idx_items[(nombre, cat)] = len(items)
            items.append([nombre, cat])
        cl = "o"
        if por_canal:
            ch = canal_ga4("Paid Other" if (f.get("sessionMedium", "").lower() in ("cpc", "paid", "ppc", "paid_social")) else "",
                           f.get("sessionSource", ""), f.get("sessionMedium", ""))
            cl = "m" if ch == "Meta Ads" else "g" if ch == "Google Ads" else "o"
        clave = (fecha_ga4(f["date"]), idx_items[(nombre, cat)], cl)
        a = aggp.setdefault(clave, [0, 0, 0, 0, 0.0])
        for i, m in enumerate(("itemsViewed", "itemsAddedToCart", "itemsCheckedOut", "itemsPurchased", "itemRevenue")):
            a[i] += f[m]
    productos = [[d, it, cl, int(a[0]), int(a[1]), int(a[2]), int(a[3]), round(a[4], 2)]
                 for (d, it, cl), a in sorted(aggp.items()) if any(a)]
    return canales, {"items": items, "filas": productos, "desde": p_desde, "por_canal": por_canal}, moneda


# ------------------------------------------------------- datos anteriores
def anterior(destino):
    try:
        if destino.exists():
            return json.loads(destino.read_text(encoding="utf-8"))
        if os.environ.get("URL_SITIO"):
            r = requests.get(os.environ["URL_SITIO"].rstrip("/") + "/data/" + destino.name,
                             params={"t": int(time.time())}, timeout=30)
            return r.json() if r.ok else None
    except (ValueError, requests.RequestException):
        return None
    return None


# -------------------------------------------------------------------- main
def procesar(cliente, hoy, viejo, completo):
    desde_total = (hoy - dt.timedelta(days=DIAS)).isoformat()
    hasta = hoy.isoformat()
    corte = (hoy - dt.timedelta(days=REFRESCO)).isoformat()
    ads_desde = (hoy - dt.timedelta(days=29)).isoformat()
    cob_vieja = (viejo or {}).get("cobertura", {})
    destino_mon = cliente.get("moneda", "USD")

    filas, campanas, ads, avisos, conversiones, cobertura = [], {}, [], [], [], {}
    canales, productos = [], None

    def inicio(p):
        """Incremental: si lo publicado ya cubre el historial, solo se bajan los últimos días."""
        if not completo and cob_vieja.get(p) and cob_vieja[p] <= desde_total:
            return corte, True
        return desde_total, False

    for nombre, fuente, clave, p in (("Meta Ads", meta, "meta_account_id", "m"),
                                     ("Google Ads", google, "google_customer_id", "g")):
        if not cliente.get(clave):
            continue
        desde, incremental = inicio(p)
        viejas = [f for f in (viejo or {}).get("filas", []) if f["p"] == p]
        try:
            f, c, a, moneda = fuente(cliente, desde, hasta, ads_desde)
            if moneda and moneda != destino_mon:
                t = tasa(moneda, destino_mon)
                if t is None:
                    raise RuntimeError(f"sin tipo de cambio {moneda}→{destino_mon}")
                for x in f + a:
                    x["s"] = round(x["s"] * t, 2)
                    x["v"] = round(x["v"] * t, 2)
                conversiones.append({"p": p, "de": moneda, "a": destino_mon, "tasa": round(t, 6)})
                log(f"  {nombre}: convertido de {moneda} a {destino_mon} (tasa {t:.4f})")
            if incremental:
                f = [x for x in viejas if x["d"] < desde] + f
            filas += f
            campanas.update({k: v for k, v in (viejo or {}).get("campanas", {}).items() if k.startswith(p + ":")})
            campanas.update(c)
            ads += a
            cobertura[p] = cob_vieja[p] if incremental else desde_total
            log(f"  {nombre}: {len(f)} filas ({'desde ' + desde if incremental else 'historial completo'}), {len(a)} anuncios")
        except Exception as e:  # una plataforma caída no tumba la otra: se conserva lo anterior
            log(f"  ERROR {nombre}: {ocultar(str(e))}")
            avisos.append(f"Los datos de {nombre} no se pudieron actualizar en la última sincronización.")
            filas += viejas
            ads += [x for x in (viejo or {}).get("anuncios", []) if x["p"] == p]
            campanas.update({k: v for k, v in (viejo or {}).get("campanas", {}).items() if k.startswith(p + ":")})
            if cob_vieja.get(p):
                cobertura[p] = cob_vieja[p]
            for cv in (viejo or {}).get("conversiones", []):
                if cv["p"] == p:
                    conversiones.append(cv)

    if cliente.get("ga4_property_id"):
        desde, incremental = inicio("ga")
        try:
            ch, prod, moneda_ga = ga4(cliente, desde, hasta)
            if moneda_ga and moneda_ga != destino_mon:
                t = tasa(moneda_ga, destino_mon) or 1.0
                for x in ch:
                    x["v"] = round(x["v"] * t, 2)
                for x in prod["filas"]:
                    x[7] = round(x[7] * t, 2)
            if incremental:
                ch = [x for x in (viejo or {}).get("canales", []) if x["d"] < desde] + ch
            canales, productos = ch, prod
            cobertura["ga"] = cob_vieja["ga"] if incremental else desde_total
            log(f"  GA4: {len(ch)} filas de canales, {len(prod['items'])} productos")
        except Exception as e:
            log(f"  ERROR GA4: {ocultar(str(e))}")
            avisos.append("Los datos de la tienda (GA4) no se pudieron actualizar en la última sincronización.")
            canales = (viejo or {}).get("canales", [])
            productos = (viejo or {}).get("productos")
            if cob_vieja.get("ga"):
                cobertura["ga"] = cob_vieja["ga"]

    etiqueta, singular = ETIQUETAS.get(cliente.get("resultado", "leads"), ETIQUETAS["leads"])
    return {
        "version": 2,
        "generado": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "cliente": {
            "nombre": cliente["nombre"],
            "moneda": destino_mon,
            "locale": cliente.get("locale"),
            "logo": cliente.get("logo"),
            "resultado": etiqueta,
            "resultado_singular": singular,
            "muestra_roas": cliente.get("resultado") == "ventas",
            "plataformas": [p for p, k in (("m", "meta_account_id"), ("g", "google_customer_id")) if cliente.get(k)],
            "tienda": bool(cliente.get("ga4_property_id")),
        },
        "cobertura": cobertura,
        "filas": sorted(filas, key=lambda f: (f["d"], f["p"], f["k"])),
        "campanas": campanas,
        "anuncios": ads,
        "canales": canales,
        "productos": productos,
        "avisos": avisos,
        "conversiones": conversiones,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--solo", help="slug de un cliente")
    ap.add_argument("--completo", action="store_true", help="baja todo el historial")
    ap.add_argument("--clientes", default=str(RAIZ / "clientes.json"))
    args = ap.parse_args()

    clientes = json.loads(Path(args.clientes).read_text(encoding="utf-8"))
    if args.solo:
        clientes = [c for c in clientes if c["slug"] == args.solo]
    SALIDA.mkdir(parents=True, exist_ok=True)
    hoy = dt.date.today()
    con_avisos = 0
    for c in clientes:
        log(f"→ {c['nombre']} ({c['slug']})")
        destino = SALIDA / f"{c['slug']}.json"
        viejo = anterior(destino)
        if viejo and viejo.get("version") != 2:
            viejo = {k: viejo[k] for k in ("filas", "campanas", "anuncios", "conversiones") if k in viejo}
        datos = procesar(c, hoy, viejo, args.completo)
        destino.write_text(json.dumps(datos, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        con_avisos += bool(datos["avisos"])
    log(f"Listo. Clientes con avisos: {con_avisos}")


if __name__ == "__main__":
    main()
