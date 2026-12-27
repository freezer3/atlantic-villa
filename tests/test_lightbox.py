"""Behaviour of the gallery lightbox: which photo file it shows and fetches."""

from __future__ import annotations

import pathlib
import shutil
import subprocess

import pytest

TESTS = pathlib.Path(__file__).resolve().parent


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page script")
def test_lightbox_fetches_bigger_files_only_when_needed():
    run = subprocess.run(
        ["node", str(TESTS / "lightbox_harness.js"), str(TESTS.parent / "index.html")],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert run.returncode == 0, run.stderr
