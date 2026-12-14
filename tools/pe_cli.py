"""Dev CLI for the Platinum Elite protocol client.

Run with ``uv run python tools/pe_cli.py <command>``. Never prints secrets.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import aiohttp  # noqa: E402

from custom_components.platinum_elite.api import (  # noqa: E402
    Credentials,
    PlatinumEliteClient,
    PlatinumEliteError,
    create_user,
)
from custom_components.platinum_elite.api.const import (  # noqa: E402
    SHADOW_NAMES,
    mobile_wildcard_topic,
)

SECRETS_DIR = ROOT / ".secrets"
CREDS_FILE = SECRETS_DIR / "credentials.json"
_LOGGER = logging.getLogger("pe_cli")


def load_credentials() -> Credentials | None:
    if not CREDS_FILE.exists():
        return None
    return Credentials.from_dict(json.loads(CREDS_FILE.read_text()))


def save_credentials(creds: Credentials) -> None:
    SECRETS_DIR.mkdir(mode=0o700, exist_ok=True)
    SECRETS_DIR.chmod(0o700)
    fd = os.open(CREDS_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        json.dump(creds.to_dict(), fh, indent=2)
    CREDS_FILE.chmod(0o600)


def require_credentials(*, paired: bool = False) -> Credentials:
    creds = load_credentials()
    if creds is None:
        sys.exit("No credentials file; run `login-test` first.")
    if paired and not creds.thing_name:
        sys.exit("Not paired; run `pair CODE` first.")
    return creds


async def cmd_login_test(args: argparse.Namespace) -> None:
    creds = load_credentials()
    if creds is None:
        print("No credentials file; creating a new Cognito user...")
        username, password = await create_user()
        creds = Credentials(username=username, password=password)
        save_credentials(creds)
        print(f"Created user {username}, saved to {CREDS_FILE}")
    async with aiohttp.ClientSession() as session:
        client = PlatinumEliteClient(session, creds)
        async with client:
            save_credentials(creds)  # captures identity_id
            print(f"Connected. identity_id={creds.identity_id}")
            print(json.dumps(await client.list_tablets(), indent=2))


async def cmd_pair(args: argparse.Namespace) -> None:
    creds = require_credentials()
    async with (
        aiohttp.ClientSession() as session,
        PlatinumEliteClient(session, creds) as client,
    ):
        await client.pair(args.code)
        save_credentials(creds)
        print(f"Paired: thing={creds.thing_name} serial={creds.serial}")


def _ensure_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


async def cmd_dump(args: argparse.Namespace) -> None:
    creds = require_credentials(paired=True)
    out = _ensure_dir(Path(args.out))
    async with (
        aiohttp.ClientSession() as session,
        PlatinumEliteClient(session, creds) as client,
    ):
        for name in SHADOW_NAMES:
            shadow = await client.get_shadow(name)
            path = out / f"{name}.json"
            path.write_text(json.dumps(shadow, indent=2, sort_keys=True) + "\n")
            print(f"wrote {path}")


def _print_message(topic: str, payload: Any) -> None:
    stamp = datetime.now().isoformat(timespec="milliseconds")
    body = (
        json.dumps(payload, indent=2, sort_keys=True)
        if not isinstance(payload, str)
        else payload
    )
    print(f"[{stamp}] {topic}\n{body}\n", flush=True)


async def cmd_watch(args: argparse.Namespace) -> None:
    creds = require_credentials(paired=True)
    async with (
        aiohttp.ClientSession() as session,
        PlatinumEliteClient(session, creds) as client,
    ):
        client.add_handler("#", _print_message)
        await client.subscribe(mobile_wildcard_topic(creds.username))
        await client.subscribe_shadows(lambda *_: None, include_documents=True)
        print("Watching; Ctrl-C to stop.", flush=True)
        await asyncio.Event().wait()


async def cmd_publish(args: argparse.Namespace) -> None:
    creds = require_credentials()
    payload = json.loads(args.json)
    async with (
        aiohttp.ClientSession() as session,
        PlatinumEliteClient(session, creds) as client,
    ):
        client.add_handler("#", _print_message)
        await client.publish(args.topic, payload)
        await asyncio.sleep(args.wait)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-v", "--verbose", action="store_true", help="debug logging")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("login-test", help="full chain without a tablet").set_defaults(
        func=cmd_login_test
    )
    p = sub.add_parser("pair", help="pair with a tablet code")
    p.add_argument("code")
    p.set_defaults(func=cmd_pair)
    p = sub.add_parser("dump", help="write all shadows to JSON files")
    # Raw dumps may hold personal data, so keep them gitignored; sanitised copies
    # go into tests/fixtures/ by hand.
    p.add_argument("--out", default=str(SECRETS_DIR / "shadows"))
    p.set_defaults(func=cmd_dump)
    sub.add_parser("watch", help="print every MQTT message").set_defaults(
        func=cmd_watch
    )
    p = sub.add_parser("publish", help="raw publish")
    p.add_argument("topic")
    p.add_argument("json", help="JSON payload")
    p.add_argument("--wait", type=float, default=3.0, help="seconds to listen after")
    p.set_defaults(func=cmd_publish)
    return parser


def main() -> None:
    args = build_parser().parse_args()
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    # Keep third-party chatter (which may include request details) quiet.
    for noisy in ("botocore", "urllib3", "asyncio", "paho"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    try:
        asyncio.run(args.func(args))
    except KeyboardInterrupt:
        pass
    except PlatinumEliteError as err:
        sys.exit(f"error: {err}")


if __name__ == "__main__":
    main()
