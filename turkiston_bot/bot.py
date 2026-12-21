import logging
import asyncio
import html
import json
import os
import hashlib
import secrets
import signal
from flask import Flask, request
from threading import Thread
from aiogram import F, types
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    InlineKeyboardMarkup, InlineKeyboardButton, FSInputFile, WebAppInfo,
    LabeledPrice,
)
import yt_dlp

import storage

storage.restore()  # shared.py fayllarni importda o'qiydi, shuning uchun undan oldin

from shared import (
    TOKEN,
    bot, dp, ADMIN_ID, CHANNEL_ID,
    ALL_USERS, save_users, is_banned, BANNED_USERS, save_banned,
    ADMINS, is_admin, is_owner, add_admin, remove_admin,
    add_required_channel, remove_required_channel, REQUIRED_CHANNELS,
    set_subscription_enabled, is_subscription_enabled, MINI_APP_URL,
    check_user_subscriptions, send_subscription_widget, get_main_menu, t, get_lang,
    get_menu_action, MENU_BUTTON_TEXTS,
)
import referral
import language
import feedback
import ban
# import autoforward
import inline_search
import extras
import music
from webapp import miniapp
import movie_catalog

class BroadcastState(StatesGroup):
    waiting_for_message = State()


class AdminUserState(StatesGroup):
    waiting_for_user_id = State()


class AdminChannelState(StatesGroup):
    waiting_for_channel = State()


class AdminMovieState(StatesGroup):
    waiting_for_code = State()
    waiting_for_title = State()
    waiting_for_category = State()
    waiting_for_bulk = State()
    waiting_for_old_posts = State()

# Bepul serverda xotira 512 MB: bir vaqtda ko'pi bilan 2 ta yuklash/qidiruv, qolganlari navbatda.
_heavy_slots = asyncio.Semaphore(2)


async def run_heavy(func):
    async with _heavy_slots:
        return await asyncio.to_thread(func)


USER_SEARCH_RESULTS = {}
USER_SEARCH_TITLES = {}
USER_CURRENT_PAGE = {}

# Guruhga qo'shilganda chiqadigan qisqa yo'riqnoma
GROUP_HELLO = {
    "uz": "👋 Salom! Menga Instagram yoki TikTok video havolasini yuboring, men uni yuklab beraman.\n"
          "🎬 Kino va qo'shiqlar uchun botga shaxsiy chatda yozing.",
    "ru": "👋 Привет! Отправьте мне ссылку на видео из Instagram или TikTok, и я скачаю его.\n"
          "🎬 За фильмами и песнями пишите боту в личные сообщения.",
    "en": "👋 Hi! Send me an Instagram or TikTok video link and I will download it.\n"
          "🎬 For movies and songs, message the bot privately.",
}

# Video tagidagi "Musiqasini yuklash" tugmasi: havola xotirada qisqa kalit bilan saqlanadi
# (Telegram tugma ma'lumoti 64 baytdan oshmasligi kerak). Bot qayta ishga tushsa, eski tugmalar eskirgan bo'ladi.
VIDEO_URLS = {}
MP3_BUTTON_TEXTS = {
    "uz": "🎵 Musiqasini yuklash",
    "ru": "🎵 Скачать музыку",
    "en": "🎵 Download music",
}


def mp3_keyboard(user_id: int, url: str, info=None) -> InlineKeyboardMarkup:
    """Video tagidagi tugma. info = yt-dlp video ma'lumoti (undan qo'shiq nomi va ijrochisi olinadi)."""
    key = secrets.token_hex(5)
    VIDEO_URLS[key] = {"url": url, "music": music.music_from_info(info)}
    if len(VIDEO_URLS) > 500:
        VIDEO_URLS.pop(next(iter(VIDEO_URLS)))  # eng eskisini o'chiramiz
    text = MP3_BUTTON_TEXTS.get(get_lang(user_id), MP3_BUTTON_TEXTS["uz"])
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text=text, callback_data=f"vid_mp3_{key}")]]
    )

app = Flask('')
app.register_blueprint(miniapp)

@app.route('/')
def home():
    return "Bot ishlayapti va faol holatda!"

@app.route('/healthz')
def healthz():
    return "ok"

# ---------------- WEBHOOK (Render) ----------------
# Bepul Render 15 daqiqa so'rovsiz qolsa uxlaydi. Webhook'da foydalanuvchi xabarining
# o'zi serverni uyg'otadi, polling'da esa bot uxlaganicha qolib ketardi.
WEBHOOK_BASE = os.environ.get("RENDER_EXTERNAL_URL", "").strip().rstrip("/")
WEBHOOK_PATH = "/telegram/webhook"
WEBHOOK_SECRET = hashlib.sha256(f"webhook:{TOKEN}".encode()).hexdigest()
_main_loop = None  # bot tayyor bo'lganda to'ldiriladi


async def _process_update(update: dict):
    try:
        await dp.feed_raw_update(bot, update)
    except Exception:
        logging.exception("Update'ni qayta ishlashda xatolik")


@app.post(WEBHOOK_PATH)
def telegram_webhook():
    received = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
    if not secrets.compare_digest(received.encode(), WEBHOOK_SECRET.encode()):
        return "", 403
    if _main_loop is None:
        return "", 503  # hali tayyor emas: Telegram xabarni qayta yuboradi
    update = request.get_json(silent=True)
    if not isinstance(update, dict):
        return "", 400
    asyncio.run_coroutine_threadsafe(_process_update(update), _main_loop)
    return "", 200

def run_web():
    port = int(os.environ.get('PORT', 10000))
    app.run(host=os.environ.get('WEB_HOST', '0.0.0.0'), port=port)

def keep_alive():
    t_ = Thread(target=run_web)
    t_.daemon = True
    t_.start()

async def update_bot_about():
    # Bot bio'si (qisqa tavsif + foydalanuvchilar soni) endi extras.py da boshqariladi.
    # Bu yerda soatiga ko'pi bilan bir marta yangilanadi (Telegram limitiga tushmaslik uchun).
    try:
        await extras.update_bot_profile()
    except Exception as e:
        print(f"About qismini yangilashda xatolik: {e}")

