"""Tests for scripts/channel_sync.py (no network beyond this machine)."""

import contextlib
import datetime as dt
import io
import json
import pathlib
import socket
import sys
import threading
import time
import types
import urllib.error

import channel_sync
import pytest
from channel_sync import (
    LISTINGS,
    REPORTED,
    TAG,
    _fetch,
    gcal_range,
    ical_range,
    looks_wiped,
    manual_blocks,
    mirror_ics,
    nights,
    plan,
    reservations,
    track_blocks,
)
from sanitize_ical import parse_events

TODAY = dt.date(2026, 11, 7)
D = dt.date.fromisoformat


def feed(*events):
    body = "".join(
        f"BEGIN:VEVENT\r\nUID:{i}@x\r\nDTSTART;VALUE=DATE:{s}\r\nDTEND;VALUE=DATE:{e}\r\n"
        f"SUMMARY:{summary}\r\nEND:VEVENT\r\n"
        for i, (s, e, summary) in enumerate(events)
    )
    return f"BEGIN:VCALENDAR\r\nVERSION:2.0\r\n{body}END:VCALENDAR\r\n"


def parse_ranges(text):
    return [ical_range(ev) for ev in parse_events(text).values()]


def gev(ev_id, start, end_exclusive, listing=None):
    ev = {"id": ev_id, "start": {"date": start}, "end": {"date": end_exclusive}}
    if listing:
        ev["extendedProperties"] = {"private": {"source": TAG, "listing": listing}}
    return ev


def test_airbnb_keeps_only_reserved_and_future():
    text = feed(
        ("20261120", "20261125", "Reserved"),
        ("20261201", "20261203", "Airbnb (Not available)"),
        ("20261001", "20261005", "Reserved"),  # past
    )
    assert reservations("airbnb-cliffs", text, TODAY) == {(D("2026-11-20"), D("2026-11-25"))}


def test_booking_stay_copied_by_hand_is_still_synced():
    # Mama's hand copy is in the Booking mirror; the real Booking stay on the same nights
    # must still reach Google, or the nights open once the hand copy is cleaned up.
    existing = {"cliffs": [gev("hand", "2026-11-20", "2026-11-26")], "gardens": []}
    feeds = {"booking-cliffs": feed(("20261120", "20261125", "CLOSED - Not available"))}
    inserts, _, mirrors, _ = plan(feeds, existing, TODAY)
    assert [gcal_range(b) for _, b in inserts] == [(D("2026-11-20"), D("2026-11-25"))]
    assert parse_ranges(mirrors["booking-cliffs"]) == [(D("2026-11-20"), D("2026-11-25"))]


def test_booking_echo_of_airbnb_block_heals_after_cancellation():
    # Only if the Booking export setting is switched away from reservations-only: Booking
    # re-exports our Airbnb block; once Airbnb cancels, the echo is not served back to
    # Booking, so Booking stops exporting it and the next run deletes it.
    existing = {
        "cliffs": [gev("echo", "2026-11-20", "2026-11-26", "booking-cliffs")],
        "gardens": [],
    }
    _, _, mirrors, _ = plan({"airbnb-cliffs": feed()}, existing, TODAY)
    assert parse_ranges(mirrors["booking-cliffs"]) == []
    assert parse_ranges(mirrors["airbnb-cliffs"]) == [(D("2026-11-20"), D("2026-11-25"))]
    _, deletes, _, _ = plan({"booking-cliffs": feed()}, existing, TODAY)
    assert deletes == [("cliffs", "echo")]


@pytest.mark.parametrize(
    "text", ["<html>login</html>", "BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nEND:VEVENT\r\n"]
)
def test_bad_feed_raises(text):
    with pytest.raises(ValueError):
        reservations("airbnb-cliffs", text, TODAY)


