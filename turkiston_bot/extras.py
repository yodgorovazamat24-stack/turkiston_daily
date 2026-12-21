"""
extras.py - qo'shimcha imkoniyatlar (mavjud kodga tegmaydi).

Ichida:
  /stat       - admin statistikasi
  /broadcast  - barcha foydalanuvchilarga xabar yuborish (admin)
  /top        - eng ko'p do'st taklif qilganlar reytingi
  /backup     - ma'lumot fayllarini adminga yuborish
  can_download() / register_download() - kunlik yuklash limiti (bot.py ga ulanadi)

Ulash: bot.py ichida boshqa modullar (ban, referral, ...) import qilingan
joyda, umumiy matn handleridan OLDIN:   import extras
"""
import os
import json
import asyncio
import time
import contextvars
from datetime import date, timedelta
from urllib.parse import quote, urlparse

from aiogram import types, BaseMiddleware
from aiogram.filters import Command
from aiogram.types import (
    FSInputFile, BotCommand, BotCommandScopeDefault, BotCommandScopeChat,
    InlineKeyboardButton, InlineKeyboardMarkup,
)
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter, TelegramBadRequest
from aiogram.client.session.middlewares.base import BaseRequestMiddleware
from aiogram.methods import (
    SendVideo, SendAudio, SendDocument, SendAnimation, SendVoice, CopyMessage,
)

from shared import (
    bot, dp, ADMIN_ID, DATA_DIR, get_lang,
    ALL_USERS, BANNED_USERS, USER_LANG,
    REFERRAL_COUNTS, REFERRED_BY,
    USERS_FILE, BANNED_FILE, LANG_FILE, REFERRALS_FILE, SETTINGS_FILE,
    ADMINS, is_admin,
)

STATS_FILE = os.path.join(DATA_DIR, "stats.json")
DAILY_LIMIT = int(os.environ.get("DAILY_LIMIT", "10"))  # bir kunda nechta video

# ---------------- STATISTIKA FAYLI ----------------
def _load_stats() -> dict:
    if os.path.exists(STATS_FILE):
        try:
            with open(STATS_FILE, "r") as f:
                data = json.load(f)
                data.setdefault("active", {})
                data.setdefault("downloads", {})
                return data
        except Exception as e:
            print(f"Statistikani yuklashda xatolik: {e}")
    return {"active": {}, "downloads": {}}


def _save_stats():
    try:
        tmp = STATS_FILE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(STATS, f)
        os.replace(tmp, STATS_FILE)
    except Exception as e:
        print(f"Statistikani saqlashda xatolik: {e}")


STATS = _load_stats()


def _today() -> str:
    return date.today().isoformat()


def monthly_active_count(days: int = 30) -> int:
    """Oxirgi `days` kun ichida botdan foydalangan noyob foydalanuvchilar soni."""
    cutoff = (date.today() - timedelta(days=days - 1)).isoformat()
    users = set()
    for day, ids in STATS["active"].items():
        if day >= cutoff:
            users.update(ids)
    return len(users)


def _cleanup_old(keep_days: int = 30):
    """Fayl o'sib ketmasligi uchun eski kunlarni o'chiramiz."""
    for key in ("active", "downloads"):
        days = sorted(STATS[key].keys())
        for d in days[:-keep_days]:
            STATS[key].pop(d, None)


# ---------------- FAOLLIKNI KUZATISH ----------------
class ActivityMiddleware(BaseMiddleware):
    """Har bir foydalanuvchi bugun faol bo'lganini yozib boradi."""

    async def __call__(self, handler, event, data):
        user = data.get("event_from_user")
        if user:
            today = _today()
            day = STATS["active"].setdefault(today, [])
            if user.id not in day:
                day.append(user.id)
                _save_stats()
        return await handler(event, data)


dp.update.outer_middleware(ActivityMiddleware())


# ---------------- KUNLIK LIMIT (bot.py ga ulanadi) ----------------
def downloads_today(user_id: int) -> int:
    return STATS["downloads"].get(_today(), {}).get(str(user_id), 0)


# Do'st taklif qilganlar uchun mukofot darajalari: (kerakli takliflar, kunlik limit, belgi)
# limit None = cheksiz. Katta daraja birinchi turadi.
TIERS = [
    (30, None, "👑"),
    (15, 50, "⭐"),
    (5, 25, "🥉"),
]


