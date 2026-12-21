"""Secure Telegram Mini App API and static page routes."""
import hashlib
import html
import hmac
import json
import time
from threading import Lock
from pathlib import Path
from urllib.parse import parse_qsl
from urllib.request import Request, urlopen

from flask import Blueprint, jsonify, request, send_from_directory

from shared import (
    ADMIN_ID, ADMINS, TOKEN, get_lang, is_banned, BOT_USERNAME,
)
import extras
import movie_catalog

miniapp = Blueprint("miniapp", __name__)
STATIC_DIR = Path(__file__).resolve().parent / "static"
_anonymous_lock = Lock()
_anonymous_last_submit = {}


def validate_init_data(init_data: str, bot_token: str, max_age: int = 86400):
    """Validate Telegram.WebApp.initData and return its signed user object."""
    if not init_data or not bot_token:
        return None
    try:
        pairs = parse_qsl(init_data, keep_blank_values=True, strict_parsing=True)
        fields = dict(pairs)
        if len(fields) != len(pairs):
            return None
        received_hash = fields.pop("hash", None)
        if not received_hash:
            return None

        data_check_string = "\n".join(
            f"{key}={value}" for key, value in sorted(fields.items())
        )
        secret_key = hmac.new(
            b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256
        ).digest()
        calculated_hash = hmac.new(
            secret_key, data_check_string.encode("utf-8"), hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(calculated_hash, received_hash):
            return None

        auth_date = int(fields.get("auth_date", "0"))
        now = int(time.time())
        if auth_date > now + 60 or now - auth_date > max_age:
            return None
        user = json.loads(fields.get("user", "{}"))
        if not isinstance(user, dict) or not isinstance(user.get("id"), int):
            return None
        return user
    except (TypeError, ValueError, json.JSONDecodeError):
        return None


@miniapp.get("/miniapp")
def miniapp_page():
    return send_from_directory(STATIC_DIR, "miniapp.html")


@miniapp.post("/api/miniapp/me")
def miniapp_me():
    payload = request.get_json(silent=True) or {}
    if not isinstance(payload, dict):
        return jsonify({"error": "So‘rov formati noto‘g‘ri."}), 400
    init_data = payload.get("initData", "")
    if not init_data:
        return jsonify({
            "error": "Telegram tasdiqlash ma’lumoti kelmadi. Ilovani bot xabaridagi 🚀 Ilovani ochish tugmasidan oching."
        }), 401
    user = validate_init_data(init_data, TOKEN)
    if not user:
        return jsonify({
            "error": "Telegram tasdiqlash imzosi mos kelmadi. Render’dagi BOT_TOKEN aynan shu bot tokeni ekanini tekshirib, xizmatni qayta deploy qiling."
        }), 401

    user_id = user["id"]
    if is_banned(user_id):
        return jsonify({"error": "Botdan foydalanish huquqingiz cheklangan."}), 403

    limit = extras.daily_limit_for(user_id)
    used = extras.downloads_today(user_id)
    profile = {
        "id": user_id,
        "first_name": user.get("first_name", "Foydalanuvchi"),
        "last_name": user.get("last_name", ""),
        "username": user.get("username"),
        "language_code": user.get("language_code", get_lang(user_id)),
        "is_premium": bool(user.get("is_premium", False)),
    }
    response = jsonify({
        "profile": profile,
        "bot_username": BOT_USERNAME,
        "referrals": extras.REFERRAL_COUNTS.get(user_id, 0),
        "downloads_today": used,
        "daily_limit": limit,
        "downloads_remaining": None if limit is None else max(0, limit - used),
        "is_admin": user_id == ADMIN_ID or user_id in ADMINS,
    })
    response.headers["Cache-Control"] = "no-store"
    return response


@miniapp.post("/api/miniapp/catalog")
def miniapp_catalog():
    payload = request.get_json(silent=True) or {}
    if not isinstance(payload, dict):
        return jsonify({"error": "So‘rov formati noto‘g‘ri."}), 400
    user = validate_init_data(payload.get("initData", ""), TOKEN)
    if not user:
        return jsonify({"error": "Telegram hisobini tasdiqlab bo‘lmadi."}), 401
    if is_banned(user["id"]):
        return jsonify({"error": "Botdan foydalanish huquqingiz cheklangan."}), 403

    category = payload.get("category")
    if category is not None and not isinstance(category, str):
        return jsonify({"error": "Kategoriya noto‘g‘ri."}), 400
    movies = movie_catalog.list_movies(category or None)
    response = jsonify({
        "categories": movie_catalog.categories(),
        "bot_username": BOT_USERNAME,
        "movies": [
            {
                "code": movie["code"],
                "title": movie["title"],
                "category": movie["category"],
                "description": movie.get("description", ""),
            }
            for movie in movies
        ],
    })
    response.headers["Cache-Control"] = "no-store"
    return response


@miniapp.post("/api/miniapp/anonymous")
def miniapp_anonymous_submit():
    payload = request.get_json(silent=True) or {}
    if not isinstance(payload, dict):
        return jsonify({"error": "So‘rov formati noto‘g‘ri."}), 400
    user = validate_init_data(payload.get("initData", ""), TOKEN)
    if not user:
        return jsonify({"error": "Telegram hisobi tasdiqlanmadi."}), 401
    user_id = user["id"]
    if is_banned(user_id):
        return jsonify({"error": "Botdan foydalanish huquqingiz cheklangan."}), 403

    kind = payload.get("kind")
    text = payload.get("text")
    if kind not in ("Savol", "Hikoya") or not isinstance(text, str):
        return jsonify({"error": "Murojaat turi yoki matni noto‘g‘ri."}), 400
    text = text.strip()
    if len(text) < 5 or len(text) > 1200:
        return jsonify({"error": "Matn 5–1200 belgi oralig‘ida bo‘lsin."}), 400

    now = time.time()
    with _anonymous_lock:
        last_submit = _anonymous_last_submit.get(user_id, 0)
        if now - last_submit < 60:
            return jsonify({"error": "Yangi murojaat yuborishdan oldin bir daqiqa kuting."}), 429
        _anonymous_last_submit[user_id] = now
        if len(_anonymous_last_submit) > 5000:
            cutoff = now - 3600
            for old_user_id, submitted_at in list(_anonymous_last_submit.items()):
                if submitted_at < cutoff:
                    _anonymous_last_submit.pop(old_user_id, None)

    safe_text = html.escape(text)
    delivered = 0
    for admin_id in ADMINS:
        body = json.dumps({
            "chat_id": admin_id,
            "text": f"💌 <b>Anonim {kind.lower()} · moderatsiyaga</b>\n\n{safe_text}",
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }).encode("utf-8")
        req = Request(
            f"https://api.telegram.org/bot{TOKEN}/sendMessage",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urlopen(req, timeout=8) as response:
                telegram_result = json.loads(response.read().decode("utf-8"))
            if telegram_result.get("ok"):
                delivered += 1
        except Exception as exc:
            print(f"Anonim murojaat moderatorga yuborilmadi: {exc}")

    if not delivered:
        return jsonify({"error": "Moderatorlarga yetkazib bo‘lmadi. Keyinroq urinib ko‘ring."}), 503
    return jsonify({"ok": True, "message": "Murojaat moderatorlarga anonim tarzda yuborildi."})




