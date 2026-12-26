# nostr.read-books.org marketplace relay

One persistent [strfry](https://github.com/hoytech/strfry) relay for public
marketplace events, fronted by a hardened nginx reverse proxy. No Bitcoin
node, wallet, mediator, `.env`, GitHub token or LocalPleb checkout is
needed to run it.

## Connection guide

Use `wss://nostr.read-books.org/` for marketplace clients, including phones on
Wi-Fi. On the relay host, `ws://127.0.0.1:7788/` also works. There is no
LAN listener. No router port forwarding is required.

```text
HTTPS / WSS -> No-IP (TLS termination) -> nginx 127.0.0.1:7788
            -> strfry 127.0.0.1:7789 -> write policy -> LMDB data/
```

| Request | Expected result |
| --- | --- |
| Browser GET `/` | 404 by design; no public strfry landing page |
| GET `/` with `Accept: application/nostr+json` | 200 NIP-11 relay information |
| WSS `/` | WebSocket upgrade and Nostr subscriptions |
| Public `/metrics`, `/admin`, `/.well-known/nodeinfo` | 404, even with the NIP-11 header |
| POST `/` | 405 |
| Local `http://127.0.0.1:7789/metrics` | 200, private to this host |

## Start on this machine

The native binaries are already prepared in this checkout (`bin/strfry`,
`bin/nginx`). Two systemd **user** units run the stack:

- `localpleb-market.service` — strfry on loopback **`127.0.0.1:7789`** (private backend)
- `localpleb-proxy.service` — nginx on loopback **`127.0.0.1:7788`** (public edge)

Install and start both as an ordinary user:

```sh
cd ~/nostr-relay
mkdir -p ~/.config/systemd/user
install -m644 localpleb-market.service localpleb-proxy.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now localpleb-market.service localpleb-proxy.service
loginctl enable-linger "$USER"   # keep units running across logouts and reboots
```

nginx forwards only `GET /` on `127.0.0.1:7788` —
WebSocket upgrades and NIP-11 (`Accept: application/nostr+json`) requests —
and rate-limits them (see Limits). All other methods and paths get
405/404. It forwards to strfry on
`127.0.0.1:7789`, which also serves `/metrics` locally. The first start
creates an empty LMDB database in `data/`; nothing connects to, replaces or
synchronizes with the development relays on 7777 and 17879. Do not run two
strfry instances on the same database.

Check from another terminal:

```sh
curl -fsS -H 'Accept: application/nostr+json' http://127.0.0.1:7788/ | python3 -m json.tool
```

Expect `nostr.read-books.org` and NIP-11 limits.

With the sibling LocalPleb checkout, run its optional read-only check:

```sh
cd ~/localplebKMP
./gradlew :shared:checkMarketRelay
```

It checks the new endpoint and a sample of product signatures without
switching Android or Wasm away from their current relay.

## Optional local test catalog

Only on a private development instance, while the relay is running:

```sh
cd ~/nostr-relay
python3 seed.py ../localplebKMP/.gradle/local-rehearsal/catalog.jsonl
../localplebKMP/.gradle/nak-v0.23.0 req -k 30018 -l 600 ws://127.0.0.1:7788 | wc -l
```

The helper submits the original signed stalls and products over WebSocket
through the nginx proxy on :7788, throttled to fit the write-policy
publication limits. It does not sign, forward private events, copy ratings
or change the source. The current test catalog has 21 stalls and 210
products. The helper requires `python3-websockets`. Don't seed a public
server with rehearsal listings.

## New machine (Debian/Ubuntu, 64-bit)

The binaries, database and local settings are not committed. Install the
dependencies and build the pinned upstream revision as an ordinary user:

```sh
sudo apt update
sudo apt install -y git ca-certificates g++ make perl pkg-config libssl-dev \
  zlib1g-dev liblmdb-dev libflatbuffers-dev flatbuffers-compiler \
  libsecp256k1-dev libzstd-dev python3 python3-websockets
./build.sh
```

`JOBS=1 ./build.sh` reduces memory pressure. Source and build products stay
in `.build/` and `bin/`. Review `build.sh` before changing the upstream commit.

For the proxy, either `sudo apt install -y nginx` and copy
`/usr/sbin/nginx` to `bin/nginx`, or without sudo download and extract the
package privately:

```sh
mkdir -p .build/nginx
(cd .build/nginx && apt download nginx && dpkg-deb -x nginx_*.deb . \
  && install -m755 usr/sbin/nginx ../../bin/nginx)
mkdir -p "$XDG_RUNTIME_DIR/localpleb-proxy"
bin/nginx -t -e stderr -p "$XDG_RUNTIME_DIR/localpleb-proxy/" -c "$PWD/nginx.conf"
```

Then install the two user units and enable linger as shown above.

## Write policy

Reads are public. strfry verifies event IDs and signatures. `policy.py`
filters WebSocket writes:

| Kind | Policy |
| --- | --- |
| 30017 / 30018 | Stalls and products with matching `d` and JSON `id` |
| 5 | Listing deletion requests with a marketplace `k` and `a` or `e` target |
| 10050 | Public inbox discovery, empty content and secure relay URLs |
| All other kinds | Rejected, including legacy DMs (4), seals (13), chat messages (14), gift wraps (1059), private escrow and test scores (30382) |

Accepted publications are rate-limited per author and globally (see
Limits); excess events are rejected with `rate-limited`.

By default any seller can publish. To restrict listings and deletions, put
one lowercase 64-character hex **public** key per line in `sellers.allow`.
An empty file closes seller writes. Inbox announcements are not restricted
to sellers. Use a separate inbox relay for messaging. No AUTH or mining
is required. The policy filters kinds, not sensitive text in public fields.
Do not import arbitrary files with `strfry import`; direct database tools
are outside the network write policy.

## Limits

| Resource | Limit |
| --- | --- |
| Proxied HTTP requests and WebSocket handshakes | 20/s, burst 40, relay-wide |
| Concurrent proxied requests, including open WebSockets | 256 relay-wide |
| Publications per signing key | 5/s, burst 20 |
| Publications across all keys | 25/s, burst 100 |
| Event size and tag count | 64 KiB, 256 tags |
| WebSocket payload | 128 KiB |
| Subscriptions | 32 per connection |
| REQ filters and results | 16 filters per request, 600 results per filter |
| COUNT scan | 10,000 records |
| Pending outbound data | 8 MiB per connection |

nginx returns HTTP 429 for excess proxied requests or connections. The
No-IP client is the local peer; limits do not rely on forwarded IP headers.
The HTTP rate does not count individual messages after a WebSocket upgrade.
`policy.py` rejects excess publications with `rate-limited`; its token
buckets are in memory and reset when the plugin restarts.

## Public deployment

Both listeners stay on loopback. A TLS tunnel (for example a No-IP
connection terminated by the provider) forwards `nostr.read-books.org`
HTTPS/WSS to nginx on `127.0.0.1:7788`; nginx is the only component the
tunnel ever reaches, and strfry on `127.0.0.1:7789` is never exposed
directly. Point the tunnel's target at `127.0.0.1:7788` — not at the
backend port.

Check the public endpoint with the NIP-11 curl command against
`https://nostr.read-books.org/` and test WebSocket reads at
`wss://nostr.read-books.org/`. Only when ready, use the **Marketplace**
role in LocalPleb's relay settings, not **Private inbox**. Starting the
server does not change the app. Only the kinds in the write-policy table
can ever be published through the proxy. For a simple backup stop
`localpleb-market.service`, copy the full `data/` directory and start
`localpleb-market.service` again afterwards.

## Operations and verification

Set the `nohuman` tunnel target in the No-IP dashboard to HTTP on
`127.0.0.1:7788`. The local client fetches account settings automatically.
Check startup and logs as the user that owns the checkout:

```sh
noip status
systemctl is-enabled noip-client
systemctl --user is-enabled localpleb-market localpleb-proxy
systemctl --user is-active localpleb-market localpleb-proxy
loginctl show-user "$USER" -p Linger
journalctl --user -u localpleb-market -u localpleb-proxy -n 50 --no-pager
```

Both user services should be enabled and active, with `Linger=yes` for boot
without login. After changing the backend config, run `systemctl --user
restart localpleb-market`. For nginx, run the `bin/nginx -t` command above
first, then `systemctl --user restart localpleb-proxy`. Restarts disconnect
active clients. A 502 is not the intentional browser 404: check the tunnel
target and both services. On this host the strfry binary uses libraries in
`.build/deps/`; keep that directory alongside `bin/` and `data/`. Update
privately extracted binaries and libraries when security updates ship.

Read-only public checks (no products are published):

```sh
curl -fsS -H 'Accept: application/nostr+json' https://nostr.read-books.org/ | python3 -m json.tool
curl -sS -o /dev/null -w '%{http_code}\n' https://nostr.read-books.org/metrics
python3 - <<'PY'
import asyncio
import json
import websockets

async def check():
    async with websockets.connect('wss://nostr.read-books.org/') as ws:
        await ws.send('["REQ","market",{"kinds":[30017,30018],"limit":1}]')
        while True:
            reply = json.loads(await asyncio.wait_for(ws.recv(), 10))
            if reply == ['EOSE', 'market']:
                print('Marketplace subscription OK')
                return
            assert reply[:2] == ['EVENT', 'market'], reply

asyncio.run(check())
PY
```

## Isolated smoke test

With `nak` v0.23.0 on PATH, run `python3 smoke.py`. On the development host:

```sh
NAK_BIN="$HOME/localplebKMP/.gradle/nak-v0.23.0" python3 smoke.py
```

This starts and stops a temporary instance on a random loopback port. It
checks NIP-11, signed writes, seller restrictions, rejected private events,
persistence across restart and a signed deletion request. `python3 -m
unittest test_policy` exercises the write-policy kinds allowlist and
publication rate limits without a relay.
