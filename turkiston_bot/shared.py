import os
import json
from dotenv import load_dotenv
from aiogram import Bot, Dispatcher, types
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    InlineKeyboardMarkup, InlineKeyboardButton,
    ReplyKeyboardMarkup, KeyboardButton,
)
from aiogram.utils.keyboard import InlineKeyboardBuilder

load_dotenv()

# ================= ASOSIY SOZLAMALAR =================
TOKEN = os.environ.get("BOT_TOKEN")
CHANNEL_ID = int(os.environ.get("CHANNEL_ID", "-1004452847162"))
ADMIN_ID = int(os.environ.get("ADMIN_ID", "5144043830"))
ADMIN_USERNAME = "@yodgorov_life"
BOT_USERNAME = os.environ.get("BOT_USERNAME", "turkistonn_bot").strip().lstrip("@")
MINI_APP_URL = (
    os.environ.get("MINI_APP_URL")
    or os.environ.get("RENDER_EXTERNAL_URL", "")
).strip().rstrip("/")
if MINI_APP_URL and not MINI_APP_URL.startswith("https://"):
    print("MINI_APP_URL HTTPS bo‘lishi kerak; Mini App tugmasi ko‘rsatilmaydi.")
    MINI_APP_URL = ""
elif MINI_APP_URL and not MINI_APP_URL.endswith("/miniapp"):
    MINI_APP_URL += "/miniapp"

FEED_CHANNEL_ID = os.environ.get("FEED_CHANNEL_ID")
if FEED_CHANNEL_ID:
    FEED_CHANNEL_ID = int(FEED_CHANNEL_ID)

if not TOKEN:
    raise RuntimeError("BOT_TOKEN muhit o'zgaruvchisi topilmadi! .env faylini tekshiring.")

bot = Bot(token=TOKEN)
dp = Dispatcher(storage=MemoryStorage())

# ================= MA'LUMOTLAR PAPKASI =================
# Render'da Persistent Disk ulanganda DATA_DIR=/data deb belgilang.
# Lokal ishlatilganda joriy papkada saqlanadi.
DATA_DIR = os.environ.get("DATA_DIR", ".")
os.makedirs(DATA_DIR, exist_ok=True)

USERS_FILE = os.path.join(DATA_DIR, "users.json")
BANNED_FILE = os.path.join(DATA_DIR, "banned.json")
LANG_FILE = os.path.join(DATA_DIR, "languages.json")
REFERRALS_FILE = os.path.join(DATA_DIR, "referrals.json")
SETTINGS_FILE = os.path.join(DATA_DIR, "bot_settings.json")


def _load_settings() -> dict:
    defaults = {
        "required_channels": ["@zakafka289", "@zayafka154"],
        "admins": [],
        "subscription_enabled": True,
    }
    try:
        with open(SETTINGS_FILE, "r", encoding="utf-8") as file:
            saved = json.load(file)
        if isinstance(saved, dict):
            defaults["required_channels"] = saved.get("required_channels", defaults["required_channels"])
            defaults["admins"] = saved.get("admins", [])
            defaults["subscription_enabled"] = bool(saved.get("subscription_enabled", True))
    except FileNotFoundError:
        pass
    except (OSError, ValueError, TypeError) as exc:
        print(f"Bot sozlamalarini yuklashda xatolik: {exc}")
    return defaults


_SETTINGS = _load_settings()
_saved_channels = _SETTINGS.get("required_channels")
if not isinstance(_saved_channels, list):
    _saved_channels = ["@zakafka289", "@zayafka154"]
REQUIRED_CHANNELS = [str(channel).strip() for channel in _saved_channels if str(channel).strip()]
SUBSCRIPTION_ENABLED = bool(_SETTINGS.get("subscription_enabled", True))
_saved_admins = _SETTINGS.get("admins")
if not isinstance(_saved_admins, list):
    _saved_admins = []
ADMINS = {int(user_id) for user_id in _saved_admins if str(user_id).isdigit()}
ADMINS.add(ADMIN_ID)


def is_admin(user_id: int) -> bool:
    return user_id == ADMIN_ID or user_id in ADMINS


def is_owner(user_id: int) -> bool:
    """Only the configured primary admin can change bot-wide access/settings."""
    return user_id == ADMIN_ID


