from aiogram import Router, F, types
from aiogram.filters import Command
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton

from shared import USER_LANG, save_langs, get_main_menu, t

router = Router()

LANG_NAMES = {"uz": "🇺🇿 O'zbekcha", "ru": "🇷🇺 Русский", "en": "🇬🇧 English"}

def lang_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=name, callback_data=f"setlang_{code}")]
            for code, name in LANG_NAMES.items()
        ]
    )

@router.message(Command("til"))
async def choose_lang(message: types.Message):
    await message.answer("🌐 Tilni tanlang / Choose language / Выберите язык:", reply_markup=lang_keyboard())

@router.callback_query(F.data.startswith("setlang_"))
async def set_lang(callback: types.CallbackQuery):
    lang = callback.data.split("_", 1)[1]
    user_id = callback.from_user.id
    
    # Tilni saqlaymiz
    USER_LANG[user_id] = lang
    save_langs()
    
    await callback.answer(f"✅ {LANG_NAMES.get(lang, lang)} tanlandi!", show_alert=True)
    
    # Reply keyboard edit_text orqali biriktirilmaydi; yangi xabar bilan chiqaramiz.
    start_text = t(user_id, "start_greeting")
    try:
        await callback.message.edit_text(f"✅ {LANG_NAMES.get(lang, lang)} tanlandi.")
    except Exception:
        pass
    await callback.message.answer(
        start_text, parse_mode="Markdown", reply_markup=get_main_menu(user_id)
    )