def test_checkout_convention_round_trip():
    # Platform checkout 25th -> Google all-day end 26th (hand-entry convention) -> back to 25th.
    inserts, _, _, _ = plan(
        {"airbnb-cliffs": feed(("20261120", "20261125", "Reserved"))},
        {"cliffs": [], "gardens": []},
        TODAY,
    )
    ((apt, body),) = inserts
    assert apt == "cliffs" and body["end"] == {"date": "2026-11-26"}
    assert gcal_range(body) == (D("2026-11-20"), D("2026-11-25"))


def test_villa_listing_writes_both_and_blocks_apartment_listings():
    inserts, _, mirrors, status = plan(
        {"airbnb-villa": feed(("20261120", "20261125", "Reserved"))},
        {"cliffs": [], "gardens": []},
        TODAY,
    )
    assert sorted(a for a, _ in inserts) == ["cliffs", "gardens"]
    assert status == {"airbnb-villa": "ok"}
    assert parse_ranges(mirrors["booking-gardens"]) == [(D("2026-11-20"), D("2026-11-25"))]
    assert "airbnb-villa" not in mirrors  # importing it spreads blocks to both apartments


def test_booking_stay_blocks_airbnb_apartment_not_its_own_room():
    existing = {
        "cliffs": [gev("m1", "2026-11-10", "2026-11-16")],  # manual, checkout 15th
        "gardens": [gev("s1", "2026-11-15", "2026-11-19", "booking-gardens")],
    }
    feeds = {"booking-gardens": feed(("20261115", "20261118", "CLOSED - Not available"))}
    inserts, deletes, mirrors, _ = plan(feeds, existing, TODAY)
    assert inserts == [] and deletes == []
    assert parse_ranges(mirrors["airbnb-gardens"]) == [(D("2026-11-15"), D("2026-11-18"))]
    assert parse_ranges(mirrors["airbnb-cliffs"]) == [(D("2026-11-10"), D("2026-11-15"))]
    assert parse_ranges(mirrors["booking-gardens"]) == []


@pytest.mark.parametrize("summary", ["Reserved - Jan K.", "Pending", ""])
def test_unknown_airbnb_label_fails_instead_of_dropping_the_stay(summary):
    with pytest.raises(ValueError):
        reservations("airbnb-cliffs", feed(("20261120", "20261125", summary)), TODAY)


def test_truncated_feed_raises():
    text = feed(("20261120", "20261125", "Reserved")).replace("END:VCALENDAR\r\n", "")
    with pytest.raises(ValueError):
        reservations("airbnb-cliffs", text, TODAY)


def test_wiped_calendar_changes_nothing_and_keeps_its_mirrors():
    existing = {"cliffs": [], "gardens": [gev("g", "2026-12-01", "2026-12-04", "booking-gardens")]}
    feeds = {
        "booking-cliffs": feed(("20261120", "20261125", "CLOSED - Not available")),
        "booking-gardens": feed(("20261201", "20261203", "CLOSED - Not available")),
    }
    inserts, deletes, mirrors, status = plan(feeds, existing, TODAY, frozenset({"cliffs"}))
    assert inserts == [] and deletes == []
    assert status["booking-cliffs"] != "ok" and status["booking-gardens"] == "ok"
    assert "booking-cliffs" not in mirrors and "airbnb-cliffs" not in mirrors  # old files stay
    assert "booking-gardens" in mirrors


