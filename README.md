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
| `SHOPIFY_CREDENCIALES` | Un JSON en una sola línea con las credenciales de cada tienda, por clave. Ver la sección *Conectar Shopify*. |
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
  "shopify_dominio": "mi-tienda.myshopify.com",
  "shopify_clave": "mi-tienda",
  "logo": "https://.../logo.png"
}
```

- **slug:** es lo que va en el link. Agrégale siempre 6 caracteres al azar: el link es la única llave, así que no debe poder adivinarse.
- **resultado:** `leads`, `ventas` (también muestra valor de ventas y ROAS), `mensajes` o `registros`.
- Si el cliente solo pauta en una plataforma, deja fuera la otra cuenta; los filtros se ajustan solos.
- Ambas cuentas deben estar en la misma moneda.
- **Opcional `meta_acciones`:** lista de action_types de Meta que cuentan como resultado, si el cliente mide algo distinto (por ejemplo `["offsite_conversion.fb_pixel_custom"]`).
- **Opcional `shopify_dominio` y `shopify_clave`:** si el cliente tiene tienda Shopify, el dashboard muestra su embudo, sus canales y sus productos con pedidos reales. `shopify_clave` es el nombre con el que guardaste sus credenciales (si no la pones, se usa el `slug`).
- **Opcional `shopify_ventas`:** `net_sales` (por defecto, sin envío ni impuestos) o `total_sales` (incluye envío e impuestos, más parecido a lo que reporta Meta).
- **Opcional `logo`:** URL de una imagen que aparece junto al nombre de Nómada.

Haz commit y la siguiente corrida ya lo incluye.

## Conectar Shopify

El script lee de cada tienda los mismos reportes que ve el dueño en su admin (ShopifyQL): sesiones (solo humanas, sin bots, como el inicio del admin), sesiones con carrito, sesiones que llegaron al pago, pedidos y ventas, y ventas por producto. No lee datos personales de clientes.

1. En la tienda, crea una app con acceso de solo lectura y estos permisos: `read_reports`, `read_orders` y `read_products`. Las apps nuevas se crean en el Dev Dashboard de Shopify (dev.shopify.com) y se instalan en la tienda; las apps personalizadas antiguas siguen funcionando.
2. Guarda las credenciales de todas las tiendas en un solo secret `SHOPIFY_CREDENCIALES`, en una línea:

```json
{"rinostore": {"token": "shpat_..."}, "basko": {"client_id": "...", "client_secret": "..."}}
```

   Con `token` (app personalizada) se usa tal cual. Con `client_id` y `client_secret` (Dev Dashboard) el script pide un token nuevo en cada corrida, porque dura 24 horas.
3. En `clientes.json`, pon `shopify_dominio` (el `.myshopify.com`) y `shopify_clave` (la clave del JSON de arriba).

Para atribuir bien los canales, los anuncios deben llevar UTM: Meta con `utm_source=facebook&utm_medium=paid` y Google Ads con `utm_source=google&utm_medium=cpc` (en Google, ponlo como plantilla de seguimiento a nivel cuenta). Sin UTM, esas visitas y pedidos caen en "Redes orgánicas", "Búsqueda orgánica" o "Directo".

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
- **Tienda (Shopify):** sesiones, sesiones con carrito y sesiones que llegaron al pago vienen del reporte de sesiones. Pedidos y ventas vienen del reporte de ventas, así que son los reales de la tienda. Por defecto la venta es la **venta total** de Shopify (con envío e impuestos, igual que el inicio del admin); con `"shopify_ventas": "net_sales"` en el cliente se usa la venta neta (sin envío ni impuestos). Las sesiones son solo humanas, sin bots. Cada visita y cada pedido se asigna a un canal con sus UTM (Meta Ads, Google Ads, Google Merchant, orgánico, directo, email u otros).
- **Productos:** unidades, pedidos y ventas (con la misma definición de venta) de los últimos 90 días, por categoría (tipo de producto en Shopify) y producto.
- **Anuncios destacados:** los de mayor inversión en los últimos 30 días. Las miniaturas de Meta se renuevan en cada corrida.
- Se guardan 95 días de historial, lo suficiente para comparar "Mes pasado" contra el mes anterior.

## Personalizar la marca

En `site/index.html`, las primeras líneas del `<style>` definen los colores (`--bg`, `--ink`, `--meta`, `--google`) y la tipografía. El nombre "Nómada" está en el bloque `id="marca"`.
