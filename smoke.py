"""Exercise a disposable relay. No user config, local seed or live database is modified."""

import asyncio
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import tempfile
from time import time
from urllib.request import Request, urlopen

import websockets

import archive


ROOT = Path(__file__).resolve().parent


def sign(kind, content, *tags, created_at=None):
    event = {"kind": kind, "content": content, "tags": tags}
    if created_at is not None:
        event["created_at"] = created_at
    output = subprocess.check_output([os.environ.get("NAK_BIN", "nak"), "event"],
                                     input=json.dumps(event), text=True,
                                     env={"PATH": os.environ["PATH"], "NOSTR_SECRET_KEY": TEST_KEY})
    return json.loads(output)


async def send(ws, event, expected):
    await ws.send(json.dumps(["EVENT", event]))
    result = json.loads(await asyncio.wait_for(ws.recv(), 5))
    assert result[:3] == ["OK", event["id"], expected], result


async def metadata(ws, work):
    subject = "bb" * 32
    common = [["d", subject], ["localpleb_policy", "cooperation-v1"],
              ["localpleb_positive", "750"], ["localpleb_negative", "15"],
              ["localpleb_trades", "765"], ["rank", "98"]]
    rating = sign(30382, "", *common, ["localpleb_network", "mainnet"])
    app = sign(31990, '{"name":"Fixture"}', ["d", "store"], ["k", "30018"],
               ["web", "https://no-humans.org/p/<bech32>"])
    recommendation = sign(31989, "", ["d", "30018"], ["a", f"31990:{app['pubkey']}:store"])
    await send(ws, rating, False)
    (work / "mediators.allow").write_text(rating["pubkey"] + "\n")
    await send(ws, sign(30382, "", *common), False)
    earlier = sign(30382, "", ["d", subject], ["localpleb_policy", "cooperation-v1"],
                   ["localpleb_positive", "749"], ["localpleb_negative", "15"],
                   ["localpleb_trades", "764"], ["rank", "98"], ["localpleb_network", "mainnet"],
                   created_at=int(time()) - 60)
    await send(ws, earlier, True)
    await send(ws, rating, True)
    await send(ws, sign(30382, "", ["d", "cc" * 32], *common[1:-1], ["rank", "99"],
                        ["localpleb_network", "mainnet"]), False)
    await send(ws, app, False)
    (work / "handlers.allow").write_text(app["pubkey"] + "\n")
    await send(ws, app, True)
    await send(ws, recommendation, True)
    return sorted([rating, app, recommendation], key=lambda e: e["id"])


async def check(work, port, restart):
    server = subprocess.Popen(["./relay"], cwd=work)
    try:
        for _ in range(100):
            assert server.poll() is None, "Relay exited before startup"
            try:
                req = Request(f"http://127.0.0.1:{port}/", headers={"Accept": "application/nostr+json"})
                with urlopen(req, timeout=2) as response:
                    assert json.load(response)["name"] == "nostr.read-books.org"
                break
            except OSError:
                await asyncio.sleep(0.05)
        else:
            raise TimeoutError("Relay did not start")
        async with websockets.connect(f"ws://127.0.0.1:{port}/") as ws:
            if not restart:
                stall = sign(30017, '{"id":"tea","name":"Tea","currency":"SAT"}', ["d", "tea"])
                product = sign(30018, '{"id":"t","stall_id":"tea","name":"Black tea","currency":"SAT","price":50}',
                               ["d", "t"])
                await send(ws, stall, True)
                await send(ws, product, True)
                await send(ws, sign(10050, "", ["relay", "wss://inbox.example"]), True)
                (work / "sellers.allow").write_text("")
                await send(ws, sign(30017, '{"id":"b","name":"B","currency":"SAT"}', ["d", "b"]), False)
                (work / "sellers.allow").write_text(stall["pubkey"] + "\n")
                await send(ws, sign(30018, product["content"], ["d", "wrong"]), False)
                await send(ws, sign(1059, "private"), False)
                await send(ws, sign(30382, "", ["d", stall["pubkey"]]), False)
                await send(ws, sign(1, "note"), False)
                return await metadata(ws, work)
            await ws.send(json.dumps(["REQ", "shop", {"kinds": [30017, 30018]}]))
            rows = []
            while True:
                reply = json.loads(await asyncio.wait_for(ws.recv(), 5))
                if reply == ["EOSE", "shop"]:
                    break
                assert reply[:2] == ["EVENT", "shop"], reply
                rows.append(reply[2])
            assert sorted(row["kind"] for row in rows) == [30017, 30018]
            product = next(row for row in rows if row["kind"] == 30018)
            await send(ws, sign(5, "", ["e", product["id"]], ["k", "30018"]), True)
    finally:
        server.terminate()
        server.wait(timeout=10)


if __name__ == "__main__":
    TEST_KEY = secrets.token_hex(32)
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        for name in ("relay", "policy.py", "bin"):
            (work / name).symlink_to(ROOT / name)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        config = (ROOT / "strfry.conf").read_text()
        assert 'bind = "127.0.0.1"' in config and "port = 7789" in config
        (work / "strfry.conf").write_text(config.replace("port = 7789", f"port = {port}"))
        expected = asyncio.run(check(work, port, False))
        asyncio.run(check(work, port, True))
        # The command reads the allowlists and strfry configuration from its working directory.
        os.chdir(work)
        try:
            path = archive.backup(work / "archives")
            assert archive.load(path) == expected
            assert path == archive.backup(work / "archives")
            assert (path.parent / "latest").read_text().split()[0] == path.name
            archive.restore(expected, work / "recovered")
            assert archive.scan(work / "recovered") == expected
            try:
                archive.restore([dict(expected[0], sig="00" * 64)], work / "invalid")
            except (ValueError, subprocess.CalledProcessError):
                pass
            else:
                raise AssertionError("Recovered an invalid signature")
        finally:
            os.chdir(ROOT)
        print("PASS: signed marketplace, NIP-85/89 policy, restart, verified recovery and deletion request")
