"""Behaviour of the availability calendar: which days it shows as booked, free or unknown."""

from __future__ import annotations

import os
import pathlib
import shutil
import subprocess

import pytest

TESTS = pathlib.Path(__file__).resolve().parent


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page script")
@pytest.mark.parametrize(
    "zone", ["Atlantic/Canary", "America/Los_Angeles", "Asia/Tokyo", "America/Santiago"]
)
def test_calendar_days_and_recovery(zone: str):
    run = subprocess.run(
        [
            "node",
            str(TESTS / "calendar_harness.js"),
            str(TESTS.parent / "index.html"),
            str(TESTS / "fixtures" / "ical"),
        ],
        capture_output=True,
        text=True,
        timeout=30,
        env={**os.environ, "TZ": zone},
    )
    assert run.returncode == 0, run.stderr
