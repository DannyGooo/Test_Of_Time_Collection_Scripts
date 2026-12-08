import json
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import fse_tot as f
import scholar_browser as b


def card(title, authors="A Author, B Other - Proceedings of FSE, 2017 - dl.acm.org", cited=None,
         footer=("Save", "Cite", "Related articles")):
    """One Scholar result as scholar_browser.read_results() returns it from the page."""
    links = [{"text": text, "url": ""} for text in footer]
    if cited is not None:
        links.append({"text": "Cited by %d" % cited, "url": "https://scholar.google.com/scholar?cites=1"})
    return {"title": title, "authors": authors, "result_url": "https://example.org/paper", "links": links}


class WindowClosed(Exception):
    """Stands in for Playwright's Error."""


class FakePage:
    """Stands in for a Playwright page: every goto() shows the next scripted page."""

    def __init__(self, *shown):
        self.script = list(shown)
        self.current = {}
        self.url = "about:blank"
        self.visited = []
        self.waited = 0

    def show(self, shown, url=None):
        self.current, self.polls = shown, 0
        self.url = shown.get("url") or url or self.url

    def goto(self, url, **_):
        self.visited.append(url)
        self.show(self.script.pop(0), url)
        if self.current.get("closed"):      # the window was closed under the script
            raise WindowClosed("Target page, context or browser has been closed")
        return SimpleNamespace(status=self.current.get("status", 200))

    def wait_for_timeout(self, milliseconds):
        self.waited += milliseconds
        self.polls += 1
        # "then" replaces the page after "after" waits, e.g. once the person completes a verification
        if self.current.get("then") and self.polls >= self.current.get("after", 1):
            self.show(self.current["then"], self.visited[-1])

    def is_closed(self):
        return bool(self.current.get("closed"))

    def locator(self, selector):
        shown = self.current
        cards = shown.get("cards", [])
        return SimpleNamespace(
            count=lambda: {b.CARDS: len(cards), b.CHALLENGE: int(shown.get("challenge", False))}[selector],
            inner_text=lambda timeout=None: shown.get("text", ""),
            evaluate_all=lambda script: cards)


VERIFICATION = {"status": 429, "url": "https://www.google.com/sorry/index?continue=x", "challenge": True,
                "text": "Our systems have detected unusual traffic from your computer network."}


