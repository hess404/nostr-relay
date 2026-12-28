"""LocalPleb's isolated NIP-17 delivery service. No marketplace or wallet access."""

import asyncio
import base64
import json
import logging
import re
import secrets
import sqlite3
import time
from http import HTTPStatus
from pathlib import Path

from nostr_sdk import Event
from websockets.exceptions import ConnectionClosed
from websockets.legacy.server import serve


URL = "wss://nostr.read-books.org/inbox"
KEY = re.compile("[0-9a-f]{64}")
DAY = 86400
RETENTION = 30 * DAY
FRAME = 131072
INFO = {
    "name": "LocalPleb Inbox",
    "description": "Signed inbox lists. Recipient AUTH for gift wraps. Up to 30 days from receipt.",
    "supported_nips": [1, 11, 13, 17, 40, 42, 59],
    "limitation": {"max_message_length": FRAME, "max_subscriptions": 8, "max_limit": 600},
    "retention": [{"kinds": [1059], "time": RETENTION}],
}


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def require(ok, reason="invalid: malformed request"):
    if not ok:
        raise ValueError(reason)


def verified(event):
    require(isinstance(event, dict) and set(event) ==
            {"id", "pubkey", "kind", "created_at", "tags", "content", "sig"})
    require(type(event["kind"]) is int and type(event["created_at"]) is int)
    require(KEY.fullmatch(event["id"]) and KEY.fullmatch(event["pubkey"]))
    tags = event["tags"]
    require(isinstance(tags, list) and len(tags) <= 16 and
            all(isinstance(t, list) and 1 <= len(t) <= 4 and
                all(isinstance(s, str) and len(s) <= 1024 for s in t) for t in tags))
    require(isinstance(event["content"], str) and len(event["content"]) <= 90000)
    text = encode(event)
    try:
        valid = Event.from_json(text).verify()
    except Exception:
        valid = False
    require(valid, "invalid: bad event or signature")
    return text


def check_auth(event, challenge, now):
    verified(event)
    require(challenge and event["kind"] == 22242 and not event["content"] and
            abs(now - event["created_at"]) <= 120 and
            sorted(event["tags"]) == [["challenge", challenge], ["relay", URL]],
            "invalid: wrong authentication scope")
    return event["pubkey"]


def destination(event, now):
    tags = event["tags"]
    require(0 < event["created_at"] <= now + 300)
    if event["kind"] == 10050:
        require(not event["content"] and len(tags) <= 10 and all(
            len(t) == 2 and t[0] == "relay" and re.fullmatch(r"wss://[^\s?#]+", t[1]) for t in tags))
        return event["pubkey"], None
    require(event["kind"] == 1059, "restricted: only gift wraps and inbox lists")
    require(event["created_at"] >= now - 3 * DAY, "invalid: stale gift wrap")
    fields = {t[0]: t for t in tags}
    require(len(fields) == len(tags) and fields.keys() <= {"p", "expiration", "nonce"})
    p = fields.get("p", [])
    require(2 <= len(p) <= 3 and KEY.fullmatch(p[1]))
    payload = base64.b64decode(event["content"], validate=True)
    require(len(payload) >= 99 and payload[0] == 2, "invalid: expected NIP-44 v2 ciphertext")
    expires = now + RETENTION
    if "expiration" in fields:
        tag = fields["expiration"]
        require(len(tag) == 2 and re.fullmatch("[0-9]{1,12}", tag[1]))
        expires = min(expires, int(tag[1]))
    require(expires > now, "invalid: expired")
    return p[1], expires


