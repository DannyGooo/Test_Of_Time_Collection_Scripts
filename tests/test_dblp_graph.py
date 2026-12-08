import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import dblp_graph as graph
import fse_tot as f


def answer(*rows):
    return json.dumps({"results": {"bindings": [{k: {"value": v} for k, v in row.items()} for row in rows]},
                       "meta": {"result-size-total": len(rows)}})


class GraphTests(unittest.TestCase):
    def test_collects_affiliations_and_coauthors_by_exact_pid(self):
        pid, other = graph.PERSON + "136/7969", graph.PERSON + "00/7428"
        pub = graph.PUBLICATION + "conf/sigsoft/Test"
        rows = answer({"person": pid, "pub": pub, "year": "2022", "author": other, "authorName": "Prasanna Sattigeri"},
                      {"person": pid, "pub": pub, "year": "2022", "author": pid, "authorName": "Sainyam Galhotra"})
        affiliations = answer({"person": pid, "name": "Sainyam Galhotra", "raw": "Cornell University",
                               "primary": graph.SCHEMA + "PrimaryAffiliation"},
                              {"person": pid, "name": "Sainyam Galhotra", "raw": "Previous University"})
        with patch.object(f, "fetch", side_effect=[rows, affiliations]) as fetch:
            person = graph.people(["136/7969"])["136/7969"]
        self.assertTrue(all(call.args == (graph.URL,) for call in fetch.call_args_list))
        self.assertIn(pid, fetch.call_args_list[0].kwargs["data"].decode())
        self.assertEqual(person["source"], graph.URL)
        self.assertEqual(person["affiliations"], ["Cornell University"])
        self.assertEqual(person["past_affiliations"], ["Previous University"])
        self.assertEqual(person["pubs"], [{"key": "conf/sigsoft/Test", "year": 2022,
                                          "authors": [("Prasanna Sattigeri", "00/7428"), ("Sainyam Galhotra", "136/7969")]}])

    def test_search_does_not_guess_between_homonymous_authors(self):
        people = [{"name": "Same Name", "affiliation": "Cornell University"},
                  {"name": "Unknown Match", "affiliation": "Cornell University"}]
        rows = answer({"query": "Same Name", "person": graph.PERSON + "1/1"},
                      {"query": "Same Name", "person": graph.PERSON + "1/2"},
                      {"query": "Unknown Match", "person": graph.PERSON + "2/1"},
                      {"query": "Unknown Match", "person": graph.PERSON + "2/2"})
        affiliations = answer({"person": graph.PERSON + "1/2", "name": "Same Name", "raw": "Cornell University",
                               "primary": graph.SCHEMA + "PrimaryAffiliation"})
        with patch.object(f, "fetch", side_effect=[rows, affiliations]):
            self.assertEqual(graph.find_authors(people), {"Same Name": ("1/2", "affiliation"),
                                                        "Unknown Match": ("", "ambiguous")})

    def test_truncated_results_are_split_and_not_accepted_as_complete(self):
        with patch.object(graph, "query_rows", side_effect=[graph.Truncated(), [{"pid": "1/1"}], [{"pid": "1/2"}]]):
            self.assertEqual(list(graph.batches(["1/1", "1/2"], str, size=10, limit=10, label="test")),
                             [{"pid": "1/1"}, {"pid": "1/2"}])

    def test_xml_challenge_does_not_repeat_for_every_author(self):
        with tempfile.TemporaryDirectory() as temp, patch.multiple(f, CACHE_DIR=temp, _dblp_web_blocked=False, OFFLINE=False), \
                patch.object(graph, "people", return_value={}), patch.object(f, "log"), \
                patch.object(f, "fetch", side_effect=f.FetchError("HTTP 202")) as fetch:
            self.assertEqual(f.dblp_people(["1/1", "1/2", "1/3"]), {})
            fetch.assert_called_once()
            self.assertTrue(f._dblp_web_blocked)


class AwardStageTests(unittest.TestCase):
    def test_candidate_and_committee_stages_use_recovered_histories(self):
        candidate = {"title": "Research Paper", "doi": "10.1/test", "gs": None, "openalex": 10,
                     "authors": [{"name": "Alice Taylor", "pid": "1/1"}]}
        alice = {"source": graph.URL, "affiliations": ["University A"], "past_affiliations": [],
                 "pubs": [{"key": "conf/sigsoft/Test", "year": 2024,
                           "authors": [("Alice Taylor", "1/1"), ("Ben Black", "1/2")]}]}
        charlie = {"source": graph.URL, "pubs": [{"key": "conf/sigsoft/C", "year": 2009,
                                                  "authors": [("Charlie Green", "1/3")]}]}
        pc = [{"name": name, "services": ["fse-2026"], "n_services": 1, "roles": [],
               "affiliation": "University C", "all_affiliations": ["University C"], "country": ""}
              for name in ("Ben Black", "Charlie Green")]
        with tempfile.TemporaryDirectory() as temp, patch.multiple(f, OUT_DIR=temp, HERE=temp), \
                patch.dict(f.CFG, {"rank_by": "max", "top_n": 1, "coauthor_since": 2021,
                                   "min_pc_services": 1, "reserve_size": 0}), \
                patch.object(f, "log"), patch.object(f, "openalex_current_insts", return_value={}), \
                patch.object(f, "dblp_people", side_effect=[{"1/1": alice}, {"1/3": charlie}]), \
                patch.object(f, "dblp_find_authors", return_value={"Charlie Green": ("1/3", "exact")}) as resolve:
            f.save_citations([candidate])
            f.step_candidates(SimpleNamespace())
            f.write_csv("pc_members.csv", pc, f.PC_FIELDS)
            result = f.step_committee(SimpleNamespace(size=1))
            out = f.read_csv("candidate_authors.csv")[0]
            self.assertEqual((out["author"], out["dblp_profile_source"], out["n_coauthors_dblp"]),
                             ("Alice Taylor", graph.URL, "1"))
            assessed = {p["name"]: p["conflicts"] for p in f.read_csv("pc_members_assessed.csv")}
            self.assertIn("co-author of Alice Taylor (last 2024", assessed["Ben Black"])
            self.assertEqual([p["name"] for p in resolve.call_args.args[0]], ["Charlie Green"])
            self.assertEqual([p["name"] for p in result], ["Charlie Green"])


if __name__ == "__main__":
    unittest.main()
