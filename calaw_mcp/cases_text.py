"""Opinion text cleanup and citation extraction for the case law database.

``html_to_text`` turns CourtListener's opinion HTML/XML into plain text quickly (regexes,
not a parser: it runs over gigabytes). ``statute_cites`` and ``reg_cites`` find
citations to California code sections, the Constitution and the Code of Regulations in
an opinion, in the forms California courts use:

    (Pen. Code, § 187, subd. (a))      Penal Code section 187
    Code Civ. Proc., §§ 425.16, 425.17  section 1101 of the Evidence Code
    Cal. Const., art. I, § 7            article I, section 7 of the California Constitution
    Cal. Code Regs., tit. 8, § 3203     tit. 22, § 70751        8 CCR 3203

Most California opinions name the code once in a footnote ("All further statutory
references are to the Penal Code") and then write just "section 187" or "§ 187". When an
opinion has such a sentence, its bare section cites after that point are counted for
that code. Without one, bare cites are not counted.
"""

from __future__ import annotations

import html
import re
from collections import Counter

from .cites import CODES

# --- HTML to text ------------------------------------------------------------

_BLOCK = re.compile(r"<\s*(?:br|/p|/div|/h\d|/li|/tr|/blockquote|/pre|/opinion|/headnotes|/summary|"
                    r"/syllabus|/attorneys|/parties|/docketnumber|/court|/decisiondate|/author|"
                    r"/judges|/footnote|/center|p|div|blockquote)\b[^>]*>", re.I)
_PAGE_NUM = re.compile(r"<page-number[^>]*>\s*\*?([^<]*)</page-number>", re.I)
_STAR_PAGE = re.compile(r'<span[^>]*class="star-pagination"[^>]*>\s*\*?([^<]*)</span>', re.I)
_TAG = re.compile(r"<[^>]+>")
_SPACES = re.compile(r"[ \t\r\f\v ]+")
_BLANKS = re.compile(r"\n\s*\n\s*\n+")


def html_to_text(s: str) -> str:
    if not s:
        return ""
    s = _PAGE_NUM.sub(r" [*\1] ", s)
    s = _STAR_PAGE.sub(r" [*\1] ", s)
    s = _BLOCK.sub("\n", s)
    s = _TAG.sub("", s)
    s = html.unescape(s)
    s = _SPACES.sub(" ", s)
    s = "\n".join(line.strip() for line in s.split("\n"))
    return _BLANKS.sub("\n\n", s).strip()


def plain_to_text(s: str) -> str:
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    s = _SPACES.sub(" ", s)
    return _BLANKS.sub("\n\n", s).strip()


# --- statute citations -------------------------------------------------------

def _name_pattern(name: str) -> str:
    """Regex for a code name, loose about periods, spaces and '&' vs 'and'."""
    out = []
    for tok in re.findall(r"[A-Za-z']+|&|\.", name):
        if tok == ".":
            out.append(r"\.?")
        elif tok == "&" or tok.lower() == "and":
            out.append(r"(?:&|and)")
        elif tok.lower() == "gov't":
            out.append(r"Gov(?:'|’)?t")
        else:
            out.append(re.escape(tok).replace("'", "['’]"))
    pat = ""
    for i, t in enumerate(out):
        if i and t != r"\.?":
            pat += r"\s*" if out[i - 1] == r"\.?" else r"\s+"
        pat += t
    return pat


def _build():
    names: dict[str, str] = {}
    for code, (official, csm, blue) in CODES.items():
        if code == "CONS":
            continue
        for n in (official, csm, blue, "California " + official):
            names[n] = code
        if csm.startswith("Code "):
            names[csm[5:] + " Code"] = code
    names["Welfare and Institution Code"] = "WIC"
    names["Agricultural Code"] = "FAC"
    # Longest first so "Food and Agricultural Code" wins over "Agricultural Code".
    ordered = sorted(names, key=len, reverse=True)
    lookup = {re.sub(r"[^a-z]", "", n.lower().replace("&", "and")): c for n, c in names.items()}
    alt = "|".join(_name_pattern(n) for n in ordered)
    return alt, lookup


_NAME_ALT, _NAME_LOOKUP = _build()

