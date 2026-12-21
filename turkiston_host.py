"""@turkistonn_bot ni shu xizmat ichida alohida jarayon qilib ishlatadi.

Nega: Render bepul tarifi oyiga 750 soat beradi, bu faqat bitta uyg'oq xizmatga yetadi.
Kod turkiston_bot/ papkasida (asl manba: turkiston_bot_v2 repozitoriysi).
TURKISTON_BOT_TOKEN muhit o'zgaruvchisi bo'lmasa, bu modul hech narsa qilmaydi.
"""
import asyncio
import logging
import os
import sys
from pathlib import Path

import aiohttp
from fastapi import Request
from fastapi.responses import Response

BOT_DIR = Path(__file__).with_name("turkiston_bot")
TOKEN = os.getenv("TURKISTON_BOT_TOKEN", "").strip()
PORT = int(os.getenv("TURKISTON_BOT_PORT", "10987"))
ENABLED = bool(TOKEN) and (BOT_DIR / "bot.py").exists()
PATHS = (
    ("/telegram/webhook", ["POST"]),
    ("/miniapp", ["GET"]),
    ("/api/miniapp/{rest:path}", ["POST"]),
)
SKIP_HEADERS = {"host", "content-length", "connection", "transfer-encoding", "accept-encoding"}


def _child_env():
    env = dict(os.environ)
    for name in ("GEMINI_API_KEY", "DATABASE_PATH", "TURKISTON_BOT_TOKEN"):
        env.pop(name, None)
    env.update(
        BOT_TOKEN=TOKEN,
        PORT=str(PORT),
        WEB_HOST="127.0.0.1",
        DATA_DIR=os.getenv("TURKISTON_DATA_DIR", "/tmp/turkiston_bot"),
        PYTHONUNBUFFERED="1",
        MALLOC_ARENA_MAX="2",  # 512 MB xotirani tejash
    )
    return env


def _prefer_oom_kill(pid):
    """Xotira tugasa, daily bot emas, shu jarayon (va uning ffmpeg'i) to'xtasin."""
    try:
        Path(f"/proc/{pid}/oom_score_adj").write_text("900")
    except OSError:
        pass


async def supervise():
    """Botni ishga tushiradi, qulasa qayta yoqadi; bekor qilinganda yakuniy saqlashni kutadi."""
    delay = 5
    loop = asyncio.get_running_loop()
    while True:
        started = loop.time()
        process = await asyncio.create_subprocess_exec(
            sys.executable, "-u", "bot.py", cwd=str(BOT_DIR), env=_child_env()
        )
        _prefer_oom_kill(process.pid)
        logging.info("turkistonn_bot ishga tushdi (pid %s)", process.pid)
        try:
            code = await process.wait()
        except asyncio.CancelledError:
            if process.returncode is None:
                process.terminate()
                try:
                    await asyncio.wait_for(process.wait(), timeout=15)
                except asyncio.TimeoutError:
                    process.kill()
            raise
        delay = 5 if loop.time() - started > 300 else min(delay * 2, 300)
        logging.error("turkistonn_bot to'xtadi (kod %s), %s soniyadan keyin qayta yoqiladi", code, delay)
        await asyncio.sleep(delay)


def register(app):
    """Telegram webhook va Mini App so'rovlarini ichki botga uzatadi."""

    async def proxy(request: Request):
        headers = {k: v for k, v in request.headers.items() if k.lower() not in SKIP_HEADERS}
        url = f"http://127.0.0.1:{PORT}{request.url.path}"
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=25)) as session:
                async with session.request(
                    request.method, url, params=str(request.url.query) or None,
                    data=await request.body(), headers=headers,
                ) as reply:
                    return Response(
                        await reply.read(), status_code=reply.status,
                        headers={k: v for k, v in reply.headers.items()
                                 if k.lower() in ("content-type", "cache-control")},
                    )
        except (aiohttp.ClientError, asyncio.TimeoutError):
            return Response(status_code=503)  # Telegram xabarni keyinroq qayta yuboradi

    for path, methods in PATHS:
        app.add_api_route(path, proxy, methods=methods, include_in_schema=False)
