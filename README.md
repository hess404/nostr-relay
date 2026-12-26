# LocalPleb marketplace relay

One persistent [strfry](https://github.com/hoytech/strfry) relay for public
marketplace events. No Bitcoin node, wallet, mediator, `.env`, GitHub token
or LocalPleb checkout is needed to run it.

## Start on this machine

The native binary is already prepared in this checkout. In a terminal:

```sh
cd /home/blackbox/nostr-relay
./relay
```

It listens on **`ws://127.0.0.1:7788/`**. Stop with Ctrl+C. Run the same
command to resume with the same LMDB database in `data/`. The first start
creates an empty database. Nothing connects to, replaces or synchronizes
with the development relays on 7777 and 17879.

Check from another terminal:

```sh
curl -fsS -H 'Accept: application/nostr+json' http://127.0.0.1:7788/ | python3 -m json.tool
```

Expect `nostr.read-books.org` and NIP-11 limits. For a detached session use
`screen -dmS market-relay ./relay` **instead of** the foreground command.
Reattach with `screen -r market-relay`. Do not run two instances on the same database.

With the sibling LocalPleb checkout, run its optional read-only check:

```sh
cd /home/blackbox/localplebKMP
./gradlew :shared:checkMarketRelay
```

It checks the new endpoint and a sample of product signatures without
switching Android or Wasm away from their current relay.

## Optional local test catalog

Only on a private development instance, while the relay is running:

```sh
cd /home/blackbox/nostr-relay
python3 seed.py ../localplebKMP/.gradle/local-rehearsal/catalog.jsonl
../localplebKMP/.gradle/nak-v0.23.0 req -k 30018 -l 600 ws://127.0.0.1:7788 | wc -l
```

The helper submits the original signed stalls and products over WebSocket.
It does not sign, forward private events, copy ratings or change the source.
The current test catalog has 21 stalls and 210 products. The helper requires
`python3-websockets`. Don't seed a public server with rehearsal listings.

## New machine (Debian/Ubuntu, 64-bit)

The binary, database and local settings are not committed. Install the
dependencies and build the pinned upstream revision as an ordinary user:

```sh
sudo apt update
sudo apt install -y git ca-certificates g++ make perl pkg-config libssl-dev \
  zlib1g-dev liblmdb-dev libflatbuffers-dev flatbuffers-compiler \
  libsecp256k1-dev libzstd-dev python3 python3-websockets
./build.sh
./relay
```

`JOBS=1 ./build.sh` reduces memory pressure. Source and build products stay
in `.build/` and `bin/`. Review `build.sh` before changing the upstream commit.

## Write policy

Reads are public. strfry verifies event IDs and signatures. `policy.py`
filters WebSocket writes:

| Kind | Policy |
| --- | --- |
| 30017 / 30018 | Stalls and products with matching `d` and JSON `id` |
| 5 | Listing deletion requests with a marketplace `k` and `a` or `e` target |
| 10050 | Public inbox discovery, empty content and secure relay URLs |
| All other kinds | Rejected, including 1059 gift wraps, private escrow and 30382 test scores |

By default any seller can publish. To restrict listings and deletions, put
one lowercase 64-character hex **public** key per line in `sellers.allow`.
An empty file closes seller writes. Inbox announcements are not restricted
to sellers. Use a separate inbox relay for messaging. No AUTH or mining
is required. The policy filters kinds, not sensitive text in public fields.
Do not import arbitrary files with `strfry import`; direct database tools
are outside the network write policy.

## Public deployment

Keep the backend on loopback. Point a domain's DNS to your host, open
ports 80/443 for a TLS reverse proxy and use a dedicated hostname. Example
Caddy site, replacing the hostname:

```caddyfile
market.example.org {
    reverse_proxy 127.0.0.1:7788
}
```

Check the HTTPS endpoint with the NIP-11 curl command and test WebSocket
reads at `wss://market.example.org/`. Only when ready, use the **Marketplace**
role in LocalPleb's relay settings, not **Private inbox**. Starting the
server does not change the app. Before opening writes, review seller access,
apply connection and abuse limits, and plan disk monitoring and backups.
For a simple backup stop the relay and copy the full `data/` directory.

## Isolated smoke test

With `nak` v0.23.0 on PATH, run `python3 smoke.py`. On the development host:

```sh
NAK_BIN="$HOME/localplebKMP/.gradle/nak-v0.23.0" python3 smoke.py
```

This starts and stops a temporary instance on a random loopback port. It
checks NIP-11, signed writes, seller restrictions, rejected private events,
persistence across restart and a signed deletion request.
