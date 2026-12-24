# Shared shopping list bot

A Telegram bot that keeps one shopping list for two people.

- **Add:** send any message, e.g. `milk, eggs, bread` (commas or new lines add several). Your message disappears and the list updates, so the chat only ever shows the list.
- **Tick off:** tap an item. Tap again to untick.
- **Fix or remove:** tap "Edit", then tap an item to type its new name, or 🗑 to delete it.
- **Both of you see changes:** the list in each person's chat updates when either of you changes it.
- **Clear:** "Remove ticked" deletes bought items; "Clear all" empties the list (asks first).
- `/list` brings the list back to the bottom of the chat, `/myid` shows your Telegram ID.

## 1. Get a bot token

1. In Telegram, open a chat with **@BotFather** (Telegram's official bot for making bots).
2. Send `/newbot`.
3. Pick a display name (e.g. "Our Shopping List"), then a username ending in `bot` (e.g. `ourshop_list_bot`).
4. BotFather replies with a token like `123456789:ABC...`. Keep it secret: anyone with it controls your bot.

## 2. Put it on your server (Docker, easiest)

You need Docker installed on the server (`curl -fsSL https://get.docker.com | sh`).

```bash
# copy this folder to the server, then inside it:
cp .env.example .env
nano .env            # paste BOT_TOKEN; leave ALLOWED_USERS empty for now
docker compose up -d --build
```

## 3. Lock it to the two of you

1. Each of you opens your bot in Telegram and sends `/myid`.
2. Put both numbers in `.env`: `ALLOWED_USERS=11111111,22222222`
3. Restart: `docker compose up -d`

Now only you two can use it. Everyone else just gets their ID back.

## Useful commands

- Logs: `docker compose logs -f`
- Stop: `docker compose down`
- Update after changing code: `docker compose up -d --build`

The list is saved in `data/shopping.db`, so it survives restarts.

## Without Docker (systemd)

```bash
sudo mkdir -p /opt/shopping-bot && sudo cp bot.py requirements.txt .env /opt/shopping-bot/
cd /opt/shopping-bot
sudo python3 -m venv venv && sudo venv/bin/pip install -r requirements.txt
sudo tee /etc/systemd/system/shopping-bot.service >/dev/null <<'UNIT'
[Unit]
Description=Shopping list bot
After=network-online.target

[Service]
WorkingDirectory=/opt/shopping-bot
EnvironmentFile=/opt/shopping-bot/.env
ExecStart=/opt/shopping-bot/venv/bin/python bot.py
Restart=always

[Install]
WantedBy=multi-user.target
UNIT
sudo systemctl enable --now shopping-bot
```

Logs: `journalctl -u shopping-bot -f`
