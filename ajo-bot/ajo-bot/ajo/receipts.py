"""PDF statement of a member's Ajo payments (stretch goal)."""
from fpdf import FPDF

from . import logic


def member_statement(conn, user_id: int) -> bytes:
    u = logic.get_user(conn, user_id)
    history = logic.user_history(conn, user_id)
    payouts = conn.execute(
        "SELECT r.*, g.title FROM rounds r JOIN groups g ON g.id=r.group_id "
        "WHERE r.recipient_id=? AND r.status='paid_out' ORDER BY r.paid_out_at",
        (user_id,),
    ).fetchall()

    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 18)
    pdf.cell(0, 12, "Ajo Savings Statement", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 10)
    pdf.cell(0, 6, "SANDBOX DEMO - no real money was moved", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)
    pdf.set_font("Helvetica", "", 11)
    for label, value in [
        ("Name", u["full_name"]),
        ("Phone", u["phone"]),
        ("BVN", u["bvn_masked"]),
        ("Trust score", f"{u['trust_score']}/100"),
        ("On-time / late / missed", f"{u['on_time']} / {u['late']} / {u['defaults']}"),
    ]:
        pdf.cell(50, 7, label)
        pdf.cell(0, 7, str(value), new_x="LMARGIN", new_y="NEXT")

    def table(title, headers, widths, rows):
        pdf.ln(6)
        pdf.set_font("Helvetica", "B", 13)
        pdf.cell(0, 9, title, new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Helvetica", "B", 10)
        for h, w in zip(headers, widths):
            pdf.cell(w, 8, h, border=1)
        pdf.ln()
        pdf.set_font("Helvetica", "", 10)
        if not rows:
            pdf.cell(sum(widths), 8, "None yet", border=1, new_x="LMARGIN", new_y="NEXT")
        for row in rows:
            for v, w in zip(row, widths):
                pdf.cell(w, 8, str(v)[:40], border=1)
            pdf.ln()

    table(
        "Contributions",
        ["Date", "Group", "Round", "Amount (NGN)", "On time", "Reference"],
        [26, 40, 16, 28, 18, 62],
        [
            (c["paid_at"][:10], c["title"], c["number"], f"{c['amount'] + c['late_fee']:,}",
             "Yes" if c["on_time"] else "Late", c["reference"])
            for c in history
        ],
    )
    table(
        "Payouts received",
        ["Date", "Group", "Round", "Amount (NGN)", "Reference"],
        [26, 50, 16, 34, 64],
        [(p["paid_out_at"][:10], p["title"], p["number"], f"{p['payout_amount']:,}", p["payout_reference"])
         for p in payouts],
    )
    return bytes(pdf.output())
