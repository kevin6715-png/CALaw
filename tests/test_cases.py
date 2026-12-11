"""Tests for the case law build, citation extraction and queries."""

from __future__ import annotations

import bz2
import csv
import io

import pytest

from calaw_mcp import cases
from calaw_mcp import cases_queries as cq
from calaw_mcp.cases_text import html_to_text, parse_case_citation, reg_cites, statute_cites
from calaw_mcp.queries import LookupError_

DATE = "2026-09-30"


# --- citation extraction ------------------------------------------------------

def test_statute_cites_forms():
    t = ("We agree (Pen. Code, § 187, subd. (a)), and Penal Code section 1170.95 applies. See "
         "Code Civ. Proc., §§ 425.16, 425.17; section 1101, subdivision (b) of the Evidence "
         "Code; sections 6600 and 6601 of the Welfare and Institutions Code; Welf. & Inst. Code, "
         "§ 707(b); Cal. Civ. Proc. Code § 437c; Gov. Code § 12940(h); Bus. & Prof. Code section "
         "17200; Cal. Const., art. I, § 7; article XIII A, section 2 of the California "
         "Constitution. Pen. Code, § 187, 12 Cal.4th 1.")
    got = statute_cites(t)
    assert got[("PEN", "", "187")] == 2
    for key in [("PEN", "", "1170.95"), ("CCP", "", "425.16"), ("CCP", "", "425.17"),
                ("EVID", "", "1101"), ("WIC", "", "6600"), ("WIC", "", "6601"), ("WIC", "", "707"),
                ("CCP", "", "437c"), ("GOV", "", "12940"), ("BPC", "", "17200"),
                ("CONS", "I", "7"), ("CONS", "XIIIA", "2")]:
        assert key in got, key
    assert ("PEN", "", "12") not in got  # a reporter volume after a single § is not a section


def test_bare_section_not_counted():
    assert not statute_cites("Under section 187, the jury must find malice.")


def test_federal_codes_not_counted():
    assert not statute_cites("42 U.S.C. § 1983 and Internal Revenue Code section 501")


def test_reg_cites():
    got = reg_cites("Cal. Code Regs., tit. 8, § 3203; tit. 22, § 70751; 15 CCR 3000; "
                    "California Code of Regulations, title 2, section 11009")
    assert set(got) == {("8", "3203"), ("22", "70751"), ("15", "3000"), ("2", "11009")}


def test_parse_case_citation():
    assert parse_case_citation("60 Cal.4th 1") == (60, "cal4th", "1")
    assert parse_case_citation("1 Cal. App. 5th 100, 105 (2016)") == (1, "calapp5th", "100")
    assert parse_case_citation("Tarasoff v. Regents") is None


def test_html_to_text():
    s = '<p>Hello &amp; <b>world</b></p><page-number citation-index="1" label="232">*232</page-number><p>x</p>'
    assert html_to_text(s) == "Hello & world\n[*232]\nx"


# --- a tiny dump in CourtListener's CSV format ---------------------------------

def _csv(header, rows) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf, quoting=csv.QUOTE_ALL, escapechar="\\", doublequote=False, lineterminator="\n")
    w.writerow(header)
    for r in rows:
        w.writerow([r.get(h, "") for h in header])
    return buf.getvalue().encode()


OPINION_HTML = (
    '<p>Defendant was convicted of murder (Pen. Code, § 187, subd. (a)). We consider '
    'whether section 1101, subdivision (b) of the Evidence Code permitted the "other acts" '
    'evidence. See Cal. Code Regs., tit. 15, § 3000.</p>\n<p>Affirmed.</p>'
)


