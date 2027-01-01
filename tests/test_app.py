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
        self.site: dict[str, bytes] = {}
        self.before_blob, self.damage = None, lambda data: data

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
        if url.startswith("https://site.example/app/"):
            name = path.removeprefix("/app/") or "index.html"
            if name not in self.site:
                return route.fulfill(status=404, headers={"access-control-allow-origin": "*"})
            kind = {**TYPES, ".css": "text/css", ".png": "image/png"}[Path(name).suffix]
            return route.fulfill(body=self.site[name], content_type=kind, headers={"access-control-allow-origin": "*"})
        if "/git/trees/" in url:
            tree = [{"path": p, "type": "blob", "sha": sha(d)} for p, d in self.repo.items()]
            return self.json(route, {"tree": tree, "truncated": False})
        if "/git/blobs/" in url:
            if self.before_blob:
                self.before_blob()
            data = next(d for d in self.repo.values() if sha(d) == path.split("/")[-1])
            return self.json(route, {"encoding": "base64", "content": base64.encodebytes(self.damage(data)).decode()})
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
    context.set_default_timeout(10_000)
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
    return page.evaluate("syncTabsWithGithub()")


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


NOTHING = {"saved": [], "pulled": [], "conflicts": []}


def html(page, tab="t"):
    """Stored on the phone, not only in memory."""
    return page.evaluate("async id => (await loadTabs()).find(t => t.id === id).html", tab)


def agreed(page, world, content="<p>1</p>", **more):
    put_tab(page, {"id": "t", "label": "T", "html": content, **more})
    save(page)
    assert world.repo["t/index.html"] == content.encode()


def shown(page, tab="t"):
    return page.evaluate("id => tabIframes[id].srcdoc", tab)


def test_a_change_in_the_repository_comes_to_the_phone(app):
    page, world = app
    agreed(page, world, shared=True, trusted=True)
    world.repo["t/index.html"] = "<p>\ufeffé2</p>".encode()
    assert save(page) == {**NOTHING, "pulled": ["t/index.html"]}
    assert html(page) == shown(page) == "<p>\ufeffé2</p>"  # never opened: shown at once
    tab = page.evaluate("getTabs()[0]")
    assert (tab["label"], tab["shared"], tab["trusted"]) == ("T", True, True)
    assert page.evaluate("getHistory()[0].prompt") == "Updated from mws_apps"
    assert save(page) == NOTHING and len(world.puts) == 1  # and it does not go back


def test_it_comes_by_itself_when_the_app_is_shown(app):
    page, world = app
    agreed(page, world)
    page.wait_for_timeout(3500)
    world.repo["t/index.html"] = b"<p>2</p>"
    page.evaluate("document.dispatchEvent(new Event('visibilitychange')); 1")
    page.wait_for_timeout(4000)
    assert html(page) == "<p>2</p>"


def test_a_tab_in_use_is_not_reloaded(app):
    page, world = app
    agreed(page, world, "<input id=draft>")
    page.evaluate("activateTab('t')")
    frame = next(f for f in page.frames if f.parent_frame)
    frame.fill("#draft", "my draft")
    world.repo["t/index.html"] = b"<p>2</p>"
    assert save(page)["pulled"] == ["t/index.html"]
    page.evaluate("activateTab('build'); window.dispatchEvent(new Event('focus')); 1")
    page.wait_for_timeout(500)
    assert page.is_hidden("#tab-notice")
    page.evaluate("activateTab('t')")
    assert frame.input_value("#draft") == "my draft" and "new version" in page.inner_text("#tab-notice")
    page.click("text=Load it")
    assert shown(page) == "<p>2</p>" and page.is_hidden("#tab-notice")
    page.evaluate("executeToolCall({ tool: 'update_tab', params: { tab_id: 't', old_text: '2', new_text: '3' } })")
    assert shown(page) == "<p>3</p>" and page.is_hidden("#tab-notice")  # the builder's own changes show at once


