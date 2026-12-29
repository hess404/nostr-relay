# nostr.read-books.org marketplace relay

One persistent [strfry fork](https://github.com/Mrwh0/strfry) for public
marketplace events and a separate encrypted inbox behind nginx. No Bitcoin
node, wallet, mediator, `.env`, GitHub token or LocalPleb checkout is
needed to run it.

## Connection guide

Use `wss://nostr.read-books.org/` for marketplace clients, including phones on
Wi-Fi. On the relay host, `ws://127.0.0.1:7788/` also works. There is no
LAN listener. No router port forwarding is required.

```text
HTTPS / WSS -> No-IP (TLS termination) -> nginx 127.0.0.1:7788
            /      -> strfry 127.0.0.1:7789 -> write policy -> LMDB data/
            /inbox -> LocalPleb Inbox 127.0.0.1:7790 -> separate SQLite store
```

## Product search

The marketplace indexes kind 30018 in LMDB. NIP-11 advertises 50 when
the initial backfill is complete. During startup, retry the NIP-11 read
before testing full-text search. Exact `#t` lookups and issuer-scoped
NIP-85 `#d` lookups do not depend on the text index. The inbox is separate.
Run `./bin/strfry --config=./strfry.conf search_index_stats` to inspect
the index. See the [fork's search documentation](https://github.com/Mrwh0/strfry/blob/e46ed5f0d7c883f96614235a693ca9a3422c7234/docs/search.md).

## LocalPleb Inbox

The exact endpoint is `wss://nostr.read-books.org/inbox` (no trailing
slash). It accepts public replaceable kind 10050 lists and signed kind
1059 gift wraps. Only the recipient can subscribe to its own `#p` filter:
unauthenticated reads receive `AUTH` and `CLOSED`. Answer with kind 22242
bound to the full inbox URL and challenge, wait for matching `OK`, then
resubscribe. Writes do not require sender AUTH. COUNT, broad reads,
plaintext messages, marketplace events and AUTH as EVENT are not supported.
The aggregate write bucket starts at 60, refills at 10/s, and requests
4/8/12 proof bits on gift wraps under pressure.

Gift wraps expire at the earlier of first receipt plus 30 days and a signed
NIP-40 expiration. Duplicate submissions do not extend the deadline. Expired
rows are excluded immediately and purged every minute while running.
The store is `~/.local/share/localpleb-inbox/delivery.sqlite3`, separate
from the marketplace database and its archive. Do not back up this spool
with the market. List announcements are not subject to the wrap TTL.
The server sees recipient keys, timing, connection metadata and encrypted
payload sizes. This is delivery storage, not a wallet recovery service.

Prepare the inbox dependencies on the Linux x86-64 relay host with
Python 3.12 and websockets 10.4, then install the services below:

```sh
cd ~/nostr-relay
python3 -m pip install --target .build/inbox-python --no-deps --only-binary=:all: \
  --require-hashes -r inbox-requirements.in
PYTHONPATH=.build/inbox-python python3 -B -m unittest test_inbox test_policy
```

| Request | Expected result |
| --- | --- |
| Browser GET `/` | 404 by design; no public strfry landing page |
| GET `/` with `Accept: application/nostr+json` | 200 NIP-11 relay information |
| WSS `/` | WebSocket upgrade and Nostr subscriptions |
| Public `/metrics`, `/admin`, `/.well-known/nodeinfo` | 404, even with the NIP-11 header |
| POST `/` | 405 |
| Local `http://127.0.0.1:7789/metrics` | 200, private to this host |

## Startup and reboot recovery

The deployed host is configured to start all four services at boot without
an interactive login. No-IP runs as a system service. The other three run
under the checkout owner's systemd user manager, which starts at boot
because `Linger=yes`. All four use `Restart=on-failure`.

| Unit | Scope | Role | Restart delay |
| --- | --- | --- | --- |
| `noip-client.service` | System | TLS tunnel to nginx | 5 s |
| `localpleb-proxy.service` | User | nginx on `127.0.0.1:7788` | 3 s |
| `localpleb-market.service` | User | strfry on `127.0.0.1:7789` | 5 s |
| `localpleb-inbox.service` | User | Python inbox on `127.0.0.1:7790` | 5 s |

The marketplace runs **strfry**, not `nak`. Neither the Bitcoin Regtest
node nor the escrow mediator is part of this stack. A reboot reuses the
marketplace LMDB in `~/nostr-relay/data/` and the separate inbox SQLite
database in `~/.local/share/localpleb-inbox/delivery.sqlite3`.

For initial setup, prepare `bin/strfry`, `bin/nginx` and the inbox
dependencies first. Run as the checkout owner:

```sh
cd ~/nostr-relay
mkdir -p ~/.config/systemd/user
install -m644 localpleb-market.service localpleb-inbox.service localpleb-proxy.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now localpleb-market localpleb-inbox localpleb-proxy
loginctl enable-linger "$USER"   # keep units running across logouts and reboots
```

After installing and configuring the No-IP client, an administrator can
enable it with `systemctl enable --now noip-client.service`. Do not repeat
the installation steps after a normal reboot.

nginx forwards only `GET /` and `GET /inbox` on `127.0.0.1:7788` —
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
dependencies and build the pinned fork revision as an ordinary user:

```sh
sudo apt update
sudo apt install -y git ca-certificates g++ make perl pkg-config libssl-dev \
  zlib1g-dev liblmdb-dev libflatbuffers-dev flatbuffers-compiler \
  libsecp256k1-dev libzstd-dev python3 python3-websockets
./build.sh
```

`JOBS=1 ./build.sh` reduces memory pressure. Source and build products stay
in `.build/` and `bin/`. Review `build.sh` before changing the pinned commit.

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
| 30382 | NIP-85 public trader aggregates only, signed by an approved mediator |
| 31989 / 31990 | NIP-89 marketplace recommendations and web handlers from approved app publishers |
| All other kinds | Rejected, including legacy DMs (4), seals (13), chat messages (14), gift wraps (1059) and private escrow |

Accepted publications are rate-limited per author and globally (see
Limits); excess events are rejected with `rate-limited`.

By default any seller can publish. To restrict listings and deletions, put
one lowercase 64-character hex **public** key per line in `sellers.allow`.
An empty file closes seller writes. Inbox announcements are not restricted
to sellers. Use a separate NIP-17 inbox relay for chat and escrow payment
instructions. Public kind 5 means a listing deletion, never a funds
withdrawal. The policy filters kinds, not sensitive text in public fields.
Do not import arbitrary files with `strfry import`; direct database tools
are outside the network write policy.

### Optional authentication and soft proof of work

Public reads and ordinary listings need no identity challenge. A seller
can sign a listing with the NIP-70 `["-"]` tag to require a NIP-42
session. strfry challenges that connection; after explicit user consent,
sign kind 22242 for the challenge and `wss://nostr.read-books.org/`,
then retry the **original** event on that socket. A reconnect needs new
authorization. Authentication does not bypass the policy or rate limits.
Local fixtures must use their own loopback `auth.serviceUrl`. Never use
inbox authentication consent for the market.

For NIP-13 the static minimum is zero. Only kinds 30017 and 30018 require
work during bursts. Before each write, use the higher pressure of the
two token buckets (all accepted publication kinds share those buckets):

| Author tokens left | Global tokens left | Listing work |
| --- | --- | --- |
| 11 or more | 51 or more | none if both are in this tier |
| 7 to <11 | 31 to <51 | 4 bits |
| 4 to <7 | 16 to <31 | 8 bits |
| 1 to <4 | 1 to <16 | 12 bits |
| below 1 | below 1 | hard rate limit if either is empty |

On `pow: difficulty N` either wait for refill and retry unchanged (four
idle seconds fully refill both buckets), or obtain consent to mine and
sign a replacement with one `["nonce","<decimal>","<target>"]` tag.
The target must cover N, and the signed ID must have at least that many
leading zero bits **and** meet its declared target. Proof rejections do
not consume tokens. Work is never required on reads, listing deletions,
inbox advertisements, reputation assertions or application descriptors.
These controls limit accepted writes, not the cost of inbound traffic.

### Public reputation and application discovery

Anyone can read the signed scores, including their negative counts. This is
not a review endpoint. The mediator rebuilds totals from verified escrow
outcomes and existing settlement records, **never** by incrementing the last
relay total. No additional ratings database or signing key. A relay signature
check authenticates the publisher, not the underlying trade or its network.
The mediator decides which operations count. One trader has one assertion
per issuer, independent of the wallet or settlement chain.

Install `mediators.allow` and `handlers.allow` in the checkout on the relay
and each backup host. One lowercase 64-hex **public** key per line. Never
copy an nsec, operator home, evidence or wallet to the relay. Missing or
empty files deny that class of writes. Keep the two roles separate.
The plugin rereads the files for each relevant write. Revoking an issuer
stops new publications; it does not erase previously distributed data.

For NIP-85 use the selected mediator's **Nostr** public key. The app
uses two filters on one marketplace subscription. Keep it open after
EOSE for live updates. A product cursor must not restrict the ratings.

```json
["REQ","market",{"kinds":[30018],"limit":100},{"kinds":[30382],"authors":["<mediator hex>"],"limit":1000}]
```

For a one-off lookup of a single trader:

```json
["REQ","scores",{"kinds":[30382],"authors":["<mediator hex>"],"#d":["<trader hex>"]}]
```

Send `["CLOSE","scores"]` after EOSE. Verify the event ID, signature,
expected issuer and tags locally. Select the newest valid event per
issuer and trader (lowest event ID on ties), not a sum across relays.
Reject future or stale (30 days or older) scores. The relay itself keeps the last
addressable event in LMDB until replacement.

The accepted profile uses empty content and these exact two-element tags:

```json
[["d","<trader hex>"],["localpleb_policy","cooperation-v1"],
 ["localpleb_positive","750"],
 ["localpleb_negative","15"],["localpleb_trades","765"],["rank","98"]]
```

`localpleb_*` are application extensions. Trades = positive + negative.
Round the positive percentage half up, capped at 99 if any loss exists.
Zero trades retracts the score: omit `rank`. No orders, counterparties,
payment details, messages, network markers or extra tags. `d` is the raw
hex key encoded by the trader's npub. Development totals may include
Regtest and Testnet3; they are not proof of real-money volume. Counts
reveal trading activity. Legacy network-tagged events must be replaced by
their issuer before they can pass this policy's archive restore checks.

For NIP-89, allow an independent application publisher only after its web
handler exists. Descriptors need one `d`, `k` values 30017/30018 and HTTPS
`web` URLs on `no-humans.org` containing `<bech32>`. Recommendations use
`d` equal to the supported kind and `a` references to approved `31990`
coordinates with optional `wss://nostr.read-books.org/` and `web` hints.
Discovery never grants payment authority or mediator trust.

### Signed snapshot backup and recovery

From this checkout run `python3 -B archive.py backup "$HOME/.local/share/localpleb-assertions"`.
It scans only 30382/31989/31990 in a read transaction (no WebSocket page
limit), checks the local publisher policy and imports into a disposable
strfry database **with signature verification**. The reread must match every
event. Identical snapshots share one SHA-256-named JSONL file; `latest`
records the filename and successful check time. Files are not pruned.
Keep prior snapshots and approved public keys separately. Inspect disk use
and `latest` regularly: this is a snapshot, not a history of every change.

Install on the relay and an independent machine with strfry, the same
policy and public allowlists, using a checkout at `~/nostr-relay`:

```sh
mkdir -p ~/.config/systemd/user
install -m644 localpleb-archive.{service,timer} ~/.config/systemd/user/
# On the independent host ONLY, put SOURCE=--source followed by a space
# and the known SSH alias (e.g. SOURCE="--source blackbox") in
# ~/.config/localpleb-archive.conf. The SSH account needs read access.
systemctl --user daemon-reload
systemctl --user enable --now localpleb-archive.timer
systemctl --user start localpleb-archive.service
journalctl --user -u localpleb-archive.service -n 5
```

The second machine pulls the current signed events via SSH. It must be
online with a running user manager and noninteractive host-verified SSH.
When restoring after loss, select a known-good snapshot **before** the
loss; a new empty snapshot never overwrites a nonempty one.

```sh
dir="$HOME/.local/share/localpleb-assertions"
read -r file timestamp < "$dir/latest"
python3 -B archive.py restore "$dir/$file" /private/new-offline-drill
```

Use a new directory. A failed drill is not a valid restore. The restore
does not touch the running database, submit transactions or re-sign data.
To rebuild a replacement market, import only the verified JSONL into its
offline strfry database with `bin/strfry --config=strfry.conf import < "$dir/$file"`.
Recheck signed IDs before switching traffic. This subset does **not**
back up listings, private records or keys. Use the full backup below for
the rest of the relay and independent escrow backups for settlement data.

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

All three listeners stay on loopback. A TLS tunnel (for example a No-IP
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

After a reboot, check both public endpoints from another machine **before
logging in to the relay host**. This verifies that a login was not needed
to start the user services. Both requests should return HTTP 200 and
NIP-11 relay information:

```sh
curl -fsS -H 'Accept: application/nostr+json' https://nostr.read-books.org/ | python3 -m json.tool
curl -fsS -H 'Accept: application/nostr+json' https://nostr.read-books.org/inbox | python3 -m json.tool
```

Then check startup and current-boot logs as the user that owns the checkout:

```sh
noip status
systemctl is-enabled noip-client
systemctl is-active noip-client
systemctl --user is-enabled localpleb-market localpleb-inbox localpleb-proxy
systemctl --user is-active localpleb-market localpleb-inbox localpleb-proxy
loginctl show-user "$USER" -p Linger
journalctl -b -u noip-client -n 50 --no-pager
journalctl --user -b -u localpleb-market -u localpleb-inbox -u localpleb-proxy -n 50 --no-pager
```

Expect `enabled` and `active` for each unit and `Linger=yes` for the owner.
If only `/inbox` fails, check `localpleb-inbox`; if only `/` fails, check
`localpleb-market`. If both fail, check the No-IP tunnel and nginx first.

After changing the backend config, run `systemctl --user restart localpleb-market`.
Restarts disconnect active clients. For nginx configuration changes, test
the configuration before reloading the running proxy:

```sh
cd ~/nostr-relay
bin/nginx -t -e stderr -p "$XDG_RUNTIME_DIR/localpleb-proxy/" -c "$PWD/nginx.conf" &&
  systemctl --user kill --kill-whom=main --signal=HUP localpleb-proxy
```

A 502 is not the intentional browser 404: check the tunnel target, nginx
and the affected backend. On this host the strfry binary uses libraries in
`.build/deps/`; keep that directory alongside `bin/` and `data/`. Update
privately extracted binaries and libraries when security updates ship.

Additional read-only public checks (no products are published):

```sh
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
