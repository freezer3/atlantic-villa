"""Opens the site in headless Chrome, under a subpath like a preview, and uses it.

The feeds are fixed ones with one stay per apartment next month, so the outcome
does not depend on the real bookings. Chrome reaches only this server.
"""

from __future__ import annotations

import datetime as dt
import functools
import http.server
import json
import os
import pathlib
import queue
import shutil
import socket
import subprocess
import threading

import pytest
from build_lang_pages import LANGS, build

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
MAC_CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
CHROME = shutil.which("google-chrome") or (
    MAC_CHROME if pathlib.Path(MAC_CHROME).exists() else None
)
NEXT_MONTH = (dt.date.today().replace(day=1) + dt.timedelta(days=32)).replace(day=1)
VIEWS = ["no tab clicked", "cliffs", "gardens", "whole"]
PHOTOS = "/images/"
PAGES = {"/": None} | {f"/{lang}/": lang for lang in LANGS}
STAYS = {"cliffs": (10, 13), "gardens": (12, 15)}
USE_PAGE = (pathlib.Path(__file__).parent / "use_page.js").read_text(encoding="utf-8")
NOTE_ERRORS = """
const pageErrors = [];
addEventListener('error', (event) => event.message && pageErrors.push(event.message));
addEventListener('unhandledrejection', (event) => pageErrors.push(String(event.reason)));
"""


def _feed(apartment: str) -> str:
    start, end = (NEXT_MONTH.replace(day=day) for day in STAYS[apartment])
    return (
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:test\r\nBEGIN:VEVENT\r\n"
        f"UID:{apartment}@example.com\r\nDTSTAMP:20260101T000000Z\r\nSUMMARY:Reserved\r\n"
        f"DTSTART;VALUE=DATE:{start:%Y%m%d}\r\nDTEND;VALUE=DATE:{end:%Y%m%d}\r\n"
        "END:VEVENT\r\nEND:VCALENDAR\r\n"
    )


