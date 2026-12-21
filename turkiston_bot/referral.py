from urllib.parse import quote

from aiogram import Router, types
from aiogram.filters import Command
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton

from shared import (
    bot, REFERRAL_COUNTS, REFERRED_BY, save_referrals, t, get_lang
)

router = Router()

# /referal xabari: havola matn ichida ko'rsatilmaydi, bitta tugma bosilganda ulashiladi
REFERAL_TEXTS = {
    "uz": (
        "👥 Do'stlaringizni taklif qiling!\n\n"
        "📊 Hozirgacha taklif qilganlaringiz: {count} ta\n\n"
        "Pastdagi tugmani bosing, do'stingizni tanlang va taklif havolangiz unga yuboriladi. "
        "Do'stingiz shu havola orqali botga kirsa, avtomatik hisoblanadi.\n\n"
        "🏆 Reyting va mukofotlar: /top"
    ),
    "ru": (
        "👥 Приглашайте друзей!\n\n"
        "📊 Всего приглашено: {count}\n\n"
        "Нажмите кнопку ниже, выберите друга, и ему отправится ваша ссылка-приглашение. "
        "Если друг зайдет в бот по этой ссылке, он засчитается автоматически.\n\n"
        "🏆 Рейтинг и награды: /top"
    ),
    "en": (
        "👥 Invite your friends!\n\n"
        "📊 Total invited: {count}\n\n"
        "Tap the button below, pick a friend, and your invite link will be sent to them. "
        "If your friend starts the bot using this link, it will be counted automatically.\n\n"
        "🏆 Ranking and rewards: /top"
    ),
}
SHARE_BUTTON_TEXTS = {
    "uz": "📤 Do'stlarga ulashish",
    "ru": "📤 Поделиться с друзьями",
    "en": "📤 Share with friends",
}
SHARE_MESSAGE_TEXTS = {
    "uz": "🎬 Kinolar, video va qo'shiqlar yuklab beradigan zo'r bot!",
    "ru": "🎬 Отличный бот: фильмы, видео и музыка!",
    "en": "🎬 Great bot for movies, videos and music!",
}


async def register_referral(new_user_id: int, referrer_id: int):
    """/start 123456 orqali kelgan foydalanuvchini referal sifatida ro'yxatdan o'tkazish."""
    if referrer_id == new_user_id:
        return
    if new_user_id in REFERRED_BY:
        return  # Bu foydalanuvchi allaqachon kimningdir referali sifatida qayd etilgan

    REFERRED_BY[new_user_id] = referrer_id
    REFERRAL_COUNTS[referrer_id] = REFERRAL_COUNTS.get(referrer_id, 0) + 1
    save_referrals()

    try:
        count = REFERRAL_COUNTS[referrer_id]
        # Taklif qilgan odamning tiliga qarab xabar yuboramiz
        text = t(referrer_id, "referral_notify").format(count=count)
        await bot.send_message(
            referrer_id,
            text,
            parse_mode="Markdown"
        )
    except Exception:
        pass  # Referer botni bloklagan bo'lishi mumkin


@router.message(Command("referal"))
async def referal_info(message: types.Message):
    user_id = message.from_user.id
    lang = get_lang(user_id)
    bot_info = await bot.get_me()
    link = f"https://t.me/{bot_info.username}?start={user_id}"
    count = REFERRAL_COUNTS.get(user_id, 0)

    text = REFERAL_TEXTS.get(lang, REFERAL_TEXTS["uz"]).format(count=count)
    share_text = SHARE_MESSAGE_TEXTS.get(lang, SHARE_MESSAGE_TEXTS["uz"])
    share_url = (
        f"https://t.me/share/url?url={quote(link, safe='')}"
        f"&text={quote(share_text, safe='')}"
    )

    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(
                text=SHARE_BUTTON_TEXTS.get(lang, SHARE_BUTTON_TEXTS["uz"]),
                url=share_url,
            )]
        ]
    )

    await message.answer(text, reply_markup=keyboard)
