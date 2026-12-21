"""Bepul hosting (Render Free) uchun ishga tushirish fayli: python start.py

main.py'ga tegmasdan quyidagilarni qo'shadi:
- baza bo'sh bo'lsa, Telegramdagi zaxira nusxadan tiklaydi (main import qilinishidan oldin);
- /healthz manzili (uyg'oq saqlash va monitoring uchun);
- o'z-o'zini uyg'oq saqlash va bazani Telegramga davriy zaxiralash;
- adminlar uchun /backup buyrug'i.
"""
import asyncio
import logging
import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).with_name(".env"))

import hosting  # noqa: E402

TOKEN = os.getenv("BOT_TOKEN", "").strip()
TOKEN_OK = bool(TOKEN and TOKEN != "YOUR_BOT_TOKEN_HERE")
BACKUP_CHAT_ID = int(os.getenv("BACKUP_CHAT_ID", "5144043830") or 5144043830)
BACKUP_INTERVAL = max(60, int(os.getenv("BACKUP_INTERVAL_SECONDS", "300") or 300))
_flag = os.getenv("BACKUP_ENABLED", "").strip()
BACKUP_ENABLED = TOKEN_OK and (_flag == "1" or (_flag != "0" and bool(os.getenv("RENDER"))))
KEEPALIVE_URL = os.getenv("KEEPALIVE_URL", "").strip() or os.getenv("RENDER_EXTERNAL_URL", "").strip()

# 1. Tiklash: main.py import qilinganda init_db() ishlaydi, shuning uchun avval tiklaymiz.
if BACKUP_ENABLED:
    hosting.restore_from_telegram(TOKEN, BACKUP_CHAT_ID)

import main  # noqa: E402
import turkiston_host  # noqa: E402

if turkiston_host.ENABLED:
    turkiston_host.register(main.app)


@main.app.api_route("/healthz", methods=["GET", "HEAD"])
async def healthz():
    return {"ok": True, "bot": bool(main.bot)}


if main.dp and BACKUP_ENABLED:
    from aiogram.filters import Command

    async def backup_cmd(message):
        if message.from_user.id not in main.ADMIN_USER_IDS:
            await message.answer("Bu bo'lim faqat administratorlar uchun.")
            return
        try:
            result = await hosting.backup_now(main.bot, BACKUP_CHAT_ID, force=True)
        except Exception as error:
            logging.exception("Qo'lda zaxira nusxa yuborilmadi")
            await message.answer(f"❌ Zaxira nusxa yuborilmadi: {error}")
            return
        if result == "empty":
            await message.answer("Baza hali bo'sh, zaxiraga saqlanadigan narsa yo'q.")
        else:
            info = hosting.status()
            await message.answer(f"✅ Zaxira nusxa saqlandi ({info['users']} foydalanuvchi) va chatda biriktirildi.")

    main.dp.message.register(backup_cmd, Command("backup"))
    # main.py dagi umumiy matn ushlagichlari /backup ni yutib yubormasligi uchun eng oldinga qo'yamiz
    main.dp.message.handlers.insert(0, main.dp.message.handlers.pop())


async def run():
    background = []
    turkiston_task = asyncio.create_task(turkiston_host.supervise()) if turkiston_host.ENABLED else None
    if os.getenv("RENDER") and KEEPALIVE_URL:
        background.append(asyncio.create_task(hosting.keepalive_loop(KEEPALIVE_URL)))
    if main.bot and BACKUP_ENABLED:
        background.append(asyncio.create_task(hosting.backup_loop(main.bot, BACKUP_CHAT_ID, BACKUP_INTERVAL)))
    try:
        await main.start_services()
    finally:
        for task in background:
            task.cancel()
        if turkiston_task:
            turkiston_task.cancel()
        if main.bot and BACKUP_ENABLED:
            try:  # to'xtashdan oldin oxirgi nusxa
                await asyncio.wait_for(hosting.backup_now(main.bot, BACKUP_CHAT_ID), timeout=20)
            except Exception:
                logging.exception("To'xtashdan oldingi zaxira nusxa saqlanmadi")
            await main.bot.session.close()
        if turkiston_task:  # ikkinchi bot ham ma'lumotini saqlab ulgursin
            await asyncio.gather(turkiston_task, return_exceptions=True)


if __name__ == "__main__":
    asyncio.run(run())
