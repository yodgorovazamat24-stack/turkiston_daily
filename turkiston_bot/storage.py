"""
storage.py - ma'lumotlarni Telegram'da saqlash (Render bepul tarifi uchun).

Bepul Render'da disk vaqtinchalik: har restart/uyqudan keyin fayllar o'chadi.
Shuning uchun barcha JSON fayllar bitta hujjatga yig'ilib, asosiy adminning bot bilan
chatida qadalgan (pin) xabarda turadi va o'zgarganda o'sha xabarning o'zi yangilanadi.

restore() shared.py import qilinishidan OLDIN chaqirilishi shart (u fayllarni importda o'qiydi).
"""
import asyncio
import hashlib
import json
import os
import time
import urllib.error
import urllib.request
import uuid

from dotenv import load_dotenv

load_dotenv()

BACKUP_NAME = "turkiston_data.json"
DATA_FILES = (
    "users.json", "banned.json", "languages.json", "referrals.json",
    "bot_settings.json", "movies.json", "stats.json",
)
CAPTION = "💾 Bot ma'lumotlari bazasi. Bu xabarni o'chirmang va qadashdan olmang."
CHECK_EVERY = 10  # soniya

DATA_DIR = os.environ.get("DATA_DIR", ".")
# Faqat Render'da yoqiladi; lokal ishga tushirish asosiy bazani o'zgartirmaydi.
ENABLED = bool(os.environ.get("RENDER_EXTERNAL_URL"))

_last_hash = None


def _token() -> str:
    return os.environ["BOT_TOKEN"].strip()


def _admin_id() -> int:
    return int(os.environ.get("ADMIN_ID", "5144043830"))


def _api(method: str, fields: dict, document: bytes | None = None) -> dict:
    boundary = uuid.uuid4().hex
    parts = []
    for name, value in fields.items():
        value = value if isinstance(value, str) else json.dumps(value)
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
        )
    if document is not None:
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="document"; '
            f'filename="{BACKUP_NAME}"\r\nContent-Type: application/json\r\n\r\n'.encode()
            + document + b"\r\n"
        )
    parts.append(f"--{boundary}--\r\n".encode())
    request = urllib.request.Request(
        f"https://api.telegram.org/bot{_token()}/{method}",
        data=b"".join(parts),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)["result"]
    except urllib.error.HTTPError as exc:
        # URL ichida token bor, shuning uchun faqat Telegram izohini ko'rsatamiz
        try:
            detail = json.loads(exc.read()).get("description", "")
        except ValueError:
            detail = ""
        raise RuntimeError(f"{method}: {exc.code} {detail}") from None


def _find_backup():
    """Qadalgan xabar bizning baza bo'lsa, uni qaytaradi."""
    pinned = _api("getChat", {"chat_id": _admin_id()}).get("pinned_message") or {}
    if (pinned.get("document") or {}).get("file_name") == BACKUP_NAME:
        return pinned
    return None


def _collect() -> bytes:
    data = {}
    for name in DATA_FILES:
        try:
            with open(os.path.join(DATA_DIR, name), encoding="utf-8") as file:
                data[name] = json.load(file)
        except FileNotFoundError:
            continue
    return json.dumps(data, ensure_ascii=False, sort_keys=True).encode("utf-8")


def _restore_once() -> bool:
    message = _find_backup()
    if not message:
        return False
    info = _api("getFile", {"file_id": message["document"]["file_id"]})
    url = f"https://api.telegram.org/file/bot{_token()}/{info['file_path']}"
    with urllib.request.urlopen(url, timeout=30) as response:
        data = json.load(response)
    os.makedirs(DATA_DIR, exist_ok=True)
    for name, content in data.items():
        if name in DATA_FILES:
            with open(os.path.join(DATA_DIR, name), "w", encoding="utf-8") as file:
                json.dump(content, file, ensure_ascii=False)
    return True


def restore():
    """Bazani tiklaydi. Tiklab bo'lmasa bot to'xtaydi: bo'sh baza eskisini bosib ketmasin."""
    global _last_hash
    if not ENABLED or not os.environ.get("BOT_TOKEN"):
        return
    for attempt in range(5):
        try:
            found = _restore_once()
            _last_hash = hashlib.sha256(_collect()).hexdigest()
            print("Baza Telegram'dan tiklandi." if found else "Saqlangan baza yo'q, yangisi ochiladi.")
            return
        except Exception as exc:
            print(f"Bazani tiklashda xatolik ({attempt + 1}/5): {type(exc).__name__}: {exc}")
            time.sleep(2 ** attempt)
    raise RuntimeError("Bazani Telegram'dan tiklab bo'lmadi; ma'lumot yo'qolmasligi uchun bot to'xtatildi.")


def save_if_changed():
    global _last_hash
    if not ENABLED:
        return
    payload = _collect()
    digest = hashlib.sha256(payload).hexdigest()
    if digest == _last_hash:
        return
    current = _find_backup()
    if current:
        _api("editMessageMedia", {
            "chat_id": _admin_id(),
            "message_id": current["message_id"],
            "media": {"type": "document", "media": "attach://document", "caption": CAPTION},
        }, payload)
    else:
        sent = _api("sendDocument", {
            "chat_id": _admin_id(), "caption": CAPTION, "disable_notification": True,
        }, payload)
        _api("pinChatMessage", {
            "chat_id": _admin_id(), "message_id": sent["message_id"], "disable_notification": True,
        })
    _last_hash = digest


async def autosave_loop():
    while True:
        await asyncio.sleep(CHECK_EVERY)
        try:
            await asyncio.to_thread(save_if_changed)
        except Exception as exc:
            print(f"Bazani saqlashda xatolik: {type(exc).__name__}: {exc}")
