"""Runs the hero video script from index.html in node, against a fake <video>."""

from __future__ import annotations

import pathlib
import re
import shutil
import subprocess

import pytest

INDEX_HTML = pathlib.Path(__file__).resolve().parent.parent / "index.html"

HARNESS = """
const assert = require('node:assert');
const listeners = {}, queue = [], tracked = [];
let observe, plays = 0;
const fire = (type) => (listeners[type] || []).forEach((f) => f());
// media events are asynchronous, like in a browser
const flush = () => { while (queue.length) fire(queue.shift()); };
const vid = {
  paused: true, dataset: {}, currentTime: 3,
  addEventListener: (type, f) => (listeners[type] = listeners[type] || []).push(f),
  play() { plays++; if (this.paused) queue.push('play'); this.paused = false; },
  pause() { if (!this.paused) queue.push('pause'); this.paused = true; },
};
const document = { querySelector: () => vid };
const window = globalThis;
globalThis.IntersectionObserver = class {
  constructor(callback) {
    observe = (seen, wait) => { callback([{ isIntersecting: seen }]); if (!wait) flush(); };
  }
  observe() {}
};
const track = (name) => tracked.push(name);

HERO
PAUSE_LISTENER
flush();

observe(false);
assert(vid.paused, 'keeps playing off screen');
plays = 0; fire('loadedmetadata'); fire('canplay');
assert.equal(plays, 0, 'a load event restarted it off screen');
observe(true);
assert(!vid.paused, 'not resumed on the way back');
observe(false);
observe(true, 'events still queued');
observe(false);
observe(true);
assert(!vid.paused, 'frozen after a quick scroll back and away');
assert.deepEqual(tracked, [], 'our pause was reported as the visitor\\'s');

vid.pause(); flush();
assert.deepEqual(tracked, ['video_pause']);
observe(false); observe(true);
assert(vid.paused, 'overrode the visitor\\'s pause');
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_hero_video_pauses_only_off_screen() -> None:
    html = INDEX_HTML.read_text(encoding="utf-8")
    hero = re.search(r"// ─── HERO VIDEO.*?\n      \}\)\(\);\n", html, re.S)
    listener = re.search(
        r"vid\.addEventListener\('pause', function.*?\n          \}\);", html, re.S
    )
    assert hero and listener
    script = HARNESS.replace("HERO", hero.group(0), 1)
    script = script.replace("PAUSE_LISTENER", listener.group(0))
    subprocess.run(["node", "-e", script], check=True, timeout=30)