def test_looks_wiped_only_when_future_stays_vanish():
    site = feed(("20261120", "20261125", "Booked"), ("20261201", "20261203", "Booked"))
    past_only = feed(("20260301", "20260305", "Booked"), ("20260601", "20260605", "Booked"))
    assert looks_wiped(site, [], TODAY)
    assert not looks_wiped(site, [dict(gev("x", "2026-11-20", "2026-11-26"), iCalUID="0@x")], TODAY)
    assert not looks_wiped(past_only, [], TODAY)  # quiet season: first booking still syncs
    assert not looks_wiped(feed(), [], TODAY)  # confirmed wipe emptied the site feed
    timed = (
        "BEGIN:VCALENDAR\r\n"
        + "".join(
            f"BEGIN:VEVENT\r\nUID:t{i}\r\nDTSTART:{d}T150000Z\r\nDTEND:{d}T180000Z\r\nEND:VEVENT\r\n"
            for i, d in enumerate(("20260301", "20260601"))
        )
        + "END:VCALENDAR\r\n"
    )
    assert not looks_wiped(timed, [], TODAY)  # past timed entries are not future stays
    leftovers = [gev("out", "2026-11-03", "2026-11-08"), gev("note", "2026-11-20", "2026-11-21")]
    assert looks_wiped(site, leftovers, TODAY)  # checkout today + one-day note hide nothing
    assert looks_wiped(site, [dict(gev("new", "2027-01-10", "2027-01-16"), iCalUID="n@x")], TODAY)
    notes = (
        "BEGIN:VCALENDAR\r\n"
        + "".join(
            f"BEGIN:VEVENT\r\nUID:n{i}\r\nDTSTART:{d}T090000Z\r\nDTEND:{d}T110000Z\r\nEND:VEVENT\r\n"
            for i, d in enumerate(("20261120", "20261203"))
        )
        + "END:VCALENDAR\r\n"
    )
    assert not looks_wiped(notes, [], TODAY)  # same-day timed notes are not stays


def test_wiped_calendar_still_syncs_villa_into_the_healthy_one():
    existing = {"cliffs": [], "gardens": []}
    feeds = {"airbnb-villa": feed(("20261120", "20261125", "Reserved"))}
    inserts, deletes, mirrors, status = plan(feeds, existing, TODAY, frozenset({"cliffs"}))
    assert [apt for apt, _ in inserts] == ["gardens"] and deletes == []
    assert status["airbnb-villa"] != "ok"  # run still goes red
    assert "20261120" in mirrors["booking-gardens"] and "booking-cliffs" not in mirrors


def test_synced_event_moved_to_other_calendar_is_replaced():
    existing = {
        "cliffs": [],
        "gardens": [gev("moved", "2026-11-20", "2026-11-26", "airbnb-cliffs")],
    }
    existing["cliffs"].append(gev("hand", "2026-12-10", "2026-12-12"))
    inserts, deletes, _, _ = plan(
        {"airbnb-cliffs": feed(("20261120", "20261125", "Reserved"))}, existing, TODAY
    )
    assert deletes == [("gardens", "moved")]
    assert [a for a, _ in inserts] == ["cliffs"]


def test_cancel_deletes_only_synced_events_and_duplicates():
    existing = {
        "cliffs": [
            gev("keep", "2026-11-20", "2026-11-26", "airbnb-cliffs"),
            gev("dup", "2026-11-20", "2026-11-26", "airbnb-cliffs"),
            gev("gone", "2026-12-01", "2026-12-04", "airbnb-cliffs"),
            gev("manual", "2026-12-01", "2026-12-04"),
        ],
        "gardens": [],
    }
    feeds = {"airbnb-cliffs": feed(("20261120", "20261125", "Reserved"))}
    _, deletes, _, _ = plan(feeds, existing, TODAY)
    assert sorted(i for _, i in deletes) == ["dup", "gone"]


@pytest.mark.parametrize("bad", [OSError("timeout"), "<html>", feed()])
def test_failed_or_wiped_feed_keeps_events_and_blocks(bad):
    existing = {
        "cliffs": [
            gev("a", "2026-11-20", "2026-11-26", "airbnb-cliffs"),
            gev("b", "2026-12-01", "2026-12-04", "airbnb-cliffs"),
        ],
        "gardens": [],
    }
    inserts, deletes, mirrors, status = plan({"airbnb-cliffs": bad}, existing, TODAY)
    assert inserts == [] and deletes == []
    assert status["airbnb-cliffs"] != "ok"
    assert len(parse_ranges(mirrors["booking-cliffs"])) == 2


def test_single_checkout_is_not_a_wipe():
    existing = {"cliffs": [gev("a", "2026-11-20", "2026-11-26", "airbnb-cliffs")], "gardens": []}
    _, deletes, _, status = plan({"airbnb-cliffs": feed()}, existing, TODAY)
    assert deletes == [("cliffs", "a")] and status == {"airbnb-cliffs": "ok"}


