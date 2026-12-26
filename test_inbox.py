"""Policy and storage checks. No socket or relay process is opened."""

import base64
import json
import time
import unittest
from unittest.mock import patch

import inbox


OWNER = "a" * 64
OTHER = "b" * 64
NOW = 1800000000


def wrap(*extra):
    return dict(id="1" * 64, pubkey=OTHER, kind=1059, tags=[["p", OWNER], *extra],
                created_at=NOW - 2 * inbox.DAY, content=base64.b64encode(b"\x02" * 128).decode(),
                sig="0" * 128)


class InboxTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.store = inbox.Store(":memory:")
        self.addCleanup(self.store.db.close)
        self.budget = inbox.Budget()
        self.frames = []

    async def send(self, text):
        self.frames.append(json.loads(text))

    def test_invalid_signatures_and_unwrapped_messages(self):
        with self.assertRaises(ValueError):
            self.store.save(wrap(), NOW, self.budget)
        for event in (dict(wrap(), kind=14), dict(wrap(), kind=30018), dict(wrap(), content="hello"),
                      wrap(["p", OTHER]), wrap(["expiration", str(NOW)])):
            with self.assertRaises(ValueError):
                inbox.destination(event, NOW)

    def test_no_unscoped_reads_or_counts(self):
        for f in ({}, {"kinds": [1059]}, {"kinds": [1059], "#p": [OTHER]},
                  {"kinds": [1059], "#p": [OWNER, OTHER]}, {"kinds": [10050, 1059], "authors": [OTHER]}):
            with self.assertRaises(ValueError):
                inbox.subscription(f, OWNER)

    @patch("inbox.verified", inbox.encode)
    def test_expiration_uses_first_receipt_and_hides_before_sweep(self):
        first = wrap()
        sooner = dict(wrap(["expiration", str(NOW + 300)]), id="2" * 64)
        self.store.save(first, NOW, self.budget)
        self.store.save(sooner, NOW, self.budget)
        self.assertIsNone(self.store.save(first, NOW + 60, self.budget))
        query = inbox.subscription({"kinds": [1059], "#p": [OWNER]}, OWNER)
        self.assertEqual(len(list(self.store.history(query, NOW))), 2)
        end = NOW + 30 * inbox.DAY
        self.assertEqual(list(self.store.history(query, end - 1)), [(end, inbox.encode(first))])
        self.assertEqual(list(self.store.history(query, end)), [])
        self.store.expire(end)
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM inbox").fetchone(), (0,))

    @patch("inbox.verified", inbox.encode)
    def test_public_lists_replace_and_do_not_expire_with_wraps(self):
        old = dict(wrap(), kind=10050, pubkey=OWNER, tags=[["relay", inbox.URL]], content="")
        latest = dict(old, id="3" * 64, created_at=NOW)
        self.store.save(old, NOW, self.budget)
        self.store.save(latest, NOW, self.budget)
        self.store.expire(NOW + inbox.RETENTION)
        query = inbox.subscription({"kinds": [10050], "authors": [OWNER]}, None)
        self.assertEqual(list(self.store.history(query, NOW)), [(None, inbox.encode(latest))])

    @patch("inbox.verified", inbox.encode)
    async def test_auth_is_bound_to_one_connection_path_and_recipient(self):
        client = inbox.Session(self.store, self.budget, {})
        read = ["REQ", "private", {"kinds": [1059], "#p": [OWNER]}]
        await client.receive(self, read)
        challenge, closed = self.frames
        self.assertEqual((challenge[0], closed[0]), ("AUTH", "CLOSED"))
        auth = dict(wrap(), kind=22242, created_at=int(time.time()), content="", pubkey=OWNER,
                    tags=[["relay", inbox.URL.removesuffix("inbox")], ["challenge", challenge[1]]])
        await client.receive(self, ["AUTH", auth])
        self.assertFalse(self.frames[-1][2])
        auth["tags"][0][1] = inbox.URL
        await client.receive(self, ["AUTH", auth])
        self.assertTrue(self.frames[-1][2])
        await client.receive(self, read)
        self.assertEqual(self.frames[-1], ["EOSE", "private"])
        await client.receive(self, ["REQ", "other", {"kinds": [1059], "#p": [OTHER]}])
        self.assertEqual(self.frames[-1][0], "CLOSED")
        other = inbox.Session(self.store, self.budget, {})
        await other.receive(self, read)
        await other.receive(self, ["AUTH", auth])
        self.assertFalse(self.frames[-1][2])
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM inbox").fetchone(), (0,))


if __name__ == "__main__":
    unittest.main()