def get_tier(user_id: int):
    """(kerakli takliflar, kunlik limit, belgi) qaytaradi. Daraja yo'q bo'lsa (0, DAILY_LIMIT, '')."""
    count = REFERRAL_COUNTS.get(user_id, 0)
    for need, limit, badge in TIERS:
        if count >= need:
            return need, limit, badge
    return 0, DAILY_LIMIT, ""


def daily_limit_for(user_id: int):
    """Foydalanuvchining kunlik yuklash limiti (None = cheksiz)."""
    return get_tier(user_id)[1]


def _tier_progress_text(user_id: int) -> str:
    count = REFERRAL_COUNTS.get(user_id, 0)
    for need, limit, badge in reversed(TIERS):  # kichikdan kattagacha
        if count < need:
            perk = "cheksiz yuklash" if limit is None else f"kuniga {limit} ta yuklash"
            return f"🎁 Keyingi imkoniyat ({perk}) uchun yana {need - count} ta do'st kerak"
    return "👑 Siz eng yuqori darajadasiz: cheksiz yuklash!"


def can_download(user_id: int) -> bool:
    if is_admin(user_id):
        return True
    limit = daily_limit_for(user_id)
    return limit is None or downloads_today(user_id) < limit


def register_download(user_id: int):
    day = STATS["downloads"].setdefault(_today(), {})
    day[str(user_id)] = day.get(str(user_id), 0) + 1
    _cleanup_old()
    _save_stats()


LIMIT_TEXTS = {
    "uz": (
        "⚠️ Bugungi yuklash limitingiz tugadi ({limit} ta).\n\n"
        "👥 Do'stlaringizni taklif qilsangiz, limit oshadi: /referal\n"
        "🏆 Reyting va mukofotlar: /top\n\n"
        "Limit ertaga yangilanadi."
    ),
    "ru": (
        "⚠️ Дневной лимит загрузок исчерпан ({limit}).\n\n"
        "👥 Приглашайте друзей, чтобы увеличить лимит: /referal\n"
        "🏆 Рейтинг и награды: /top\n\n"
        "Лимит обновится завтра."
    ),
    "en": (
        "⚠️ You have reached today's download limit ({limit}).\n\n"
        "👥 Invite friends to increase your limit: /referal\n"
        "🏆 Ranking and rewards: /top\n\n"
        "The limit resets tomorrow."
    ),
}
LIMIT_SHORT = {
    "uz": "⚠️ Bugungi limit tugadi ({limit} ta). Do'st taklif qiling: /referal",
    "ru": "⚠️ Дневной лимит исчерпан ({limit}). Пригласите друзей: /referal",
    "en": "⚠️ Daily limit reached ({limit}). Invite friends: /referal",
}


YOUTUBE_TEXTS = {
    "uz": "❌ Afsuski, bu havola qo'llab-quvvatlanmaydi.\nInstagram yoki TikTok havolasini yuboring.",
    "ru": "❌ К сожалению, эта ссылка не поддерживается.\nОтправьте ссылку из Instagram или TikTok.",
    "en": "❌ Sorry, this link is not supported.\nPlease send an Instagram or TikTok link.",
}


def is_youtube(url: str) -> bool:
    """Havola YouTube'ga tegishlimi (youtube.com, youtu.be, music.youtube.com...)."""
    from urllib.parse import urlparse
    try:
        host = (urlparse(url.strip()).hostname or "").lower()
    except Exception:
        return False
    return host in ("youtu.be", "youtube.com") or host.endswith(".youtube.com")


def is_supported_video_url(url: str) -> bool:
    """Only allow the social-video providers advertised by this bot."""
    try:
        parsed = urlparse(url.strip())
        host = (parsed.hostname or "").lower().rstrip(".")
    except (TypeError, ValueError):
        return False
    if parsed.scheme not in ("http", "https"):
        return False
    allowed_domains = ("instagram.com", "instagr.am", "tiktok.com")
    return any(host == domain or host.endswith("." + domain) for domain in allowed_domains)


def youtube_text(user_id: int) -> str:
    return YOUTUBE_TEXTS.get(get_lang(user_id), YOUTUBE_TEXTS["uz"])


def limit_text(user_id: int, short: bool = False) -> str:
    """Limit tugaganda foydalanuvchiga ko'rsatiladigan matn."""
    lang = get_lang(user_id)
    table = LIMIT_SHORT if short else LIMIT_TEXTS
    return table.get(lang, table["uz"]).format(limit=daily_limit_for(user_id))


