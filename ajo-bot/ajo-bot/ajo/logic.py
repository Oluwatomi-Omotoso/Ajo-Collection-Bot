"""The Ajo rules. No Telegram code lives here, so it can be tested on its own.

Each function takes a sqlite connection and returns plain dicts that the bot
turns into chat messages.
"""
import hashlib
import os
import random
import re
import secrets
from datetime import datetime, timedelta, timezone

FREQUENCIES = {
    "daily": timedelta(days=1),
    "weekly": timedelta(days=7),
    "monthly": timedelta(days=30),
    # Short rounds for the live class demo (default 5 minutes).
    "demo": timedelta(minutes=int(os.getenv("DEMO_ROUND_MINUTES", "5"))),
}
PAYOUT_MODES = ("fixed", "random", "bidding")

TRUST_START = 50
TRUST_ON_TIME = 5     # added for every on-time payment
TRUST_DEFAULT = -15   # removed every time a deadline is missed


class AjoError(Exception):
    """A rule was broken. The message is safe to show to the user."""


# ---------------------------------------------------------------- helpers

def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def _ts(dt: datetime) -> str:
    return dt.isoformat()


def _dt(s: str) -> datetime:
    return datetime.fromisoformat(s)


def naira(n: int) -> str:
    return f"₦{n:,}"


def _clamp(n: int) -> int:
    return max(0, min(100, n))


def _adjust_trust(conn, user_id: int, delta: int):
    row = conn.execute("SELECT trust_score FROM users WHERE id=?", (user_id,)).fetchone()
    conn.execute("UPDATE users SET trust_score=? WHERE id=?", (_clamp(row["trust_score"] + delta), user_id))


# ---------------------------------------------------------------- users & KYC

def upsert_user(conn, user_id: int, username: str | None):
    conn.execute(
        "INSERT INTO users (id, username) VALUES (?, ?) "
        "ON CONFLICT(id) DO UPDATE SET username=excluded.username",
        (user_id, username),
    )
    conn.commit()


def get_user(conn, user_id: int):
    return conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()


def display_name(conn, user_id: int) -> str:
    u = get_user(conn, user_id)
    if not u:
        return str(user_id)
    return u["full_name"] or (f"@{u['username']}" if u["username"] else str(user_id))


def validate_name(name: str) -> str:
    name = " ".join(name.split())
    if len(name) < 3 or len(name.split()) < 2 or not re.fullmatch(r"[A-Za-z' -]+", name):
        raise AjoError("Please send your first and last name, letters only (e.g. Ada Okafor).")
    return name.title()


def validate_phone(phone: str) -> str:
    p = re.sub(r"[\s-]", "", phone)
    if p.startswith("+234"):
        p = "0" + p[4:]
    elif p.startswith("234"):
        p = "0" + p[3:]
    if not re.fullmatch(r"0[789][01]\d{8}", p):
        raise AjoError("That doesn't look like a Nigerian number. Try e.g. 08031234567.")
    return p


def validate_bvn(bvn: str) -> str:
    """Mock BVN check: 11 digits, starts with 2 (like real BVNs). No real lookup."""
    b = bvn.strip()
    if not re.fullmatch(r"2\d{10}", b):
        raise AjoError("A BVN is 11 digits and starts with 2. For this demo, any such number works (e.g. 22212345678).")
    return b[:3] + "*****" + b[-3:]


def validate_pin(pin: str) -> str:
    p = pin.strip()
    if not re.fullmatch(r"\d{4}", p):
        raise AjoError("Your PIN must be exactly 4 digits.")
    if len(set(p)) == 1 or p in ("1234", "4321", "0123"):
        raise AjoError("That PIN is too easy to guess. Pick another 4 digits.")
    return p


def hash_pin(pin: str, salt: str | None = None) -> tuple[str, str]:
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", pin.encode(), bytes.fromhex(salt), 100_000).hex()
    return digest, salt


