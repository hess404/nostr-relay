"""Replay signed public catalog entries into the new loopback relay, never an inbox."""

import argparse
import asyncio
import json
from pathlib import Path

import websockets


async def publish(path, port=7788):
    target = f"ws://127.0.0.1:{port}/"
    count = 0
    async with websockets.connect(target) as ws:
        with path.open() as source:
            for number, line in enumerate(source, 1):
                event = json.loads(line)
                if event.get("kind") not in (30017, 30018):
                    continue
                # Never forward auxiliary fields from an export.
                wire = {key: event[key] for key in ("id", "pubkey", "created_at", "kind", "tags", "content", "sig")}
                await ws.send(json.dumps(["EVENT", wire]))
                response = json.loads(await asyncio.wait_for(ws.recv(), 10))
                if response[:3] != ["OK", wire["id"], True]:
                    raise SystemExit(f"Listing at line {number} not accepted; {count} already acknowledged")
                count += 1
                await asyncio.sleep(0.25)
    print(f"{count} signed stalls and products acknowledged by {target}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("catalog", type=Path)
    asyncio.run(publish(parser.parse_args().catalog))
