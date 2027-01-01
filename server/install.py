"""Put the app of this checkout live at https://www.monperrus.net/martin/superapp/ and check it, from a GitHub Actions job.

No secret: the job proves which repository and branch it runs for with GitHub's OIDC token (`permissions: id-token: write`).
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).parents[1]
SITE = "https://www.monperrus.net/martin/"
AUDIENCE = "https://api.monperrus.com/deploy"
FILES = ("index.html", "manifest.webmanifest", "service-worker.js", "icons/icon.svg")


def call(url: str, token: str = "", body: object = None) -> bytes:
    headers = {"User-Agent": "superapp-install", **({"Authorization": f"Bearer {token}"} if token else {})}
    data = None if body is None else json.dumps(body).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=headers), timeout=60) as response:
            return response.read()
    except urllib.error.HTTPError as exc:
        sys.exit(f"{url.split('?')[0]}: {exc.code} {exc.read().decode(errors='replace')}")


if __name__ == "__main__":
    ask = f"{os.environ['ACTIONS_ID_TOKEN_REQUEST_URL']}&audience={urllib.parse.quote(AUDIENCE, safe='')}"
    token = json.loads(call(ask, os.environ["ACTIONS_ID_TOKEN_REQUEST_TOKEN"]))["value"]
    files = {name: (ROOT / name).read_text(encoding="utf-8") for name in FILES}
    print(call(f"{SITE}superapp-luj.py?install", token, {"files": files}).decode())
    wrong = [name for name in FILES if call(f"{SITE}superapp/{name}") != (ROOT / name).read_bytes()]
    sys.exit(f"not live: {', '.join(wrong)}" if wrong else 0)
