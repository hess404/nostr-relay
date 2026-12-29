"""Unit tests for policy.py write rules and publication rate limits."""

import json
import unittest
from unittest.mock import patch

import policy


def event(kind, pubkey="aa" * 32, content="", tags=None):
    return {"kind": kind, "pubkey": pubkey, "content": content, "tags": tags or []}


class AllowedTests(unittest.TestCase):
    def test_approved_mediator_only_public_aggregates_and_retractions(self):
        tags = [["d", "bb" * 32], ["localpleb_policy", "cooperation-v1"],
                ["localpleb_positive", "750"],
                ["localpleb_negative", "15"], ["localpleb_trades", "765"], ["rank", "98"]]
        with patch.object(policy, "MEDIATORS") as keys:
            keys.is_file.return_value = False
            self.assertFalse(policy.allowed(event(30382, tags=tags)))
            keys.is_file.return_value = True
            keys.read_text.return_value = "aa" * 32 + "\n"
            self.assertTrue(policy.allowed(event(30382, tags=tags)))
            self.assertFalse(policy.allowed(event(30382, pubkey="cc" * 32, tags=tags)))
            self.assertFalse(policy.allowed(event(30382, content="case", tags=tags)))
            for bad in (tags + [tags[0]], tags + [["p", "cc" * 32]], tags[:2] + tags[3:],
                        tags + [["localpleb_network", "regtest"]], tags + [["localpleb_network", "mainnet"]],
                        [["d", "regtest:" + "bb" * 32]] + tags[1:], [["d", "aa" * 32]] + tags[1:],
                        tags[:-1] + [["rank", "99"]], tags[:-2] + [["localpleb_trades", "764"], tags[-1]]):
                self.assertFalse(policy.allowed(event(30382, tags=bad)))
            for positive, negative, rank in [(0, 0, None), (0, 1, 0), (1, 0, 100), (999, 1, 99), (1, 7, 13)]:
                counts = tags[:2] + [["localpleb_positive", str(positive)], ["localpleb_negative", str(negative)],
                                     ["localpleb_trades", str(positive + negative)]]
                if rank is not None:
                    counts.append(["rank", str(rank)])
                self.assertTrue(policy.allowed(event(30382, tags=counts)))
                self.assertFalse(policy.allowed(event(30382, tags=counts + [["rank", "0"]])))

    def test_handlers_require_independent_approval_and_marketplace_target(self):
        descriptor = [["d", "shop"], ["k", "30018"], ["web", "https://no-humans.org/p/<bech32>"]]
        recommendation = [["d", "30018"], ["a", "31990:" + "aa" * 32 + ":shop"]]
        with patch.object(policy, "HANDLERS") as keys:
            keys.is_file.return_value = True
            keys.read_text.return_value = "aa" * 32 + "\n"
            self.assertTrue(policy.allowed(event(31990, tags=descriptor)))
            self.assertTrue(policy.allowed(event(31989, tags=recommendation)))
            self.assertFalse(policy.allowed(event(31990, tags=descriptor, pubkey="cc" * 32)))
            self.assertFalse(policy.allowed(event(31989, tags=[["d", "1059"], recommendation[1]])))
            self.assertFalse(policy.allowed(event(31989, tags=[recommendation[0], ["a", "31990:" + "cc" * 32 + ":s"]])))
            self.assertFalse(policy.allowed(event(31990, tags=descriptor[:2] + [["web", "https://other.org/<bech32>"]])))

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
    def test_work_steps_are_soft_but_cannot_override_hard_limits(self):
        listing = dict(event(30018), id="000f" + "f" * 60)
        with patch("policy.monotonic", return_value=0):
            limits = policy.PublicationLimits()
            for bits in [0] * 10 + [4] * 4 + [8] * 3 + [12] * 3:
                if bits:
                    self.assertEqual(limits.rejection(listing), f"pow: difficulty {bits}")
                    proof = dict(listing, tags=[["nonce", "12", str(bits)]])
                    self.assertEqual(limits.rejection(dict(proof, id="f" * 64)), f"pow: difficulty {bits}")
                    self.assertIsNone(limits.rejection(proof))
                else:
                    self.assertIsNone(limits.rejection(listing))
            self.assertTrue(limits.rejection(proof).startswith("rate-limited:"))
        with patch("policy.monotonic", return_value=2.2):
            self.assertIsNone(limits.rejection(listing))

    def test_bursts_across_authors_and_exempt_listing_deletions(self):
        with patch("policy.monotonic", return_value=0):
            limits = policy.PublicationLimits()
            for i in range(50):
                self.assertIsNone(limits.rejection(event(30017, f"{i:064x}")))
            self.assertEqual(limits.rejection(event(30018)), "pow: difficulty 4")
            for kind in (5, 10050, 30382, 31989, 31990):
                self.assertIsNone(limits.rejection(event(kind)))

    def test_nonce_commitment_and_id_must_both_meet_target(self):
        proof = dict(event(30017), id="00ff" + "f" * 60)
        good = ["nonce", "1", "8"]
        self.assertTrue(policy.valid_work(dict(proof, tags=[good]), 8))
        for tags in ([good, good], [["nonce", "1", "4"]], [["nonce", "1", "9"]],
                     [["nonce", "1"]], [["nonce", "x", "8"]]):
            self.assertFalse(policy.valid_work(dict(proof, tags=tags), 8))

    def test_author_bucket_and_refill(self):
        with patch("policy.monotonic", return_value=0):
            limits = policy.PublicationLimits()
            author = "aa" * 32
            for _ in range(20):
                self.assertIsNone(limits.rejection(event(5, author)))
            self.assertTrue(limits.rejection(event(5, author)).startswith("rate-limited:"))
            self.assertIsNone(limits.rejection(event(5, "bb" * 32)))
        with patch("policy.monotonic", return_value=0.25):
            self.assertIsNone(limits.rejection(event(5, author)))

    def test_global_bucket(self):
        with patch("policy.monotonic", return_value=0):
            limits = policy.PublicationLimits()
            for number in range(100):
                self.assertIsNone(limits.rejection(event(5, f"{number:064x}")))
            self.assertTrue(limits.rejection(event(5, f"{100:064x}")).startswith("rate-limited:"))


if __name__ == "__main__":
    unittest.main()
