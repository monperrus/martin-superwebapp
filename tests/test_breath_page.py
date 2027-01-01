"""miniapps/breath in Chrome with its fake microphone, as a trusted tab of the Super Webapp and opened directly."""
from __future__ import annotations

import os
import signal
import subprocess
import time
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).parents[1]
APP = "https://www.monperrus.net/martin/superapp/"
DIRECT = APP + "miniapps/breath/index.html"
TYPES = {".html": "text/html", ".js": "application/javascript", ".svg": "image/svg+xml"}
ARGS = ["--use-fake-device-for-media-stream", "--autoplay-policy=user-gesture-required"]


def serve(route):
    file = ROOT / route.request.url.split("?")[0].removeprefix(APP)
    if not route.request.url.startswith(APP) or not file.is_file():
        return route.abort()
    route.fulfill(body=file.read_bytes(), content_type=TYPES.get(file.suffix, "application/json"))


@pytest.fixture
def chrome(tmp_path):
    with sync_playwright() as p:
        contexts = []

        def launch(microphone=True):
            args = ARGS + ["--use-fake-ui-for-media-stream"] if microphone else ARGS
            context = p.chromium.launch_persistent_context(tmp_path / "profile", executable_path=os.environ.get("CHROME"), args=args,
                                                           service_workers="block", viewport={"width": 412, "height": 800}, has_touch=True)
            context.route("**/*", serve)
            contexts.append(context)
            page = context.new_page()
            page.errors = []
            page.on("pageerror", lambda error: page.errors.append(str(error)))
            page.on("console", lambda m: page.errors.append(m.text) if m.type == "error" else None)
            return page

        yield launch
        for context in contexts:
            try:
                context.close()
            except Exception:  # killed by the test
                pass


def until(frame, condition, seconds=15):
    """Playwright's wait_for_function needs eval, which the page forbids."""
    limit = time.time() + seconds
    while not frame.evaluate(f"!!({condition})"):
        assert time.time() < limit, condition
        time.sleep(0.05)


def direct(page):
    page.goto(DIRECT)
    page.wait_for_selector("body[data-ready]")
    return page.main_frame


def tab(page, trusted=True):
    page.goto(APP + "index.html")
    page.wait_for_function("!document.getElementById('send-btn').disabled")
    page.evaluate("""async ([html, trusted]) => { const tab = { id: 'breath', label: 'Breath', html, shared: true, ...(trusted ? { trusted } : {}) };
      await commitTabMutation([tab], tab, 'paste', null, tab); }""", [(ROOT / "miniapps/breath/index.html").read_text(), trusted])
    page.reload()
    page.wait_for_function("!document.getElementById('send-btn').disabled")
    page.get_by_text("Breath", exact=True).first.click()
    frame = next(f for f in page.frames if f.parent_frame)
    frame.wait_for_selector("#main-button", state="visible")
    return frame


def start(frame):
    frame.wait_for_selector("body[data-ready]")
    frame.click("#main-button")
    until(frame, "rec && rec.curve.length > 2")


def hold(frame, seconds=1.2):
    box = frame.locator("#main-button").bounding_box()
    mouse = frame.page.mouse
    mouse.move(box["x"] + 50, box["y"] + 30)
    mouse.down()
    time.sleep(seconds)
    mouse.up()


def shared(frame):
    """What the share sheet of the phone would get."""
    frame.evaluate("""() => { navigator.canShare = () => true; navigator.share = async data => { window.got = data.files[0]; }; }""")
    frame.locator(".night button", has_text="Share").first.click()
    until(frame, "window.got")
    return frame.evaluate("window.got.text().then(text => [window.got.name, window.got.type, text])")


def rows(text):
    return [line.split(",") for line in text.splitlines() if line[0].isdigit()]


def end(text):
    return dict(pair.split("=") for pair in text.splitlines()[-1].removeprefix("# ").split())


def test_one_minute_in_a_trusted_tab_sends_nothing(chrome):
    page = chrome()
    page.context.new_cdp_session(page).send("Browser.setPermission", {  # headless Chrome refuses it, a phone does not ask
        "permission": {"name": "screen-wake-lock"}, "setting": "granted"})
    frame = tab(page)
    requests = []
    page.context.on("request", lambda request: requests.append(request.url))
    start(frame)
    assert frame.evaluate("!!rec.awake && !rec.awake.released")
    assert page.evaluate("document.fullscreenElement?.tagName") == "IFRAME"  # the bars of the app are hidden
    hold(frame, 0.3)  # a touch is not enough
    time.sleep(1)
    assert frame.evaluate("!!rec")
    frame.wait_for_selector("#dark", state="visible", timeout=35000)
    time.sleep(1)
    page.screenshot(path=os.environ.get("SHOTS", "/tmp") + "/breath-dark.png")
    frame.click("#dark")
    frame.wait_for_selector("#dark", state="hidden")
    time.sleep(0.5)
    page.screenshot(path=os.environ.get("SHOTS", "/tmp") + "/breath-controls.png")
    frame.wait_for_selector("#dark", state="visible", timeout=12000)
    time.sleep(19)
    frame.click("#dark")
    hold(frame)
    until(frame, "!rec")
    frame.wait_for_selector(".night")
    assert [u for u in requests if not u.startswith("blob:")] == [] and page.errors == []
    name, kind, text = shared(frame)
    page.screenshot(path=os.environ.get("SHOTS", "/tmp") + "/breath-nights.png")
    data, last = rows(text), end(text)
    assert name.startswith("breath-20") and name.endswith("Z.csv") and kind == "text/csv"
    assert "mode=tab" in text and "agc=false ns=false aec=false" in text
    assert last["reason"] == "stop" and int(last["frames"]) == len(data) >= 600 and int(last["missing"]) == 0
    assert [int(r[0]) for r in data] == list(range(0, len(data) * 100, 100))
    assert max(float(r[5]) for r in data) > -30 and min(float(r[1]) for r in data) < -50  # the beeps, and between them
    assert frame.evaluate("navigator.locks.query().then(l => l.held.length)") == 0


