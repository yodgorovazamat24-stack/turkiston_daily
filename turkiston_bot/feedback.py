from aiogram import Router, F, types
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from html import escape

from shared import bot, ADMINS, t, get_main_menu

router = Router()

class FeedbackState(StatesGroup):
    waiting_for_feedback = State()

# /fikr buyrug'i orqali
@router.message(Command("fikr"))
async def feedback_start(message: types.Message, state: FSMContext):
    user_id = message.from_user.id
    await state.set_state(FeedbackState.waiting_for_feedback)
    await message.answer(t(user_id, "feedback_prompt"))

# Menyudagi tugma bosilganda
@router.callback_query(F.data == "feedback_menu")
async def feedback_menu_callback(callback: types.CallbackQuery, state: FSMContext):
    user_id = callback.from_user.id
    await state.set_state(FeedbackState.waiting_for_feedback)
    await callback.message.edit_text(t(user_id, "feedback_prompt"))
    await callback.answer()

@router.message(Command("bekor"), StateFilter(FeedbackState.waiting_for_feedback))
async def feedback_cancel(message: types.Message, state: FSMContext):
    user_id = message.from_user.id
    await state.clear()
    # Bekor qilinganda asosiy menyuni qaytaramiz
    await message.answer(t(user_id, "feedback_cancel"), reply_markup=get_main_menu(user_id))

@router.message(StateFilter(FeedbackState.waiting_for_feedback))
async def feedback_receive(message: types.Message, state: FSMContext):
    user_id = message.from_user.id
    user = message.from_user
    username_part = f"@{user.username}" if user.username else "username mavjud emas"
    language_part = user.language_code or "noma'lum"
    premium_part = "Ha" if user.is_premium else "Yo‘q/ma'lum emas"

    # Avval holatni tozalaymiz
    await state.clear()

    try:
        if message.content_type == "text":
            feedback_text = (message.text or "").strip()
            if not feedback_text:
                raise ValueError("Fikr matni bo‘sh.")
        else:
            feedback_text = f"[{message.content_type} yuborildi; asl media quyida nusxalangan]"
        profile_keyboard = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(
                text="👤 Fikr bildiruvchining profilini ochish",
                url=f"tg://user?id={user.id}",
            )
        ]])
        profile_text = (
            "📩 <b>Yangi fikr-mulohaza</b>\n\n"
            f"👤 Ismi: {escape(user.full_name)}\n"
            f"🔗 Username: {escape(username_part)}\n"
            f"🆔 ID: <code>{user.id}</code>\n"
            f"🌐 Telegram tili: {escape(language_part)}\n"
            f"⭐ Premium: {premium_part}\n\n"
            f"💬 Fikr: {escape(feedback_text[:1500])}"
        )
        delivered = False
        for admin_id in ADMINS:
            try:
                await bot.send_message(
                    admin_id,
                    profile_text,
                    parse_mode="HTML",
                    reply_markup=profile_keyboard,
                )
                await bot.copy_message(
                    chat_id=admin_id,
                    from_chat_id=message.chat.id,
                    message_id=message.message_id,
                )
                delivered = True
            except Exception as e:
                print(f"Fikrni admin {admin_id} ga yuborishda xatolik: {e}")

        if not delivered:
            raise RuntimeError("Fikr hech bir administratorga yetkazilmadi.")
        
        # Fikr yuborilgach, muvaffaqiyatli xabar va asosiy menyuni yuboramiz
        await message.answer(t(user_id, "feedback_success"), reply_markup=get_main_menu(user_id))
    except Exception as e:
        error_msg = t(user_id, "feedback_error").format(e=e)
        await message.answer(error_msg, reply_markup=get_main_menu(user_id))