# ---------------- /stat ----------------
@dp.message(Command("stat"))
async def cmd_stat(message: types.Message):
    if not is_admin(message.from_user.id):
        return

    today = _today()
    active_today = len(STATS["active"].get(today, []))
    week_days = sorted(STATS["active"].keys())[-7:]
    week_users = set()
    for d in week_days:
        week_users.update(STATS["active"][d])

    dl_today = sum(STATS["downloads"].get(today, {}).values())

    lang_count = {}
    for lang in USER_LANG.values():
        lang_count[lang] = lang_count.get(lang, 0) + 1
    langs_text = ", ".join(f"{k}: {v}" for k, v in lang_count.items()) or "yo'q"

    total_refs = sum(REFERRAL_COUNTS.values())

    text = (
        "📊 Bot statistikasi\n\n"
        f"👥 Jami foydalanuvchilar: {len(ALL_USERS)}\n"
        f"🟢 Bugun faol: {active_today}\n"
        f"📅 Oxirgi 7 kunda faol: {len(week_users)}\n"
        f"📆 Oxirgi 30 kunda faol (oylik): {monthly_active_count()}\n"
        f"🚫 Ban qilinganlar: {len(BANNED_USERS)}\n"
        f"📥 Bugungi yuklashlar: {dl_today}\n"
        f"🌐 Tillar: {langs_text}\n"
        f"🔗 Jami takliflar: {total_refs}"
    )
    await message.answer(text)


# ---------------- /broadcast ----------------
@dp.message(Command("broadcast"))
async def cmd_broadcast(message: types.Message):
    """
    Ishlatish:
      1) Istalgan xabarni (rasm, video, matn) yuboring, unga reply qilib /broadcast yozing
      2) yoki:  /broadcast Salom hammaga!
    """
    if not is_admin(message.from_user.id):
        return

    reply = message.reply_to_message
    text_part = (message.text or "").partition(" ")[2].strip()

    if not reply and not text_part:
        await message.answer(
            "Xabarga reply qilib /broadcast yozing yoki:\n/broadcast matn"
        )
        return

    users = list(ALL_USERS)
    await message.answer(f"📤 Yuborish boshlandi: {len(users)} ta foydalanuvchi...")

    token = _NO_BTN.set(True)  # xabar tarqatishda tugmalar qo'shilmasin
    sent = failed = blocked = 0
    for uid in users:
        try:
            if reply:
                await bot.copy_message(
                    chat_id=uid,
                    from_chat_id=reply.chat.id,
                    message_id=reply.message_id,
                )
            else:
                await bot.send_message(uid, text_part)
            sent += 1
        except TelegramRetryAfter as e:
            await asyncio.sleep(e.retry_after + 1)
            try:
                if reply:
                    await bot.copy_message(
                        chat_id=uid,
                        from_chat_id=reply.chat.id,
                        message_id=reply.message_id,
                    )
                else:
                    await bot.send_message(uid, text_part)
                sent += 1
            except Exception:
                failed += 1
        except TelegramForbiddenError:
            blocked += 1  # foydalanuvchi botni bloklagan
        except (TelegramBadRequest, Exception):
            failed += 1
        await asyncio.sleep(0.05)  # Telegram limiti: soniyasiga ~30 xabar

    await message.answer(
        "✅ Yuborish tugadi\n\n"
        f"📨 Yuborildi: {sent}\n"
        f"🚫 Bloklagan: {blocked}\n"
        f"❌ Xato: {failed}"
    )
    _NO_BTN.reset(token)