def test_a_tab_in_use_in_another_window_is_not_reloaded(app):
    page, world = app
    agreed(page, world, "<input id=draft>")
    other = page.context.new_page()
    other.goto(APP + "index.html")
    other.wait_for_function("!document.getElementById('send-btn').disabled")
    other.evaluate("activateTab('t')")
    frame = next(f for f in other.frames if f.parent_frame)
    frame.fill("#draft", "my draft")
    world.repo["t/index.html"] = b"<p>2</p>"
    save(page)
    other.wait_for_selector("#tab-notice:not([hidden])")
    assert frame.input_value("#draft") == "my draft"


def test_a_window_with_old_tabs_does_not_bring_them_back(app):
    page, world = app
    agreed(page, world)
    old = page.evaluate("getTabs()")
    world.repo["t/index.html"] = b"<p>2</p>"
    save(page)
    page.evaluate("old => { tabs = old; }", old)  # a window that missed the message of the other one
    assert save(page) == NOTHING and world.repo["t/index.html"] == b"<p>2</p>"


@pytest.mark.parametrize("button, kept", [("Keep this one", "phone"), ("Take mws_apps's", "laptop")])
def test_changed_on_both_sides(app, button, kept):
    page, world = app
    agreed(page, world)
    world.repo["t/index.html"] = b"laptop"
    put_tab(page, {"id": "t", "label": "T", "html": "phone"})
    for _ in range(2):  # nothing moves, however often it runs
        assert save(page) == {**NOTHING, "conflicts": ["t/index.html"]}
    assert world.repo["t/index.html"] == b"laptop" and html(page) == "phone"
    assert page.inner_text("#messages").count("Changed both here") == 1
    page.evaluate("activateTab('t')")
    page.click(f"text={button}")
    page.wait_for_selector("#tab-notice", state="hidden")
    page.wait_for_timeout(500)
    assert world.repo["t/index.html"].decode() == html(page) == shown(page) == kept
    assert save(page) == NOTHING
    assert "phone" in page.evaluate("getHistory().map(e => e.tab.html)")


def test_never_agreed_is_a_conflict(app):
    page, world = app
    world.repo["mail/index.html"] = b"desktop"
    put_tab(page, {"id": "mail", "label": "M", "html": "phone"})
    assert save(page)["conflicts"] == ["mail/index.html"]
    world.repo["mail/index.html"] = b"phone"  # settled: the same on both sides
    assert save(page) == NOTHING


def test_an_edit_during_the_download_is_kept(app):
    page, world = app
    agreed(page, world)
    world.repo["t/index.html"] = b"<p>laptop</p>"
    page.evaluate("""() => { const real = window.fetch; window.fetch = async (...a) => { const r = await real(...a);
      if (String(a[0]).includes('/git/blobs/')) { window.fetch = real; const t = { id: 't', label: 'T', html: '<p>phone</p>' }; await commitTabMutation([t], t, 'x', null, t); } return r; }; }""")
    assert save(page) == NOTHING and html(page) == "<p>phone</p>"
    assert save(page)["conflicts"] == ["t/index.html"]


def test_nothing_changes_under_the_builder(app):
    page, world = app
    agreed(page, world)
    world.repo["t/index.html"] = b"<p>2</p>"
    page.evaluate("lockInput()")
    assert save(page) == NOTHING and html(page) == "<p>1</p>"
    page.evaluate("unlockInput()")
    assert save(page)["pulled"] == ["t/index.html"]


@pytest.mark.parametrize("damage, error", [(lambda d: d[:-1], "arrived damaged"), (None, "not UTF-8")])
def test_a_bad_file_is_refused(app, damage, error):
    page, world = app
    agreed(page, world)
    world.repo["t/index.html"] = b"<p>2</p>" if damage else b"\xff\xfe"
    world.damage = damage or world.damage
    with pytest.raises(Exception, match=error):
        save(page)
    assert html(page) == "<p>1</p>"


def test_deletions_and_folders_without_a_tab(app):
    page, world = app
    agreed(page, world)
    del world.repo["t/index.html"]
    world.repo["other/index.html"] = b"x"
    assert save(page) == NOTHING and html(page) == "<p>1</p>"
    assert page.evaluate("getTabs().map(t => t.id)") == ["t"]
    put_tab(page, {"id": "t", "label": "T", "html": "<p>2</p>"})
    assert save(page)["saved"] == ["t/index.html"]