_NUM = r"\d+(?:\.\d+)*(?:[a-z](?![a-z]))?"
_SUBD = r"(?:\s*\([0-9A-Za-z]{1,4}\))*"
_SUBD_WORDS = rf"(?:\s*,?\s*subd(?:ivision|s?)?\.?\s*\([0-9A-Za-z]{{1,4}}\){_SUBD})?"
_NUMLIST = rf"{_NUM}{_SUBD}(?:\s*(?:,|,?\s*(?:and|or|&)|-|–|through|to)\s*{_NUM}{_SUBD})*"

# Every citation form we read has a section mark followed by a number. statute_cites
# finds the marks (one cheap scan) and then looks at a short window before and after
# each one; running the big code-name alternation over the whole text was ~10x slower.
_MARK = re.compile(r"(?:(?P<many>§§|\bsecs\.|\bsections)|(?P<one>§|\bsec\.|\bsection))\s*(?=\d)", re.I)
_ONE_NUM = re.compile(rf"{_NUM}")
_MANY_NUMS = re.compile(_NUMLIST, re.I)
# "Pen. Code, " right before the mark
_NAME_BEFORE = re.compile(rf"(?<![A-Za-z])(?P<name>{_NAME_ALT})\s*,?\s*$", re.I)
# "(a), of the Penal Code" right after the number(s)
_NAME_AFTER = re.compile(rf"{_SUBD}{_SUBD_WORDS}\s*,?\s*of\s+(?:the\s+)?(?:California\s+)?(?P<name>{_NAME_ALT})", re.I)
_CONST = r"(?:Cal(?:\.|ifornia)\s*Const(?:\.|itution)?|Const\.)"
_ART = r"(?P<art>[IVXL]+(?:\s?[A-D])?|\d+[A-Z]?)\b"
_CONS_BEFORE = re.compile(rf"{_CONST}\s*,?\s*art(?:\.|icle)\s*{_ART}\s*,?\s*$", re.I)
_ART_BEFORE = re.compile(rf"\bart(?:\.|icle)\s*{_ART}\s*,?\s*$", re.I)
_CONS_AFTER = re.compile(rf"{_SUBD}\s*,?\s*of\s+(?:the\s+)?(?:California|state|our\s+state)\s+Constitution", re.I)
_WINDOW = 90


def _expand(nums: str) -> list[str]:
    """'425.16, 425.17' -> both; '1000-1003' -> endpoints only (we don't guess what's between)."""
    return [n.lower() for n in re.findall(_NUM, re.sub(r"\([0-9A-Za-z]{1,4}\)", "", nums))]


def _code_of(name: str) -> str | None:
    return _NAME_LOOKUP.get(re.sub(r"[^a-z]", "", name.lower().replace("&", "and")))


_DEFAULT = re.compile(
    rf"(?:statutory|section|code)\s+references\s+(?:in\s+this\s+opinion\s+|herein\s+)?"
    rf"(?:are|will\s+be)\s+to\s+(?:the\s+)?(?:California\s+)?(?P<name>{_NAME_ALT})", re.I)
_REFS = re.compile(r"references", re.I)
# A bare cite that is really to something else: "section 5 of the Act", "28 U.S.C. § 1291",
# "art. I, § 7", "rule 8.1115", "tit. 15, § 3000", "Stats. 1990, ch. 12, § 3".
_NOT_BEFORE = re.compile(r"(?:U\.\s?S\.\s?C\.?|C\.\s?F\.\s?R\.?|Code|Regs?\.|tit(?:\.|le)\s*\d+|art\.|article\s+[IVXL]+|"
                         r"ch\.|chapter\s+\d+|Stats?\.|Act|Rules?|U\.S\.|Const\.|Constitution)\s*,?\s*$", re.I)
_NOT_AFTER = re.compile(r"[\w.()\s,-]{0,40}?\bof\s+(?:the\s+|this\s+|that\s+|said\s+)?"
                        r"(?:[A-Z][\w.&']*\s+){0,6}(?:Code|Procedure|Act|Constitution|title|article|chapter|U\.S\.C|Statutes|Rules)", re.S)


def _default_code(text: str) -> tuple[str, int] | None:
    """The code named in "All further statutory references are to the X Code", and where."""
    for m in _REFS.finditer(text):
        d = _DEFAULT.match(text, max(0, m.start() - 10)) or _DEFAULT.search(text, max(0, m.start() - 10), m.end() + 80)
        if d and (code := _code_of(d.group("name"))):
            return code, d.end()
    return None