@pytest.fixture()
def db(tmp_path):
    src = tmp_path / "dump"
    src.mkdir()

    def put(name, header, rows, compress=True):
        data = _csv(header, rows)
        if compress:
            (src / f"{name}-{DATE}.csv.bz2").write_bytes(bz2.compress(data))
        else:
            (src / f"{name}-{DATE}.csv").write_bytes(data)

    put("courts", ["id", "full_name", "short_name", "citation_string", "jurisdiction"], [
        {"id": "cal", "full_name": "California Supreme Court", "short_name": "California Supreme Court",
         "citation_string": "Cal."},
        {"id": "calctapp", "full_name": "California Court of Appeal", "short_name": "California Court of Appeal",
         "citation_string": "Cal. Ct. App."},
        {"id": "nysupct", "full_name": "NY", "short_name": "NY", "citation_string": "N.Y."},
    ], compress=False)
    put("dockets", ["id", "court_id", "docket_number", "case_name"], [
        {"id": "1", "court_id": "cal", "docket_number": "S100"},
        {"id": "2", "court_id": "calctapp", "docket_number": "B200"},
        {"id": "3", "court_id": "nysupct", "docket_number": "X"},
    ])
    ch = ["id", "date_filed", "date_filed_is_approximate", "slug", "case_name_short", "case_name",
          "case_name_full", "source", "judges", "syllabus", "summary", "headnotes", "headmatter",
          "disposition", "citation_count", "precedential_status", "blocked", "docket_id"]
    put("opinion-clusters", ch, [
        {"id": "10", "date_filed": "1976-07-01", "date_filed_is_approximate": "f", "slug": "tarasoff-v-regents",
         "case_name": "Tarasoff v. Regents of University of California", "citation_count": "900",
         "precedential_status": "Published", "blocked": "f", "docket_id": "1",
         "syllabus": "<p>Duty to warn.</p>"},
        {"id": "20", "date_filed": "2019-03-04", "date_filed_is_approximate": "f", "slug": "people-v-smith",
         "case_name": "People v. Smith", "citation_count": "3", "precedential_status": "Unpublished",
         "blocked": "f", "docket_id": "2"},
        {"id": "30", "date_filed": "2019-03-04", "date_filed_is_approximate": "f", "slug": "ny",
         "case_name": "New York case", "citation_count": "1", "precedential_status": "Published",
         "blocked": "f", "docket_id": "3"},
    ])
    put("citations", ["id", "volume", "reporter", "page", "type", "cluster_id"], [
        {"id": "1", "volume": "17", "reporter": "Cal. 3d", "page": "425", "type": "2", "cluster_id": "10"},
        {"id": "2", "volume": "551", "reporter": "P.2d", "page": "334", "type": "4", "cluster_id": "10"},
        {"id": "3", "volume": "1", "reporter": "N.Y.", "page": "1", "type": "2", "cluster_id": "30"},
    ])
    oh = ["id", "author_str", "per_curiam", "joined_by_str", "type", "plain_text", "html", "html_lawbox",
          "html_columbia", "html_anon_2020", "xml_harvard", "html_with_citations", "cluster_id"]
    put("opinions", oh, [
        {"id": "100", "author_str": "Tobriner", "type": "020lead", "cluster_id": "10",
         "xml_harvard": "<opinion><p>Therapists owe a duty to warn. Civil Code section 43.92 "
                        "came later. A \\ backslash.</p></opinion>"},
        {"id": "101", "author_str": "Clark", "type": "040dissent", "cluster_id": "10",
         "plain_text": "I dissent. Gov. Code, § 820.2 immunizes the decision."},
        {"id": "102", "type": "010combined", "cluster_id": "10",
         "plain_text": "Duplicate combined copy of the majority and dissent."},
        {"id": "200", "type": "010combined", "cluster_id": "20", "html_with_citations": OPINION_HTML},
        {"id": "300", "type": "010combined", "cluster_id": "30", "plain_text": "Pen. Code, § 187"},
    ])
    put("citation-map", ["id", "depth", "cited_opinion_id", "citing_opinion_id"], [
        {"id": "1", "depth": "2", "cited_opinion_id": "100", "citing_opinion_id": "200"},
        {"id": "2", "depth": "1", "cited_opinion_id": "100", "citing_opinion_id": "300"},
    ])
    path = tmp_path / "calcases.db"
    stats = cases.build(DATE, path, str(src), log=lambda m: None)
    assert stats["cases"] == 2 and stats["opinions"] == 4
    conn = cases.connect(path, readonly=True)
    yield conn
    conn.close()


