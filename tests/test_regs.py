"""Tests for the California Code of Regulations crawler, parser and queries."""

from __future__ import annotations

from pathlib import Path

import pytest

from calaw_mcp import regs
from calaw_mcp import regs_queries as rq
from calaw_mcp.queries import LookupError_
from calaw_mcp.regs_parse import parse_reg_citation, parse_section, parse_toc

FIX = Path(__file__).parent / "fixtures" / "lii"
R = "/regulations/california"


def page(name: str) -> str:
    return (FIX / name).read_text()


# --- parsing real LII pages ----------------------------------------------------

def test_parse_section_with_subsections():
    s = parse_section(f"{R}/8-CCR-3203", page("8-CCR-3203.html"))
    assert (s.title, s.section, s.heading) == ("8", "3203", "Injury and Illness Prevention Program")
    lines = s.text.splitlines()
    assert lines[0].startswith("(a) Effective July 1, 1991, every employer shall establish")
    assert lines[1].startswith("  (1) Identify the person")
    assert any(l.startswith("    (A) When the Program is first established") for l in lines)
    assert s.note.startswith("Note: Authority cited: Sections 142.3 and 6401.7, Labor Code.")
    assert s.history.startswith("1. New section filed 4-1-77")
    assert "Cal. Code Regs." not in s.history
    assert s.operative_dates == ["7/1/2020"]


def test_parse_section_dedupes_history():
    s = parse_section(f"{R}/22-CCR-70751", page("22-CCR-70751.html"))
    assert s.history.count("1. Amendment of subsection (a)") == 1
    assert "Health and Safety Code" in s.note


def test_parse_section_plain_paragraph():
    s = parse_section(f"{R}/2-CCR-1", page("2-CCR-1.html"))
    assert s.text.startswith("Unless the context requires otherwise")
    assert s.note == ""


def test_parse_toc_levels():
    root = parse_toc(R, page("root.html"))
    assert root.children[0] == (f"{R}/title-1", "Title 1 - General Provisions")
    assert len(root.children) == 27
    t8 = parse_toc(f"{R}/title-8", page("title-8.html"))
    assert t8.heading == "Title 8 - Industrial Relations"
    assert [c for c, _ in t8.children] == [f"{R}/title-8/division-{i}" for i in (1, 2, 3)]
    art = parse_toc(f"{R}/title-8/division-1/chapter-1/article-1",
                    page("title-8_division-1_chapter-1_article-1.html"))
    assert art.children == [] and art.sections == [(f"{R}/8-CCR-1", "§ 1 - Definitions")]


def test_parse_reg_citation():
    cases = {
        "Cal. Code Regs., tit. 8, § 3203": ("8", "3203", None),
        "Cal. Code Regs. tit. 8 § 3203(a)(1)": ("8", "3203", "(a)(1)"),
        "8 CCR 3203": ("8", "3203", None),
        "8 C.C.R. § 3203": ("8", "3203", None),
        "tit. 22, § 70751": ("22", "70751", None),
        "Title 8, section 3203": ("8", "3203", None),
        "California Code of Regulations, title 2, section 11019(b)": ("2", "11019", "(b)"),
        "15 CCR 3000.5": ("15", "3000.5", None),
    }
    for text, want in cases.items():
        assert parse_reg_citation(text) == want, text
    assert parse_reg_citation("Penal Code 187") is None


# --- crawl with a fake site ----------------------------------------------------

def _toc_html(heading, links, root=False):
    items = "".join(f'<li class="tocitem"><a href="{h}">{t}</a></li>' for h, t in links)
    if root:
        items = "".join(f'<li><a href="{h}" title="x">{t}</a></li>' for h, t in links)
    return f'<html><h1 class="title" id="page_title"> {heading} </h1><div class="toc"><ol>{items}</ol></div></html>'


def _sec_html(title, sec, heading, body, note="", history="1. New section filed 1-1-20."):
    return (
        f'<h1 class="title" id="page_title"> Cal. Code Regs. Tit. {title}, § {sec} - {heading} </h1>'
        f'<div class="tab-pane active" id="tab_default_1"><div class="statereg-text">{body}</div>'
        f'<div class="statereg-notes"><div class="statereg-note"><note>Cal. Code Regs. Tit. {title}, § {sec}</note></div>'
        f'<div class="statereg-note"><note><p>{note}</p></note></div>'
        f'<div class="statereg-note"><note>{history}</note></div></div></div>'
        f'<div class="tab-pane" id="tab_default_2"></div>'
    )


def fake_site(v=1):
    site = {
        R: _toc_html("", [(f"{R}/title-8", "Title 8 - Industrial Relations")], root=True),
        f"{R}/title-8": _toc_html("Title 8 - Industrial Relations",
                                  [(f"{R}/title-8/division-1", "Division 1 - DIR")]),
        f"{R}/title-8/division-1": _toc_html("Division 1 - DIR", [
            (f"{R}/8-CCR-3203", "§ 3203 - Injury and Illness Prevention Program"),
            (f"{R}/8-CCR-3204", "§ 3204 - Access to Records"),
        ] + ([(f"{R}/8-CCR-3205", "§ 3205 - Old Rule")] if v == 1 else [])),
        f"{R}/8-CCR-3203": _sec_html(
            "8", "3203", "Injury and Illness Prevention Program",
            '<div class="subsect indent0"><span class="designator">(a)</span> Every employer shall '
            + ("maintain a written program." if v == 1 else "maintain an effective written program.")
            + '<div class="subsect indent1"><span class="designator">(1)</span> Identify the person.</div></div>',
            note="Note: Authority cited: Sections 142.3 and 6401.7, Labor Code. Reference: Sections 142.3 and 6401.7, Labor Code."),
        f"{R}/8-CCR-3204": _sec_html("8", "3204", "Access to Records",
                                     "<p>Employers shall give employees access to exposure records.</p>",
                                     note="Note: Authority cited: Section 142.3, Labor Code. Reference: Section 6400, Labor Code."),
        f"{R}/8-CCR-3205": _sec_html("8", "3205", "Old Rule", "<p>Something repealed later.</p>"),
    }
    return site


