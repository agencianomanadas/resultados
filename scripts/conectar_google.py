#!/usr/bin/env python3
"""
Conecta el dashboard con Google Ads (se corre una sola vez, en tu Mac).

1. Pide el developer token, el client ID y el client secret de tu app de Google Ads
   (los mismos que usa tu herramienta de Furore). No se muestran en pantalla.
2. Abre Google para que autorices con la cuenta que administra el MCC de Nómada.
3. Prueba el acceso a las cuentas y guarda todo en .env (que nunca se sube a GitHub).

Después corre ./publicar.sh para cargar las credenciales como Secrets.
"""
import getpass
import http.server
import json
import secrets
import socket
import sys
import threading
import urllib.parse
import webbrowser
from pathlib import Path

import requests

RAIZ = Path(__file__).resolve().parent.parent
ENV = RAIZ / ".env"
MCC_NOMADA = "2167429378"
CORREO = "e.gonzalez261980@gmail.com"
VERSION = "v26"


def limpio(s):
    return s.strip().strip("  ﻿​").strip()


def pedir(nombre, oculto=True):
    v = limpio((getpass.getpass if oculto else input)(f"{nombre}: "))
    if not v:
        sys.exit(f"Falta {nombre}.")
    return v


def leer_env(ruta):
    datos = {}
    try:
        for l in Path(ruta).expanduser().read_text(encoding="utf-8").splitlines():
            l = l.strip()
            if l and not l.startswith("#") and "=" in l:
                k, v = l.split("=", 1)
                datos[k.strip().removeprefix("export ").strip()] = limpio(v).strip("'\"")
    except OSError:
        pass
    return datos


print("\nConexión de Google Ads para el dashboard de Nómada\n")
dev_token = client_id = client_secret = None
for ruta in ("~/marketing-insights-mcp/.env", "~/mcp-furore/.env"):
    e = leer_env(ruta)
    dt_ = e.get("GOOGLE_ADS_DEVELOPER_TOKEN")
    ci = e.get("GOOGLE_CLIENT_ID") or e.get("GOOGLE_ADS_CLIENT_ID")
    cs = e.get("GOOGLE_CLIENT_SECRET") or e.get("GOOGLE_ADS_CLIENT_SECRET")
    if dt_ and ci and cs:
        dev_token, client_id, client_secret = dt_, ci, cs
        print(f"→ Usando la app de Google Ads configurada en {ruta} (los valores no se muestran).")
        break
if not dev_token:
    print("No encontré las credenciales en tus herramientas; pégalas a mano.")
    dev_token = pedir("Developer token")
    client_id = pedir("Client ID (termina en .apps.googleusercontent.com)", oculto=False)
    client_secret = pedir("Client secret")

# Servidor local que recibe la respuesta de Google
with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    puerto = s.getsockname()[1]
redirect = f"http://127.0.0.1:{puerto}"
estado = secrets.token_urlsafe(16)
recibido = {}