# ---------------- /top ----------------
@dp.message(Command("top"))
async def cmd_top(message: types.Message):
    ranking = sorted(REFERRAL_COUNTS.items(), key=lambda x: x[1], reverse=True)[:10]
    if not ranking:
        await message.answer("🏆 Hozircha reyting bo'sh. Do'stlaringizni taklif qiling!")
        return

    medals = ["🥇", "🥈", "🥉"]
    lines = ["🏆 Eng ko'p do'st taklif qilganlar:\n"]
    for i, (uid, count) in enumerate(ranking):
        mark = medals[i] if i < 3 else f"{i + 1}."
        masked = f"ID ...{str(uid)[-4:]}"
        me = " (siz)" if uid == message.from_user.id else ""
        badge = get_tier(uid)[2]
        lines.append(f"{mark} {masked}{me} {badge} — {count} ta".replace("  ", " "))

    my_count = REFERRAL_COUNTS.get(message.from_user.id, 0)
    lines.append(f"\n📊 Sizning takliflaringiz: {my_count} ta")

    all_ranked = sorted(REFERRAL_COUNTS.items(), key=lambda x: x[1], reverse=True)
    position = next(
        (i + 1 for i, (u, _) in enumerate(all_ranked) if u == message.from_user.id), None
    )
    if position and my_count > 0:
        lines.append(f"📍 Sizning o'rningiz: {position}")
    lines.append(_tier_progress_text(message.from_user.id))
    lines.append(
        "\n🎁 Mukofotlar:\n"
        f"🥉 5 ta do'st — kuniga 25 ta yuklash\n"
        f"⭐ 15 ta do'st — kuniga 50 ta yuklash\n"
        f"👑 30 ta do'st — cheksiz yuklash\n"
        "\n👥 Do'st taklif qilish: /referal"
    )
    await message.answer("\n".join(lines))


# ---------------- /backup ----------------
@dp.message(Command("backup"))
async def cmd_backup(message: types.Message):
    if not is_admin(message.from_user.id):
        return

    token = _NO_BTN.set(True)  # zaxira fayllariga tugma qo'shilmasin
    sent_any = False
    for path in (
        USERS_FILE, BANNED_FILE, LANG_FILE, REFERRALS_FILE,
        SETTINGS_FILE, os.path.join(DATA_DIR, "movies.json"), STATS_FILE,
    ):
        if os.path.exists(path):
            try:
                await message.answer_document(FSInputFile(path))
                sent_any = True
            except Exception as e:
                await message.answer(f"❌ {os.path.basename(path)} yuborilmadi: {e}")
    _NO_BTN.reset(token)
    if not sent_any:
        await message.answer("Hozircha saqlangan fayllar yo'q.")


# ---------------- BUYRUQLAR MENYUSI ----------------
# Telegramda "/" bosilganda yoki chap pastdagi "Menu" tugmasida ko'rinadi.
PUBLIC_COMMANDS = [
    BotCommand(command="start", description="🏠 Bosh menyu"),
    BotCommand(command="top", description="🏆 Takliflar reytingi"),
    BotCommand(command="referal", description="👥 Do'stlarni taklif qilish"),
]
ADMIN_COMMANDS = [
    BotCommand(command="admin", description="👑 Admin panel"),
    BotCommand(command="stats", description="📊 Batafsil statistika"),
    BotCommand(command="stat", description="📊 Statistika"),
    BotCommand(command="reklama", description="📨 Rasm/video bilan xabar yuborish"),
    BotCommand(command="broadcast", description="📤 Xabar tarqatish"),
    BotCommand(command="ban", description="🚫 Foydalanuvchini bloklash"),
    BotCommand(command="unban", description="✅ Ban'dan chiqarish"),
    BotCommand(command="banlar", description="📋 Ban ro'yxati"),
    BotCommand(command="backup", description="💾 Ma'lumotlar nusxasi"),
]


def _merge_commands(existing, extra):
    """Mavjud buyruqlarni saqlab, yangilarini qo'shadi (takrorlanmaydi)."""
    names = {c.command for c in existing}
    return list(existing) + [c for c in extra if c.command not in names]


async def setup_admin_chat_commands(admin_id: int):
    """Show admin commands immediately after an admin is appointed."""
    public = _merge_commands(
        await bot.get_my_commands(scope=BotCommandScopeDefault()), PUBLIC_COMMANDS
    )
    await bot.set_my_commands(
        _merge_commands(public, ADMIN_COMMANDS),
        scope=BotCommandScopeChat(chat_id=admin_id),
    )


async def setup_menu():
    """Bot ishga tushganda buyruqlar menyusini o'rnatadi."""
    try:
        current = await bot.get_my_commands(scope=BotCommandScopeDefault())
        public = _merge_commands(current, PUBLIC_COMMANDS)
        await bot.set_my_commands(public, scope=BotCommandScopeDefault())

        # Admin uchun qo'shimcha buyruqlar faqat admin chatida ko'rinadi
        admin_list = _merge_commands(public, ADMIN_COMMANDS)
        for admin_id in ADMINS:
            await bot.set_my_commands(
                admin_list, scope=BotCommandScopeChat(chat_id=admin_id)
            )
    except Exception as e:
        print(f"Buyruqlar menyusini o'rnatishda xatolik: {e}")


