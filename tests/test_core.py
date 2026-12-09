from calaw_mcp import queries as q
from calaw_mcp.caml import caml_to_text
from calaw_mcp.cites import parse_citation, resolve_code
from calaw_mcp.db import build, connect

from .conftest import SECTIONS, caml, make_zip


def test_parse_citation_forms():
    cases = {
        "Pen. Code, § 187, subd. (a)": ("PEN", "187", "(a)"),
        "Cal. Penal Code § 187(a)": ("PEN", "187", "(a)"),
        "Penal Code section 187": ("PEN", "187", None),
        "PEN 187": ("PEN", "187", None),
        "Code Civ. Proc., § 425.16": ("CCP", "425.16", None),
        "Cal. Civ. Proc. Code § 425.16(b)(1)": ("CCP", "425.16", "(b)(1)"),
        "Welf. & Inst. Code § 300": ("WIC", "300", None),
        "Welfare and Institutions Code section 300": ("WIC", "300", None),
        "Cal. Gov't Code § 12940": ("GOV", "12940", None),
        "Health & Saf. Code, § 11350": ("HSC", "11350", None),
        "Veh. Code § 23152": ("VEH", "23152", None),
        "Pen. Code § 1203.4a": ("PEN", "1203.4a", None),
    }
    for text, (code, sec, pin) in cases.items():
        c = parse_citation(text)
        assert c is not None, text
        assert (c.code, c.section, c.pinpoint) == (code, sec, pin), text


def test_parse_constitution():
    c = parse_citation("Cal. Const., art. I, § 7")
    assert (c.code, c.article, c.section) == ("CONS", "I", "7")


def test_resolve_code_names():
    assert resolve_code("Code of Civil Procedure") == "CCP"
    assert resolve_code("bus. & prof. code") == "BPC"
    assert resolve_code("nonsense code") is None


def test_caml():
    assert caml_to_text(caml("a <i>b</i>", "c")) == "a *b*\n\nc"


def test_lookup(db):
    r = q.lookup_section(db, "Pen. Code § 187")
    assert r["found"] and r["text"].startswith("(a) Murder")
    assert r["toc"]["path"][-1].startswith("CHAPTER 1. Homicide")
    assert "lawCode=PEN&sectionNum=187." in r["source_url"]


def test_lookup_alternate_versions(db):
    r = q.lookup_section(db, "CCP 425.16", as_of_date="2026-12-09")
    assert "(old)" in r["text"]
    assert "(new)" in r["other_versions"][0]["text"]
    r2 = q.lookup_section(db, "CCP 425.16", as_of_date="2027-02-01")
    assert "(new)" in r2["text"]


def test_constitution_needs_article(db):
    r = q.lookup_section(db, code="CONS", section="7")
    assert not r["found"] and len(r["candidates"]) == 2
    r = q.lookup_section(db, "Cal. Const., art. I, § 7")
    assert r["found"] and "due process" in r["text"]


def test_search(db):
    r = q.search_statutes(db, "malice express implied")
    assert r["results"][0]["section"] == "188"
    r = q.search_statutes(db, "vehicle", code="Vehicle Code")
    assert r["total"] == 1


def test_browse_and_context(db):
    top = q.browse_code(db, "PEN")
    assert top["children"][0]["treepath"] == "1"
    ch = q.browse_code(db, "PEN", "1.8")
    assert ch["sections"] == ["187", "188", "189"]
    ctx = q.section_context(db, "Pen. Code § 188", before=1, after=1)
    assert [s["section"] for s in ctx["sections"]] == ["187", "188", "189"]


def test_find_references(db):
    r = q.find_references(db, "Pen. Code § 187")
    got = {x["citation"] for x in r["results"]}
    assert got == {"Pen. Code, § 188", "Pen. Code, § 189", "Veh. Code, § 23152"}


def test_list_codes_and_stats(db):
    codes = {c["law_code"]: c for c in q.list_codes(db)}
    assert codes["PEN"]["sections"] == 3
    assert q.stats(db)["current_sections"] == len(SECTIONS)


def test_rebuild_tracks_history(tmp_path):
    dbp = tmp_path / "h.db"
    build(make_zip(tmp_path / "a.zip"), dbp, log=lambda m: None, snapshot="2026-01-01")
    changed = [list(s) for s in SECTIONS]
    changed[1][10] = caml("(a) For purposes of Section 187, malice may be express or implied. (amended)")
    changed = [tuple(s) for s in changed if s[0] != "PEN3"]
    zb = make_zip(tmp_path / "b.zip", changed)
    stats = build(zb, dbp, log=lambda m: None, snapshot="2026-02-01")
    conn = connect(dbp, readonly=True)
    h = q.section_history(conn, "Pen. Code § 188")
    assert len(h["versions"]) == 2
    assert "(amended)" in q.lookup_section(conn, "Pen. Code § 188")["text"]
    gone = q.lookup_section(conn, "Pen. Code § 189")
    assert not gone["found"] and "last_version" in gone
    assert stats["new_versions"] == 1
