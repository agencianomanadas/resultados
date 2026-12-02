# Dashboard de resultados para los clientes de Nómada

Cada cliente recibe un link propio con sus resultados de Meta Ads y Google Ads, que se actualizan solos cada hora:

```
https://<tu-proyecto>.pages.dev/?c=casas-pradera-k7m2q9
```

**Cómo funciona:** GitHub Actions corre `scripts/actualizar_datos.py` cada hora. El script baja las métricas por API, genera un archivo `site/data/<slug>.json` por cliente y publica la carpeta `site/` en GitHub Pages. La página `site/index.html` lee el archivo del cliente que indica el link y vuelve a cargarlo cada 15 minutos mientras está abierta.

**Privacidad:** el repo es público, pero solo contiene el código. La lista de clientes (`CLIENTES_JSON`) y los tokens están guardados como Secrets, y los datos se generan en cada corrida sin subirse al repo. Cada link lleva un código al azar que no se puede adivinar.

**Para publicar o republicar:** corre `./publicar.sh` desde esta carpeta. Para agregar o cambiar un cliente, edita `clientes.json` (formato en `clientes.ejemplo.json`) y vuelve a correr el script, que actualiza el secret.

**Costo:** $0. Un repositorio privado de GitHub incluye 2,000 minutos de Actions al mes, y una corrida por hora usa entre 1 y 2 minutos con unos 10 clientes. Cloudflare Pages también es gratis. Si sumas muchos clientes y te acercas al límite, cambia el cron a cada 2 horas: `17 */2 * * *`.

---

## 1. Repositorio

1. Crea un repo **privado** en GitHub (por ejemplo `nomada-dashboard`) y sube esta carpeta.
2. Edita `clientes.json` con los clientes reales (ver la sección 4).

## 2. Credenciales (Settings → Secrets and variables → Actions)

**Secrets:**

| Secret | De dónde sale |
|---|---|
| `META_ACCESS_TOKEN` | Business Manager → Configuración → Usuarios del sistema → crea uno (Admin), asígnale las cuentas publicitarias de los clientes de Nómada y genera un token con permiso `ads_read`. Este token no caduca. |
| `GOOGLE_ADS_DEVELOPER_TOKEN` | Los mismos datos que ya usa tu herramienta de marketing-insights (su `google-ads.yaml` o `.env`). |
| `GOOGLE_ADS_CLIENT_ID` | Igual que el anterior. |
| `GOOGLE_ADS_CLIENT_SECRET` | Igual que el anterior. |
| `GOOGLE_ADS_REFRESH_TOKEN` | Igual que el anterior. El usuario de Google detrás de este token debe tener acceso a las cuentas de los clientes. |
| `GOOGLE_ADS_LOGIN_CUSTOMER_ID` | El ID del MCC que tiene vinculadas las cuentas de los clientes de Nómada, sin guiones. |
| `CLOUDFLARE_API_TOKEN` | Cloudflare → My Profile → API Tokens → plantilla "Edit Cloudflare Workers", o un token con permiso *Cloudflare Pages: Edit*. |
| `CLOUDFLARE_ACCOUNT_ID` | Cloudflare → Workers & Pages → aparece en la barra lateral derecha. |

**Variables** (pestaña Variables):

| Variable | Valor |
|---|---|
| `CLOUDFLARE_PROYECTO` | El nombre del proyecto en Pages, por ejemplo `nomada-resultados` |
| `URL_SITIO` | `https://nomada-resultados.pages.dev`. Si una plataforma falla, el script reutiliza los últimos datos publicados en vez de mostrarla vacía. |

## 3. Cloudflare Pages

Workers & Pages → Create → Pages → **Direct Upload** → nombre del proyecto (el mismo de `CLOUDFLARE_PROYECTO`). Sube cualquier archivo para crearlo; desde ahí los despliegues los hace GitHub. Si quieres usar un dominio propio, por ejemplo `resultados.nomada.com`, se agrega en *Custom domains*.

Para probar: en GitHub, pestaña Actions → "Actualizar dashboard" → **Run workflow**.

## 4. Agregar un cliente

Añade un bloque a `clientes.json`:

```json
{
  "slug": "nombre-cliente-x7k2p9",
  "nombre": "Nombre que ve el cliente",
  "moneda": "MXN",
  "resultado": "leads",
  "meta_account_id": "act_123456789",
  "google_customer_id": "123-456-7890",
  "logo": "https://.../logo.png"
}
```

- **slug:** es lo que va en el link. Agrégale siempre 6 caracteres al azar: el link es la única llave, así que no debe poder adivinarse.
- **resultado:** `leads`, `ventas` (también muestra valor de ventas y ROAS), `mensajes` o `registros`.
- Si el cliente solo pauta en una plataforma, deja fuera la otra cuenta; los filtros se ajustan solos.
- Ambas cuentas deben estar en la misma moneda.
- **Opcional `meta_acciones`:** lista de action_types de Meta que cuentan como resultado, si el cliente mide algo distinto (por ejemplo `["offsite_conversion.fb_pixel_custom"]`).
- **Opcional `logo`:** URL de una imagen que aparece junto al nombre de Nómada.

Haz commit y la siguiente corrida ya lo incluye.

## 5. Probar en tu computador

```bash
pip install requests
export META_ACCESS_TOKEN=...   # y las demás variables de Google
python scripts/actualizar_datos.py --solo nombre-cliente-x7k2p9
cd site && python -m http.server 8000
# abrir http://localhost:8000/?c=nombre-cliente-x7k2p9
```

## Qué mide cada número

- **Inversión:** `spend` en Meta; `cost_micros` en Google.
- **Clics:** en Meta son clics en el enlace (`inline_link_clicks`); en Google, clics normales.
- **Resultados:** en Meta, la suma de las acciones configuradas (`lead` por defecto); en Google, `conversions`, es decir, las conversiones marcadas como principales en la cuenta.
- **Anuncios destacados:** los de mayor inversión en los últimos 30 días. Las miniaturas de Meta se renuevan en cada corrida.
- Se guardan 95 días de historial, lo suficiente para comparar "Mes pasado" contra el mes anterior.

## Personalizar la marca

En `site/index.html`, las primeras líneas del `<style>` definen los colores (`--bg`, `--ink`, `--meta`, `--google`) y la tipografía. El nombre "Nómada" está en el bloque `id="marca"`.
