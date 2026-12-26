"""Unit tests for policy.py write rules and publication rate limits."""

import json
import unittest
from unittest.mock import patch

import policy


def event(kind, pubkey="aa" * 32, content="", tags=None):
    return {"kind": kind, "pubkey": pubkey, "content": content, "tags": tags or []}


class AllowedTests(unittest.TestCase):
    def test_rejected_kinds(self):
        for kind in (4, 13, 14, 1059, 1, 30382, 9999):
            with self.subTest(kind=kind):
                self.assertFalse(policy.allowed(event(kind)))

    def test_valid_stall_and_product(self):
        stall = event(30017, content=json.dumps({"id": "tea", "name": "Tea", "currency": "SAT"}),
                      tags=[["d", "tea"]])
        product = event(30018, content=json.dumps(
            {"id": "t", "stall_id": "tea", "name": "Black tea", "currency": "SAT", "price": 50}),
            tags=[["d", "t"]])
        sellers = unittest.mock.Mock()
        sellers.exists.return_value = False
        with patch.object(policy, "SELLERS", sellers):
            self.assertTrue(policy.allowed(stall))
            self.assertTrue(policy.allowed(product))


class PublicationLimitsTests(unittest.TestCase):
    def test_author_bucket_and_refill(self):
        with patch("policy.monotonic", return_value=0):
            limits = policy.PublicationLimits()
            author = "aa" * 32
            for _ in range(20):
                self.assertTrue(limits.take(author))
            self.assertFalse(limits.take(author))
            self.assertTrue(limits.take("bb" * 32))
        with patch("policy.monotonic", return_value=0.25):
            self.assertTrue(limits.take(author))

    def test_global_bucket(self):
        with patch("policy.monotonic", return_value=0):
            limits = policy.PublicationLimits()
            for number in range(100):
                self.assertTrue(limits.take(f"{number:064x}"))
            self.assertFalse(limits.take(f"{100:064x}"))


if __name__ == "__main__":
    unittest.main()
