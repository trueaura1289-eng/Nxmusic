import asyncio
import importlib
import inspect
import os
import re
import shutil
import sys
import threading
import time

import requests
from flask import Flask
from pyrogram import idle
from pyrogram.types import BotCommand

import config
from ShizuMusic import LOGGER, assistant, bot, call_py
from ShizuMusic.modules import ALL_MODULES

ASSISTANT_USERNAME: str = ""

# ── Flask health check ────────────────────────────────────────────────────────

_flask = Flask(__name__)


@_flask.route("/")
def _home():
    return "✦ ᴇʟʏx ᴍᴜsɪᴄ ɪs ʟɪᴠᴇ", 200


@_flask.route("/health")
def _health():
    return "OK", 200


def _run_flask() -> None:
    _flask.run(host="0.0.0.0", port=config.PORT, use_reloader=False)


# ── Keep-Alive ────────────────────────────────────────────────────────────────

def _keep_alive() -> None:
    url = os.getenv("RENDER_EXTERNAL_URL", f"http://0.0.0.0:{config.PORT}")
    while True:
        try:
            requests.get(url, timeout=10)
            LOGGER.info(f"Keep-alive ping sent → {url}")
        except Exception as e:
            LOGGER.warning(f"Keep-alive ping failed: {e}")
        time.sleep(300)


# ── Startup notification ──────────────────────────────────────────────────────

async def _notify_owner(me, assistant_username: str) -> None:
    if not config.LOGGER_ID:
        return
    try:
        await bot.send_message(
            config.LOGGER_ID,
            f"Eʟʏx ᴍᴜsɪᴄ ɪs ᴘʟᴀʏɪɴɢ🎵\n\n"
            f"❖ Bᴏᴛ: @{me.username}\n"
            f"❖ Aꜱꜱɪꜱᴛᴀɴᴛ: @{assistant_username}",
        )
    except Exception as e:
        LOGGER.warning(f"Logger Notification Error : {e}")


# ── Async Main Runner (Single Event Loop) ──────────────────────────────────────

