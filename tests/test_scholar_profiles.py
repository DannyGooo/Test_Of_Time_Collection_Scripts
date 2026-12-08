import csv
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import fse_tot as f
import scholar_browser as browser
import scholar_profiles as sp


ALICE = "aliceAAABBB1"
BOB = "bobABBBcccD2"
CAROL = "carolAAABBB3"
DIRECTORY = "name,scholarid\nAlice Taylor,%s\nBob Lewis,%s\nCarol Smith,%s\n" % (ALICE, BOB, CAROL)
ROBOTS = """User-agent: *
Disallow: /scholar
Disallow: /citations?
Allow: /citations?user=
Disallow: /citations?*cstart=
"""


def paper(number, *names):
    return {"title": "Research paper %d" % number, "doi": "10.1/%d" % number, "year": "2017",
            "authors": [{"name": name, "pid": ""} for name in names]}


def page(owner, *entries):
    return '<div id="gsc_prf_in">%s</div><table>%s</table>' % (owner, "".join(entries))


def entry(item, byline, count, *, year="2017", css="gsc_a_ac", cites="123"):
    return ('<tr class="gsc_a_tr"><td class="gsc_a_t"><a class="gsc_a_at" href="/citations?view_op=view_citation">%s</a>'
            '<div class="gs_gray">%s</div><div class="gs_gray">FSE</div></td>'
            '<td class="gsc_a_c"><a class="%s" href="/scholar?cites=%s">%s</a></td>'
            '<td class="gsc_a_y"><span>%s</span></td></tr>') % (item["title"], byline, css, cites, count, year)


