import asyncio
import logging
import os
import re
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
import httpx
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes

# ==============================================================================
# CONFIGURATION
# ==============================================================================
BOT_TOKEN = "8626177510:AAHv2BxawgAlB6wHKMu4ne26TSVhmxPOL74"
CHAT_ID = 2045335632
MOVIE_URL = "https://starcineplex.com/movies/avengers-doomsday"
PREFERRED_BRANCH = "Bashundhara"
CHECK_INTERVAL_SECONDS = 30

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}


# ==============================================================================
# CLOUD HEALTH SERVER (KEEPS BOT ALIVE 24/7 ON CLOUD)
# ==============================================================================
class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-type", "text/plain")
        self.end_headers()
        self.wfile.write(b"Star Cineplex Watcher is running in Cloud 24/7!")

    def log_message(self, format, *args):
        pass  # Quiet logs


def start_cloud_web_server():
    port = int(os.environ.get("PORT", 8080))
    server = HTTPServer(("0.0.0.0", port), HealthHandler)
    logger.info("Cloud health check server listening on port %s", port)
    server.serve_forever()


# ==============================================================================
# STAR CINEPLEX CHECK ENGINE
# ==============================================================================
async def check_cineplex() -> tuple[bool, str]:
    async with httpx.AsyncClient(
        headers=HEADERS, timeout=20.0, follow_redirects=True
    ) as client:
        resp = await client.get(MOVIE_URL)
        resp.raise_for_status()
        text = " ".join(resp.text.split())

        # Check for time formats like 10:30 AM or 04:15 PM
        time_matches = re.findall(
            r"\b\d{1,2}:\d{2}\s*(?:AM|PM|am|pm)\b", text
        )

        # Check if BD release date is revealed
        bd_release_out = False
        if "BD release" in text:
            part = text.split("BD release", 1)[1][:40].lower()
            if "coming soon" not in part and len(part.strip()) > 0:
                bd_release_out = True

        has_showtimes = len(time_matches) > 0
        has_branch = PREFERRED_BRANCH.lower() in text.lower()

        is_available = has_showtimes or bd_release_out

        details = []
        if has_showtimes:
            details.append(f"Showtimes detected: {', '.join(set(time_matches[:5]))}")
        if bd_release_out:
            details.append("BD Release date is announced!")
        if has_branch and has_showtimes:
            details.append(f"{PREFERRED_BRANCH} branch has slots!")

        status_msg = (
            " | ".join(details)
            if details
            else "Still in 'Coming Soon' status (no showtimes yet)."
        )
        return is_available, status_msg


async def scheduled_check(context: ContextTypes.DEFAULT_TYPE) -> None:
    if context.bot_data.get("found"):
        return

    try:
        available, details = await check_cineplex()
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        context.bot_data["last_status"] = f"{details} (Checked at {now_str})"
        logger.info("Checked: %s", details)

        if available:
            context.bot_data["found"] = True
            alert_text = (
                "🚨 TICKETS / SHOWTIMES ARE OUT! 🚨\n\n"
                f"🎬 Movie: Avengers: Doomsday\n"
                f"🏢 Branch: {PREFERRED_BRANCH} City\n"
                f"ℹ️ Status: {details}\n\n"
                f"🔗 Book now: {MOVIE_URL}\n\n"
                f"Alert paused. Send /reset to resume watching."
            )
            await context.bot.send_message(
                chat_id=context.job.chat_id,
                text=alert_text,
            )
    except Exception as e:
        logger.exception("Error checking Cineplex: %s", e)
        context.bot_data["last_status"] = f"Error: {e}"


# ==============================================================================
# TELEGRAM COMMANDS
# ==============================================================================
async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat.id != CHAT_ID:
        return
    for job in context.job_queue.get_jobs_by_name("cloud_watcher"):
        job.schedule_removal()

    context.bot_data["found"] = False
    context.job_queue.run_repeating(
        scheduled_check,
        interval=CHECK_INTERVAL_SECONDS,
        first=2,
        chat_id=CHAT_ID,
        name="cloud_watcher",
    )
    await update.message.reply_text(
        f"☁️ Cloud Bot is active 24/7!\n"
        f"Checking Star Cineplex every {CHECK_INTERVAL_SECONDS} seconds.\n\n"
        f"Commands:\n"
        f"/status - Check current status\n"
        f"/check - Force an immediate check\n"
        f"/reset - Resume after an alert\n"
        f"/stop - Pause bot"
    )


async def status_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat.id != CHAT_ID:
        return
    running = bool(context.job_queue.get_jobs_by_name("cloud_watcher"))
    last = context.bot_data.get("last_status", "No check completed yet.")
    found = context.bot_data.get("found", False)
    await update.message.reply_text(
        f"☁️ Cloud Bot Status: 24/7 Active\n"
        f"Running: {running}\n"
        f"Tickets Found: {found}\n\n"
        f"Last Check:\n{last}"
    )


async def check_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat.id != CHAT_ID:
        return
    await update.message.reply_text("Checking Star Cineplex right now...")
    try:
        available, details = await check_cineplex()
        caption = (
            f"Result: {details}\n\n"
            f"Tickets Available: {'YES! 🚨' if available else 'No, not yet.'}"
        )
        await update.message.reply_text(caption)
    except Exception as e:
        await update.message.reply_text(f"Check failed: {e}")


async def reset_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat.id != CHAT_ID:
        return
    context.bot_data["found"] = False
    await update.message.reply_text("Alert reset! Resumed watching every 30s.")


async def stop_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat.id != CHAT_ID:
        return
    for job in context.job_queue.get_jobs_by_name("cloud_watcher"):
        job.schedule_removal()
    await update.message.reply_text("Monitoring stopped. Send /start to resume.")


def main() -> None:
    # 1. Start background health-check server for the cloud
    web_thread = threading.Thread(target=start_cloud_web_server, daemon=True)
    web_thread.start()

    # 2. Build Telegram bot
    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("status", status_cmd))
    app.add_handler(CommandHandler("check", check_cmd))
    app.add_handler(CommandHandler("reset", reset_cmd))
    app.add_handler(CommandHandler("stop", stop_cmd))

    # 3. Start auto-monitoring on launch
    app.job_queue.run_repeating(
        scheduled_check,
        interval=CHECK_INTERVAL_SECONDS,
        first=3,
        chat_id=CHAT_ID,
        name="cloud_watcher",
    )

    logger.info("Bot started successfully. Waiting for showtimes...")
    app.run_polling()


if __name__ == "__main__":
    main()