class Manejador(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        if q.get("state", [""])[0] == estado:
            recibido.update({k: v[0] for k, v in q.items()})
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        ok = "code" in recibido
        self.wfile.write(("<h2>" + ("Listo, ya puedes cerrar esta pestaña y volver a la Terminal."
                                     if ok else "No se completó la autorización.") + "</h2>").encode())

    def log_message(self, *a):
        pass


servidor = http.server.HTTPServer(("127.0.0.1", puerto), Manejador)
hilo = threading.Thread(target=servidor.handle_request, daemon=True)
hilo.start()

url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({
    "client_id": client_id, "redirect_uri": redirect, "response_type": "code",
    "scope": "https://www.googleapis.com/auth/adwords https://www.googleapis.com/auth/analytics.readonly",
    "access_type": "offline",
    "prompt": "consent", "state": estado, "login_hint": CORREO,
})
print(f"\n→ Se abre Google. Entra con {CORREO} y toca «Permitir».")
print("  Si no se abre solo, copia esta dirección en el navegador:\n  " + url + "\n")
webbrowser.open(url)
hilo.join(timeout=300)
servidor.server_close()

if "code" not in recibido:
    sys.exit("No llegó la autorización (" + recibido.get("error", "tiempo agotado") + "). "
             "Si Google dijo 'redirect_uri_mismatch', la app de OAuth es de tipo Web: "
             "crea un cliente OAuth de tipo 'App de escritorio' en Google Cloud y vuelve a correr esto.")

r = requests.post("https://oauth2.googleapis.com/token", data={
    "code": recibido["code"], "client_id": client_id, "client_secret": client_secret,
    "redirect_uri": redirect, "grant_type": "authorization_code"}, timeout=30)
datos = r.json()
if "refresh_token" not in datos:
    sys.exit("Google no entregó el token: " + datos.get("error_description", datos.get("error", "error desconocido")))
refresh = datos["refresh_token"]
acceso = datos["access_token"]

# Prueba: lee el nombre de cada cuenta del MCC de Nómada
print("→ Probando el acceso a las cuentas del MCC de Nómada…")
cab = {"Authorization": "Bearer " + acceso, "developer-token": dev_token, "login-customer-id": MCC_NOMADA}
r = requests.post(f"https://googleads.googleapis.com/{VERSION}/customers/{MCC_NOMADA}/googleAds:searchStream",
                  headers=cab, json={"query": "SELECT customer_client.id, customer_client.descriptive_name, "
                                              "customer_client.manager, customer_client.status FROM customer_client "
                                              "WHERE customer_client.level = 1"}, timeout=60)
if r.status_code != 200:
    try:
        msg = r.json()[0]["error"]["message"] if isinstance(r.json(), list) else r.json()["error"]["message"]
    except Exception:
        msg = r.text[:300]
    sys.exit(f"Google Ads respondió {r.status_code}: {msg}")
for lote in r.json():
    for f in lote.get("results", []):
        c = f["customerClient"]
        print(f"   ✔ {c.get('descriptiveName', '')} ({c['id']})")

# GA4: propiedades que ve tu cuenta (para sesiones, carrito, pago y productos)
print("\n→ Propiedades de GA4 a las que tienes acceso:")
r = requests.get("https://analyticsadmin.googleapis.com/v1beta/accountSummaries?pageSize=200",
                 headers={"Authorization": "Bearer " + acceso}, timeout=60)
if r.status_code == 200:
    props = [(a.get("displayName", ""), p.get("property", "").split("/")[-1], p.get("displayName", ""))
             for a in r.json().get("accountSummaries", []) for p in a.get("propertySummaries", [])]
    for cuenta, pid, nombre in props:
        print(f"   • {nombre}  (ID {pid})  — cuenta {cuenta}")
    if not props:
        print("   (ninguna)")
else:
    msg = r.json().get("error", {}).get("message", r.text[:200]) if r.headers.get("content-type", "").startswith("application/json") else r.text[:200]
    print(f"   No se pudo leer GA4: {msg}")
    print("   Si dice que la API no está habilitada, actívala en el mismo proyecto de Google Cloud:")
    print("   'Google Analytics Admin API' y 'Google Analytics Data API'. Luego vuelve a correr este script.")

# Guarda en .env sin tocar el token de Meta
lineas = [l for l in ENV.read_text(encoding="utf-8").splitlines() if not l.startswith("GOOGLE_ADS_")] if ENV.exists() else []
lineas += [f"GOOGLE_ADS_DEVELOPER_TOKEN={dev_token}", f"GOOGLE_ADS_CLIENT_ID={client_id}",
           f"GOOGLE_ADS_CLIENT_SECRET={client_secret}", f"GOOGLE_ADS_REFRESH_TOKEN={refresh}",
           f"GOOGLE_ADS_LOGIN_CUSTOMER_ID={MCC_NOMADA}"]
ENV.write_text("\n".join(lineas) + "\n", encoding="utf-8")
ENV.chmod(0o600)
print("\nGuardado ✔  Ahora corre:  ./publicar.sh")
