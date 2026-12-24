"""Shared shopping list Telegram bot.

Send any text to add items (separate several with commas or new lines).
Your message is removed and the one list message in the chat updates in place.
Tap an item to tick it off. "Edit" lets you rename or delete items.
"""
import logging
import os
import re
import sqlite3

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import BadRequest, TelegramError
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
    # The one list message the bot keeps in each chat, so it can update it in place.
    conn.execute(
        "CREATE TABLE IF NOT EXISTS list_messages ("
        " chat_id INTEGER PRIMARY KEY,"
        " message_id INTEGER NOT NULL)"
    )
    return conn


def add_items(names: list[str]) -> None:
    with db() as conn:
        conn.executemany("INSERT INTO items (text) VALUES (?)", [(n,) for n in names])


def get_items() -> list[tuple[int, str, int]]:
    with db() as conn:
        return conn.execute("SELECT id, text, done FROM items ORDER BY done, id").fetchall()


def get_item(item_id: int) -> str | None:
    with db() as conn:
        row = conn.execute("SELECT text FROM items WHERE id = ?", (item_id,)).fetchone()
    return row[0] if row else None


def toggle(item_id: int) -> None:
    with db() as conn:
        conn.execute("UPDATE items SET done = 1 - done WHERE id = ?", (item_id,))


def rename(item_id: int, text: str) -> None:
    with db() as conn:
        conn.execute("UPDATE items SET text = ? WHERE id = ?", (text, item_id))


def delete_item(item_id: int) -> None:
    with db() as conn:
        conn.execute("DELETE FROM items WHERE id = ?", (item_id,))


def clear_done() -> None:
    with db() as conn:
        conn.execute("DELETE FROM items WHERE done = 1")


def clear_all() -> None:
    with db() as conn:
        conn.execute("DELETE FROM items")


def get_list_chats() -> list[int]:
    with db() as conn:
        return [r[0] for r in conn.execute("SELECT chat_id FROM list_messages")]


def get_list_message(chat_id: int) -> int | None:
    with db() as conn:
        row = conn.execute(
            "SELECT message_id FROM list_messages WHERE chat_id = ?", (chat_id,)
        ).fetchone()
    return row[0] if row else None


def set_list_message(chat_id: int, message_id: int) -> None:
    with db() as conn:
        conn.execute(
            "INSERT INTO list_messages (chat_id, message_id) VALUES (?, ?)"
            " ON CONFLICT(chat_id) DO UPDATE SET message_id = excluded.message_id",
            (chat_id, message_id),
        )


def parse_items(text: str) -> list[str]:
    parts = re.split(r"[,\n]+", text)
    return [p.strip()[:60] for p in parts if p.strip()]


# ---------- display ----------
# Each chat has a view mode in chat_data["mode"]: "normal", "edit" or "confirm_clear".
# While someone is renaming, chat_data["renaming"] holds the item id until they type.
def list_view(mode: str = "normal", renaming: int | None = None) -> tuple[str, InlineKeyboardMarkup]:
    items = get_items()
    left = sum(1 for _, _, d in items if not d)

    old_name = get_item(renaming) if renaming is not None else None
    if old_name is not None:
        return (
            f"✏️ Type the new name for “{old_name}”",
            InlineKeyboardMarkup([[InlineKeyboardButton("Cancel", callback_data="edit")]]),
        )

    if not items:
        return (
            "🛒 The list is empty.\nJust send me what you need, e.g. milk, eggs, bread",
            InlineKeyboardMarkup([[InlineKeyboardButton("🔄 Refresh", callback_data="refresh")]]),
        )

    if mode == "edit":
        rows = [
            [
                InlineKeyboardButton("✏️ " + text, callback_data=f"r:{item_id}"),
                InlineKeyboardButton("🗑", callback_data=f"d:{item_id}"),
            ]
            for item_id, text, _ in items
        ]
        rows.append([InlineKeyboardButton("✔️ Done editing", callback_data="refresh")])
        return "✏️ Editing: tap a name to fix it, or 🗑 to delete it.", InlineKeyboardMarkup(rows)

    rows = [
        [InlineKeyboardButton(("✅ " if done else "⬜ ") + text, callback_data=f"t:{item_id}")]
        for item_id, text, done in items
    ]
    title = f"🛒 Shopping list ({left} left)\nSend me more items any time."
    if mode == "confirm_clear":
        title += "\n\nDelete the whole list?"
        rows.append([
            InlineKeyboardButton("Yes, delete everything", callback_data="clear_all_yes"),
            InlineKeyboardButton("Cancel", callback_data="refresh"),
        ])
    else:
        rows.append([
            InlineKeyboardButton("✏️ Edit", callback_data="edit"),
            InlineKeyboardButton("🧹 Remove ticked", callback_data="clear_done"),
        ])
        rows.append([
            InlineKeyboardButton("🗑 Clear all", callback_data="clear_all"),
            InlineKeyboardButton("🔄 Refresh", callback_data="refresh"),
        ])
    return title, InlineKeyboardMarkup(rows)


