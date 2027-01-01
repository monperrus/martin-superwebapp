"""The relay, run as the gateway runs it (CGI), against a fake inference server."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "server" / "superapp-luj.py"
PORT = int(os.environ.get("TEST_PORT", "0"))


class Upstream(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        good = self.headers["Authorization"] == "Bearer good"
        time.sleep(body.get("sleep", 0))
        answer = json.dumps({"echo": len(body.get("text", ""))} if good else {"error": "bad key"}).encode()
        self.send_response(200 if good else 401)
        self.send_header("Content-Length", str(len(answer)))
        self.end_headers()
        self.wfile.write(answer)

    def log_message(self, *args):
        pass


@pytest.fixture(scope="module")
def upstream():
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Upstream)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/"
    server.shutdown()


@pytest.fixture
def call(upstream, tmp_path):
    def run(method, query="", body=b"", key="good"):
        env = {"REQUEST_METHOD": method, "QUERY_STRING": query, "SUPERAPP_LUJ_UPSTREAM": upstream,
               "SUPERAPP_LUJ_JOBS": str(tmp_path / "jobs"), "no_proxy": "127.0.0.1"}
        if key:
            env["HTTP_AUTHORIZATION"] = f"Bearer {key}"
        out = subprocess.run([sys.executable, SCRIPT], input=body, env=env, capture_output=True, timeout=5, check=True)
        head, answer = out.stdout.split(b"\n\n", 1)
        return int(head.split()[1]), json.loads(answer)
    run.jobs = tmp_path / "jobs"
    return run


def finish(call, job):
    for _ in range(50):
        status, answer = call("GET", f"job={job}")
        if status != 202:
            return status, answer
        time.sleep(0.1)
    raise AssertionError("still running")


def test_answer_comes_by_polling_and_can_be_read_twice(call):
    began = time.time()
    status, answer = call("POST", body=json.dumps({"sleep": 1.5, "text": "x" * 300_000}).encode())
    assert status == 202 and time.time() - began < 1.2  # did not wait for the completion
    assert call("GET", f"job={answer['job']}")[0] == 202
    assert finish(call, answer["job"]) == (200, {"echo": 300_000})
    assert finish(call, answer["job"]) == (200, {"echo": 300_000})


def test_upstream_error_is_passed_on(call):
    _, answer = call("POST", body=b"{}", key="wrong")
    assert finish(call, answer["job"]) == (401, {"error": "bad key"})


def test_key_is_never_written(call):
    _, answer = call("POST", body=b'{"text": "a"}', key="good")
    finish(call, answer["job"])
    assert all(b"good" not in p.read_bytes() for p in call.jobs.iterdir())
    assert all(p.stat().st_mode & 0o077 == 0 for p in [call.jobs, *call.jobs.iterdir()])


@pytest.mark.parametrize("query", ["", "job=", "job=../../etc/passwd", "job=" + "a" * 31])
def test_bad_job(call, query):
    assert call("GET", query)[0] == 400


def test_refusals(call):
    assert call("GET", "job=" + "a" * 32)[0] == 404
    assert call("POST", body=b"{}", key=None)[0] == 401
    assert call("POST", body=b"[]")[0] == 400
    assert call("POST", body=b'"' + b"x" * 8_000_000 + b'"')[0] == 413


def test_limit_and_cleanup(call):
    call.jobs.mkdir(mode=0o700)
    for i in range(8):
        (call.jobs / f"{i:032}.run").touch()
    old = call.jobs / ("b" * 32 + ".done")
    old.touch()
    os.utime(old, (time.time() - 4000,) * 2)
    assert call("POST", body=b"{}")[0] == 429
    assert not old.exists()
    os.utime(call.jobs / f"{0:032}.run", (time.time() - 1000,) * 2)
    assert call("GET", f"job={0:032}")[0] == 504
    assert call("POST", body=b"{}")[0] == 202


NAMES = ("index.html", "manifest.webmanifest", "service-worker.js", "icons/icon.svg")
SOURCES = """
class Refused(Exception):
    def __init__(self, status, message, fix):
        self.status, self.message, self.fix = status, message, fix
def claims_of(token):
    if token == "forged": raise Refused("401", "not signed by GitHub", "")
    return token
def check(name, claims):
    if (name, claims) != ("superapp-luj", "main"): raise Refused("403", "not this branch", "")
"""


@pytest.fixture
def install(tmp_path):
    (tmp_path / "_endpoint_sources.py").write_text(SOURCES)
    app = tmp_path / "superapp"
    (app / "icons").mkdir(parents=True)
    for name in NAMES:
        (app / name).write_text("old")

    def run(files, authorization="Bearer main"):
        env = {"REQUEST_METHOD": "POST", "QUERY_STRING": "install", "SUPERAPP_DIR": str(app), "PYTHONPATH": str(tmp_path),
               "HTTP_AUTHORIZATION": authorization}
        out = subprocess.run([sys.executable, SCRIPT], input=json.dumps({"files": files}).encode(), env=env, capture_output=True,
                             timeout=5, check=True)
        head, answer = out.stdout.split(b"\n\n", 1)
        return int(head.split()[1]), json.loads(answer), {name: (app / name).read_text() for name in NAMES}
    run.app = app
    return run


OLD = dict.fromkeys(NAMES, "old")
NEW = {**OLD, "index.html": "né"}


def test_install(install):
    assert install(NEW) == (200, {"changed": ["index.html"]}, NEW)
    assert install(NEW)[1] == {"changed": []}
    assert (install.app / "index.html").stat().st_mode & 0o777 == 0o644
    assert sorted(p.name for p in install.app.iterdir()) == ["icons", "index.html", "manifest.webmanifest", "service-worker.js"]


@pytest.mark.parametrize("authorization, status", [("", 401), ("Basic main", 401), ("Bearer forged", 401), ("Bearer other", 403)])
def test_only_the_ci_of_main_installs(install, authorization, status):
    answer = install(NEW, authorization)
    assert (answer[0], answer[2]) == (status, OLD)


@pytest.mark.parametrize("files", [{}, {"index.html": "x"}, {**NEW, "../x.py": "x"}, {**NEW, "index.html": ""}, {**NEW, "index.html": 1}, None])
def test_only_the_whole_app_is_installed(install, files):
    answer = install(files)
    assert (answer[0], answer[2]) == (400, OLD)