@dp.message(Command("start"))
async def start_handler(message: types.Message, state: FSMContext):
    user_id = message.from_user.id

    # Guruhga qo'shilganda (yoki guruhda /start yozilganda) qisqa yo'riqnoma, menyu va til so'rovisiz
    if message.chat.type != "private":
        await message.answer(GROUP_HELLO.get(get_lang(user_id), GROUP_HELLO["uz"]))
        return

    await state.clear()  # tugallanmagan amal (fikr, reklama...) keyingi xabarni yutib yubormasin

    if is_banned(user_id):
        await message.answer(t(user_id, "banned"))
        return

    is_new_user = user_id not in ALL_USERS
    _args = (message.text or "").split(maxsplit=1)
    if is_new_user:
        ALL_USERS.add(user_id)
        save_users()

    # Taklif havolasi orqali kelgan bo'lsa, til tanlashdan oldin ham qayd etiladi.
    if is_new_user and len(_args) > 1 and _args[1].strip().isdigit():
        await referral.register_referral(user_id, int(_args[1].strip()))

    if is_new_user or user_id not in language.USER_LANG:
        await message.answer(
            "🌐 Iltimos, muloqot tilini tanlang:\nPlease choose your language:\n\nВыберите язык:",
            reply_markup=language.lang_keyboard()
        )
        return

    args = message.text.split(maxsplit=1)

    await update_bot_about()

    if not await check_user_subscriptions(user_id):
        await send_subscription_widget(message)
        return

    if len(args) > 1 and args[1].startswith("web_"):
        web_action = args[1]
        if web_action.startswith("web_movie_"):
            try:
                movie_code = int(web_action.removeprefix("web_movie_"))
            except ValueError:
                await message.answer("❌ Kino kodi noto‘g‘ri.")
                return
            if not movie_catalog.get_movie(movie_code):
                await message.answer("❌ Kino Mini App katalogida topilmadi.")
                return
            movie = movie_catalog.get_movie(movie_code)
            await message.answer(
                f"🎬 <b>Siz tanlagan kino:</b> {html.escape(movie['title'])}\n"
                f"📂 <b>Kategoriya:</b> {html.escape(movie['category'])}\n\n"
                "⏳ Kino arxivdan yuborilmoqda…",
                parse_mode="HTML",
            )
            try:
                await bot.copy_message(
                    chat_id=message.chat.id,
                    from_chat_id=CHANNEL_ID,
                    message_id=movie_code,
                    protect_content=True,
                )
            except Exception:
                logging.exception("Kino nusxalashda xatolik: post=%s", movie_code)
                await message.answer(
                    "❌ Kinoni yuborib bo‘lmadi. Kino kanali IDsi, bot adminligi va post ID sini tekshiring."
                )
            return

        web_actions = {
            "web_movie": "search_movie_prompt",
            "web_video": "download_video_prompt",
            "web_song": "search_song_prompt",
        }
        if web_action == "web_referral":
            await referral.referal_info(message)
            return
        if web_action == "web_feedback":
            await state.set_state(feedback.FeedbackState.waiting_for_feedback)
            await message.answer(t(user_id, "feedback_prompt"))
            return
        if web_action == "web_donate":
            await message.answer_invoice(
                title="Turkiston loyihasini qo‘llab-quvvatlash",
                description="Bu ixtiyoriy 5 Telegram Stars hissasi. Bepul xizmatlardan foydalanish uchun to‘lov shart emas.",
                payload=f"support:{user_id}",
                provider_token="",
                currency="XTR",
                prices=[LabeledPrice(label="Ixtiyoriy yordam", amount=5)],
            )
            return
        if web_action == "web_admin":
            if is_admin(user_id):
                await send_admin_panel(message)
            else:
                await message.answer("❌ Adminlar uchun.")
            return
        prompt_key = web_actions.get(web_action)
        if prompt_key:
            await message.answer(t(user_id, prompt_key), parse_mode="Markdown")
            return

    if len(args) > 1 and args[1].startswith("inline_"):
        target_val = args[1].replace("inline_", "").replace("_", " ")
        
        if target_val.isdigit():
            movie_code = int(target_val)
            try:
                await bot.copy_message(
                    chat_id=message.chat.id,
                    from_chat_id=CHANNEL_ID,
                    message_id=movie_code,
                    protect_content=True
                )
                return
            except Exception:
                await message.answer(f"❌ Kechirasiz, bu kod bo'yicha kino topilmadi.", parse_mode="Markdown")
                return

        elif target_val.startswith("http://") or target_val.startswith("https://"):
            if extras.is_youtube(target_val):
                await message.answer(extras.youtube_text(user_id))
                return
            if not extras.is_supported_video_url(target_val):
                await message.answer("❌ Instagram yoki TikTok havolasini yuboring.")
                return
            if not extras.can_download(user_id):
                await message.answer(extras.limit_text(user_id))
                return
            processing_msg = await message.answer(t(user_id, "downloading_video"))

            # Har bir so'rov uchun alohida fayl nomi (bir vaqtda yuklaganlar bir-birini buzmasligi uchun)
            output_template = f"video_{user_id}_{message.message_id}.mp4"
            ydl_opts = {
                'format': 'b',
                'outtmpl': output_template,
                'http_headers': {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'}
            }

            try:
                def download_video():
                    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                        return ydl.extract_info(target_val, download=True)

                video_info = await run_heavy(download_video)
                video_file = types.FSInputFile(output_template)

                caption_text = t(user_id, "video_caption")

                await message.answer_video(
                    video=video_file, caption=caption_text, parse_mode="Markdown",
                    reply_markup=mp3_keyboard(user_id, target_val, video_info),
                )
                extras.register_download(user_id)

                if os.path.exists(output_template):
                    os.remove(output_template)

                await processing_msg.delete()
                return
            except Exception as e:
                if os.path.exists(output_template):
                    os.remove(output_template)
                err_msg = t(user_id, "video_error").format(e=e)
                await processing_msg.edit_text(err_msg)
                return

        else:
            processing_msg = await message.answer(f"🎵 «{target_val}» bo'yicha qo'shiqlar qidirilmoqda, iltimos kuting...")
            try:
                ydl_opts = {
                    'extract_flat': True,
                    'skip_download': True,
                    'http_headers': {
                        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
                    }
                }
                def search_songs():
                    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                        return ydl.extract_info(f"scsearch30:{target_val}", download=False)

                info = await run_heavy(search_songs)
                entries = info.get('entries', [])

                if not entries:
                    await processing_msg.edit_text("❌ Hech qanday qo'shiq topilmadi.")
                    return

                video_ids = []
                video_titles = []

                for entry in entries:
                    title = entry.get('title', '')
                    url = entry.get('webpage_url') or entry.get('url', '')

                    if not title or not url:
                        continue

                    if not str(url).startswith('http'):
                        url = "https://soundcloud.com" + str(url)

                    if url not in video_ids:
                        video_ids.append(url)
                        video_titles.append(title)

                    if len(video_ids) >= 15:
                        break

                if not video_ids:
                    await processing_msg.edit_text("❌ Afsuski, bu so'rov bo'yicha qo'shiqlar topilmadi.")
                    return

                USER_SEARCH_RESULTS[user_id] = video_ids
                USER_SEARCH_TITLES[user_id] = video_titles

                page = 0
                USER_CURRENT_PAGE[user_id] = page
                total_pages = (len(video_ids) + 4) // 5

                page_urls, page_titles = get_page_content(user_id, page)

                result_text = f"🔍 <b>Qidiruv natijasi: {html.escape(target_val)}</b> (Sahifa {page+1}/{total_pages})\n\n"
                for idx, title in enumerate(page_titles, 1):
                    result_text += f"<b>{idx}.</b> {html.escape(title)}\n"

                keyboard = generate_search_keyboard(user_id, page, total_pages, len(page_urls))
                await processing_msg.edit_text(result_text, parse_mode="HTML", reply_markup=keyboard)
                return
            except Exception as e:
                await processing_msg.edit_text(f"❌ Qidirishda xatolik yuz berdi: {e}")
                return

    if is_admin(user_id):
        await message.answer("🛠 *Admin ekanligingiz aniqlandi.*\nAdmin panelni ochish uchun 👉 /admin", parse_mode="Markdown")

    await message.answer(t(user_id, "start_greeting"), parse_mode="Markdown", reply_markup=get_main_menu(user_id))

@dp.message(Command("admin"))
async def admin_command(message: types.Message, state: FSMContext):
    if message.chat.type != "private" or not is_admin(message.from_user.id):
        return
    await state.clear()
    await send_admin_panel(message)

# /language yoki /lang buyrug'i
@dp.message(Command("language", "lang"))
async def change_language_command(message: types.Message):
    await message.answer(
        "🌐 Iltimos, muloqot tilini tanlang:\nPlease choose your language:\n\nВыберите язык:",
        reply_markup=language.lang_keyboard()
    )

@dp.callback_query(F.data == "change_language_menu")
async def change_language_callback(callback: types.CallbackQuery):
    await callback.message.answer(
        "🌐 Iltimos, muloqot tilini tanlang:\nPlease choose your language:\n\nВыберите язык:",
        reply_markup=language.lang_keyboard()
    )
    await callback.message.edit_reply_markup(reply_markup=None)
    await callback.answer()

@dp.callback_query(F.data == "check_sub")
async def check_sub_callback(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    if await check_user_subscriptions(user_id):
        await callback.answer(t(user_id, "sub_success"), show_alert=True)
        start_text = t(user_id, "start_greeting")
        try:
            await callback.message.delete()
        except Exception:
            pass
        await callback.message.answer(
            start_text, parse_mode="Markdown", reply_markup=get_main_menu(user_id)
        )
    else:
        await callback.answer(t(user_id, "sub_error"), show_alert=True)

@dp.callback_query(F.data == "search_movie")
async def search_callback(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    if is_banned(user_id):
        await callback.answer(t(user_id, "banned"), show_alert=True)
        return
    if not await check_user_subscriptions(user_id):
        await send_subscription_widget(callback)
        return
    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=t(user_id, "back"), callback_data="back_to_start")]
        ]
    )
    await callback.message.edit_text(t(user_id, "search_movie_prompt"), parse_mode="Markdown", reply_markup=keyboard)
    await callback.answer()

@dp.callback_query(F.data == "download_video_menu")
async def download_video_callback(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    if is_banned(user_id):
        await callback.answer(t(user_id, "banned"), show_alert=True)
        return
    if not await check_user_subscriptions(user_id):
        await send_subscription_widget(callback)
        return
    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=t(user_id, "back"), callback_data="back_to_start")]
        ]
    )
    await callback.message.edit_text(t(user_id, "download_video_prompt"), parse_mode="Markdown", reply_markup=keyboard)
    await callback.answer()

@dp.callback_query(F.data == "search_song_menu")
async def search_song_callback(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    if is_banned(user_id):
        await callback.answer(t(user_id, "banned"), show_alert=True)
        return
    if not await check_user_subscriptions(user_id):
        await send_subscription_widget(callback)
        return
    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=t(user_id, "back"), callback_data="back_to_start")]
        ]
    )
    await callback.message.edit_text(t(user_id, "search_song_prompt"), parse_mode="Markdown", reply_markup=keyboard)
    await callback.answer()

