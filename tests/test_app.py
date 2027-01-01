"""The app in a browser, at its real address; GitHub and the relay are played by the test, nothing leaves the machine."""
from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
from urllib.parse import unquote, urlparse

import pytest
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).parents[1]
APP = "https://www.monperrus.net/martin/superapp/"
RELAY = "https://www.monperrus.net/martin/superapp-luj.py"
TYPES = {".html": "text/html", ".js": "application/javascript", ".svg": "image/svg+xml"}


def sha(data):
    return hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()


class World:
    def __init__(self):
        self.repo, self.puts, self.relay, self.polls, self.posts = {}, [], [], 0, []

    def handle(self, route):
        request = route.request
        url, path = request.url, unquote(urlparse(request.url).path)
        if url.startswith(APP):
            file = ROOT / (path.removeprefix("/martin/superapp/") or "-")
            if not file.is_file():  # the server has no index for a directory
                return route.fulfill(status=404)
            return route.fulfill(body=file.read_bytes(), content_type=TYPES.get(file.suffix, "application/json"))
        if url.startswith(RELAY):
            if request.method == "POST":
                self.posts.append((request.headers.get("authorization"), request.post_data_json))
            else:
                self.polls += 1
            status, body = self.relay.pop(0)
            return route.fulfill(status=status, body=json.dumps(body), content_type="application/json")
        if "/git/trees/" in url:
            tree = [{"path": p, "type": "blob", "sha": sha(d)} for p, d in self.repo.items()]
            return self.json(route, {"tree": tree, "truncated": False})
        if "/contents/" in url and request.method == "PUT":
            name, body = path.split("/contents/")[1], request.post_data_json
            if name in self.repo and body.get("sha") != sha(self.repo[name]):
                return self.json(route, {"message": "conflict"}, 409)
            self.repo[name] = base64.b64decode(body["content"])
            self.puts.append(name)
            return self.json(route, {"content": {"sha": sha(self.repo[name])}})
        return route.abort()

    @staticmethod
    def json(route, body, status=200):
        route.fulfill(status=status, body=json.dumps(body), content_type="application/json",
                      headers={"access-control-allow-origin": "*", "access-control-allow-headers": "*",
                               "access-control-allow-methods": "*"})


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=os.environ.get("CHROME"))
        yield b
        b.close()


@pytest.fixture
def app(browser):
    context = browser.new_context(service_workers="block")
    world = World()
    context.route("**/*", world.handle)
    page = context.new_page()
    page.goto(APP + "index.html")
    page.evaluate("localStorage.setItem('github_token', 't')")
    page.wait_for_function("!document.getElementById('send-btn').disabled")
    yield page, world
    context.close()


def put_tab(page, tab):
    page.evaluate("""async tab => { const all = getTabs(), i = all.findIndex(t => t.id === tab.id), old = all[i] || null;
      if (i < 0) all.push(tab); else all[i] = tab; await commitTabMutation(all, tab, 'a prompt', old, tab); }""", tab)


def save(page):
    return page.evaluate("saveTabsToGithub()")


def test_a_change_is_saved_without_asking(app):
    page, world = app
    put_tab(page, {"id": "todo", "label": "Todo", "html": "<p>é1</p>"})
    page.wait_for_timeout(4500)  # the delay of the autosave is 3 s
    assert world.repo == {"todo/index.html": "<p>é1</p>".encode()}
    put_tab(page, {"id": "todo", "label": "Todo", "html": "<p>2</p>"})
    save(page)
    assert world.repo["todo/index.html"] == b"<p>2</p>"
    save(page)
    assert len(world.puts) == 2  # nothing new, no commit


def test_all_files_of_an_imported_app_are_saved(app):
    page, world = app
    data = bytes(range(256)) * 300
    put_tab(page, {"id": "pwa", "label": "P", "html": "x", "project": {"projectId": "1", "entryPath": "index.html",
            "files": {"assets/a b.png-2": {"base64": base64.b64encode(data).decode(), "type": "image/png"}}}})
    save(page)
    assert world.repo == {"pwa/index.html": b"x", "pwa/assets/a b.png-2": data}


def test_a_version_made_elsewhere_is_never_replaced(app):
    page, world = app
    world.repo["mail/index.html"] = b"desktop"
    put_tab(page, {"id": "mail", "label": "M", "html": "phone"})
    assert save(page)["conflicts"] == ["mail/index.html"]
    world.repo["mail/index.html"] = b"phone"  # settled: the same on both sides
    assert save(page) == {"saved": [], "conflicts": []}
    put_tab(page, {"id": "mail", "label": "M", "html": "phone 2"})
    assert save(page)["saved"] == ["mail/index.html"]
    world.repo["mail/index.html"] = b"desktop 2"
    assert save(page) == {"saved": [], "conflicts": []}  # nothing changed here
    put_tab(page, {"id": "mail", "label": "M", "html": "phone 3"})
    assert save(page)["conflicts"] == ["mail/index.html"]
    assert world.repo["mail/index.html"] == b"desktop 2"