dp.startup.register(setup_menu)


# ---------------- BOT PROFILI (BIO): QISQACHA MA'LUMOT + FOYDALANUVCHILAR SONI ----------------
# Telegramda bot nomi ostidagi "oylik foydalanuvchi" yozuvini Telegramning o'zi hisoblaydi va uni
# o'zgartirib bo'lmaydi. Shuning uchun son bot "bio" qismiga (qisqa tavsif) yoziladi va har soatda yangilanadi.
#   USERS_COUNT_MODE = monthly  -> oxirgi 30 kunda faol bo'lganlar (standart)
#   USERS_COUNT_MODE = total    -> botni boshlagan barcha foydalanuvchilar
USERS_COUNT_MODE = os.environ.get("USERS_COUNT_MODE", "monthly").lower()

PROFILE_HEAD = {
    "uz": "🎬 Kino, TV va bolalar o‘yinlari",
    "ru": "🎬 Кино, ТВ и игры для детей",
    "en": "🎬 Movies, TV & kids' games",
}
PROFILE_LABELS = {
    "monthly": {"uz": "oylik foydalanuvchi", "ru": "пользователей в месяц", "en": "monthly users"},
    "total": {"uz": "foydalanuvchi", "ru": "пользователей", "en": "users"},
}
# Botni birinchi marta ochganda ("Bu bot nima qila oladi?") ko'rinadigan matn, 512 belgigacha
PROFILE_DESCRIPTION = {
    "uz": (
        "🎬 Turkiston Mini App: kino, rasmiy TV, bolalar o‘yinlari,"
        " musiqa, kitoblar, PDF, yo‘l viktorinasi, reja va xarajatlar.\n\n"
        "🎞 Kategoriyali kino katalogi va rasmiy TV sahifalari\n"
        "🧠 Hisoblash, xotira, yo‘l qoidalari va Mafia davra o‘yini\n"
        "💌 Moderatsiyaga anonim savol/hikoya yuborish\n"
        "📚 Ochiq kitoblar, qurilmadagi PDF, reja, xarajat va taom tavsiyasi\n"
        "📥 Instagram/TikTok, 🎵 musiqa, referal va ixtiyoriy Stars yordami\n\n"
        "Mini ilovani ochish uchun /start bosing."
    ),
    "ru": (
        "🎬 Turkiston Mini App: кино, официальное ТВ, детские игры, музыка,"
        " книги, PDF, ПДД, планы и расходы.\n\n"
        "🎞 Каталог фильмов и страницы официальных ТВ-эфиров\n"
        "🧠 Счёт, память, ПДД и настольная Mafia\n"
        "💌 Анонимные вопросы/истории на модерацию\n"
        "📚 Открытые книги, PDF на устройстве, планы, расходы и идеи блюд\n"
        "📥 Instagram/TikTok, 🎵 музыка, рефералы и Stars-поддержка\n\n"
        "Нажмите /start, чтобы открыть мини-приложение."
    ),
    "en": (
        "🎬 Turkiston Mini App: movies, official TV, kids’ games, music, books,"
        " PDF, road quiz, planner and expenses.\n\n"
        "🎞 Categorized movie catalog and official TV pages\n"
        "🧠 Math, memory, road-safety quiz and pass-and-play Mafia\n"
        "💌 Anonymous moderated questions/stories\n"
        "📚 Open books, local PDF viewer, planner, expenses and meal ideas\n"
        "📥 Instagram/TikTok, 🎵 music, referrals and optional Stars support\n\n"
        "Press /start to open the Mini App."
    ),
}

_PROFILE_LAST = {"t": 0.0}


def _users_count() -> int:
    return len(ALL_USERS) if USERS_COUNT_MODE == "total" else monthly_active_count()


async def update_bot_profile(force: bool = False):
    """Bot bio'sini yangilaydi. force=False bo'lsa, soatiga ko'pi bilan bir marta."""
    now = time.time()
    if not force and now - _PROFILE_LAST["t"] < 3600:
        return
    _PROFILE_LAST["t"] = now

    mode = "total" if USERS_COUNT_MODE == "total" else "monthly"
    count = f"{_users_count():,}".replace(",", " ")
    try:
        for lang in ("uz", "ru", "en"):
            code = None if lang == "uz" else lang  # uz = standart til
            short = f"{PROFILE_HEAD[lang]} | 👥 {count} {PROFILE_LABELS[mode][lang]}"
            await bot.set_my_short_description(short_description=short[:120], language_code=code)
            await bot.set_my_description(description=PROFILE_DESCRIPTION[lang][:512], language_code=code)
    except Exception as e:
        print(f"Bot profilini yangilashda xatolik: {e}")


