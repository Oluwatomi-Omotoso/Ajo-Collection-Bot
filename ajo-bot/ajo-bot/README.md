# 🤝 Ajo Bot: Rotating Savings in Telegram

A Telegram bot that runs a traditional Nigerian **Ajo / Esusu** savings group inside a group chat.
It collects contributions, pays out the pot automatically, chases late payers and gives every
member a **trust score** that follows them from group to group.

> **Sandbox only.** Payments use Paystack **test mode** (or an offline "mock" mode). No real money moves,
> and the KYC is simulated. Never type a real BVN into the bot.

---

## What it does (mapped to the project objectives)

| # | Objective | How the bot does it |
|---|-----------|---------------------|
| 1 | Group setup | Admin sends `/setup 5000 weekly 5 random` in the group |
| 2 | Member onboarding | `/join` opens a private chat: name, phone, mock BVN, 4-digit PIN (stored hashed) |
| 3 | Contributions | `/pay` → PIN → Paystack test checkout → "I've paid" → bot verifies with Paystack and announces it in the group |
| 4 | Automated payouts | When the last person pays, the pot is released to that round's recipient and announced |
| 5 | Transparency | `/status` shows ✅/❌ for every member, the pot so far and who collects this round |
| 6 | Defaulter handling | Half-time reminders (group + private), public "deadline missed" nudge, late fee, and a defaulter **loses their turn** to the next person in line |
| 7 | Trust score | Starts at 50. +5 per on-time payment, −15 per missed deadline. Admins can set `/minscore 60` to vet joiners |
| 8 | Admin dashboard | A web page with active groups, totals, payout history, defaulters and trust scores |
| ★ | Stretch goals | `/leaderboard` (on-time streaks), `/receipt` (PDF statement), **bidding** payout mode |

### Payout order options
- **fixed**: whoever joined first collects first.
- **random**: the bot draws the order when the Ajo starts.
- **bidding**: each round, members who haven't collected can `/bid 500`. The highest bidder takes the pot
  minus their bid, and the bid is shared equally among everyone else (like interest).

---

## Setup (about 15 minutes)

### 1. Install Python
You need **Python 3.10 or newer**. Check with `python --version`.

### 2. Get the code ready
```bash
cd ajo-bot
python -m venv .venv
# Windows:
.venv\Scripts\activate
# Mac/Linux:
source .venv/bin/activate

pip install -r requirements.txt
```

### 3. Create your bot with BotFather
1. In Telegram, open **@BotFather** and send `/newbot`.
2. Pick a name (e.g. *Ajo Demo Bot*) and a username ending in `bot` (e.g. `ent_ajo_demo_bot`).
3. BotFather sends you a **token** like `123456789:AAH...`. Keep it secret.
4. Optional but nice: send `/setcommands` to BotFather, pick your bot, and paste:
   ```
   setup - (admin) create the Ajo
   join - join this Ajo
   pay - pay your contribution
   status - who has paid and who collects
   members - payout order and trust scores
   startajo - (admin) start round 1
   bid - bid for this round's pot
   remind - (admin) nudge unpaid members
   forcedue - (admin, demo) end the deadline now
   minscore - (admin) minimum trust score
   leaderboard - on-time streaks
   trust - your trust score
   receipt - PDF statement
   verify - KYC and PIN
   help - all commands
   ```

### 4. Get Paystack test keys (optional)
1. Sign up free at [paystack.com](https://paystack.com). You don't need to activate the business for test mode.
2. Go to **Settings → API Keys & Webhooks** and copy the **Test Secret Key** (starts with `sk_test_`).

Skip this step to run in **mock mode**. The bot then shows a "Simulate payment" button instead of a Paystack link.
Mock mode is also a good backup if the Wi-Fi fails during the presentation.

### 5. Fill in `.env`
Copy `.env.example` to `.env` and fill it in:
```
TELEGRAM_BOT_TOKEN=123456789:AAH...
PAYMENT_MODE=paystack        # or mock
PAYSTACK_SECRET_KEY=sk_test_...
DEMO_ROUND_MINUTES=5
```

### 6. Run it
Two terminals (activate the venv in both):
```bash
python -m ajo.bot          # terminal 1: the bot
python -m dashboard.app    # terminal 2: dashboard at http://localhost:5000
```

---

## Running the live demo (4 to 5 people)

Each person needs their own Telegram account on their phone.

1. **Create a Telegram group** with your teammates and add your bot.
2. **Admin** sends: `/setup 1000 demo 5 fixed 200`
   (₦1,000 per round, 5-minute rounds, 5 members, fixed order, ₦200 late fee).
3. **Everyone** sends `/join`, taps **Verify & join**, and answers the 4 questions.
   Use a made-up BVN such as `22212345678`.
4. **Admin** sends `/startajo`. The bot posts the payout order and round 1.
5. **Everyone** sends `/pay`, taps **Pay privately**, enters their PIN and pays:
   - **Paystack mode:** use Paystack's test card from their
     [test payments page](https://paystack.com/docs/payments/test-payments/) (at the time of writing:
     `4084 0840 8408 4081`, any future expiry, CVV `408`, PIN `0000`, OTP `123456`), then tap **I've paid**.
   - **Mock mode:** tap **Simulate payment**.
6. When the last person pays, the bot **pays out round 1** automatically. 🎉
7. **Show a defaulter:** in round 2, have everyone pay *except* the person due to collect.
   The admin sends `/forcedue`. The bot flags them, adds the late fee, cuts their trust score
   and gives their turn to the next person. They then `/pay` (contribution + late fee) and the round pays out.
8. Show `/status`, `/members`, `/trust`, `/leaderboard` and `/receipt` along the way.
9. Open the **dashboard** on the projector: it refreshes every 10 seconds.

**Short on time?** Run `python simulate_cycle.py`. It plays a full 5-member cycle (with a defaulter)
in one second and fills the dashboard with data.

---

## Project structure
```
ajo-bot/
├── ajo/
│   ├── logic.py       # the Ajo rules: rounds, payouts, defaulters, trust score (no Telegram code)
│   ├── bot.py         # Telegram commands and conversations
│   ├── payments.py    # Paystack test mode + mock mode + simulated payouts
│   ├── receipts.py    # PDF statements
│   └── db.py          # SQLite tables
├── dashboard/         # Flask admin dashboard
├── tests/             # automated tests (run: pytest)
├── simulate_cycle.py  # full cycle without Telegram
└── .env.example
```

Run the tests with `pytest`. They play a full 5-member cycle through the real bot handlers
using a fake Telegram server, so no internet is needed.

## Honest limitations (good for the "future work" slide)
- **Payouts are simulated.** Real Paystack Transfers need a registered business and each member's bank
  account. The bot records a payout reference in the ledger instead.
- **KYC is mocked.** A real product would verify BVN through a licensed provider (e.g. via a bank partner).
- **Payment confirmation** uses an "I've paid" button that asks Paystack to verify the payment. A production
  bot would use Paystack **webhooks**, which need a public server.
- **Regulation:** holding other people's money needs a CBN licence or a licensed partner (e.g. a microfinance bank).
