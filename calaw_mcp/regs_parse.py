"""Parse Cornell LII's California Code of Regulations pages.

LII serves the CCR at https://www.law.cornell.edu/regulations/california as a tree of
table-of-contents pages (title / division / chapter / subchapter / article ...) whose
``<li class="tocitem">`` links lead either deeper or to section pages named
``<title>-CCR-<section>``. A section page has the text in ``div.statereg-text``
(``div.subsect`` blocks with a ``span.designator``) and the citation line, the
authority/reference note and the history note in ``div.statereg-note`` blocks.

Only the standard library is used, so the crawler has no extra dependencies.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser

BASE = "https://www.law.cornell.edu"
ROOT_PATH = "/regulations/california"

_SECTION_PATH = re.compile(r"^/regulations/california/(\d+[A-Za-z]?)-CCR-([^/?#]+)$")
_TOC_LINK = re.compile(r'<li class="tocitem">\s*<a href="([^"]+)"[^>]*>(.*?)</a>', re.S)
_ROOT_LINK = re.compile(r'<a href="(/regulations/california/title-[^"/]+)"[^>]*>(.*?)</a>', re.S)
_H1 = re.compile(r'<h1[^>]*id="page_title"[^>]*>(.*?)</h1>', re.S)
_SEC_H1 = re.compile(
    r"Cal\.\s*Code\s*Regs\.\s*Tit\.\s*(\d+[A-Za-z]?),\s*§+\s*([^\s-][^ ]*?)\s*(?:-\s*(.*))?$", re.S
)
_OPERATIVE = re.compile(r"^\[(Operative|Effective)[^\]]*\]\s*", re.I)


def _clean(s: str) -> str:
    s = re.sub(r"<[^>]+>", "", s)
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def section_path_info(path: str) -> tuple[str, str] | None:
    """('8', '3203') for '/regulations/california/8-CCR-3203', else None."""
    m = _SECTION_PATH.match(path)
    return (m.group(1), m.group(2)) if m else None


@dataclass
class TocPage:
    path: str
    heading: str
    children: list[tuple[str, str]] = field(default_factory=list)   # (path, label) TOC nodes
    sections: list[tuple[str, str]] = field(default_factory=list)   # (path, label) sections


def parse_toc(path: str, page: str) -> TocPage:
    m = _H1.search(page)
    heading = _clean(m.group(1)) if m else ""
    if not heading and path.rstrip("/") == ROOT_PATH:
        heading = "California Code of Regulations"
    out = TocPage(path=path, heading=heading)
    seen: set[str] = set()
    links = _TOC_LINK.findall(page)
    if path.rstrip("/") == ROOT_PATH:
        links = links + _ROOT_LINK.findall(page)
    for href, label in links:
        href = href.replace(BASE, "").split("#")[0].split("?")[0].rstrip("/")
        if href in seen:
            continue
        label = _clean(label)
        if section_path_info(href):
            seen.add(href)
            out.sections.append((href, label))
        elif href.startswith(path.rstrip("/") + "/"):
            seen.add(href)
            out.children.append((href, label))
    return out


class _TextExtractor(HTMLParser):
    """Turn the statereg-text div into indented plain text, one paragraph per line."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.lines: list[str] = []
        self.cur: list[str] = []
        self.indent = 0
        self.stack: list[tuple[str, int]] = []   # (tag, indent-before)
        self.in_table = 0
        self.row: list[str] = []
        self.cell: list[str] | None = None

    def _flush(self):
        text = re.sub(r"\s+", " ", "".join(self.cur)).strip()
        if text:
            self.lines.append("  " * self.indent + text)
        self.cur = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        cls = a.get("class") or ""
        if tag == "table":
            self._flush()
            self.in_table += 1
        elif tag == "tr" and self.in_table:
            self.row = []
        elif tag in ("td", "th") and self.in_table:
            self.cell = []
        elif tag == "div" and "subsect" in cls:
            self._flush()
            m = re.search(r"indent(\d+)", cls)
            self.stack.append(("div", self.indent))
            self.indent = int(m.group(1)) if m else self.indent + 1
            return
        elif tag in ("p", "div", "li") and not self.in_table:
            self._flush()
        elif tag == "br":
            if self.cell is not None:
                self.cell.append(" ")
            else:
                self._flush()
        if tag == "div":
            self.stack.append(("div", self.indent))

    def handle_endtag(self, tag):
        if tag == "table":
            self.in_table = max(0, self.in_table - 1)
        elif tag in ("td", "th") and self.cell is not None:
            self.row.append(re.sub(r"\s+", " ", "".join(self.cell)).strip())
            self.cell = None
        elif tag == "tr" and self.in_table:
            if any(self.row):
                self.lines.append("  " * self.indent + "| " + " | ".join(self.row) + " |")
            self.row = []
        elif tag == "div":
            self._flush()
            if self.stack:
                _, self.indent = self.stack.pop()
        elif tag in ("p", "li") and not self.in_table:
            self._flush()

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)
        else:
            self.cur.append(data)

    def text(self) -> str:
        self._flush()
        return "\n".join(self.lines)


