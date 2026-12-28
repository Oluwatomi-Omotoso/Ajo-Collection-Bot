"""Run a full 5-member Ajo cycle without Telegram, and print what happens.

    python simulate_cycle.py            # writes to ajo.db so the dashboard has data
    python simulate_cycle.py --db x.db  # use another database file

Useful to fill the dashboard before the presentation, or as a backup demo.
"""
import argparse
import random
from datetime import timedelta

from ajo import db, logic, payments

MEMBERS = [(9000001, "Ada Okafor"), (9000002, "Bayo Adeyemi"), (9000003, "Chidi Eze"),
           (9000004, "Dami Bello"), (9000005, "Efe Ojo")]
GROUP_ID = -9000001


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=None)
    args = ap.parse_args()
    conn = db.connect(args.db)
    name = dict(MEMBERS)
    t = logic.utcnow() - timedelta(weeks=6)

    print("== Setting up 'Unilag Hostel Ajo': ₦5,000 weekly, 5 members, random order ==")
    for uid, full in MEMBERS:
        logic.upsert_user(conn, uid, full.split()[0].lower())
        logic.save_kyc(conn, uid, full, "08031234567", logic.validate_bvn("22212345678"), "2580")
    logic.setup_group(conn, GROUP_ID, "Unilag Hostel Ajo (simulated)", MEMBERS[0][0], 5000, "weekly", 5, "random")
    for uid, _ in MEMBERS:
        logic.join_group(conn, GROUP_ID, uid)
    random.seed(7)
    logic.start_cycle(conn, GROUP_ID, t)
    print("Payout order:", ", ".join(name[m["user_id"]] for m in logic.members(conn, GROUP_ID)))

    # Whoever is due to collect in round 2 misses that round's deadline
    defaulter = logic.members(conn, GROUP_ID)[1]["user_id"]
    for rnd in range(1, 6):
        r = logic.open_round(conn, GROUP_ID)
        for uid, _ in MEMBERS:
            if rnd == 2 and uid == defaulter:
                continue
            ref = payments.new_reference(GROUP_ID, uid)
            logic.create_pending_contribution(conn, GROUP_ID, uid, ref)
            logic.confirm_contribution(conn, ref, t + timedelta(days=2))
        if rnd == 2:
            for ev in logic.process_deadlines(conn, t + timedelta(days=8)):
                if ev["type"] == "defaulters":
                    print(f"Round 2: 🚨 {name[defaulter]} missed the deadline, late fee ₦{ev['late_fee']:,}")
                    if ev["swap"]:
                        print(f"         turn passes from {name[ev['swap']['from']]} to {name[ev['swap']['to']]}")
            ref = payments.new_reference(GROUP_ID, defaulter)
            logic.create_pending_contribution(conn, GROUP_ID, defaulter, ref)
            logic.confirm_contribution(conn, ref, t + timedelta(days=9))
            t += timedelta(days=2)
        out = logic.complete_round_if_ready(conn, GROUP_ID, payments.simulate_transfer, t + timedelta(days=3))
        print(f"Round {r['number']}: everyone paid → {name[out['recipient_id']]} receives ₦{out['payout']:,}")
        t += timedelta(weeks=1)

    print("\n== Final trust scores ==")
    for uid, full in MEMBERS:
        print(f"  {full:15} {logic.get_user(conn, uid)['trust_score']}")
    print("\nCycle status:", logic.get_group(conn, GROUP_ID)["status"])


if __name__ == "__main__":
    main()
