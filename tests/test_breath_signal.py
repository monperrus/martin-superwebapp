"""The signal code of miniapps/breath, run by node without a browser (acceptance tests 1 to 3, and the file's format)."""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

HTML = (Path(__file__).parents[1] / "miniapps/breath/index.html").read_text()
SIGNAL = re.search(r'<script id="signal-code">(.*?)</script>', HTML, re.S)[1]
TOOLS = """
const START = 1798927200000;
function random(seed) { return () => { seed = (seed * 1664525 + 1013904223) >>> 0; return seed / 2 ** 32 * 2 - 1; }; }
function measure(rate, seconds, signal) { // signal(time in s, index) -> sample
  const meter = new Meter(rate), frames = [], block = new Float32Array(128);
  for (let n = 0; n < rate * seconds; n += 128) {
    for (let i = 0; i < 128; i++) block[i] = signal((n + i) / rate, n + i);
    meter.push(block, 128, false, frame => frames.push(frame));
  }
  return frames;
}
// Strongest rhythm between 6 and 36 per minute, and how far it stands out from the median of the others
function rhythm(values) {
  const mean = values.reduce((a, b) => a + b) / values.length, powers = [];
  for (let perMinute = 6; perMinute <= 36; perMinute += 0.1) {
    let re = 0, im = 0;
    values.forEach((v, i) => { const a = 2 * Math.PI * perMinute * i / 600; re += (v - mean) * Math.cos(a); im += (v - mean) * Math.sin(a); });
    powers.push([re * re + im * im, perMinute]);
  }
  powers.sort((a, b) => b[0] - a[0]);
  return { rate: powers[0][1], clear: powers[0][0] / powers[powers.length >> 1][0] };
}
const level = { all: -70, low: -71, mid: -72, high: -73, peak: -50, clipped: false, muted: false };
function play(walls, { block = 100, change = () => ({}), rate = 48000 } = {}) { // wall time of each frame's end, since the start
  const line = new Timeline(rate, START), waiting = [], out = [];
  walls.forEach((wall, i) => { waiting.push({ ...level, ...change(i), wall: START + wall }); if (waiting.length >= block) out.push(line.rows(waiting)); });
  out.push(line.rows(waiting, true));
  const rows = out.join('').trim().split('\\n');
  return { line, text: rows, rows: rows.filter(r => r[0] !== '#').map(r => r.split(',')), clocks: rows.filter(r => r[0] === '#') };
}
const even = (n, f = i => 0) => Array.from({ length: n }, (_, i) => (i + 1) * 100 + f(i));
"""


