"""Archive signed assertions and handler announcements, never the escrow database."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import tempfile

from policy import PUBLIC_KINDS, allowed


FILTER = json.dumps({"kinds": PUBLIC_KINDS}, separators=(",", ":"))
STRFRY = ["./bin/strfry", "--config=strfry.conf"]


def scan(root, source=None):
    command = [*STRFRY, "scan", FILTER]
    if source:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", source):
            raise ValueError("Expected SSH host alias")
        command = ["ssh", "-T", "-oBatchMode=yes", "-oStrictHostKeyChecking=yes",
                   "-oConnectTimeout=10", source, "cd ~/nostr-relay && " + shlex.join(command)]
    elif not (root / "data" / "data.mdb").is_file():
        raise ValueError("Missing relay database")
    result = subprocess.run(command, cwd=root, capture_output=True, check=True, timeout=120)
    events = [json.loads(row) for row in result.stdout.splitlines()]
    return sorted(events, key=lambda e: e["id"])


def encode(events):
    return b"".join((json.dumps(event, sort_keys=True, separators=(",", ":"),
                                ensure_ascii=False) + "\n").encode() for event in events)


def restore(events, destination):
    """Restore only to a new offline database. strfry import does not call policy.py."""
    if any(e["kind"] not in PUBLIC_KINDS or not allowed(e) for e in events):
        raise ValueError("Event outside approved publisher or metadata policy")
    if len({e["id"] for e in events}) != len(events):
        raise ValueError("Duplicate event")
    destination.mkdir(mode=0o700)
    (destination / "data").mkdir(mode=0o700)
    (destination / "bin").symlink_to(Path("bin").resolve())
    (destination / "strfry.conf").write_text('db = "./data/"\n')
    subprocess.run([*STRFRY, "import"], cwd=destination, input=encode(events),
                   capture_output=True, timeout=120, check=True)
    # Import can succeed while dropping invalid signatures or superseded records.
    if scan(destination) != events:
        raise ValueError("Incomplete restore: do not use this database")


def backup(folder, source=None):
    events = scan(Path.cwd(), source)
    with tempfile.TemporaryDirectory() as work:
        restore(events, Path(work) / "drill")
    data = encode(events)
    folder.mkdir(mode=0o700, exist_ok=True)
    path = folder / (hashlib.sha256(data).hexdigest() + ".jsonl")
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        staged = Path(temp) / "verified"
        with staged.open("xb") as output:
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        try:
            os.link(staged, path)
        except FileExistsError:
            if path.read_bytes() != data:
                raise ValueError("Stored snapshot checksum mismatch")
        pointer = Path(temp) / "latest"
        with pointer.open("x") as output:
            output.write(f"{path.name} {datetime.now(timezone.utc).isoformat()}\n")
            output.flush()
            os.fsync(output.fileno())
        os.replace(pointer, folder / "latest")
        fd = os.open(folder, os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    print(f"Verified {len(events)} signed events: {path.name}")
    return path


def load(path):
    data = path.read_bytes()
    if path.name != hashlib.sha256(data).hexdigest() + ".jsonl":
        raise ValueError("Archive checksum mismatch")
    return [json.loads(row) for row in data.splitlines()]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    save = commands.add_parser("backup")
    save.add_argument("folder", type=Path)
    save.add_argument("--source", help="Pull via SSH instead of reading the local relay")
    drill = commands.add_parser("restore")
    drill.add_argument("archive", type=Path)
    drill.add_argument("destination", type=Path, help="New offline directory (must not exist)")
    args = parser.parse_args()
    os.umask(0o077)
    if args.action == "backup":
        backup(args.folder, args.source)
    else:
        snapshot = load(args.archive)
        restore(snapshot, args.destination)
        print(f"Verified offline restore of {len(snapshot)} signed events")