async def _profile_loop():
    while True:
        try:
            await update_bot_profile(force=True)
        except Exception as e:
            print(f"Profil yangilash siklida xatolik: {e}")
        await asyncio.sleep(3600)


_profile_task = None


async def start_profile_updater():
    global _profile_task
    _profile_task = asyncio.create_task(_profile_loop())


dp.startup.register(start_profile_updater)


# ---------------- TUGMALAR: GURUHGA QO'SHISH + DO'STLARNI TAKLIF QILISH ----------------
# Bot video, audio, fayl yoki kino yuborganda, xabar tagiga avtomatik ikkita tugma qo'shadi.
# bot.py dagi handlerlarni o'zgartirish shart emas.

# Taklif havolasidagi ?start= qiymatining boshlanishi.
# MUHIM: referral.py dagi havola formatiga mos bo'lishi kerak.
#   referral.py havolasi  ...?start=ref_12345  bo'lsa  ->  "ref_"
#   referral.py havolasi  ...?start=12345      bo'lsa  ->  ""
REF_PREFIX = os.environ.get("REF_PREFIX", "")  # referral.py havolasi: ?start=<ID>, prefikssiz

SHARE_TEXTS = {
    "uz": "🎬 Kinolar, video va qo'shiqlar yuklab beradigan zo'r bot!",
    "ru": "🎬 Отличный бот: фильмы, видео и музыка!",
    "en": "🎬 Great bot for movies, videos and music!",
}
BUTTON_TEXTS = {
    "uz": ("➕ Guruhga qo'shish", "👥 Do'stlarni taklif qilish"),
    "ru": ("➕ Добавить в группу", "👥 Пригласить друзей"),
    "en": ("➕ Add to group", "👥 Invite friends"),
}

# True bo'lsa, shu vazifa ichida yuboriladigan xabarlarga tugma qo'shilmaydi
_NO_BTN = contextvars.ContextVar("no_btn", default=False)

_BTN_METHODS = (SendVideo, SendAudio, SendDocument, SendAnimation, SendVoice, CopyMessage)


async def _build_share_row(chat_id) -> list:
    me = await bot.me()
    username = me.username
    lang = get_lang(chat_id) if isinstance(chat_id, int) else "uz"
    group_text, invite_text = BUTTON_TEXTS.get(lang, BUTTON_TEXTS["uz"])
    share_text = SHARE_TEXTS.get(lang, SHARE_TEXTS["uz"])

    row = [InlineKeyboardButton(
        text=group_text,
        url=f"https://t.me/{username}?startgroup=true",
    )]

    # Shaxsiy havola faqat shaxsiy chatda (chat_id = foydalanuvchi ID, musbat son)
    if isinstance(chat_id, int) and chat_id > 0:
        link = f"https://t.me/{username}?start={REF_PREFIX}{chat_id}"
    else:
        link = f"https://t.me/{username}"
    share_url = f"https://t.me/share/url?url={quote(link, safe='')}&text={quote(share_text, safe='')}"
    row.append(InlineKeyboardButton(text=invite_text, url=share_url))
    return row


class ShareButtonsMiddleware(BaseRequestMiddleware):
    async def __call__(self, make_request, bot, method):
        try:
            if isinstance(method, _BTN_METHODS) and not _NO_BTN.get():
                markup = getattr(method, "reply_markup", None)
                # Faqat tugmasiz yoki inline tugmali xabarlarga qo'shamiz
                if markup is None or isinstance(markup, InlineKeyboardMarkup):
                    row = await _build_share_row(method.chat_id)
                    rows = list(markup.inline_keyboard) if markup else []
                    rows.append(row)
                    method = method.model_copy(
                        update={"reply_markup": InlineKeyboardMarkup(inline_keyboard=rows)}
                    )
        except Exception as e:
            print(f"Tugma qo'shishda xatolik: {e}")
        return await make_request(bot, method)


bot.session.middleware(ShareButtonsMiddleware())
