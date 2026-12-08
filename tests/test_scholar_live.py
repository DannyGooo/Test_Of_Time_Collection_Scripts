import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import fse_tot as f
import live_proceedings as proceedings
import scholar_browser
import scholar_live as live


def paper(number):
    return {"title": "Test collection paper %02d" % number, "doi": "10.1145/3106237.%07d" % number,
            "authors": [{"name": "Alice Taylor", "pid": ""}]}


def row(title, count, author="A Taylor"):
    links = {} if count is None else {"cited_by": {"total": count, "link": "https://scholar.google.com/scholar?cites=1"}}
    return {"title": title, "inline_links": links, "publication_info": {"summary": author + " - FSE, 2017"}}


def payload(*results):
    return {"search_metadata": {"status": "Success"}, "organic_results": list(results)}


class LiveScholarTests(unittest.TestCase):
    def test_selects_the_most_cited_matching_version(self):
        item = paper(1)
        title = item["title"]
        result = live.matching_result(payload(row(title, 4000, "F Jones"), row(title, 7), row(title, 53)), item)
        self.assertEqual(result["gs"], 53)

    def test_missing_is_not_zero(self):
        item = paper(1)
        self.assertIsNone(live.matching_result(payload(row(item["title"], None)), item))
        self.assertEqual(live.matching_result(payload(row(item["title"], 0)), item)["gs"], 0)

    def test_uses_uncached_queries_and_retries_an_empty_match(self):
        client, item = live.SerpApi("test-key"), paper(1)
        empty = {"search_metadata": {"status": "Success"}, "error": "No organic results."}
        with patch.object(f, "_urlopen", side_effect=[(200, json.dumps(empty), {}),
                                                     (200, json.dumps(payload(row(item["title"], 72))), {})]) as req:
            record = client.paper(item)
        self.assertEqual(record["gs"], 72)
        self.assertEqual(record["gs_collection_method"], f.LIVE_GS_METHOD)
        self.assertTrue(record["gs_retrieved_at"].endswith("+00:00"))
        params = [parse_qs(urlsplit(call.args[0]).query) for call in req.call_args_list]
        self.assertEqual([p["q"][0] for p in params], ['"' + item["title"] + '"', item["title"]])
        self.assertTrue(all(p["engine"] == ["google_scholar"] and p["no_cache"] == ["true"] for p in params))

    def test_exhausted_credits_stop_without_waiting(self):
        client = live.SerpApi("test-key")
        with patch.object(f, "_urlopen", side_effect=[(429, "{}", {}),
                                                     (200, '{"total_searches_left": 0}', {})]), \
                patch.object(live, "wait_for_quota") as wait:
            with self.assertRaisesRegex(live.SerpApiError, "0 searches left"):
                client.search("example")
        wait.assert_not_called()

    def test_provider_errors_do_not_log_the_key(self):
        secret = "secret-test-key"
        with patch.object(f, "_urlopen", return_value=(401, json.dumps({"error": secret}), {})):
            with self.assertRaises(live.SerpApiError) as error:
                live.SerpApi(secret).check_allowance(72)
        self.assertIn("401", str(error.exception))
        self.assertNotIn(secret, str(error.exception))


class LivePipelineTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        scope = patch.multiple(f, HERE=str(self.root), CACHE_DIR=str(self.root / "cache"),
                               MANUAL_DIR=str(self.root / "manual"), OUT_DIR=str(self.root / "output"),
                               RUN_DIR=None, OFFLINE=False, REFRESH=False,
                               CFG=dict(f.CFG, top_n=1, rank_by="openalex"))
        scope.start()
        self.addCleanup(scope.stop)
        secrets = patch.dict(os.environ, {"SERPAPI_KEY": "mock-key"})
        secrets.start()
        self.addCleanup(secrets.stop)

    def test_missing_key_fails_before_creating_a_run(self):
        with patch.dict(os.environ, {"SERPAPI_KEY": ""}), \
                patch.object(sys, "argv", ["fse_tot.py", "all", "--fresh", "--gs-live"]), \
                patch("sys.stderr") as stderr:
            with self.assertRaises(SystemExit) as error:
                f.main()
        self.assertEqual(error.exception.code, 2)
        self.assertFalse((self.root / "runs").exists())
        self.assertIn("requires google_scholar.serpapi_key", "".join(call.args[0] for call in stderr.write.call_args_list))

    def test_removed_auto_ranking_fails_before_creating_a_run(self):
        with patch.dict(f.CFG, {"rank_by": "auto"}), patch.object(sys, "argv", ["fse_tot.py", "all"]), \
                patch.object(f, "step_papers", side_effect=AssertionError("collection started")):
            with self.assertRaisesRegex(SystemExit, 'config.json: rank_by .+"auto" was removed'):
                f.main()
        self.assertFalse((self.root / "runs").exists())

    def test_fresh_all_collects_all_72_and_ranks_by_scholar_after_hourly_wait(self):
        items = [paper(i) for i in range(1, 73)]
        (self.root / "config.json").write_text(json.dumps({"top_n": 1, "rank_by": "openalex",
                                                          "google_scholar": {"provider": "serpapi",
                                                                             "serpapi_key": "config-test-key"}}),
                                               encoding="utf-8")
        requested = []
        attempts = []

        def bibliography(url, **kwargs):
            if url.startswith(("https://dblp.org/", proceedings.SPARQL)):
                raise f.FetchError("HTTP 202")
            self.assertFalse(kwargs.get("use_cache", True))
            if url == proceedings.PROGRAM_URL:
                return "<h2>Research Papers</h2>" + "".join(
                    '<p><a href="https://doi.org/%s">Publisher\'s Version</a></p>' % p["doi"] for p in items)
            if url == proceedings.CROSSREF:
                return json.dumps({"message": {"items": [
                    {"DOI": p["doi"], "title": [p["title"]], "author": [{"given": "Alice", "family": "Taylor"}],
                     "page": "%d-%d" % (i, i + 2)} for i, p in enumerate(items, 1)]}})
            raise AssertionError("unexpected bibliography request " + url)

        def transport(url, headers, data):
            parsed = urlsplit(url)
            params = parse_qs(parsed.query)
            self.assertEqual(params["api_key"], ["config-test-key"])
            if parsed.path == "/account.json":
                return 200, '{"total_searches_left": 250, "account_rate_limit_per_hour": 50}', {}
            self.assertEqual(params["no_cache"], ["true"])
            title = params["q"][0].strip('"')
            attempts.append(title)
            if len(attempts) == 51:
                return 429, "{}", {"Retry-After": "12"}
            requested.append(title)
            return 200, json.dumps(payload(row(title, int(title[-2:])))), {}

        with patch.object(sys, "argv", ["fse_tot.py", "all"]), patch.object(f, "CFG", f.load_config()), \
                patch.object(f, "fetch", side_effect=bibliography), \
                patch.object(f, "openalex_works", return_value={p["doi"]: {"cited_by_count": 999 if i == 0 else 1}
                                                                for i, p in enumerate(items)}), \
                patch.object(f, "s2_counts", return_value={}), patch.object(f, "crossref_counts", return_value={}), \
                patch.object(f, "openalex_current_insts", return_value={}), \
                patch.object(f, "step_pc") as pc, patch.object(f, "step_committee") as committee, \
                patch.object(f, "_urlopen", side_effect=transport), patch.object(f, "log"), \
                patch.object(scholar_browser, "collect_automatic", side_effect=AssertionError("browser was used")), \
                patch.object(live, "wait_for_quota") as wait:
            f.main()
        wait.assert_called_once_with(12)
        self.assertEqual(len(requested), 72)
        self.assertEqual(set(requested), {p["title"] for p in items})
        result, was_live = f.load_citations()
        self.assertTrue(was_live)
        self.assertTrue(all(p["proceedings_source"] == proceedings.PROGRAM_URL for p in result))
        self.assertEqual((result[0]["gs"], result[0]["rank"]), (72, 1))      # Scholar, not the configured OpenAlex
        self.assertTrue(all(p["gs_collection_method"] == f.LIVE_GS_METHOD for p in result))
        candidates = f.load_candidates()
        self.assertEqual([(p["gs"], p["rank"], p["main_list"]) for p in candidates if p["main_list"]],
                         [(72, 1, "yes")])
        pc.assert_called_once()
        committee.assert_called_once()

    def test_incomplete_counts_checkpoint_and_stop_then_resume_only_missing(self):
        items = [paper(1), paper(2)]
        with patch.object(sys, "argv", ["fse_tot.py", "all", "--fresh", "--gs-live"]), \
                patch.object(f, "step_papers", side_effect=lambda args: f.save_papers(items)), \
                patch.object(f, "openalex_works", return_value={}), patch.object(f, "s2_counts", return_value={}), \
                patch.object(f, "crossref_counts", return_value={}), patch.object(f, "step_candidates") as candidates, \
                patch.object(live.SerpApi, "check_allowance"), patch.object(f, "log"), \
                patch.object(live.SerpApi, "search", side_effect=[payload(row(items[0]["title"], 5)), payload(), payload()]):
            with self.assertRaisesRegex(SystemExit, "incomplete \\(1 of 2\\).+--gs-live"):
                f.main()
        candidates.assert_not_called()
        result = f.read_csv("citations.csv")
        self.assertEqual([p["gs"] for p in result], [5, None])
        self.assertTrue(all(p["rank"] is None for p in result))
        with self.assertRaisesRegex(SystemExit, "Complete the --gs-live collection"):
            f.step_candidates(None)

        with patch.object(sys, "argv", ["fse_tot.py", "citations", "--resume-run", f.RUN_DIR, "--gs-live"]), \
                patch.object(f, "openalex_works", return_value={}), patch.object(f, "s2_counts", return_value={}), \
                patch.object(f, "crossref_counts", return_value={}), patch.object(f, "log"), \
                patch.object(live.SerpApi, "check_allowance") as allowance, \
                patch.object(live.SerpApi, "search", return_value=payload(row(items[1]["title"], 6))) as search:
            f.main()
        allowance.assert_called_once_with(1)
        search.assert_called_once_with('"' + items[1]["title"] + '"')
        self.assertEqual([p["gs"] for p in f.read_csv("citations.csv")], [6, 5])


if __name__ == "__main__":
    unittest.main()
