from aiogram import Router, types
from aiogram.filters import Command

from shared import is_admin, ADMIN_ID, BANNED_USERS, save_banned

router = Router()


def _get_target_id(message: types.Message):
    parts = message.text.strip().split()
    if len(parts) < 2 or not parts[1].isdigit():
        return None
    return int(parts[1])


@router.message(Command("ban"))
async def ban_user(message: types.Message):
    if not is_admin(message.from_user.id):
        return
    target_id = _get_target_id(message)
    if not target_id:
        await message.answer("❗️ Foydalanish: `/ban 123456789`", parse_mode="Markdown")
        return
    if target_id == ADMIN_ID or is_admin(target_id):
        await message.answer("❌ Administrator hisobini bloklab bo‘lmaydi.")
        return
    BANNED_USERS.add(target_id)
    save_banned()
    await message.answer(f"🚫 Foydalanuvchi `{target_id}` bloklandi.", parse_mode="Markdown")


@router.message(Command("unban"))
async def unban_user(message: types.Message):
    if not is_admin(message.from_user.id):
        return
    target_id = _get_target_id(message)
    if not target_id:
        await message.answer("❗️ Foydalanish: `/unban 123456789`", parse_mode="Markdown")
        return
    BANNED_USERS.discard(target_id)
    save_banned()
    await message.answer(f"✅ Foydalanuvchi `{target_id}` blokdan chiqarildi.", parse_mode="Markdown")


@router.message(Command("banlar"))
async def list_banned(message: types.Message):
    if not is_admin(message.from_user.id):
        return
    if not BANNED_USERS:
        await message.answer("✅ Bloklangan foydalanuvchilar yo'q.")
        return
    ids = "\n".join(str(uid) for uid in BANNED_USERS)
    await message.answer(f"🚫 **Bloklangan foydalanuvchilar:**\n{ids}", parse_mode="Markdown")
