"""Static checks against index.html. No browser, no server — just
BeautifulSoup parsing the committed source.

Each test pins a specific invariant that was broken at least once in the
history of this repo, or would cause silent damage if it ever drifted
(PL/EN coverage gap, wrong domain in OG tags, stale placeholder strings,
missing image assets).
"""

from __future__ import annotations

import json
import pathlib
import re
import xml.etree.ElementTree as ET
from collections import Counter
from urllib.parse import unquote

import pytest
from bs4 import BeautifulSoup

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
INDEX_HTML = REPO_ROOT / "index.html"
CNAME_FILE = REPO_ROOT / "CNAME"


@pytest.fixture(scope="module")
def html_text() -> str:
    return INDEX_HTML.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def soup(html_text: str) -> BeautifulSoup:
    return BeautifulSoup(html_text, "html.parser")


@pytest.fixture(scope="module")
def cname_domain() -> str:
    return CNAME_FILE.read_text(encoding="utf-8").strip()


# ---------------------------------------------------------------------------
# Placeholders that must never survive to committed HTML.
# ---------------------------------------------------------------------------

# Each entry is (regex, human-readable reason).
PLACEHOLDER_PATTERNS: list[tuple[str, str]] = [
    (r"VV-XXXXX", "VV license placeholder"),
    (r"YOUR_[A-Z_]+", "YOUR_ prefixed env placeholder"),
    (r"\+48 000 000 000", "phone number placeholder"),
    (r"wa\.me/48000000000", "WhatsApp href placeholder"),
    (r"\blorem ipsum\b", "lorem ipsum filler text"),
    (r"\bTODO:", "TODO: marker in shipped code"),
    (r"\bFIXME\b", "FIXME marker"),
    (r"\bTBD\b", "TBD marker"),
]


def test_no_placeholder_patterns(html_text: str):
    for pattern, reason in PLACEHOLDER_PATTERNS:
        matches = re.findall(pattern, html_text, flags=re.IGNORECASE)
        assert not matches, (
            f"placeholder survived in index.html: {pattern!r} ({reason}); occurrences={matches[:3]}"
        )


# ---------------------------------------------------------------------------
# Inquiry form: hidden fields and action endpoint.
# ---------------------------------------------------------------------------


def _form(soup: BeautifulSoup):
    form = soup.select_one("form.inquiry-form")
    assert form is not None, "no form.inquiry-form found"
    return form


def test_form_action_points_to_formsubmit(soup: BeautifulSoup):
    form = _form(soup)
    action = form.get("action", "")
    assert action.startswith("https://formsubmit.co/"), (
        f"form action should go to formsubmit.co, got {action!r}"
    )
    # The address must look plausible — at least one '@' inside the path.
    assert "@" in action, f"formsubmit endpoint missing email: {action!r}"


def test_form_has_hidden_next_redirect(soup: BeautifulSoup):
    """The _next hidden field is what makes formsubmit.co redirect guests
    back to our site after submit instead of to its generic branded
    thank-you page. Guards against a regression where someone drops the
    field while editing the form."""
    form = _form(soup)
    assert form.find("input", {"name": "_next"}) is not None, (
        'form must have a hidden input name="_next"'
    )


def test_form_has_hidden_subject(soup: BeautifulSoup):
    form = _form(soup)
    assert form.find("input", {"name": "_subject"}) is not None, (
        'form must have a hidden input name="_subject" for readable inbox'
    )


# ---------------------------------------------------------------------------
# Domain consistency: CNAME, canonical, og:url must all agree.
# ---------------------------------------------------------------------------


def test_cname_file_set_to_production_domain(cname_domain: str):
    assert cname_domain, "CNAME file is empty"
    # Must be a plain domain (no scheme, no path).
    assert re.match(r"^[a-z0-9.-]+$", cname_domain), (
        f"CNAME should be a bare domain, got {cname_domain!r}"
    )


def test_canonical_link_matches_cname(soup: BeautifulSoup, cname_domain: str):
    link = soup.find("link", rel="canonical")
    assert link is not None, "no <link rel=canonical> found"
    href = link.get("href", "")
    assert cname_domain in href, (
        f"<link rel=canonical href={href!r}> does not reference CNAME domain {cname_domain!r}"
    )


def test_og_url_matches_cname(soup: BeautifulSoup, cname_domain: str):
    og = soup.find("meta", property="og:url")
    assert og is not None, "no <meta property=og:url> found"
    content = og.get("content", "")
    assert cname_domain in content, (
        f"og:url={content!r} does not reference CNAME domain {cname_domain!r}"
    )