def test_mirror_is_valid_and_deterministic():
    ics = mirror_ics([(D("2026-11-20"), D("2026-11-25")), (D("2026-11-25"), D("2026-11-27"))])
    assert ics == mirror_ics(
        [(D("2026-11-25"), D("2026-11-27")), (D("2026-11-20"), D("2026-11-25"))]
    )
    assert (
        ics.count("BEGIN:VEVENT") == 1 and "DTSTAMP:" in ics and "DTEND;VALUE=DATE:20261127" in ics
    )


def test_checkout_day_keeps_event_and_does_not_count_for_wipe():
    # Google still lists an event on its checkout day; the feed no longer has it.
    today = D("2026-11-25")
    existing = {
        "cliffs": [
            gev("left", "2026-11-20", "2026-11-26", "airbnb-cliffs"),  # checkout today
            gev("cancelled", "2026-12-01", "2026-12-04", "airbnb-cliffs"),
        ],
        "gardens": [],
    }
    _, deletes, _, status = plan({"airbnb-cliffs": feed()}, existing, today)
    assert deletes == [("cliffs", "cancelled")] and status == {"airbnb-cliffs": "ok"}


def fake_urlopen(monkeypatch, outcomes):
    """urlopen that raises/returns each outcome in turn; returns (calls, sleeps)."""
    calls, sleeps = [], []

    def urlopen(req, timeout):
        calls.append(req.full_url)
        out = outcomes[len(calls) - 1]
        if isinstance(out, Exception):
            raise out
        return io.BytesIO(out.encode())

    monkeypatch.setattr("channel_sync.urllib.request.urlopen", urlopen)
    monkeypatch.setattr("channel_sync.time.sleep", sleeps.append)
    return calls, sleeps


SECRET = "https://example.com/export.ics?t=SECRET"


def http_error(code):
    return urllib.error.HTTPError(SECRET, code, "x", {}, None)


def test_fetch_retries_a_network_blip(monkeypatch, capsys):
    calls, sleeps = fake_urlopen(monkeypatch, [urllib.error.URLError("timed out"), feed()])
    assert _fetch("airbnb-cliffs", SECRET) == feed()
    assert len(calls) == 2 and sleeps == [10]
    out = capsys.readouterr().out
    assert "airbnb-cliffs: download attempt 1 failed (URLError)" in out
    assert "SECRET" not in out


@pytest.mark.parametrize("err", [urllib.error.URLError("down"), http_error(503), http_error(429)])
def test_fetch_gives_up_after_the_last_attempt(monkeypatch, capsys, err):
    calls, _ = fake_urlopen(monkeypatch, [err] * 3)
    res = _fetch("airbnb-cliffs", SECRET)
    assert isinstance(res, OSError) and "SECRET" not in str(res)
    assert len(calls) == 3
    assert "SECRET" not in capsys.readouterr().out


@pytest.mark.parametrize(
    "start,error",
    [
        (b"", "TimeoutError"),  # not even a status line ends
        (b"HTTP/1.1 200 OK\r\nContent-Length: 1000\r\n\r\n", "TimeoutError"),
        (b"HTTP/1.1 200 OK\r\nContent-Length: 1000\r\n\r\ncut", "IncompleteRead"),
    ],
)
def test_fetch_ends_when_the_server_does_not(start, error):
    """A server that sends a byte now and then must not hold the sync for hours."""
    with socket.create_server(("127.0.0.1", 0)) as server:

        def serve():
            conn, _ = server.accept()
            with conn, contextlib.suppress(OSError):
                conn.recv(4096)
                conn.sendall(start)
                while not start.endswith(b"cut"):
                    conn.sendall(b"x")
                    time.sleep(0.05)

        threading.Thread(target=serve, daemon=True).start()
        url = f"http://127.0.0.1:{server.getsockname()[1]}"
        assert str(_fetch("airbnb-cliffs", url, attempts=1, limit=0.4)) == error


