import json
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import fse_tot as f
import scholar_browser as b


class BrowserCountsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for name in ("MANUAL_DIR", "OUT_DIR", "CACHE_DIR"):
            patcher = patch.object(f, name, os.path.join(self.tmp.name, name))
            patcher.start()
            self.addCleanup(patcher.stop)
        self.paper = {"doi": "10.1/example", "title": "Fairness testing", "authors": [{"name": "A. Author"}]}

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
        with open(os.path.join(f.MANUAL_DIR, "gs_citations.csv"), "w") as stream:
            stream.write("doi,gs_citations\n10.1/example,0\n")
        f.save_json("papers.json", papers)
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
        with open(os.path.join(f.OUT_DIR, "citations.json")) as stream:
            self.assertEqual(json.load(stream)["rank_mode"], "gs")

    def seed_previous(self, count=10):
        papers = [dict(self.paper, pages="1-10", dblp_key="a"),
                  dict(self.paper, doi="10.1/second", title="Second paper", pages="11-20", dblp_key="b")]
        f.save_json("papers.json", papers)
        for paper in papers:
            paper.update(openalex=count, s2=count, crossref=count, gs=count, gs_source="scholar")
        f.save_json("citations.json", {"papers": papers})
        return papers

    def test_resume_only_queries_missing_source_and_preserves_zero(self):
        papers = self.seed_previous(count=0)
        papers[1]["s2"] = None
        papers[1]["gs"] = None
        f.save_json("citations.json", {"papers": papers})
        args = SimpleNamespace(no_gs=False, gs_top=0)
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

    def test_complete_resume_needs_no_network_or_browser(self):
        self.seed_previous()
        with patch.object(f, "openalex_works") as oa, patch.object(f, "crossref_counts") as cr, \
                patch.object(f, "s2_counts") as s2, patch.object(b, "collect") as collect:
            f.step_citations(SimpleNamespace(no_gs=False, gs_top=0))
        for lookup in (oa, cr, s2, collect):
            lookup.assert_not_called()

    def test_new_run_queries_all_sources_and_defaults_to_browser(self):
        papers = self.seed_previous()
        os.unlink(os.path.join(f.OUT_DIR, "citations.json"))
        with patch.object(f, "openalex_works", return_value={}) as oa, \
                patch.object(f, "crossref_counts", return_value={}) as cr, \
                patch.object(f, "s2_counts", return_value={}) as s2, \
                patch.object(b, "collect", return_value={}) as collect:
            f.step_citations(SimpleNamespace(no_gs=False, gs_top=0))
        for lookup in (oa, cr, s2):
            lookup.assert_called_once_with([p["doi"] for p in papers], use_cache=True)
        self.assertEqual(len(collect.call_args.args[0]), 2)

    def test_refresh_failure_does_not_erase_saved_values(self):
        self.seed_previous(count=7)
        with patch.object(f, "REFRESH", True), patch.object(f, "openalex_works", return_value={}) as oa, \
                patch.object(f, "crossref_counts", return_value={}), patch.object(f, "s2_counts", return_value={}), \
                patch.object(b, "collect", return_value={}):
            papers = f.step_citations(SimpleNamespace(no_gs=False, gs_top=0))
        self.assertFalse(oa.call_args.kwargs["use_cache"])
        for paper in papers:
            for source in ("openalex", "s2", "crossref", "gs"):
                self.assertEqual(paper[source], 7)

    def test_source_checkpoint_survives_interruption(self):
        papers = self.seed_previous()
        os.unlink(os.path.join(f.OUT_DIR, "citations.json"))
        with patch.object(f, "openalex_works", return_value={papers[0]["doi"]: {"cited_by_count": 99}}), \
                patch.object(f, "s2_counts", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                f.step_citations(SimpleNamespace(no_gs=False, gs_top=0))
        saved = f.load_json("citations.json", "citations")["papers"]
        self.assertEqual(saved[0]["openalex"], 99)

    def test_missing_browser_dependency_preserves_api_results(self):
        self.seed_previous()
        os.unlink(os.path.join(f.OUT_DIR, "citations.json"))
        with patch.object(f, "openalex_works", return_value={"10.1/example": {"cited_by_count": 99}}), \
                patch.object(f, "s2_counts", return_value={}), patch.object(f, "crossref_counts", return_value={}), \
                patch.object(b, "collect", side_effect=RuntimeError("Install Playwright")):
            with self.assertRaisesRegex(SystemExit, "Progress saved"):
                f.step_citations(SimpleNamespace(no_gs=False, gs_top=0))
        self.assertEqual(f.load_json("citations.json", "citations")["papers"][0]["openalex"], 99)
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
        with open(os.path.join(original, "gs_citations.csv"), "w") as stream:
            stream.write("doi,gs_citations\n10.1/test,999\n")
        with patch.object(f, "HERE", self.tmp.name), patch.object(f, "fetch", side_effect=f.FetchError("HTTP 202")) as fetch:
            papers = f.step_papers(SimpleNamespace())
            self.assertEqual(fetch.call_count, 2)
            self.assertEqual([p["doi"] for p in papers], ["10.1/test"])
            self.assertEqual(f.read_manual_gs(), {})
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
