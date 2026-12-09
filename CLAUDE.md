# CLAUDE.md

## Qué hace

Revisa las carpetas IMAP configuradas (buzón de disroot) en busca de correos
de notificación de wantlist de Discogs ("un ítem de tu wantlist está a la
venta"), extrae los datos de cada oferta (artista, título, condición,
vendedor, precio, enlace) y los envía por Telegram. Al enviar con éxito,
marca el correo original como leído (`\Seen`) — esa es la única forma de
deduplicación: un correo ya marcado como leído no se vuelve a procesar.

Pensado para ejecutarse periódicamente vía Ofelia (p.ej. cada pocas horas):
como solo actúa sobre correos `UNSEEN`, cada ejecución detecta tanto ofertas
nuevas como el caso "llevaba una semana sin ejecutarse".

## Estructura del HTML de Discogs

El correo de Discogs usa un layout de tablas anidadas (`hse-column`,
`hse-column-container`) donde la imagen del producto y sus metadatos
**no** están en el mismo bloque:

- `<img alt="{título}" src="https://i.discogs.com/...">` vive dentro de un
  `div.hse-column` que solo contiene la imagen envuelta en un enlace de
  tracking (`ct.discogs.com`).
- Los metadatos reales (artista, `Media:`, `Sleeve:`, `Ships from:`,
  `Seller:`, `Seller Rating:`, precio, enlace real del listado) están en el
  **siguiente `div.hse-column` hermano** (`find_next_sibling`), como texto
  plano separado por `<p>`/`<a>`, no en atributos.

`parse_wantlist_email()` en `discogs_wantlist_notifier.py` ancla la
búsqueda en cada `<img>` de producto y navega al hermano siguiente para
extraer el texto — un regex directo sobre el HTML aplanado falla porque el
bloque de imagen y el bloque de texto quedan intercalados con basura de
otras columnas (estilos, ids de tracking en base64, etc.).

## Variables de entorno

Ver `.env.example`. `IMAP_FOLDERS` va separado por `|` (no por espacio,
los nombres de carpeta pueden contener espacios); por defecto `INBOX`.
Dentro de cada carpeta solo se procesan correos `UNSEEN` de
`noreply@discogs.com` con "Wantlist" en el asunto (`DISCOGS_FROM` /
`DISCOGS_SUBJECT`), para no tocar el resto del INBOX ni los correos
"Your Cart has changed" de Discogs. Si ninguna carpeta existe, el script
sale con código 1.

Historia: hasta nov-2026 se leía de `Musica.Wantlist Discogs` y
`Musica.Wantlist Discogs.2025 02`, pero esas carpetas desaparecieron del
buzón de disroot (solo quedan INBOX/Sent/Drafts/Junk/Trash) y el job
dejaba de procesar nada. El 2026-11-19 volvían a existir (recreadas desde
Thunderbird, junto con el resto de `Musica.*`) y el `.env` pasó a
`IMAP_FOLDERS=INBOX|Musica.Wantlist Discogs|Musica.Wantlist Discogs.2025 02`,
así que se leen tanto si las reglas del cliente mueven los correos como si no.
El token/chat de
Telegram pueden reutilizar el bot admin ya configurado en `bot_conciertos`
(`ADMIN_BOT_TOKEN`/`ADMIN_CHAT_ID` en su `.env`) — son variables
independientes aquí para poder apuntar a otro bot si se prefiere.

## Cortes del IMAP de disroot

El IMAP de disroot a veces no responde (`TimeoutError: [Errno 110]` al
conectar, o `IMAP4.abort: command: LOGIN => socket error: EOF`); el 05-12-2026
fallaron así 3 pasadas seguidas, a la vez que `bot-conciertos-email-scan`.
`conectar_imap()` conecta con `timeout` (`IMAP_TIMEOUT`, 30 s) y reintenta
conexión+LOGIN `IMAP_REINTENTOS` (3) veces con `IMAP_ESPERA` (20 s) entre
ellas. Si no lo consigue, sale con 0 y suma la pasada en `datos/imap_fallos`
(`IMAP_FALLOS_FILE`); al llegar a `IMAP_MAX_FALLOS` (3, unas 12 h) pasadas
seguidas sale con 1 y ofelia avisa. Una conexión buena pone el contador a 0.
Perder pasadas no pierde correos (solo se miran los UNSEEN). Las credenciales
malas no se reintentan. Los mensajes de reintento evitan «Error»/«Errno»
porque ofelia-avisos los marcaría ⚠️. Mismo esquema que `bot_conciertos`.

## Ejecución manual / pruebas

```bash
python discogs_wantlist_notifier.py --dry-run
```

`--dry-run` no envía a Telegram ni marca nada como leído; imprime los
ítems detectados por stdout.