def test_lookup_by_citation(db):
    r = cq.lookup_case(db, "17 Cal.3d 425")
    assert r["name"].startswith("Tarasoff")
    assert r["citation"].startswith("17 Cal.3d 425")
    assert r["court"] == "Cal. Supreme Ct."
    assert "duty to warn" in r["text"] and "DISSENT OPINION (Clark)" in r["text"]
    assert "A \\ backslash." in r["text"]
    assert "Duplicate combined copy" not in r["text"]
    assert r["summary"] == "Duty to warn."
    assert cq.lookup_case(db, "551 P.2d 334")["case_id"] == 10


def test_lookup_by_name_and_paging(db):
    r = cq.lookup_case(db, "Tarasoff v. Regents", max_chars=1000)
    assert r["case_id"] == 10
    with pytest.raises(LookupError_):
        cq.lookup_case(db, "99 Cal.5th 1")


def test_search(db):
    r = cq.search_cases(db, "duty warn")
    assert [x["case_id"] for x in r["results"]] == [10]
    assert "[" in r["results"][0]["snippet"]
    assert cq.search_cases(db, "People v. Smith")["results"][0]["case_id"] == 20
    assert cq.search_cases(db, "duty", court="appeal")["results"] == []


def test_cases_citing_statute(db):
    r = cq.cases_citing_statute(db, "Penal Code section 187")
    assert r["total"] == 1 and r["results"][0]["name"] == "People v. Smith"  # NY case excluded
    assert cq.cases_citing_statute(db, code="EVID", section="1101")["total"] == 1
    assert cq.cases_citing_statute(db, "Gov. Code § 820.2")["results"][0]["case_id"] == 10
    assert cq.cases_citing_statute(db, "Pen. Code § 187", published_only=True)["total"] == 0
    assert cq.cases_citing_statute(db, "Pen. Code § 187", date_to="2018")["total"] == 0


def test_cases_citing_regulation(db):
    assert cq.cases_citing_regulation(db, "15 CCR 3000")["results"][0]["case_id"] == 20


def test_case_citations(db):
    r = cq.case_citations(db, "17 Cal.3d 425")
    assert r["total"] == 1 and r["results"][0]["case_id"] == 20 and r["results"][0]["times_cited"] == 2
    assert cq.case_citations(db, case_id=20, direction="cites")["results"][0]["case_id"] == 10


def test_stats(db):
    s = cq.cases_stats(db)
    assert s["cases_by_court"] == {"Cal. Supreme Ct.": 1, "Cal. Ct. App.": 1}
    assert s["dump"] == DATE


def test_default_code_footnote():
    t = ("Defendant was convicted under section 245.1 All further statutory references are to the "
         "Penal Code unless otherwise indicated. Under section 12031, subdivision (a)(1), and "
         "§§ 186.22, 667.5, the court erred. See also section 526a of the Code of Civil Procedure, "
         "28 U.S.C. § 1291, Evid. Code, § 352, section 5 of the Act, Cal. Code Regs., tit. 15, § 3000, "
         "and Cal. Const., art. I, § 16.")
    got = statute_cites(t)
    assert got[("PEN", "", "12031")] == 1
    assert ("PEN", "", "186.22") in got and ("PEN", "", "667.5") in got
    assert ("PEN", "", "245.1") not in got   # before the footnote
    for bad in ("526a", "1291", "352", "5", "16", "3000"):
        assert ("PEN", "", bad) not in got, bad
    assert ("CCP", "", "526a") in got and ("EVID", "", "352") in got