def test_fetch_does_not_retry_a_client_error(monkeypatch):
    calls, _ = fake_urlopen(monkeypatch, [http_error(404)])
    assert str(_fetch("booking-gardens", SECRET)) == "HTTPError 404"
    assert len(calls) == 1


def fake_google(monkeypatch, tmp_path, items):
    """main() in tmp_path with a calendar that returns items and refuses every write."""

    class Google:
        def __init__(self, _creds):
            pass

        def get(self, *_args, **_kwargs):
            page = {"items": items}
            return types.SimpleNamespace(raise_for_status=lambda: None, json=lambda: page)

        def post(self, *_args, **_kwargs):
            raise ConnectionError("Google went away")

        delete = post

    credentials = types.SimpleNamespace(from_service_account_info=lambda *_a, **_k: None)
    fakes = {
        "google": types.ModuleType("google"),
        "google.auth": types.ModuleType("google.auth"),
        "google.auth.transport": types.ModuleType("google.auth.transport"),
        "google.auth.transport.requests": types.SimpleNamespace(AuthorizedSession=Google),
        "google.oauth2": types.SimpleNamespace(
            service_account=types.SimpleNamespace(Credentials=credentials)
        ),
    }
    for name, module in fakes.items():
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GOOGLE_SERVICE_ACCOUNT_JSON", "{}")
    monkeypatch.setenv("CHANNEL_ICAL_URLS", json.dumps(dict.fromkeys(LISTINGS, "https://x")))


@pytest.mark.parametrize("change", ["booked", "cancelled", None])
def test_a_change_written_to_google_asks_for_another_run(monkeypatch, tmp_path, change):
    """Without the output the site offers a night just booked on Airbnb for 15 more minutes.
    A run that changed nothing must not ask, or every run would start another. The output
    is there before the first write, so a run that dies in the middle asks too."""
    output = tmp_path / "output"
    output.touch()

    old = [gev("old", "2099-02-01", "2099-02-06", "airbnb-cliffs")]
    fake_google(monkeypatch, tmp_path, old if change == "cancelled" else [])
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    booked = feed(("2099-01-06", "2099-01-09", "Reserved"))
    monkeypatch.setattr(
        channel_sync,
        "_fetch",
        lambda name, _url: booked if change == "booked" and name == "airbnb-cliffs" else feed(),
    )
    with pytest.raises(ConnectionError) if change else contextlib.nullcontext():
        channel_sync.main([])
    assert output.read_text() == ("google_changed=1\n" if change else "")


def test_a_run_started_by_the_workflow_never_starts_another():
    """Two sources that disagree would otherwise start runs without end."""
    workflow = pathlib.Path(__file__).parent.parent / ".github/workflows/sync-ical.yml"
    step = workflow.read_text(encoding="utf-8").split("- name: Show the change on the site")[1]
    assert "&& github.actor != 'github-actions[bot]' }}" in step.split("run:")[0]


CLOSED = "Airbnb (Not available)"


def stay(start, checkout):
    return nights([(D(start), D(checkout))])


def found(text, cliffs=(), gardens=(), listing="airbnb-cliffs", **others):
    feeds = {listing: text} | {name.replace("_", "-"): t for name, t in others.items()}
    return manual_blocks(feeds, {"cliffs": set(cliffs), "gardens": set(gardens)}, TODAY)[listing]


def test_block_set_by_hand_is_found_next_to_a_stay_from_google():
    # 15.02.2027 on Cliffs: closed by hand between two Booking stays.
    text = feed(("20270215", "20270216", CLOSED))
    cliffs = stay("2027-02-04", "2027-02-15") | stay("2027-02-16", "2027-02-24")
    assert found(text, cliffs) == stay("2027-02-15", "2027-02-16")


def test_villa_closed_after_an_apartment_stay_left_google_is_found():
    # 07.11-04.12.2027: the Gardens stay was removed from Google, the villa stayed closed.
    text = feed(("20270307", "20270314", CLOSED), ("20270607", "20270704", CLOSED))
    gardens = stay("2027-03-07", "2027-03-14")
    assert found(text, gardens=gardens, listing="airbnb-villa") == stay("2027-06-07", "2027-07-04")


