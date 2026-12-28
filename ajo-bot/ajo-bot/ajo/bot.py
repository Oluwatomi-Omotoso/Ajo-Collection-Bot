"""Telegram bot: run with `python -m ajo.bot`."""
import html
import io
import logging
import os
import warnings
from datetime import timedelta, timezone

from dotenv import load_dotenv

load_dotenv()

from telegram import (  # noqa: E402
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
    Update,
)
from telegram.constants import ChatMemberStatus, ParseMode  # noqa: E402
from telegram.error import Forbidden, TelegramError  # noqa: E402
from telegram.warnings import PTBUserWarning  # noqa: E402
from telegram.ext import (  # noqa: E402
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    filters,
)

from . import db, logic, payments, receipts  # noqa: E402
from .logic import AjoError, naira  # noqa: E402

warnings.filterwarnings("ignore", category=PTBUserWarning)  # per_message notice
logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("ajo")

conn = db.connect()
WAT = timezone(timedelta(hours=1))  # Nigeria time, no daylight saving

NAME, PHONE, BVN, PIN_SET, PIN_CONFIRM, PIN_PAY = range(6)


# ---------------------------------------------------------------- small helpers

def mention(user_id: int) -> str:
    return f'<a href="tg://user?id={user_id}">{html.escape(logic.display_name(conn, user_id))}</a>'


def when(iso: str) -> str:
    return logic._dt(iso).astimezone(WAT).strftime("%a %d %b, %I:%M %p WAT")


async def reply(update: Update, text: str, **kw):
    return await update.effective_message.reply_text(text, parse_mode=ParseMode.HTML, **kw)


async def say(context, chat_id: int, text: str, **kw):
    try:
        return await context.bot.send_message(chat_id, text, parse_mode=ParseMode.HTML, **kw)
    except Forbidden:
        log.info("Can't message %s (they haven't started the bot)", chat_id)
    except TelegramError as e:
        log.warning("send to %s failed: %s", chat_id, e)


def deep_link(context, payload: str) -> str:
    return f"https://t.me/{context.bot.username}?start={payload}"


async def is_chat_admin(update: Update) -> bool:
    m = await update.effective_chat.get_member(update.effective_user.id)
    return m.status in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER)


def is_ajo_admin(update: Update) -> bool:
    g = logic.get_group(conn, update.effective_chat.id)
    return bool(g) and g["admin_id"] == update.effective_user.id


def track(update: Update):
    u = update.effective_user
    if u:
        logic.upsert_user(conn, u.id, u.username)


# ---------------------------------------------------------------- help

HELP_GROUP = (
    "<b>🤝 Ajo Bot: rotating savings in your group chat</b>\n\n"
    "<b>Admin</b>\n"
    "/setup &lt;amount&gt; &lt;daily|weekly|monthly|demo&gt; &lt;members&gt; &lt;fixed|random|bidding&gt; [late fee]\n"
    "/minscore &lt;0-100&gt; – minimum trust score to join\n"
    "/startajo – lock members and start round 1\n"
    "/remind – nudge everyone who hasn't paid\n"
    "/forcedue – (demo) end the current round's deadline now\n\n"
    "<b>Everyone</b>\n"
    "/join – join this Ajo\n"
    "/pay – pay your contribution\n"
    "/status – who has paid, the pot, who collects next\n"
    "/members – payout order and trust scores\n"
    "/bid &lt;naira&gt; – bid for this round's pot (bidding mode)\n"
    "/leaderboard – on-time streaks\n\n"
    "Example: <code>/setup 5000 weekly 5 random</code>"
)

HELP_PRIVATE = (
    "<b>🤝 Ajo Bot</b>\n\n"
    "Add me to a Telegram group and send /setup there to start an Ajo.\n\n"
    "Here in private you can use:\n"
    "/verify – complete KYC and set your PIN\n"
    "/pay – pay into one of your Ajo groups\n"
    "/trust – see your trust score\n"
    "/mygroups – your Ajo groups\n"
    "/receipt – download a PDF statement\n"
    "/leaderboard – top savers\n"
    "/cancel – stop what you're doing"
)


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    track(update)
    await reply(update, HELP_PRIVATE if update.effective_chat.type == "private" else HELP_GROUP)


