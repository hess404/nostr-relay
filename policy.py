#!/usr/bin/env python3
"""strfry write policy. Signature, ID, replacement and deletion checks belong to strfry."""

import json
from collections import OrderedDict
from pathlib import Path
import re
import sys
from time import monotonic
from urllib.parse import urlsplit


SELLERS = Path("sellers.allow")
LISTINGS = (30017, 30018)
MEDIATORS = Path("mediators.allow")
HANDLERS = Path("handlers.allow")
PUBLIC_KINDS = (30382, 31989, 31990)
KEY = re.compile("[0-9a-f]{64}")
IDENTIFIER = re.compile("[a-zA-Z0-9_.-]{1,100}")


def approved(path, key):
    return KEY.fullmatch(key) and path.is_file() and key in path.read_text().splitlines()


def assertion(event):
    # Public and practice assertions must be distinguishable even with the same mediator.
    tags = event["tags"]
    if event["content"] or any(len(t) != 2 for t in tags):
        return False
    values = dict(tags)
    if (len(values) != len(tags) or not KEY.fullmatch(values.get("d", "")) or
            values["d"] == event["pubkey"] or values.get("localpleb_policy") != "cooperation-v1" or
            values.get("localpleb_network") != "mainnet"):
        return False
    counts = [values.get("localpleb_" + name, "") for name in ("positive", "negative")]
    if not all(re.fullmatch("0|[1-9][0-9]{0,9}", c) for c in counts):
        return False
    positive, negative = map(int, counts)
    trades = positive + negative
    if max(positive, negative) > 2147483647 or values.get("localpleb_trades") != str(trades):
        return False
    if not trades:
        return len(tags) == 6 and "rank" not in values
    rank = 100 if not negative else min(99, (100 * positive + trades // 2) // trades)
    return len(tags) == 7 and values.get("rank") == str(rank)


def handler(event):
    tags = event["tags"]
    if not all(len(t) >= 2 for t in tags):
        return False
    identifiers = [t[1] for t in tags if t[0] == "d"]
    if len(identifiers) != 1 or not IDENTIFIER.fullmatch(identifiers[0]):
        return False
    listing_kinds = {str(k) for k in LISTINGS}
    if event["kind"] == 31989:
        if event["content"] or identifiers[0] not in listing_kinds or len(tags) < 2:
            return False
        for tag in tags:
            if tag[0] == "d":
                continue
            parts = tag[1].split(":")
            if (tag[0] != "a" or len(parts) != 3 or parts[0] != "31990" or
                    not approved(HANDLERS, parts[1]) or not IDENTIFIER.fullmatch(parts[2]) or
                    tag[2:] not in ([], ["wss://nostr.read-books.org/"], ["wss://nostr.read-books.org/", "web"])):
                return False
        return True
    kinds = {t[1] for t in tags if t[0] == "k"}
    urls = [t[1] for t in tags if t[0] == "web"]
    if not kinds or not kinds <= listing_kinds or not urls:
        return False
    if any(t[0] not in ("d", "k", "web") for t in tags):
        return False
    for url in urls:
        parsed = urlsplit(url)
        if parsed.scheme != "https" or parsed.netloc != "no-humans.org" or "<bech32>" not in url:
            return False
    return not event["content"] or isinstance(json.loads(event["content"]), dict)


def valid_work(event, required):
    # strfry has already verified that the ID commits to the signed nonce.
    tags = [t for t in event["tags"] if t and t[0] == "nonce"]
    if len(tags) != 1 or len(tags[0]) != 3:
        return False
    _, nonce, target = tags[0]
    if not re.fullmatch("[0-9]{1,20}", nonce) or not re.fullmatch("[0-9]{1,3}", target):
        return False
    actual = 256 - int(event["id"], 16).bit_length()
    return required <= int(target) <= actual


class PublicationLimits:
    def __init__(self):
        self.global_bucket = (100, monotonic())
        self.authors = OrderedDict()

    def rejection(self, event):
        pubkey = event["pubkey"]
        now = monotonic()
        tokens, last = self.global_bucket
        total = min(100, tokens + (now - last) * 25)
        tokens, last = self.authors.get(pubkey, (20, now))
        author = min(20, tokens + (now - last) * 5)
        if total < 1 or author < 1:
            return "rate-limited: slow down publications"
        if event["kind"] in LISTINGS:
            # Both buckets refill completely in 4s. A rejected retry spends no tokens.
            remaining = min(author, (total + 4) / 5)
            bits = 12 if remaining < 4 else 8 if remaining < 7 else 4 if remaining < 11 else 0
            if bits and not valid_work(event, bits):
                return f"pow: difficulty {bits}"
        self.global_bucket = (total - 1, now)
        self.authors[pubkey] = (author - 1, now)
        self.authors.move_to_end(pubkey)
        if len(self.authors) > 4096:
            self.authors.popitem(last=False)
        return None


def allowed(event):
    kind = event["kind"]
    tags = event["tags"]
    if kind == 30382:
        return bool(approved(MEDIATORS, event["pubkey"]) and assertion(event))
    if kind in (31989, 31990):
        return bool(approved(HANDLERS, event["pubkey"]) and handler(event))
    if kind == 10050:
        # Buyers also need to advertise public inbox locations, never the messages.
        return event["content"] == "" and all(
            len(tag) == 2 and tag[0] == "relay" and tag[1].startswith("wss://") for tag in tags
        )
    if kind not in (*LISTINGS, 5):
        return False
    if SELLERS.exists() and event["pubkey"] not in SELLERS.read_text().splitlines():
        return False
    if kind == 5:
        kinds = [tag[1] for tag in tags if tag and tag[0] == "k"]
        return bool(kinds) and all(k in ("30017", "30018") for k in kinds) and any(
            tag and tag[0] in ("e", "a") and len(tag) >= 2 for tag in tags
        )
    identifiers = [tag[1] for tag in tags if tag and tag[0] == "d"]
    item = json.loads(event["content"])
    required = ["id", "name", "currency"]
    if kind == 30018:
        required.append("stall_id")
    return (isinstance(item, dict) and identifiers == [item.get("id")]
            and all(isinstance(item.get(field), str) and item[field].strip() for field in required))


if __name__ == "__main__":
    limits = PublicationLimits()
    for line in sys.stdin:
        event_id = ""
        reason = None
        try:
            request = json.loads(line)
            event = request["event"]
            event_id = event["id"]
            accept = request["type"] == "new" and allowed(event)
            if accept:
                reason = limits.rejection(event)
                accept = reason is None
        except (ValueError, KeyError, TypeError, AttributeError, IndexError, OSError, RecursionError):
            accept = False
        result = {"id": event_id, "action": "accept" if accept else "reject"}
        if reason:
            result["msg"] = reason
        elif not accept:
            result["msg"] = "blocked: marketplace events only; check listing format and seller permission"
        print(json.dumps(result), flush=True)
