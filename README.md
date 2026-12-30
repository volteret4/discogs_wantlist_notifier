# discogs_wantlist_notifier

Avisa por Telegram de las ofertas de tu wantlist de Discogs: lee los correos que manda Discogs a tu buzón IMAP y te envía cada disco con su estado, vendedor, precio y enlace.

**[Instalación](#instalación)** · **[Uso](#uso)** · [Documentación](https://volteret4.github.io/docs/proyectos/discogs_wantlist_notifier/)

## Instalación

```bash
git clone https://github.com/volteret4/discogs_wantlist_notifier.git && cd discogs_wantlist_notifier && cp .env.example .env
```

Rellena `.env` (credenciales y carpetas de tu equipo) y arranca:

```bash
docker compose up -d --build
```

Los datos que genera (bases, cachés) se quedan en esta misma carpeta, fuera de git.

## Uso

No tiene web: cada 4 horas mira el correo y manda a Telegram las ofertas nuevas. Solo lee los avisos de Discogs sin leer, y los marca como leídos cuando los ha enviado.

Para probarlo sin enviar ni marcar nada:

```bash
docker compose exec discogs-wantlist-notifier python3 discogs_wantlist_notifier.py --dry-run
```

## Actualizaciones automáticas

El `docker-compose.yml` trae su propia [Ofelia](https://github.com/mcuadros/ofelia), que lanza dentro del contenedor los mismos trabajos y a las mismas horas que en tumtumpa (formato con segundos: `seg min hora día mes día-semana`, hora de `TZ`, por defecto Europe/Madrid):

| Trabajo | Cuándo | Qué lanza |
|---|---|---|
| `discogs-wantlist-scan` | `0 0 */4 * * *` | `python3 discogs_wantlist_notifier.py` |

Para cambiar una hora, edita su etiqueta `ofelia.job-exec.<trabajo>.schedule` en `docker-compose.yml` y vuelve a hacer `docker compose up -d`. Para lanzarlo a mano: `docker compose exec <servicio> <orden>`. Para no tener actualizaciones automáticas: `docker compose stop ofelia`.

Esta Ofelia solo ve los contenedores de este repo (etiqueta `tumtumpa.ofelia`), así que puedes tener varios módulos instalados por separado sin que se pisen. Necesita el socket de Docker en solo lectura.
