#!/usr/bin/python3
"""Server side of the Super Webapp: relay to inference.luj.fr, which refuses calls from web pages (no CORS), and install.

CGI, deployed as https://www.monperrus.net/martin/superapp-luj.py. The gateway kills a script after 30 s and a
completion may take minutes, so the call is made by a detached process and the page polls:

  POST <chat completion request>, with Authorization: Bearer KEY   -> 202 {"job": ID}
  GET ?job=ID   -> 202 {"job": ID} while it runs, then the status and the body of inference.luj.fr

The caller brings the key. It goes to the detached process through a pipe and is never written.
Answers are kept for an hour, so that one lost on a mobile network can be asked for again.

  POST ?install {"files": {NAME: TEXT}}, with Authorization: Bearer <GitHub Actions OIDC token>   -> 200 {"changed": [NAME]}

puts a new version of the app live, in superapp/ beside this file. Only the CI of main of this repository can: the token
must satisfy the rule under which this very file is deployed (_endpoint_sources.py, on the server).
"""
from __future__ import annotations

import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from http import HTTPStatus
from pathlib import Path

UPSTREAM = os.environ.get("SUPERAPP_LUJ_UPSTREAM", "https://inference.luj.fr/v1/chat/completions")
JOBS = Path(os.environ.get("SUPERAPP_LUJ_JOBS", "/home/www-data/.cache/superapp-luj"))
MAX_BODY = 8_000_000
MAX_RUNNING = 8
MAX_SECONDS = 900
KEEP_SECONDS = 3600
APP = Path(os.environ.get("SUPERAPP_DIR", Path(__file__).resolve().parent / "superapp"))
APP_FILES = {"index.html", "manifest.webmanifest", "service-worker.js", "icons/icon.svg"}
JOB_RE = re.compile(r"[A-Za-z0-9_-]{32}")


def error(message: str) -> bytes:
    return json.dumps({"error": {"message": message}}).encode()


def reply(status: int, body: bytes) -> None:
    head = f"Status: {status} {HTTPStatus(status).phrase}\nContent-Type: application/json\nCache-Control: no-store\n\n"
    sys.stdout.buffer.write(head.encode() + body)


def running() -> int:
    """Remove what is too old, and count the calls in progress."""
    count, now = 0, time.time()
    for path in JOBS.iterdir():
        try:
            age = now - path.stat().st_mtime
            if age > KEEP_SECONDS:
                path.unlink()
            elif path.suffix == ".run" and age < MAX_SECONDS:
                count += 1
        except FileNotFoundError:
            pass
    return count


def start() -> None:
    authorization = os.environ.get("HTTP_AUTHORIZATION", "")
    if not authorization.startswith("Bearer ") or "\n" in authorization:
        return reply(401, error("Authorization: Bearer KEY is missing"))
    body = sys.stdin.buffer.read(MAX_BODY + 1)
    if len(body) > MAX_BODY:
        return reply(413, error(f"The request is larger than {MAX_BODY} bytes"))
    try:
        if not isinstance(json.loads(body), dict):
            raise ValueError
    except ValueError:
        return reply(400, error("The body is not a JSON object"))
    JOBS.mkdir(mode=0o700, parents=True, exist_ok=True)
    if running() >= MAX_RUNNING:
        return reply(429, error("Too many calls in progress"))
    job = secrets.token_urlsafe(24)
    (JOBS / f"{job}.run").touch(mode=0o600)
    worker = subprocess.Popen([sys.executable, os.path.abspath(__file__), "--worker", job], stdin=subprocess.PIPE,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    assert worker.stdin is not None
    worker.stdin.write(authorization.encode() + b"\n" + body)
    worker.stdin.close()
    reply(202, json.dumps({"job": job}).encode())


def install() -> None:
    import _endpoint_sources as sources  # beside this file on the server

    scheme, _, token = os.environ.get("HTTP_AUTHORIZATION", "").partition(" ")
    try:
        if scheme != "Bearer":
            raise sources.Refused("401", "Authorization: Bearer <GitHub Actions OIDC token> is missing", "")
        sources.check("superapp-luj", sources.claims_of(token.strip()))
    except sources.Refused as refused:
        return reply(int(refused.status), error(f"{refused.message}. {refused.fix}"))
    try:
        files = json.loads(sys.stdin.buffer.read(MAX_BODY))["files"]
        if set(files) != APP_FILES or not all(isinstance(text, str) and text for text in files.values()):
            raise ValueError
    except (ValueError, KeyError, TypeError):
        return reply(400, error(f"The files must be these, none empty: {', '.join(sorted(APP_FILES))}"))
    changed = []
    for name in sorted(files):
        target, data = APP / name, files[name].encode()
        if target.exists() and target.read_bytes() == data:
            continue
        with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".new-", delete=False) as new:
            new.write(data)
        os.chmod(new.name, 0o644)
        os.replace(new.name, target)  # a visitor gets the old file or the new one, whole
        changed.append(name)
    reply(200, json.dumps({"changed": changed}).encode())


def work(job: str) -> None:
    authorization, body = sys.stdin.buffer.read().split(b"\n", 1)
    request = urllib.request.Request(UPSTREAM, data=body, headers={
        "Authorization": authorization.decode(), "Content-Type": "application/json", "User-Agent": "superapp-relay"})
    try:
        with urllib.request.urlopen(request, timeout=MAX_SECONDS - 30) as response:
            status, answer = response.status, response.read()
    except urllib.error.HTTPError as exc:
        status, answer = exc.code, exc.read()
    except Exception as exc:  # the page must learn of any failure: nobody else waits for this process
        status, answer = 502, error(f"inference.luj.fr: {exc}")
    new = JOBS / f"{job}.new"
    with open(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as file:
        file.write(f"{status}\n".encode() + answer)
    new.rename(JOBS / f"{job}.done")
    (JOBS / f"{job}.run").unlink(missing_ok=True)


def poll() -> None:
    job = urllib.parse.parse_qs(os.environ.get("QUERY_STRING", "")).get("job", [""])[0]
    if not JOB_RE.fullmatch(job):
        return reply(400, error("POST a chat completion request, or GET ?job=ID"))
    # .run is looked at first: it goes after .done has come, so a job is never in neither
    try:
        age = time.time() - (JOBS / f"{job}.run").stat().st_mtime
    except FileNotFoundError:
        age = None
    try:
        status, answer = (JOBS / f"{job}.done").read_bytes().split(b"\n", 1)
        return reply(int(status), answer)
    except FileNotFoundError:
        pass
    if age is None:
        return reply(404, error("No such job"))
    if age > MAX_SECONDS:
        return reply(504, error("inference.luj.fr did not answer in time"))
    reply(202, json.dumps({"job": job}).encode())


if __name__ == "__main__":
    if sys.argv[1:2] == ["--worker"]:
        work(sys.argv[2])
    elif os.environ.get("REQUEST_METHOD") == "POST" and os.environ.get("QUERY_STRING") == "install":
        install()
    elif os.environ.get("REQUEST_METHOD") == "POST":
        start()
    else:
        poll()