def save_settings():
    """Persist admin-managed channel and admin lists."""
    tmp_path = SETTINGS_FILE + ".tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8") as file:
            json.dump({
                "required_channels": REQUIRED_CHANNELS,
                "admins": sorted(user_id for user_id in ADMINS if user_id != ADMIN_ID),
                "subscription_enabled": SUBSCRIPTION_ENABLED,
            }, file, ensure_ascii=False, indent=2)
        os.replace(tmp_path, SETTINGS_FILE)
    except OSError as exc:
        print(f"Bot sozlamalarini saqlashda xatolik: {exc}")


def add_admin(user_id: int):
    ADMINS.add(user_id)
    save_settings()


def remove_admin(user_id: int):
    if user_id != ADMIN_ID:
        ADMINS.discard(user_id)
        save_settings()


def add_required_channel(channel: str):
    channel = channel.strip()
    if channel and channel not in REQUIRED_CHANNELS:
        REQUIRED_CHANNELS.append(channel)
        save_settings()


def remove_required_channel(index: int):
    if 0 <= index < len(REQUIRED_CHANNELS):
        REQUIRED_CHANNELS.pop(index)
        save_settings()


def set_subscription_enabled(enabled: bool):
    global SUBSCRIPTION_ENABLED
    SUBSCRIPTION_ENABLED = bool(enabled)
    save_settings()


def is_subscription_enabled() -> bool:
    return SUBSCRIPTION_ENABLED


def load_users() -> set:
    if os.path.exists(USERS_FILE):
        try:
            with open(USERS_FILE, "r") as f:
                return set(json.load(f))
        except Exception as e:
            print(f"Foydalanuvchilarni yuklashda xatolik: {e}")
    return set()


def save_users():
    try:
        with open(USERS_FILE, "w") as f:
            json.dump(list(ALL_USERS), f)
    except Exception as e:
        print(f"Foydalanuvchilarni saqlashda xatolik: {e}")


ALL_USERS = load_users()


def load_banned() -> set:
    if os.path.exists(BANNED_FILE):
        try:
            with open(BANNED_FILE, "r") as f:
                return set(json.load(f))
        except Exception as e:
            print(f"Ban ro'yxatini yuklashda xatolik: {e}")
    return set()


def save_banned():
    try:
        with open(BANNED_FILE, "w") as f:
            json.dump(list(BANNED_USERS), f)
    except Exception as e:
        print(f"Ban ro'yxatini saqlashda xatolik: {e}")


BANNED_USERS = load_banned()


def is_banned(user_id: int) -> bool:
    return user_id in BANNED_USERS


def load_langs() -> dict:
    if os.path.exists(LANG_FILE):
        try:
            with open(LANG_FILE, "r") as f:
                return {int(k): v for k, v in json.load(f).items()}
        except Exception as e:
            print(f"Tillarni yuklashda xatolik: {e}")
    return {}


def save_langs():
    try:
        with open(LANG_FILE, "w") as f:
            json.dump({str(k): v for k, v in USER_LANG.items()}, f)
    except Exception as e:
        print(f"Tillarni saqlashda xatolik: {e}")


USER_LANG = load_langs()
DEFAULT_LANG = "uz"


def get_lang(user_id: int) -> str:
    return USER_LANG.get(user_id, DEFAULT_LANG)