def _div_block(page: str, start: int) -> tuple[str, int]:
    """The inner HTML of the <div ...> opening at ``start``, and the index after it."""
    depth = 0
    for m in re.finditer(r"<(/?)div\b[^>]*>", page[start:]):
        depth += -1 if m.group(1) else 1
        if depth == 0:
            open_end = page.index(">", start) + 1
            return page[open_end:start + m.start()], start + m.end()
    return page[start:], len(page)


@dataclass
class SectionPage:
    path: str
    title: str
    section: str
    heading: str
    status: str | None          # e.g. "Operative until 10/1/2025", from the heading
    text: str
    history: str
    note: str                   # "Note: Authority cited: ... Reference: ..."
    operative_dates: list[str]


def html_to_text(fragment: str) -> str:
    p = _TextExtractor()
    p.feed(fragment)
    p.close()
    return p.text()


def parse_section(path: str, page: str) -> SectionPage | None:
    info = section_path_info(path)
    m = _H1.search(page)
    if not (info and m):
        return None
    h1 = _clean(m.group(1))
    title, section = info
    heading = h1
    hm = _SEC_H1.match(h1)
    if hm:
        title, section, heading = hm.group(1), hm.group(2), (hm.group(3) or "").strip()
    status = None
    sm = _OPERATIVE.match(heading)
    if sm:
        status = heading[1:sm.end()].strip().rstrip("]").strip()
        heading = heading[sm.end():].strip()

    text = ""
    i = page.find('class="statereg-text"')
    if i >= 0:
        frag, _ = _div_block(page, page.rfind("<div", 0, i))
        text = html_to_text(frag)

    history: list[str] = []
    notes: list[str] = []
    seen: set[str] = set()
    for nm in re.finditer(r'<div class="statereg-note">', page):
        frag, _ = _div_block(page, nm.start())
        t = html_to_text(frag).strip()
        if not t or re.match(r"Cal\.\s*Code\s*Regs\.\s*Tit\.\s*\d+[A-Za-z]?,\s*§", t):
            continue
        norm = re.sub(r"\W+", "", t.lower())
        if norm in seen:
            continue
        seen.add(norm)
        if re.search(r"Authority cited|Reference:", t):
            notes.append(re.sub(r"\s*\n\s*", " ", t))
        else:
            history.append(t)
    ops = re.findall(r"<operationaldate>([^<]+)</operationaldate>", page)
    return SectionPage(
        path=path, title=title, section=section, heading=heading, status=status,
        text=text, history="\n".join(history), note="\n".join(notes),
        operative_dates=[o.strip() for o in ops],
    )


# --- citations -------------------------------------------------------------

_CITE = re.compile(
    r"""
    (?:
        (?:Cal(?:ifornia)?\.?\s*)?
        (?:Code\s+(?:of\s+)?Regs?\.?|Code\s+of\s+Regulations|C\.?\s?C\.?\s?R\.?)
        ,?\s*
        (?:tit(?:le)?\.?\s*)(?P<t1>\d+[A-Za-z]?)
      |
        (?:tit(?:le)?\.?\s*)(?P<t2>\d+[A-Za-z]?),?\s*
        (?:(?:Cal(?:ifornia)?\.?\s*)?(?:Code\s+(?:of\s+)?Regs?\.?|Code\s+of\s+Regulations|C\.?\s?C\.?\s?R\.?))?
      |
        (?P<t3>\d+[A-Za-z]?)\s+
        (?:Cal(?:ifornia)?\.?\s*)?(?:C\.?\s?C\.?\s?R\.?|Code\s+(?:of\s+)?Regs?\.?|Code\s+of\s+Regulations)
    )
    \s*,?\s*
    (?:§§?|sec(?:tion)?s?\.?|SS?)?\s*
    (?P<sec>\d[\w.\-]*?)
    (?P<pin>(?:\([A-Za-z0-9]+\))*)
    \s*$
    """,
    re.I | re.X,
)


def parse_reg_citation(text: str) -> tuple[str, str, str | None] | None:
    """('8', '3203', '(a)(1)') from '8 CCR § 3203(a)(1)', 'Cal. Code Regs., tit. 8, § 3203',
    'Title 8, section 3203', '8 C.C.R. 3203' and similar."""
    t = re.sub(r"\s+", " ", text.strip().rstrip("."))
    m = _CITE.match(t)
    if not m:
        return None
    title = (m.group("t1") or m.group("t2") or m.group("t3")).upper()
    sec = m.group("sec").rstrip(".")
    return title.lstrip("0") or "0", sec, m.group("pin") or None
