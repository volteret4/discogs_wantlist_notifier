#!/usr/bin/env python3
"""Revisa el correo de disroot en busca de correos de oferta del wantlist de
Discogs y envía cada ítem nuevo por Telegram, marcando el correo como leído."""

import argparse
import logging
import os
import re
import sys
import time
from email import message_from_bytes
from email.header import decode_header
from imaplib import IMAP4, IMAP4_SSL
from pathlib import Path

import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv

load_dotenv()

IMAP_SERVER = os.environ["IMAP_SERVER"]
IMAP_PORT = int(os.environ.get("IMAP_PORT") or 993)
IMAP_EMAIL = os.environ["IMAP_EMAIL"]
IMAP_PASSWORD = os.environ["IMAP_PASSWORD"]
# El IMAP de disroot da timeouts de vez en cuando (Errno 110, o «abort» en el
# LOGIN). El job corre cada 4 h y solo mira UNSEEN, así que perder una pasada
# no pierde correos: se reintenta un poco y, si sigue sin responder, se sale
# sin error salvo que lleve IMAP_MAX_FALLOS pasadas seguidas así.
IMAP_TIMEOUT = float(os.environ.get("IMAP_TIMEOUT") or 30)
IMAP_REINTENTOS = int(os.environ.get("IMAP_REINTENTOS") or 3)
IMAP_ESPERA = float(os.environ.get("IMAP_ESPERA") or 20)
IMAP_MAX_FALLOS = int(os.environ.get("IMAP_MAX_FALLOS") or 3)
IMAP_FALLOS_FILE = Path(os.environ.get("IMAP_FALLOS_FILE") or "datos/imap_fallos")
IMAP_FOLDERS = [f for f in os.environ.get("IMAP_FOLDERS", "INBOX").split("|") if f]
# Filtro IMAP para quedarse solo con los correos de wantlist de Discogs: al leer
# de INBOX hay otros correos (incluidos "Your Cart has changed" de Discogs, que
# también llevan imágenes de i.discogs.com) que no se deben tocar.
DISCOGS_FROM = os.environ.get("DISCOGS_FROM", "noreply@discogs.com")
DISCOGS_SUBJECT = os.environ.get("DISCOGS_SUBJECT", "Wantlist")

TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN") or os.environ.get("ADMIN_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID") or os.environ.get("ADMIN_CHAT_ID", "")