@dp.callback_query(F.data == "back_to_start")
async def back_to_start_callback(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    if not await check_user_subscriptions(user_id):
        await send_subscription_widget(callback)
        return
    start_text = t(user_id, "start_greeting")
    await callback.message.edit_text(start_text, parse_mode="Markdown")
    await callback.message.answer(
        "👇 Pastki menyudan xizmatni tanlang.", reply_markup=get_main_menu(user_id)
    )
    await callback.answer()


@dp.message(F.text.in_(MENU_BUTTON_TEXTS))
async def main_menu_message(message: types.Message, state: FSMContext):
    """Handle taps on the persistent bottom menu, including while another flow is open."""
    user_id = message.from_user.id
    if is_banned(user_id):
        await message.answer(t(user_id, "banned"))
        return

    action = get_menu_action(user_id, message.text)
    if not action:
        return

    # A menu selection exits a pending feedback/broadcast input instead of treating
    # the button label as the user's feedback or broadcast content.
    await state.clear()

    if action == "change_language":
        await message.answer(
            "🌐 Iltimos, muloqot tilini tanlang:\nPlease choose your language:\n\nВыберите язык:",
            reply_markup=language.lang_keyboard(),
        )
        return

    if action == "mini_app":
        if not MINI_APP_URL:
            await message.answer(
                "Mini App hali yoqilmagan. Render’da MINI_APP_URL ni HTTPS manzil qilib qo‘shing."
            )
            return
        await message.answer(
            "🎬 Kino katalogi va o‘yinlar:",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(
                    text="🚀 Ilovani ochish",
                    web_app=WebAppInfo(url=MINI_APP_URL),
                )
            ]]),
        )
        return

    if action == "admin_panel":
        if is_admin(user_id):
            await send_admin_panel(message)
        else:
            await message.answer("❌ Bu bo‘lim faqat administratorlar uchun.")
        return

    if action == "feedback":
        await state.set_state(feedback.FeedbackState.waiting_for_feedback)
        await message.answer(t(user_id, "feedback_prompt"))
        return

    if not await check_user_subscriptions(user_id):
        await send_subscription_widget(message)
        return

    prompt_keys = {
        "search_movie": "search_movie_prompt",
        "download_video": "download_video_prompt",
        "search_song": "search_song_prompt",
    }
    await message.answer(t(user_id, prompt_keys[action]), parse_mode="Markdown")


def admin_panel_message() -> str:
    return "👑 <b>ADMIN BOSHQARUV PANELI</b>\nKerakli amalni tanlang:"


def _is_public_channel(value: str) -> bool:
    return value.startswith("@") and len(value) > 1 and all(
        char.isalnum() or char == "_" for char in value[1:]
    )


def _parse_channel_input(value: str):
    value = value.strip()
    if _is_public_channel(value):
        return value
    parts = [part.strip() for part in value.split("|", 1)]
    if (
        len(parts) == 2
        and parts[0].lstrip("-").isdigit()
        and parts[0].startswith("-100")
        and parts[1].startswith(("https://t.me/+", "https://t.me/joinchat/"))
    ):
        return f"{parts[0]}|{parts[1]}"
    return None


async def send_admin_panel(message: types.Message):
    await message.answer(
        admin_panel_message(),
        parse_mode="HTML",
        reply_markup=admin_panel_keyboard(),
    )
    await message.answer(
        "👑 Admin boshqaruvi",
        reply_markup=get_main_menu(message.from_user.id),
    )


def admin_panel_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="📊 Statistika", callback_data="admin:stats"),
            InlineKeyboardButton(text="📨 Xabar yuborish", callback_data="admin:broadcast"),
        ],
        [
            InlineKeyboardButton(text="🚫 Ban berish", callback_data="admin:ban"),
            InlineKeyboardButton(text="✅ Ban olish", callback_data="admin:unban"),
        ],
        [
            InlineKeyboardButton(text="📋 Ban ro‘yxati", callback_data="admin:banned"),
            InlineKeyboardButton(text="💾 Zaxira nusxa", callback_data="admin:backup"),
        ],
        [InlineKeyboardButton(text="🏆 Referal reytingi", callback_data="admin:top")],
        [InlineKeyboardButton(text="🎬 Kino katalogi", callback_data="admin:movies")],
        [InlineKeyboardButton(text="⚙️ Bot sozlamalari", callback_data="admin:settings")],
    ])