# ---------------------------------------------------------------- group: setup & members

async def setup_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    track(update)
    if not await is_chat_admin(update):
        return await reply(update, "Only a group admin can set up the Ajo.")
    if len(context.args) not in (4, 5):
        return await reply(
            update,
            "Usage: <code>/setup &lt;amount&gt; &lt;daily|weekly|monthly|demo&gt; &lt;members&gt; "
            "&lt;fixed|random|bidding&gt; [late fee]</code>\n\nExample: <code>/setup 5000 weekly 5 random</code>\n"
            "Tip: use <b>demo</b> for 5-minute rounds during a presentation.",
        )
    chat = update.effective_chat
    try:
        g = logic.setup_group(conn, chat.id, chat.title, update.effective_user.id, *context.args)
    except AjoError as e:
        return await reply(update, f"⚠️ {e}")
    order = {"fixed": "first come, first collect",
             "random": "random draw when the Ajo starts",
             "bidding": "highest bidder each round"}[g["payout_mode"]]
    await reply(
        update,
        f"✅ <b>Ajo created: {html.escape(chat.title or 'this group')}</b>\n\n"
        f"💰 Contribution: <b>{naira(g['amount'])}</b> {g['frequency']}\n"
        f"👥 Members: <b>{g['size']}</b>\n"
        f"🏦 Each payout: <b>{naira(g['amount'] * g['size'])}</b>\n"
        f"🔀 Payout order: {order}\n"
        f"⏰ Late fee: {naira(g['late_fee'])}\n\n"
        f"Everyone who wants in, send /join.",
    )


async def minscore_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_ajo_admin(update):
        return await reply(update, "Only the Ajo admin can do that.")
    try:
        logic.set_min_trust(conn, update.effective_chat.id, int(context.args[0]))
    except (IndexError, ValueError):
        return await reply(update, "Usage: /minscore 60")
    except AjoError as e:
        return await reply(update, f"⚠️ {e}")
    await reply(update, f"🛡️ Only members with a trust score of {context.args[0]}+ can join now.")


async def join_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    track(update)
    uid, gid = update.effective_user.id, update.effective_chat.id
    u = logic.get_user(conn, uid)
    if not u["kyc_done"]:
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("🔐 Verify & join", url=deep_link(context, f"join_{gid}"))]])
        return await reply(
            update,
            f"{mention(uid)}, first verify your identity in a private chat with me. It takes a minute.",
            reply_markup=kb,
        )
    await _do_join(update, context, gid, uid)


async def _do_join(update, context, gid, uid):
    try:
        pos = logic.join_group(conn, gid, uid)
    except AjoError as e:
        return await reply(update, f"⚠️ {e}")
    g = logic.get_group(conn, gid)
    u = logic.get_user(conn, uid)
    await say(context, gid, f"👋 {mention(uid)} joined the Ajo (trust score {u['trust_score']}). "
                            f"<b>{pos}/{g['size']}</b> members.")
    if pos == g["size"]:
        await say(context, gid, "🎉 The Ajo is full! The admin can now send /startajo.")
    if update.effective_chat.type == "private":
        await reply(update, f"✅ You're in <b>{html.escape(g['title'] or 'the group')}</b>.")


async def members_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    ms = logic.members(conn, update.effective_chat.id)
    if not ms:
        return await reply(update, "No members yet. Send /join.")
    g = logic.get_group(conn, update.effective_chat.id)
    lines = [f"<b>👥 Members ({len(ms)}/{g['size']})</b>"]
    for m in ms:
        tick = " ✅ collected" if m["has_collected"] else ""
        fees = f" ⚠️ owes {naira(m['outstanding_fees'])}" if m["outstanding_fees"] else ""
        order = f"{m['position']}. " if g["payout_mode"] != "bidding" else "• "
        lines.append(f"{order}{mention(m['user_id'])} (trust {m['trust_score']}){tick}{fees}")
    await reply(update, "\n".join(lines))