def view_for(ctx: ContextTypes.DEFAULT_TYPE, chat_id: int) -> tuple[str, InlineKeyboardMarkup]:
    data = ctx.application.chat_data.get(chat_id, {})
    return list_view(data.get("mode", "normal"), data.get("renaming"))


async def show(ctx: ContextTypes.DEFAULT_TYPE, chat_id: int, force_new: bool = False) -> None:
    """Update this chat's list message in place, or post a new one if that fails."""
    text, markup = view_for(ctx, chat_id)
    msg_id = get_list_message(chat_id)
    if msg_id and not force_new:
        try:
            await ctx.bot.edit_message_text(text, chat_id=chat_id, message_id=msg_id,
                                            reply_markup=markup)
            return
        except BadRequest as e:
            if "not modified" in str(e):
                return
            log.info("Could not edit list in chat %s (%s); sending a new one", chat_id, e)
        except TelegramError as e:
            log.info("Could not edit list in chat %s (%s); sending a new one", chat_id, e)
    if msg_id:
        try:
            await ctx.bot.delete_message(chat_id, msg_id)
        except TelegramError:
            pass
    sent = await ctx.bot.send_message(chat_id, text, reply_markup=markup)
    set_list_message(chat_id, sent.message_id)


async def show_everywhere(ctx: ContextTypes.DEFAULT_TYPE, origin_chat: int) -> None:
    """Show the change here, and update the list in the other person's chat too."""
    await show(ctx, origin_chat)
    for chat_id in get_list_chats():
        if chat_id != origin_chat:
            try:
                await show(ctx, chat_id)
            except TelegramError as e:
                log.info("Could not update chat %s: %s", chat_id, e)


async def delete_user_message(update: Update) -> None:
    try:
        await update.message.delete()
    except TelegramError:
        pass  # e.g. too old; harmless


def allowed(update: Update) -> bool:
    user = update.effective_user
    return bool(user) and (not ALLOWED or user.id in ALLOWED)


# ---------- handlers ----------
async def start(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    """/start and /list: post a fresh list at the bottom of the chat."""
    if not allowed(update):
        return await myid(update, ctx)
    await delete_user_message(update)
    ctx.chat_data["mode"] = "normal"
    ctx.chat_data.pop("renaming", None)
    await show(ctx, update.effective_chat.id, force_new=True)


async def myid(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(f"Your Telegram ID is {update.effective_user.id}")


async def on_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update):
        return await myid(update, ctx)
    await delete_user_message(update)
    renaming = ctx.chat_data.pop("renaming", None)
    if renaming is not None and get_item(renaming) is not None:
        new_name = " ".join(update.message.text.split())[:60]
        if new_name:
            rename(renaming, new_name)
        ctx.chat_data["mode"] = "edit"
    else:
        names = parse_items(update.message.text)
        if names:
            add_items(names)
        if ctx.chat_data.get("mode") == "confirm_clear":
            ctx.chat_data["mode"] = "normal"
    await show_everywhere(ctx, update.effective_chat.id)


async def on_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not allowed(update):
        await query.answer("Not allowed")
        return
    chat_id = update.effective_chat.id
    # If an older list message was tapped, make it this chat's list and drop the other.
    if query.message and get_list_message(chat_id) != query.message.message_id:
        old = get_list_message(chat_id)
        set_list_message(chat_id, query.message.message_id)
        if old:
            try:
                await ctx.bot.delete_message(chat_id, old)
            except TelegramError:
                pass
    data = query.data or ""
    ctx.chat_data.pop("renaming", None)
    mode = "normal"
    if data.startswith("t:"):
        toggle(int(data[2:]))
    elif data.startswith("r:"):
        ctx.chat_data["renaming"] = int(data[2:])
        mode = "edit"
    elif data.startswith("d:"):
        delete_item(int(data[2:]))
        mode = "edit"
    elif data == "edit":
        mode = "edit"
    elif data == "clear_done":
        clear_done()
    elif data == "clear_all":
        mode = "confirm_clear"
    elif data == "clear_all_yes":
        clear_all()
    ctx.chat_data["mode"] = mode
    await query.answer("Type the new name" if data.startswith("r:") else None)
    await show_everywhere(ctx, chat_id)


def main() -> None:
    if not TOKEN:
        raise SystemExit("Set BOT_TOKEN (see README).")
    if not ALLOWED:
        log.warning("ALLOWED_USERS is empty: anyone can use this bot!")
    db().close()
    app = Application.builder().token(TOKEN).build()
    new_message = filters.UpdateType.MESSAGE  # ignore edits of already-sent messages
    app.add_handler(CommandHandler(["start", "list"], start, filters=new_message))
    app.add_handler(CommandHandler("myid", myid, filters=new_message))
    app.add_handler(CallbackQueryHandler(on_button))
    app.add_handler(MessageHandler(new_message & filters.TEXT & ~filters.COMMAND, on_text))
    log.info("Bot started")
    app.run_polling()


if __name__ == "__main__":
    main()
