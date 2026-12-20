"""Bepul hostingda (Render Free) doimiy ishlash uchun yordamchi vositalar.

1. keepalive_loop - xizmat 15 daqiqa jim qolib uxlab qolmasligi uchun o'ziga vaqti-vaqti bilan so'rov yuboradi.
2. Zaxira nusxa - Render Free'da disk yo'q, shuning uchun SQLite bazasi siqilib, adminning
   Telegram chatiga hujjat sifatida yuboriladi va biriktiriladi (pin). Xizmat qayta ishga tushganda
   baza bo'sh bo'lsa, shu hujjatdan avtomatik tiklanadi.
"""
import asyncio
import gzip
import hashlib
import json
import logging
import os
import sqlite3
import tempfile
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from database import DB_NAME

try:
    from aiogram.exceptions import TelegramAPIError
    from aiogram.types import BufferedInputFile, InputMediaDocument
except ImportError:  # aiogram o'rnatilmagan bo'lsa ham ilova ishlayveradi
    TelegramAPIError = Exception
    BufferedInputFile = InputMediaDocument = None

API = "https://api.telegram.org"
BACKUP_FILENAME = "turkiston_daily_backup.db.gz"
MAX_BACKUP_BYTES = 19 * 1024 * 1024  # Telegram getFile 20 MB gacha yuklab beradi
LOCAL_TZ = timezone(timedelta(hours=5))

_state = {"message_id": None, "sha": None, "last_ok": None, "last_error": None, "users": None}


def status():
    return dict(_state)


# ---------------------------------------------------------------- umumiy


