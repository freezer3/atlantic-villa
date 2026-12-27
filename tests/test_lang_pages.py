"""/pl/ and /es/ are index.html in one language, and search engines can tell them apart."""

from __future__ import annotations

import pathlib
import xml.etree.ElementTree as ET
from urllib.parse import unquote

import pytest
from bs4 import BeautifulSoup
from build_lang_pages import LANGS, SITE, build

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
SOURCE = (REPO_ROOT / "index.html").read_text(encoding="utf-8")
ALTERNATES = {
    "en": SITE,
    "pl": f"{SITE}pl/",
    "es": f"{SITE}es/",
    "x-default": SITE,
}


@pytest.fixture(scope="module", params=LANGS)
def lang(request) -> str:
    return request.param


@pytest.fixture(scope="module")
def page(lang: str) -> BeautifulSoup:
    return BeautifulSoup(build(SOURCE, lang), "html.parser")


def _shape(soup: BeautifulSoup) -> list[tuple[str, str]]:
    elements = soup.body.find_all(lambda el: el.name != "script")
    return [
        (el.name, "".join(el.find_all(string=True, recursive=False)).strip()) for el in elements
    ]


def test_nothing_but_the_other_languages_is_gone(page: BeautifulSoup, lang: str):
    expected = BeautifulSoup(SOURCE, "html.parser")
    for element in expected.select(f"[data-lang]:not([data-lang='{lang}'])"):
        element.decompose()
    assert _shape(page) == _shape(expected)
    assert len(page.find_all("script")) == len(expected.find_all("script"))
    assert len(page.find_all("h1")) == 1


def test_head_is_in_the_page_language(page: BeautifulSoup, lang: str):
    source = BeautifulSoup(SOURCE, "html.parser")
    assert page.html["lang"] == page.html["data-page-lang"] == lang
    assert page.find("link", rel="canonical")["href"] == ALTERNATES[lang]
    assert page.find("meta", property="og:url")["content"] == ALTERNATES[lang]
    for selector in ("meta[name=description]", "meta[property='og:description']"):
        assert page.select_one(selector)["content"] != source.select_one(selector)["content"]
    assert page.title.text != source.title.text


def test_every_language_names_all_the_others(page: BeautifulSoup):
    for soup in (page, BeautifulSoup(SOURCE, "html.parser")):
        links = soup.find_all("link", rel="alternate")
        assert {link["hreflang"]: link["href"] for link in links} == ALTERNATES


def test_the_switch_links_to_the_other_languages(page: BeautifulSoup):
    links = {a["data-set-lang"]: a["href"] for a in page.select(".lang-switch a")}
    assert links == {"pl": "../pl/", "en": "../?lang=en", "es": "../es/"}


def test_local_files_resolve_from_the_language_folder(page: BeautifulSoup, lang: str):
    files = [el[name] for name in ("src", "poster") for el in page.select(f"[{name}]")]
    files += [link["href"] for link in page.select("link[rel*=icon]")]
    files += [c.split()[0] for img in page.select("img[srcset]") for c in img["srcset"].split(",")]
    local = [file for file in files if not file.startswith("https://")]
    assert len(local) > 50
    assert not [f for f in local if not (REPO_ROOT / lang / unquote(f)).resolve().exists()]
    assert "'../ical/cliffs.ics'" in str(page) and "'ical/" not in str(page)


def test_picture_descriptions_are_translated(page: BeautifulSoup, lang: str):
    pictures = page.select(f"img[data-alt-{lang}]")
    assert pictures
    assert all(picture["alt"] == picture[f"data-alt-{lang}"] for picture in pictures)


def test_a_page_that_cannot_be_built_right_is_an_error():
    with pytest.raises(ValueError):
        build(SOURCE.replace('rel="canonical"', 'rel="other"'), "pl")


def test_sitemap_lists_every_language():
    locations = [loc.text for loc in ET.parse(REPO_ROOT / "sitemap.xml").findall(".//{*}loc")]
    assert sorted(locations) == sorted(set(ALTERNATES.values()))
