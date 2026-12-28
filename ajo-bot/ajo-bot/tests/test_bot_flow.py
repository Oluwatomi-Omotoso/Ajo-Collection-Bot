"""Drives the real Telegram handlers offline with a fake Telegram server.

5 members verify, join, pay; one misses a deadline; the cycle finishes.
"""
import asyncio
import json
import os

os.environ["PAYMENT_MODE"] = "mock"

from telegram import Update  # noqa: E402
from telegram.request import BaseRequest  # noqa: E402

from ajo import bot, db, logic  # noqa: E402

GID = -100555
BOT = {"id": 42, "is_bot": True, "first_name": "AjoBot", "username": "ajo_test_bot",
       "can_join_groups": True, "can_read_all_group_messages": False, "supports_inline_queries": False}


class FakeTelegram(BaseRequest):
    def __init__(self):
        self.sent = []  # (chat_id, text)
        self.msg_id = 1000

    async def initialize(self):
        pass

    async def shutdown(self):
        pass

    @property
    def read_timeout(self):
        return 5

    async def do_request(self, url, method, request_data=None, **kw):
        endpoint = url.rsplit("/", 1)[-1]
        params = request_data.json_parameters if request_data else {}
        result = True
        if endpoint == "getMe":
            result = BOT
        elif endpoint in ("sendMessage", "editMessageText", "sendDocument"):
            self.msg_id += 1
            chat_id = int(params.get("chat_id", 0))
            self.sent.append((chat_id, params.get("text") or params.get("caption") or endpoint))
            result = {"message_id": self.msg_id, "date": 0, "chat": {"id": chat_id, "type": "private"},
                      "text": params.get("text", "")}
        elif endpoint == "getChatMember":
            result = {"status": "creator", "is_anonymous": False,
                      "user": {"id": int(params["user_id"]), "is_bot": False, "first_name": "x"}}
        return 200, json.dumps({"ok": True, "result": result}).encode()


class Sim:
    def __init__(self, app, fake):
        self.app, self.fake, self.uid = app, fake, 0

    async def send(self, user_id, text, chat_id=None, contact=None):
        self.uid += 1
        chat = ({"id": GID, "type": "supergroup", "title": "Demo Ajo"} if chat_id == GID
                else {"id": user_id, "type": "private", "first_name": f"u{user_id}"})
        msg = {"message_id": self.uid, "date": 0, "chat": chat,
               "from": {"id": user_id, "is_bot": False, "first_name": f"u{user_id}", "username": f"u{user_id}"}}
        if contact:
            msg["contact"] = {"phone_number": contact, "first_name": "x", "user_id": user_id}
        else:
            msg["text"] = text
            if text.startswith("/"):
                msg["entities"] = [{"type": "bot_command", "offset": 0, "length": len(text.split()[0])}]
        await self.app.process_update(Update.de_json({"update_id": self.uid, "message": msg}, self.app.bot))

    async def press(self, user_id, data):
        self.uid += 1
        upd = {"update_id": self.uid, "callback_query": {
            "id": str(self.uid), "chat_instance": "c", "data": data,
            "from": {"id": user_id, "is_bot": False, "first_name": f"u{user_id}"},
            "message": {"message_id": 1, "date": 0, "chat": {"id": user_id, "type": "private"}, "text": "x"}}}
        await self.app.process_update(Update.de_json(upd, self.app.bot))

    def last(self, chat_id):
        return [t for c, t in self.fake.sent if c == chat_id][-1]

    def last_ref(self):
        return next(r["reference"] for r in bot.conn.execute(
            "SELECT reference FROM contributions ORDER BY id DESC LIMIT 1"))


async def scenario(tmp_path):
    bot.conn = db.connect(str(tmp_path / "bot.db"))
    fake = FakeTelegram()
    app = bot.build_app("123:TEST", request=fake)
    await app.initialize()
    s = Sim(app, fake)
    users = [1, 2, 3, 4, 5]
    names = ["Ada Okafor", "Bayo Adeyemi", "Chidi Eze", "Dami Bello", "Efe Ojo"]

    await s.send(1, "/setup 1000 demo 5 fixed 200", GID)
    assert "Ajo created" in s.last(GID)

    for uid, name in zip(users, names):
        await s.send(uid, "/join", GID)
        assert "verify" in s.last(GID).lower()
        await s.send(uid, f"/start join_{GID}")
        await s.send(uid, name)
        if uid == 1:
            await s.send(uid, "", contact="+2348031234567")
        else:
            await s.send(uid, "08031234567")
        await s.send(uid, "22212345678")
        await s.send(uid, "2580")
        await s.send(uid, "2580")
    assert "full" in s.last(GID)
    await s.send(1, "/startajo", GID)
    assert "Round 1" in s.last(GID)

    async def pay(uid, pin="2580"):
        await s.send(uid, f"/start pay_{GID}")
        await s.send(uid, pin)
        await s.press(uid, f"verify:{s.last_ref()}")

    for uid in users:
        await pay(uid)
    assert any("receives" in t and "5,000" in t for c, t in fake.sent if c == GID)

    # Round 2: Bayo (recipient) misses the deadline
    await s.send(2, f"/start pay_{GID}")
    await s.send(2, "9999")
    assert "Wrong PIN" in s.last(2)
    await s.send(2, "/cancel")
    for uid in (1, 3, 4, 5):
        await pay(uid)
    await s.send(1, "/status", GID)
    assert "4,000" in s.last(GID)
    await s.send(1, "/forcedue", GID)
    assert "deadline missed" in s.last(GID) or any("deadline missed" in t for c, t in fake.sent[-4:])
    await pay(2)
    assert any("receives <b>₦5,200" in t for c, t in fake.sent if c == GID)

    for _ in range(3):
        for uid in users:
            await pay(uid)
    assert any("cycle complete" in t for c, t in fake.sent if c == GID)

    await s.send(2, "/trust")
    assert "55/100" in s.last(2)
    await s.send(2, "/receipt")
    await s.send(2, "/leaderboard")
    await s.send(1, "/members", GID)
    await app.shutdown()
    return fake


def test_full_flow(tmp_path):
    fake = asyncio.run(scenario(tmp_path))
    assert logic.get_group(bot.conn, GID)["status"] == "completed"
    u2 = logic.get_user(bot.conn, 2)
    assert u2["defaults"] == 1 and u2["late"] == 1
    assert len(fake.sent) > 50