class ProfileTests(unittest.TestCase):
    def test_robots_enforce_first_page_rules(self):
        path = "/citations?user=" + ALICE
        expanded = sp.profile_url(ALICE, page_size=100)[len(sp.SCHOLAR):]
        self.assertEqual(expanded, path + "&pagesize=100")
        self.assertTrue(sp.allowed_by_robots(ROBOTS, path))
        self.assertTrue(sp.allowed_by_robots(ROBOTS, expanded))
        self.assertFalse(sp.allowed_by_robots(ROBOTS, path + "&cstart=20"))
        self.assertFalse(sp.allowed_by_robots(ROBOTS, expanded + "&cstart=0"))
        by_title = sp.profile_url(ALICE, page_size=100, sort="title")[len(sp.SCHOLAR):]
        self.assertEqual(by_title, expanded + "&view_op=list_works&sortby=title")
        self.assertTrue(sp.allowed_by_robots(ROBOTS, by_title))
        self.assertFalse(sp.allowed_by_robots(ROBOTS, by_title + "&cstart=100"))
        self.assertFalse(sp.allowed_by_robots(ROBOTS, "/scholar?cites=123"))
        self.assertFalse(sp.allowed_by_robots(ROBOTS + "\nDisallow: " + path + "\n", path))
        self.assertFalse(sp.allowed_by_robots(ROBOTS + "\nUser-agent: fse-tot-award-script\nDisallow: /\n", path))
        self.assertIsNone(sp.NoRedirect().redirect_request(None, None, 302, "", {}, sp.SCHOLAR + "/sorry"))

    def test_directory_does_not_guess_namesakes(self):
        idx = sp.directory(DIRECTORY + "Alice Taylor,%s\nAlice Taylor 0001,%s\n" % (BOB, ALICE))
        item = paper(1, "Alice Taylor")
        self.assertEqual(sp.candidates(item, idx), ([], True))
        item["authors"][0]["dblp_name"] = "Alice Taylor 0001"
        self.assertEqual(sp.candidates(item, idx), ([ALICE], False))

    def test_supplement_matches_a_dblp_pid_outside_csrankings(self):
        item = paper(1, "Alice Example")
        item["authors"][0]["pid"] = "1/123"
        with tempfile.TemporaryDirectory() as temp, patch.object(f, "HERE", temp):
            Path(temp, sp.SUPPLEMENT).write_text(json.dumps({"1/123": {"scholar_id": ALICE,
                                                                      "source_url": "https://example.edu/alice"}}),
                                                encoding="utf-8")
            supplement = sp.supplemental_ids()
        self.assertEqual(sp.candidates(item, sp.directory(DIRECTORY), supplement), ([ALICE], False))
        item["authors"][0]["pid"] = "1/124"
        self.assertEqual(sp.candidates(item, sp.directory(DIRECTORY), supplement), ([], False))

    def test_dblp_profile_ids_are_keyed_by_pid_and_tried_before_the_directory(self):
        item = paper(1, "Alice Taylor", "Dan Brown")
        item["authors"][0]["pid"], item["authors"][1]["pid"] = "1/123", "2/456"
        rows = [{"person": "https://dblp.org/pid/1/123", "value": BOB}, {"person": "https://dblp.org/pid/1/123", "value": BOB},
                {"person": "https://dblp.org/pid/2/456", "value": CAROL},
                {"person": "https://dblp.org/pid/2/456", "value": "not-a-profile-id"},
                {"person": "https://example.org/pid/9/9", "value": ALICE}]
        with patch.object(sp.dblp_graph, "query_rows", return_value=rows) as query, patch.object(f, "log"):
            linked = sp.dblp_ids([item, paper(2, "No Pid")])
        query.assert_called_once()
        self.assertIn("<https://dblp.org/pid/1/123> <https://dblp.org/pid/2/456>", query.call_args.args[0])
        self.assertEqual(linked, {"1/123": [BOB], "2/456": [CAROL]})
        self.assertEqual(sp.candidates(item, sp.directory(DIRECTORY), {}, linked), ([BOB, ALICE, CAROL], False))
        self.assertEqual(sp.candidates(item, sp.directory(DIRECTORY), {"1/123": CAROL}, linked), ([CAROL], False))

    def test_decodes_latin1_author_bylines_and_discards_lossy_older_cache(self):
        item = paper(1, "Alice Böhme")
        raw = page("Alice Böhme", entry(item, "A Böhme", "17")).encode("latin-1")
        html = sp.decode_response(raw, "ISO-8859-1")
        good = sp.parse_profile(html, ALICE, "today", page_size=100)
        record = sp.result(item, [ALICE], False, {ALICE: good}, {}, page_size=100)
        self.assertEqual(record["gs"], 17)
        self.assertEqual(record["gs_matched_authors"], "A Böhme")
        self.assertEqual(sp.decode_response(raw), html)
        old = sp.parse_profile(raw.decode("utf-8", errors="replace"), ALICE, "earlier", page_size=100)
        old.pop("charset_checked")
        with tempfile.TemporaryDirectory() as temp, patch.object(f, "CACHE_DIR", temp):
            sp.save_profile(ALICE, old, page_size=100)
            self.assertIsNone(sp.saved_profile(ALICE, page_size=100))
            sp.save_profile(ALICE, good, page_size=100)
            self.assertEqual(sp.saved_profile(ALICE, page_size=100)["rows"][0]["byline"], "A Böhme")

    def test_links_and_byline_are_saved_from_an_exact_match(self):
        item = paper(1, "Alice Taylor", "Bob Lewis")
        fetched = sp.parse_profile(page("Alice Taylor", entry(item, "A Taylor, B Lewis", "1,211")), ALICE, "today")
        record = sp.result(item, [ALICE], False, {ALICE: fetched}, {})
        self.assertEqual((record["gs"], record["gs_profile_status"]), (1211, "matched"))
        self.assertEqual(record["gs_profile_url"], sp.profile_url(ALICE))
        self.assertEqual(record["gs_matched_authors"], "A Taylor, B Lewis")
        self.assertEqual(record["gs_cited_by_url"], sp.SCHOLAR + "/scholar?cites=123")
        self.assertEqual(record["gs_retrieved_at"], "today")

    def test_wrong_year_and_reversed_bylines_remain_blank(self):
        item = paper(1, "Alice Taylor", "Bob Lewis")
        for byline, year in (("A Taylor, B Lewis", "2016"), ("B Lewis, A Taylor", "2017")):
            fetched = sp.parse_profile(page("Alice Taylor", entry(item, byline, "6", year=year)), ALICE, "today")
            record = sp.result(item, [ALICE], False, {ALICE: fetched}, {})
            self.assertIsNone(record["gs"])
            self.assertEqual(record["gs_profile_status"], "unverified_match")

    def test_shortened_author_list_counts_only_if_every_author_shown_agrees(self):
        item = paper(1, "Alice Taylor", "Bob Lewis", "Carol Smith")
        for byline, expected in (("A Taylor, B Lewis, ...", 6), ("A Taylor, …", 6),
                                 ("A Taylor, C Smith, ...", None),            # not the paper's second author
                                 ("B Lewis, A Taylor, ...", None),            # wrong order
                                 ("A Taylor, B Lewis, C Smith, ...", None),   # more authors than the paper has
                                 ("A Taylor, B Lew...", None),                # a name cut short cannot be compared
                                 ("...", None)):
            with self.subTest(byline):
                fetched = sp.parse_profile(page("Alice Taylor", entry(item, byline, "6")), ALICE, "today")
                record = sp.result(item, [ALICE], False, {ALICE: fetched}, {})
                self.assertEqual(record["gs"], expected)
                self.assertEqual(record["gs_profile_status"], "matched" if expected else "unverified_match")
                if expected:
                    self.assertEqual(record["gs_matched_authors"], byline)

    def test_unverified_counts_stay_blank_and_explicit_zero_is_kept(self):
        item = paper(1, "Alice Taylor")
        for raw, css, expected in (("", "gsc_a_ac", None), ("7*", "gsc_a_ac", None),
                                   ("7", "gsc_a_ac gsc_a_acm", None), ("0", "gsc_a_ac", 0)):
            fetched = sp.parse_profile(page("Alice Taylor", entry(item, "A Taylor", raw, css=css)), ALICE, "today")
            record = sp.result(item, [ALICE], False, {ALICE: fetched}, {})
            self.assertEqual(record["gs"], expected)

    def test_a_later_reading_of_the_same_record_replaces_an_earlier_one(self):
        item = paper(1, "Alice Taylor", "Bob Lewis")
        pages = {pid: sp.parse_profile(page(name, entry(item, "A Taylor, B Lewis", count)), pid, read)
                 for pid, name, count, read in ((ALICE, "Alice Taylor", 14, "2026-12-09T01:00:00+00:00"),
                                                (BOB, "Bob Lewis", 11, "2026-12-08T03:00:00+00:00"))}
        record = sp.result(item, [ALICE, BOB], False, pages, {})
        self.assertEqual((record["gs"], record["gs_profile_status"]), (14, "matched"))   # the count grew in between
        self.assertEqual(record["gs_retrieved_at"], "2026-12-09T01:00:00+00:00")
        self.assertEqual([e["count"] for e in record["gs_profile_evidence"]], [14, 11])

    def test_disagreement_uses_entries_with_only_the_shared_main_record(self):
        item = paper(1, "Alice Taylor", "Bob Lewis", "Carol Smith")
        byline = "A Taylor, B Lewis, C Smith"
        pages = {pid: sp.parse_profile(page(name, entry(item, byline, count, cites=cites)), pid, "today")
                 for pid, name, count, cites in ((ALICE, "Alice Taylor", 356, "123,456,789"),
                                                 (BOB, "Bob Lewis", 354, "123"), (CAROL, "Carol Smith", 354, "123"))}
        record = sp.result(item, [ALICE, BOB, CAROL], False, pages, {})
        self.assertEqual((record["gs"], record["gs_profile_status"]), (354, "matched_main_record"))
        self.assertEqual(record["gs_profile_url"], sp.profile_url(BOB))
        self.assertEqual(record["gs_cited_by_url"], sp.SCHOLAR + "/scholar?cites=123")
        self.assertEqual([e["count"] for e in record["gs_profile_evidence"]], [356, 354, 354])

    def test_disagreement_never_leaves_a_counted_paper_blank(self):
        item = paper(1, "Alice Taylor", "Bob Lewis", "Carol Smith")
        byline = "A Taylor, B Lewis, C Smith"
        main, merged = "matched_main_record", "matched_merged_record"
        for label, entries, expected in (
                ("versions listed apart: the most cited is the main record", ((340, "123"), (7, "456"), (347, "123,456")), (340, main)),
                ("separate records only", ((300, "123"), (5, "456")), (300, main)),
                ("main record read twice", ((20, "123,456"), (11, "123"), (14, "123")), (14, main)),
                ("a single record no merged entry includes is not the main one", ((347, "123,456"), (3, "789")), (347, merged)),
                ("no entry counts the main record alone", ((25, "123,789"), (20, "123,456"), (21, "123,456,789")), (20, merged)),
                ("unreadable record list", ((20, "123,456"), (11, "abc")), (20, merged)),
                ("same count, so report the unmerged entry", ((91, "123,456"), (91, "456")), (91, "matched"))):
            with self.subTest(label):
                pages = {pid: sp.parse_profile(page("Owner", entry(item, byline, count, cites=cites)), pid, "today")
                         for pid, (count, cites) in zip((ALICE, BOB, CAROL), entries)}
                record = sp.result(item, [ALICE, BOB, CAROL], False, pages, {})
                self.assertEqual((record["gs"], record["gs_profile_status"]), expected)
                self.assertEqual([e["count"] for e in record["gs_profile_evidence"]], [count for count, _ in entries])
        self.assertEqual(sp.cited_records(record["gs_cited_by_url"]), {"456"})

    def _collect(self, papers, responses, saved=()):
        with tempfile.TemporaryDirectory() as temp, patch.object(f, "CACHE_DIR", temp), \
                patch.object(f, "fetch", return_value=DIRECTORY), patch.object(f, "log"), \
                patch.object(sp.time, "sleep"), \
                patch.object(sp, "download", side_effect=lambda url: responses[url]) as get:
            for profile_id, html in saved:
                sp.save_profile(profile_id, sp.parse_profile(html, profile_id, "2026-12-01T00:00:00+00:00"))
            records = sp.collect(papers)
        return [call.args[0] for call in get.call_args_list], records

    def test_reads_only_the_pages_a_paper_still_needs(self):
        first, second = paper(1, "Alice Taylor", "Bob Lewis"), paper(2, "Bob Lewis", "Carol Smith")
        alice, bob = sp.profile_url(ALICE), sp.profile_url(BOB)
        requests, records = self._collect([first, second], {
            sp.ROBOTS_URL: (200, ROBOTS),
            alice: (200, page("Alice Taylor", entry(first, "A Taylor, B Lewis", "9"))),
            bob: (200, page("Bob Lewis", entry(first, "A Taylor, B Lewis", "9"), entry(second, "B Lewis, C Smith", "4")))})
        self.assertEqual(requests, [sp.ROBOTS_URL, alice, bob])   # Carol's page could add nothing
        self.assertEqual([record["gs"] for record in records], [9, 4])

    def test_a_merged_entry_sends_the_reader_on_to_the_main_record(self):
        item = paper(1, "Alice Taylor", "Bob Lewis", "Carol Smith")
        byline = "A Taylor, B Lewis, C Smith"
        alice, bob, carol = (sp.profile_url(pid) for pid in (ALICE, BOB, CAROL))
        requests, records = self._collect([item], {
            sp.ROBOTS_URL: (200, ROBOTS),
            alice: (200, page("Alice Taylor", entry(item, byline, "356", cites="123,456"))),
            bob: (200, page("Bob Lewis", entry(item, byline, "354"))),
            carol: (200, page("Carol Smith", entry(item, byline, "354")))})
        self.assertEqual(requests, [sp.ROBOTS_URL, alice, bob])
        self.assertEqual((records[0]["gs"], records[0]["gs_profile_status"]), (354, "matched_main_record"))

    def test_reading_another_page_never_takes_a_count_away(self):
        item = paper(1, "Alice Taylor", "Bob Lewis")
        byline, bob = "A Taylor, B Lewis", sp.profile_url(BOB)
        saved = [(ALICE, page("Alice Taylor", entry(item, byline, "347", cites="123,456")))]
        for label, found, expected in (("the same records, read later", ("348", "123,456"), (348, "matched")),
                                       ("an unrelated small record", ("3", "789"), (347, "matched_merged_record")),
                                       ("the main record alone", ("340", "123"), (340, "matched_main_record"))):
            with self.subTest(label):
                requests, records = self._collect(
                    [item], {sp.ROBOTS_URL: (200, ROBOTS), bob: (200, page("Bob Lewis", entry(item, byline, found[0], cites=found[1])))},
                    saved=saved)
                self.assertEqual(requests, [sp.ROBOTS_URL, bob])
                self.assertEqual((records[0]["gs"], records[0]["gs_profile_status"]), expected)

    def test_pages_for_papers_without_any_count_are_read_first(self):
        merged, missing = paper(1, "Alice Taylor", "Bob Lewis"), paper(2, "Carol Smith")
        bob, carol = sp.profile_url(BOB), sp.profile_url(CAROL)
        requests, records = self._collect(
            [merged, missing],
            {sp.ROBOTS_URL: (200, ROBOTS), carol: (200, page("Carol Smith", entry(missing, "C Smith", "3"))), bob: (429, "")},
            saved=[(ALICE, page("Alice Taylor", entry(merged, "A Taylor, B Lewis", "8", cites="123,456")))])
        self.assertEqual(requests, [sp.ROBOTS_URL, carol, bob])   # Bob could only refine a count that exists
        self.assertEqual([(record["gs"], record["gs_profile_status"]) for record in records],
                         [(8, "matched"), (3, "matched")])

    def test_saved_pages_that_settle_every_paper_need_no_request(self):
        item = paper(1, "Alice Taylor", "Bob Lewis")
        requests, records = self._collect(
            [item], {}, saved=[(ALICE, page("Alice Taylor", entry(item, "A Taylor, B Lewis", "8")))])
        self.assertEqual(requests, [])                            # not even robots.txt
        self.assertEqual(records[0]["gs"], 8)

    def test_a_full_first_page_gets_one_second_look_sorted_by_title(self):
        item = paper(44, "Alice Taylor")
        entries = [entry(paper(n, "Alice Taylor"), "A Taylor", str(n)) for n in range(1, 45)]
        alice, by_title = sp.profile_url(ALICE), sp.profile_url(ALICE, sort="title")
        full, short = page("Alice Taylor", *entries[:20]), page("Alice Taylor", *entries[:19])
        unverifiable = page("Alice Taylor", *entries[:19], entry(item, "B Lewis", "44"))
        for label, first, second, requests, expected in (
                ("found by title", full, (200, page("Alice Taylor", *entries[24:])), [alice, by_title], (44, "matched")),
                ("blocked", full, (429, ""), [alice, by_title], (None, "blocked")),
                ("whole profile already listed", short, None, [alice], (None, "not_on_first_page")),
                ("listed but not verifiable", unverifiable, None, [alice], (None, "unverified_match"))):
            with self.subTest(label):
                asked, records = self._collect([item], {sp.ROBOTS_URL: (200, ROBOTS), alice: (200, first), by_title: second})
                self.assertEqual(asked, [sp.ROBOTS_URL] + requests)
                self.assertEqual((records[0]["gs"], records[0]["gs_profile_status"]), expected)
                if expected[0]:
                    self.assertEqual(records[0]["gs_profile_url"], by_title)

    def test_reuses_a_page_another_run_saved_recently_but_not_an_old_one(self):
        recent, stale = paper(1, "Alice Taylor"), paper(2, "Bob Lewis")
        now, bob = datetime.now(timezone.utc), sp.profile_url(BOB)
        responses = {sp.ROBOTS_URL: (200, ROBOTS), bob: (200, page("Bob Lewis", entry(stale, "B Lewis", "6")))}
        with tempfile.TemporaryDirectory() as temp:
            earlier, current = Path(temp, "runs", "a"), Path(temp, "runs", "b")
            with patch.object(f, "CACHE_DIR", str(earlier / "cache")):
                for pid, name, item, count, age in ((ALICE, "Alice Taylor", recent, "7", 2), (BOB, "Bob Lewis", stale, "5", 100)):
                    saved_at = (now - timedelta(hours=age)).isoformat(timespec="seconds")
                    sp.save_profile(pid, sp.parse_profile(page(name, entry(item, name[0] + name[name.index(" "):], count)),
                                                          pid, saved_at))
            with patch.object(f, "CACHE_DIR", str(current / "cache")), patch.object(f, "RUN_DIR", str(current)), \
                    patch.object(f, "fetch", return_value=DIRECTORY), patch.object(f, "log"), \
                    patch.object(sp, "download", side_effect=lambda url: responses[url]) as get:
                records = sp.collect([recent, stale])
                self.assertEqual(sp.saved_profile(ALICE)["reused_from"], "a")
                with patch.dict(f.CFG, {"gs_profile_reuse_hours": 0}):
                    self.assertIsNone(sp.borrowed_profile(ALICE))
        self.assertEqual([call.args[0] for call in get.call_args_list], [sp.ROBOTS_URL, bob])
        self.assertEqual([record["gs"] for record in records], [7, 6])

    def test_intact_rows_of_a_damaged_page_count_and_only_a_damaged_row_is_read_again(self):
        plain, accented, absent = paper(1, "Alice Taylor"), paper(2, "Alice Taylor", "Jörg Böhme"), paper(3, "Alice Taylor")
        old = sp.parse_profile(page("Alice Taylor", entry(plain, "A Taylor", "8"),
                                    entry(accented, "A Taylor, J B\ufffdhme", "5")), ALICE, "earlier")
        old.pop("charset_checked")
        alice = sp.profile_url(ALICE)
        fresh = (200, page("Alice Taylor", entry(plain, "A Taylor", "8"), entry(accented, "A Taylor, J Böhme", "5")))
        for papers, requests, expected in (([plain, absent], [], [(8, "matched"), (None, "not_on_first_page")]),
                                           ([plain, accented], [sp.ROBOTS_URL, alice], [(8, "matched"), (5, "matched")])):
            with self.subTest(len(requests)), tempfile.TemporaryDirectory() as temp, patch.object(f, "CACHE_DIR", temp), \
                    patch.object(f, "fetch", return_value=DIRECTORY), patch.object(f, "log"), \
                    patch.object(sp, "download", side_effect=lambda url: {sp.ROBOTS_URL: (200, ROBOTS), alice: fresh}[url]) as get:
                sp.save_profile(ALICE, old)
                self.assertIsNone(sp.saved_profile(ALICE))
                records = sp.collect(papers)
                self.assertEqual([call.args[0] for call in get.call_args_list], requests)
                self.assertEqual([(record["gs"], record["gs_profile_status"]) for record in records], expected)

    def test_a_damaged_title_can_hide_a_paper_whose_own_title_is_plain(self):
        quoted = dict(paper(1, "Alice Taylor"), title="Developers' view of naive models")
        other = paper(2, "Alice Taylor")
        rows = lambda *titles: {"rows": [{"title": title, "byline": "A Taylor"} for title in titles]}
        self.assertTrue(sp.hides(rows("Developers\ufffd view of na\ufffdve models"), quoted))
        self.assertTrue(sp.hides(rows("Developers\ufffd\ufffd\ufffd view of naive models"), quoted))
        self.assertFalse(sp.hides(rows("Developers\ufffd view of other models", "Research paper 2"), quoted))
        self.assertFalse(sp.hides(rows("Developers' view of naive models"), quoted))     # intact: matched as usual
        self.assertFalse(sp.hides(rows("Developers\ufffd view of na\ufffdve models"), other))
        self.assertTrue(sp.hides({"rows": [{"title": "Research paper 2", "byline": "A Taylor, J B\ufffdhme"}]}, other))

    def test_expanded_profile_finds_row_44_and_keeps_its_own_cache(self):
        item = paper(44, "Alice Taylor")
        entries = [entry(paper(n, "Alice Taylor"), "A Taylor", str(n)) for n in range(1, 101)]
        with tempfile.TemporaryDirectory() as temp, patch.object(f, "CACHE_DIR", temp), \
                patch.object(f, "fetch", return_value=DIRECTORY), patch.object(f, "log"):
            old = sp.parse_profile(page("Alice Taylor", *entries[:20]), ALICE, "earlier")
            sp.save_profile(ALICE, old)
            self.assertIsNone(sp.saved_profile(ALICE, page_size=100))
            url = sp.profile_url(ALICE, page_size=100)
            with patch.object(sp, "download", side_effect=[(200, ROBOTS), (200, page("Alice Taylor", *entries))]) as get:
                expanded = sp.collect([item], page_size=100)[0]
            self.assertEqual([call.args[0] for call in get.call_args_list], [sp.ROBOTS_URL, url])
            self.assertEqual((expanded["gs"], expanded["gs_profile_page_size"]), (44, 100))
            self.assertEqual(expanded["gs_profile_url"], url)
            self.assertEqual(expanded["gs_collection_method"], "profile:first-page:100")
            self.assertEqual(expanded["gs_profile_evidence"][0]["page_size"], 100)
            self.assertEqual(len(sp.saved_profile(ALICE, page_size=100)["rows"]), 100)
            self.assertEqual(len(sp.saved_profile(ALICE)["rows"]), 20)
            with patch.object(sp, "download", side_effect=AssertionError("cache not reused")):
                self.assertEqual(sp.collect([item], page_size=100)[0]["gs"], 44)
            # The 20-entry page is full and lacks the paper: one second look, sorted by title, and no more.
            by_title = (200, page("Alice Taylor", *entries[:20]))
            with patch.object(sp, "download", side_effect=[(200, ROBOTS), by_title]) as get:
                self.assertEqual(sp.collect([item], page_size=20)[0]["gs_profile_status"], "not_on_first_page")
            self.assertEqual([call.args[0] for call in get.call_args_list],
                             [sp.ROBOTS_URL, sp.profile_url(ALICE, sort="title")])
            with patch.object(sp, "download", side_effect=AssertionError("cache not reused")):
                self.assertEqual(sp.collect([item], page_size=20)[0]["gs_profile_status"], "not_on_first_page")

    def test_does_not_request_expanded_profile_if_robots_disallows_it(self):
        robots = ROBOTS + "\nDisallow: /citations?*pagesize=\n"
        with tempfile.TemporaryDirectory() as temp, patch.object(f, "CACHE_DIR", temp), \
                patch.object(f, "fetch", return_value=DIRECTORY), patch.object(f, "log"), \
                patch.object(sp, "download", return_value=(200, robots)) as get:
            record = sp.collect([paper(1, "Alice Taylor")], page_size=100)[0]
        get.assert_called_once_with(sp.ROBOTS_URL)
        self.assertIsNone(record["gs"])
        self.assertEqual(record["gs_profile_status"], "robots_disallowed")


