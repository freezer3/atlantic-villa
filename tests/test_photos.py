"""Behaviour of sw.js, which keeps a guest's photos on their device."""

from __future__ import annotations

import pathlib
import shutil
import subprocess

import pytest

TESTS = pathlib.Path(__file__).resolve().parent


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the worker")
def test_photos_are_saved_and_never_go_stale():
    run = subprocess.run(
        ["node", str(TESTS / "photos_harness.js"), str(TESTS.parent / "sw.js")],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert run.returncode == 0, run.stderr
