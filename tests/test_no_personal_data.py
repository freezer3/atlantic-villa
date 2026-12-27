"""This repository is public: a guest's or an owner's private address must not land in it.

Every e-mail address in a tracked text file is at a domain of ours or one made for examples,
or it is one the site already publishes.
"""

from __future__ import annotations

import pathlib
import re
import subprocess

import pytest

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
ADDRESS = re.compile(rb"[\w.%+-]+@[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}")
# google.com: the calendar's event ids look like addresses.
OPEN_DOMAINS = {
    "atlanticvilla.net",
    "example.com",
    "example.org",
    "google.com",
    "group.calendar.google.com",
}
NOT_ADDRESSES = re.compile(r"git@github\.com|.+\.(?:avif|jpe?g|png|svg|webp)", re.I)
FOLD = re.compile(rb"\r?\n[ \t]")
CONTACT = re.compile(r'(?:mailto:|formsubmit\.co/)([^"?]+@[^"?]+)')


def private_addresses(text: bytes, published: set[str]) -> set[str]:
    """Also the %40 form of a link and an address folded over two lines of a calendar feed."""
    plain = FOLD.sub(b"", text) if b"BEGIN:VCALENDAR" in text else text
    found = {match.decode() for match in ADDRESS.findall(plain.replace(b"%40", b"@"))}
    return {
        address
        for address in found - published
        if address.partition("@")[2].lower() not in OPEN_DOMAINS
        and not address.endswith(".iam.gserviceaccount.com")
        and not NOT_ADDRESSES.fullmatch(address)
    }


def test_no_private_address_in_a_tracked_file():
    published = set(CONTACT.findall((REPO_ROOT / "index.html").read_text(encoding="utf-8")))
    listed = subprocess.run(
        ["git", "ls-files", "-z"], cwd=REPO_ROOT, capture_output=True, text=True, check=True
    )
    leaks = {
        name: len(private)
        for name in listed.stdout.split("\0")
        if name and b"\0" not in (content := (REPO_ROOT / name).read_bytes())
        if (private := private_addresses(content, published))
    }
    assert not leaks, f"private e-mail addresses (count per file): {leaks}"


@pytest.mark.parametrize("form", ["{}@{}", "{}%40{}", "{}@\r\n {}"])
def test_the_check_finds_a_private_address(form):
    private = "@".join(("someone.private", "mail.example"))
    text = (
        f"BEGIN:VCALENDAR\r\nX:mailto:{form.format('someone.private', 'mail.example')}\r\n".encode()
    )
    assert private_addresses(text, set()) == {private}
    assert private_addresses(text, {private}) == set()


def test_the_check_passes_what_only_looks_like_an_address():
    text = b'UID:abc@google.com\r\n<img src="hero@2x.webp"> git@github.com:owner/site.git'
    assert private_addresses(text, set()) == set()
    text = b"Write to info@atlanticvilla.net\n or call"
    assert private_addresses(text, set()) == set()
