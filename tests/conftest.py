"""Build a small synthetic PUBINFO zip in the real file format."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from calaw_mcp.db import build, connect

NS = 'xmlns:caml="http://lc.ca.gov/legalservices/schemas/caml.1#"'


def caml(*paras: str) -> str:
    body = "".join(f'<p style="margin:0;display:inline;">{p}</p>' for p in paras)
    return f"<caml:Content {NS}>{body}</caml:Content>"


def q(v):
    return "NULL" if v is None else f"`{v}`"


# (id, code, section, effective, division, title, part, chapter, article, history, xml, active)
SECTIONS = [
    ("PEN1", "PEN", "187.", "1997-01-01", None, None, "1.", "1.", None,
     "Amended by Stats. 1996, Ch. 1023, Sec. 385.5. (SB 1497) Effective September 29, 1996.",
     caml("(a) Murder is the unlawful killing of a human being, or a fetus, with malice aforethought.",
          "(b) This section shall not apply to any person who commits an act that results in the death of a fetus if any of the following apply:"),
     "Y"),
    ("PEN2", "PEN", "188.", "2019-01-01", None, None, "1.", "1.", None,
     "Amended by Stats. 2018, Ch. 1015, Sec. 2. (SB 1437) Effective January 1, 2019.",
     caml("(a) For purposes of Section 187, malice may be express or implied."),
     "Y"),
    ("PEN3", "PEN", "189.", "2019-01-01", None, None, "1.", "1.", None,
     "Amended by Stats. 2018, Ch. 1015, Sec. 3.",
     caml("(a) All murder that is perpetrated by means of a destructive device is murder of the first degree, as described in Sections 186 and 187.5 and Section 187."),
     "Y"),
    ("VEH1", "VEH", "23152.", "2017-01-01", "11.", None, None, "12.", "2.",
     "Amended by Stats. 2016, Ch. 765, Sec. 1.",
     caml("(a) It is unlawful for a person who is under the influence of any alcoholic beverage to drive a vehicle.",
          "<i>Penalty</i>: see Section 187 of the Penal Code and Section 1870."),
     "Y"),
    # Two current versions: one until 2027, one operative 2027.
    ("CCP1", "CCP", "425.16.", "2010-01-01", None, None, "2.", "2.", None,
     "Amended by Stats. 2009. Repealed as of January 1, 2027.",
     caml("(a) The Legislature finds and declares that there has been a disturbing increase in lawsuits (old)."),
     "Y"),
    ("CCP2", "CCP", "425.16.", "2026-01-01", None, None, "2.", "2.", None,
     "Added by Stats. 2026. Operative January 1, 2027.",
     caml("(a) The Legislature finds and declares that there has been a disturbing increase in lawsuits (new)."),
     "Y"),
    ("CONS1", "CONS", "SEC. 7.", "1974-11-05", None, None, None, None, "I",
     "Adopted November 5, 1974.",
     caml("(a) A person may not be deprived of life, liberty, or property without due process of law."),
     "Y"),
    ("CONS2", "CONS", "SEC. 7.", "1974-11-05", None, None, None, None, "II",
     "Adopted 1974.",
     caml("A voter may not be required to disclose a vote."),
     "Y"),
]

TOC = [
    # law_code, treepath, level, seq, part, chapter, heading, contains
    ("PEN", "1", 1, 10, "1.", None, "PART 1. OF CRIMES AND PUNISHMENTS [25 - 680.4]", "N"),
    ("PEN", "1.8", 2, 11, "1.", "1.", "CHAPTER 1. Homicide [187 - 199]", "Y"),
    ("VEH", "1", 1, 20, None, None, "DIVISION 11. RULES OF THE ROAD [21000 - 23336]", "N"),
    ("VEH", "1.2", 2, 21, None, "12.", "CHAPTER 12. Public Offenses [23100 - 23249.55]", "Y"),
    ("CCP", "1", 1, 30, "2.", None, "PART 2. OF CIVIL ACTIONS [307 - 1062.20]", "Y"),
]
TOC_SECTIONS = [
    ("PEN", "1.8", "187.", 1), ("PEN", "1.8", "188.", 2), ("PEN", "1.8", "189.", 3),
    ("VEH", "1.2", "23152.", 1), ("CCP", "1", "425.16.", 1),
]


def make_zip(path: Path, sections=SECTIONS) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("CODES_TBL.dat", "\n".join(
            "\t".join(q(v) for v in r) for r in [
                ("PEN", "Penal Code"), ("VEH", "Vehicle Code"),
                ("CCP", "Code of Civil Procedure"), ("CONS", "California Constitution"),
            ]) + "\n")
        toc = []
        for code, tp, lvl, seq, part, chap, heading, cont in TOC:
            row = [code, None, None, part, chap, None, heading, "Y", "x", "2020-01-01 00:00:00",
                   seq, lvl, 1, tp, cont, None, None, None, None]
            toc.append("\t".join(q(v) for v in row))
        zf.writestr("LAW_TOC_TBL.dat", "\n".join(toc) + "\n")
        ts = []
        for i, (code, tp, sec, order) in enumerate(TOC_SECTIONS):
            sid = next(x[0] for x in SECTIONS if x[1] == code and x[2] == sec)
            row = [f"T{i}", code, tp, sec, order, None, None, None, None, "x", None, f"V{sid}", i]
            ts.append("\t".join(q(v) for v in row))
        zf.writestr("LAW_TOC_SECTIONS_TBL.dat", "\n".join(ts) + "\n")
        lines = []
        for i, (sid, code, sec, eff, div, title, part, chap, art, hist, xml, act) in enumerate(sections):
            lob = f"LAW_SECTION_TBL_{i + 1}.lob"
            zf.writestr(lob, xml)
            row = [sid, code, sec, "2018", "1015", "2", f"{eff} 00:00:00", f"V{sid}", div, title,
                   part, chap, art, hist, lob, act, "x", "2020-01-01 00:00:00"]
            lines.append("\t".join(q(v) for v in row))
        zf.writestr("LAW_SECTION_TBL.dat", "\n".join(lines) + "\n")
    return path


@pytest.fixture
def db(tmp_path):
    zp = make_zip(tmp_path / "pubinfo_2025.zip")
    dbp = tmp_path / "calaw.db"
    build(zp, dbp, log=lambda m: None)
    conn = connect(dbp, readonly=True)
    yield conn
    conn.close()
