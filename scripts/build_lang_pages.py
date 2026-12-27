#!/usr/bin/env python3
"""Write pl/index.html and es/index.html, the Polish and Spanish page at an address of its own.

index.html holds all three languages and stays the only file to edit. Google indexes one
language per address and advises against choosing it with a script or the browser's settings:
https://developers.google.com/search/docs/specialty/international/managing-multi-regional-sites
Each written page is index.html without the other two languages.

sync-ical.yml runs this about every 15 minutes on main, so nobody has to run it by hand.
"""

from __future__ import annotations

import re
from html import escape
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SITE = "https://atlanticvilla.net/"
LANGS = ("pl", "es")
META_KEYS = ("title", "description", "ogTitle", "ogDescription")
LOCAL_FILE = re.compile(r"""(?<=["'(\s])(?=(?:images|videos|ical)/|favicon\.svg)""")
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source"}


class _OtherLanguages(HTMLParser):
    """Collects the (start, end) offsets of the elements written in another language."""

    def __init__(self, text: str, lang: str):
        super().__init__(convert_charrefs=False)
        self.text, self.lang = text, lang
        self.line_starts = [0] + [m.end() for m in re.finditer("\n", text)]
        self.spans: list[tuple[int, int]] = []
        self.start = 0
        self.depth = 0
        self.feed(text)
        self.close()
        if self.depth:
            raise ValueError(f"unclosed data-lang element at offset {self.start}")

    def _offset(self) -> int:
        line, column = self.getpos()
        return self.line_starts[line - 1] + column

    def handle_starttag(self, tag, attrs):
        if tag in VOID:
            return
        if self.depth:
            self.depth += 1
        elif dict(attrs).get("data-lang", self.lang) != self.lang:
            self.start, self.depth = self._offset(), 1

    def handle_startendtag(self, tag, attrs):
        """`<path />` opens nothing."""

    def handle_endtag(self, tag):
        if self.depth and tag not in VOID:
            self.depth -= 1
            if not self.depth:
                self.spans.append((self.start, self.text.index(">", self._offset()) + 1))


def page_meta(source: str, lang: str) -> dict[str, str]:
    """The title and descriptions of one language from I18N_META in index.html."""
    block = re.search(rf"const I18N_META = \{{.*?\n {{8}}{lang}: \{{(.*?)\n {{8}}\}}", source, re.S)
    return {
        key: re.search(rf"\b{key}:\s*'((?:[^'\\]|\\.)*)'", block[1])[1].replace("\\'", "'")
        for key in META_KEYS
    }


def _swap(text: str, old: str, new: str) -> str:
    if old not in text:
        raise ValueError(f"index.html no longer has {old!r}")
    return text.replace(old, new)


def build(source: str, lang: str) -> str:
    page, position = "", 0
    for start, end in _OtherLanguages(source, lang).spans:
        page += source[position:start]
        position = end
    page += source[position:]

    head, body = page.split("</head>", 1)
    head = _swap(
        head,
        '<html lang="en" class="lang-en">',
        f'<html lang="{lang}" class="lang-{lang}" data-page-lang="{lang}">',
    )
    english, translated = page_meta(source, "en"), page_meta(source, lang)
    for key in sorted(META_KEYS, key=lambda key: -len(english[key])):
        head = _swap(head, escape(english[key]), escape(translated[key]))
    for tag in ('rel="canonical" href="', 'property="og:url" content="'):
        head = _swap(head, f'{tag}{SITE}"', f'{tag}{SITE}{lang}/"')
    body = re.sub(
        rf'\balt="[^"]*"(?=[^>]*\sdata-alt-{lang}="([^"]*)")', lambda m: f'alt="{m[1]}"', body
    )

    page = LOCAL_FILE.sub("../", head + "</head>" + body)
    page = re.sub(r'href="\./(?="| data-set-lang)', 'href="../', page)
    page = re.sub(r'href="((?:pl|es)/)" data-set-lang', r'href="../\1" data-set-lang', page)
    return "\n".join(line.rstrip() for line in page.split("\n") if line.strip()) + "\n"


def main() -> None:
    source = (ROOT / "index.html").read_text(encoding="utf-8")
    for lang in LANGS:
        target = ROOT / lang / "index.html"
        target.parent.mkdir(exist_ok=True)
        target.write_text(build(source, lang), encoding="utf-8")
        print(f"{target.relative_to(ROOT)}: {target.stat().st_size} bytes")


if __name__ == "__main__":
    main()
