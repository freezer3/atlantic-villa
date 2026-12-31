"""Villa Atlantic channel sync: Airbnb / Booking.com <-> Google Calendar.

Google Calendar (the Cliffs and Gardens calendars) is the single place where
every booking lives. Each run:

1. **Platforms -> Google.** Fetches each listing's iCal *export* and makes the
   matching Google calendar(s) hold exactly one event per reservation
   ("Airbnb · Cliffs", ...). Events it creates carry the private extended
   property ``source=channel-sync`` + ``listing=<name>``; it never touches any
   other event. A whole-villa listing writes into both calendars.
2. **Google -> platforms.** Writes ``ical/mirror/<listing>.ics``: every busy
   night of that listing's apartment(s) *except* the listing's own
   reservations. Airbnb / Booking import these files (served by GitHub Pages at
   https://atlanticvilla.net/ical/mirror/<listing>.ics) and close those dates.

Safety rules (tests in tests/test_channel_sync.py):

- A download that fails on the network, with a 5xx or with a 429 is retried
  twice (_fetch). A feed that still fails to download, is not iCal, or
  suddenly goes from >= 2 synced reservations to 0 is skipped: its existing
  events stay in Google and stay blocked in every mirror. The script still
  finishes every healthy listing, then exits 1, so the run goes red and
  alert-router.yml opens one issue per outage (assigned to the owner = an
  email) and closes it on recovery.
- Airbnb: only ``SUMMARY:Reserved`` events are reservations. "Airbnb (Not
  available)" covers prep time, advance notice and dates Airbnb closed because
  of an imported calendar; syncing those back would loop.
- Booking.com labels every event "CLOSED - Not available". The extranet export
  setting is "Tylko zarezerwowane daty" (reservations only; verified 1:1
  against the reservation list on 08.11.2026), so every event is synced.
  Keep that setting (README); any extra closures would fail safe as blocks.
- Unknown Airbnb summaries and feeds without BEGIN/END:VCALENDAR fail the
  listing (format drift or a truncated download), same as a failed download.
- An apartment whose Google calendar no longer holds any of the >= 2 future
  stays in its site feed looks wiped: nothing is written to that
  calendar and its mirrors keep the last file (looks_wiped).
- A night somebody closed by hand on Airbnb stays closed when its stay leaves Google.
  manual_blocks finds such nights in the Airbnb exports, and after BLOCK_GRACE they go into
  one GitHub issue (report_blocks). Booking.com is not covered: its export holds only
  reservations and its public page does not say why a night is closed.
- airbnb-villa gets no mirror (NO_MIRROR): Airbnb's native villa link already
  spreads the apartment imports to the villa.
- Checkout day: platform DTEND is the checkout day. Google events are written
  with end = checkout + 1 to match how bookings are entered by hand
  (README: "data końcowa to dzień wymeldowania"), so sanitize_ical's one-day
  shift treats both the same and the checkout day stays bookable.

CLI (the sync workflow runs it after the website feed step):

    python3 scripts/channel_sync.py [--dry-run]

Env (both are repo secrets): GOOGLE_SERVICE_ACCOUNT_JSON (service-account key
with "Make changes to events" on both calendars) and CHANNEL_ICAL_URLS, a JSON
object {listing: export URL} with exactly the LISTINGS keys (else exit 1,
nothing written). Without GOOGLE_SERVICE_ACCOUNT_JSON the script prints a
notice and exits 0.

In Actions it sets the step output ``google_changed=1`` before writing to Google;
the workflow then starts itself once more, so the site shows the change at once.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import pathlib
import subprocess
import sys
import threading
import time
import urllib.request
from collections.abc import Iterable
from zoneinfo import ZoneInfo

from sanitize_ical import parse_events
from sync_guard import future

CALENDARS = {
    "cliffs": "b2a835e6bed7c0910197c6510d83e2183cd6a0ef16dc04db27d6126d82f53f8b"
    "@group.calendar.google.com",
    "gardens": "38db9cfe40fa5b786c8dda63f375310c28e3a776d2b47db18d12b90c94131042"
    "@group.calendar.google.com",
}
# listing -> (platform, label shown in Google Calendar, apartments it occupies)
LISTINGS: dict[str, tuple[str, str, tuple[str, ...]]] = {
    "airbnb-villa": ("Airbnb", "cała willa", ("cliffs", "gardens")),
    "airbnb-cliffs": ("Airbnb", "Cliffs", ("cliffs",)),
    "airbnb-gardens": ("Airbnb", "Gardens", ("gardens",)),
    "booking-cliffs": ("Booking", "Cliffs", ("cliffs",)),
    "booking-gardens": ("Booking", "Gardens", ("gardens",)),
}
# Listings with no mirror. The villa is natively linked to Cliffs and Gardens in Airbnb,
# so a block imported on the villa spreads to both apartments (seen 08.11.2026); the
# apartment imports reach the villa through that link instead.
NO_MIRROR = {"airbnb-villa"}
AIRBNB_SUMMARIES = {"Reserved", "Airbnb (Not available)"}
MIRROR_DIR = pathlib.Path("ical/mirror")
TAG = "channel-sync"
DAY = dt.timedelta(days=1)
API = "https://www.googleapis.com/calendar/v3/calendars"
# Airbnb listing -> {night closed by hand: the day it was first seen, or REPORTED}
BLOCKS_FILE = pathlib.Path("ical/manual_blocks.json")
REPORTED = "reported"
# Calendar days, so over 24 h. Airbnb re-reads the mirrors and updates linked listings within hours.
BLOCK_GRACE = 2 * DAY
MAX_NOTICE = 7 * DAY  # the longest advance notice Airbnb offers
MAX_PREP = 2  # nights on each side of a stay, the longest preparation time Airbnb offers
FEED_END = 360 * DAY  # Airbnb exports a year ahead; its booking window closes nights up to the end

Range = tuple[dt.date, dt.date]  # (check-in, checkout), checkout exclusive


def ical_range(ev: dict) -> Range | None:
    """(start, checkout) of a parsed all-day iCal event, None if it is timed."""
    if ev["start"] and ev["end"] and len(ev["start"]) == len(ev["end"]) == 10:
        return dt.date.fromisoformat(ev["start"]), dt.date.fromisoformat(ev["end"])
    return None


def reservations(listing: str, text: str, today: dt.date) -> set[Range]:
    """Current and future reservations in a platform export. Raises ValueError
    on anything that does not look like a sane feed, so the caller keeps the
    last-good state instead of deleting bookings."""
    platform = LISTINGS[listing][0]
    if "BEGIN:VCALENDAR" not in text or "END:VCALENDAR" not in text:
        raise ValueError("response is not a complete iCal feed")
    events = parse_events(text)
    if text.count("BEGIN:VEVENT") != len(events):
        raise ValueError("feed has events without a unique UID; format changed?")
    out = set()
    for ev in events.values():
        if platform == "Airbnb":
            # An unknown label could be a reservation; skipping it would delete the booking.
            if ev.get("summary") not in AIRBNB_SUMMARIES:
                raise ValueError(f"unknown Airbnb event {ev.get('summary')!r}; format changed?")
            if ev["summary"] != "Reserved":
                continue
        rng = ical_range(ev)
        if rng is None:
            raise ValueError(f"unexpected non all-day event {ev['start']} -> {ev['end']}")
        if rng[1] <= today or rng[1] <= rng[0]:
            continue
        out.add(rng)
    return out


def gcal_range(ev: dict) -> Range | None:
    """Google event -> (start, checkout). All-day events end one day after
    checkout (the hand-entry convention); timed events end on checkout day."""
    s, e = ev["start"], ev["end"]
    if "date" in s:
        rng = (dt.date.fromisoformat(s["date"]), dt.date.fromisoformat(e["date"]) - DAY)
    else:
        rng = (dt.date.fromisoformat(s["dateTime"][:10]), dt.date.fromisoformat(e["dateTime"][:10]))
    return rng if rng[1] > rng[0] else None


def source(ev: dict) -> str | None:
    props = ev.get("extendedProperties", {}).get("private", {})
    return props.get("listing") if props.get("source") == TAG else None


def event_body(listing: str, rng: Range) -> dict:
    platform, label, _ = LISTINGS[listing]
    return {
        "summary": f"{platform} · {label}",
        "description": (
            f"Dodane automatycznie z {platform} ({listing}). Tytuł i opis możesz zmieniać "
            f"(np. dopisać gościa). Dat nie zmieniaj i nie usuwaj: odwołanie lub zmiana dat "
            f"tylko w {platform}, kalendarz poprawi się sam."
        ),
        "start": {"date": rng[0].isoformat()},
        "end": {"date": (rng[1] + DAY).isoformat()},
        "transparency": "opaque",
        "extendedProperties": {"private": {"source": TAG, "listing": listing}},
    }


def merge(ranges: list[Range]) -> list[Range]:
    out: list[Range] = []
    for start, checkout in sorted(ranges):
        if out and start <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], checkout))
        else:
            out.append((start, checkout))
    return out


def mirror_ics(ranges: list[Range]) -> str:
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Villa Atlantic//channel-sync//EN",
        "CALSCALE:GREGORIAN",
    ]
    for start, checkout in merge(ranges):
        lines += [
            "BEGIN:VEVENT",
            f"UID:{start:%Y%m%d}-{checkout:%Y%m%d}@atlanticvilla.net",
            f"DTSTAMP:{start:%Y%m%d}T000000Z",
            f"DTSTART;VALUE=DATE:{start:%Y%m%d}",
            f"DTEND;VALUE=DATE:{checkout:%Y%m%d}",
            "SUMMARY:Not available",
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


def looks_wiped(site_feed: str, events: list[dict], today: dt.date) -> bool:
    """None of the >= 2 future stays in the last published site feed
    (ical/<apt>.ics, kept at last-good by sync_guard) is still in Google,
    matched by UID like sync_guard.is_wipe (site UID = Google iCalUID, checked
    live 08.11.2026). Leftover or newly added events do not hide the wipe. Holds
    until confirm_wipe_apt publishes the new feed, or until fewer than 2 held
    stays are still ahead."""
    held = future(parse_events(site_feed), today)
    return len(held) >= 2 and not held.keys() & {ev.get("iCalUID") for ev in events}


def plan(
    feeds: dict[str, str | Exception],
    existing: dict[str, list[dict]],
    today: dt.date,
    wiped: frozenset[str] = frozenset(),
):
    """Pure core. feeds: listing -> export text, or the fetch exception
    (listings without a URL are absent). existing: apartment -> current and
    future Google events. wiped: apartments whose calendar looks wiped (see
    looks_wiped); nothing is written to them and their mirrors keep the old
    file, while a whole-villa listing still syncs the healthy apartment.
    Returns (inserts [(apt, body)], deletes [(apt, id)],
    mirrors {listing: ics}, status {listing: "ok" | error})."""
    status: dict[str, str] = {}
    want: dict[str, set[Range]] = {}
    for listing, text in feeds.items():
        units = LISTINGS[listing][2]
        try:
            if isinstance(text, Exception):
                raise ValueError(f"download failed: {text}")
            res = reservations(listing, text, today)
            synced = {
                rng
                for u in units
                for ev in existing[u]
                if source(ev) == listing and (rng := gcal_range(ev)) and rng[1] > today
            }
            if not res and len(synced) >= 2:
                raise ValueError(f"feed went from {len(synced)} reservations to 0; kept them")
        except ValueError as err:
            status[listing] = str(err)
            continue
        status[listing] = "ok"
        want[listing] = res

    # Refilling a wiped calendar would hide the wipe from the site's guard, and its
    # mirrors would drop every hand booking, so touch nothing there.
    for listing in want:
        if hit := wiped & set(LISTINGS[listing][2]):
            status[listing] = (
                f"calendar {', '.join(sorted(hit))} looks wiped; changed nothing there"
            )

    inserts: list[tuple[str, dict]] = []
    deletes: list[tuple[str, str]] = []
    busy: dict[str, list[tuple[Range, str | None]]] = {u: [] for u in CALENDARS}
    for unit, events in existing.items():
        if unit in wiped:
            continue
        seen: set[tuple[str, Range]] = set()
        for ev in events:
            listing, rng = source(ev), gcal_range(ev)
            if rng and rng[1] <= today:
                continue  # checkout today: no longer in the feed, keep it as history
            if listing in want and (
                rng not in want[listing]
                or (listing, rng) in seen
                or unit not in LISTINGS[listing][2]  # moved to the other calendar by hand
            ):
                deletes.append((unit, ev["id"]))  # cancelled, moved, or a duplicate
                continue
            seen.add((listing, rng))
            if rng:
                busy[unit].append((rng, listing))
        for listing, ranges in want.items():
            if unit in LISTINGS[listing][2]:
                for rng in sorted(ranges - {r for (src, r) in seen if src == listing}):
                    inserts.append((unit, event_body(listing, rng)))
                    busy[unit].append((rng, listing))

    mirrors = {
        listing: mirror_ics([rng for u in units for rng, src in busy[u] if src != listing])
        for listing, (_, _, units) in LISTINGS.items()
        if listing not in NO_MIRROR and not wiped & set(units)  # wiped: keep the old file
    }
    return inserts, deletes, mirrors, status


def nights(ranges: Iterable[Range]) -> set[dt.date]:
    return {start + DAY * i for start, checkout in ranges for i in range((checkout - start).days)}


def manual_blocks(
    feeds: dict[str, str], google: dict[str, set[dt.date]], today: dt.date
) -> dict[str, set[dt.date]]:
    """Airbnb listing -> nights closed on Airbnb that are free in Google. feeds: healthy
    Airbnb exports; google: apartment -> busy nights.

    "Airbnb (Not available)" covers Airbnb's own rules too, told apart by their place: advance
    notice runs on from today, the booking window runs to the end of the export, preparation
    time lies on both sides of a stay, where no other stay is. A block that touches one of the
    first two is found once the days have moved on. Minimum nights and the listing's own import
    are not in the export (compared night by night with the host calendars, 31.12.2026)."""
    stays: dict[str, set[Range]] = {}
    closed: dict[str, set[dt.date]] = {}
    for listing, text in feeds.items():
        events = [(ev["summary"], ical_range(ev)) for ev in parse_events(text).values()]
        stays[listing] = {rng for summary, rng in events if rng and summary == "Reserved"}
        closed[listing] = nights(rng for summary, rng in events if rng and summary != "Reserved")

    found = {}
    for listing, shut in closed.items():
        units = LISTINGS[listing][2]
        reserved = nights(stays[listing])
        exported = shut | reserved
        busy = reserved.union(*(google[unit] for unit in units))
        unexplained = shut - busy
        taken = shut | busy
        rules = set()
        night = today
        while night in taken and night < today + MAX_NOTICE:
            rules.add(night)
            night += DAY
        night = max(exported, default=today)
        if night >= today + FEED_END:
            while night in exported:
                rules.add(night)
                night -= DAY
        for other, ranges in stays.items():
            if not set(units) & set(LISTINGS[other][2]):
                continue
            for start, checkout in ranges:  # a linked listing's stay brings its preparation too
                for i in range(MAX_PREP):
                    before, after = start - DAY * (i + 1), checkout + DAY * i
                    if after not in unexplained or (before >= today and before not in unexplained):
                        break
                    rules |= {before, after}
        found[listing] = {night for night in unexplained - rules if night >= today}
    return found


def track_blocks(
    state: dict[str, dict[str, str]], found: dict[str, set[dt.date]], today: dt.date
) -> tuple[dict[str, dict[str, str]], dict[str, set[dt.date]]]:
    """(new BLOCKS_FILE content, nights to report now). A listing missing from found (its feed
    failed) keeps its entry; a night that is no longer blocked is forgotten."""
    new = dict(state)
    due = {}
    for listing, blocked in found.items():
        old = state.get(listing, {})
        new[listing] = {str(night): old.get(str(night), str(today)) for night in sorted(blocked)}
        due[listing] = {
            dt.date.fromisoformat(night)
            for night, seen in new[listing].items()
            if seen != REPORTED and today - dt.date.fromisoformat(seen) >= BLOCK_GRACE
        }
    return {k: v for k, v in new.items() if v}, {k: v for k, v in due.items() if v}


def blocks_text(blocks: dict[str, set[dt.date]]) -> str:
    return "\n".join(
        f"- {LISTINGS[listing][1]}: od {start} do {checkout} (nocy: {(checkout - start).days})"
        for listing, blocked in blocks.items()
        for start, checkout in merge([(night, night + DAY) for night in blocked])
    )


def report_blocks(due: dict[str, set[dt.date]]) -> bool:
    """Open one issue. Unassigned, unlike the outage issues of alert-router.yml: GitHub mails
    the assignee, and bookings are not the repo owner's to handle."""
    body = f"""Te noce są wolne w Kalendarzu Google, a na Airbnb zamknięte od ponad doby:

{blocks_text(due)}

To blokada założona ręcznie na Airbnb, w tej ofercie albo w połączonej. Sama się nie otworzy.

- Termin ma być wolny: zdejmij blokadę w kalendarzu Airbnb.
- Termin ma być zajęty: wpisz go do Kalendarza Google, wtedy zamkną go też strona i Booking.

Decydują osoby, które prowadzą rezerwacje willi. To nie jest błąd w kodzie. Tych samych nocy
synchronizacja nie zgłosi drugi raz, więc zamknij issue po decyzji."""
    title = "Airbnb: zamknięte noce, które w Google są wolne"
    label = "portal-blocks"
    try:
        for cmd in (
            ["label", "create", label, "--force", "--description", "Night closed by hand"],
            ["issue", "create", "--label", label, "--title", title, "--body", body],
        ):
            subprocess.run(["gh", *cmd], check=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as err:
        print(f"could not report the blocked nights ({type(err).__name__}), next run tries again")
        return False
    return True


def google_nights(
    existing: dict[str, list[dict]], inserts: list[tuple[str, dict]], deletes: list[tuple[str, str]]
) -> dict[str, set[dt.date]]:
    """Apartment -> busy nights once the planned changes are written."""
    gone = {ev_id for _, ev_id in deletes}
    return {
        unit: nights(
            rng
            for ev in [ev for ev in events if ev["id"] not in gone]
            + [body for apt, body in inserts if apt == unit]
            if (rng := gcal_range(ev))
        )
        for unit, events in existing.items()
    }


def check_blocks(
    healthy: dict[str, str], google: dict[str, set[dt.date]], today: dt.date, dry_run: bool = False
) -> bool:
    """Compare, print, report and save the state. False when a due report did not go out."""
    airbnb = {name: text for name, text in healthy.items() if LISTINGS[name][0] == "Airbnb"}
    # A stay on a linked listing whose feed is down is closed here and unknown to Google.
    down = {
        unit
        for name, (platform, _, units) in LISTINGS.items()
        if platform == "Airbnb" and name not in healthy
        for unit in units
    }
    found = {
        name: blocked
        for name, blocked in manual_blocks(airbnb, google, today).items()
        if not down & set(LISTINGS[name][2])
    }
    if any(found.values()):
        print(f"closed on Airbnb, free in Google:\n{blocks_text(found)}")
    if dry_run:
        return True
    state = json.loads(BLOCKS_FILE.read_text("utf-8")) if BLOCKS_FILE.exists() else {}
    state, due = track_blocks(state, found, today)
    sent = not due or report_blocks(due)
    if sent:
        for listing, blocked in due.items():
            state[listing] |= {str(night): REPORTED for night in blocked}
    BLOCKS_FILE.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", "utf-8")
    return sent


def _list_events(session, cal_id: str, today: dt.date) -> list[dict]:
    items, token = [], None
    while True:
        params = {"timeMin": f"{today}T00:00:00Z", "singleEvents": "true", "maxResults": 2500}
        if token:
            params["pageToken"] = token
        r = session.get(f"{API}/{cal_id}/events", params=params, timeout=30)
        r.raise_for_status()
        data = r.json()
        items += [ev for ev in data.get("items", []) if ev.get("status") != "cancelled"]
        token = data.get("nextPageToken")
        if not token:
            return items


def _download(req: urllib.request.Request, limit: float) -> str:
    """The body, or TimeoutError after `limit` seconds in all. urlopen's own timeout only
    bounds one wait: it starts again for every address of the host and every byte sent."""
    result: list[str | Exception] = []

    def run():
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                result.append(resp.read().decode("utf-8", "replace"))
        except Exception as err:
            result.append(err)

    thread = threading.Thread(target=run, daemon=True)  # daemon: a stuck one never blocks exit
    thread.start()
    thread.join(limit)
    if not result:
        raise TimeoutError
    if isinstance(result[0], Exception):
        raise result[0]
    return result[0]


def _fetch(
    listing: str, url: str, attempts: int = 3, wait: float = 10, limit: float = 45
) -> str | Exception:
    """Export text, or the last error. A dropped connection or a timeout is retried, so
    one network blip does not fail the run (URLError on a single listing, 11-12.2026);
    an outage that outlasts the retries still fails that listing. HTTP 4xx (a revoked
    or wrong URL) is not retried."""
    for attempt in range(1, attempts + 1):
        try:  # Request() too: a malformed URL's error text would print the token
            req = urllib.request.Request(url, headers={"User-Agent": "villa-atlantic-sync/1.0"})
            return _download(req, limit)
        except Exception as err:  # reported per listing; never echo err: it can contain the token
            code = getattr(err, "code", "")
            short = " ".join(str(x) for x in (type(err).__name__, code) if x)
            if attempt == attempts or (isinstance(code, int) and 400 <= code < 500 and code != 429):
                return OSError(short)
            print(f"{listing}: download attempt {attempt} failed ({short}), retrying")
            time.sleep(wait)
    raise AssertionError("unreachable")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dry-run", action="store_true", help="print changes, write nothing")
    args = ap.parse_args(argv)
    key = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON")
    if not key:
        print("GOOGLE_SERVICE_ACCOUNT_JSON not set; channel sync skipped.")
        return 0

    from google.auth.transport.requests import AuthorizedSession
    from google.oauth2 import service_account

    creds = service_account.Credentials.from_service_account_info(
        json.loads(key), scopes=["https://www.googleapis.com/auth/calendar.events"]
    )
    session = AuthorizedSession(creds)
    today = dt.datetime.now(ZoneInfo("Atlantic/Canary")).date()
    existing = {apt: _list_events(session, cal, today) for apt, cal in CALENDARS.items()}
    urls = json.loads(os.environ.get("CHANNEL_ICAL_URLS") or "{}")
    if set(urls) != set(LISTINGS):
        # A missing or misspelled key would silently stop syncing that listing.
        print(f"CHANNEL_ICAL_URLS keys must be exactly {sorted(LISTINGS)}; got {sorted(urls)}")
        return 1
    feeds = {name: _fetch(name, urls[name]) for name in LISTINGS}
    site = {u: pathlib.Path(f"ical/{u}.ics") for u in CALENDARS}
    wiped = frozenset(
        u
        for u, path in site.items()
        if path.exists() and looks_wiped(path.read_text(encoding="utf-8"), existing[u], today)
    )
    inserts, deletes, mirrors, status = plan(feeds, existing, today, wiped)
    # Check-in..checkout as the platforms show it (Google's end date is checkout + 1).
    for apt, body in inserts:
        start, checkout = gcal_range(body)
        print(f"+ {apt}: {body['summary']} {start}..{checkout}")
    by_id = {ev["id"]: ev for events in existing.values() for ev in events}
    for apt, ev_id in deletes:
        ev = by_id[ev_id]
        rng = gcal_range(ev)
        dates = f"{rng[0]}..{rng[1]}" if rng else "no nights"
        print(f"- {apt}: {source(ev)} {dates} (event {ev_id})")
    for name, state in sorted(status.items()):
        print(f"{name}: {state}")
    failed = any(state != "ok" for state in status.values())
    google = google_nights(existing, inserts, deletes)
    healthy = {name: text for name, text in feeds.items() if status[name] == "ok"}
    if args.dry_run:
        check_blocks(healthy, google, today, dry_run=True)
        return int(failed)

    # Mirrors first: they are already complete, so a failing Google write never stops
    # hand entries from reaching the platforms.
    MIRROR_DIR.mkdir(parents=True, exist_ok=True)
    for name, ics in mirrors.items():
        (MIRROR_DIR / f"{name}.ics").write_text(ics, encoding="utf-8")
    # Before the writes: a run that dies halfway may already have changed Google.
    if (inserts or deletes) and (output := os.environ.get("GITHUB_OUTPUT")):
        with open(output, "a", encoding="utf-8") as f:
            f.write("google_changed=1\n")
    for apt, body in inserts:
        session.post(f"{API}/{CALENDARS[apt]}/events", json=body, timeout=30).raise_for_status()
    for apt, ev_id in deletes:
        r = session.delete(f"{API}/{CALENDARS[apt]}/events/{ev_id}", timeout=30)
        if r.status_code != 410:  # 410 = already deleted
            r.raise_for_status()
    # Last: a problem with the report must not stop the bookings.
    return int(not check_blocks(healthy, google, today) or failed)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