TEXTS = {
    "uz": {
        "start_greeting": (
            "🎬 **Assalomu alaykum, botimizga xush kelibsiz!**\n\n"
            "🎞 Kino katalogi, rasmiy TV efirlari va bolalar uchun aql o‘yinlari Mini App’da.\n\n"
            "• *Kino* — kategoriyadan tanlang; ochilishi uchun kino kanali public bo‘lishi kerak.\n"
            "• *TV* — rasmiy efirlar; ayrim kanallarda player huquq egasining sahifasida ochilishi mumkin.\n"
            "• *Video va musiqa* — Instagram/TikTok havolasi yoki qo‘shiq nomini yuboring."
        ),
        "menu_search_movie": "🔍 Kino qidirish",
        "menu_download_video": "📥 Video yuklab olish",
        "menu_search_song": "🎵 Qo'shiq qidirish",
        "menu_feedback": "✍️ Fikr bildirish",
        "menu_change_lang": "🌐 Tilni o'zgartirish",
        "menu_admin_panel": "👑 Admin panel",
        "menu_mini_app": "📱 Kino Mini App",
        "back": "🔙 Orqaga",
        "banned": "🚫 Siz botdan foydalanish huquqidan mahrum qilingansiz.",
        "sub_required": (
            "⚠️ **Botimizdan foydalanish uchun quyidagi kanallarga obuna bo'lishingiz kerak:**\n\n"
            "Kanallarga a'zo bo'lgach, **«✅ Obunani tekshirish»** tugmasini bosing!"
        ),
        "sub_button": "📢 Kanalga obuna bo'lish",
        "check_sub_button": "✅ Obunani tekshirish",
        "sub_success": "✅ Rahmat, kanallarga obuna bo'lgansiz!",
        "sub_error": "❌ Siz hali hamma kanallarga obuna bo'lmadingiz!",
        "search_movie_prompt": "Marhamat, ko'rmoqchi bo'lgan **kino kodini** (raqam) yuboring! ✍️",
        "download_video_prompt": "📥 Menga **Instagram** yoki **TikTok** video havolasini (linkini) yuboring, men uni sizga yuklab beraman!",
        "search_song_prompt": "🎵 Qidirayotgan qo'shig'ingiz yoki xonanda nomini yuboring (masalan: *Benom* yoki *Konsta*):",
        "downloading_video": "⏳ Video yuklab olinmoqda, iltimos kuting...",
        "video_caption": (
            "✅ **Marhamat, siz so'ragan video!**\n\n"
            "📥 *Video yuklab oluvchi bot: @turkistonn_bot*\n"
            "🎬 *Oila va bolalar uchun sara kinolar bazasi*"
        ),
        "video_error": "❌ Videoni yuklab bo'lmadi. Havola noto'g'ri yoki hajmi juda katta.\n\nXatolik: {e}",
        "feedback_prompt": "✍️ Fikr-mulohaza yoki shikoyatingizni yozib yuboring.\nBekor qilish uchun /bekor deb yozing.",
        "feedback_cancel": "❌ Bekor qilindi.",
        "feedback_success": "✅ Rahmat! Fikringiz adminga yetkazildi.",
        "feedback_error": "❌ Yuborishda xatolik: {e}",
        "referral_notify": "🎉 Sizning havolangiz orqali yangi foydalanuvchi qo'shildi!\n👥 Jami taklif qilganlaringiz: **{count} ta**",
        "referral_info": (
            "👥 **Do'stlaringizni taklif qiling!**\n\n"
            "🔗 Sizning shaxsiy havolangiz:\n`{link}`\n\n"
            "📊 Hozirgacha taklif qilganlaringiz: **{count} ta**\n\n"
            "Do'stingiz shu havola orqali botga kirsa, avtomatik hisoblanadi."
        ),
    },
    "ru": {
        "start_greeting": (
            "🎬 **Добро пожаловать в наш бот!**\n\n"
            "🎞 Каталог фильмов, официальные ТВ-эфиры и детские игры — в Mini App.\n\n"
            "• *Кино* — выберите категорию; для просмотра канал с фильмами должен быть публичным.\n"
            "• *ТВ* — официальные эфиры; некоторые плееры могут открываться на сайте правообладателя.\n"
            "• *Видео и музыка* — отправьте ссылку Instagram/TikTok или название песни."
        ),
        "menu_search_movie": "🔍 Поиск фильма",
        "menu_download_video": "📥 Скачать видео",
        "menu_search_song": "🎵 Поиск песни",
        "menu_feedback": "✍️ Оставить отзыв",
        "menu_change_lang": "🌐 Изменить язык",
        "menu_admin_panel": "👑 Панель администратора",
        "menu_mini_app": "📱 Мини-приложение кино",
        "back": "🔙 Назад",
        "banned": "🚫 Вам запрещено пользоваться ботом.",
        "sub_required": (
            "⚠️ **Для использования бота вы должны подписаться на следующие каналы:**\n\n"
            "После подписки нажмите кнопку **«✅ Проверить подписку»**!"
        ),
        "sub_button": "📢 Подписаться на канал",
        "check_sub_button": "✅ Проверить подписку",
        "sub_success": "✅ Спасибо, вы подписаны на каналы!",
        "sub_error": "❌ Вы еще не подписались на все каналы!",
        "search_movie_prompt": "Пожалуйста, отправьте **код фильма** (номер), который хотите посмотреть! ✍️",
        "download_video_prompt": "📥 Отправьте мне ссылку на видео из **Instagram** или **TikTok**, и я скачаю его для вас!",
        "search_song_prompt": "🎵 Отправьте название песни или имя исполнителя (например: *Konsta*):",
        "downloading_video": "⏳ Видео скачивается, пожалуйста, подождите...",
        "video_caption": (
            "✅ **Вот запрошенное вами видео!**\n\n"
            "📥 *Бот для скачивания видео: @turkistonn_bot*\n"
            "🎬 *База избранных фильмов для семьи и детей*"
        ),
        "video_error": "❌ Не удалось скачать видео. Ссылка неверна или файл слишком большой.\n\nОшибка: {e}",
        "feedback_prompt": "✍️ Напишите свой отзыв или жалобу.\nДля отмены отправьте /bekor.",
        "feedback_cancel": "❌ Отменено.",
        "feedback_success": "✅ Спасибо! Ваше сообщение отправлено администратору.",
        "feedback_error": "❌ Ошибка при отправке: {e}",
        "referral_notify": "🎉 По вашей ссылке присоединился новый пользователь!\n👥 Всего приглашено: **{count}**",
        "referral_info": (
            "👥 **Приглашайте друзей!**\n\n"
            "🔗 Ваша личная ссылка:\n`{link}`\n\n"
            "📊 Всего приглашено: **{count}**\n\n"
            "Если ваш друг зайдет в бот по этой ссылке, он засчитается автоматически."
        ),
    },
    "en": {
        "start_greeting": (
            "🎬 **Welcome to the bot!**\n\n"
            "🎞 Movie catalog, official TV broadcasts and kids’ brain games are in the Mini App.\n\n"
            "• *Movies* — choose a category; the movie channel must be public for embeds.\n"
            "• *TV* — official streams; some players may open on the broadcaster’s site.\n"
            "• *Video and music* — send an Instagram/TikTok link or a song title."
        ),
        "menu_search_movie": "🔍 Search movie",
        "menu_download_video": "📥 Download video",
        "menu_search_song": "🎵 Search song",
        "menu_feedback": "✍️ Leave feedback",
        "menu_change_lang": "🌐 Change language",
        "menu_admin_panel": "👑 Admin panel",
        "menu_mini_app": "📱 Movie Mini App",
        "back": "🔙 Back",
        "banned": "🚫 You are banned from using this bot.",
        "sub_required": (
            "⚠️ **You must subscribe to the following channels to use the bot:**\n\n"
            "After joining, click the **«✅ Check subscription»** button!"
        ),
        "sub_button": "📢 Subscribe to channel",
        "check_sub_button": "✅ Check subscription",
        "sub_success": "✅ Thank you, you have subscribed to the channels!",
        "sub_error": "❌ You haven't subscribed to all channels yet!",
        "search_movie_prompt": "Please send the **movie code** (number) you want to watch! ✍️",
        "download_video_prompt": "📥 Send me an **Instagram** or **TikTok** video link, and I will download it for you!",
        "search_song_prompt": "🎵 Send the song or artist name you are looking for:",
        "downloading_video": "⏳ Downloading video, please wait...",
        "video_caption": (
            "✅ **Here is the video you requested!**\n\n"
            "📥 *Video downloader bot: @turkistonn_bot*\n"
            "🎬 *Best movies for family and kids*"
        ),
        "video_error": "❌ Could not download the video. Invalid link or file size is too large.\n\nError: {e}",
        "feedback_prompt": "✍️ Write your feedback or complaint.\nType /bekor to cancel.",
        "feedback_cancel": "❌ Cancelled.",
        "feedback_success": "✅ Thank you! Your feedback has been sent to the admin.",
        "feedback_error": "❌ Error sending: {e}",
        "referral_notify": "🎉 A new user has joined via your referral link!\n👥 Total invited: **{count}**",
        "referral_info": (
            "👥 **Invite your friends!**\n\n"
            "🔗 Your personal link:\n`{link}`\n\n"
            "📊 Total invited: **{count}**\n\n"
            "If your friend starts the bot using this link, it will be counted automatically."
        ),
    },
}