class FakeFetcher:
    def __init__(self, site):
        self.site = site
        self.calls = []

    def allowed(self, path):
        return True

    def get(self, path):
        self.calls.append(path)
        return (200, self.site[path]) if path in self.site else (404, "")


@pytest.fixture
def regs_db(tmp_path, monkeypatch):
    db = tmp_path / "calregs.db"
    monkeypatch.setattr(regs, "_today", lambda: "2026-01-05")
    out = regs.crawl(db, max_minutes=5, fetcher=FakeFetcher(fake_site(1)), log=lambda m: None)
    assert out["round_complete"] == "2026-01-05"
    return db


def test_crawl_is_resumable(tmp_path, monkeypatch):
    db = tmp_path / "calregs.db"
    monkeypatch.setattr(regs, "_today", lambda: "2026-01-05")
    f = FakeFetcher(fake_site(1))
    out = regs.crawl(db, max_pages=2, fetcher=f, log=lambda m: None)
    assert out["round_complete"] is None and out["pages_due"] > 0
    out = regs.crawl(db, max_minutes=5, fetcher=f, log=lambda m: None)
    assert out["round_complete"] == "2026-01-05"
    assert len(f.calls) == len(set(f.calls)) == 6
    assert out["current_sections"] == 3
    # a finished round does nothing until refresh_days pass
    out = regs.crawl(db, max_minutes=5, fetcher=f, log=lambda m: None)
    assert len(f.calls) == 6 and out["next_round_after"] == "2026-04-05"


def test_skip_titles(tmp_path, monkeypatch):
    monkeypatch.setattr(regs, "_today", lambda: "2026-01-05")
    f = FakeFetcher(fake_site(1))
    out = regs.crawl(tmp_path / "r.db", max_minutes=5, fetcher=f, skip_titles=("8",), log=lambda m: None)
    assert f.calls == [R] and out["round_complete"] == "2026-01-05" and out["current_sections"] == 0


def test_lookup_and_search(regs_db):
    conn = regs.connect(regs_db, readonly=True)
    r = rq.lookup_regulation(conn, "Cal. Code Regs., tit. 8, § 3203(a)")
    assert r["found"] and r["heading"] == "Injury and Illness Prevention Program"
    assert r["text"].splitlines()[1] == "  (1) Identify the person."
    assert r["toc_path"] == ["Title 8 - Industrial Relations", "Division 1 - DIR"]
    assert r["pinpoint"] == "(a)"
    assert r["source_url"].endswith("/regulations/california/8-CCR-3203")
    assert rq.lookup_regulation(conn, title="8", section="3204")["found"]
    assert not rq.lookup_regulation(conn, "8 CCR 9999")["found"]
    s = rq.search_regulations(conn, "exposure records")
    assert s["total"] == 1 and s["results"][0]["citation"] == "Cal. Code Regs., tit. 8, § 3204"
    assert rq.search_regulations(conn, "employer", title="22")["total"] == 0
    with pytest.raises(LookupError_):
        rq.lookup_regulation(conn, "nonsense")


def test_browse_and_implementing(regs_db):
    conn = regs.connect(regs_db, readonly=True)
    top = rq.browse_regulations(conn)
    assert top["titles"][0]["title"] == "8" and top["titles"][0]["sections"] == 3
    t8 = rq.browse_regulations(conn, title="8")
    assert t8["children"][0]["path"] == f"{R}/title-8/division-1"
    div = rq.browse_regulations(conn, path=f"{R}/title-8/division-1")
    assert [s["label"] for s in div["sections"]][:2] == [
        "§ 3203 - Injury and Illness Prevention Program", "§ 3204 - Access to Records"]
    imp = rq.regulations_implementing(conn, "Labor Code", "6401.7")
    assert [h["citation"] for h in imp["results"]] == ["Cal. Code Regs., tit. 8, § 3203"]
    assert imp["results"][0]["cited_as"] == ["authority", "reference"]
    imp = rq.regulations_implementing(conn, "LAB", "6400")
    assert [(h["citation"], h["cited_as"]) for h in imp["results"]] == [
        ("Cal. Code Regs., tit. 8, § 3204", ["reference"])]


def test_second_round_tracks_changes_and_removals(regs_db, monkeypatch):
    monkeypatch.setattr(regs, "_today", lambda: "2026-04-10")
    out = regs.crawl(regs_db, max_minutes=5, fetcher=FakeFetcher(fake_site(2)), log=lambda m: None)
    assert out["round"] == "2026-04-10" and out["round_complete"] == "2026-04-10"
    assert out["this_run"]["changed"] == 1 and out["this_run"]["unchanged"] == 1
    conn = regs.connect(regs_db, readonly=True)
    r = rq.lookup_regulation(conn, "8 CCR 3203")
    assert "effective written program" in r["text"]
    h = rq.regulation_history(conn, "8 CCR 3203")
    assert len(h["versions"]) == 2 and h["versions"][0]["removed_on"] == "2026-04-10"
    gone = rq.lookup_regulation(conn, "8 CCR 3205")
    assert not gone["found"] and "no longer listed" in gone["message"]
    assert rq.regs_stats(conn)["current_sections"] == 2