async def startajo_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    gid = update.effective_chat.id
    if not is_ajo_admin(update):
        return await reply(update, "Only the Ajo admin can start it.")
    try:
        r = logic.start_cycle(conn, gid)
    except AjoError as e:
        return await reply(update, f"⚠️ {e}")
    g = logic.get_group(conn, gid)
    lines = ["🚀 <b>The Ajo has started!</b>\n"]
    if g["payout_mode"] == "bidding":
        lines.append("Each round, members who haven't collected can /bid. The highest bid wins the pot, "
                     "and the bid is shared among everyone else.")
    else:
        lines.append("<b>Payout order</b>" + (" (random draw 🎲)" if g["payout_mode"] == "random" else ""))
        lines += [f"{m['position']}. {mention(m['user_id'])}" for m in logic.members(conn, gid)]
    lines.append(_round_intro(g, r))
    await reply(update, "\n".join(lines))


def _round_intro(g, r) -> str:
    who = mention(r["recipient_id"]) if r["recipient_id"] else "the highest bidder"
    return (f"\n<b>Round {r['number']} of {g['size']}</b>\n"
            f"Everyone pays {naira(g['amount'])} by <b>{when(r['due_at'])}</b>.\n"
            f"This round's pot of {naira(g['amount'] * g['size'])} goes to {who}.\nTap /pay to contribute.")


# ---------------------------------------------------------------- group: status, bids, admin tools

async def status_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        s = logic.status(conn, update.effective_chat.id)
    except AjoError as e:
        return await reply(update, f"⚠️ {e}")
    g, r = s["group"], s["round"]
    if g["status"] == "setup":
        return await reply(update, f"⏳ Waiting for members: {len(s['members'])}/{g['size']} joined. Send /join.")
    if g["status"] == "completed":
        return await reply(update, "🏁 This Ajo cycle is complete. The admin can /setup a new one.")
    lines = [f"📊 <b>Round {r['number']} of {g['size']}</b>  |  due {when(r['due_at'])}\n"]
    for m in s["members"]:
        paid = m["user_id"] in s["paid"]
        fees = f" (owes {naira(m['outstanding_fees'])} late fee)" if m["outstanding_fees"] else ""
        lines.append(f"{'✅' if paid else '❌'} {mention(m['user_id'])}{fees}")
    lines.append(f"\n💰 Pot so far: <b>{naira(s['pot_so_far'])}</b> of {naira(g['amount'] * g['size'])}")
    if g["payout_mode"] == "bidding":
        tb = s["top_bid"]
        lines.append("🏷️ Top bid: " + (f"{naira(tb['amount'])} by {mention(tb['user_id'])}" if tb else "none yet"))
    else:
        lines.append(f"🎯 Collecting this round: {mention(r['recipient_id'])}")
    await reply(update, "\n".join(lines))


async def bid_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    track(update)
    try:
        b = logic.place_bid(conn, update.effective_chat.id, update.effective_user.id,
                            context.args[0] if context.args else None)
    except AjoError as e:
        return await reply(update, f"⚠️ {e}")
    await reply(update, f"🏷️ {mention(update.effective_user.id)} bid {naira(b['amount'])} for round "
                        f"{b['round_number']}. Top bid: {naira(b['top_bid'])}.")


async def remind_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    gid = update.effective_chat.id
    if not is_ajo_admin(update):
        return await reply(update, "Only the Ajo admin can send reminders.")
    s = logic.status(conn, gid)
    if not s["round"]:
        return await reply(update, "There's no open round.")
    unpaid = [m["user_id"] for m in s["members"] if m["user_id"] not in s["paid"]]
    await _send_reminder(context, {"group_id": gid, "round_number": s["round"]["number"], "unpaid": unpaid,
                                   "due_at": s["round"]["due_at"], "amount": s["group"]["amount"]})


async def forcedue_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_ajo_admin(update):
        return await reply(update, "Only the Ajo admin can do that.")
    try:
        logic.force_deadline(conn, update.effective_chat.id)
    except AjoError as e:
        return await reply(update, f"⚠️ {e}")
    await reply(update, "⏱️ (Demo) The deadline for this round has now passed.")
    await deadline_job(context)


async def leaderboard_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    private = update.effective_chat.type == "private"
    rows = logic.leaderboard(conn, None if private else update.effective_chat.id)
    if not rows:
        return await reply(update, "No savers yet.")
    medals = ["🥇", "🥈", "🥉"]
    lines = ["🔥 <b>On-time streak leaderboard</b>" + (" (all groups)" if private else "")]
    for i, u in enumerate(rows):
        streak = u["best_streak"] if private else u["streak"]
        lines.append(f"{medals[i] if i < 3 else f'{i + 1}.'} {mention(u['id'])}: {streak} in a row, "
                     f"trust {u['trust_score']}")
    await reply(update, "\n".join(lines))