logging.basicConfig(level=logging.INFO, format="[%(asctime)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
log = logging.getLogger(__name__)


def decode_subject(raw):
    parts = decode_header(raw or "")
    out = ""
    for text, enc in parts:
        out += text.decode(enc or "utf-8", errors="replace") if isinstance(text, bytes) else text
    return out


def select_folder(m, folder):
    typ, _ = m.select(folder)
    if typ != "OK":
        typ, _ = m.select('"' + folder + '"')
    return typ


def get_html_body(msg):
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() == "text/html":
                return part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8", errors="replace")
        return None
    if msg.get_content_type() == "text/html":
        return msg.get_payload(decode=True).decode(msg.get_content_charset() or "utf-8", errors="replace")
    return None


def parse_wantlist_email(html):
    """Extrae los ítems en oferta de un correo de notificación de wantlist de Discogs."""
    soup = BeautifulSoup(html, "html.parser")
    items = []
    for img in soup.find_all("img", src=lambda s: s and "i.discogs.com" in s):
        title = img.get("alt", "").strip()
        img_col = img.find_parent("div", class_="hse-column")
        if img_col is None:
            continue
        info_col = img_col.find_next_sibling("div", class_="hse-column")
        if info_col is None:
            continue
        links = info_col.find_all("a")
        listing_url = links[0]["href"] if links else None
        fields = [f.strip() for f in info_col.get_text("|", strip=True).split("|") if f.strip()]

        item = {
            "title": title, "url": listing_url, "artist": None, "media": None,
            "sleeve": None, "ships_from": None, "seller": None, "rating": None, "price": None,
        }
        seller_next = False
        for f in fields:
            if f == title or f in ("Add to cart", "View all new Wantlist items"):
                continue
            if f.startswith("Media:"):
                item["media"] = f.split(":", 1)[1].strip()
            elif f.startswith("Sleeve:"):
                item["sleeve"] = f.split(":", 1)[1].strip()
            elif f.startswith("Ships from:"):
                item["ships_from"] = f.split(":", 1)[1].strip()
            elif f == "Seller:":
                seller_next = True
            elif seller_next:
                item["seller"] = f
                seller_next = False
            elif f.startswith("Seller Rating:"):
                item["rating"] = f.split(":", 1)[1].strip()
            elif f.startswith(("€", "$")) or "EUR" in f or "USD" in f:
                item["price"] = f
            elif item["artist"] is None:
                item["artist"] = f
        if item["url"]:
            items.append(item)
    return items


def format_item_message(item):
    lines = [f"🛒 Nueva oferta en tu wantlist de Discogs"]
    header = item["title"] if not item["artist"] else f"{item['artist']} - {item['title']}"
    lines.append(f"💿 {header}")
    cond = " | ".join(p for p in (
        f"Media: {item['media']}" if item["media"] else None,
        f"Sleeve: {item['sleeve']}" if item["sleeve"] else None,
    ) if p)
    if cond:
        lines.append(cond)
    if item["ships_from"]:
        lines.append(f"📍 Envía desde: {item['ships_from']}")
    if item["seller"]:
        seller_line = f"👤 Vendedor: {item['seller']}"
        if item["rating"]:
            seller_line += f" ({item['rating']})"
        lines.append(seller_line)
    if item["price"]:
        lines.append(f"💰 {item['price']}")
    lines.append(item["url"])
    return "\n".join(lines)


def send_telegram(text):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        log.error("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID no configurados")
        return False
    resp = requests.post(
        f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage",
        json={"chat_id": TELEGRAM_CHAT_ID, "text": text, "disable_web_page_preview": False},
        timeout=15,
    )
    if resp.status_code != 200:
        log.error("Telegram HTTP %s: %s", resp.status_code, resp.text)
        return False
    return True


def process_folder(m, folder, dry_run):
    """Devuelve el nº de ítems enviados, o None si la carpeta no existe."""
    typ = select_folder(m, folder)
    if typ != "OK":
        log.warning("No se pudo seleccionar la carpeta %s", folder)
        return None

    typ, data = m.search(None, "UNSEEN", "FROM", f'"{DISCOGS_FROM}"', "SUBJECT", f'"{DISCOGS_SUBJECT}"')
    if typ != "OK" or not data[0]:
        log.info("%s: sin correos nuevos", folder)
        return 0

    ids = data[0].split()
    log.info("%s: %d correo(s) nuevo(s)", folder, len(ids))
    sent = 0
    for msg_id in ids:
        # BODY.PEEK[] (a diferencia de RFC822/BODY[]) no marca \Seen como
        # efecto secundario del fetch -- sin esto, un fallo de envío hace
        # que el correo se dé por leído igualmente y no se reintente.
        typ, msgdata = m.fetch(msg_id, "(BODY.PEEK[])")
        if typ != "OK" or not msgdata or not msgdata[0]:
            log.warning("No se pudo leer el mensaje %s en %s", msg_id, folder)
            continue
        msg = message_from_bytes(msgdata[0][1])
        subject = decode_subject(msg.get("Subject", ""))
        html = get_html_body(msg)
        if not html:
            log.warning("Mensaje sin cuerpo HTML: %s", subject)
            continue

        items = parse_wantlist_email(html)
        if not items:
            log.warning("No se detectaron ítems en: %s", subject)
            continue

        ok = True
        for item in items:
            text = format_item_message(item)
            if dry_run:
                print(text)
                print("---")
            else:
                ok = send_telegram(text) and ok

        if ok:
            sent += len(items)
            if not dry_run:
                m.store(msg_id, "+FLAGS", "\\Seen")
        else:
            log.error("Fallo enviando ítems del mensaje %s (%s); se deja como no leído", msg_id, subject)

    return sent


def _leer_fallos():
    try:
        return int(IMAP_FALLOS_FILE.read_text().strip() or 0)
    except (OSError, ValueError):
        return 0


def _guardar_fallos(n):
    try:
        if n:
            IMAP_FALLOS_FILE.parent.mkdir(parents=True, exist_ok=True)
            IMAP_FALLOS_FILE.write_text(f"{n}\n")
        else:
            IMAP_FALLOS_FILE.unlink(missing_ok=True)
    except OSError as e:
        log.warning("No se pudo guardar el contador de fallos IMAP: %s", e)


def _motivo(e):
    """Causa legible sin «Error»/«Errno», que ofelia-avisos cuenta como error."""
    texto = f"{type(e).__name__}: {e}"
    texto = re.sub(r"\[errno -?\d+\]\s*", "", texto, flags=re.I)
    return re.sub(r"error\b", "", texto, flags=re.I).strip()


def conectar_imap():
    """Conecta y hace LOGIN, con reintentos ante problemas de red.

    Devuelve la conexión, o None si el servidor no ha respondido en ningún
    intento. Un LOGIN rechazado (credenciales) no se reintenta: lanza.
    """
    for intento in range(1, IMAP_REINTENTOS + 1):
        m = None
        try:
            m = IMAP4_SSL(IMAP_SERVER, IMAP_PORT, timeout=IMAP_TIMEOUT)
            m.login(IMAP_EMAIL, IMAP_PASSWORD)
            return m
        except (OSError, IMAP4.abort) as e:
            # OSError cubre timeout, DNS, conexión rechazada y SSL; IMAP4.abort,
            # el «socket error: EOF» del LOGIN. Sin la palabra «error» en el
            # mensaje: ofelia-avisos la marcaría ⚠️.
            log.info("IMAP %s:%s no responde (intento %d/%d): %s",
                     IMAP_SERVER, IMAP_PORT, intento, IMAP_REINTENTOS, _motivo(e))
            if m is not None:
                try:
                    m.shutdown()
                except Exception:
                    pass
            if intento < IMAP_REINTENTOS:
                time.sleep(IMAP_ESPERA)
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="No envía a Telegram ni marca como leído; imprime por stdout")
    args = parser.parse_args()

    if not IMAP_FOLDERS:
        log.error("IMAP_FOLDERS no configurado")
        sys.exit(1)

    m = conectar_imap()
    if m is None:
        fallos = _leer_fallos() + 1
        _guardar_fallos(fallos)
        if fallos >= IMAP_MAX_FALLOS:
            log.error("IMAP %s:%s sin conexión en %d pasadas seguidas", IMAP_SERVER, IMAP_PORT, fallos)
            sys.exit(1)
        log.info("IMAP sin conexión (%d/%d pasadas seguidas); se reintenta en la próxima", fallos, IMAP_MAX_FALLOS)
        return
    _guardar_fallos(0)

    total = 0
    ok_folders = 0
    try:
        for folder in IMAP_FOLDERS:
            n = process_folder(m, folder, args.dry_run)
            if n is not None:
                ok_folders += 1
                total += n
    finally:
        m.logout()

    log.info("Total ítems procesados: %d", total)
    if not ok_folders:
        # Ninguna carpeta existe: fallar en voz alta en vez de terminar "bien"
        # sin procesar nada (pasó cuando desaparecieron las carpetas Musica.*).
        log.error("Ninguna carpeta de IMAP_FOLDERS existe en el buzón: %s", IMAP_FOLDERS)
        sys.exit(1)


if __name__ == "__main__":
    main()
