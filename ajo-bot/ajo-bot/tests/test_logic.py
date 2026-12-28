from datetime import timedelta

import pytest

from ajo import db, logic
from ajo.logic import AjoError

GID = -1001
NAMES = ["Ada Okafor", "Bayo Adeyemi", "Chidi Eze", "Dami Bello", "Efe Ojo"]


def transfer(uid, amount):
    return f"PAYOUT-{uid}"


@pytest.fixture
def conn(tmp_path):
    c = db.connect(str(tmp_path / "t.db"))
    for i, name in enumerate(NAMES, 1):
        logic.upsert_user(c, i, name.split()[0].lower())
        logic.save_kyc(c, i, name, "08031234567", logic.validate_bvn("22212345678"), "2580")
    return c


def pay(c, uid, now):
    ref = f"ref-{uid}-{logic.open_round(c, GID)['id']}"
    logic.create_pending_contribution(c, GID, uid, ref)
    return logic.confirm_contribution(c, ref, now)


def test_validation():
    assert logic.validate_phone("+2348031234567") == "08031234567"
    with pytest.raises(AjoError):
        logic.validate_phone("12345")
    with pytest.raises(AjoError):
        logic.validate_bvn("12345678901")
    with pytest.raises(AjoError):
        logic.validate_pin("1111")
    assert logic.validate_bvn("22212345678") == "222*****678"


def test_pin(conn):
    assert logic.check_pin(conn, 1, "2580")
    assert not logic.check_pin(conn, 1, "0000")


def test_full_cycle_with_defaulter(conn):
    now = logic.utcnow()
    logic.setup_group(conn, GID, "Test Ajo", 1, 1000, "weekly", 5, "fixed", 200)
    for uid in range(1, 6):
        logic.join_group(conn, GID, uid)
    with pytest.raises(AjoError):
        logic.join_group(conn, GID, 1)
    r = logic.start_cycle(conn, GID, now)
    assert r["recipient_id"] == 1

    # Round 1: everyone pays on time
    for uid in range(1, 6):
        pay(conn, uid, now)
    out = logic.complete_round_if_ready(conn, GID, transfer, now)
    assert out["recipient_id"] == 1 and out["payout"] == 5000

    # Round 2: Bayo (2) is the recipient but misses the deadline
    for uid in (1, 3, 4, 5):
        pay(conn, uid, now)
    assert logic.complete_round_if_ready(conn, GID, transfer, now) is None
    events = logic.process_deadlines(conn, now + timedelta(days=8))
    ev = [e for e in events if e["type"] == "defaulters"][0]
    assert ev["unpaid"] == [2]
    assert ev["swap"] == {"from": 2, "to": 3}  # Bayo loses his turn to Chidi
    assert logic.get_user(conn, 2)["trust_score"] == 50 + 5 - 15

    due = logic.amount_due(conn, GID, 2)
    assert due["total"] == 1200  # contribution + late fee
    late = pay(conn, 2, now + timedelta(days=9))
    assert late["on_time"] is False
    out = logic.complete_round_if_ready(conn, GID, transfer, now + timedelta(days=9))
    assert out["recipient_id"] == 3
    assert out["payout"] == 5200  # late fee goes into the pot

    # Rounds 3-5
    t = now + timedelta(days=10)
    recipients = []
    for _ in range(3):
        for uid in range(1, 6):
            pay(conn, uid, t)
        out = logic.complete_round_if_ready(conn, GID, transfer, t)
        recipients.append(out["recipient_id"])
    assert sorted(recipients) == [2, 4, 5]
    assert out["cycle_completed"]
    assert logic.get_group(conn, GID)["status"] == "completed"
    assert logic.get_user(conn, 1)["trust_score"] == 75


def test_bidding(conn):
    now = logic.utcnow()
    logic.setup_group(conn, GID, "Bid Ajo", 1, 1000, "demo", 3, "bidding")
    for uid in (1, 2, 3):
        logic.join_group(conn, GID, uid)
    logic.start_cycle(conn, GID, now)
    logic.place_bid(conn, GID, 2, 300)
    logic.place_bid(conn, GID, 3, 600)
    for uid in (1, 2, 3):
        pay(conn, uid, now)
    out = logic.complete_round_if_ready(conn, GID, transfer, now)
    assert out["recipient_id"] == 3 and out["payout"] == 2400
    ms = {m["user_id"]: m for m in logic.members(conn, GID)}
    assert ms[1]["bonus_earned"] == 300 and ms[2]["bonus_earned"] == 300


def test_min_trust(conn):
    logic.setup_group(conn, GID, "Strict", 1, 1000, "weekly", 3, "fixed")
    logic.set_min_trust(conn, GID, 60)
    with pytest.raises(AjoError):
        logic.join_group(conn, GID, 1)