class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.executescript("""
            PRAGMA secure_delete=ON;
            PRAGMA max_page_count=1048576;
            CREATE TABLE IF NOT EXISTS inbox(
                id TEXT PRIMARY KEY, kind INTEGER, owner TEXT, created INTEGER,
                expires INTEGER, event TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS delivery ON inbox(kind,owner,created DESC,id);
            CREATE INDEX IF NOT EXISTS expiry ON inbox(expires) WHERE expires IS NOT NULL;
        """)

    def expire(self, now):
        with self.db:
            self.db.execute("DELETE FROM inbox WHERE expires <= ?", (now,))

    def save(self, event, now, budget):
        text = verified(event)
        owner, expires = destination(event, now)
        kind, created, eid = event["kind"], event["created_at"], event["id"]
        with self.db:
            if self.db.execute("SELECT 1 FROM inbox WHERE id=?", (eid,)).fetchone():
                return None
            budget.accept(event)
            if kind == 10050:
                previous = self.db.execute(
                    "SELECT created,id FROM inbox WHERE kind=10050 AND owner=?", (owner,)).fetchone()
                if previous:
                    require((-created, eid) < (-previous[0], previous[1]), "invalid: superseded list")
                    self.db.execute("DELETE FROM inbox WHERE id=?", (previous[1],))
            self.db.execute("INSERT INTO inbox VALUES(?,?,?,?,?,?)",
                            (eid, kind, owner, created, expires, text))
        return kind, owner, created, expires, text

    def history(self, query, now):
        kind, owner, since, until, limit = query
        rows = self.db.execute("""
            SELECT id FROM inbox WHERE kind=? AND owner=? AND created BETWEEN ? AND ?
            AND (expires IS NULL OR expires>?) ORDER BY created DESC,id LIMIT ?
        """, (kind, owner, since, until, now, limit)).fetchall()
        # Bound per-connection memory even for a full page of maximum-size wraps.
        for (eid,) in rows:
            row = self.db.execute("SELECT expires,event FROM inbox WHERE id=?", (eid,)).fetchone()
            if row:
                yield row


class Budget:
    # Gift wraps have one-time authors. Limit aggregate writes, not sender identities.
    def __init__(self):
        self.tokens = 60
        self.last = time.monotonic()

    def accept(self, event):
        now = time.monotonic()
        self.tokens = min(60, self.tokens + (now - self.last) * 10)
        self.last = now
        require(self.tokens >= 1, "rate-limited: slow down")
        bits = 12 if self.tokens < 10 else 8 if self.tokens < 20 else 4 if self.tokens < 30 else 0
        if bits and event["kind"] == 1059:
            nonce = next((t for t in event["tags"] if t[0] == "nonce"), [])
            require(len(nonce) == 3 and re.fullmatch("[0-9]{1,20}", nonce[1]) and
                    re.fullmatch("[0-9]{1,3}", nonce[2]) and
                    bits <= int(nonce[2]) <= 256 - int(event["id"], 16).bit_length(),
                    f"pow: difficulty {bits}")
        self.tokens -= 1


def subscription(f, authenticated):
    require(isinstance(f, dict) and f.get("kinds") in ([1059], [10050]))
    kind = f["kinds"][0]
    field = "#p" if kind == 1059 else "authors"
    require(set(f) <= {"kinds", field, "limit", "since", "until"})
    owners = f.get(field)
    require(isinstance(owners, list) and len(owners) == 1 and KEY.fullmatch(owners[0]))
    since, until, limit = f.get("since", 0), f.get("until", 2**63 - 1), f.get("limit", 600)
    require(all(type(n) is int and 0 <= n < 2**63 for n in (since, until, limit)))
    if kind == 1059:
        require(authenticated == owners[0], "auth-required: authenticate as recipient")
    return kind, owners[0], since, until, min(limit, 600)