def check_pin(conn, user_id: int, pin: str) -> bool:
    u = get_user(conn, user_id)
    if not u or not u["pin_hash"]:
        return False
    digest, _ = hash_pin(pin.strip(), u["pin_salt"])
    return secrets.compare_digest(digest, u["pin_hash"])


def save_kyc(conn, user_id: int, full_name: str, phone: str, bvn_masked: str, pin: str):
    digest, salt = hash_pin(pin)
    conn.execute(
        "UPDATE users SET full_name=?, phone=?, bvn_masked=?, pin_hash=?, pin_salt=?, kyc_done=1 WHERE id=?",
        (full_name, phone, bvn_masked, digest, salt, user_id),
    )
    conn.commit()


# ---------------------------------------------------------------- groups

def get_group(conn, group_id: int):
    return conn.execute("SELECT * FROM groups WHERE id=?", (group_id,)).fetchone()


def setup_group(conn, group_id, title, admin_id, amount, frequency, size, payout_mode, late_fee=None):
    g = get_group(conn, group_id)
    if g and g["status"] == "active":
        raise AjoError("This group already has an Ajo running. Wait for the cycle to finish.")
    try:
        amount, size = int(amount), int(size)
    except (TypeError, ValueError):
        raise AjoError("Amount and number of members must be whole numbers.")
    frequency, payout_mode = frequency.lower(), payout_mode.lower()
    if amount < 100:
        raise AjoError("The contribution must be at least ₦100.")
    if not 2 <= size <= 50:
        raise AjoError("An Ajo needs between 2 and 50 members.")
    if frequency not in FREQUENCIES:
        raise AjoError("Frequency must be daily, weekly, monthly or demo.")
    if payout_mode not in PAYOUT_MODES:
        raise AjoError("Payout order must be fixed, random or bidding.")
    late_fee = int(late_fee) if late_fee is not None else max(100, amount // 10)  # default 10%

    if g:  # restart a finished or half-set-up group
        conn.execute("DELETE FROM members WHERE group_id=?", (group_id,))
        conn.execute(
            "UPDATE groups SET title=?, admin_id=?, amount=?, frequency=?, size=?, payout_mode=?, "
            "late_fee=?, status='setup', current_round=0 WHERE id=?",
            (title, admin_id, amount, frequency, size, payout_mode, late_fee, group_id),
        )
    else:
        conn.execute(
            "INSERT INTO groups (id, title, admin_id, amount, frequency, size, payout_mode, late_fee) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (group_id, title, admin_id, amount, frequency, size, payout_mode, late_fee),
        )
    conn.commit()
    return get_group(conn, group_id)


def set_min_trust(conn, group_id, score: int):
    if not 0 <= score <= 100:
        raise AjoError("The minimum trust score must be between 0 and 100.")
    conn.execute("UPDATE groups SET min_trust=? WHERE id=?", (score, group_id))
    conn.commit()


def members(conn, group_id):
    return conn.execute(
        "SELECT m.*, u.full_name, u.username, u.trust_score FROM members m "
        "JOIN users u ON u.id=m.user_id WHERE group_id=? ORDER BY position",
        (group_id,),
    ).fetchall()


def join_group(conn, group_id, user_id) -> int:
    g = get_group(conn, group_id)
    if not g:
        raise AjoError("This group has no Ajo yet. The admin should run /setup first.")
    if g["status"] != "setup":
        raise AjoError("This Ajo has already started. Ask the admin to start a new cycle.")
    u = get_user(conn, user_id)
    if not u or not u["kyc_done"]:
        raise AjoError("You need to finish verification (KYC) first.")
    if conn.execute("SELECT 1 FROM members WHERE group_id=? AND user_id=?", (group_id, user_id)).fetchone():
        raise AjoError("You're already in this Ajo.")
    if u["trust_score"] < g["min_trust"]:
        raise AjoError(
            f"This group needs a trust score of at least {g['min_trust']}. Yours is {u['trust_score']}."
        )
    count = len(members(conn, group_id))
    if count >= g["size"]:
        raise AjoError("This Ajo is full.")
    conn.execute(
        "INSERT INTO members (group_id, user_id, position) VALUES (?,?,?)", (group_id, user_id, count + 1)
    )
    conn.commit()
    return count + 1


def start_cycle(conn, group_id, now=None):
    now = now or utcnow()
    g = get_group(conn, group_id)
    if not g or g["status"] != "setup":
        raise AjoError("There's no Ajo waiting to start here.")
    ms = members(conn, group_id)
    if len(ms) < g["size"]:
        raise AjoError(f"Only {len(ms)} of {g['size']} members have joined so far.")
    if g["payout_mode"] == "random":  # draw the order once, in public
        ids = [m["user_id"] for m in ms]
        random.shuffle(ids)
        for pos, uid in enumerate(ids, 1):
            conn.execute("UPDATE members SET position=? WHERE group_id=? AND user_id=?", (pos, group_id, uid))
    conn.execute("UPDATE groups SET status='active' WHERE id=?", (group_id,))
    conn.commit()
    return _open_round(conn, group_id, 1, now)


def _open_round(conn, group_id, number, now):
    g = get_group(conn, group_id)
    recipient = None
    if g["payout_mode"] != "bidding":
        row = conn.execute(
            "SELECT user_id FROM members WHERE group_id=? AND has_collected=0 ORDER BY position LIMIT 1",
            (group_id,),
        ).fetchone()
        recipient = row["user_id"]
    due = now + FREQUENCIES[g["frequency"]]
    conn.execute(
        "INSERT INTO rounds (group_id, number, recipient_id, due_at) VALUES (?,?,?,?)",
        (group_id, number, recipient, _ts(due)),
    )
    conn.execute("UPDATE groups SET current_round=? WHERE id=?", (number, group_id))
    conn.commit()
    return open_round(conn, group_id)


def open_round(conn, group_id):
    return conn.execute(
        "SELECT * FROM rounds WHERE group_id=? AND status='open' ORDER BY number DESC LIMIT 1", (group_id,)
    ).fetchone()


def paid_user_ids(conn, round_id) -> set[int]:
    rows = conn.execute(
        "SELECT user_id FROM contributions WHERE round_id=? AND status='success'", (round_id,)
    ).fetchall()
    return {r["user_id"] for r in rows}


# ---------------------------------------------------------------- payments

def amount_due(conn, group_id, user_id) -> dict:
    g = get_group(conn, group_id)
    m = conn.execute("SELECT * FROM members WHERE group_id=? AND user_id=?", (group_id, user_id)).fetchone()
    if not m:
        raise AjoError("You're not a member of this Ajo.")
    r = open_round(conn, group_id)
    if not r:
        raise AjoError("There's no open round to pay into right now.")
    if user_id in paid_user_ids(conn, r["id"]):
        raise AjoError(f"You've already paid for round {r['number']}. 🎉")
    return {
        "round": r,
        "contribution": g["amount"],
        "late_fee": m["outstanding_fees"],
        "total": g["amount"] + m["outstanding_fees"],
    }


def create_pending_contribution(conn, group_id, user_id, reference) -> dict:
    due = amount_due(conn, group_id, user_id)
    conn.execute(
        "INSERT INTO contributions (group_id, round_id, user_id, amount, late_fee, reference) VALUES (?,?,?,?,?,?)",
        (group_id, due["round"]["id"], user_id, due["contribution"], due["late_fee"], reference),
    )
    conn.commit()
    return due


def confirm_contribution(conn, reference, now=None) -> dict:
    """Mark a payment successful (after Paystack verified it). Safe to call twice."""
    now = now or utcnow()
    c = conn.execute("SELECT * FROM contributions WHERE reference=?", (reference,)).fetchone()
    if not c:
        raise AjoError("I can't find that payment.")
    if c["status"] == "success":
        return {"already": True, "group_id": c["group_id"]}
    r = conn.execute("SELECT * FROM rounds WHERE id=?", (c["round_id"],)).fetchone()
    if r["status"] != "open" or c["user_id"] in paid_user_ids(conn, r["id"]):
        raise AjoError("That round is already closed or paid for.")
    on_time = int(now <= _dt(r["due_at"]))
    conn.execute(
        "UPDATE contributions SET status='success', paid_at=?, on_time=? WHERE id=?", (_ts(now), on_time, c["id"])
    )
    conn.execute(
        "UPDATE members SET outstanding_fees = MAX(0, outstanding_fees - ?) WHERE group_id=? AND user_id=?",
        (c["late_fee"], c["group_id"], c["user_id"]),
    )
    if on_time:
        conn.execute(
            "UPDATE users SET on_time=on_time+1, streak=streak+1, best_streak=MAX(best_streak, streak+1) WHERE id=?",
            (c["user_id"],),
        )
        _adjust_trust(conn, c["user_id"], TRUST_ON_TIME)
    else:
        conn.execute("UPDATE users SET late=late+1, streak=0 WHERE id=?", (c["user_id"],))
    conn.commit()
    g = get_group(conn, c["group_id"])
    return {
        "already": False,
        "group_id": c["group_id"],
        "user_id": c["user_id"],
        "round_number": r["number"],
        "amount": c["amount"] + c["late_fee"],
        "on_time": bool(on_time),
        "paid_count": len(paid_user_ids(conn, r["id"])),
        "size": g["size"],
    }


# ---------------------------------------------------------------- bidding

def place_bid(conn, group_id, user_id, amount) -> dict:
    g = get_group(conn, group_id)
    if not g or g["payout_mode"] != "bidding" or g["status"] != "active":
        raise AjoError("Bidding is only for active Ajo groups that use the bidding payout order.")
    m = conn.execute("SELECT * FROM members WHERE group_id=? AND user_id=?", (group_id, user_id)).fetchone()
    if not m:
        raise AjoError("You're not a member of this Ajo.")
    if m["has_collected"]:
        raise AjoError("You've already collected a payout this cycle.")
    try:
        amount = int(amount)
    except (TypeError, ValueError):
        raise AjoError("Usage: /bid <discount in naira>, e.g. /bid 500")
    pot = g["amount"] * g["size"]
    if not 0 < amount < pot // 2:
        raise AjoError(f"Your bid must be between ₦1 and {naira(pot // 2 - 1)}.")
    r = open_round(conn, group_id)
    conn.execute(
        "INSERT INTO bids (round_id, user_id, amount) VALUES (?,?,?) "
        "ON CONFLICT(round_id, user_id) DO UPDATE SET amount=excluded.amount",
        (r["id"], user_id, amount),
    )
    conn.commit()
    top = conn.execute("SELECT MAX(amount) AS a FROM bids WHERE round_id=?", (r["id"],)).fetchone()["a"]
    return {"round_number": r["number"], "amount": amount, "top_bid": top}


# ---------------------------------------------------------------- payouts

def _defaulted_this_round(conn, round_id) -> set[int]:
    rows = conn.execute("SELECT user_id FROM defaults_log WHERE round_id=?", (round_id,)).fetchall()
    return {r["user_id"] for r in rows}


def complete_round_if_ready(conn, group_id, transfer_fn, now=None) -> dict | None:
    """If everyone has paid this round, release the pot. Returns payout info or None.

    transfer_fn(user_id, amount) -> reference  (sandbox payout, see payments.py)
    """
    now = now or utcnow()
    g = get_group(conn, group_id)
    r = open_round(conn, group_id)
    if not r or len(paid_user_ids(conn, r["id"])) < g["size"]:
        return None

    candidates = conn.execute(
        "SELECT user_id FROM members WHERE group_id=? AND has_collected=0 ORDER BY position", (group_id,)
    ).fetchall()
    candidates = [c["user_id"] for c in candidates]
    blocked = _defaulted_this_round(conn, r["id"])
    eligible = [u for u in candidates if u not in blocked] or candidates  # last person always collects

    winning_bid = 0
    if g["payout_mode"] == "bidding":
        bid = conn.execute(
            "SELECT user_id, amount FROM bids WHERE round_id=? ORDER BY amount DESC, rowid LIMIT 50", (r["id"],)
        ).fetchall()
        bid = next((b for b in bid if b["user_id"] in eligible), None)
        if bid and len(candidates) > 1:
            recipient, winning_bid = bid["user_id"], bid["amount"]
        else:
            recipient = eligible[0]
    else:
        recipient = r["recipient_id"] if r["recipient_id"] in eligible else eligible[0]

    late_fees = conn.execute(
        "SELECT COALESCE(SUM(late_fee),0) AS f FROM contributions WHERE round_id=? AND status='success'", (r["id"],)
    ).fetchone()["f"]
    pot = g["amount"] * g["size"] + late_fees
    payout = pot - winning_bid
    if winning_bid:  # the discount is shared equally by everyone else, like interest
        others = [m["user_id"] for m in members(conn, group_id) if m["user_id"] != recipient]
        share = winning_bid // len(others)
        for uid in others:
            conn.execute(
                "UPDATE members SET bonus_earned=bonus_earned+? WHERE group_id=? AND user_id=?",
                (share, group_id, uid),
            )

    reference = transfer_fn(recipient, payout)
    conn.execute(
        "UPDATE rounds SET status='paid_out', recipient_id=?, payout_amount=?, payout_reference=?, "
        "winning_bid=?, paid_out_at=? WHERE id=?",
        (recipient, payout, reference, winning_bid, _ts(now), r["id"]),
    )
    conn.execute("UPDATE members SET has_collected=1 WHERE group_id=? AND user_id=?", (group_id, recipient))
    conn.commit()

    result = {
        "round_number": r["number"],
        "recipient_id": recipient,
        "pot": pot,
        "late_fees": late_fees,
        "winning_bid": winning_bid,
        "payout": payout,
        "reference": reference,
        "next_round": None,
        "cycle_completed": False,
    }
    if r["number"] >= g["size"]:
        conn.execute("UPDATE groups SET status='completed' WHERE id=?", (group_id,))
        conn.commit()
        result["cycle_completed"] = True
    else:
        result["next_round"] = _open_round(conn, group_id, r["number"] + 1, now)
    return result


# ---------------------------------------------------------------- reminders & defaulters

def process_deadlines(conn, now=None) -> list[dict]:
    """Run every minute by the bot. Sends half-time reminders and flags defaulters."""
    now = now or utcnow()
    events = []
    for r in conn.execute("SELECT * FROM rounds WHERE status='open'").fetchall():
        g = get_group(conn, r["group_id"])
        due = _dt(r["due_at"])
        period = FREQUENCIES[g["frequency"]]
        unpaid = [m["user_id"] for m in members(conn, g["id"]) if m["user_id"] not in paid_user_ids(conn, r["id"])]

        if not r["reminder_sent"] and now >= due - period / 2 and now < due and unpaid:
            conn.execute("UPDATE rounds SET reminder_sent=1 WHERE id=?", (r["id"],))
            events.append({"type": "reminder", "group_id": g["id"], "round_number": r["number"],
                           "unpaid": unpaid, "due_at": r["due_at"], "amount": g["amount"]})

        if not r["defaults_processed"] and now > due:
            conn.execute("UPDATE rounds SET defaults_processed=1 WHERE id=?", (r["id"],))
            for uid in unpaid:
                conn.execute(
                    "INSERT INTO defaults_log (group_id, round_id, user_id, fee, flagged_at) VALUES (?,?,?,?,?)",
                    (g["id"], r["id"], uid, g["late_fee"], _ts(now)),
                )
                conn.execute(
                    "UPDATE members SET outstanding_fees=outstanding_fees+? WHERE group_id=? AND user_id=?",
                    (g["late_fee"], g["id"], uid),
                )
                conn.execute("UPDATE users SET defaults=defaults+1, streak=0 WHERE id=?", (uid,))
                _adjust_trust(conn, uid, TRUST_DEFAULT)
            swap = None
            if unpaid and r["recipient_id"] in unpaid:  # defaulter can't collect: pass turn to next in line
                nxt = conn.execute(
                    "SELECT user_id, position FROM members WHERE group_id=? AND has_collected=0 AND user_id!=? "
                    "ORDER BY position",
                    (g["id"], r["recipient_id"]),
                ).fetchall()
                nxt = next((n for n in nxt if n["user_id"] not in unpaid), None)
                if nxt:
                    old = conn.execute(
                        "SELECT position FROM members WHERE group_id=? AND user_id=?", (g["id"], r["recipient_id"])
                    ).fetchone()["position"]
                    conn.execute("UPDATE members SET position=? WHERE group_id=? AND user_id=?",
                                 (nxt["position"], g["id"], r["recipient_id"]))
                    conn.execute("UPDATE members SET position=? WHERE group_id=? AND user_id=?",
                                 (old, g["id"], nxt["user_id"]))
                    conn.execute("UPDATE rounds SET recipient_id=? WHERE id=?", (nxt["user_id"], r["id"]))
                    swap = {"from": r["recipient_id"], "to": nxt["user_id"]}
            if unpaid:
                events.append({"type": "defaulters", "group_id": g["id"], "round_number": r["number"],
                               "unpaid": unpaid, "late_fee": g["late_fee"], "swap": swap})
    conn.commit()
    return events


def force_deadline(conn, group_id, now=None):
    """Demo helper: pretend the current round's deadline has just passed."""
    now = now or utcnow()
    r = open_round(conn, group_id)
    if not r:
        raise AjoError("There's no open round.")
    conn.execute("UPDATE rounds SET due_at=?, reminder_sent=1 WHERE id=?", (_ts(now - timedelta(seconds=1)), r["id"]))
    conn.commit()


# ---------------------------------------------------------------- read-only views

def status(conn, group_id) -> dict:
    g = get_group(conn, group_id)
    if not g:
        raise AjoError("This group has no Ajo yet. The admin should run /setup.")
    ms = members(conn, group_id)
    r = open_round(conn, group_id)
    paid = paid_user_ids(conn, r["id"]) if r else set()
    top_bid = None
    if r and g["payout_mode"] == "bidding":
        top_bid = conn.execute(
            "SELECT user_id, amount FROM bids WHERE round_id=? ORDER BY amount DESC LIMIT 1", (r["id"],)
        ).fetchone()
    return {"group": g, "members": ms, "round": r, "paid": paid, "top_bid": top_bid,
            "pot_so_far": len(paid) * g["amount"]}


def user_groups(conn, user_id):
    return conn.execute(
        "SELECT g.* FROM groups g JOIN members m ON m.group_id=g.id WHERE m.user_id=? ORDER BY g.created_at DESC",
        (user_id,),
    ).fetchall()


def user_history(conn, user_id):
    return conn.execute(
        "SELECT c.*, g.title, r.number FROM contributions c JOIN groups g ON g.id=c.group_id "
        "JOIN rounds r ON r.id=c.round_id WHERE c.user_id=? AND c.status='success' ORDER BY c.paid_at",
        (user_id,),
    ).fetchall()


def leaderboard(conn, group_id=None, limit=10):
    if group_id:
        return conn.execute(
            "SELECT u.* FROM users u JOIN members m ON m.user_id=u.id WHERE m.group_id=? "
            "ORDER BY u.streak DESC, u.trust_score DESC LIMIT ?",
            (group_id, limit),
        ).fetchall()
    return conn.execute(
        "SELECT * FROM users WHERE kyc_done=1 ORDER BY best_streak DESC, trust_score DESC LIMIT ?", (limit,)
    ).fetchall()