# ---------------------------------------------------------------------------
# Language parity: every element with data-lang="en" must have a counterpart
# with data-lang="pl" AND data-lang="es" in the same parent (all three equal).
# ---------------------------------------------------------------------------

LANGS = ("en", "pl", "es")


def test_every_en_element_has_pl_and_es_counterpart_in_same_parent(
    soup: BeautifulSoup,
):
    offenders: list[str] = []
    # Group elements by parent; each parent must have balanced lang counts.
    parents_with_lang: dict[int, dict[str, int]] = {}
    for el in soup.find_all(attrs={"data-lang": True}):
        lang = el.get("data-lang")
        parent_id = id(el.parent)
        bucket = parents_with_lang.setdefault(parent_id, Counter())
        bucket[lang] += 1

    for parent_id, counts in parents_with_lang.items():
        per_lang = {lang: counts.get(lang, 0) for lang in LANGS}
        if len(set(per_lang.values())) != 1:
            # Find the parent back for a useful error message.
            parent = next(
                (
                    el.parent
                    for el in soup.find_all(attrs={"data-lang": True})
                    if id(el.parent) == parent_id
                ),
                None,
            )
            tag_name = getattr(parent, "name", "?")
            shape = " ".join(f"{lang}={per_lang[lang]}" for lang in LANGS)
            offenders.append(f"<{tag_name}> has {shape} data-lang children")

    assert not offenders, (
        "language-parity mismatch (each element with data-lang=en needs a "
        "data-lang=pl AND data-lang=es sibling in the same parent):\n  " + "\n  ".join(offenders)
    )


# ---------------------------------------------------------------------------
# Local asset references must exist on disk — otherwise site ships with 404s.
# ---------------------------------------------------------------------------


def _local_src(src: str) -> bool:
    return bool(src) and not src.startswith(
        ("http://", "https://", "data:", "//", "mailto:", "tel:")
    )


def test_local_image_srcs_exist_on_disk(soup: BeautifulSoup):
    missing: list[str] = []
    for img in soup.find_all("img"):
        src = img.get("src", "")
        if not _local_src(src):
            continue
        path = REPO_ROOT / src.lstrip("/")
        if not path.exists():
            missing.append(src)
    assert not missing, f"<img src> references missing files: {missing}"


def test_srcset_files_exist_with_the_stated_width(soup: BeautifulSoup):
    """A wrong width makes the browser pick the wrong file, a missing file leaves a hole."""
    srcsets = [img["srcset"] for img in soup.select("img[srcset]")]
    candidates = [candidate.split() for srcset in srcsets for candidate in srcset.split(",")]
    assert candidates
    wrong = []
    for src, width in candidates:
        data = (REPO_ROOT / unquote(src)).read_bytes()
        if src.endswith(".webp"):
            assert data[12:16] == b"VP8 ", src
            if width != f"{int.from_bytes(data[26:28], 'little') & 0x3FFF}w":
                wrong.append(src)
    assert not wrong, f"srcset width differs from the file: {wrong}"


def test_local_video_and_poster_exist_on_disk(soup: BeautifulSoup):
    missing: list[str] = []
    for video in soup.find_all("video"):
        poster = video.get("poster", "")
        if _local_src(poster) and not (REPO_ROOT / poster.lstrip("/")).exists():
            missing.append(f"poster={poster}")
        for source in video.find_all("source"):
            src = source.get("src", "")
            if _local_src(src) and not (REPO_ROOT / src.lstrip("/")).exists():
                missing.append(f"video src={src}")
        src = video.get("src", "")
        if _local_src(src) and not (REPO_ROOT / src.lstrip("/")).exists():
            missing.append(f"video src={src}")
    assert not missing, f"<video> asset(s) missing: {missing}"


# ---------------------------------------------------------------------------
# JS-embedded iCal URL constants must not be default placeholder strings.
# The production guard logic depends on them NOT equalling the sentinel.
# ---------------------------------------------------------------------------

_ICAL_CONST_RE = re.compile(r"const\s+ICAL_(CLIFFS|GARDENS)\s*=\s*'([^']*)'")


def test_ical_constants_not_default_placeholders(html_text: str):
    matches = _ICAL_CONST_RE.findall(html_text)
    assert len(matches) == 2, f"expected two ICAL_ constants, got {len(matches)}: {matches}"
    for name, value in matches:
        assert value != f"{name}_ICAL_URL", f"ICAL_{name} still set to default placeholder"
        # Must point to an https URL or a local same-origin path.
        assert value.startswith(("https://", "ical/", "/ical/")), (
            f"ICAL_{name} = {value!r} does not look like a URL or same-origin path"
        )