def admin_settings_keyboard() -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text="📢 Majburiy obuna kanallari", callback_data="admin:channels")],
        [InlineKeyboardButton(text="👮 Adminlarni boshqarish", callback_data="admin:admins")],
        [InlineKeyboardButton(
            text=("🔕 Obunani o‘chirish" if is_subscription_enabled() else "🔔 Obunani yoqish"),
            callback_data="admin:subscription_toggle",
        )],
        [InlineKeyboardButton(text="🔙 Admin panel", callback_data="admin:panel")],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def admin_channels_keyboard() -> InlineKeyboardMarkup:
    rows = []
    for index, channel in enumerate(REQUIRED_CHANNELS):
        target = channel.split("|", 1)[0].strip()
        rows.append([InlineKeyboardButton(
            text=f"🗑 {target[:45]}", callback_data=f"admin:channel_remove:{index}"
        )])
    rows.extend([
        [InlineKeyboardButton(text="➕ Kanal/guruh qo‘shish", callback_data="admin:channel_add")],
        [InlineKeyboardButton(text="🔙 Sozlamalar", callback_data="admin:settings")],
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def admin_admins_keyboard() -> InlineKeyboardMarkup:
    rows = []
    managed_admins = sorted(ADMINS - {ADMIN_ID})
    for user_id in managed_admins:
        rows.append([InlineKeyboardButton(
            text=f"🗑 Adminni olish: {user_id}", callback_data=f"admin:admin_remove:{user_id}"
        )])
    rows.extend([
        [InlineKeyboardButton(text="➕ Admin qo‘shish", callback_data="admin:admin_add")],
        [InlineKeyboardButton(text="🔙 Sozlamalar", callback_data="admin:settings")],
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def admin_stats_text() -> str:
    today = extras._today()
    active_today = len(extras.STATS["active"].get(today, []))
    week_days = sorted(extras.STATS["active"].keys())[-7:]
    week_users = set()
    for day in week_days:
        week_users.update(extras.STATS["active"].get(day, []))
    downloads = sum(extras.STATS["downloads"].get(today, {}).values())
    return (
        "📊 <b>BOT STATISTIKASI</b>\n\n"
        f"👥 Jami foydalanuvchi: <b>{len(ALL_USERS)}</b>\n"
        f"🟢 Bugun faol: <b>{active_today}</b>\n"
        f"📅 7 kunda faol: <b>{len(week_users)}</b>\n"
        f"📆 30 kunda faol: <b>{extras.monthly_active_count()}</b>\n"
        f"🚫 Ban qilinganlar: <b>{len(BANNED_USERS)}</b>\n"
        f"📥 Bugungi yuklashlar: <b>{downloads}</b>\n"
        f"🔗 Jami takliflar: <b>{sum(extras.REFERRAL_COUNTS.values())}</b>"
    )


@dp.callback_query(F.data.startswith("admin:"))
async def admin_panel_action(callback: types.CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        await callback.answer("Bu panel faqat administrator uchun.", show_alert=True)
        return

    action = callback.data.split(":", 1)[1]
    await callback.answer()

    if action == "panel":
        await state.clear()
        await callback.message.edit_text(
            admin_panel_message(),
            parse_mode="HTML",
            reply_markup=admin_panel_keyboard(),
        )
    elif action == "settings":
        if not is_owner(callback.from_user.id):
            await callback.message.answer("Bu sozlamalarni faqat asosiy admin o‘zgartira oladi.")
            return
        await callback.message.edit_text(
            "⚙️ <b>BOT SOZLAMALARI</b>\n\n"
            f"Majburiy obuna: {'Yoqilgan' if is_subscription_enabled() else 'O‘chirilgan'}\n"
            f"Kanallar/guruhlar: {len(REQUIRED_CHANNELS)} ta\n"
            f"Qo‘shimcha adminlar: {len(ADMINS - {ADMIN_ID})} ta",
            parse_mode="HTML",
            reply_markup=admin_settings_keyboard(),
        )
    elif action == "channels":
        if not is_owner(callback.from_user.id):
            await callback.message.answer("Faqat asosiy admin sozlay oladi.")
            return
        channel_text = "\n".join(
            f"• <code>{html.escape(channel)}</code>" for channel in REQUIRED_CHANNELS
        ) or "Hozircha kanal/guruh qo‘shilmagan."
        await callback.message.edit_text(
            "📢 <b>MAJBURIY OBUNA</b>\n\n"
            f"Holati: {'yoqilgan' if is_subscription_enabled() else 'o‘chirilgan'}\n"
            f"{channel_text}\n\n"
            "Ommaviy kanal uchun @username yuboring.\n"
            "Yopiq kanal uchun: <code>-100... | https://t.me/+taklif_havolasi</code>\n"
            "Bot kanal/guruhda administrator bo‘lishi kerak.",
            parse_mode="HTML",
            reply_markup=admin_channels_keyboard(),
        )
    elif action == "channel_add":
        if not is_owner(callback.from_user.id):
            await callback.message.answer("Faqat asosiy admin sozlay oladi.")
            return
        await state.clear()
        await state.set_state(AdminChannelState.waiting_for_channel)
        await callback.message.answer(
            "Kanal/guruhni yuboring: @username\n"
            "Yopiq kanal: -1001234567890 | https://t.me/+invite\n"
            "Bekor qilish: /bekor"
        )
    elif action.startswith("channel_remove:"):
        if not is_owner(callback.from_user.id):
            await callback.message.answer("Faqat asosiy admin sozlay oladi.")
            return
        try:
            index = int(action.rsplit(":", 1)[1])
            removed = REQUIRED_CHANNELS[index]
            remove_required_channel(index)
        except (ValueError, IndexError):
            await callback.message.answer("Kanal topilmadi yoki allaqachon o‘chirilgan.")
            return
        await callback.message.edit_text(
            f"✅ <code>{html.escape(removed)}</code> majburiy obunadan olib tashlandi.",
            parse_mode="HTML",
            reply_markup=admin_channels_keyboard(),
        )
    elif action == "subscription_toggle":
        if not is_owner(callback.from_user.id):
            await callback.message.answer("Faqat asosiy admin sozlay oladi.")
            return
        set_subscription_enabled(not is_subscription_enabled())
        await callback.message.edit_text(
            "⚙️ <b>BOT SOZLAMALARI</b>\n\n"
            f"Majburiy obuna: {'Yoqilgan' if is_subscription_enabled() else 'O‘chirilgan'}\n"
            f"Kanallar/guruhlar: {len(REQUIRED_CHANNELS)} ta\n"
            f"Qo‘shimcha adminlar: {len(ADMINS - {ADMIN_ID})} ta",
            parse_mode="HTML",
            reply_markup=admin_settings_keyboard(),
        )
    elif action == "admins":
        if not is_owner(callback.from_user.id):
            await callback.message.answer("Faqat asosiy admin adminlarni boshqara oladi.")
            return
        admin_lines = "\n".join(f"• <code>{user_id}</code>" for user_id in sorted(ADMINS))
        await callback.message.edit_text(
            "👮 <b>ADMINLAR</b>\nAsosiy admin va qo‘shimcha adminlar:\n\n" + admin_lines,
            parse_mode="HTML",
            reply_markup=admin_admins_keyboard(),
        )
    elif action == "admin_back":
        await callback.message.edit_text(
            "👮 <b>ADMINLAR</b>\nAsosiy admin va qo‘shimcha adminlar:\n\n"
            + "\n".join(f"• <code>{user_id}</code>" for user_id in sorted(ADMINS)),
            parse_mode="HTML",
            reply_markup=admin_admins_keyboard(),
        )
    elif action == "movies":
        if not is_owner(callback.from_user.id):
            await callback.message.answer("Kino katalogini faqat asosiy admin tahrirlay oladi.")
            return
        categories = movie_catalog.categories()
        text = (
            "🎬 <b>KINO KATALOGI</b>\n\n"
            f"Katalogdagi kinolar: {len(movie_catalog.MOVIES)} ta\n"
            f"Kategoriyalar: {', '.join(html.escape(item) for item in categories) or 'hali yo‘q'}\n\n"
            "Yangi kino qo‘shishda kanal postining message ID raqami, nomi va kategoriyasini kiriting."
        )
        await callback.message.edit_text(
            text,
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="➕ Kino qo‘shish", callback_data="admin:movie_add")],
                [InlineKeyboardButton(text="📥 Ko‘p kino import qilish", callback_data="admin:movie_bulk")],
                [InlineKeyboardButton(text="📨 Eski postlarni kanaldan import qilish", callback_data="admin:movie_import_old")],
                [InlineKeyboardButton(text="🗑 Kino o‘chirish", callback_data="admin:movie_remove")],
                [InlineKeyboardButton(text="🔙 Admin panel", callback_data="admin:panel")],
            ]),
        )
    elif action == "movie_add":
        if not is_owner(callback.from_user.id):
            await callback.message.answer("Kino katalogini faqat asosiy admin tahrirlay oladi.")
            return
        await state.clear()
        await state.set_state(AdminMovieState.waiting_for_code)
        await callback.message.answer(
            "Kino joylangan kanal postining message ID (kino kodi)ni yuboring.\nBekor qilish: /bekor"
        )
    elif action == "movie_remove":
        if not is_owner(callback.from_user.id):
            await callback.message.answer("Kino katalogini faqat asosiy admin tahrirlay oladi.")
            return
        await state.clear()
        await state.set_state(AdminMovieState.waiting_for_code)
        await state.update_data(admin_movie_action="remove")
        await callback.message.answer("O‘chiriladigan kino kodini yuboring. Bekor qilish: /bekor")
    elif action == "movie_bulk":
        if not is_owner(callback.from_user.id):
            await callback.message.answer("Kino katalogini faqat asosiy admin tahrirlay oladi.")
            return
        await state.clear()
        await state.set_state(AdminMovieState.waiting_for_bulk)
        await callback.message.answer(
            "Har bir kino uchun bitta qator yuboring:\n"
            "<code>kanal_post_ID | kino nomi | kategoriya</code>\n\n"
            "Masalan:\n<code>24 | Yangi davr denazavrlari | Fantastik</code>\n"
            "Bir xabarda 50 qatorgacha. Kanal postining ID raqami mavjud kino kodiga teng bo‘lsin.\n"
            "Bekor qilish: /bekor",
            parse_mode="HTML",
        )
    elif action == "movie_import_old":
        if not is_owner(callback.from_user.id):
            await callback.message.answer("Kino katalogini faqat asosiy admin tahrirlay oladi.")
            return
        await state.clear()
        await state.set_state(AdminMovieState.waiting_for_old_posts)
        await callback.message.answer(
            "Eski kino postlarini kino kanalingizdan shu chatga forward qiling (bir nechta postni belgilab birga yuborish mumkin).\n"
            "Bot postdagi izohdan kino nomi/kategoriyasini aniqlashga urinadi.\n"
            "Tugatish: /tayyor · Bekor qilish: /bekor"
        )
    elif action == "admin_add":
        if not is_owner(callback.from_user.id):
            await callback.message.answer("Faqat asosiy admin admin qo‘sha oladi.")
            return
        await state.clear()
        await state.update_data(admin_user_action="add_admin")
        await state.set_state(AdminUserState.waiting_for_user_id)
        await callback.message.answer("Yangi adminning Telegram ID raqamini yuboring. Bekor qilish: /bekor")
    elif action.startswith("admin_remove:"):
        if not is_owner(callback.from_user.id):
            await callback.message.answer("Faqat asosiy admin adminlarni boshqara oladi.")
            return
        try:
            target_id = int(action.rsplit(":", 1)[1])
        except ValueError:
            await callback.message.answer("Admin ID noto‘g‘ri.")
            return
        if target_id == ADMIN_ID:
            await callback.message.answer("Asosiy adminni olib tashlab bo‘lmaydi.")
            return
        remove_admin(target_id)
        await callback.message.edit_text(
            f"✅ <code>{target_id}</code> adminlikdan olindi.",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="🔙 Adminlar ro‘yxati", callback_data="admin:admin_back")
            ]]),
        )
    elif action == "stats":
        await callback.message.answer(
            admin_stats_text(), parse_mode="HTML", reply_markup=admin_panel_keyboard()
        )
    elif action == "broadcast":
        await state.clear()
        await state.set_state(BroadcastState.waiting_for_message)
        await callback.message.answer(
            "📨 Obunachilarga yuboriladigan matn, rasm yoki videoni yuboring.\n"
            "Bekor qilish: /bekor",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="❌ Bekor qilish", callback_data="admin:cancel")
            ]]),
        )
    elif action in ("ban", "unban"):
        await state.clear()
        await state.update_data(admin_user_action=action)
        await state.set_state(AdminUserState.waiting_for_user_id)
        verb = "bloklamoqchi" if action == "ban" else "blokdan chiqarmoqchi"
        await callback.message.answer(
            f"Foydalanuvchining Telegram ID raqamini yuboring ({verb}).\nBekor qilish: /bekor",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="❌ Bekor qilish", callback_data="admin:cancel")
            ]]),
        )
    elif action == "banned":
        if not BANNED_USERS:
            text = "✅ Ban qilingan foydalanuvchilar yo‘q."
        else:
            ids = sorted(BANNED_USERS)
            chunks = []
            current = "🚫 <b>Ban qilingan foydalanuvchilar</b>\n\n"
            for user_id in ids:
                line = f"<code>{user_id}</code>\n"
                if len(current) + len(line) > 3500:
                    chunks.append(current)
                    current = ""
                current += line
            if current:
                chunks.append(current)
            text = "\n".join(chunks)
        if len(text) <= 4096:
            await callback.message.answer(
                text, parse_mode="HTML", reply_markup=admin_panel_keyboard()
            )
        else:
            await callback.message.answer(
                "🚫 <b>Ban ro‘yxati bir nechta xabarda yuborilmoqda.</b>", parse_mode="HTML"
            )
            for chunk in chunks:
                await callback.message.answer(chunk, parse_mode="HTML")
            await callback.message.answer("Admin panel:", reply_markup=admin_panel_keyboard())
    elif action == "backup":
        files = (
            extras.USERS_FILE, extras.BANNED_FILE, extras.LANG_FILE,
            extras.REFERRALS_FILE, extras.SETTINGS_FILE, extras.STATS_FILE,
            movie_catalog.CATALOG_FILE,
        )
        sent_any = False
        token = extras._NO_BTN.set(True)
        try:
            for path in files:
                if os.path.exists(path):
                    await callback.message.answer_document(FSInputFile(path))
                    sent_any = True
        except Exception as exc:
            await callback.message.answer(f"❌ Zaxira faylini yuborishda xatolik: {exc}")
        finally:
            extras._NO_BTN.reset(token)
        if not sent_any:
            await callback.message.answer("Saqlangan zaxira fayllari topilmadi.")
        await callback.message.answer("Admin panel:", reply_markup=admin_panel_keyboard())
    elif action == "top":
        ranking = sorted(extras.REFERRAL_COUNTS.items(), key=lambda item: item[1], reverse=True)[:10]
        if ranking:
            lines = ["🏆 <b>Eng ko‘p referal taklif qilganlar</b>\n"]
            lines.extend(
                f"{index}. ID <code>{user_id}</code> — {count} ta"
                for index, (user_id, count) in enumerate(ranking, 1)
            )
            text = "\n".join(lines)
        else:
            text = "🏆 Hozircha referal reytingi bo‘sh."
        await callback.message.answer(
            text, parse_mode="HTML", reply_markup=admin_panel_keyboard()
        )
    elif action == "cancel":
        await state.clear()
        await callback.message.answer(
            "❌ Amal bekor qilindi.", reply_markup=admin_panel_keyboard()
        )