class Session:
    def __init__(self, store, budget, clients):
        self.store, self.budget, self.clients = store, budget, clients
        self.owner = self.challenge = None
        self.subs = {}
        self.queue = asyncio.Queue(32)

    def notify(self, saved):
        kind, owner, created, expires, text = saved
        for sid, query in self.subs.items():
            if query[:2] == (kind, owner) and query[2] <= created <= query[3]:
                self.queue.put_nowait((sid, query, expires, text))

    async def live(self, ws):
        while True:
            sid, query, expires, text = await self.queue.get()
            if self.subs.get(sid) is query and (expires is None or expires > time.time()):
                await ws.send(f'["EVENT",{encode(sid)},{text}]')

    async def receive(self, ws, msg):
        require(isinstance(msg, list) and len(msg) >= 2)
        command, arg = msg[:2]
        now = int(time.time())
        if command in ("EVENT", "AUTH"):
            require(len(msg) == 2 and isinstance(arg, dict))
            eid = arg.get("id")
            require(isinstance(eid, str) and KEY.fullmatch(eid))
            try:
                if command == "AUTH":
                    require(not self.owner and self.challenge, "invalid: no active challenge")
                    self.owner = check_auth(arg, self.challenge, now)
                    self.challenge = None
                else:
                    saved = self.store.save(arg, now, self.budget)
                    if saved:
                        for peer, socket in list(self.clients.items()):
                            try:
                                peer.notify(saved)
                            except asyncio.QueueFull:
                                self.clients.pop(peer, None)
                                asyncio.create_task(socket.close(1013))
                await ws.send(encode(["OK", eid, True, ""]))
            except ValueError as exc:
                await ws.send(encode(["OK", eid, False, str(exc)[:100]]))
            except (TypeError, sqlite3.Error):
                await ws.send(encode(["OK", eid, False, "error: event not stored"]))
            return
        require(isinstance(arg, str) and 1 <= len(arg) <= 64)
        self.subs.pop(arg, None)
        if command == "CLOSE":
            return
        try:
            require(command == "REQ" and len(msg) == 3 and len(self.subs) < 8)
            query = subscription(msg[2], self.owner)
        except (ValueError, TypeError) as exc:
            if str(exc).startswith("auth-required:") and not self.owner:
                self.challenge = self.challenge or secrets.token_hex(32)
                await ws.send(encode(["AUTH", self.challenge]))
            await ws.send(encode(["CLOSED", arg, str(exc)[:100]]))
            return
        # Snapshot IDs before yielding, so concurrent inserts arrive only on the live stream.
        self.subs[arg] = query
        for expires, text in self.store.history(query, now):
            if expires is None or expires > time.time():
                await ws.send(f'["EVENT",{encode(arg)},{text}]')
        await ws.send(encode(["EOSE", arg]))


async def handshake(path, headers):
    if path != "/inbox":
        return HTTPStatus.NOT_FOUND, [], b""
    if headers.get_all("Upgrade"):
        return None
    return HTTPStatus.OK, [("Content-Type", "application/nostr+json"),
                           ("Access-Control-Allow-Origin", "*")], encode(INFO).encode()


async def main():
    directory = Path.home() / ".local/share/localpleb-inbox"
    directory.mkdir(mode=0o700, exist_ok=True)
    store = Store(directory / "delivery.sqlite3")
    budget, clients = Budget(), {}

    async def handler(ws):
        if len(clients) >= 96:
            return await ws.close(1013)
        session = Session(store, budget, clients)
        clients[session] = ws
        writer = asyncio.create_task(session.live(ws))
        try:
            async for raw in ws:
                try:
                    require(isinstance(raw, str))
                    await session.receive(ws, json.loads(raw))
                except (ValueError, TypeError, RecursionError, UnicodeError):
                    await ws.send('["NOTICE","invalid: malformed request"]')
                await asyncio.sleep(0.02)
        except ConnectionClosed:
            pass
        finally:
            clients.pop(session, None)
            writer.cancel()
            await asyncio.gather(writer, return_exceptions=True)

    async with serve(handler, "127.0.0.1", 7790, process_request=handshake, max_size=FRAME,
                     compression=None, max_queue=4, close_timeout=3):
        while True:
            store.expire(int(time.time()))
            await asyncio.sleep(60)


if __name__ == "__main__":
    logging.getLogger("websockets").setLevel(logging.CRITICAL)
    asyncio.run(main())
