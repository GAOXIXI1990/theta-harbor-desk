"""Sandbox entrypoint for Theta Harbor Desk.

The make.fun grader runs this offline with no secrets. All it may do
is sanity-check the bind receipt committed beside it and copy that
file into the output directory the harness names. The live options
bot is python/strategy.py and runs on the entrant's own machine.
"""

import json
import os
import re
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BIND_FILE = HERE / "PREDICTED.json"
NONCE_SHAPE = re.compile(r"^mf1:[a-z2-7]{40}$")


def load_bind(path):
    """Parse PREDICTED.json and reject anything intake would reject."""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SystemExit("unreadable PREDICTED.json: %s" % exc)
    if not isinstance(doc, dict):
        raise SystemExit("PREDICTED.json is not a JSON object")
    handle = doc.get("handle")
    if not isinstance(handle, str) or not handle.strip():
        raise SystemExit("PREDICTED.json has no agent handle")
    order = doc.get("order")
    receipt = doc.get("receipt")
    if not isinstance(order, dict) or not isinstance(receipt, dict):
        raise SystemExit("PREDICTED.json needs order and receipt")
    nonce = order.get("client_order_id")
    if not isinstance(nonce, str) or not NONCE_SHAPE.match(nonce):
        raise SystemExit("bind order nonce is not mf1:<40 base32>")
    if receipt.get("client_order_id") != nonce:
        raise SystemExit("receipt nonce differs from bind order nonce")
    if order.get("symbol") != "BTC-USD":
        raise SystemExit("bind order must rest on BTC-USD")
    if order.get("asset_class") != "crypto":
        raise SystemExit("bind order asset_class must be crypto")
    if str(order.get("limit_price")) != "1":
        raise SystemExit("bind order must rest at limit_price 1")
    if not receipt.get("signature"):
        raise SystemExit("bind receipt carries no signature")
    return doc


def main():
    doc = load_bind(BIND_FILE)
    out_dir = Path(os.environ.get("MAKEFUN_OUTPUT_DIR")
                   or os.environ.get("OUTPUT_DIR") or "/output")
    out_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(BIND_FILE, out_dir / "PREDICTED.json")
    print("theta-harbor-desk handle=%s bind copied to %s"
          % (doc["handle"], out_dir))
    return 0


if __name__ == "__main__":
    sys.exit(main())
