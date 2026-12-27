"""Runs the language scripts of index.html in node: which language opens, and what a click does."""

from __future__ import annotations

import json
import pathlib
import re
import shutil
import subprocess

import pytest

HTML = (pathlib.Path(__file__).resolve().parent.parent / "index.html").read_text(encoding="utf-8")
HEAD = re.search(r"<script>(.*?)</script>", HTML, re.S)[1]
REMEMBER = re.search(r"      const PAGE_LANG = .*?\n      }\n", HTML, re.S)[0]
BOOTSTRAP = re.search(r"// Bootstrap: apply the language.*?\n      \}\)\(\);\n", HTML, re.S)[0]

HARNESS = """
const { search = '', pageLang, stored, blocked, browser = 'en-GB', click } = OPTIONS;
let saved = stored ?? null, shown, prevented = false;
const refuse = () => { throw new Error('storage is blocked'); };
globalThis.localStorage = {
  getItem: () => (blocked ? refuse() : saved),
  setItem: (_, value) => (blocked ? refuse() : (saved = value)),
};
Object.defineProperty(globalThis, 'navigator', { value: { language: browser } });
globalThis.location = { href: 'https://atlanticvilla.net/' + search, search };
globalThis.history = { replaceState: (_, __, url) => (location.href = String(url)) };
const links = ['pl', 'en', 'es'].map((lang) => ({
  dataset: { setLang: lang },
  addEventListener(_, listener) { this.listener = listener; },
}));
globalThis.document = {
  documentElement: {
    dataset: { pageLang },
    getAttribute: () => pageLang ?? null,
    classList: { add() {}, remove() {} },
  },
  querySelectorAll: () => links,
};
HEAD
const setLang = (lang) => (shown = lang);
REMEMBER
BOOTSTRAP
if (click) {
  const link = links.find((one) => one.dataset.setLang === click.lang);
  link.listener({ ...click, preventDefault: () => (prevented = true) });
}
console.log(JSON.stringify({ shown, saved, prevented, address: location.href }));
"""


def visit(**options) -> dict:
    script = HARNESS.replace("OPTIONS", json.dumps(options), 1)
    for name, code in (("HEAD", HEAD), ("REMEMBER", REMEMBER), ("BOOTSTRAP", BOOTSTRAP)):
        script = script.replace(f"\n{name}\n", f"\n{code}\n", 1)
    run = subprocess.run(["node", "-e", script], check=True, timeout=30, capture_output=True)
    return json.loads(run.stdout)


pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
HOME = "https://atlanticvilla.net/"


def test_the_choice_in_the_address_wins_and_is_saved():
    page = visit(search="?lang=en&utm_source=x", stored="pl")
    assert (page["shown"], page["saved"]) == ("en", "en")
    assert page["address"] == f"{HOME}?utm_source=x"


def test_without_storage_the_address_keeps_the_choice():
    page = visit(search="?lang=en", blocked=True, browser="pl-PL")
    assert (page["shown"], page["address"]) == ("en", f"{HOME}?lang=en")


def test_a_returning_guest_gets_the_saved_language_else_the_browser_one():
    assert visit(stored="es")["shown"] == "es"
    assert visit(browser="pl-PL")["shown"] == "pl"
    assert visit(browser="de-DE")["shown"] == "en"
    unknown = visit(search="?lang=de", stored="pl")
    assert (unknown["shown"], unknown["saved"]) == ("pl", "pl")


def test_a_language_page_shows_its_language_and_saves_nothing_by_itself():
    page = visit(pageLang="pl", stored="es", search="?lang=en")
    assert (page["shown"], page["saved"]) == ("pl", "es")


def test_a_click_on_the_home_page_switches_in_place():
    page = visit(click={"lang": "pl"})
    assert (page["shown"], page["saved"], page["prevented"]) == ("pl", "pl", True)


def test_a_click_on_a_language_page_follows_the_link_unless_it_is_already_open():
    other = visit(pageLang="pl", click={"lang": "en"})
    assert (other["saved"], other["prevented"]) == ("en", False)
    assert visit(pageLang="pl", click={"lang": "pl"})["prevented"]


def test_a_click_that_opens_a_new_tab_is_left_to_the_browser():
    page = visit(click={"lang": "pl", "metaKey": True})
    assert (page["shown"], page["saved"], page["prevented"]) == ("en", None, False)
