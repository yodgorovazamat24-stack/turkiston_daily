from aiogram import Router, types
from aiogram.types import InlineQueryResultArticle, InputTextMessageContent

from shared import bot

router = Router()

@router.inline_query()
async def inline_search(inline_query: types.InlineQuery):
    query = inline_query.query.strip()
    bot_info = await bot.get_me()

    if not query:
        results = [
            InlineQueryResultArticle(
                id="empty",
                title="Qidirish uchun nom yozing",
                description="Masalan: kino kodi yoki qo'shiq nomi",
                input_message_content=InputTextMessageContent(
                    message_text=f"🔎 @{bot_info.username} orqali qidirmoqchi bo'lgan narsangizni yozing."
                )
            )
        ]
        await inline_query.answer(results, cache_time=1, is_personal=True)
        return

    deep_link = f"https://t.me/{bot_info.username}?start=inline_{query.replace(' ', '_')}"

    results = [
        InlineQueryResultArticle(
            id="1",
            title=f"🔍 «{query}» uchun botda qidirish",
            description="Bosing — bot to'liq natijalarni sizga shaxsiy chatda ko'rsatadi",
            input_message_content=InputTextMessageContent(
                message_text=f"🔍 <b>{query}</b> — natijalarni ko'rish uchun botni oching:\n{deep_link}",
                parse_mode="HTML"
            )
        )
    ]
    await inline_query.answer(results, cache_time=1, is_personal=True)