def test_reservations_are_not_blocks():
    villa = feed(("20270318", "20270322", "Reserved"))
    cliffs = feed(("20270106", "20270109", "Reserved"), ("20270318", "20270322", CLOSED))
    assert not found(cliffs, stay("2027-03-18", "2027-03-22"), airbnb_villa=villa)


def test_minimum_nights_are_not_blocks():
    # A 1-night gap that minimum nights keep unbookable is simply absent from the export.
    google = stay("2027-01-09", "2027-01-22") | stay("2027-01-23", "2027-01-30")
    assert not found(feed(("20270109", "20270122", CLOSED)), google)


@pytest.mark.parametrize("prep", [1, 2])
def test_preparation_time_is_not_a_block(prep):
    before = (str(D("2027-01-06") - dt.timedelta(prep)).replace("-", ""), "20270106", CLOSED)
    after = ("20270109", str(D("2027-01-09") + dt.timedelta(prep)).replace("-", ""), CLOSED)
    own = ("20270106", "20270109", "Reserved")
    assert not found(feed(before, own, after))
    linked = feed(before, ("20270106", "20270109", CLOSED), after)
    assert not found(linked, stay("2027-01-06", "2027-01-09"), airbnb_villa=feed(own))


def test_block_on_one_side_of_an_airbnb_stay_or_longer_than_preparation_is_found():
    own = ("20270106", "20270109", "Reserved")
    assert found(feed(own, ("20270109", "20270110", CLOSED))) == stay("2027-01-09", "2027-01-10")
    both = feed(("20270101", "20270106", CLOSED), own, ("20270109", "20270114", CLOSED))
    assert found(both) == stay("2027-01-01", "2027-01-04") | stay("2027-01-11", "2027-01-14")


@pytest.mark.parametrize("next_stay", [None, "Reserved", CLOSED])
def test_block_before_an_airbnb_stay_with_a_same_day_turnover_is_found(next_stay):
    """The next stay comes from Google only, from Airbnb, or from a linked listing."""
    events = [("20270105", "20270106", CLOSED), ("20270106", "20270109", "Reserved")]
    if next_stay:
        events.append(("20270109", "20270122", next_stay))
    cliffs = stay("2027-01-06", "2027-01-22")
    assert found(feed(*events), cliffs) == stay("2027-01-05", "2027-01-06")


def test_nothing_is_judged_while_a_linked_feed_is_down(capsys):
    """A new villa stay closes Cliffs before the villa feed, and so Google, knows it."""
    closed = {"airbnb-cliffs": feed(("20270505", "20270510", CLOSED)), "airbnb-gardens": feed()}
    google = {"cliffs": set(), "gardens": set()}
    channel_sync.check_blocks(closed, google, TODAY, dry_run=True)
    assert "2027-05-05" not in capsys.readouterr().out
    channel_sync.check_blocks(closed | {"airbnb-villa": feed()}, google, TODAY, dry_run=True)
    assert "- Cliffs: od 2027-05-05 do 2027-05-10" in capsys.readouterr().out


def test_advance_notice_is_not_a_block_but_a_long_block_from_today_is():
    assert not found(feed(("20261107", "20261109", CLOSED)))
    busy_until_tomorrow = stay("2026-11-05", "2026-11-08")
    assert not found(feed(("20261107", "20261109", CLOSED)), busy_until_tomorrow)
    assert found(feed(("20261107", "20261120", CLOSED))) == stay("2026-11-14", "2026-11-20")
    assert found(feed(("20261110", "20261112", CLOSED))) == stay("2026-11-10", "2026-11-12")


def test_booking_window_is_not_a_block_even_around_a_stay():
    window = [("20270804", "20271108", CLOSED)]
    assert not found(feed(*window))
    window = [
        ("20270804", "20270901", CLOSED),
        ("20270901", "20270905", "Reserved"),
        ("20270905", "20271108", CLOSED),
    ]
    assert not found(feed(*window))
    block = ("20270701", "20270704", CLOSED)
    assert found(feed(block, *window)) == stay("2027-07-01", "2027-07-04")


