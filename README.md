# Ajo Bot: developer setup and deployment

This guide takes the bot from the zip to running on your laptop, then to running 24/7 on PythonAnywhere.
For features, the full command list and the class demo script, see `README.md` inside the zip.

## Where things stand

- The code is written and its 6 automated tests pass.
- **It has not run against live Telegram yet.** Part 1 is the first real test.
- The PythonAnywhere steps come from its documentation and the code. Nobody has tried them yet.
- Payments are mock or Paystack test mode, and payouts and BVN checks are simulated. **Never collect real money or real BVNs with it.**

## How it runs

| Piece | Command | Notes |
|---|---|---|
| Bot | `python -m ajo.bot` | Uses polling, so it needs no public URL or webhook. Run only one copy per token. |
| Dashboard | `python -m dashboard.app` | Flask on port 5000. It has no login. |
| Database | created automatically | One SQLite file, `ajo.db`, in the project folder. The bot and dashboard share it. |

Settings live in `.env`:

| Variable | Value |
|---|---|
| `TELEGRAM_BOT_TOKEN` | Token from BotFather (required) |
| `PAYMENT_MODE` | `mock` (start here) or `paystack` |
| `PAYSTACK_SECRET_KEY` | Only for `paystack` mode. Must start with `sk_test_`. |
| `DEMO_ROUND_MINUTES` | Round length for the `demo` frequency (default 5) |
| `AJO_DB_PATH` | Optional. Moves the database file. |
| `DASHBOARD_PORT` | Optional. Default 5000. |

Keep `.env` and `ajo.db` out of Git. The included `.gitignore` already covers both.

## Part 1: Run it on your laptop

### 1. Get a bot token

In Telegram, open **@BotFather** (blue tick), send `/newbot`, and pick a name and a username ending in `bot`.
Treat the token like a password. If it leaks, send `/revoke` to BotFather to replace it.

### 2. Install

You need Python 3.10 or newer from [python.org](https://www.python.org/downloads/). On Windows, tick **Add Python to PATH**.
Extract `ajo-bot.zip` and open a terminal in the folder that contains `requirements.txt`.

Windows:

```bat
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
copy .env.example .env
```

Mac or Linux:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
cp .env.example .env
```

In the rest of Part 1, `python` means `.venv\Scripts\python` on Windows and `.venv/bin/python` on Mac or Linux.

### 3. Configure and start

1. Open `.env` and replace the sample token with yours. Leave `PAYMENT_MODE=mock`.
2. Run `python -m pytest`. You should see `6 passed`.
3. Run `python -m ajo.bot`. You should see `Ajo bot running. Payment mode: mock`.

Leave the terminal open. The bot goes offline when it closes or the laptop sleeps.

### 4. Test it with one other person

1. Create a Telegram group and add the other person and the bot.
2. As the group's admin, send `/setup 1000 demo 2 fixed 200`. That means ₦1,000 each, 5-minute rounds, 2 members, fixed payout order and a ₦200 late fee.
3. Both send `/join`, tap **Verify & join** and answer the questions in the private chat. Use the made-up BVN `22212345678`.
4. The person who ran `/setup` sends `/startajo`.
5. Both send `/pay`, tap **Pay privately**, enter their PIN and tap **Simulate paying**.

**It works if** the bot announces the round 1 payout in the group after the second payment.

### 5. Optional extras

- **Dashboard:** run `python -m dashboard.app` in a second terminal and open http://localhost:5000. Other devices on the same Wi-Fi can open it too.
- **Paystack test checkout:** put your `sk_test_` key in `.env`, set `PAYMENT_MODE=paystack` and restart the bot. Check the card shown by the bot against [Paystack's test cards](https://paystack.com/docs/payments/test-payments/) first.

## Part 2: Keep it online 24/7

Do this only after Part 1 works. It uses [PythonAnywhere's Developer plan](https://www.pythonanywhere.com/pricing/), $10 a month when checked on 28 December 2026.
The free plan has no always-on tasks, so it can't keep the bot running.

1. Create an account and choose the Developer plan.
2. In **Files**, upload `ajo-bot.zip` to your home folder.
3. In **Consoles**, open a Bash console and run:

   ```bash
   unzip ajo-bot.zip
   cd ajo-bot
   python3.13 -m venv .venv    # if 3.13 is missing, use python3.10
   .venv/bin/python -m pip install -r requirements.txt
   cp .env.example .env
   nano .env
   ```

4. Set your token in `.env`, then save with Ctrl+O, Enter, Ctrl+X.
5. **Stop the bot on your laptop.** Two copies on one token clash.
6. In **Tasks**, create this [always-on task](https://help.pythonanywhere.com/pages/AlwaysOnTasks):

   ```bash
   bash -c 'cd ~/ajo-bot && exec .venv/bin/python -u -m ajo.bot'
   ```

7. Send `/help` to the bot. If it answers with your laptop's copy stopped, it's online. If not, open the task's log.

The server starts with an empty database, so laptop test groups don't carry over.
PythonAnywhere restarts the task if it crashes.

**Back up:** download `ajo.db` from **Files**. It holds every member, payment and trust score.

**Don't put the dashboard online yet.** Anyone with the link could see members' names and who defaulted. Add a login first.

## Troubleshooting

| What you see | Likely cause and fix |
|---|---|
| `Set TELEGRAM_BOT_TOKEN in your .env file` | `.env` is missing, or the token is blank. On Windows, check it wasn't saved as `.env.txt`. |
| `InvalidToken` | The token is wrong or was revoked. Copy it again from BotFather. |
| `Conflict: terminated by other getUpdates request` | Two copies are running on one token. Stop one. |
| `NetworkError` at startup | The machine can't reach `api.telegram.org`. Check the connection, VPN or firewall. |
| `No module named ajo` | You're in the wrong folder. Move to the one with `requirements.txt`. |
| `Only a group admin can set up the Ajo` | The sender must be an admin of the Telegram group. |
| `Use a Paystack TEST secret key` | The key is missing or isn't an `sk_test_` key. |

## Where to change things

| File | What it holds |
|---|---|
| `ajo/logic.py` | Ajo rules: rounds, payouts, defaulters, trust scores |
| `ajo/bot.py` | Telegram commands, messages and conversations |
| `ajo/payments.py` | Paystack test mode, mock mode, simulated payouts |
| `ajo/db.py` | Database tables |
| `ajo/receipts.py` | PDF statements |
| `dashboard/` | Flask dashboard |

Run `python -m pytest` after any change. The tests need no internet or token.