def node(body):
    run = subprocess.run(["node", "-"], input=SIGNAL + TOOLS + f"console.log(JSON.stringify((() => {{ {body} }})()))",
                         capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


@pytest.mark.parametrize("rate", [44100, 48000])
def test_sine(rate):
    frame = node(f"return measure({rate}, 2, t => 0.1 * Math.SQRT2 * Math.sin(2 * Math.PI * 1000 * t)).at(-1)")
    assert frame["all"] == pytest.approx(-20, abs=0.5) and frame["mid"] == pytest.approx(-20, abs=0.5)
    assert frame["low"] <= -40 and frame["high"] <= -40
    assert frame["peak"] == pytest.approx(-17, abs=0.1)


@pytest.mark.parametrize("rate", [44100, 48000])
def test_band_edges(rate):
    """Each band is 3 dB down at its edges; this is what distinguishes the right filters from nearly right ones."""
    got = node(f"""return Object.entries(BANDS).flatMap(([name, edges]) => edges.map(hz =>
        measure({rate}, 2, t => 0.1 * Math.SQRT2 * Math.sin(2 * Math.PI * hz * t)).at(-1)[name]))""")
    assert got == pytest.approx([-23] * 8, abs=0.3)


def test_rhythm_of_breathing():
    got = node("const r = random(1); return rhythm(measure(48000, 120, t => r() * 0.01 * 10 ** (3 * Math.sin(2 * Math.PI * t / 4) / 20)).map(f => f.all))")
    assert got["rate"] == pytest.approx(15, abs=0.5) and got["clear"] > 1000


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_constant_noise_has_no_clear_rhythm(seed):
    assert node(f"const r = random({seed}); return rhythm(measure(48000, 120, () => r() * 0.01).map(f => f.all))")["clear"] < 40


def test_digital_silence():
    frames = node("return measure(48000, 2, () => 0)")
    assert len(frames) == 20
    assert all(f[k] == -120 for f in frames for k in ("all", "low", "mid", "high", "peak"))


def test_nothing_is_lost_in_a_normal_night():
    got = node("""const p = play(even(288000)); p.line.end(START + 28800000);
      return { n: p.rows.length, last: p.rows.at(-1), flags: p.rows.filter(r => r[6]).length, clocks: p.clocks, missing: p.line.missing, measured: p.line.measured }""")
    assert got["n"] == got["measured"] == 288000 and got["last"][0] == "28799900" and got["flags"] == got["missing"] == 0
    assert len(got["clocks"]) == 47 and got["clocks"][0] == "# clock t_ms=600000 unix_ms=1798927800000"


@pytest.mark.parametrize("at", [5, 30, 95, 99, 100, 103, 195, 250, 299])
def test_one_second_missing(at):
    got = node(f"""const p = play(even(300, i => i >= {at} ? 1000 : 0)); p.line.end(START + 31000);
      return {{ t: p.rows.map(r => +r[0]), flags: p.rows.map(r => r[6]), missing: p.line.missing }}""")
    assert got["missing"] == 10 and [i for i, f in enumerate(got["flags"]) if f] == [at] and got["flags"][at] == "L"
    assert got["t"][at] - got["t"][at - 1] == 1100  # one frame, and the second that is missing


def test_two_holes_in_one_block():
    got = node("const p = play(even(200, i => i >= 60 ? 1500 : i >= 20 ? 500 : 0)); return { f: p.rows.flatMap((r, i) => r[6] ? [i] : []), m: p.line.missing }")
    assert got == {"f": [20, 60], "m": 15}


def test_sound_missing_before_stop_counts():
    assert node("const p = play(even(100)); p.line.end(START + 13000); return p.line.missing") == 30


def test_a_delay_is_not_a_hole():
    """The phone was busy for 0.8 s, then delivered everything."""
    for start in (50, 96, 99):
        walls = f"even(300, i => i >= {start} && i < {start} + 8 ? ({start} + 8 - i) * 100 : 0)"
        assert node(f"const p = play({walls}); return [p.line.missing, p.rows.filter(r => r[6]).length, p.rows.length]") == [0, 0, 300]


def test_clock_drift_is_recorded_not_flagged():
    """50 ppm: 1.4 s in 8 h, far more than the 200 ms of a hole."""
    got = node("const p = play(even(288000, i => i * 100 * 50e-6)); return [p.line.missing, p.clocks.at(-1)]")
    t, unix = map(int, re.findall(r"=(\d+)", got[1]))
    assert got[0] == 0 and unix - 1798927200000 - t == pytest.approx(t * 50e-6, abs=2)


def test_clock_set_back_makes_no_hole():
    assert node("const p = play(even(400, i => i >= 150 ? -5000 : 0)); return p.line.missing") == 0


def test_flags():
    got = node("""const p = play(even(100, i => i >= 20 ? 1000 : 0), { change: i => i === 20 ? { muted: true } : i === 21 ? { muted: true } : i === 30 ? { clipped: true } : {} });
      return [p.text[19], p.text[20], p.text[21], p.text[30], p.line.measured]""")
    assert got == ["1900,-70.0,-71.0,-72.0,-73.0,-50.0,", "3000,,,,,,LS", "3100,,,,,,S", "4000,-70.0,-71.0,-72.0,-73.0,-50.0,C", 98]


def test_muted_and_clipped_samples():
    got = node("""const m = new Meter(48000), out = [], full = new Float32Array(4800).fill(1), push = (s, muted) => m.push(s, 4800, muted, f => out.push(f));
      push(null, false); push(full, true); push(full, false); push(new Float32Array(4800), false); return out.map(f => [f.muted, f.clipped])""")
    assert got == [[True, False], [True, True], [False, True], [False, False]]


def test_name_and_lines():
    got = node("""const n = { start: START, rate: 48000, agc: false, ns: false, aec: 'unknown', mode: 'tab', browser: 'UA 1', end: START + 28800000, reason: 'stop', frames: 288000, missing: 0 };
      return [csvName(n), csvHead(n), csvEnd(n), csvEnd({ ...n, end: undefined })]""")
    assert got == ["breath-20270102T220000Z.csv",
                   "# breath 1\n# start_unix_ms=1798927200000 rate_hz=48000 frame_ms=100\n"
                   "# agc=false ns=false aec=unknown mode=tab browser=UA 1\nt_ms,all,low,mid,high,peak,flag\n",
                   "# end_unix_ms=1798956000000 reason=stop frames=288000 missing=0\n", ""]


def test_nothing_in_the_file_can_record_or_send_sound():
    assert not re.search(r"MediaRecorder|fetch|XMLHttpRequest|WebSocket|sendBeacon|https?://|EventSource|RTCPeer|import\(|\.destination", HTML)