async def pay_group_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    gid = update.effective_chat.id
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("💳 Pay privately", url=deep_link(context, f"pay_{gid}"))]])
    await reply(update, "Payments happen in a private chat so your PIN stays secret. Tap below 👇", reply_markup=kb)


# ---------------------------------------------------------------- private: /start, KYC, PIN, payment

async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    track(update)
    uid = update.effective_user.id
    u = logic.get_user(conn, uid)
    payload = context.args[0] if context.args else ""

    if payload.startswith("join_"):
        gid = int(payload[5:])
        if u["kyc_done"]:
            await _do_join(update, context, gid, uid)
            return ConversationHandler.END
        context.user_data["pending_join"] = gid
        return await _start_kyc(update, context)

    if payload.startswith("pay_"):
        return await _ask_pay_pin(update, context, int(payload[4:]))

    await reply(update, "Hi! I run Ajo (Esusu) savings groups inside Telegram. 🤝\n\n" + HELP_PRIVATE)
    return ConversationHandler.END


async def verify_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    track(update)
    if logic.get_user(conn, update.effective_user.id)["kyc_done"]:
        await reply(update, "✅ You're already verified.")
        return ConversationHandler.END
    return await _start_kyc(update, context)


async def _start_kyc(update, context):
    await reply(update, "🔐 <b>Quick verification (mock KYC)</b>\n\nThis is a class demo. "
                        "Don't send real BVN details.\n\nStep 1 of 4: What's your full name?")
    return NAME


