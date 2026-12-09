"""Parse California code citations into (code, section, pinpoint).

Accepts California Style Manual forms ("Pen. Code, § 187, subd. (a)"),
Bluebook forms ("Cal. Penal Code § 187(a)"), full names ("Penal Code
section 187"), and leginfo abbreviations ("PEN 187").
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# leginfo code -> (official name, California Style Manual, Bluebook)
CODES: dict[str, tuple[str, str, str]] = {
    "BPC": ("Business and Professions Code", "Bus. & Prof. Code", "Cal. Bus. & Prof. Code"),
    "CCP": ("Code of Civil Procedure", "Code Civ. Proc.", "Cal. Civ. Proc. Code"),
    "CIV": ("Civil Code", "Civ. Code", "Cal. Civ. Code"),
    "COM": ("Commercial Code", "Com. Code", "Cal. Com. Code"),
    "CONS": ("California Constitution", "Cal. Const.", "Cal. Const."),
    "CORP": ("Corporations Code", "Corp. Code", "Cal. Corp. Code"),
    "EDC": ("Education Code", "Ed. Code", "Cal. Educ. Code"),
    "ELEC": ("Elections Code", "Elec. Code", "Cal. Elec. Code"),
    "EVID": ("Evidence Code", "Evid. Code", "Cal. Evid. Code"),
    "FAM": ("Family Code", "Fam. Code", "Cal. Fam. Code"),
    "FGC": ("Fish and Game Code", "Fish & G. Code", "Cal. Fish & Game Code"),
    "FIN": ("Financial Code", "Fin. Code", "Cal. Fin. Code"),
    "FAC": ("Food and Agricultural Code", "Food & Agr. Code", "Cal. Food & Agric. Code"),
    "GOV": ("Government Code", "Gov. Code", "Cal. Gov't Code"),
    "HNC": ("Harbors and Navigation Code", "Harb. & Nav. Code", "Cal. Harb. & Nav. Code"),
    "HSC": ("Health and Safety Code", "Health & Saf. Code", "Cal. Health & Safety Code"),
    "INS": ("Insurance Code", "Ins. Code", "Cal. Ins. Code"),
    "LAB": ("Labor Code", "Lab. Code", "Cal. Lab. Code"),
    "MVC": ("Military and Veterans Code", "Mil. & Vet. Code", "Cal. Mil. & Vet. Code"),
    "PEN": ("Penal Code", "Pen. Code", "Cal. Penal Code"),
    "PROB": ("Probate Code", "Prob. Code", "Cal. Prob. Code"),
    "PCC": ("Public Contract Code", "Pub. Contract Code", "Cal. Pub. Cont. Code"),
    "PRC": ("Public Resources Code", "Pub. Resources Code", "Cal. Pub. Res. Code"),
    "PUC": ("Public Utilities Code", "Pub. Util. Code", "Cal. Pub. Util. Code"),
    "RTC": ("Revenue and Taxation Code", "Rev. & Tax. Code", "Cal. Rev. & Tax. Code"),
    "SHC": ("Streets and Highways Code", "Sts. & Hy. Code", "Cal. Sts. & High. Code"),
    "UIC": ("Unemployment Insurance Code", "Unemp. Ins. Code", "Cal. Unemp. Ins. Code"),
    "VEH": ("Vehicle Code", "Veh. Code", "Cal. Veh. Code"),
    "WAT": ("Water Code", "Wat. Code", "Cal. Water Code"),
    "WIC": ("Welfare and Institutions Code", "Welf. & Inst. Code", "Cal. Welf. & Inst. Code"),
}

# Extra informal names people type.
_EXTRA_ALIASES = {
    "CCP": ["civ pro", "civil procedure", "civ proc"],
    "BPC": ["b and p", "bus and prof", "business and professions", "b&p"],
    "HSC": ["h and s", "health and safety"],
    "WIC": ["w and i", "welfare and institutions", "welf and inst"],
    "RTC": ["r and t", "rev and tax", "revenue and taxation"],
    "CONS": ["const", "constitution", "cal const", "california constitution", "ca const"],
    "VEH": ["vehicle", "vc"],
    "PEN": ["penal", "pc"],
    "EVID": ["evidence"],
    "GOV": ["government", "govt"],
    "EDC": ["education", "educ"],
    "FGC": ["fish and game"],
    "FAC": ["food and agriculture", "food and agricultural", "food and agric"],
    "SHC": ["streets and highways", "sts and high"],
    "PRC": ["public resources", "pub res"],
    "PCC": ["public contract", "pub cont"],
    "UIC": ["unemployment insurance"],
    "MVC": ["military and veterans"],
    "HNC": ["harbors and navigation"],
}

_DROP_WORDS = {"cal", "california", "ca", "code", "of", "the", "ann", "west's", "wests", "deering's", "deerings"}


def _norm_name(s: str) -> str:
    s = s.lower().replace("&", " and ").replace("'", "")
    s = re.sub(r"[.,;:()]", " ", s)
    words = [w for w in s.split() if w not in _DROP_WORDS]
    return " ".join(words)


def _build_aliases() -> dict[str, str]:
    out: dict[str, str] = {}
    for code, names in CODES.items():
        out[code.lower()] = code
        for n in names:
            key = _norm_name(n)
            if key:
                out[key] = code
        for a in _EXTRA_ALIASES.get(code, []):
            out[_norm_name(a) or a] = code
    # "Cal. Const." normalizes to "const"
    out["const"] = "CONS"
    return out


ALIASES = _build_aliases()

SECTION_RE = r"\d+(?:\.\d+)*(?:[a-z](?![a-z]))?"
_SECTION_MARK = re.compile(r"(?:§§?|\bsec(?:tion)?s?\b\.?)", re.I)
_ARTICLE_RE = re.compile(r"\bart(?:icle)?\.?\s+([IVXLC]+[A-Z]?|\d+[A-Z]?)\b", re.I)


@dataclass
class Citation:
    code: str
    section: str
    article: str | None = None  # Constitution only
    pinpoint: str | None = None

    def display(self) -> str:
        if self.code == "CONS":
            art = f"art. {self.article}, " if self.article else ""
            return f"Cal. Const., {art}§ {self.section}"
        return f"{CODES[self.code][1]}, § {self.section}"


def resolve_code(name: str) -> str | None:
    """Map a code name or abbreviation to its leginfo code, or None."""
    if not name:
        return None
    if name.upper() in CODES:
        return name.upper()
    return ALIASES.get(_norm_name(name))


def normalize_section(num: str) -> str:
    """'187.' -> '187'; 'SEC. 7.' -> '7'; lowercases letter suffixes."""
    s = num.strip()
    s = re.sub(r"^(?:sec(?:tion)?\.?|§+)\s*", "", s, flags=re.I)
    return s.rstrip(". ").lower()


def parse_citation(text: str) -> Citation | None:
    """Parse one citation. Returns None if no code or section is found."""
    t = " ".join(text.strip().split())
    if not t:
        return None

    article = None
    m_art = _ARTICLE_RE.search(t)
    is_const = bool(re.search(r"\bconst(?:itution)?\b", t, re.I))
    if is_const and m_art:
        article = m_art.group(1).upper()

    # Split into the code-name part and the section part.
    m = _SECTION_MARK.search(t)
    if m:
        name_part = t[: m.start()]
        rest = t[m.end():]
    else:
        # "PEN 187", "Penal Code 187(a)"
        m2 = re.search(rf"\s({SECTION_RE})(?=\s*(?:\(|,|$|\s))", t)
        if not m2:
            return None
        name_part, rest = t[: m2.start()], t[m2.start():]
    if is_const and m_art:
        name_part = t[: m_art.start()]

    m_sec = re.search(rf"({SECTION_RE})", rest)
    if not m_sec:
        return None
    section = m_sec.group(1).lower()
    pin = rest[m_sec.end():].strip(" ,")
    pin_m = re.match(r"^((?:\([0-9A-Za-z]+\))+)", pin) or re.match(
        r"^subd(?:ivision|s?)?\.?\s*((?:\([0-9A-Za-z]+\))+)", pin, re.I
    )
    pinpoint = pin_m.group(1) if pin_m else None

    code = "CONS" if is_const else resolve_code(name_part.strip(" ,"))
    if not code:
        return None
    return Citation(code=code, section=section, article=article, pinpoint=pinpoint)


def leginfo_url(code: str, section: str, article: str | None = None) -> str:
    base = "https://leginfo.legislature.ca.gov/faces/codes_displaySection.xhtml"
    if code == "CONS":
        url = f"{base}?lawCode=CONS&sectionNum=SEC.%20{normalize_section(section)}."
        return url + (f"&article={article}" if article else "")
    return f"{base}?lawCode={code}&sectionNum={section}."