async def main() -> None:
    global ASSISTANT_USERNAME

    loop = asyncio.get_running_loop()

    # Align client loops with the active asyncio.run() loop before starting
    for client_obj in (bot, assistant):
        try:
            client_obj.loop = loop
        except Exception:
            pass

    for attr in ("loop", "_loop"):
        if hasattr(call_py, attr):
            try:
                setattr(call_py, attr, loop)
            except Exception:
                pass

    # 0. Startup Downloads Folder Cleanup (Clears cache/storage on every restart)
    try:
        download_dir = "downloads"
        if os.path.exists(download_dir):
            shutil.rmtree(download_dir)
            LOGGER.info("Cleared old downloaded files from previous session.")
        os.makedirs(download_dir, exist_ok=True)
    except Exception as e:
        LOGGER.warning(f"Failed to clear downloads directory: {e}")

    # 1. MongoDB
    try:
        from ShizuMusic.utils.db import start_mongo
        ok = start_mongo()
        if ok:
            LOGGER.info("MongoDB ready.")
        else:
            LOGGER.warning("MongoDB not connected — continuing without DB.")
    except Exception as e:
        LOGGER.warning(f"MongoDB startup error: {e} — continuing without DB.")

    # 2. Flask
    threading.Thread(target=_run_flask, daemon=True).start()
    LOGGER.info(f"Flask health server on port {config.PORT}")

    # 3. Keep-alive ping
    threading.Thread(target=_keep_alive, daemon=True).start()
    LOGGER.info("Keep-alive thread started")

    # 4. Bot start (with FLOOD_WAIT retry)
    for attempt in range(10):
        try:
            await bot.start()
            LOGGER.info("Bot client started")
            break
        except Exception as e:
            if "FLOOD_WAIT" in str(e):
                m = re.search(r"(\d+)", str(e))
                wait = min(int(m.group(1)) + 5 if m else 300, 1800)
                LOGGER.warning(f"FLOOD_WAIT — sleeping {wait}s (attempt {attempt + 1}/10)")
                await asyncio.sleep(wait)
            else:
                LOGGER.error(f"Bot start failed: {e}")
                sys.exit(1)
    else:
        LOGGER.error("Bot failed to start after 10 attempts")
        sys.exit(1)

    me = await bot.get_me()
    LOGGER.info(f"Bot: @{me.username}")

    # 5. Set bot commands
    try:
        await bot.set_bot_commands([
            BotCommand("start", "sᴛᴀʀᴛ ᴛʜᴇ ᴍᴜsɪᴄ ʙᴏᴛ"),
            BotCommand("play", "ᴘʟᴀʏ ʏᴏᴜʀ ғᴀᴠᴏᴜʀɪᴛᴇ sᴏɴɢ"),
            BotCommand("pause", "ᴘᴀᴜsᴇ ᴛʜᴇ ᴄᴜʀʀᴇɴᴛ sᴏɴɢ"),
            BotCommand("resume", "ᴄᴏɴᴛɪɴᴜᴇ ᴘʟᴀʏʙᴀᴄᴋ"),
            BotCommand("skip", "ᴘʟᴀʏ ɴᴇxᴛ sᴏɴɢ"),
            BotCommand("stop", "sᴛᴏᴘ ᴍᴜsɪᴄ & ᴄʟᴇᴀʀ"),
            BotCommand("help", "ɢᴇᴛ ʜᴇʟᴘ & ɪɴғᴏ"),
            BotCommand("ping", "ᴄʜᴇᴄᴋ ʙᴏᴛ sᴛᴀᴛᴜs"),
        ])
        LOGGER.info("Bot commands set")
    except Exception as e:
        LOGGER.warning(f"Could not set bot commands: {e}")

    # 6. Assistant
    try:
        if not assistant.is_connected:
            await assistant.start()
        am = await assistant.get_me()
        ASSISTANT_USERNAME = am.username or ""
        LOGGER.info(f"Assistant: @{ASSISTANT_USERNAME}")
    except Exception as e:
        LOGGER.error(f"Assistant start failed: {e}")
        sys.exit(1)

    # 7. PyTgCalls
    try:
        started = call_py.start()
        if inspect.isawaitable(started):
            await started
        LOGGER.info("PyTgCalls started")
    except Exception as e:
        LOGGER.error(f"PyTgCalls start failed: {e}")
        sys.exit(1)

    # 8. Block middleware — MUST run before plugins load
    try:
        from ShizuMusic.utils.decorators import register_block_middleware
        register_block_middleware()
        LOGGER.info("Block middleware registered")
    except Exception as e:
        LOGGER.warning(f"Block middleware load failed: {e}")

    # 9. Load modules
    for mod in ALL_MODULES:
        try:
            importlib.import_module(f"ShizuMusic.modules.{mod}")
            LOGGER.info(f"Loaded module: {mod}")
        except Exception as e:
            LOGGER.error(f"Failed to load module {mod}: {e}")

    # 10. Stream-end handler
    try:
        import ShizuMusic.core.call  # noqa: F401
    except Exception as e:
        LOGGER.error(f"Failed to load call handler: {e}")

    # 11. Notify owner
    await _notify_owner(me, ASSISTANT_USERNAME)

    # 12. Watchdog
    from ShizuMusic.core.watcher import watchdog
    asyncio.create_task(watchdog())
    LOGGER.info("Watchdog started")

    LOGGER.info("ᴇʟʏx ᴍᴜsɪᴄ ɪs ʟɪᴠᴇ")

    await idle()

    # ── Graceful shutdown ─────────────────────────────────────────────────────
    for client_obj in (bot, assistant):
        try:
            if client_obj.is_connected:
                await client_obj.stop()
        except Exception:
            pass

    LOGGER.info("ᴇʟʏx ᴍᴜsɪᴄ sᴛᴏᴘ")


if __name__ == "__main__":
    asyncio.run(main())
