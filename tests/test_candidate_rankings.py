import copy
import csv
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import fse_tot as f


def paper(title, **counts):
    return dict(title=title, doi="10.1/" + title,
                authors=[{"name": "Author " + title, "pid": "1/" + title}], **counts)


def titles(papers):
    return [p["title"] for p in papers]


class CandidateRankingTests(unittest.TestCase):
    def setUp(self):
        self.papers = [paper("A", gs=100, openalex=1), paper("B", gs=1, openalex=100),
                       paper("C", gs=90, openalex=2), paper("D", gs=2, openalex=90),
                       paper("E", gs=0, openalex=0)]

    def test_different_sources_preserve_primary_ranks_and_include_backups(self):
        original = copy.deepcopy(self.papers)
        result = f.select_candidate_papers(self.papers, 1, 1, rank_by="gs")
        self.assertEqual(self.papers, original)
        self.assertEqual(titles(result["top"]), ["A"])
        self.assertEqual(titles(result["shortlist"]), ["A", "B"])
        self.assertEqual(titles(result["backup"]), ["C", "D"])
        self.assertEqual(titles(result["rankings"]["openalex"]["top"]), ["B"])
        b = result["rankings"]["openalex"]["top"][0]
        self.assertEqual((b["rank"], b["rank_gs"], b["rank_openalex"]), (4, 4, 1))
        self.assertEqual(result["rankings"]["s2"]["available_count"], 0)

    def test_shortlist_in_one_source_overrides_backup_in_another(self):
        result = f.select_candidate_papers(self.papers[:2], 1, 1, rank_by="gs")
        self.assertEqual(len(result["pool"]), 2)
        self.assertEqual(result["backup"], [])
        a = result["pool"][0]
        self.assertEqual(a["status"], "SHORTLIST")
        self.assertEqual(a["shortlist_sources"], ["gs"])
        self.assertEqual(a["backup_sources"], ["openalex"])
        self.assertEqual(titles(result["rankings"]["openalex"]["backup"]), ["A"])

    def test_missing_counts_are_unranked_but_zero_is_ranked(self):
        papers = [paper("missing"), paper("zero", gs=0), paper("invalid", gs=-1),
                  paper("boolean", gs=True)]
        result = f.select_candidate_papers(papers, 20, 10, rank_by="gs")
        self.assertEqual(titles(result["top"]), ["zero"])
        self.assertEqual(titles(result["pool"]), ["zero"])
        self.assertEqual(result["pool"][0]["rank_gs"], 1)
        self.assertIsNone(result["pool"][0]["rank_s2"])

    def test_zero_backups_keeps_all_source_shortlists_and_max_fallback(self):
        result = f.select_candidate_papers(self.papers, 1, 0, rank_by="max")
        self.assertEqual(set(titles(result["pool"])), {"A", "B"})
        self.assertEqual(result["backup"], [])
        self.assertIn("max", result["top"][0]["shortlist_sources"])

    def test_cutoff_ties_use_existing_tiebreak_without_expanding_lists(self):
        papers = [paper("A", gs=10, openalex=5), paper("B", gs=10, openalex=8),
                  paper("C", gs=10, openalex=8)]
        result = f.select_candidate_papers(papers, 1, 1, rank_by="gs")
        self.assertEqual(titles(result["rankings"]["gs"]["top"]), ["B"])
        self.assertEqual(titles(result["rankings"]["gs"]["backup"]), ["C"])

    def test_invalid_sizes_fail_clearly(self):
        for top_n, backup_n in ((0, 10), (-1, 1), (1, -1), (True, 1), (1, 1.5)):
            with self.subTest(top_n=top_n, backup_n=backup_n), self.assertRaises(ValueError):
                f.select_candidate_papers([], top_n, backup_n, rank_by="gs")

    def pipeline(self, temp, **config):
        return [patch.object(f, "OUT_DIR", temp), patch.object(f, "log"),
                patch.dict(f.CFG, {"top_n": 1, "paper_reserve_size": 1, "rank_by": "gs", **config}),
                patch.object(f, "openalex_current_insts", return_value={}),
                patch.object(f, "dblp_people", return_value={}),
                patch.object(f, "dblp_find_authors", side_effect=lambda people: {p["name"]: ("", "") for p in people})]

    def run_in(self, temp, **config):
        for patcher in self.pipeline(temp, **config):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_candidates_csv_is_the_only_output_and_needs_no_network(self):
        with tempfile.TemporaryDirectory() as temp:
            self.run_in(temp)
            f.save_citations(self.papers)
            with patch.object(f, "fetch", side_effect=AssertionError("network")), \
                    patch.object(f, "dblp_people", side_effect=AssertionError("authors looked up")):
                self.assertEqual(titles(f.step_candidates(None)), ["A"])
            self.assertEqual(sorted(p.name for p in Path(temp).iterdir()), ["candidates.csv", "citations.csv"])
            self.assertEqual([(r["title"], r["status"], r["main_list"], r["rank"], r["rank_gs"], r["rank_openalex"],
                               r["shortlist_sources"], r["backup_sources"]) for r in f.read_csv("candidates.csv")],
                             [("A", "SHORTLIST", "yes", 1, 1, 4, ["gs"], []),
                              ("B", "SHORTLIST", "", 4, 4, 1, ["openalex"], []),
                              ("C", "BACKUP", "", 2, 2, 3, [], ["gs"]),
                              ("D", "BACKUP", "", 3, 3, 2, [], ["openalex"])])

    def test_committee_derives_authors_from_the_rows_left_in_candidates_csv(self):
        pc = [{"name": "Author C", "services": ["fse-2026"], "n_services": 5, "roles": [],
               "affiliation": "Example University", "all_affiliations": ["Example University"], "country": ""},
              {"name": "Removed Member", "services": ["fse-2026"], "n_services": 5, "roles": [],
               "affiliation": "Other University", "all_affiliations": ["Other University"], "country": ""}]
        with tempfile.TemporaryDirectory() as temp:
            self.run_in(temp)
            f.save_citations(self.papers)
            f.step_candidates(None)
            f.write_csv("pc_members.csv", pc, f.PC_FIELDS)
            self.assertEqual(f.step_committee(SimpleNamespace(size=1)), [])
            self.assertEqual([r["author"] for r in f.read_csv("candidate_authors.csv")],
                             ["Author A", "Author C", "Author D", "Author B"])
            assessed = {r["name"]: r["conflicts"] for r in f.read_csv("pc_members_assessed.csv")}
            self.assertIn("author of a candidate paper", assessed["Author C"])
            report = Path(temp, "report.md").read_text()
            self.assertIn("## Top 1 FSE 2017 research papers (ranked by: gs)", report)
            self.assertIn("all 4 papers", report)
            self.assertIn("| 2 | BACKUP | C | 90 |", report)

            # Delete paper C from candidates.csv and a member from pc_members.csv, as you would by hand.
            f.write_csv("candidates.csv", [r for r in f.read_csv("candidates.csv") if r["title"] != "C"],
                        f.CANDIDATE_FIELDS)
            f.write_csv("pc_members.csv", [r for r in f.read_csv("pc_members.csv") if r["name"] == "Author C"],
                        f.PC_FIELDS)
            f.step_committee(SimpleNamespace(size=1))
            self.assertEqual([r["author"] for r in f.read_csv("candidate_authors.csv")],
                             ["Author A", "Author D", "Author B"])
            assessed = {r["name"]: r["conflicts"] for r in f.read_csv("pc_members_assessed.csv")}
            self.assertEqual(assessed, {"Author C": ""})
            self.assertIn("all 3 papers", Path(temp, "report.md").read_text())

    def test_a_count_typed_into_citations_csv_is_used_and_marked(self):
        with tempfile.TemporaryDirectory() as temp:
            self.run_in(temp)
            f.save_citations([dict(p, s2=p["gs"], crossref=p["gs"]) for p in self.papers])
            rows = f.read_csv("citations.csv")
            edits = {"gs": 500, "openalex": 501, "s2": 502, "crossref": 503}
            target = next(r for r in rows if r["title"] == "E")
            target.update(edits)
            next(r for r in rows if r["title"] == "A")["gs"] = None            # a blank cell changes nothing
            f.write_csv("citations.csv", rows, f.CIT_FIELDS)
            self.assertEqual(titles(f.step_candidates(None)), ["E"])
            saved = {r["title"]: r for r in f.read_csv("citations.csv")}
            self.assertEqual({s: saved["E"][s] for s in edits}, edits)
            self.assertEqual(saved["E"]["manual_sources"], list(edits))
            self.assertEqual([saved["E"]["collected_" + s] for s in edits], [0, 0, 0, 0])
            self.assertEqual((saved["E"]["rank"], saved["E"]["gs_source"]), (1, "manual"))
            self.assertEqual((saved["A"]["gs"], saved["A"]["manual_sources"], saved["A"]["rank"]), (100, [], 2))

    def test_csv_round_trip_keeps_zero_blank_ids_and_institutions(self):
        papers = [{"title": "T; one", "doi": "10.1/x", "year": "2017", "gs": 0, "openalex": None, "n_pages": 11,
                   "authors": [{"name": "Ann Lee", "dblp_name": "Ann Lee 0001", "pid": "1/2"},
                               {"name": "Bo Chen", "dblp_name": "", "pid": ""}],
                   "openalex_authorships": [{"name": "Ann Lee", "id": "https://openalex.org/A1",
                                             "institutions": ["Univ A", "Lab B"]},
                                            {"name": "Bo Chen", "id": "", "institutions": []}]}]
        with tempfile.TemporaryDirectory() as temp, patch.object(f, "OUT_DIR", temp), patch.object(f, "log"):
            f.save_citations(papers)
            loaded = f.load_citations()[0][0]
            self.assertEqual({k: loaded[k] for k in ("title", "doi", "year", "gs", "openalex", "n_pages", "authors",
                                                     "openalex_authorships", "manual_sources")},
                             dict(papers[0], manual_sources=[]))
            Path(temp, "edited.csv").write_text("gs,openalex,s2\n\"1,234\",543.0,n/a\n", encoding="utf-8")
            self.assertEqual(f.read_csv("edited.csv"), [{"gs": 1234, "openalex": 543, "s2": None}])

    def test_auto_and_unknown_rank_by_are_rejected_with_the_valid_values(self):
        for value in ("auto", "scholar", None):
            with self.subTest(value=value), patch.dict(f.CFG, {"rank_by": value}):
                with self.assertRaisesRegex(ValueError, 'rank_by in config.json must be "gs"'):
                    f.select_candidate_papers(self.papers, 1, 1)
                with self.assertRaisesRegex(SystemExit, "config.json: rank_by"):
                    f.check_config()
        with self.assertRaisesRegex(ValueError, '"auto" was removed'):
            f.select_candidate_papers(self.papers, 1, 1, rank_by="auto")
        self.assertEqual(f.DEFAULT_CONFIG["rank_by"], "gs")

    def test_gaps_in_the_ranking_source_are_noted_and_left_out_of_the_main_list(self):
        papers = [paper("A", gs=5, openalex=1), paper("B", openalex=100), paper("C", openalex=90)]
        result = f.select_candidate_papers(papers, 2, 0, rank_by="gs")
        self.assertEqual(titles(result["top"]), ["A"])
        self.assertEqual(set(titles(result["pool"])), {"A", "B", "C"})
        self.assertEqual(result["note"], "Ranking uses Google Scholar. 2 of 3 papers have no count for this "
                         "ranking; they are ranked below papers with counts and are left out of the primary top list.")
        self.assertEqual(f.select_candidate_papers(self.papers, 1, 1, rank_by="gs")["note"], "")

    def test_empty_input_and_unavailable_sources_produce_headers_without_crashing(self):
        with tempfile.TemporaryDirectory() as temp:
            self.run_in(temp)
            for papers in ([], [paper("unknown")]):
                f.save_citations(papers)
                self.assertEqual(f.step_candidates(None), [])
                self.assertEqual(f.read_csv("candidates.csv"), [])
                self.assertIn("rank,status,main_list,title", Path(temp, "candidates.csv").read_text())
            f.write_csv("pc_members.csv", [], f.PC_FIELDS)
            with self.assertRaisesRegex(SystemExit, "No candidate authors"):
                f.step_committee(SimpleNamespace(size=1))


if __name__ == "__main__":
    unittest.main()