def test_killed_chrome_loses_ten_seconds_at_most(chrome, tmp_path):
    page = chrome()
    start(direct(page))
    time.sleep(23)
    made = page.evaluate("rec.timeline.frames + rec.waiting.length")
    pids = [int(p) for p in subprocess.run(["pgrep", "-f", f"[u]ser-data-dir={tmp_path}"], capture_output=True, text=True).stdout.split()]
    assert pids
    for pid in pids:
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    time.sleep(1)
    for name in ("SingletonLock", "SingletonCookie", "SingletonSocket"):
        (tmp_path / "profile" / name).unlink(missing_ok=True)
    page = chrome()
    frame = direct(page)
    assert "was cut" in frame.inner_text("#warnings") and "cut before STOP" in frame.inner_text("#nights")
    text = shared(frame)[2]
    assert made - 105 <= len(rows(text)) <= made and "# end" not in text
    assert frame.evaluate("rec") is None  # it does not start again by itself


def test_hole_mute_and_lost_microphone(chrome):
    page = chrome()
    frame = direct(page)
    start(frame)
    time.sleep(2)
    frame.evaluate("""async () => { const c = rec.context, again = c.onstatechange; c.onstatechange = null; await c.suspend();
      await new Promise(r => setTimeout(r, 2000)); await c.resume(); c.onstatechange = again; }""")
    time.sleep(2)
    frame.evaluate("() => { Object.defineProperty(rec.track, 'muted', { value: true, configurable: true }); rec.track.onmute(); }")
    time.sleep(1.5)
    assert "taken by another app" in frame.inner_text("#warnings")
    frame.evaluate("() => { delete rec.track.muted; rec.track.onunmute(); }")
    time.sleep(1)
    frame.evaluate("rec.track.onended()")
    until(frame, "!rec")
    assert "microphone was lost" in frame.inner_text("#warnings")
    text = shared(frame)[2]
    data, last = rows(text), end(text)
    assert last["reason"] == "microphone-lost" and 17 <= int(last["missing"]) <= 23
    assert [r[6] for r in data if "L" in r[6]] in (["L"], ["LC"])  # the beeps of the fake microphone may clip
    muted = [r for r in data if r[6] == "S"]
    assert 12 <= len(muted) <= 18 and all(r[1:6] == [""] * 5 for r in muted)


def test_low_battery_stops_and_failed_writes_are_kept(chrome):
    page = chrome()
    frame = direct(page)
    start(frame)
    frame.evaluate("() => { window.real = db.transaction.bind(db); db.transaction = () => { throw new Error('disk full'); }; }")
    time.sleep(11)
    assert "disk full" in frame.inner_text("#warnings")
    frame.evaluate("() => { delete db.transaction; battery = { charging: false, level: 0.09 }; }")
    until(frame, "!rec")
    assert "below 10 %" in frame.inner_text("#warnings")
    text = shared(frame)[2]
    assert end(text)["reason"] == "battery" and int(end(text)["frames"]) == len(rows(text)) > 100


def test_download_delete_and_second_window(chrome):
    page = chrome()
    frame = direct(page)
    start(frame)
    other = page.context.new_page()
    second = direct(other)
    second.click("#main-button")
    second.wait_for_selector("#warnings li")
    assert "another window is already recording" in second.inner_text("#warnings")
    page.bring_to_front()
    hold(frame)
    frame.wait_for_selector(".night")
    with page.expect_download() as download:
        frame.click("text=Download")
    assert rows(Path(download.value.path()).read_text())
    page.once("dialog", lambda dialog: dialog.dismiss())
    frame.click("text=Delete")
    assert frame.locator(".night").count() == 1
    page.once("dialog", lambda dialog: dialog.accept())
    frame.click("text=Delete")
    until(frame, "document.getElementById('nights').textContent === 'None yet.'")
    assert frame.evaluate("result(db.transaction('blocks').objectStore('blocks').count())") == 0


def test_refused_microphone_and_untrusted_tab(chrome):
    page = chrome(microphone=False)
    page.context.clear_permissions()
    frame = direct(page)
    frame.evaluate("() => { navigator.mediaDevices.getUserMedia = async () => { throw new DOMException('no', 'NotAllowedError'); }; }")
    frame.click("#main-button")
    frame.wait_for_selector("#warnings li")
    assert "not allowed" in frame.inner_text("#warnings") and frame.inner_text("#main-button") == "START"
    frame = tab(page, trusted=False)
    assert "not trusted" in frame.inner_text("#warnings") and frame.is_disabled("#main-button")
