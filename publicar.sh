#!/bin/zsh
# Publica el dashboard de Nómada en GitHub Pages.
# Los tokens se leen de .env y se cargan como Secrets: nunca se suben al repo ni se muestran.
set -e
cd "$(dirname "$0")"
REPO="resultados"

if ! command -v gh >/dev/null 2>&1; then
  if command -v brew >/dev/null 2>&1; then
    echo "→ Instalando GitHub CLI…"; brew install gh
  else
    echo "Falta GitHub CLI. Instálalo desde https://cli.github.com y vuelve a correr este script."; exit 1
  fi
fi

if ! gh auth status >/dev/null 2>&1; then
  echo "→ Inicia sesión en GitHub (se abre el navegador)…"
  gh auth login --web --git-protocol https
fi
OWNER="agencianomanadas"   # organización dueña del repo
echo "→ Cuenta de GitHub: $OWNER"

# Repo local (sin .env, sin clientes.json, sin datos)
if [ ! -d .git ]; then git init -q -b main; fi
git config user.name  >/dev/null || git config user.name  "$OWNER"
git config user.email >/dev/null || git config user.email "$OWNER@users.noreply.github.com"
git add -A
git diff --cached --quiet || git commit -qm "Dashboard de resultados Nómada"
if git ls-files | grep -qE '(^|/)\.env$|^clientes\.json$|^site/data/.+\.json$'; then
  echo "ERROR: hay archivos privados en el commit. No se publica nada."; exit 1
fi

# Repo en GitHub
if ! gh repo view "$OWNER/$REPO" >/dev/null 2>&1; then
  echo "→ Creando el repo público $OWNER/$REPO…"
  gh repo create "$OWNER/$REPO" --public --description "Dashboard de resultados de campañas" >/dev/null
fi
git remote get-url origin >/dev/null 2>&1 || git remote add origin "https://github.com/$OWNER/$REPO.git"
gh auth setup-git >/dev/null 2>&1 || true

# Secrets y variables (antes del push, para que la primera corrida ya los tenga)
echo "→ Cargando secrets…"
set -a; . ./.env; set +a
printf '%s' "$META_ACCESS_TOKEN" | gh secret set META_ACCESS_TOKEN -R "$OWNER/$REPO"
gh secret set CLIENTES_JSON -R "$OWNER/$REPO" < clientes.json
gh variable set URL_SITIO -R "$OWNER/$REPO" --body "https://$OWNER.github.io/$REPO"
for k in GOOGLE_ADS_DEVELOPER_TOKEN GOOGLE_ADS_CLIENT_ID GOOGLE_ADS_CLIENT_SECRET GOOGLE_ADS_REFRESH_TOKEN GOOGLE_ADS_LOGIN_CUSTOMER_ID; do
  v="${(P)k}"; [ -n "$v" ] && printf '%s' "$v" | gh secret set "$k" -R "$OWNER/$REPO"
done
[ -n "$SHOPIFY_CREDENCIALES" ] && printf '%s' "$SHOPIFY_CREDENCIALES" | gh secret set SHOPIFY_CREDENCIALES -R "$OWNER/$REPO"
unset META_ACCESS_TOKEN SHOPIFY_CREDENCIALES

echo "→ Subiendo el código…"
git push -u origin main

# GitHub Pages desde Actions
echo "→ Activando GitHub Pages…"
gh api -X POST "repos/$OWNER/$REPO/pages" -f build_type=workflow >/dev/null 2>&1 \
  || gh api -X PUT "repos/$OWNER/$REPO/pages" -f build_type=workflow >/dev/null 2>&1 || true

echo "→ Lanzando la primera actualización…"
sleep 5
gh workflow run actualizar-dashboard.yml -R "$OWNER/$REPO"

echo ""
echo "Listo ✔  La primera actualización tarda 3 a 5 minutos: https://github.com/$OWNER/$REPO/actions"
echo ""
echo "Links para cada cliente:"
python3 -c "
import json
for c in json.load(open('clientes.json')):
    print(f\"  {c['nombre']}: https://$OWNER.github.io/$REPO/?c={c['slug']}\")
"