def t(user_id: int, key: str) -> str:
    lang = get_lang(user_id)
    return TEXTS.get(lang, TEXTS[DEFAULT_LANG]).get(key, TEXTS[DEFAULT_LANG].get(key, key))


MENU_ACTION_KEYS = {
    "search_movie": "menu_search_movie",
    "download_video": "menu_download_video",
    "search_song": "menu_search_song",
    "feedback": "menu_feedback",
    "change_language": "menu_change_lang",
    "admin_panel": "menu_admin_panel",
    "mini_app": "menu_mini_app",
}
MENU_BUTTON_TEXTS = tuple(
    translations[key]
    for translations in TEXTS.values()
    for key in MENU_ACTION_KEYS.values()
)


def get_menu_action(user_id: int, text: str):
    """Return the action associated with a localized persistent-menu button."""
    for action, text_key in MENU_ACTION_KEYS.items():
        if text == t(user_id, text_key):
            return action
    return None


def get_main_menu(user_id: int) -> ReplyKeyboardMarkup:
    """Build the persistent bottom menu in the user's selected language."""
    labels = {
        action: KeyboardButton(text=t(user_id, text_key))
        for action, text_key in MENU_ACTION_KEYS.items()
    }
    keyboard = [
        [labels["search_movie"], labels["download_video"]],
        [labels["search_song"], labels["feedback"]],
        [labels["change_language"]],
    ]
    if MINI_APP_URL:
        keyboard.append([labels["mini_app"]])
    if is_admin(user_id):
        keyboard.append([labels["admin_panel"]])
    return ReplyKeyboardMarkup(
        keyboard=keyboard,
        resize_keyboard=True,
        is_persistent=True,
        input_field_placeholder="Xizmatni tanlang",
    )