async def kyc_name(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        context.user_data["kyc_name"] = logic.validate_name(update.message.text)
    except AjoError as e:
        await reply(update, f"⚠️ {e}")
        return NAME
    kb = ReplyKeyboardMarkup([[KeyboardButton("📱 Share my phone number", request_contact=True)]],
                             one_time_keyboard=True, resize_keyboard=True)
    await reply(update, "Step 2 of 4: Your phone number? Type it or tap the button.", reply_markup=kb)
    return PHONE


async def kyc_phone(update: Update, context: ContextTypes.DEFAULT_TYPE):
    raw = update.message.contact.phone_number if update.message.contact else update.message.text
    try:
        context.user_data["kyc_phone"] = logic.validate_phone(raw or "")
    except AjoError as e:
        await reply(update, f"⚠️ {e}")
        return PHONE
    await reply(update, "Step 3 of 4: Your 11-digit BVN. <b>Use a made-up one</b>, e.g. 22212345678.",
                reply_markup=ReplyKeyboardRemove())
    return BVN


async def kyc_bvn(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        context.user_data["kyc_bvn"] = logic.validate_bvn(update.message.text)
    except AjoError as e:
        await reply(update, f"⚠️ {e}")
        return BVN
    await _try_delete(update)
    await reply(update, "✔️ BVN checked (simulated).\n\nStep 4 of 4: Choose a 4-digit transaction PIN. "
                        "I'll delete your message right away.")
    return PIN_SET


async def kyc_pin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await _try_delete(update)
    try:
        context.user_data["kyc_pin"] = logic.validate_pin(update.message.text)
    except AjoError as e:
        await reply(update, f"⚠️ {e}")
        return PIN_SET
    await reply(update, "Type the PIN again to confirm.")
    return PIN_CONFIRM


async def kyc_pin_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await _try_delete(update)
    if update.message.text.strip() != context.user_data.get("kyc_pin"):
        await reply(update, "Those PINs don't match. Choose your 4-digit PIN again.")
        return PIN_SET
    d = context.user_data
    logic.save_kyc(conn, update.effective_user.id, d["kyc_name"], d["kyc_phone"], d["kyc_bvn"], d["kyc_pin"])
    for k in ("kyc_name", "kyc_phone", "kyc_bvn", "kyc_pin"):
        d.pop(k, None)
    await reply(update, f"🎉 You're verified, {html.escape(logic.display_name(conn, update.effective_user.id))}! "
                        f"Your trust score starts at {logic.TRUST_START}/100.")
    gid = d.pop("pending_join", None)
    if gid:
        await _do_join(update, context, gid, update.effective_user.id)
    return ConversationHandler.END


async def _try_delete(update: Update):
    try:
        await update.message.delete()
    except TelegramError:
        pass


async def pay_private_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    track(update)
    uid = update.effective_user.id
    open_groups = []
    for g in logic.user_groups(conn, uid):
        try:
            logic.amount_due(conn, g["id"], uid)
            open_groups.append(g)
        except AjoError:
            pass
    if not open_groups:
        await reply(update, "You have nothing to pay right now. 🎉")
        return ConversationHandler.END
    if len(open_groups) == 1:
        return await _ask_pay_pin(update, context, open_groups[0]["id"])
    kb = InlineKeyboardMarkup([[InlineKeyboardButton(g["title"] or str(g["id"]), callback_data=f"paygrp:{g['id']}")]
                               for g in open_groups])
    await reply(update, "Which Ajo do you want to pay into?", reply_markup=kb)
    return ConversationHandler.END


async def paygrp_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.callback_query.answer()
    return await _ask_pay_pin(update, context, int(update.callback_query.data.split(":")[1]))


async def _ask_pay_pin(update, context, gid):
    uid = update.effective_user.id
    if not logic.get_user(conn, uid)["kyc_done"]:
        await reply(update, "Please /verify first.")
        return ConversationHandler.END
    try:
        due = logic.amount_due(conn, gid, uid)
    except AjoError as e:
        await reply(update, f"⚠️ {e}")
        return ConversationHandler.END
    g = logic.get_group(conn, gid)
    context.user_data.update(pay_group=gid, pin_tries=0)
    fee = f"\n➕ Late fee: {naira(due['late_fee'])}" if due["late_fee"] else ""
    await reply(update, f"💳 <b>{html.escape(g['title'] or 'Ajo')} – round {due['round']['number']}</b>\n"
                        f"Contribution: {naira(due['contribution'])}{fee}\n<b>Total: {naira(due['total'])}</b>\n\n"
                        f"Enter your 4-digit PIN to continue.")
    return PIN_PAY


async def pay_pin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await _try_delete(update)
    uid, gid = update.effective_user.id, context.user_data.get("pay_group")
    if not logic.check_pin(conn, uid, update.message.text or ""):
        context.user_data["pin_tries"] += 1
        if context.user_data["pin_tries"] >= 3:
            await reply(update, "🔒 Too many wrong PINs. Payment cancelled.")
            return ConversationHandler.END
        await reply(update, f"❌ Wrong PIN. {3 - context.user_data['pin_tries']} tries left.")
        return PIN_PAY

    ref = payments.new_reference(gid, uid)
    try:
        due = logic.create_pending_contribution(conn, gid, uid, ref)
        url = await payments.create_checkout(ref, due["total"], uid, f"Ajo round {due['round']['number']}")
    except AjoError as e:
        await reply(update, f"⚠️ {e}")
        return ConversationHandler.END
    except Exception as e:  # network / Paystack problems
        log.exception("checkout failed")
        await reply(update, f"⚠️ Couldn't reach Paystack ({html.escape(str(e))}). Try again in a moment.")
        return ConversationHandler.END

    if url:
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton(f"💳 Pay {naira(due['total'])} on Paystack", url=url)],
            [InlineKeyboardButton("✅ I've paid, confirm it", callback_data=f"verify:{ref}")],
        ])
        text = ("🔓 PIN accepted. Pay with Paystack's <b>test card</b>:\n"
                "<code>4084 0840 8408 4081</code>, any future expiry, CVV <code>408</code>, PIN <code>0000</code>, "
                "OTP <code>123456</code>.\n\nThen come back and tap <b>I've paid</b>.")
    else:
        kb = InlineKeyboardMarkup([[InlineKeyboardButton(f"✅ Simulate paying {naira(due['total'])}",
                                                         callback_data=f"verify:{ref}")]])
        text = "🔓 PIN accepted. (Offline demo mode: no Paystack key set, so tap to simulate the payment.)"
    await reply(update, text, reply_markup=kb)
    return ConversationHandler.END


async def cancel_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.clear()
    await reply(update, "Cancelled.", reply_markup=ReplyKeyboardRemove())
    return ConversationHandler.END