def statute_cites(text: str) -> Counter:
    """Counter of (code, article, section) -> mentions. article is '' except for CONS."""
    out: Counter = Counter()
    default = _default_code(text)
    for m in _MARK.finditer(text):
        start, end = m.span()
        if m.group("many"):
            nm = _MANY_NUMS.match(text, end)
            nums = _expand(nm.group()) if nm else []
        else:
            nm = _ONE_NUM.match(text, end)
            nums = [nm.group().lower()] if nm else []
        if not nm:
            continue
        before = text[max(0, start - _WINDOW): start]
        b = _NAME_BEFORE.search(before)
        if b and (code := _code_of(b.group("name"))):
            for n in nums:
                out[(code, "", n)] += 1
            continue
        a = _NAME_AFTER.match(text, nm.end())
        if a and (code := _code_of(a.group("name"))):
            for n in nums:
                out[(code, "", n)] += 1
            continue
        c = _CONS_BEFORE.search(before)
        if not c and (c := _ART_BEFORE.search(before)) and not _CONS_AFTER.match(text, nm.end()):
            c = None
        if c:
            if m.group("one"):
                out[("CONS", c.group("art").upper().replace(" ", ""), nums[0])] += 1
            continue
        if not default or start < default[1]:
            continue
        if _NOT_BEFORE.search(before[-25:]) or _NOT_AFTER.match(text, nm.end(), nm.end() + 120):
            continue
        if re.match(r"[\w.]*\s*U\.S\.", text[nm.end(): nm.end() + 12]):
            continue
        for n in nums:
            out[(default[0], "", n)] += 1
    return out


# --- regulation citations ----------------------------------------------------

_REG = re.compile(
    rf"""
    (?:
        (?:Cal(?:ifornia|\.)?\s*)?(?:Code\s+(?:of\s+)?Regs?\.?|Code\s+of\s+Regulations|Admin(?:istrative|\.)?\s*Code)
        \s*,?\s*tit(?:le|\.)\s*(?P<t1>\d+)
      | \btit(?:le|\.)\s*(?P<t2>\d+)\s*,?\s*(?:Cal(?:ifornia|\.)?\s*)?(?:Code\s+(?:of\s+)?Regs?\.?|Code\s+of\s+Regulations)
      | \btit\.\s*(?P<t3>\d+)(?=\s*,?\s*§)
      | \b(?P<t4>\d+)\s+(?:Cal\.?\s*)?C\.?\s?C\.?\s?R\.?
    )
    \s*,?\s*(?:§§?|sec(?:\.|tions?))?\s*(?P<num>\d+(?:\.\d+)*(?:[a-z](?![a-z]))?)
    """,
    re.I | re.X,
)


_REG_HINT = re.compile(r"C\.?\s?C\.?\s?R|Regs|Regulations|Admin(?:istrative|\.)\s*Code|\btit\.", re.I)


def reg_cites(text: str) -> Counter:
    """Counter of (title, section) -> mentions for California Code of Regulations cites."""
    out: Counter = Counter()
    if not _REG_HINT.search(text):
        return out
    for m in _REG.finditer(text):
        title = (m.group("t1") or m.group("t2") or m.group("t3") or m.group("t4")).lstrip("0")
        if title and 1 <= int(title) <= 28:
            out[(title, m.group("num").lower())] += 1
    return out


# --- reporter citations ------------------------------------------------------

def norm_reporter(r: str) -> str:
    """'Cal. App. 5th' / 'Cal.App.5th' / 'cal app 5th' -> 'calapp5th'."""
    return re.sub(r"[^a-z0-9]", "", r.lower())


_CASE_CITE = re.compile(r"^\s*(\d+)\s+([A-Za-z][A-Za-z0-9 .'’]*?)\s+(\d+)\s*$")


def parse_case_citation(s: str) -> tuple[int, str, str] | None:
    """'60 Cal.4th 1' -> (60, 'cal4th', '1'). Drops a trailing pinpoint ', 12' or year."""
    s = re.sub(r"\s*\(\d{4}\)\s*$", "", s.strip())
    s = re.sub(r",\s*\d+(?:\s*[-–]\s*\d+)?\s*$", "", s)
    m = _CASE_CITE.match(s)
    if not m:
        return None
    return int(m.group(1)), norm_reporter(m.group(2)), m.group(3)