# ---------------------------------------------------------------------------
# HTTPS + integrity on third-party scripts we load by URL.
# (Catches a mistyped CDN URL like what caused the ical.js peer-dep regression
# — a fresh test_ical_constants doesn't cover that class of problem.)
# ---------------------------------------------------------------------------


def test_third_party_scripts_use_https(html_text: str):
    """Scan JS source for http:// (not https) in loadScript / loadStyle
    arguments so we fail fast on a mixed-content regression."""
    insecure = re.findall(
        r"loadScript\(\s*'http://[^']+'",
        html_text,
    )
    insecure += re.findall(r"loadStyle\(\s*'http://[^']+'", html_text)
    assert not insecure, f"insecure http:// CDN in loadScript/Style: {insecure}"


def test_ical_js_peer_dep_is_loaded_before_icalendar_plugin(html_text: str):
    """Regression guard for the silent FullCalendar bug: the
    @fullcalendar/icalendar plugin needs ical.js to be loaded first.
    Find the order of these two script URLs in loadFullCalendar()."""
    ical_js_pos = html_text.find("ical.js@")
    plugin_pos = html_text.find("@fullcalendar/icalendar@")
    assert ical_js_pos != -1, "ical.js peer dep not loaded anywhere"
    assert plugin_pos != -1, "@fullcalendar/icalendar not loaded anywhere"
    assert ical_js_pos < plugin_pos, (
        "ical.js must be loaded BEFORE @fullcalendar/icalendar — "
        "otherwise the plugin silently drops all format:'ics' sources"
    )


# ---------------------------------------------------------------------------
# Spanish (ES) language support: pricing labels, calendar locale packs, and the
# SUPPORTED constants in both the head pre-paint script and the main script.
# ---------------------------------------------------------------------------


def test_pricing_data_labels_trilingual(soup: BeautifulSoup):
    """Every pricing cell with a data-label-en must also carry data-label-pl
    and data-label-es so the mobile stacked-table headers exist in all three
    languages (the setLang `[data-label-${l}]` loop relies on parity)."""
    cells = soup.find_all(attrs={"data-label-en": True})
    assert cells, "no data-label-en cells found — pricing table markup changed?"
    offenders = [
        str(c.get("data-label-en"))
        for c in cells
        if not c.get("data-label-pl") or not c.get("data-label-es")
    ]
    assert not offenders, f"pricing cells missing data-label-pl/es: {offenders}"


def test_fullcalendar_locale_packs_loaded(html_text: str):
    """The pl + es month/weekday/button text comes from FullCalendar locale
    packs that ship separately from the global bundle. They MUST be loaded from
    @fullcalendar/core (the intuitive fullcalendar@6.1.15/locales/* path 404s,
    which silently leaves the calendar English-only)."""
    for lang in ("pl", "es"):
        url = f"@fullcalendar/core@6.1.15/locales/{lang}.global.min.js"
        assert url in html_text, f"missing FullCalendar locale pack: {url}"
    # Negative guard against the 404 CDN path that ships no locales. Matched in
    # its `npm/<pkg>` URL form so it pins the actual loadScript footgun without
    # tripping on the @fullcalendar/core URL or an explanatory code comment
    # (the good path is `npm/@fullcalendar/core@...`, never `npm/fullcalendar@...`).
    assert "npm/fullcalendar@6.1.15/locales/" not in html_text, (
        "fullcalendar@6.1.15/locales/* returns 404 and ships no locale packs — "
        "use @fullcalendar/core@6.1.15/locales/* instead"
    )


def test_supported_langs_include_es(html_text: str):
    """Both SUPPORTED arrays (head pre-paint script + main script) must include
    'es', otherwise the language is unreachable (auto-detect + persistence both
    gate on SUPPORTED)."""
    decls = re.findall(r"SUPPORTED\s*=\s*\[([^\]]*)\]", html_text)
    assert len(decls) == 2, f"expected two SUPPORTED declarations, got {len(decls)}: {decls}"
    for body in decls:
        for lang in ("en", "pl", "es"):
            assert f"'{lang}'" in body, f"SUPPORTED is missing '{lang}': [{body}]"