def load_referrals():
    if os.path.exists(REFERRALS_FILE):
        try:
            with open(REFERRALS_FILE, "r") as f:
                data = json.load(f)
                return (
                    {int(k): v for k, v in data.get("counts", {}).items()},
                    {int(k): v for k, v in data.get("referred_by", {}).items()},
                )
        except Exception as e:
            print(f"Referallarni yuklashda xatolik: {e}")
    return {}, {}


def save_referrals():
    try:
        with open(REFERRALS_FILE, "w") as f:
            json.dump({
                "counts": {str(k): v for k, v in REFERRAL_COUNTS.items()},
                "referred_by": {str(k): v for k, v in REFERRED_BY.items()},
            }, f)
    except Exception as e:
        print(f"Referallarni saqlashda xatolik: {e}")


REFERRAL_COUNTS, REFERRED_BY = load_referrals()


async def check_user_subscriptions(user_id: int) -> bool:
    if not SUBSCRIPTION_ENABLED or not REQUIRED_CHANNELS:
        return True
    for channel in REQUIRED_CHANNELS:
        channel_id = channel.split("|", 1)[0].strip()
        try:
            member = await bot.get_chat_member(chat_id=channel_id, user_id=user_id)
            if member.status in ["left", "kicked"]:
                return False
            if member.status == "restricted" and not getattr(member, "is_member", False):
                return False
        except Exception as e:
            print(f"Kanalni tekshirishda xatolik {channel}: {e}")
            return False
    return True


async def send_subscription_widget(message_or_callback):
    user_id = message_or_callback.from_user.id
    builder = InlineKeyboardBuilder()
    for ch in REQUIRED_CHANNELS:
        channel_target = ch.split("|", 1)[0].strip()
        if "|" in ch:
            channel_url = ch.split("|", 1)[1].strip()
        elif channel_target.startswith("@"):
            channel_url = f"https://t.me/{channel_target[1:]}"
        else:
            channel_url = "https://t.me/"
        builder.button(text=t(user_id, "sub_button"), url=channel_url)
    builder.button(text=t(user_id, "check_sub_button"), callback_data="check_sub")
    builder.adjust(1)

    text = t(user_id, "sub_required")

    if isinstance(message_or_callback, types.Message):
        await message_or_callback.answer(text, parse_mode="Markdown", reply_markup=builder.as_markup())
    elif isinstance(message_or_callback, types.CallbackQuery):
        try:
            await message_or_callback.message.edit_text(text, parse_mode="Markdown", reply_markup=builder.as_markup())
        except Exception:
            await message_or_callback.message.answer(text, parse_mode="Markdown", reply_markup=builder.as_markup())
