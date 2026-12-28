"""Payments. Two modes, picked by PAYMENT_MODE in .env:

* paystack: real Paystack TEST mode (sk_test_... key). Members get a checkout
  link and pay with Paystack's test cards. No real money moves.
* mock: no internet or keys needed. The bot shows a "Simulate payment" button.
  Handy as a backup if the network fails during the presentation.

Payouts are always simulated and written to the ledger. Real Paystack
Transfers need a registered business and each member's bank account, which is
out of scope for a class demo.
"""
import os
import secrets

import httpx

PAYSTACK_BASE = "https://api.paystack.co"


def mode() -> str:
    m = os.getenv("PAYMENT_MODE", "").lower()
    if m in ("paystack", "mock"):
        return m
    return "paystack" if os.getenv("PAYSTACK_SECRET_KEY") else "mock"


def new_reference(group_id: int, user_id: int) -> str:
    return f"AJO-{abs(group_id) % 100000}-{user_id % 100000}-{secrets.token_hex(4)}"


def _headers():
    key = os.getenv("PAYSTACK_SECRET_KEY", "")
    if not key.startswith("sk_test_"):
        raise RuntimeError("Use a Paystack TEST secret key (it starts with sk_test_).")
    return {"Authorization": f"Bearer {key}"}


async def create_checkout(reference: str, amount_naira: int, user_id: int, description: str) -> str | None:
    """Returns a Paystack checkout URL, or None in mock mode."""
    if mode() == "mock":
        return None
    async with httpx.AsyncClient(timeout=20) as client:
        res = await client.post(
            f"{PAYSTACK_BASE}/transaction/initialize",
            headers=_headers(),
            json={
                # Paystack requires an email; members don't give one, so we make a placeholder.
                "email": f"member{user_id}@ajo-demo.example",
                "amount": amount_naira * 100,  # Paystack counts in kobo
                "reference": reference,
                "currency": "NGN",
                "metadata": {"purpose": description},
            },
        )
    data = res.json()
    if not data.get("status"):
        raise RuntimeError(data.get("message", "Paystack error"))
    return data["data"]["authorization_url"]


async def verify(reference: str) -> bool:
    """True if Paystack says this payment succeeded. Mock mode always says yes."""
    if mode() == "mock":
        return True
    async with httpx.AsyncClient(timeout=20) as client:
        res = await client.get(f"{PAYSTACK_BASE}/transaction/verify/{reference}", headers=_headers())
    data = res.json()
    return bool(data.get("status")) and data.get("data", {}).get("status") == "success"


def simulate_transfer(user_id: int, amount_naira: int) -> str:
    """Sandbox payout: returns a transfer reference that is stored in the ledger."""
    return f"PAYOUT-{user_id % 100000}-{secrets.token_hex(4).upper()}"