class IsolatedCase(unittest.TestCase):
    """Temporary run directories, no API key, and no test may open a real browser by accident."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.collect_auto = b.collect_auto
        for target, name, value in (
                [(f, name, os.path.join(self.tmp.name, name)) for name in ("MANUAL_DIR", "OUT_DIR", "CACHE_DIR")]
                + [(b, "collect_auto", Mock(side_effect=AssertionError("a test tried to open a real browser"))),
                   (b, "profile_root", lambda: os.path.join(self.tmp.name, "profiles"))]):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        for patcher in (patch.dict(os.environ), patch.dict(f.CFG, {"gs_delay_seconds": [0, 0], "rank_by": "gs"})):
            patcher.start()
            self.addCleanup(patcher.stop)
        os.environ.pop("SERPAPI_KEY", None)
        self.paper = {"doi": "10.1/example", "title": "Fairness testing", "authors": [{"name": "A. Author"}]}


class AutomaticCollectionTests(IsolatedCase):
    def search(self, page, papers=None, patience=0):
        records = {}
        b.run_searches(page, papers or [self.paper], records, patience)
        return records

    def test_saves_the_matching_result_with_provenance_and_no_prompt(self):
        page = FakePage({"cards": [card("Something else", cited=999), card("[PDF] Fairness testing", cited=536)]})
        with patch("builtins.input", side_effect=AssertionError("prompted")):
            records = self.search(page)
        record = records[b.paper_key(self.paper)]
        self.assertEqual(record["gs"], 536)
        self.assertEqual(record["matched_title"], "Fairness testing")
        self.assertEqual(record["collection_method"], "browser:auto")
        self.assertFalse(record["reviewed"])
        self.assertEqual(record["search_url"], f.gs_search_url(self.paper["title"]))
        self.assertEqual(page.visited, [f.gs_search_url(self.paper["title"])])
        self.assertEqual(b.load_records(), records)

    def test_searches_without_quotes_when_the_exact_title_finds_nothing(self):
        page = FakePage({"cards": []}, {"cards": [card("Fairness testing", cited=7)]})
        records = self.search(page)
        loose = f.gs_search_url(self.paper["title"], exact=False)
        self.assertNotIn("%22", loose)
        self.assertEqual(page.visited, [f.gs_search_url(self.paper["title"]), loose])
        self.assertEqual(records[b.paper_key(self.paper)]["gs"], 7)
        self.assertEqual(records[b.paper_key(self.paper)]["search_url"], loose)

    def test_unrelated_results_save_nothing(self):
        page = FakePage({"cards": []}, {"cards": [card("A different study of testing", cited=5)]})
        self.assertEqual(self.search(page), {})
        self.assertFalse(os.path.exists(b.records_path()))

    def test_verification_page_stops_the_collection_and_keeps_earlier_counts(self):
        papers = [self.paper, dict(self.paper, doi="10.1/second", title="Second paper"),
                  dict(self.paper, doi="10.1/third", title="Third paper")]
        page = FakePage({"cards": [card("Fairness testing", cited=10)]}, VERIFICATION)
        records = self.search(page, papers)
        self.assertEqual({key: r["gs"] for key, r in records.items()}, {"10.1/example": 10})
        self.assertEqual(len(page.visited), 2)      # the third paper is never searched
        self.assertEqual(page.waited, b.SETTLE * 1000)      # patience 0: no waiting for a person
        self.assertEqual(b.load_records(), records)

    def test_collection_continues_once_the_person_clears_the_verification(self):
        cleared = {"cards": [card("Fairness testing", cited=3)]}
        page = FakePage(dict(VERIFICATION, then=cleared, after=b.SETTLE // 2 + 2))
        self.assertEqual(self.search(page, patience=300)[b.paper_key(self.paper)]["gs"], 3)
        self.assertEqual(page.waited, b.SETTLE * 1000 + 4000)

    def test_uncleared_verification_times_out(self):
        page = FakePage(VERIFICATION)
        self.assertEqual(self.search(page, patience=6), {})
        self.assertEqual(page.waited, b.SETTLE * 1000 + 6000)

    def test_interstitial_that_finishes_by_itself_needs_nobody(self):
        page = FakePage({"text": "Please wait while we verify your session", "after": 2,
                         "then": {"cards": [card("Fairness testing", cited=5)]}})
        self.assertEqual(self.search(page, patience=0)[b.paper_key(self.paper)]["gs"], 5)
        self.assertEqual(page.waited, 4000)

    def test_closed_window_is_reopened_once_and_the_paper_retried(self):
        papers = [self.paper, dict(self.paper, doi="10.1/second", title="Second paper")]
        first = FakePage({"closed": True})
        second = FakePage({"cards": [card("Fairness testing", cited=4)]}, {"closed": True})
        reopen = Mock(return_value=second)
        records = {}
        with self.assertRaises(WindowClosed):       # closed again: the collection ends
            b.run_searches(first, papers, records, 0, (WindowClosed,), reopen)
        reopen.assert_called_once_with()
        self.assertEqual({key: r["gs"] for key, r in records.items()}, {"10.1/example": 4})
        self.assertEqual(b.load_records(), records)

    def test_three_papers_without_any_result_stop_the_collection(self):
        papers = [dict(self.paper, doi="10.1/%d" % n, title="Paper number %d" % n) for n in range(5)]
        page = FakePage({"cards": [card("Paper number 0", cited=1)]}, *[{"cards": []}] * 6)
        self.assertEqual(list(self.search(page, papers)), ["10.1/0"])
        self.assertEqual(len(page.visited), 7)      # 1 + three papers searched twice; the fifth is never searched

    def test_page_state(self):
        page = FakePage()
        for shown, status, expected in (
                ({"cards": [card("x")], "text": "a paper titled I am not a robot"}, 200, "results"),
                ({"url": "https://www.google.com/sorry/index?continue=x"}, 200, "blocked"),
                ({"url": "https://scholar.google.com/scholar?q=x"}, 429, "blocked"),
                ({"url": "https://scholar.google.com/scholar?q=x", "challenge": True}, 200, "blocked"),
                ({"url": "https://scholar.google.com/scholar?q=x",
                  "text": "We're sorry... your computer or network may be sending automated queries."}, 200, "blocked"),
                ({"url": "https://scholar.google.com/scholar?q=x", "text": "did not match any articles"}, 200, "results"),
                ({"url": "https://consent.google.com/m?continue=x", "text": "Before you continue"}, 200, "other")):
            page.show(shown)
            self.assertEqual(b.page_state(page, status), expected, shown)

    def test_absent_cited_by_is_zero_only_when_the_footer_was_read(self):
        title = self.paper["title"]
        self.assertEqual(b.auto_select(b.ranked_results([card(title)], title), self.paper)["gs"], 0)
        unread = b.ranked_results([card(title, footer=())], title)
        self.assertIsNone(b.auto_select(unread, self.paper)["gs"])
        self.assertEqual(self.search(FakePage({"cards": [card(title, footer=())]})), {})

    def test_looser_title_needs_a_shared_author(self):
        paper = {"title": "Fairness testing: testing software for discrimination",
                 "authors": [{"name": "Sainyam Galhotra"}, {"name": "Yuriy Brun"}, {"name": "Alexandra Meliou"}]}
        longer = paper["title"] + " (extended version)"

        def select(authors, title=longer):
            return b.auto_select(b.ranked_results([card(title, authors=authors, cited=40)], paper["title"]), paper)

        self.assertLess(b.ranked_results([card(longer)], paper["title"])[0]["similarity"], 0.97)
        self.assertIsNone(select("X Other, Y Person - arXiv preprint, 2019 - arxiv.org"))
        self.assertEqual(select("S Galhotra, Y Brun, A Meliou\xa0- Proceedings of the 2017 11th Joint …, 2017")["gs"], 40)
        self.assertEqual(select("", title=paper["title"])["gs"], 40)   # identical title, authors not shown

    def test_identical_titles_prefer_the_shared_author_then_the_larger_count(self):
        title = self.paper["title"]
        results = b.ranked_results([card(title, authors="Z Stranger - Other venue, 2020", cited=900),
                                    card(title, cited=12), card(title, cited=536)], title)
        self.assertEqual(b.auto_select(results, self.paper)["gs"], 536)

    def test_main_record_wins_over_a_less_cited_version_and_over_a_namesake(self):
        paper = {"title": "Fairness testing: testing software for discrimination",
                 "authors": [{"name": "Sainyam Galhotra"}, {"name": "Yuriy Brun"}]}
        ours = "S Galhotra, Y Brun - Proceedings of FSE, 2017 - dl.acm.org"
        typo = paper["title"].replace("software", "softwares")      # how Scholar happens to print the main record
        results = b.ranked_results([card(paper["title"], authors="Z Stranger - Other venue, 2020", cited=900),
                                    card(paper["title"], authors=ours, cited=12),
                                    card(typo, authors=ours, cited=536),
                                    card(paper["title"] + " (extended version)", authors=ours, cited=700)], paper["title"])
        self.assertTrue(b.SAME_TITLE <= min(r["similarity"] for r in results if r["title"] == typo) < 1)
        chosen = b.auto_select(results, paper)
        self.assertEqual((chosen["gs"], chosen["title"]), (536, typo))

    def test_saved_papers_need_no_browser_or_terminal(self):
        saved = {b.paper_key(self.paper): {"gs": 42, "matched_title": "Fairness testing",
                                           "retrieved_at": "2026-12-08T00:00:00+00:00"}}
        b.save_records(saved)
        with patch.object(b.sys.stdin, "isatty", return_value=False):
            self.assertEqual(b.collect_automatic([self.paper]), saved)

    def test_missing_playwright_is_reported_as_unavailable(self):
        with patch.dict(sys.modules, {"playwright": None, "playwright.sync_api": None}):
            with self.assertRaisesRegex(b.BrowserUnavailable, "pip install playwright"):
                self.collect_auto([self.paper], {})

    def test_browser_falls_back_to_the_next_installed_one(self):
        class LaunchError(Exception):
            pass
        launched = []

        def launch(profile, **options):
            launched.append((profile, options.get("channel"), options["headless"]))
            if options.get("channel") == "chrome":
                raise LaunchError("Chromium distribution 'chrome' is not found")
            return "context"

        playwright = SimpleNamespace(chromium=SimpleNamespace(launch_persistent_context=launch))
        self.assertEqual(b.open_browser(playwright, LaunchError, False), ("context", "msedge"))
        self.assertEqual([(channel, headless) for _, channel, headless in launched], [("chrome", False), ("msedge", False)])
        self.assertNotEqual(launched[0][0], launched[1][0])     # browsers do not share a profile
        self.assertTrue(launched[0][0].startswith(self.tmp.name))

        def refuse(profile, **options):
            raise LaunchError("not installed")
        playwright.chromium.launch_persistent_context = refuse
        with self.assertRaisesRegex(b.BrowserUnavailable, "no browser could be started"):
            b.open_browser(playwright, LaunchError, False)


class BrowserCountsTests(IsolatedCase):

    def record(self, count=42):
        return {"gs": count, "matched_title": self.paper["title"],
                "retrieved_at": "2026-12-08T00:00:00+00:00", "reviewed": True}

    def test_citation_count_handles_thousands_without_guessing_zero(self):
        self.assertEqual(b.citation_count("Cited by 1,234"), 1234)
        self.assertEqual(b.citation_count("Cited by 1\u202f234"), 1234)
        self.assertEqual(b.citation_count("Cited by 0"), 0)
        self.assertIsNone(b.citation_count("Related articles"))
        self.assertIsNone(b.citation_count(""))

    def test_ranking_and_absent_citation_link(self):
        results = b.ranked_results([
            {"title": "Something else", "links": [{"text": "Cited by 999", "url": "other"}]},
            {"title": "[PDF] Fairness testing", "links": []},
        ], self.paper["title"])
        self.assertEqual(results[0]["title"], self.paper["title"])
        self.assertIsNone(results[0]["gs"])

    def test_resume_skips_saved_records_without_loading_browser(self):
        saved = {b.paper_key(self.paper): self.record()}
        b.save_records(saved)
        with patch.object(b.sys.stdin, "isatty", return_value=False):
            self.assertEqual(b.collect([self.paper]), saved)

    def test_failed_atomic_write_preserves_previous_counts(self):
        b.save_records({"old": self.record(12)})
        with patch.object(b.os, "replace", side_effect=OSError("interrupted")):
            with self.assertRaises(OSError):
                b.save_records({"new": self.record(99)})
        self.assertEqual(b.load_records(), {"old": self.record(12)})

    def test_invalid_saved_count_is_rejected(self):
        b.save_records({"bad": self.record(-1)})
        with self.assertRaises(ValueError):
            b.load_records()

    def test_verification_page_cannot_be_accepted_as_a_count(self):
        page = Mock(url="https://scholar.google.com/scholar?q=test")
        page.locator.return_value.inner_text.return_value = "Verifying your request"
        with patch.object(b, "prompt", side_effect=["1", "q"]), patch.object(b, "read_results") as read:
            self.assertEqual(b.review(page, self.paper), (None, True))
            read.assert_not_called()

    def test_exact_match_requires_acceptance_and_records_provenance(self):
        page = Mock(url="https://scholar.google.com/scholar?q=test")
        page.locator.return_value.inner_text.return_value = "Search results"
        results = b.ranked_results([{"title": self.paper["title"], "authors": "A. Author - 2017",
                                     "links": [{"text": "Cited by 123", "url": "https://scholar.google.com/scholar?cites=1"}]}],
                                   self.paper["title"])
        with patch.object(b, "prompt", return_value=""), patch.object(b, "read_results", return_value=results):
            record, stop = b.review(page, self.paper)
        self.assertFalse(stop)
        self.assertEqual(record["gs"], 123)
        self.assertEqual(record["matched_authors"], "A. Author - 2017")
        self.assertTrue(record["retrieved_at"].endswith("+00:00"))

    def test_ambiguous_exact_matches_have_no_default_selection(self):
        page = Mock(url="https://scholar.google.com/scholar?q=test")
        page.locator.return_value.inner_text.return_value = "Search results"
        results = b.ranked_results([{"title": self.paper["title"], "links": [{"text": "Cited by 123"}]}] * 2,
                                   self.paper["title"])
        with patch.object(b, "prompt", side_effect=["", "q"]), patch.object(b, "read_results", return_value=results):
            self.assertEqual(b.review(page, self.paper), (None, True))

    def test_skipping_a_missing_count_does_not_write_zero(self):
        page = Mock(url="https://scholar.google.com/scholar?q=test")
        page.locator.return_value.inner_text.return_value = "Search results"
        results = b.ranked_results([{"title": self.paper["title"], "links": []}], self.paper["title"])
        with patch.object(b, "prompt", side_effect=["1", "r", "s"]), patch.object(b, "read_results", return_value=results):
            self.assertEqual(b.review(page, self.paper), (None, False))

    def test_pipeline_merges_saved_counts_outside_top_limit_and_honors_manual(self):
        papers = [dict(self.paper, pages="1-10", dblp_key="a"),
                  dict(self.paper, doi="10.1/second", title="Second paper", pages="11-20", dblp_key="b")]
        b.save_records({b.paper_key(papers[0]): self.record(12), b.paper_key(papers[1]): self.record(34)})
        f.save_papers(papers)
        f.save_citations([dict(papers[0], gs=0, manual_sources=["gs"]), papers[1]])   # 0 typed into citations.csv
        args = SimpleNamespace(gs_browser=False, no_gs=True, gs_top=1)
        with patch.object(f, "openalex_works", return_value={}), patch.object(f, "s2_counts", return_value={}), \
                patch.object(f, "crossref_counts", return_value={}), patch.object(f, "gs_lookup") as lookup:
            result = {p["doi"]: p for p in f.step_citations(args)}
        lookup.assert_not_called()
        self.assertEqual(result["10.1/example"]["gs"], 0)
        self.assertEqual(result["10.1/example"]["gs_source"], "manual")
        self.assertEqual(result["10.1/second"]["gs"], 34)
        self.assertEqual(result["10.1/second"]["gs_source"], "scholar:browser")
        self.assertEqual(result["10.1/second"]["gs_retrieved_at"], self.record()["retrieved_at"])
        saved = {p["doi"]: p for p in f.read_csv("citations.csv")}
        self.assertEqual((saved["10.1/example"]["gs"], saved["10.1/example"]["collected_gs"],
                          saved["10.1/example"]["manual_sources"]), (0, None, ["gs"]))
        self.assertEqual((saved["10.1/second"]["rank"], saved["10.1/second"]["manual_sources"]), (1, []))

    def seed_previous(self, count=10):
        papers = [dict(self.paper, pages="1-10", dblp_key="a"),
                  dict(self.paper, doi="10.1/second", title="Second paper", pages="11-20", dblp_key="b")]
        f.save_papers(papers)
        for paper in papers:
            paper.update(openalex=count, s2=count, crossref=count, gs=count, gs_source="scholar")
        f.save_citations(papers)
        return papers

    def test_resume_only_queries_missing_source_and_preserves_zero(self):
        papers = self.seed_previous(count=0)
        papers[1]["s2"] = None
        papers[1]["gs"] = None
        f.save_citations(papers)
        args = SimpleNamespace(no_gs=False, gs_top=0, gs_browser=True)
        with patch.object(f, "openalex_works") as oa, patch.object(f, "crossref_counts") as cr, \
                patch.object(f, "s2_counts", return_value={"10.1/second": 9}) as s2, \
                patch.object(b, "collect", return_value={"10.1/second": self.record(123)}) as collect:
            result = {p["doi"]: p for p in f.step_citations(args)}
        oa.assert_not_called()
        cr.assert_not_called()
        s2.assert_called_once_with(["10.1/second"], use_cache=False)
        self.assertEqual([p["doi"] for p in collect.call_args.args[0]], ["10.1/second"])
        self.assertEqual(result["10.1/example"]["gs"], 0)
        self.assertEqual(result["10.1/second"]["gs"], 123)
        self.assertEqual(result["10.1/second"]["s2"], 9)

    def test_typed_counts_survive_a_rerun_and_are_not_queried_again(self):
        self.seed_previous(count=7)
        rows = f.read_csv("citations.csv")
        rows[1].update(openalex=70, gs=71)                       # typed into the spreadsheet
        f.write_csv("citations.csv", rows, f.CIT_FIELDS)
        with patch.object(f, "REFRESH", True), patch.object(f, "s2_counts", return_value={}), \
                patch.object(f, "crossref_counts", return_value={}), \
                patch.object(f, "openalex_works", return_value={"10.1/example": {"cited_by_count": 9}}) as oa, \
                patch.object(b, "collect_automatic", return_value={}) as browser:
            result = {p["doi"]: p for p in f.step_citations(SimpleNamespace(no_gs=False, gs_top=0))}
        self.assertEqual(oa.call_args.args[0], ["10.1/example"])
        self.assertEqual([p["doi"] for p in browser.call_args.args[0]], ["10.1/example"])
        self.assertEqual(result["10.1/example"]["openalex"], 9)
        edited = result["10.1/second"]
        self.assertEqual((edited["openalex"], edited["gs"], edited["gs_source"], edited["manual_sources"]),
                         (70, 71, "manual", ["gs", "openalex"]))
        saved = {p["doi"]: p for p in f.read_csv("citations.csv")}["10.1/second"]
        self.assertEqual((saved["openalex"], saved["collected_openalex"], saved["gs"], saved["collected_gs"]),
                         (70, 7, 71, 7))

    def test_complete_resume_needs_no_network_or_browser(self):
        self.seed_previous()
        with patch.object(f, "openalex_works") as oa, patch.object(f, "crossref_counts") as cr, \
                patch.object(f, "s2_counts") as s2, patch.object(b, "collect") as collect:
            f.step_citations(SimpleNamespace(no_gs=False, gs_top=0))
        for lookup in (oa, cr, s2, collect):
            lookup.assert_not_called()

    def test_new_run_queries_all_sources_with_browser_option(self):
        papers = self.seed_previous()
        os.unlink(os.path.join(f.OUT_DIR, "citations.csv"))
        with patch.object(f, "openalex_works", return_value={}) as oa, \
                patch.object(f, "crossref_counts", return_value={}) as cr, \
                patch.object(f, "s2_counts", return_value={}) as s2, \
                patch.object(b, "collect", return_value={}) as collect:
            f.step_citations(SimpleNamespace(no_gs=False, gs_top=0, gs_browser=True))
        for lookup in (oa, cr, s2):
            lookup.assert_called_once_with([p["doi"] for p in papers], use_cache=True)
        self.assertEqual(len(collect.call_args.args[0]), 2)

    def new_run(self, args, automatic, direct=(None, "scholar:not_found")):
        """A first citations step with the API sources empty. -> (ranked papers, automatic mock, direct mock)"""
        self.seed_previous()
        os.unlink(os.path.join(f.OUT_DIR, "citations.csv"))
        with patch.object(f, "openalex_works", return_value={}), patch.object(f, "crossref_counts", return_value={}), \
                patch.object(f, "s2_counts", return_value={}), patch.object(f, "gs_lookup", return_value=direct) as http, \
                patch.object(b, "collect", side_effect=AssertionError("manual review started")), \
                patch("builtins.input", side_effect=AssertionError("prompted")), \
                patch.object(b, "collect_automatic", **automatic) as browser:
            return f.step_citations(args), browser, http

    def test_new_run_defaults_to_the_automatic_browser_without_key_or_prompt(self):
        found = {"10.1/example": self.record(321), "10.1/second": self.record(123)}
        result, browser, http = self.new_run(SimpleNamespace(no_gs=False, gs_top=0), {"return_value": found})
        self.assertEqual(len(browser.call_args.args[0]), 2)
        http.assert_not_called()
        self.assertEqual({p["doi"]: (p["gs"], p["gs_source"]) for p in result},
                         {"10.1/example": (321, "scholar:browser"), "10.1/second": (123, "scholar:browser")})

    def test_verification_stop_keeps_partial_counts_and_finishes_the_step(self):
        result, _, http = self.new_run(SimpleNamespace(no_gs=False, gs_top=0),
                                       {"return_value": {"10.1/example": self.record(77)}})
        http.assert_not_called()
        self.assertEqual({p["doi"]: p["gs"] for p in result}, {"10.1/example": 77, "10.1/second": None})
        self.assertTrue(os.path.exists(os.path.join(f.OUT_DIR, "citations.csv")))

    def test_missing_playwright_falls_back_to_direct_requests(self):
        result, _, http = self.new_run(SimpleNamespace(no_gs=False, gs_top=0),
                                       {"side_effect": b.BrowserUnavailable("Playwright is not installed")},
                                       direct=(55, "scholar"))
        self.assertEqual(http.call_count, 2)
        self.assertTrue(all(p["gs"] == 55 and p["gs_source"] == "scholar" for p in result))

    def test_gs_direct_and_serpapi_key_do_not_open_the_browser(self):
        unused = {"side_effect": AssertionError("browser opened")}
        result, _, http = self.new_run(SimpleNamespace(no_gs=False, gs_top=0, gs_direct=True), unused, direct=(9, "scholar"))
        self.assertEqual((http.call_count, [p["gs"] for p in result]), (2, [9, 9]))
        os.environ["SERPAPI_KEY"] = "key"
        result, _, http = self.new_run(SimpleNamespace(no_gs=False, gs_top=0), unused, direct=(8, "serpapi"))
        self.assertEqual((http.call_count, [p["gs"] for p in result]), (2, [8, 8]))

    def test_no_gs_and_offline_never_touch_scholar(self):
        unused = {"side_effect": AssertionError("browser opened")}
        _, _, http = self.new_run(SimpleNamespace(no_gs=True, gs_top=0), unused)
        http.assert_not_called()
        with patch.object(f, "OFFLINE", True):
            _, _, http = self.new_run(SimpleNamespace(no_gs=False, gs_top=0), unused)
        http.assert_not_called()

    def test_refresh_failure_does_not_erase_saved_values(self):
        self.seed_previous(count=7)
        with patch.object(f, "REFRESH", True), patch.object(f, "openalex_works", return_value={}) as oa, \
                patch.object(f, "crossref_counts", return_value={}), patch.object(f, "s2_counts", return_value={}), \
                patch.object(b, "collect_automatic", return_value={}) as browser:
            papers = f.step_citations(SimpleNamespace(no_gs=False, gs_top=0))
        self.assertEqual(len(browser.call_args.args[0]), 2)
        self.assertTrue(browser.call_args.kwargs["refresh"])
        self.assertFalse(oa.call_args.kwargs["use_cache"])
        for paper in papers:
            for source in ("openalex", "s2", "crossref", "gs"):
                self.assertEqual(paper[source], 7)

    def test_source_checkpoint_survives_interruption(self):
        papers = self.seed_previous()
        os.unlink(os.path.join(f.OUT_DIR, "citations.csv"))
        with patch.object(f, "openalex_works", return_value={papers[0]["doi"]: {"cited_by_count": 99}}), \
                patch.object(f, "s2_counts", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                f.step_citations(SimpleNamespace(no_gs=False, gs_top=0))
        saved = f.load_citations()[0]
        self.assertEqual(saved[0]["openalex"], 99)

    def test_missing_browser_dependency_preserves_api_results(self):
        self.seed_previous()
        os.unlink(os.path.join(f.OUT_DIR, "citations.csv"))
        with patch.object(f, "openalex_works", return_value={"10.1/example": {"cited_by_count": 99}}), \
                patch.object(f, "s2_counts", return_value={}), patch.object(f, "crossref_counts", return_value={}), \
                patch.object(b, "collect", side_effect=RuntimeError("Install Playwright")):
            with self.assertRaisesRegex(SystemExit, "Progress saved"):
                f.step_citations(SimpleNamespace(no_gs=False, gs_top=0, gs_browser=True))
        self.assertEqual(f.load_citations()[0][0]["openalex"], 99)
        self.assertTrue(os.path.exists(os.path.join(f.OUT_DIR, "citations.csv")))

    def test_saved_papers_skip_dblp(self):
        self.seed_previous()
        with patch.object(f, "fetch", side_effect=AssertionError("Unexpected DBLP request")):
            self.assertEqual(len(f.step_papers(SimpleNamespace())), 2)

    def test_blocked_proceedings_use_original_without_restoring_citations(self):
        original = os.path.join(self.tmp.name, "manual_original")
        os.makedirs(original)
        with open(os.path.join(original, "dblp_fse2017.html"), "w") as stream:
            stream.write('<h2>Research Papers</h2><li class="entry inproceedings" id="test/paper">'
                         '<span itemprop="author"><a href="https://dblp.org/pid/12/34.html">'
                         '<span itemprop="name">A. Author</span></a></span>'
                         '<span class="title" itemprop="name">Saved paper.</span>'
                         '<a href="https://doi.org/10.1/test">DOI</a></li>')
        with patch.object(f, "HERE", self.tmp.name), patch.object(f, "OFFLINE", True), patch.object(f, "RUN_DIR", None), \
                patch.object(f, "fetch", side_effect=f.FetchError("HTTP 202")) as fetch:
            papers = f.step_papers(SimpleNamespace())
            self.assertEqual(fetch.call_count, 2)
            self.assertEqual([p["doi"] for p in papers], ["10.1/test"])
            self.assertEqual(f.archived_proceedings("db/conf/other/event"), (None, None))

    def test_saved_html_keeps_each_count_with_its_own_title(self):
        path = os.path.join(self.tmp.name, "results.html")
        with open(path, "w") as stream:
            stream.write('''<html><body>
                <div class="gs_r gs_or gs_scl"><div>
                  <h3 class="gs_rt"><a href="https://example.org/paper">Fairness <b>testing</b></a></h3>
                  <div class="gs_a">A. Author &amp; B. Author</div><div class="gs_fl">Related articles</div>
                </div></div>
                <div class="gs_or gs_r"><h3 class="gs_rt">Other paper</h3>
                  <div class="gs_fl"><a href="/scholar?cites=123">Cited by <b>1,234</b></a></div>
                </div></body></html>''')
        results = b.saved_results(path, "Fairness testing")
        self.assertIsNone(results[0]["gs"])
        self.assertEqual(results[0]["authors"], "A. Author & B. Author")
        self.assertEqual(results[1]["gs"], 1234)
        self.assertEqual(results[1]["cited_by_url"], "https://scholar.google.com/scholar?cites=123")

    def test_saved_verification_html_rejected(self):
        path = os.path.join(self.tmp.name, "results.html")
        with open(path, "w") as stream:
            stream.write("<html>Verifying your request</html>")
        with self.assertRaisesRegex(ValueError, "verification page"):
            b.saved_results(path, self.paper["title"])

    def test_normal_browser_saves_typed_count_and_resumes_without_playwright(self):
        with patch.object(b.sys.stdin, "isatty", return_value=True), \
                patch.object(b.webbrowser, "open", return_value=True) as open_browser, \
                patch.object(b, "prompt", return_value="1,234"):
            records = b.collect([self.paper])
            resumed = b.collect([self.paper])
        open_browser.assert_called_once_with(f.gs_search_url(self.paper["title"]), new=2)
        self.assertEqual(records, resumed)
        record = records[b.paper_key(self.paper)]
        self.assertEqual(record["gs"], 1234)
        self.assertEqual(record["collection_method"], "normal-browser:entered")

    def test_normal_browser_does_not_import_stale_html(self):
        os.makedirs(f.MANUAL_DIR)
        with open(os.path.join(f.MANUAL_DIR, "scholar_current.html"), "w") as stream:
            stream.write("old search")
        with patch.object(b.webbrowser, "open", return_value=True), \
                patch.object(b, "prompt", side_effect=["", "q"]), patch.object(b, "saved_results") as parse:
            self.assertEqual(b.collect_normal([self.paper], {}), {})
        parse.assert_not_called()

    def test_normal_browser_imports_new_html_after_review(self):
        def answer(_):
            with open(os.path.join(f.MANUAL_DIR, "scholar_current.html"), "w") as stream:
                stream.write('<div class="gs_r gs_or"><h3 class="gs_rt">Fairness testing</h3>'
                             '<a href="/scholar?cites=1">Cited by 55</a></div>')
            return ""
        # Supply the save action at browser-open time, before the import prompt.
        with patch.object(b.webbrowser, "open", side_effect=lambda *a, **kw: answer(None) or True), \
                patch.object(b, "prompt", side_effect=["", "1"]):
            records = b.collect_normal([self.paper], {})
        self.assertEqual(records[b.paper_key(self.paper)]["gs"], 55)
        self.assertEqual(records[b.paper_key(self.paper)]["collection_method"], "normal-browser:saved-html")


if __name__ == "__main__":
    unittest.main()
