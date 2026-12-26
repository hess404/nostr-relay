"""Exercise a disposable relay. No user config, local seed or live database is modified."""

import asyncio
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import tempfile
from urllib.request import Request, urlopen

import websockets


ROOT = Path(__file__).resolve().parent


def sign(kind, content, *tags):
    event = {"kind": kind, "content": content, "tags": tags}
    output = subprocess.check_output([os.environ.get("NAK_BIN", "nak"), "event"],
                                     input=json.dumps(event), text=True,
                                     env={"PATH": os.environ["PATH"], "NOSTR_SECRET_KEY": TEST_KEY})
    return json.loads(output)


async def send(ws, event, expected):
    await ws.send(json.dumps(["EVENT", event]))
    result = json.loads(await asyncio.wait_for(ws.recv(), 5))
    assert result[:3] == ["OK", event["id"], expected], result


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
                return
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
        for restart in (False, True):
            asyncio.run(check(work, port, restart))
        print("PASS: NIP-11, signed listings, policy, persistence and deletion request")