@dp.message(StateFilter(AdminUserState.waiting_for_user_id))
async def admin_process_user_id(message: types.Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await state.clear()
        return
    raw_id = (message.text or "").strip()
    first_token = raw_id.split(maxsplit=1)[0].split("@", 1)[0] if raw_id else ""
    if first_token == "/bekor":
        await state.clear()
        await message.answer("❌ Amal bekor qilindi.")
        await send_admin_panel(message)
        return
    if not raw_id.isdigit() or int(raw_id) <= 0:
        await message.answer("❗️ To‘g‘ri Telegram ID raqamini yuboring yoki /bekor yozing.")
        return

    target_id = int(raw_id)
    data = await state.get_data()
    action = data.get("admin_user_action")
    await state.clear()
    if action == "add_admin":
        if not is_owner(message.from_user.id):
            await message.answer("❌ Qo‘shimcha adminni faqat asosiy admin tayinlaydi.")
        elif target_id == ADMIN_ID:
            await message.answer("Bu foydalanuvchi allaqachon asosiy admin.")
        else:
            if target_id in BANNED_USERS:
                BANNED_USERS.discard(target_id)
                save_banned()
            add_admin(target_id)
            try:
                await extras.setup_admin_chat_commands(target_id)
            except Exception as exc:
                print(f"Yangi admin buyruqlarini sozlashda xatolik: {exc}")
            await message.answer(f"✅ <code>{target_id}</code> admin qilib tayinlandi.", parse_mode="HTML")
    elif action == "ban":
        if target_id == ADMIN_ID:
            await message.answer("❌ Administratorning o‘zini bloklab bo‘lmaydi.")
        elif is_admin(target_id):
            await message.answer("❌ Admin hisobini bloklab bo‘lmaydi.")
        else:
            BANNED_USERS.add(target_id)
            save_banned()
            await message.answer(f"🚫 <code>{target_id}</code> bloklandi.", parse_mode="HTML")
    elif action == "unban":
        was_banned = target_id in BANNED_USERS
        BANNED_USERS.discard(target_id)
        save_banned()
        result = "blokdan chiqarildi" if was_banned else "ban ro‘yxatida yo‘q edi"
        await message.answer(f"✅ <code>{target_id}</code> {result}.", parse_mode="HTML")
    await send_admin_panel(message)


@dp.message(StateFilter(AdminChannelState.waiting_for_channel))
async def admin_process_channel(message: types.Message, state: FSMContext):
    if not is_owner(message.from_user.id):
        await state.clear()
        return
    raw_value = (message.text or "").strip()
    first_token = raw_value.split(maxsplit=1)[0].split("@", 1)[0] if raw_value else ""
    if first_token == "/bekor":
        await state.clear()
        await message.answer("❌ Kanal qo‘shish bekor qilindi.")
        await message.answer("Majburiy obuna kanallari:", reply_markup=admin_channels_keyboard())
        return
    channel = _parse_channel_input(raw_value)
    if not channel:
        await message.answer(
            "❗️ Format noto‘g‘ri. Ommaviy kanal uchun @username, yopiq kanal uchun:\n"
            "<code>-1001234567890 | https://t.me/+invite</code> yuboring.",
            parse_mode="HTML",
        )
        return
    if channel in REQUIRED_CHANNELS:
        await message.answer("Bu kanal allaqachon majburiy obuna ro‘yxatida.")
        return
    try:
        channel_id = channel.split("|", 1)[0].strip()
        await bot.get_chat(channel_id)
        me = await bot.get_me()
        bot_member = await bot.get_chat_member(channel_id, me.id)
        if bot_member.status not in ("administrator", "creator"):
            await message.answer(
                "❌ Botni avval ushbu kanal/guruhga administrator qilib qo‘shing, keyin qayta urinib ko‘ring."
            )
            return
    except Exception:
        await message.answer(
            "❌ Kanal/guruh topilmadi yoki botning admin huquqini tekshirib bo‘lmadi. ID/username va bot adminligini tekshiring."
        )
        return
    add_required_channel(channel)
    await state.clear()
    await message.answer("✅ Majburiy obuna ro‘yxatiga qo‘shildi.")
    await message.answer("Majburiy obuna kanallari:", reply_markup=admin_channels_keyboard())


@dp.message(StateFilter(AdminMovieState.waiting_for_code))
async def admin_movie_code(message: types.Message, state: FSMContext):
    if not is_owner(message.from_user.id):
        await state.clear()
        return
    text = (message.text or "").strip()
    first_token = text.split(maxsplit=1)[0].split("@", 1)[0] if text else ""
    if first_token == "/bekor":
        await state.clear()
        await message.answer("❌ Kino katalogi amali bekor qilindi.")
        await send_admin_panel(message)
        return
    if not text.isdigit() or int(text) <= 0:
        await message.answer("Kino kodiga musbat son yuboring yoki /bekor yozing.")
        return

    code = int(text)
    data = await state.get_data()
    if data.get("admin_movie_action") == "remove":
        await state.clear()
        if movie_catalog.remove_movie(code):
            await message.answer(f"✅ {code} kodi katalogdan o‘chirildi.")
        else:
            await message.answer("Bu kod katalogda topilmadi.")
        await send_admin_panel(message)
        return

    try:
        await bot.copy_message(
            chat_id=message.chat.id,
            from_chat_id=CHANNEL_ID,
            message_id=code,
            protect_content=True,
        )
    except Exception:
        await message.answer(
            "❌ Bu kod kanal postida topilmadi. CHANNEL_ID va kanal postining message ID sini tekshiring."
        )
        return
    await state.update_data(admin_movie_code=code)
    await state.set_state(AdminMovieState.waiting_for_title)
    await message.answer("Kino nomini yuboring:")


@dp.message(StateFilter(AdminMovieState.waiting_for_title))
async def admin_movie_title(message: types.Message, state: FSMContext):
    if not is_owner(message.from_user.id):
        await state.clear()
        return
    title = (message.text or "").strip()
    first_token = title.split(maxsplit=1)[0].split("@", 1)[0] if title else ""
    if first_token == "/bekor":
        await state.clear()
        await message.answer("❌ Kino qo‘shish bekor qilindi.")
        await send_admin_panel(message)
        return
    if not title or title.startswith("/"):
        await message.answer("Kino nomini matn qilib yuboring yoki /bekor yozing.")
        return
    await state.update_data(admin_movie_title=title)
    await state.set_state(AdminMovieState.waiting_for_category)
    await message.answer("Kino kategoriyasini yuboring (masalan: Komediya, Drama, Multfilm):")


@dp.message(StateFilter(AdminMovieState.waiting_for_category))
async def admin_movie_category(message: types.Message, state: FSMContext):
    if not is_owner(message.from_user.id):
        await state.clear()
        return
    category = movie_catalog.clean_category(message.text or "")
    first_token = category.split(maxsplit=1)[0].split("@", 1)[0] if category else ""
    if first_token == "/bekor":
        await state.clear()
        await message.answer("❌ Kino qo‘shish bekor qilindi.")
        await send_admin_panel(message)
        return
    if not category or category.startswith("/"):
        await message.answer("Kategoriyani matn qilib yuboring yoki /bekor yozing.")
        return
    data = await state.get_data()
    await state.clear()
    try:
        added = movie_catalog.add_movie(
            data["admin_movie_code"], data["admin_movie_title"], category
        )
    except (ValueError, OSError) as exc:
        await message.answer(f"❌ Kino katalogga yozilmadi: {html.escape(str(exc))}", parse_mode="HTML")
        return
    if not added:
        await message.answer("Bu kino kodi katalogda bor. Avval eskisini o‘chirib, qayta qo‘shing.")
        return
    await message.answer(
        f"✅ <b>{html.escape(data['admin_movie_title'])}</b> kino katalogga qo‘shildi.\n"
        f"Kategoriya: {html.escape(category)} · Kod: <code>{data['admin_movie_code']}</code>",
        parse_mode="HTML",
    )
    await send_admin_panel(message)


@dp.message(StateFilter(AdminMovieState.waiting_for_bulk))
async def admin_movie_bulk(message: types.Message, state: FSMContext):
    if not is_owner(message.from_user.id):
        await state.clear()
        return
    raw_text = (message.text or "").strip()
    first_token = raw_text.split(maxsplit=1)[0].split("@", 1)[0] if raw_text else ""
    if first_token == "/bekor":
        await state.clear()
        await message.answer("❌ Kino importi bekor qilindi.")
        await send_admin_panel(message)
        return
    lines = [line.strip() for line in raw_text.splitlines() if line.strip()]
    if not lines or len(lines) > 50:
        await message.answer("Bir xabarda 1–50 ta kino qatori yuboring yoki /bekor yozing.")
        return

    rows = []
    malformed = 0
    for line in lines:
        parts = [part.strip() for part in line.split("|", 2)]
        if len(parts) != 3 or not parts[0].isdigit():
            malformed += 1
            continue
        rows.append({"code": int(parts[0]), "title": parts[1], "category": parts[2]})
    try:
        added, skipped = movie_catalog.add_movies(rows)
    except OSError as exc:
        await state.clear()
        await message.answer(f"❌ Katalog saqlanmadi: {html.escape(str(exc))}", parse_mode="HTML")
        return
    await state.clear()
    await message.answer(
        f"✅ Import yakunlandi. Qo‘shildi: {added} ta. O‘tkazib yuborildi: {skipped + malformed} ta."
    )
    await send_admin_panel(message)


@dp.message(StateFilter(AdminMovieState.waiting_for_old_posts))
async def admin_import_old_movie_posts(message: types.Message, state: FSMContext):
    if not is_owner(message.from_user.id):
        await state.clear()
        return
    text = (message.text or "").strip()
    first_token = text.split(maxsplit=1)[0].split("@", 1)[0] if text else ""
    if first_token in ("/bekor", "/tayyor"):
        await state.clear()
        if first_token == "/bekor":
            await message.answer("❌ Eski postlarni import qilish bekor qilindi.")
        else:
            await message.answer("✅ Eski postlar import qilindi. Mini App katalogi yangilandi.")
        await send_admin_panel(message)
        return

    origin = getattr(message, "forward_origin", None)
    origin_chat = getattr(origin, "chat", None)
    origin_message_id = getattr(origin, "message_id", None)
    if origin_chat is None and message.forward_from_chat:
        origin_chat = message.forward_from_chat
        origin_message_id = message.forward_from_message_id

    if not origin_chat or not origin_message_id:
        await message.answer("Kino kanalidan forward qilingan postni yuboring yoki /tayyor yozing.")
        return
    if origin_chat.id != CHANNEL_ID:
        await message.answer("Bu post sozlangan kino kanalidan emas. To‘g‘ri kanaldan forward qiling.")
        return

    caption = message.caption or message.text or ""
    if not caption.strip():
        await message.answer(
            f"Post kodi {origin_message_id}; izoh bo‘sh ekan. Kino nomi/kategoriyasi yo‘qligi uchun o‘tkazib yuborildi."
        )
        return
    parsed = movie_catalog.parse_movie_caption(caption, origin_message_id)
    try:
        changed = movie_catalog.upsert_movie(parsed)
    except OSError as exc:
        await message.answer(f"❌ Katalogga yozib bo‘lmadi: {html.escape(str(exc))}", parse_mode="HTML")
        return
    if changed:
        await message.answer(
            f"✅ <b>{html.escape(parsed['title'])}</b> → {html.escape(parsed['category'])} · "
            f"kod <code>{origin_message_id}</code>",
            parse_mode="HTML",
        )
    else:
        await message.answer(f"ℹ️ {origin_message_id} kodi katalogda bor, o‘zgarish yo‘q.")

@dp.message(Command("stats"))
async def stats_command(message: types.Message):
    if not is_admin(message.from_user.id):
        return
    await message.answer(
        admin_stats_text(), parse_mode="HTML", reply_markup=admin_panel_keyboard()
    )


@dp.pre_checkout_query()
async def stars_pre_checkout(pre_checkout_query: types.PreCheckoutQuery):
    if (
        pre_checkout_query.currency != "XTR"
        or pre_checkout_query.total_amount != 5
        or not pre_checkout_query.invoice_payload.startswith("support:")
    ):
        await pre_checkout_query.answer(ok=False, error_message="To‘lov ma’lumoti yaroqsiz.")
        return
    await pre_checkout_query.answer(ok=True)


@dp.message(F.successful_payment)
async def stars_payment_success(message: types.Message):
    payment = message.successful_payment
    if payment.currency == "XTR" and payment.invoice_payload.startswith("support:"):
        await message.answer("⭐ Rahmat! Ixtiyoriy yordamingiz uchun tashakkur.")

@dp.message(Command("reklama"))
async def reklama_start(message: types.Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    await state.set_state(BroadcastState.waiting_for_message)
    await message.answer(
        "📨 Reklama sifatida yubormoqchi bo'lgan xabaringizni yuboring.\n\n"
        "Matn, rasm, video — nima yuborsangiz, hammasi obunachilarga aynan shu holicha yetkaziladi.\n\n"
        "Bekor qilish uchun /bekor yozing."
    )

@dp.message(Command("bekor"), StateFilter(BroadcastState.waiting_for_message))
async def reklama_cancel(message: types.Message, state: FSMContext):
    await state.clear()
    await message.answer("❌ Reklama yuborish bekor qilindi.")
    if is_admin(message.from_user.id):
        await send_admin_panel(message)


@dp.message(Command("bekor"), StateFilter(AdminUserState.waiting_for_user_id))
async def admin_user_action_cancel(message: types.Message, state: FSMContext):
    await state.clear()
    await message.answer("❌ Amal bekor qilindi.")
    if is_admin(message.from_user.id):
        await send_admin_panel(message)


@dp.message(Command("bekor"), StateFilter(AdminChannelState.waiting_for_channel))
@dp.message(Command("bekor"), StateFilter(AdminMovieState.waiting_for_code))
@dp.message(Command("bekor"), StateFilter(AdminMovieState.waiting_for_title))
@dp.message(Command("bekor"), StateFilter(AdminMovieState.waiting_for_category))
@dp.message(Command("bekor"), StateFilter(AdminMovieState.waiting_for_bulk))
@dp.message(Command("bekor"), StateFilter(AdminMovieState.waiting_for_old_posts))
async def admin_catalog_cancel(message: types.Message, state: FSMContext):
    if not is_owner(message.from_user.id):
        await state.clear()
        return
    await state.clear()
    await message.answer("❌ Admin amali bekor qilindi.")
    await send_admin_panel(message)

@dp.message(StateFilter(BroadcastState.waiting_for_message))
async def reklama_send(message: types.Message, state: FSMContext):
    await state.clear()
    total = len(ALL_USERS)
    sent = 0
    blocked = 0

    _no_btn_token = extras._NO_BTN.set(True)  # reklamaga tugma qo'shilmasin
    try:
        status_msg = await message.answer(f"⏳ Yuborilmoqda... 0/{total}")

        for idx, user_id in enumerate(list(ALL_USERS), start=1):
            try:
                await bot.copy_message(
                    chat_id=user_id,
                    from_chat_id=message.chat.id,
                    message_id=message.message_id
                )
                sent += 1
            except Exception:
                blocked += 1

            await asyncio.sleep(0.05)

            if idx % 25 == 0:
                try:
                    await status_msg.edit_text(f"⏳ Yuborilmoqda... {idx}/{total}")
                except Exception:
                    pass

        await status_msg.edit_text(
            f"✅ **Reklama yuborildi!**\n\n"
            f"📬 Yetkazildi: {sent} ta\n"
            f"🚫 Yetkazilmadi (bloklagan/o'chirgan): {blocked} ta",
            parse_mode="Markdown"
        )
    finally:
        extras._NO_BTN.reset(_no_btn_token)

    await send_admin_panel(message)

def generate_search_keyboard(user_id: int, page: int, total_pages: int, current_items_count: int):
    keyboard_layout = []
    row1 = []
    row2 = []
    for i in range(1, current_items_count + 1):
        btn = InlineKeyboardButton(text=str(i), callback_data=f"song_idx_{user_id}_{i-1}")
        if i <= 5:
            row1.append(btn)
        else:
            row2.append(btn)

    if row1: keyboard_layout.append(row1)
    if row2: keyboard_layout.append(row2)

    nav_row = []
    if page > 0:
        nav_row.append(InlineKeyboardButton(text="⬅️ Orqaga", callback_data=f"song_page_{user_id}_{page-1}"))

    nav_row.append(InlineKeyboardButton(text=f"📄 {page+1}/{total_pages}", callback_data="noop"))

    if page < total_pages - 1:
        nav_row.append(InlineKeyboardButton(text="Keyingisi ➡️", callback_data=f"song_page_{user_id}_{page+1}"))

    if nav_row:
        keyboard_layout.append(nav_row)

    keyboard_layout.append([InlineKeyboardButton(text="❌ Bekor qilish", callback_data="cancel_search")])

    return InlineKeyboardMarkup(inline_keyboard=keyboard_layout)

def get_page_content(user_id: int, page: int):
    urls = USER_SEARCH_RESULTS.get(user_id, [])
    titles = USER_SEARCH_TITLES.get(user_id, [])
    start_idx = page * 5
    end_idx = start_idx + 5
    return urls[start_idx:end_idx], titles[start_idx:end_idx]

# StateFilter(None) qo'shildi, shunda foydalanuvchi state (masalan fikr yozish) ichida bo'lsa bu ishlamaydi
@dp.message(F.text & ~F.text.startswith("/"), StateFilter(None))
async def handle_all_messages(message: types.Message):
    if not message.from_user:
        return
    user_id = message.from_user.id
    is_group = message.chat.type != "private"

    # Guruhda bot faqat havola yuborilganda ishlaydi, oddiy suhbatga aralashmaydi
    if is_group:
        _t = (message.text or "").strip()
        if not (_t.startswith("http://") or _t.startswith("https://")):
            return

    if is_banned(user_id):
        if not is_group:
            await message.answer(t(user_id, "banned"))
        return

    if not await check_user_subscriptions(user_id):
        await send_subscription_widget(message)
        return

    text = message.text.strip()

    if text.isdigit():
        movie_code = int(text)
        try:
            await bot.copy_message(
                chat_id=message.chat.id,
                from_chat_id=CHANNEL_ID,
                message_id=movie_code,
                protect_content=True
            )
        except Exception as e:
            await message.answer(
                f"❌ Xatolik yuz berdi (Bunday kodli kino topilmadi):\n\n`{e}`",
                parse_mode="Markdown"
            )

    elif text.startswith("http://") or text.startswith("https://"):
        if extras.is_youtube(text):
            await message.answer(extras.youtube_text(user_id))
            return
        if not extras.is_supported_video_url(text):
            await message.answer("❌ Instagram yoki TikTok havolasini yuboring.")
            return
        if not extras.can_download(user_id):
            await message.answer(extras.limit_text(user_id))
            return
        processing_msg = await message.answer(t(user_id, "downloading_video"))

        # Har bir so'rov uchun alohida fayl nomi (bir vaqtda yuklaganlar bir-birini buzmasligi uchun)
        output_template = f"video_{user_id}_{message.message_id}.mp4"
        ydl_opts = {
            'format': 'b',
            'outtmpl': output_template,
            'http_headers': {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'}
        }

        try:
            def download_video():
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    return ydl.extract_info(text, download=True)

            video_info = await run_heavy(download_video)
            video_file = types.FSInputFile(output_template)

            caption_text = t(user_id, "video_caption")

            await message.answer_video(
                video=video_file, caption=caption_text, parse_mode="Markdown",
                reply_markup=mp3_keyboard(user_id, text, video_info),
            )
            extras.register_download(user_id)

            if os.path.exists(output_template):
                os.remove(output_template)

            await processing_msg.delete()
        except Exception as e:
            if os.path.exists(output_template):
                os.remove(output_template)
            err_msg = t(user_id, "video_error").format(e=e)
            await processing_msg.edit_text(err_msg)

    else:
        processing_msg = await message.answer("🎵 Qo'shiqlar qidirilmoqda, iltimos kuting...")
        try:
            ydl_opts = {
                'extract_flat': True,
                'skip_download': True,
                'http_headers': {
                    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
                }
            }
            def search_songs():
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    return ydl.extract_info(f"scsearch30:{text}", download=False)

            info = await run_heavy(search_songs)
            entries = info.get('entries', [])

            if not entries:
                await processing_msg.edit_text("❌ Hech qanday qo'shiq topilmadi.")
                return

            video_ids = []
            video_titles = []

            for entry in entries:
                title = entry.get('title', '')
                url = entry.get('webpage_url') or entry.get('url', '')

                if not title or not url:
                    continue

                if not str(url).startswith('http'):
                    url = "https://soundcloud.com" + str(url)

                if url not in video_ids:
                    video_ids.append(url)
                    video_titles.append(title)

                if len(video_ids) >= 15:
                    break

            if not video_ids:
                await processing_msg.edit_text("❌ Afsuski, bu so'rov bo'yicha qo'shiqlar topilmadi.")
                return

            USER_SEARCH_RESULTS[user_id] = video_ids
            USER_SEARCH_TITLES[user_id] = video_titles

            page = 0
            USER_CURRENT_PAGE[user_id] = page
            total_pages = (len(video_ids) + 4) // 5

            page_urls, page_titles = get_page_content(user_id, page)

            result_text = f"🔍 <b>Qidiruv natijasi: {html.escape(text)}</b> (Sahifa {page+1}/{total_pages})\n\n"
            for idx, title in enumerate(page_titles, 1):
                result_text += f"<b>{idx}.</b> {html.escape(title)}\n"

            keyboard = generate_search_keyboard(user_id, page, total_pages, len(page_urls))
            await processing_msg.edit_text(result_text, parse_mode="HTML", reply_markup=keyboard)
        except Exception as e:
            await processing_msg.edit_text(f"❌ Qidirishda xatolik yuz berdi: {e}")

@dp.callback_query(F.data.startswith("song_page_"))
async def change_song_page(callback: types.CallbackQuery):
    if not await check_user_subscriptions(callback.from_user.id):
        await send_subscription_widget(callback)
        return
    parts = callback.data.split("_")
    target_user_id = int(parts[2])
    page = int(parts[3])

    if callback.from_user.id != target_user_id:
        await callback.answer("❌ Bu tugma boshqa foydalanuvchiga tegishli!", show_alert=True)
        return

    urls = USER_SEARCH_RESULTS.get(target_user_id, [])
    titles = USER_SEARCH_TITLES.get(target_user_id, [])

    if not urls:
        await callback.answer("❌ Qidiruv muddati tugagan. Qaytadan qidiring.", show_alert=True)
        return

    total_pages = (len(urls) + 4) // 5
    if page < 0 or page >= total_pages:
        await callback.answer("❌ Sahifa topilmadi. Qaytadan qidiring.", show_alert=True)
        return

    USER_CURRENT_PAGE[target_user_id] = page
    page_urls, page_titles = get_page_content(target_user_id, page)

    result_text = f"🔍 <b>Qidiruv natijalari</b> (Sahifa {page+1}/{total_pages})\n\n"
    for idx, title in enumerate(page_titles, 1):
        result_text += f"<b>{idx}.</b> {html.escape(title)}\n"

    keyboard = generate_search_keyboard(target_user_id, page, total_pages, len(page_urls))

    try:
        await callback.message.edit_text(result_text, parse_mode="HTML", reply_markup=keyboard)
    except Exception:
        pass
    await callback.answer()

@dp.callback_query(F.data == "noop")
async def noop_callback(callback: types.CallbackQuery):
    await callback.answer()

@dp.callback_query(F.data.startswith("song_idx_"))
async def download_indexed_song(callback: types.CallbackQuery):
    if is_banned(callback.from_user.id):
        await callback.answer(t(callback.from_user.id, "banned"), show_alert=True)
        return
    if not await check_user_subscriptions(callback.from_user.id):
        await send_subscription_widget(callback)
        return
    parts = callback.data.split("_")
    target_user_id = int(parts[2])
    local_idx = int(parts[3])

    current_user_id = callback.from_user.id

    if current_user_id != target_user_id:
        await callback.answer("❌ Bu tugma boshqa foydalanuvchiga tegishli!", show_alert=True)
        return

    urls = USER_SEARCH_RESULTS.get(current_user_id, [])
    current_page = USER_CURRENT_PAGE.get(current_user_id, 0)
    if local_idx < 0 or local_idx >= 5:
        await callback.answer("❌ Tanlov noto'g'ri.", show_alert=True)
        return
    global_idx = (current_page * 5) + local_idx

    if current_user_id not in USER_SEARCH_RESULTS or global_idx < 0 or global_idx >= len(urls):
        await callback.answer("❌ Qidiruv eskirgan. Iltimos, qo'shiqni qaytadan qidiring.", show_alert=True)
        return

    song_url = urls[global_idx]
    if not extras.can_download(current_user_id):
        await callback.answer(extras.limit_text(current_user_id, short=True), show_alert=True)
        return
    status_msg = await callback.message.answer("⏳ Tanlangan qo'shiq yuklab olinmoqda, iltimos kuting...")

    output_base = f"song_{current_user_id}_{secrets.token_hex(4)}"
    output_template = f"{output_base}.mp3"
    ydl_opts = {
        'format': 'bestaudio/best',
        'outtmpl': output_base + '.%(ext)s',
        'postprocessors': [{
            'key': 'FFmpegExtractAudio',
            'preferredcodec': 'mp3',
            'preferredquality': '192',
        }],
        'max_filesize': 50 * 1024 * 1024,
        'http_headers': {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
        }
    }

    try:
        def download_audio():
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                ydl.download([song_url])

        await run_heavy(download_audio)
        actual_file = output_template

        if os.path.exists(actual_file):
            audio_file = types.FSInputFile(actual_file)
            caption_text = (
                "🎵 **Marhamat, siz so'ragan qo'shiq!**\n\n"
                "📥 *Musiqa yuklab oluvchi bot: @turkistonn_bot*"
            )
            await callback.message.answer_audio(audio=audio_file, caption=caption_text, parse_mode="Markdown")
            extras.register_download(current_user_id)
        else:
            await callback.message.answer("❌ Qo'shiq faylini tayyorlab bo'lmadi.")

        await status_msg.delete()
        await callback.answer()
    except Exception as e:
        await status_msg.edit_text(f"❌ Qo'shiqni yuklab bo'lmadi.\n\nXatolik: {e}")
    finally:
        for name in os.listdir("."):
            if name.startswith(output_base):
                try:
                    os.remove(name)
                except OSError:
                    pass

@dp.callback_query(F.data.startswith("vid_mp3_"))
async def video_to_mp3(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    if is_banned(user_id):
        await callback.answer(t(user_id, "banned"), show_alert=True)
        return
    if not await check_user_subscriptions(user_id):
        await send_subscription_widget(callback)
        return

    key = callback.data[len("vid_mp3_"):]
    entry = VIDEO_URLS.get(key)
    if not entry:
        await callback.answer("❌ Havola eskirgan. Videoni qaytadan yuboring.", show_alert=True)
        return
    url = entry["url"]
    song = entry.get("music")  # {"artist": ..., "track": ...} yoki None
    if not extras.can_download(user_id):
        await callback.answer(extras.limit_text(user_id, short=True), show_alert=True)
        return

    await callback.answer("⏳")
    if song:
        label = f"{song['artist']} — {song['track']}" if song["artist"] else song["track"]
        status_msg = await callback.message.answer(f"🔎 Qo'shiq topildi: {label}\n⏳ To'liq asl nusxasi qidirilmoqda...")
    else:
        status_msg = await callback.message.answer("⏳ Musiqa tayyorlanmoqda, iltimos kuting...")

    base = f"mp3_{user_id}_{key}"
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
    }
    ydl_opts = {
        'format': 'bestaudio/best',
        'outtmpl': base + '.%(ext)s',
        'postprocessors': [{
            'key': 'FFmpegExtractAudio',
            'preferredcodec': 'mp3',
            'preferredquality': '192',
        }],
        'max_filesize': 50 * 1024 * 1024,
        'http_headers': headers,
    }
    actual_file = base + ".mp3"

    def cleanup():
        # to'liq tushmay qolgan vaqtinchalik fayllarni ham o'chiramiz
        for name in os.listdir("."):
            if name.startswith(base):
                try:
                    os.remove(name)
                except OSError:
                    pass

    async def fetch(target_url: str) -> bool:
        def _download():
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                ydl.download([target_url])
        await run_heavy(_download)
        return os.path.exists(actual_file)

    try:
        got_original = False

        # 1-qadam: qo'shiq nomi ma'lum bo'lsa, SoundCloud'dan asl, to'liq nusxasini qidiramiz
        if song:
            try:
                query = f"{song['artist']} {song['track']}".strip()

                def _search():
                    opts = {'extract_flat': True, 'skip_download': True, 'quiet': True, 'http_headers': headers}
                    with yt_dlp.YoutubeDL(opts) as ydl:
                        return ydl.extract_info(f"scsearch10:{query}", download=False)

                result = await run_heavy(_search)
                entries = []
                for e in (result or {}).get('entries', []) or []:
                    link = e.get('webpage_url') or e.get('url') or ''
                    if link and not str(link).startswith('http'):
                        link = "https://soundcloud.com" + str(link)
                    entries.append({**e, 'webpage_url': link})

                match = music.pick_best_match(entries, song["artist"], song["track"])
                if match:
                    got_original = await fetch(match["url"])
            except Exception as e:
                print(f"Asl qo'shiqni topishda xatolik: {e}")
            if not got_original:
                cleanup()  # keyingi urinish uchun toza joy

        # 2-qadam: topilmasa, videodagi ovozni ajratib beramiz
        if not got_original:
            if not await fetch(url):
                await status_msg.edit_text("❌ Musiqani tayyorlab bo'lmadi.")
                return

        if got_original:
            caption_text = (
                f"🎵 <b>{html.escape(label)}</b>\n\n"
                "📥 <i>Musiqa yuklab oluvchi bot: @turkistonn_bot</i>"
            )
            await callback.message.answer_audio(
                audio=types.FSInputFile(actual_file), caption=caption_text, parse_mode="HTML",
                performer=song["artist"] or None, title=song["track"],
            )
        else:
            note = "asl nusxasi topilmadi, videodagi ovoz yuborildi" if song else "videodagi ovoz"
            caption_text = (
                f"🎵 <b>Videodagi musiqa</b> ({note})\n\n"
                "📥 <i>Musiqa yuklab oluvchi bot: @turkistonn_bot</i>"
            )
            await callback.message.answer_audio(
                audio=types.FSInputFile(actual_file), caption=caption_text, parse_mode="HTML"
            )
        extras.register_download(user_id)
        await status_msg.delete()
    except Exception as e:
        await status_msg.edit_text(f"❌ Musiqani yuklab bo'lmadi.\n\nXatolik: {e}")
    finally:
        cleanup()


@dp.callback_query(F.data == "cancel_search")
async def cancel_search_callback(callback: types.CallbackQuery):
    await callback.message.edit_text("❌ Qidiruv bekor qilindi.")
    await callback.answer()

async def main():
    logging.basicConfig(level=logging.INFO)

    dp.include_router(referral.router)
    dp.include_router(language.router)
    dp.include_router(feedback.router)
    dp.include_router(ban.router)
    # dp.include_router(autoforward.router)
    dp.include_router(inline_search.router)

    if WEBHOOK_BASE:
        await run_webhook()
        return

    # Lokal rejim. Render'dagi bot ishlab turgan bo'lsa, uni uzib qo'ymaymiz.
    if (await bot.get_webhook_info()).url and os.environ.get("FORCE_POLLING") != "1":
        print("Bot serverda (webhook) ishlayapti. Lokal ishga tushirish uni to'xtatib qo'yadi.\n"
              "Baribir kerak bo'lsa: FORCE_POLLING=1")
        await bot.session.close()
        return
    await bot.delete_webhook(drop_pending_updates=True)
    print("Bot polling rejimida ishga tushdi...")
    await dp.start_polling(bot)


async def run_webhook():
    global _main_loop
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:  # Windows
            pass

    await dp.emit_startup(bot=bot, dispatcher=dp, **dp.workflow_data)
    _main_loop = loop
    # Kutib turgan xabarlar o'chirilmaydi: aynan ular serverni uyg'otgan bo'lishi mumkin.
    await bot.set_webhook(
        WEBHOOK_BASE + WEBHOOK_PATH,
        secret_token=WEBHOOK_SECRET,
        allowed_updates=dp.resolve_used_update_types(),
    )
    autosave = asyncio.create_task(storage.autosave_loop())
    print("Bot webhook rejimida ishga tushdi...")

    await stop.wait()
    # Webhook ataylab o'chirilmaydi, aks holda uxlagan serverni hech narsa uyg'otmaydi.
    autosave.cancel()
    try:
        await asyncio.to_thread(storage.save_if_changed)
    except Exception as exc:
        print(f"Yakuniy saqlashda xatolik: {exc}")
    await bot.session.close()

if __name__ == "__main__":
    keep_alive()
    asyncio.run(main())
