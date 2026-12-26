#!/usr/bin/env python3
"""strfry write policy. Signature, ID, replacement and deletion checks belong to strfry."""

import json
from pathlib import Path
import sys


SELLERS = Path("sellers.allow")
LISTINGS = (30017, 30018)


def allowed(event):
    kind = event["kind"]
    tags = event["tags"]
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
    for line in sys.stdin:
        event_id = ""
        try:
            request = json.loads(line)
            event = request["event"]
            event_id = event["id"]
            accept = request["type"] == "new" and allowed(event)
        except (ValueError, KeyError, TypeError, AttributeError, IndexError, OSError, RecursionError):
            accept = False
        result = {"id": event_id, "action": "accept" if accept else "reject"}
        if not accept:
            result["msg"] = "blocked: marketplace events only; check listing format and seller permission"
        print(json.dumps(result), flush=True)