async def verify_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    ref = q.data.split(":", 1)[1]
    try:
        ok = await payments.verify(ref)
    except Exception as e:
        log.exception("verify failed")
        return await q.answer(f"Couldn't check with Paystack: {e}", show_alert=True)
    if not ok:
        return await q.answer("Paystack hasn't confirmed this payment yet. Finish paying, then tap again.",
                              show_alert=True)
    try:
        res = logic.confirm_contribution(conn, ref)
    except AjoError as e:
        return await q.answer(str(e), show_alert=True)
    await q.answer("Payment confirmed!")
    if res["already"]:
        return
    await q.edit_message_text(f"✅ Payment of {naira(res['amount'])} confirmed. Ref: <code>{ref}</code>",
                              parse_mode=ParseMode.HTML)
    await _after_payment(context, res)


async def _after_payment(context, res):
    gid = res["group_id"]
    late = "" if res["on_time"] else " (late)"
    await say(context, gid, f"✅ {mention(res['user_id'])} paid {naira(res['amount'])}{late} for round "
                            f"{res['round_number']}. <b>{res['paid_count']}/{res['size']}</b> paid.")
    out = logic.complete_round_if_ready(conn, gid, payments.simulate_transfer)
    if not out:
        return
    g = logic.get_group(conn, gid)
    extra = ""
    if out["late_fees"]:
        extra += f"\n(includes {naira(out['late_fees'])} in late fees)"
    if out["winning_bid"]:
        extra += f"\n🏷️ Winning bid {naira(out['winning_bid'])} is shared among the other members."
    await say(context, gid, f"🎉💸 <b>Everyone has paid round {out['round_number']}!</b>\n\n"
                            f"{mention(out['recipient_id'])} receives <b>{naira(out['payout'])}</b>.{extra}\n"
                            f"Payout ref: <code>{out['reference']}</code> (sandbox)")
    await say(context, out["recipient_id"], f"💸 You received {naira(out['payout'])} from "
                                            f"{html.escape(g['title'] or 'your Ajo')}! (sandbox)")
    if out["cycle_completed"]:
        ms = logic.members(conn, gid)
        lines = ["🏁 <b>Ajo cycle complete!</b> Everyone has collected. Final trust scores:"]
        lines += [f"• {mention(m['user_id'])}: {m['trust_score']}" for m in ms]
        lines.append("\nThe admin can /setup a new cycle anytime.")
        await say(context, gid, "\n".join(lines))
    else:
        await say(context, gid, _round_intro(g, out["next_round"]).strip())


# ---------------------------------------------------------------- private: trust, groups, receipt

