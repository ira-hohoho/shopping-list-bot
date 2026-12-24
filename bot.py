"""Shared shopping list Telegram bot.

Send any text to add items (separate several with commas or new lines).
Tap an item to tick it off. Use the buttons at the bottom to clear.
"""
import logging
import os
import re
import sqlite3

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import BadRequest
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

logging.basicConfig(format="%(asctime)s %(levelname)s %(message)s", level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("shopping-bot")

TOKEN = os.environ.get("BOT_TOKEN", "")
ALLOWED = {int(x) for x in re.split(r"[,\s]+", os.environ.get("ALLOWED_USERS", "")) if x.strip()}
DB_PATH = os.environ.get("DB_PATH", "shopping.db")


# ---------- storage ----------
def db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS items ("
        " id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " text TEXT NOT NULL,"
        " done INTEGER NOT NULL DEFAULT 0)"
    )
    return conn


def add_items(names: list[str]) -> None:
    with db() as conn:
        conn.executemany("INSERT INTO items (text) VALUES (?)", [(n,) for n in names])


def get_items() -> list[tuple[int, str, int]]:
    with db() as conn:
        return conn.execute("SELECT id, text, done FROM items ORDER BY done, id").fetchall()


def toggle(item_id: int) -> None:
    with db() as conn:
        conn.execute("UPDATE items SET done = 1 - done WHERE id = ?", (item_id,))


def clear_done() -> None:
    with db() as conn:
        conn.execute("DELETE FROM items WHERE done = 1")


def clear_all() -> None:
    with db() as conn:
        conn.execute("DELETE FROM items")


def parse_items(text: str) -> list[str]:
    parts = re.split(r"[,\n]+", text)
    return [p.strip()[:60] for p in parts if p.strip()]


# ---------- display ----------
def list_view(confirm_clear: bool = False) -> tuple[str, InlineKeyboardMarkup | None]:
    items = get_items()
    if not items:
        return "🛒 The list is empty.\nJust send me what you need, e.g. milk, eggs, bread", None
    left = sum(1 for _, _, d in items if not d)
    rows = [
        [InlineKeyboardButton(("✅ " if done else "⬜ ") + text, callback_data=f"t:{item_id}")]
        for item_id, text, done in items
    ]
    if confirm_clear:
        rows.append([
            InlineKeyboardButton("Yes, delete everything", callback_data="clear_all_yes"),
            InlineKeyboardButton("Cancel", callback_data="refresh"),
        ])
    else:
        rows.append([
            InlineKeyboardButton("🧹 Remove ticked", callback_data="clear_done"),
            InlineKeyboardButton("🗑 Clear all", callback_data="clear_all"),
        ])
        rows.append([InlineKeyboardButton("🔄 Refresh", callback_data="refresh")])
    title = f"🛒 Shopping list ({left} left)"
    if confirm_clear:
        title += "\n\nDelete the whole list?"
    return title, InlineKeyboardMarkup(rows)


def allowed(update: Update) -> bool:
    user = update.effective_user
    return bool(user) and (not ALLOWED or user.id in ALLOWED)


# ---------- handlers ----------
async def start(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update):
        return await myid(update, ctx)
    await update.message.reply_text(
        "Hi! Send me anything to add it to the shared list "
        "(several at once: milk, eggs, bread).\n"
        "Tap an item to tick it off. /list shows the list."
    )
    await show_list(update, ctx)


async def myid(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(f"Your Telegram ID is {update.effective_user.id}")


async def show_list(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update):
        return
    text, markup = list_view()
    await update.message.reply_text(text, reply_markup=markup)


async def on_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update):
        return await myid(update, ctx)
    names = parse_items(update.message.text)
    if names:
        add_items(names)
    await show_list(update, ctx)


async def on_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not allowed(update):
        await query.answer("Not allowed")
        return
    data = query.data or ""
    confirm = False
    if data.startswith("t:"):
        toggle(int(data[2:]))
    elif data == "clear_done":
        clear_done()
    elif data == "clear_all":
        confirm = True
    elif data == "clear_all_yes":
        clear_all()
    await query.answer()
    text, markup = list_view(confirm_clear=confirm)
    try:
        await query.edit_message_text(text, reply_markup=markup)
    except BadRequest as e:  # "message is not modified" is harmless
        if "not modified" not in str(e):
            raise


def main() -> None:
    if not TOKEN:
        raise SystemExit("Set BOT_TOKEN (see README).")
    if not ALLOWED:
        log.warning("ALLOWED_USERS is empty: anyone can use this bot!")
    db().close()
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("list", show_list))
    app.add_handler(CommandHandler("myid", myid))
    app.add_handler(CallbackQueryHandler(on_button))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    log.info("Bot started")
    app.run_polling()


if __name__ == "__main__":
    main()