def test_files_about_a_tab_are_left_in_the_repository(app):
    page, world = app
    agreed(page, world)
    world.repo.update({"t/tests/test_t.py": b"x", "t/README.md": b"x"})
    assert save(page) == NOTHING


def test_an_app_of_several_files_changes_as_a_whole(app):
    page, world = app
    files = {"a.js": {"base64": base64.b64encode(b"a1").decode(), "type": "text/x-mine"}}
    agreed(page, world, "x", project={"projectId": "1", "entryPath": "index.html", "files": files})
    world.repo.update({"t/index.html": b"x2", "t/a.js": b"a2", "t/new/b.css": b"b", "t/project.json": b"{}", "t/tests/t.py": b""})
    assert sorted(save(page)["pulled"]) == ["t/a.js", "t/index.html", "t/new/b.css"]
    tab = page.evaluate("getTabs()[0]")
    got = {k: (base64.b64decode(f["base64"]), f["type"], f["size"]) for k, f in tab["project"]["files"].items()}
    assert got == {"a.js": (b"a2", "text/x-mine", 2), "new/b.css": (b"b", "text/css", 1)} and tab["html"] == "x2"
    assert save(page) == NOTHING
    world.repo["t/a.js"] = b"a3"
    put_tab(page, {**tab, "html": "phone"})  # one file changed on each side: no mix of the two
    assert sorted(save(page)["conflicts"]) == ["t/a.js", "t/index.html"]
    assert world.repo["t/index.html"] == b"x2"
    page.evaluate("settleConflict('t', 'repository')")
    assert html(page) == "x2" and world.repo["t/a.js"] == b"a3"
    assert save(page) == NOTHING


def add(page, app_id, trusted=False, name=""):
    page.evaluate("activateTab('build')")
    page.click("#add-btn")
    page.wait_for_selector("#add-app-btn:enabled")
    page.select_option("#add-app-select", app_id)
    page.fill("#add-label-input", name)
    page.set_checked("#add-trusted-input", trusted)
    page.click("#add-app-btn")


@pytest.mark.parametrize("trusted", [False, True])
def test_an_app_of_the_repository_is_added(app, trusted):
    page, world = app
    agreed(page, world)
    world.repo.update({"breath/index.html": "<title>Breath é</title>1".encode(), "breath/README.md": b"r", "breath/tests/t.py": b"",
                       "README.md": b"", "build/index.html": b"", "a b/index.html": b"", "nohtml/x.js": b"", "deep/er/index.html": b""})
    page.click("#add-btn")
    page.wait_for_selector("#add-app-btn:enabled")
    assert page.evaluate("[...document.getElementById('add-app-select').options].map(o => o.value)") == ["breath"]
    page.click("#add-modal .modal-header button")
    add(page, "breath", trusted)
    page.wait_for_selector("#pane-breath.active")
    tab = page.evaluate("loadTabs().then(all => all.find(t => t.id === 'breath'))")
    assert (tab["label"], tab["html"], tab["shared"], tab.get("trusted", False), "project" in tab) == \
        ("Breath é", "<title>Breath é</title>1", True, trusted, False)
    assert ("allow-same-origin" in page.evaluate("tabIframes.breath.getAttribute('sandbox')")) == trusted
    assert page.is_hidden("#add-modal") and html(page) == "<p>1</p>"
    assert save(page) == NOTHING and len(world.puts) == 1
    world.repo["breath/index.html"] = b"2"  # from now on, a tab like the others
    assert save(page)["pulled"] == ["breath/index.html"]
    page.evaluate("activateTab('build')")
    page.click("#add-btn")
    page.wait_for_function("document.getElementById('add-status').textContent.includes('no other mini-app')")
    assert page.is_disabled("#add-app-btn")


PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")
SITE = {
    "index.html": b"""<!DOCTYPE html><html><head><link rel=modulepreload href="js/b.js"><link rel=stylesheet href="css/a.css">
<script src="js/classic.js"></script><script type=module crossorigin src="js/a.js"></script></head>
<body><img id=i src="img/p%20q.png"><p id=out></p><script>document.title = typeof classic</script></body></html>""",
    "js/classic.js": "window.classic = 'é </script>'".encode(),
    "js/a.js": b"""import{b as x,same}from"./b.js";import"./side.js";const c=await import("./c.js");
import * as again from './b.js';document.getElementById('out').textContent=[x,c.default,window.side,same===again.same,classic].join(' ')""",
    "js/b.js": b"""import './a2.js';export const b='b',same={};const text='no file: from "./none.js"'""",
    "js/a2.js": b"import {b} from './b.js';export const f=()=>b",  # a circle
    "js/side.js": b"window.side='side'", "js/c.js": b"export default 'c'",
    "css/a.css": b"@import 'more.css';body{background:url(../img/p%20q.png)}", "css/more.css": b"p{color:rgb(1,2,3)}",
    "img/p q.png": PNG,
}


def check_site(page, tab):
    frame = page.frame_locator(f"#pane-{tab} iframe")
    frame.get_by_text("b c side true é </script>").wait_for()
    assert frame.locator("#out").evaluate("e => getComputedStyle(e).color") == "rgb(1, 2, 3)"
    assert "data:image/png" in frame.locator("body").evaluate("e => getComputedStyle(e).backgroundImage")
    assert frame.locator("#i").evaluate("e => e.decode().then(() => e.naturalWidth)") == 1
    assert frame.locator("body").evaluate("() => document.title") == "string"


@pytest.mark.parametrize("trusted", [False, True])
def test_an_app_of_several_files_is_added(app, trusted):
    page, world = app
    world.repo.update({f"site/{path}": data for path, data in SITE.items()})
    world.repo.update({"site/project.json": b"{}", "site/tests/t.py": b""})
    add(page, "site", trusted)
    page.wait_for_selector("#pane-site.active")
    check_site(page, "site")
    frame = page.frame_locator("#pane-site iframe").locator("body")
    can_read = frame.evaluate("() => { try { return localStorage.getItem('github_token'); } catch { return null; } }")
    assert can_read == ("t" if trusted else None)
    assert save(page) == NOTHING and world.puts == []
    world.repo["site/js/c.js"] = b"export default 'c2'"
    assert save(page)["pulled"] == ["site/js/c.js"]
    page.click("text=Load it")
    page.frame_locator("#pane-site iframe").get_by_text("b c2 side").wait_for()


def test_a_site_is_imported(app):
    page, world = app
    world.site = SITE
    page.click("#import-btn")
    page.fill("#import-url-input", "https://site.example/app/")
    page.click("#inspect-import-btn")
    page.wait_for_selector("#import-preview.visible")
    page.click("#confirm-import-btn")
    page.wait_for_selector("#pane-site-example.active")
    check_site(page, "site-example")


def test_a_damaged_app_is_not_added(app):
    page, world = app
    world.repo["breath/index.html"] = b"<p>1</p>"
    world.damage = lambda data: data[:-1]
    add(page, "breath")
    page.wait_for_function("document.getElementById('add-status').textContent.includes('arrived damaged')")
    assert page.evaluate("loadTabs()") == []


def test_adding_from_a_window_with_old_tabs_keeps_the_others(app):
    page, world = app
    agreed(page, world)
    world.repo["breath/index.html"] = b"b"
    page.evaluate("tabs = []; 1")
    add(page, "breath")
    page.wait_for_selector("#pane-breath.active")
    assert page.evaluate("loadTabs().then(all => all.map(t => t.id))") == ["t", "breath"]


def test_adding_needs_a_token(app):
    page, _ = app
    page.evaluate("localStorage.removeItem('github_token')")
    page.click("#add-btn")
    assert "GitHub token" in page.inner_text("#add-status") and page.is_disabled("#add-app-btn")


@pytest.mark.parametrize("width", [360, 412])
def test_the_buttons_of_the_header_fit(app, width):
    page, _ = app
    page.set_viewport_size({"width": width, "height": 800})
    right = page.evaluate("Math.max(...[...document.querySelectorAll('#panel-header button')].map(b => b.getBoundingClientRect().right))")
    assert right <= width
    if os.environ.get("SHOTS"):
        page.screenshot(path=f"{os.environ['SHOTS']}/header-{width}.png")
        page.evaluate("document.getElementById('add-modal').classList.add('open')")
        page.screenshot(path=f"{os.environ['SHOTS']}/add-{width}.png")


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
    assert save(page) == NOTHING and world.repo == {}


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