class ConfiguredProfileTests(unittest.TestCase):
    def test_plain_all_uses_configured_profiles_and_resumes_without_search(self):
        for provider, page_size in (("profiles", 20), ("profiles-100", 100)):
            with self.subTest(provider=provider):
                self._run_profile_provider(provider, page_size)

    def _run_profile_provider(self, provider, page_size):
        items = [paper(1, "Alice Taylor"), paper(2, "Bob Lewis"), paper(3, "No Profile"), paper(4, "Carol Smith")]
        html = page("Alice Taylor", entry(items[0], "A Taylor", "611"))
        alice = sp.profile_url(ALICE, page_size=page_size)
        bob = sp.profile_url(BOB, page_size=page_size)
        carol = sp.profile_url(CAROL, page_size=page_size)
        expected = [sp.ROBOTS_URL, alice, bob]
        responses = {sp.ROBOTS_URL: (200, ROBOTS), alice: (200, html), bob: (429, "")}
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "config.json").write_text(json.dumps({"google_scholar": {"provider": provider, "serpapi_key": ""},
                                                         "gs_delay_seconds": [0, 0]}), encoding="utf-8")
            with patch.object(f, "HERE", str(root)), patch.object(f, "CFG", f.load_config()), \
                    patch.multiple(f, RUN_DIR=None, CACHE_DIR=str(root / "cache"), OUT_DIR=str(root / "output"),
                                   MANUAL_DIR=str(root / "manual"), OFFLINE=False, REFRESH=False), \
                    patch.dict(os.environ, {"SERPAPI_KEY": "must-not-use"}), \
                    patch.object(sys, "argv", ["fse_tot.py", "all"]), \
                    patch.object(f, "step_papers", side_effect=lambda args: f.save_papers(items)), \
                    patch.object(f, "openalex_works", return_value={}), patch.object(f, "s2_counts", return_value={}), \
                    patch.object(f, "crossref_counts", return_value={}), patch.object(f, "step_candidates"), \
                    patch.object(f, "step_pc"), patch.object(f, "step_committee"), patch.object(f, "log"), \
                    patch.object(f, "gs_lookup", side_effect=AssertionError("Scholar search called")), \
                    patch.object(browser, "collect_automatic", side_effect=AssertionError("browser opened")), \
                    patch.object(f, "fetch", return_value=DIRECTORY) as fetch, \
                    patch.object(sp, "download", side_effect=lambda url: responses[url]) as download:
                f.main()
                fetch.assert_called_once_with(sp.CS_RANKINGS_URL, use_cache=True)
                self.assertEqual([call.args[0] for call in download.call_args_list], expected)
                out = Path(f.OUT_DIR)
                result = f.load_citations()[0]
                self.assertEqual({p["doi"]: (p["gs"], p["gs_profile_status"]) for p in result},
                                 {"10.1/1": (611, "matched"), "10.1/2": (None, "blocked"),
                                  "10.1/3": (None, "no_profile"), "10.1/4": (None, "blocked")})
                with (out / "citations.csv").open(encoding="utf-8-sig", newline="") as csvfile:
                    rows = list(csv.DictReader(csvfile))
                self.assertTrue(all("gs_profile_status" in p and "gs_profile_url" in p for p in rows))
                self.assertTrue(all(p["gs_profile_page_size"] == str(page_size) for p in rows))
                _, mode, note = f.rank_papers(result)
                self.assertEqual(mode, "gs")                 # the code default: no rank_by in this config
                self.assertIn("verified 1 of 4", note)
                self.assertIn("3 of 4 papers have no count", note)
                responses[bob] = (200, page("Bob Lewis", entry(items[1], "B Lewis", "42")))
                responses[carol] = (200, page("Carol Smith"))
                download.reset_mock()
                with patch.object(sys, "argv", ["fse_tot.py", "citations", "--resume-run", f.RUN_DIR]):
                    f.main()
                self.assertEqual([call.args[0] for call in download.call_args_list], [sp.ROBOTS_URL, bob, carol])
                resumed = f.load_citations()[0]
                self.assertEqual({p["doi"]: p["gs"] for p in resumed},
                                 {"10.1/1": 611, "10.1/2": 42, "10.1/3": None, "10.1/4": None})
                rows = f.read_csv("citations.csv")           # a count typed in by hand, in profile mode
                next(r for r in rows if r["doi"] == "10.1/3")["gs"] = 77
                f.write_csv("citations.csv", rows, f.CIT_FIELDS)
                with patch.object(sys, "argv", ["fse_tot.py", "citations", "--resume-run", f.RUN_DIR]):
                    f.main()
                self.assertEqual({p["doi"]: (p["gs"], p["gs_source"], p["manual_sources"])
                                  for p in f.load_citations()[0] if p["doi"] in ("10.1/2", "10.1/3")},
                                 {"10.1/2": (42, "scholar:profile", []), "10.1/3": (77, "manual", ["gs"])})


if __name__ == "__main__":
    unittest.main()
