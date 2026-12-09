"""Convert California Legislative Counsel CAML section markup to Markdown text.

The element inventory and the converter logic are adapted from cal-coder
(https://github.com/anseljh/cal-coder), Copyright (c) 2026 Ansel Halliburton,
MIT License. See NOTICE.md.

Elements found in the PUBINFO corpus:
  caml:Content - root wrapper
  p            - paragraph (class attributes are layout hints)
  span         - EnSpace/EmSpace/ThinSpace = space, SmallCaps = text,
                 SpacedLeaders/UnderlinedLeaders/DashedLeaders = leaders
  b, i, u, br, sup, sub
  table/thead/tbody/tr/th/td/col/colgroup
  caml:Fraction / caml:Numerator / caml:Denominator
  caml:LabelledField, caml:TipIn
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET

CAML_NS = "http://lc.ca.gov/legalservices/schemas/caml.1#"

_SPAN_LEADERS = {
    "SpacedLeaders": "·····",
    "UnderlinedLeaders": "________",
    "DashedLeaders": "--------",
}
_SPAN_SPACES = {"EnSpace", "ThinSpace", "EmSpace"}


def _local(tag: str) -> str:
    return tag.split("}")[-1] if "}" in tag else tag


def _node(elem: ET.Element) -> str:
    return _elem(elem) + (elem.tail or "")


def _elem(elem: ET.Element) -> str:
    local = _local(elem.tag)
    inner = (elem.text or "") + "".join(_node(c) for c in elem)

    if local == "Content":
        return inner
    if local == "p":
        s = inner.strip()
        return (s + "\n\n") if s else ""
    if local == "span":
        cls = elem.get("class", "")
        if cls in _SPAN_SPACES:
            return " "
        if cls in _SPAN_LEADERS:
            return _SPAN_LEADERS[cls]
        return inner
    if local == "b":
        s = inner.strip()
        return f"**{s}**" if s else ""
    if local == "i":
        s = inner.strip()
        return f"*{s}*" if s else ""
    if local == "u":
        return inner
    if local == "br":
        return "\n"
    if local == "sup":
        return f"^{inner}"
    if local == "sub":
        return f"_{inner}"
    if local == "Fraction":
        num = elem.find(f"{{{CAML_NS}}}Numerator")
        den = elem.find(f"{{{CAML_NS}}}Denominator")
        n = (num.text or "") if num is not None else ""
        d = (den.text or "") if den is not None else ""
        return f"{n}/{d}"
    if local in ("Numerator", "Denominator", "TipIn", "colgroup", "col"):
        return ""
    if local == "table":
        return "\n" + _table(elem) + "\n\n"
    return inner


def _cell(cell: ET.Element) -> str:
    content = (cell.text or "") + "".join(_node(c) for c in cell)
    return " ".join(content.split()).replace("|", "\\|")


def _table(table: ET.Element) -> str:
    rows: list[list[str]] = []

    def collect(container: ET.Element) -> None:
        for child in container:
            loc = _local(child.tag)
            if loc in ("thead", "tbody"):
                collect(child)
            elif loc == "tr":
                rows.append([_cell(c) for c in child if _local(c.tag) in ("th", "td")])

    collect(table)
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    fmt = lambda cells: "| " + " | ".join(cells) + " |"  # noqa: E731
    sep = "| " + " | ".join(["---"] * width) + " |"
    return "\n".join([fmt(rows[0]), sep] + [fmt(r) for r in rows[1:]])


def caml_to_text(xml: str | None) -> str:
    """Return Markdown-ish plain text for a caml:Content document.

    Falls back to tag-stripping if the XML does not parse.
    """
    if not xml:
        return ""
    try:
        root = ET.fromstring(xml)
        out = _elem(root)
    except ET.ParseError:
        out = re.sub(r"<[^>]+>", " ", xml)
    out = out.replace(" ", " ")
    out = re.sub(r"[ \t]+\n", "\n", out)
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out.strip()