def test_a_failed_save_is_tried_again(app):
    page, world = app
    page.evaluate("window.realFetch = window.fetch; window.fetch = async () => { throw new TypeError('no network'); }; 1")
    put_tab(page, {"id": "todo", "label": "Todo", "html": "1"})
    page.wait_for_timeout(3500)
    assert world.repo == {}
    page.evaluate("window.fetch = window.realFetch; document.dispatchEvent(new Event('visibilitychange')); 1")  # back to the app
    page.wait_for_timeout(3500)
    assert world.repo == {"todo/index.html": b"1"}
    page.evaluate("window.fetch = async () => { throw new TypeError('no network'); }; window.delays = []; const real = window.setTimeout; window.setTimeout = (f, ms) => { delays.push(ms); return real(f, ms); }; 1")
    put_tab(page, {"id": "todo", "label": "Todo", "html": "2"})
    page.wait_for_timeout(3500)
    assert 300000 in page.evaluate("delays")  # and without leaving the app


@pytest.mark.parametrize("change", ["set_tab", "update_tab", "set_tab_file", "paste", "restore"])
def test_every_way_to_change_a_tab_is_saved(app, change):
    page, world = app
    put_tab(page, {"id": "t", "label": "T", "html": "<p>1</p>"})
    page.wait_for_timeout(3500)
    call = lambda tool, params: page.evaluate("([tool, params]) => executeToolCall({ tool, params })", [tool, params])
    if change == "set_tab":
        call("set_tab", {"id": "t", "label": "T", "html": "<p>2</p>"})
    elif change == "update_tab":
        call("update_tab", {"tab_id": "t", "old_text": "1", "new_text": "2"})
    elif change == "set_tab_file":
        put_tab(page, {"id": "t", "label": "T", "html": "<p>1</p>", "project": {"projectId": "1", "entryPath": "index.html", "files": {}}})
        call("set_tab_file", {"tab_id": "t", "path": "index.html", "content": "<p>2</p>", "mime_type": "text/html"})
    elif change == "paste":
        put_tab(page, {"id": "t", "label": "T", "html": "<p>2</p>", "shared": True, "trusted": True})
    else:
        put_tab(page, {"id": "t", "label": "T", "html": "<p>3</p>"})
        page.wait_for_timeout(3500)
        page.on("dialog", lambda d: d.accept())
        page.evaluate("restoreTabSnapshot(getHistory().find(e => e.tab.html === '<p>1</p>').historyId)")
        page.wait_for_timeout(3500)
        assert world.repo["t/index.html"] == b"<p>1</p>"
        return
    page.wait_for_timeout(3500)
    assert world.repo["t/index.html"] == b"<p>2</p>", world.repo


def test_no_token_no_request(app):
    page, world = app
    page.evaluate("localStorage.removeItem('github_token')")
    put_tab(page, {"id": "todo", "label": "Todo", "html": "1"})
    assert save(page) == {"saved": [], "conflicts": []} and world.repo == {}


def configure(page):
    page.evaluate("""url => { document.getElementById('api-key-input').value = 'k';
      document.getElementById('model-select').value = 'deepseek-v4.1-flash'; selectApiUrl(url); saveSettings(); }""", RELAY)


def test_relay_is_polled(app):
    page, world = app
    configure(page)
    done = {"choices": [{"message": {"content": "hi"}, "finish_reason": "stop"}]}
    world.relay = [(202, {"job": "j"}), (202, {"job": "j"}), (200, done)]
    assert page.evaluate("callLLM()") == {"content": "hi", "tool_calls": [], "finish_reason": "stop"}
    assert world.polls == 2 and world.posts[0][0] == "Bearer k"
    assert world.posts[0][1]["model"] == "deepseek-v4.1-flash"


def test_relay_error_is_shown(app):
    page, world = app
    configure(page)
    world.relay = [(202, {"job": "j"}), (401, {"error": {"message": "bad key"}})]
    assert page.evaluate("callLLM()") is None
    assert "API error 401" in page.inner_text("#messages")


def test_cancel_while_polling(app):
    page, world = app
    configure(page)
    world.relay = [(202, {"job": "j"})] * 20
    assert page.evaluate("(() => { const r = callLLM(); setTimeout(() => abortController.abort(), 500); return r; })()") is None
    assert "Cancelled" in page.inner_text("#messages")


def test_works_offline_and_caches_nothing_of_the_relay(browser):
    context = browser.new_context()
    world = World()
    context.route("**/*", world.handle)
    page = context.new_page()
    page.goto(APP + "index.html")
    page.evaluate("navigator.serviceWorker.ready.then(() => 1)")
    page.wait_for_function("navigator.serviceWorker.controller")
    world.relay = [(200, {})]
    page.evaluate("url => fetch(url + '?job=x').then(r => r.status)", RELAY)
    urls = page.evaluate("""async () => { const out = []; for (const name of await caches.keys())
      for (const r of await (await caches.open(name)).keys()) out.push(r.url); return out; }""")
    assert APP + "index.html" in urls and not [u for u in urls if not u.startswith(APP)]
    context.close()