def test_calendar_legend_swatches_share_css_vars_with_day_cells(
    soup: BeautifulSoup, html_text: str
):
    """The legend must be painted by the same CSS custom properties as the
    calendar day cells. Hardcoding a colour on the swatch (the old inline
    `style="background: rgba(...)"`) let the legend drift until it matched
    nothing on the calendar."""
    dots = soup.select(".cal-legend .legend-dot")
    assert len(dots) == 3, f"expected 3 legend swatches, got {len(dots)}"
    modifiers = {"is-booked", "is-partial", "is-free"}
    assert {c for d in dots for c in d.get("class", [])} == {"legend-dot"} | modifiers
    for dot in dots:
        assert "background" not in (dot.get("style") or ""), (
            "legend swatch hardcodes a colour inline instead of reading the "
            "--cal-* custom property the day cell uses"
        )
    # Both consumers of each var must exist: the day-cell rule and the swatch rule.
    for var, cell_class, modifier in (
        ("--cal-booked", "booked-full", "is-booked"),
        ("--cal-partial", "booked-partial", "is-partial"),
    ):
        assert re.search(rf"\.{cell_class}\s*{{\s*background:\s*var\({var}\)", html_text)
        assert re.search(rf"\.legend-dot\.{modifier}\s*{{\s*background:\s*var\({var}\)", html_text)


def test_no_third_party_stylesheet_blocks_the_first_paint(soup: BeautifulSoup):
    # A plain <link> to another host keeps the page blank for as long as that host hangs.
    # media="print" loads without blocking; its onload switches it on.
    links = [
        link
        for link in soup.head.find_all("link", rel="stylesheet")
        if link["href"].startswith(("http", "//")) and not link.find_parent("noscript")
    ]
    blocking = [
        link["href"]
        for link in links
        if link.get("media") != "print" or "this.media = 'all'" not in link.get("onload", "")
    ]
    assert not blocking, f"render-blocking third-party stylesheet in <head>: {blocking}"
    # The onload needs JavaScript; without it the same stylesheet comes from <noscript>.
    without_js = {link["href"] for link in soup.select("head noscript link[rel=stylesheet]")}
    assert {link["href"] for link in links} == without_js


# ---------------------------------------------------------------------------
# What search engines read: robots.txt, sitemap.xml and the structured data.
# ---------------------------------------------------------------------------


def test_robots_allows_the_site_and_names_the_sitemap(cname_domain: str):
    lines = (REPO_ROOT / "robots.txt").read_text(encoding="utf-8").splitlines()
    assert "Allow: /" in lines
    assert not [line for line in lines if line.lower().startswith("disallow")]
    assert f"Sitemap: https://{cname_domain}/sitemap.xml" in lines


def test_sitemap_lists_the_canonical_address(soup: BeautifulSoup):
    locations = [loc.text for loc in ET.parse(REPO_ROOT / "sitemap.xml").findall(".//{*}loc")]
    assert soup.find("link", rel="canonical")["href"] in locations


def test_structured_data_says_only_what_the_page_says(soup: BeautifulSoup, cname_domain: str):
    """Google may ignore or penalise data that the visitor cannot see on the page."""
    lodging = json.loads(soup.find("script", type="application/ld+json").string)
    whole = " ".join(soup.body.get_text(" ").split())
    assert lodging["telephone"] in whole
    assert lodging["identifier"]["value"] in whole
    for place in (lodging, *lodging["containsPlace"]):
        assert not {"aggregateRating", "review", "starRating"} & set(place)
    for word in ("addressLocality", "addressRegion"):
        assert lodging["address"][word] in whole
    amenities = soup.select_one("section.amenities").get_text(" ").lower()
    assert all(feature["name"].lower() in amenities for feature in lodging["amenityFeature"])
    low, high = map(int, re.findall(r"€(\d+)", lodging["priceRange"]))
    # A cleaning fee is a .price too, without the "/ night" of the nightly ones.
    nights = soup.select("#pricing .price:has(small)")
    nightly = [int(re.search(r"\d+", night.text)[0]) for night in nights]
    assert (low, high) == (min(nightly), max(nightly))
    geo = lodging["geo"]
    assert (
        f"query={geo['latitude']},{geo['longitude']}" in soup.select_one("a.location-map")["href"]
    )
    for image in lodging["image"]:
        assert (REPO_ROOT / image.removeprefix(f"https://{cname_domain}/")).exists(), image
    for apartment in lodging["containsPlace"]:
        panel = soup.select_one("#apt-" + apartment["name"].split()[-1].lower()).get_text(" ")
        assert f"{apartment['floorSize']['value']} m²" in panel
        assert len(re.findall("Bedroom with", panel)) == apartment["numberOfBedrooms"]
        assert f"up to {apartment['occupancy']['maxValue']} guests" in " ".join(panel.split())