def _api(token, method, payload=None, timeout=30):
    request = urllib.request.Request(
        f"{API}/bot{token}/{method}",
        data=json.dumps(payload or {}).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        data = json.load(response)
    if not data.get("ok"):
        raise RuntimeError(f"Telegram {method}: {data.get('description', 'xato')}")
    return data["result"]


def _is_backup_document(message):
    document = (message or {}).get("document") or {}
    return str(document.get("file_name", "")).startswith("turkiston_daily_backup")


def db_users_count(path=DB_NAME):
    """Bazadagi foydalanuvchilar soni; baza yo'q yoki bo'sh bo'lsa 0."""
    file = Path(path)
    if not file.exists() or file.stat().st_size == 0:
        return 0
    try:
        connection = sqlite3.connect(f"file:{file}?mode=ro", uri=True, timeout=5)
        try:
            return connection.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        finally:
            connection.close()
    except sqlite3.Error:
        return 0


# ---------------------------------------------------------------- tiklash


def restore_from_telegram(token, chat_id):
    """Baza bo'sh bo'lsa, biriktirilgan zaxira hujjatdan tiklaydi. init_db() dan OLDIN chaqiriladi."""
    if db_users_count() > 0:
        return False
    try:
        chat = _api(token, "getChat", {"chat_id": chat_id})
        pinned = chat.get("pinned_message")
        if not _is_backup_document(pinned):
            logging.info("Tiklash uchun zaxira nusxa topilmadi (yangi o'rnatish).")
            return False
        file_info = _api(token, "getFile", {"file_id": pinned["document"]["file_id"]})
        with urllib.request.urlopen(f"{API}/file/bot{token}/{file_info['file_path']}", timeout=90) as response:
            raw = gzip.decompress(response.read())

        target = Path(DB_NAME)
        target.parent.mkdir(parents=True, exist_ok=True)
        temp = target.with_name(target.name + ".restore")
        temp.write_bytes(raw)
        check = sqlite3.connect(temp)
        try:
            healthy = check.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            users = check.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        finally:
            check.close()
        if not healthy or users == 0:
            temp.unlink(missing_ok=True)
            logging.error("Zaxira nusxa buzuq yoki bo'sh, tiklanmadi.")
            return False
        for suffix in ("-wal", "-shm"):
            Path(str(target) + suffix).unlink(missing_ok=True)
        os.replace(temp, target)
        _state.update(message_id=pinned["message_id"], sha=hashlib.sha256(raw).hexdigest(), users=users)
        logging.info("Baza Telegram zaxirasidan tiklandi: %s foydalanuvchi.", users)
        return True
    except Exception as error:
        logging.warning("Zaxiradan tiklab bo'lmadi: %s", error)
        return False


# ---------------------------------------------------------------- zaxira


def _snapshot():
    """Ishlayotgan bazadan izchil nusxa oladi (SQLite backup API)."""
    descriptor, temp_path = tempfile.mkstemp(suffix=".db")
    os.close(descriptor)
    try:
        source = sqlite3.connect(DB_NAME, timeout=10)
        destination = sqlite3.connect(temp_path)
        try:
            source.backup(destination)
            users = destination.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        finally:
            destination.close()
            source.close()
        return Path(temp_path).read_bytes(), users
    finally:
        Path(temp_path).unlink(missing_ok=True)


async def _find_backup_message(bot, chat_id):
    try:
        chat = await bot.get_chat(chat_id)
        pinned = chat.pinned_message
        if pinned and pinned.document and str(pinned.document.file_name or "").startswith("turkiston_daily_backup"):
            return pinned.message_id
    except TelegramAPIError:
        pass
    return None


async def backup_now(bot, chat_id, force=False):
    """Zaxira nusxani yuboradi. Natija: 'saved', 'unchanged' yoki 'empty'."""
    raw, users = await asyncio.to_thread(_snapshot)
    if users == 0:
        return "empty"  # bo'sh bazani mavjud zaxira ustiga yozib yubormaymiz
    sha = hashlib.sha256(raw).hexdigest()
    if not force and sha == _state["sha"]:
        return "unchanged"
    blob = await asyncio.to_thread(gzip.compress, raw, 6, mtime=0)
    if len(blob) > MAX_BACKUP_BYTES:
        _state["last_error"] = "Baza Telegram zaxirasi uchun juda katta"
        raise RuntimeError(_state["last_error"])

    caption = (
        "🗄 Turkiston Daily bazasining zaxira nusxasi\n"
        f"{datetime.now(LOCAL_TZ):%Y-%m-%d %H:%M} · foydalanuvchilar: {users}\n"
        "Bu hujjatni o'chirmang: xizmat qayta ishga tushganda baza shundan tiklanadi."
    )

    def document():
        return BufferedInputFile(blob, filename=BACKUP_FILENAME)

    message_id = _state["message_id"] or await _find_backup_message(bot, chat_id)
    saved = False
    if message_id:
        try:
            await bot.edit_message_media(
                chat_id=chat_id, message_id=message_id,
                media=InputMediaDocument(media=document(), caption=caption),
            )
            saved = True
        except TelegramAPIError as error:
            if "not modified" in str(error).lower():
                saved = True
            else:
                logging.info("Zaxira xabarini yangilab bo'lmadi, yangisi yuboriladi: %s", error)
    if not saved:
        sent = await bot.send_document(chat_id, document(), caption=caption, disable_notification=True)
        message_id = sent.message_id
        try:
            await bot.pin_chat_message(chat_id, message_id, disable_notification=True)
        except TelegramAPIError as error:
            logging.warning("Zaxira xabarini biriktirib bo'lmadi: %s", error)

    _state.update(
        message_id=message_id, sha=sha, users=users, last_error=None,
        last_ok=datetime.now(LOCAL_TZ).isoformat(timespec="seconds"),
    )
    return "saved"


async def backup_loop(bot, chat_id, interval_seconds):
    await asyncio.sleep(min(interval_seconds, 120))
    while True:
        try:
            await backup_now(bot, chat_id)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            if str(error) != _state["last_error"]:
                logging.warning("Zaxira nusxa yuborilmadi: %s", error)
            _state["last_error"] = str(error)
        await asyncio.sleep(interval_seconds)


# ---------------------------------------------------------------- uyg'oq saqlash


def _ping(url):
    with urllib.request.urlopen(url, timeout=20) as response:
        response.read(64)


async def keepalive_loop(base_url, interval_seconds=600):
    """Render Free 15 daqiqa kiruvchi so'rov bo'lmasa uxlatadi; o'z manziliga so'rov yuborib uyg'oq saqlaymiz."""
    url = base_url.rstrip("/") + "/healthz"
    while True:
        await asyncio.sleep(interval_seconds)
        try:
            await asyncio.to_thread(_ping, url)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            logging.warning("Uyg'oq saqlash so'rovi muvaffaqiyatsiz: %s", error)
