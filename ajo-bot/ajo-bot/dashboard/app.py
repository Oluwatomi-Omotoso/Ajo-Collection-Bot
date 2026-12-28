"""Admin dashboard. Run with `python -m dashboard.app`, then open http://localhost:5000"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from dotenv import load_dotenv  # noqa: E402
from flask import Flask, render_template  # noqa: E402

load_dotenv()
from ajo import db  # noqa: E402

app = Flask(__name__)


def q(conn, sql, *args):
    return conn.execute(sql, args).fetchall()


@app.template_filter("naira")
def naira(n):
    return f"₦{(n or 0):,}"


@app.route("/")
def index():
    conn = db.connect()
    stats = {
        "groups": q(conn, "SELECT COUNT(*) n FROM groups WHERE status='active'")[0]["n"],
        "members": q(conn, "SELECT COUNT(*) n FROM users WHERE kyc_done=1")[0]["n"],
        "contributed": q(conn, "SELECT COALESCE(SUM(amount+late_fee),0) n FROM contributions "
                               "WHERE status='success'")[0]["n"],
        "paid_out": q(conn, "SELECT COALESCE(SUM(payout_amount),0) n FROM rounds WHERE status='paid_out'")[0]["n"],
    }
    total = q(conn, "SELECT COUNT(*) n FROM contributions WHERE status='success'")[0]["n"]
    defaults = q(conn, "SELECT COUNT(*) n FROM defaults_log")[0]["n"]
    on_time = q(conn, "SELECT COUNT(*) n FROM contributions WHERE status='success' AND on_time=1")[0]["n"]
    stats["default_rate"] = round(100 * defaults / (total + defaults), 1) if total + defaults else 0
    stats["on_time_rate"] = round(100 * on_time / total, 1) if total else 0

    groups = q(conn, """
        SELECT g.*, (SELECT COUNT(*) FROM members m WHERE m.group_id=g.id) AS joined,
               (SELECT COALESCE(SUM(amount+late_fee),0) FROM contributions c
                 WHERE c.group_id=g.id AND c.status='success') AS collected,
               (SELECT COUNT(*) FROM defaults_log d WHERE d.group_id=g.id) AS defaults
        FROM groups g ORDER BY g.created_at DESC""")
    payouts = q(conn, """
        SELECT r.*, g.title, u.full_name FROM rounds r JOIN groups g ON g.id=r.group_id
        LEFT JOIN users u ON u.id=r.recipient_id WHERE r.status='paid_out'
        ORDER BY r.paid_out_at DESC LIMIT 20""")
    defaulters = q(conn, """
        SELECT d.*, g.title, u.full_name, r.number,
               EXISTS(SELECT 1 FROM contributions c WHERE c.round_id=d.round_id AND c.user_id=d.user_id
                      AND c.status='success') AS settled
        FROM defaults_log d JOIN groups g ON g.id=d.group_id JOIN users u ON u.id=d.user_id
        JOIN rounds r ON r.id=d.round_id ORDER BY d.flagged_at DESC LIMIT 20""")
    users = q(conn, "SELECT * FROM users WHERE kyc_done=1 ORDER BY trust_score DESC, on_time DESC LIMIT 20")
    return render_template("index.html", stats=stats, groups=groups, payouts=payouts,
                           defaulters=defaulters, users=users)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("DASHBOARD_PORT", "5000")), debug=False)