async def trust_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    track(update)
    u = logic.get_user(conn, update.effective_user.id)
    if not u["kyc_done"]:
        return await reply(update, "You're not verified yet. Send /verify.")
    bar = "🟩" * (u["trust_score"] // 10) + "⬜" * (10 - u["trust_score"] // 10)
    await reply(update, f"🛡️ <b>Your trust score: {u['trust_score']}/100</b>\n{bar}\n\n"
                        f"✅ On time: {u['on_time']}\n🐢 Late: {u['late']}\n🚨 Missed deadlines: {u['defaults']}\n"
                        f"🔥 Current streak: {u['streak']} (best {u['best_streak']})\n\n"
                        f"+{logic.TRUST_ON_TIME} for every on-time payment, {logic.TRUST_DEFAULT} for every missed "
                        f"deadline. Your score follows you to every Ajo group.")


async def mygroups_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    gs = logic.user_groups(conn, update.effective_user.id)
    if not gs:
        return await reply(update, "You're not in any Ajo yet. Ask a group admin to add me, then send /join there.")
    lines = ["<b>Your Ajo groups</b>"]
    for g in gs:
        lines.append(f"• {html.escape(g['title'] or str(g['id']))}: {naira(g['amount'])} {g['frequency']}, "
                     f"{g['status']}" + (f", round {g['current_round']}" if g["status"] == "active" else ""))
    await reply(update, "\n".join(lines))


async def receipt_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if not logic.get_user(conn, uid)["kyc_done"]:
        return await reply(update, "Send /verify first.")
    pdf = receipts.member_statement(conn, uid)
    await update.message.reply_document(io.BytesIO(pdf), filename="ajo-statement.pdf",
                                        caption="🧾 Your Ajo statement (sandbox).")


# ---------------------------------------------------------------- background job

async def _send_reminder(context, ev):
    if not ev["unpaid"]:
        return await say(context, ev["group_id"], "Everyone has paid this round. 🙌")
    tags = ", ".join(mention(u) for u in ev["unpaid"])
    await say(context, ev["group_id"], f"⏰ <b>Reminder:</b> round {ev['round_number']} is due "
                                       f"{when(ev['due_at'])}.\nStill to pay: {tags}\nTap /pay 🙏")
    for uid in ev["unpaid"]:
        await say(context, uid, f"⏰ Friendly reminder: your {naira(ev['amount'])} Ajo contribution is due "
                                f"{when(ev['due_at'])}. Send /pay.")


async def deadline_job(context: ContextTypes.DEFAULT_TYPE):
    for ev in logic.process_deadlines(conn):
        if ev["type"] == "reminder":
            await _send_reminder(context, ev)
        elif ev["type"] == "defaulters":
            tags = "\n".join(f"• {mention(u)}" for u in ev["unpaid"])
            text = (f"🚨 <b>Round {ev['round_number']} deadline missed</b> by:\n{tags}\n\n"
                    f"Each has a {naira(ev['late_fee'])} late fee added and loses "
                    f"{-logic.TRUST_DEFAULT} trust points. The pot is held until everyone pays. Tap /pay.")
            if ev["swap"]:
                text += (f"\n\n🔁 {mention(ev['swap']['from'])} can't collect while behind on payments, so "
                         f"{mention(ev['swap']['to'])} collects this round instead and they swap places.")
            await say(context, ev["group_id"], text)
            for uid in ev["unpaid"]:
                await say(context, uid, f"🚨 You missed the Ajo deadline. A {naira(ev['late_fee'])} late fee "
                                        f"was added. Send /pay to catch up.")


# ---------------------------------------------------------------- wiring

def build_app(token: str, request=None) -> Application:
    builder = Application.builder().token(token)
    if request:  # used by the offline tests
        builder = builder.request(request).get_updates_request(request)
    app = builder.build()
    group = filters.ChatType.GROUPS
    private = filters.ChatType.PRIVATE
    text = filters.TEXT & ~filters.COMMAND

    app.add_handler(ConversationHandler(
        entry_points=[
            CommandHandler("start", start_cmd, private),
            CommandHandler("verify", verify_cmd, private),
            CommandHandler("pay", pay_private_cmd, private),
            CallbackQueryHandler(paygrp_button, pattern=r"^paygrp:"),
        ],
        states={
            NAME: [MessageHandler(text, kyc_name)],
            PHONE: [MessageHandler(filters.CONTACT | text, kyc_phone)],
            BVN: [MessageHandler(text, kyc_bvn)],
            PIN_SET: [MessageHandler(text, kyc_pin)],
            PIN_CONFIRM: [MessageHandler(text, kyc_pin_confirm)],
            PIN_PAY: [MessageHandler(text, pay_pin)],
        },
        fallbacks=[CommandHandler("cancel", cancel_cmd)],
        allow_reentry=True,
    ))
    for name, fn in [("setup", setup_cmd), ("join", join_cmd), ("members", members_cmd),
                     ("startajo", startajo_cmd), ("status", status_cmd), ("pay", pay_group_cmd),
                     ("bid", bid_cmd), ("remind", remind_cmd), ("forcedue", forcedue_cmd),
                     ("minscore", minscore_cmd)]:
        app.add_handler(CommandHandler(name, fn, group))
    for name, fn in [("trust", trust_cmd), ("mygroups", mygroups_cmd), ("receipt", receipt_cmd)]:
        app.add_handler(CommandHandler(name, fn, private))
    app.add_handler(CommandHandler("leaderboard", leaderboard_cmd))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(CallbackQueryHandler(verify_button, pattern=r"^verify:"))

    app.job_queue.run_repeating(deadline_job, interval=30, first=5)
    return app


def main():
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not token:
        raise SystemExit("Set TELEGRAM_BOT_TOKEN in your .env file (see README).")
    app = build_app(token)
    log.info("Ajo bot running. Payment mode: %s", payments.mode())
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
