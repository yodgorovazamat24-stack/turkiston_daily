import asyncio
from aiogram import Router, types

from shared import bot, ALL_USERS, FEED_CHANNEL_ID, BANNED_USERS, CHANNEL_ID
import movie_catalog

router = Router()


@router.channel_post()
async def auto_forward_post(message: types.Message):
    """
    FEED_CHANNEL_ID muhit o'zgaruvchisida ko'rsatilgan kanalga yangi post
    joylanganda, uni avtomatik ravishda barcha obunachilarga yuboradi.

    Ishlashi uchun:
    1. Botni o'sha kanalga ADMIN qilib qo'shing.
    2. Render'da FEED_CHANNEL_ID muhit o'zgaruvchisiga kanal ID sini kiriting
       (masalan -1001234567890).
    """
    # CHANNEL_ID is the source movie library. Bot API has no method to read old
    # channel history, so this handler indexes each new channel post as it arrives.
    if message.chat.id == CHANNEL_ID:
        caption = message.caption or message.text or ""
        if caption.strip():
            try:
                parsed = movie_catalog.parse_movie_caption(caption, message.message_id)
                if movie_catalog.upsert_movie(parsed):
                    print(
                        "Movie catalog updated: "
                        f"{message.message_id} | {parsed['title']} | {parsed['category']}"
                    )
            except Exception as exc:
                print(f"Kino {message.message_id} katalogga yozilmadi: {exc}")

    if not FEED_CHANNEL_ID or message.chat.id != FEED_CHANNEL_ID:
        return

    for user_id in list(ALL_USERS):
        if user_id in BANNED_USERS:
            continue
        try:
            await bot.copy_message(
                chat_id=user_id,
                from_chat_id=message.chat.id,
                message_id=message.message_id
            )
        except Exception:
            pass
        await asyncio.sleep(0.05)