class _Site(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, report: queue.Queue, connection_lost: threading.Event, **kwargs):
        self.report = report
        self.connection_lost = connection_lost
        super().__init__(*args, directory=str(REPO_ROOT), **kwargs)

    def do_GET(self):
        path = self.path.partition("?")[0]
        if path == "/sw.js":
            worker = (REPO_ROOT / "sw.js").read_text(encoding="utf-8")
            return self._answer("text/javascript", worker.replace(PHOTOS, f"/preview{PHOTOS}"))
        if path.startswith("/connection/"):
            change = (
                self.connection_lost.set if path.endswith("lost") else self.connection_lost.clear
            )
            change()
            return self._answer("text/plain", "")
        if not path.startswith("/preview/"):
            return self.send_error(404)
        path = path.removeprefix("/preview")
        if path in PAGES:
            page = (REPO_ROOT / "index.html").read_text(encoding="utf-8")
            if PAGES[path]:
                page = build(page, PAGES[path])
            page = page.replace("<head>", f"<head><script>{NOTE_ERRORS}</script>", 1)
            page = page.replace(f"'{PHOTOS}'", f"'/preview{PHOTOS}'")
            page = page.replace("</body>", f"<script>{USE_PAGE}</script></body>")
            return self._answer("text/html", page)
        for apartment in STAYS:
            if path == f"/ical/{apartment}.ics":
                return self._answer("text/calendar", _feed(apartment))
        if path.startswith(PHOTOS) and self.connection_lost.is_set():
            return self._hang_up()
        self.path = path
        return super().do_GET()

    def _hang_up(self):
        self.close_connection = True
        self.connection.shutdown(socket.SHUT_RDWR)

    def do_POST(self):
        self.report.put(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        self._answer("text/plain", "")

    def _answer(self, content_type: str, text: str):
        body = text.encode()
        self.send_response(200)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def end_headers(self):
        """As on the live site; without it Chrome caches by how old the files are."""
        self.send_header("Cache-Control", "max-age=600")
        super().end_headers()

    def log_message(self, *_args):
        pass


@pytest.fixture(scope="module", params=PAGES)
def used_page(request, tmp_path_factory) -> dict:
    if not CHROME:
        assert not os.environ.get("CI"), "the CI runner has no Google Chrome"
        pytest.skip("needs Google Chrome")
    report: queue.Queue = queue.Queue()
    server = http.server.ThreadingHTTPServer(
        ("127.0.0.1", 0), functools.partial(_Site, report=report, connection_lost=threading.Event())
    )
    threading.Thread(target=server.serve_forever, daemon=True).start()
    chrome = subprocess.Popen(
        [
            CHROME,
            "--headless=new",
            "--no-first-run",
            "--mute-audio",
            "--use-mock-keychain",
            f"--user-data-dir={tmp_path_factory.mktemp('chrome')}",
            "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
            f"http://127.0.0.1:{server.server_port}/preview{request.param}#apt-gardens",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        return report.get(timeout=90)
    except queue.Empty:
        pytest.fail("the page did not finish in 90 s")
    finally:
        chrome.terminate()
        chrome.wait(timeout=20)
        server.shutdown()


def _days(*numbers: int) -> list[str]:
    return [f"{NEXT_MONTH:%Y-%m}-{day:02d}" for day in numbers]


def test_page_runs_without_script_errors(used_page):
    assert used_page["errors"] == []


@pytest.mark.parametrize(
    ("view", "full", "partial"),
    [
        ("cliffs", _days(10, 11, 12), []),
        ("gardens", _days(12, 13, 14), []),
        ("whole", _days(12), _days(10, 11, 13, 14)),
        ("no tab clicked", _days(12), _days(10, 11, 13, 14)),
    ],
)
def test_booked_days_of_each_tab(used_page, view, full, partial):
    """The checkout day stays free."""
    assert used_page["views"][view]["full"] == full
    assert used_page["views"][view]["partial"] == partial


@pytest.mark.parametrize("view", VIEWS)
def test_every_free_day_shows_the_price_of_its_tab(used_page, view):
    assert used_page["views"][view]["wrongPrices"] == []


@pytest.mark.parametrize("view", VIEWS)
def test_no_booked_day_shows_a_price(used_page, view):
    assert used_page["views"][view]["bookedWithPrice"] == []


@pytest.mark.parametrize(
    ("link", "tab"),
    [
        ("address on arrival", "gardens"),
        ("cliffs card", "cliffs"),
        ("gardens card", "gardens"),
        ("gardens card again", "gardens"),
        ("whole villa card", "gardens"),
        ("address in an open page", "gardens"),
    ],
)
def test_link_shows_its_section(used_page, link, tab):
    """Cards and addresses that lead to an apartment open its tab first."""
    seen = used_page["links"][link]
    assert (seen["heading"], seen["tab"]) == (True, tab)
    assert seen["tabInView"] or link == "whole villa card"


def test_back_keeps_the_tab_the_guest_chose(used_page):
    assert used_page["links"]["back after another tab"]["tab"] == "cliffs"


def test_the_form_returns_to_the_page_it_was_sent_from(used_page):
    assert used_page["formNext"] == used_page["page"] + "?sent=1#contact"


def test_photos_of_the_first_visit_stay_on_the_device(used_page):
    """Also those that loaded before sw.js took over."""
    assert used_page["photos"]["loaded"] > 0
    assert used_page["photos"]["notSaved"] == []


@pytest.mark.parametrize("used_page", ["/"], indirect=True)
@pytest.mark.parametrize(
    ("sign", "limit_ms"),
    [("none", 9000), ("online", 3000), ("visibilitychange", 3000), ("another photo", 6000)],
)
def test_a_photo_lost_with_the_connection_comes_back(used_page, sign, limit_ms):
    """By the clock when the phone gives no sign, else at once."""
    assert used_page["lostPhoto"][sign] is not None
    assert used_page["lostPhoto"][sign] < limit_ms