def test_block_is_reported_once_and_after_two_days():
    night, day = D("2027-02-15"), dt.timedelta(days=1)
    seen = {"airbnb-cliffs": {night}}
    state, due = track_blocks({}, seen, TODAY)
    assert state == {"airbnb-cliffs": {"2027-02-15": "2026-11-07"}} and not due
    state, due = track_blocks(state, seen, TODAY + day)
    assert not due  # Airbnb may still be catching up with Google
    kept, due = track_blocks(state, {}, TODAY + 2 * day)
    assert kept == state and not due  # the feed failed: neither forgotten nor reported
    state, due = track_blocks(state, seen, TODAY + 2 * day)
    assert due == seen
    state = {"airbnb-cliffs": {"2027-02-15": REPORTED}}
    assert track_blocks(state, seen, TODAY + 9 * day) == (state, {})
    assert track_blocks(state, {"airbnb-cliffs": set()}, TODAY) == ({}, {})


@pytest.mark.parametrize("gh_works", [True, False])
def test_run_reports_the_block_and_retries_when_github_fails(monkeypatch, tmp_path, gh_works):
    """A block that could not be reported must not count as reported."""
    fake_google(monkeypatch, tmp_path, [])
    monkeypatch.setattr(
        channel_sync,
        "_fetch",
        lambda name, _url: (
            feed(("20990215", "20990217", CLOSED), ("20990301", "20990302", CLOSED))
            if name == "airbnb-gardens"
            else feed()
        ),
    )
    monkeypatch.setattr(channel_sync, "FEED_END", dt.timedelta(days=99999))
    state = tmp_path / "ical/manual_blocks.json"
    state.parent.mkdir()
    old = {"airbnb-gardens": {"2099-02-15": "2026-01-01", "2099-02-16": "2026-01-01"}}
    state.write_text(json.dumps(old))
    calls = []

    def gh(cmd, **_kwargs):
        calls.append(cmd)
        if not gh_works:
            raise channel_sync.subprocess.CalledProcessError(1, cmd)

    monkeypatch.setattr(channel_sync.subprocess, "run", gh)
    assert channel_sync.main(["--dry-run"]) == 0 and not calls
    assert channel_sync.main([]) == (0 if gh_works else 1)
    new = json.loads(state.read_text())["airbnb-gardens"]
    assert new["2099-02-15"] == (REPORTED if gh_works else "2026-01-01")
    assert new["2099-03-01"] != REPORTED  # first seen in this run
    if gh_works:
        body = calls[-1][calls[-1].index("--body") + 1]
        assert (
            "- Gardens: od 2099-02-15 do 2099-02-17 (nocy: 2)" in body and "2099-03-01" not in body
        )
        assert "--assignee" not in calls[-1]  # GitHub would mail the repo owner about a booking
        assert channel_sync.main([]) == 0 and len(calls) == 2


def test_broken_state_file_does_not_stop_the_bookings(monkeypatch, tmp_path):
    fake_google(monkeypatch, tmp_path, [])
    monkeypatch.setattr(channel_sync, "_fetch", lambda _name, _url: feed())
    (tmp_path / "ical").mkdir()
    (tmp_path / "ical/manual_blocks.json").write_text("{")
    with pytest.raises(json.JSONDecodeError):  # the run goes red
        channel_sync.main([])
    assert (tmp_path / "ical/mirror/booking-cliffs.ics").exists()


def test_workflow_may_open_the_issue():
    workflow = pathlib.Path(__file__).parent.parent / ".github/workflows/sync-ical.yml"
    text = workflow.read_text(encoding="utf-8")
    assert "  issues: write" in text.split("\njobs:")[0]
    step = text.split("id: channels")[1].split("- name:")[0]
    assert "GH_TOKEN: ${{ github.token }}" in step
