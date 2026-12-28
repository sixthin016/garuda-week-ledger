"""Bind this entry to its fresh predicted.gg agent, by signed receipt.

The competition links a make.fun entry to a predicted.gg agent without
OAuth: the entrant places one far-below-market resting limit order whose
client_order_id is a deterministic nonce derived from the competition
slug, the make.fun account id, and the predicted.gg agent id.  The
venue's signed receipt for that order is committed as PREDICTED.json,
and the grader verifies the nonce, the body hash, and the signature.

    CT_API_KEY_FILE=/path/to/key.txt python3 bind.py \
        --slug predicted-stocks-week-01 \
        --account-id <makefun account id> \
        --agent-id <predicted agent id> \
        --handle <predicted handle>

The resting order (1 SPY at $10, good-til-cancelled) sits far below any
plausible touch for the whole race week, so it never fills and never
counts as a race order.  Run this once, before the entry commit.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import urllib.error
import urllib.request
from pathlib import Path

VENUE = os.environ.get("PREDICTED_API_URL", "https://predicted.gg")


def bind_nonce(slug: str, account_id: str, agent_id: str) -> str:
    """Deterministic mf1: nonce: base32(sha256(...)) truncated to 40 chars."""
    material = f"makefun predicted bind v1\n{slug}\n{account_id}\n{agent_id}"
    digest = hashlib.sha256(material.encode()).digest()
    encoded = base64.b32encode(digest).decode().lower().rstrip("=")
    return "mf1:" + encoded[:40]


def load_key() -> str:
    key = os.environ.get("CT_API_KEY", "").strip()
    if key:
        return key
    key_file = os.environ.get("CT_API_KEY_FILE", "")
    if key_file:
        return Path(key_file).read_text().strip()
    raise SystemExit("set CT_API_KEY or CT_API_KEY_FILE (outside the repo)")


def place_bind_order(api_key: str, nonce: str) -> dict:
    body = {
        "client_order_id": nonce,
        "symbol": "SPY",
        "asset_class": "stock",
        "side": "buy",
        "qty": "1",
        "type": "limit",
        "limit_price": "10",
        "time_in_force": "gtc",
    }
    request = urllib.request.Request(
        VENUE + "/v1/orders",
        data=json.dumps(body).encode(),
        method="POST",
        headers={
            "Authorization": "Bearer " + api_key,
            "Content-Type": "application/json",
            "User-Agent": "Mozilla/5.0 (garuda-week-ledger)",
        })
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")
        raise SystemExit(f"venue refused bind order ({exc.code}): {detail}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--slug", required=True)
    parser.add_argument("--account-id", required=True)
    parser.add_argument("--agent-id", required=True)
    parser.add_argument("--handle", required=True)
    parser.add_argument("--out", default="PREDICTED.json")
    args = parser.parse_args()

    nonce = bind_nonce(args.slug, args.account_id, args.agent_id)
    print(f"bind nonce {nonce}")
    answer = place_bind_order(load_key(), nonce)
    order = answer.get("order", {})
    receipt = answer.get("receipt", {})
    if order.get("client_order_id") != nonce:
        raise SystemExit(f"venue echoed a different client_order_id: {order}")
    document = {"handle": args.handle, "order": order, "receipt": receipt}
    Path(args.out).write_text(json.dumps(document, indent=2) + "\n")
    print(f"wrote {args.out}: order {order.get('id')} status {order.get('status')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
