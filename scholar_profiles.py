"""Read Google Scholar counts from permitted public first profile pages only."""
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import csv
import glob
from html.parser import HTMLParser
import io
import json
import os
import random
import re
import tempfile
import time
import unicodedata
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

import dblp_graph
import fse_tot as f


CS_RANKINGS_URL = "https://raw.githubusercontent.com/emeryberger/CSrankings/gh-pages/csrankings.csv"
SUPPLEMENT = "scholar_profile_ids.json"
SCHOLAR = "https://scholar.google.com"
ROBOTS_URL = SCHOLAR + "/robots.txt"
PROFILE_ID = re.compile(r"[A-Za-z0-9_-]{12}\Z")
PERCENT_OCTET = re.compile(r"%([0-9a-fA-F]{2})")
SHORTENED = re.compile(r"\s*(?:…|\.\s*\.\s*\.)\s*\Z")
DBLP_IDS = """SELECT ?person ?value WHERE {
        VALUES ?person { %s }
        ?person <http://purl.org/spar/datacite/hasIdentifier> ?identifier .
        ?identifier <http://purl.org/spar/datacite/usesIdentifierScheme> <http://purl.org/spar/datacite/google-scholar> ;
                    <http://purl.org/spar/literal/hasLiteralValue> ?value .
    }"""


def profile_url(profile_id, *, page_size=20, sort=""):
    if not PROFILE_ID.fullmatch(profile_id):
        raise ValueError("Invalid Google Scholar profile ID.")
    if page_size not in (20, 100):
        raise ValueError("Google Scholar profile page size must be 20 or 100.")
    if sort not in ("", "title"):
        raise ValueError("A Google Scholar profile is read by citations or by title.")
    # Omit cstart entirely. Preserve the ordinary profile URL for the 20-entry mode.
    suffix = "&pagesize=100" if page_size == 100 else ""
    # The Title column heading of a profile links to this view. It is still a first page.
    return SCHOLAR + "/citations?user=" + profile_id + suffix + ("&view_op=list_works&sortby=" + sort if sort else "")


def name_key(name):
    # Preserve DBLP disambiguation numbers in the CSRankings join.
    return " ".join(unicodedata.normalize("NFKC", name or "").casefold().split())


def directory(text):
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    if not reader.fieldnames or not {"name", "scholarid"} <= set(reader.fieldnames):
        raise ValueError("CSRankings download does not contain name and scholarid columns.")
    index = defaultdict(set)
    for row in reader:
        name = name_key(row.get("name"))
        profile_id = (row.get("scholarid") or "").strip()
        if name:
            index[name].add(profile_id if PROFILE_ID.fullmatch(profile_id) else "")
    return index


def supplemental_ids():
    """Site-independent profile identities, not archived citation counts."""
    try:
        with open(os.path.join(f.HERE, SUPPLEMENT), encoding="utf-8") as stream:
            records = json.load(stream)
        if not isinstance(records, dict):
            raise ValueError("expected an object keyed by DBLP PID")
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        f.log("   Scholar profiles: couldn't read supplemental IDs (%s)." % error)
        return {}
    return {pid: row["scholar_id"] for pid, row in records.items() if isinstance(row, dict)
            and isinstance(row.get("scholar_id"), str) and PROFILE_ID.fullmatch(row["scholar_id"])
            and isinstance(row.get("source_url"), str) and row["source_url"].startswith("https://")}


def dblp_ids(papers):
    """Profile IDs DBLP records for the authors. Keyed by DBLP PID, so namesakes cannot be confused."""
    pids = {author.get("pid") or "" for paper in papers for author in paper.get("authors", [])}
    found = defaultdict(list)
    for row in dblp_graph.batches([pid for pid in pids if dblp_graph.PID.fullmatch(pid)],
                                  lambda chunk: DBLP_IDS % dblp_graph.person_values(chunk),
                                  size=100, limit=2001, label="Scholar profile IDs"):
        pid, value = dblp_graph.pid_from_iri(row.get("person", "")), row.get("value", "")
        if pid and PROFILE_ID.fullmatch(value) and value not in found[pid]:
            found[pid].append(value)
    return dict(found)


def candidates(paper, index, supplement=None, linked=None):
    ids, ambiguous = [], False
    supplement, linked = supplement or {}, linked or {}
    for author in paper.get("authors", []):
        profile_id = supplement.get(author.get("pid"))
        if profile_id:
            if profile_id not in ids:
                ids.append(profile_id)
            continue
        # The directory is matched by name and can be stale, so a PID-keyed ID is tried before it.
        ids.extend(profile_id for profile_id in linked.get(author.get("pid"), ()) if profile_id not in ids)
        label = name_key(author.get("dblp_name") or author.get("name"))
        matches = index.get(label, set())
        ambiguous |= len(matches) > 1
        if len(matches) == 1:
            profile_id = next(iter(matches))
            if profile_id and profile_id not in ids:
                ids.append(profile_id)
    return ids, ambiguous


def allowed_by_robots(robots, path, product="fse-tot-award-script"):
    """Match canonical ASCII URLs using Google's longest-path rule on Python 3.8+."""
    # Older urllib.robotparser releases return the first matching rule, not the longest.
    groups = []
    agents, rules = [], []
    for line in robots.lstrip("\ufeff").splitlines():
        name, _, value = line.partition("#")[0].partition(":")
        name, value = name.strip().lower(), value.strip()
        if name == "user-agent" and value:
            if rules:
                groups.append((agents, rules))
                agents, rules = [], []
            agents.append(value.lower())
        elif agents and name in ("allow", "disallow"):
            rules.append((value, name == "allow"))
    groups.append((agents, rules))
    product = product.lower()
    agent = product if any(product in a for a, _ in groups) else "*"

    def unreserved(match):
        char = chr(int(match.group(1), 16))
        return char if re.fullmatch(r"[A-Za-z0-9._~-]", char) else match.group().upper()

    matches = []
    for agents, rules in groups:
        if agent not in agents:
            continue
        for pattern, allow in rules:
            if not pattern.startswith("/"):
                continue
            pattern = PERCENT_OCTET.sub(unreserved, pattern)
            anchored = pattern.endswith("$")
            literal = pattern[:-1] if anchored else pattern
            regex = re.escape(literal).replace(r"\*", ".*") + (r"\Z" if anchored else "")
            if re.match(regex, path):
                matches.append((len(pattern.encode("utf-8")), allow))
    return max(matches, default=(0, True))[1]


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # never follow a profile to search, sign-in, consent, or a challenge


def decode_response(body, charset=None):
    # Scholar can serve pages in ISO-8859-1. Correctly decode accented author names.
    meta = re.search(rb"<meta\b[^>]*charset\s*=\s*['\"]?([a-z0-9._-]+)", body[:8192], re.I)
    candidates = (charset, meta[1].decode("ascii") if meta else None, "utf-8-sig", "windows-1252")
    for encoding in filter(None, candidates):
        if encoding.lower().replace("_", "-") in ("iso-8859-1", "latin-1", "latin1"):
            encoding = "windows-1252"
        try:
            return body.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return body.decode("utf-8", errors="replace")


def download(url):
    request = Request(url, headers={"User-Agent": f.bot_ua(), "Accept-Language": "en"})
    try:
        with build_opener(NoRedirect()).open(request, timeout=20) as response:
            return response.status, decode_response(response.read(), response.headers.get_content_charset())
    except HTTPError as error:
        status = error.code
        error.close()
        return status, ""
    except (URLError, OSError):
        return 0, ""


class ProfileParser(HTMLParser):
    VOID = frozenset("area base br col embed hr img input link meta param source track wbr".split())

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack, self.rows = [], []
        self.name, self.row = "", None

    def handle_starttag(self, tag, attributes):
        attributes = dict(attributes)
        classes = set((attributes.get("class") or "").split())
        field = ""
        if attributes.get("id") == "gsc_prf_in":
            field = "profile_name"
        elif tag == "tr" and "gsc_a_tr" in classes:
            self.row = dict.fromkeys(("title", "byline", "count", "year", "cited_by_url"), "")
            self.row["excluded"] = False
            field = "row"
        elif self.row is not None:
            for css, candidate in (("gsc_a_at", "title"), ("gsc_a_c", "count"), ("gsc_a_y", "year")):
                if css in classes:
                    field = candidate
            if "gs_gray" in classes and not self.row["byline"]:
                field = "byline"
            if any(current == "count" for _, current in self.stack) or field == "count":
                if "gsc_a_acm" in classes or tag in ("s", "strike", "del"):
                    self.row["excluded"] = True
                if tag == "a" and attributes.get("href"):
                    link = urljoin(SCHOLAR, attributes["href"])
                    if link.startswith(SCHOLAR + "/scholar?"):
                        self.row["cited_by_url"] = link
        if tag not in self.VOID:
            self.stack.append((tag, field))

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                if self.row is not None and any(field == "row" for _, field in self.stack[i:]):
                    self.rows.append(self.row)
                    self.row = None
                del self.stack[i:]
                return

    def handle_data(self, text):
        for _, field in self.stack:
            if field == "profile_name":
                self.name += text
            elif self.row is not None and field in ("title", "byline", "count", "year"):
                self.row[field] += text


def parse_profile(html, profile_id, retrieved_at, *, page_size=20, sort=""):
    parser = ProfileParser()
    parser.feed(html)
    parser.close()
    if not parser.name.strip():
        return None
    for row in parser.rows:
        raw_count = row["count"].strip()
        numeric = re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:[,\s][0-9]{3})+)", raw_count)
        row["count"] = int(re.sub(r"[,\s]", "", raw_count)) if numeric and not row["excluded"] else None
        for field in ("title", "byline", "year"):
            row[field] = " ".join(row[field].split())
    page = {"id": profile_id, "url": profile_url(profile_id, page_size=page_size, sort=sort),
            "name": parser.name.strip(), "page_size": page_size, "retrieved_at": retrieved_at, "rows": parser.rows,
            "charset_checked": True}
    if sort:
        page["sort"] = sort
    return page


def byline_key(names):
    keys = []
    for name in names:
        if "…" in name or re.search(r"\.\s*\.\s*\.", name):
            return None
        parts = f.norm_name(name).split()
        if len(parts) < 2:
            return None
        keys.append((parts[0][0], parts[-1]))
    return tuple(keys) or None


def same_authors(byline, expected):
    """Authors in order. Scholar shortens a long list, and then every author it does show must agree."""
    names = byline.split(",")
    if len(names) > 1 and SHORTENED.fullmatch(names[-1]):
        shown = byline_key(names[:-1])
        return bool(shown) and len(shown) < len(expected) and shown == expected[:len(shown)]
    return byline_key(names) == expected


def paper_year(paper):
    year = str(paper.get("year") or "")
    if re.fullmatch(r"(?:19|20)[0-9]{2}", year):
        return year
    toc_year = re.search(r"(?:19|20)[0-9]{2}$", f.CFG.get("dblp_toc", ""))
    return toc_year[0] if toc_year else ""


def cited_records(url):
    """Scholar records one profile entry counts, as named by its Cited by link."""
    records = [part for value in parse_qs(urlsplit(url or "").query).get("cites", []) for part in value.split(",")]
    return frozenset(records) if records and all(re.fullmatch(r"[0-9]+", part) for part in records) else None


def chosen(evidence):
    """The entry whose count is reported, and how it was told apart from entries that disagree."""
    # A count read earlier may have grown since. Each set of records is represented by its latest reading.
    latest = {}
    for position, item in enumerate(evidence):
        records = cited_records(item["cited_by_url"]) or position        # a position: records not known
        if records not in latest or ((item["retrieved_at"], item["count"])
                                     > (latest[records]["retrieved_at"], latest[records]["count"])):
            latest[records] = item
    single = [records for records in latest if isinstance(records, frozenset) and len(records) == 1]
    if len({item["count"] for item in latest.values()}) == 1:
        return (latest[single[0]] if single else next(iter(latest.values()))), "matched"
    # A co-author can merge other versions into their own entry, which raises its count. Use the entry for
    # the main record alone: the most cited single record, which every merged entry has to include.
    merged = [records for records in latest if isinstance(records, frozenset) and len(records) > 1]
    main = [latest[records] for records in single if all(records <= other for other in merged)]
    if main:
        return max(main, key=lambda item: item["count"]), "matched_main_record"
    # No entry counts the main record alone. Keep a count: the entry with the fewest versions merged in.
    rest = [records for records in latest if records not in single]
    fewest = min(rest, key=lambda records: (len(records) if isinstance(records, frozenset) else float("inf"),
                                            latest[records]["count"]))
    return latest[fewest], "matched_merged_record"


def result(paper, profile_ids, ambiguous, pages, failures, *, page_size=20):
    row = {"gs": None, "gs_source": "", "gs_profile_url": "", "gs_profile_status": "no_profile",
           "gs_profile_evidence": [], "gs_profile_page_size": page_size}
    if not profile_ids:
        row["gs_profile_status"] = "ambiguous_profile" if ambiguous else "no_profile"
        return row
    year, title = paper_year(paper), f.norm_title(paper["title"])
    expected = byline_key(a.get("name") or "" for a in paper.get("authors", []))
    title_seen = False
    for profile_id in profile_ids:
        page = pages.get(profile_id)
        if page is None:
            continue
        for entry in page["rows"]:
            if f.norm_title(entry["title"]) != title:
                continue
            title_seen = True
            if not year or entry["year"] != year or not expected or not same_authors(entry["byline"], expected):
                continue
            row["gs_profile_evidence"].append({"profile_url": page["url"], "profile_name": page["name"],
                                               "page_size": page.get("page_size", 20),
                                               "retrieved_at": page["retrieved_at"], **entry})
    evidence = [item for item in row["gs_profile_evidence"] if f._has_count(item["count"])]
    if evidence:
        item, outcome = chosen(evidence)
        row.update(gs=item["count"], gs_source="scholar:profile", gs_profile_url=item["profile_url"],
                   gs_url=item["profile_url"], gs_profile_status=outcome, gs_profile_page_size=item["page_size"],
                   gs_collection_method=f.profile_gs_method(item["page_size"]),
                   gs_matched_title=item["title"], gs_matched_authors=item["byline"],
                   gs_cited_by_url=item["cited_by_url"], gs_retrieved_at=item["retrieved_at"])
    else:
        issues = {failures.get(profile_id) for profile_id in profile_ids}
        row["gs_profile_status"] = next((status for status in ("blocked", "robots_unavailable", "robots_disallowed",
                                                               "profile_unavailable") if status in issues),
                                        "unverified_count" if row["gs_profile_evidence"] else
                                        "unverified_match" if title_seen else "not_on_first_page")
    return row


def cache_path(profile_id, *, page_size=20, sort=""):
    key = "scholar-profile-first-page|" + profile_id
    # Retain old 20-entry cache files, but never mistake them for expanded or re-sorted pages.
    key += "" if page_size == 20 else "|pagesize=%d" % page_size
    return f._cache_path(key + ("|sortby=" + sort if sort else ""))


def damaged(page):
    """Saved before pages were decoded by their own charset, so accented letters became U+FFFD."""
    return not page.get("charset_checked") and any("\ufffd" in row.get(field, "") for row in page["rows"]
                                                  for field in ("title", "byline"))


def hides(page, paper):
    """Could a damaged row be this paper? Its intact rows are matched as usual."""
    title = f.norm_title(paper["title"])

    def possible(row):
        shown = row.get("title", "")
        if "\ufffd" not in shown:
            return "\ufffd" in row.get("byline", "") and f.norm_title(shown) == title
        # Each lost character may have been a letter, or punctuation that leaves no trace in a normalised title.
        intact = [re.escape(f.norm_title(part)) for part in shown.split("\ufffd")]
        return re.fullmatch(".{0,3}".join(intact), title) is not None

    return any(possible(row) for row in page["rows"])


def stored_profile(path, profile_id, page_size, sort):
    try:
        with open(path, encoding="utf-8") as stream:
            page = json.load(stream)
        if (page.get("id") == profile_id and page.get("page_size", 20) == page_size
                and page.get("sort", "") == sort and isinstance(page.get("rows"), list)):
            return page
    except (OSError, ValueError, AttributeError):
        pass
    return None


def saved_profile(profile_id, *, page_size=20, sort="", damaged_too=False):
    page = stored_profile(cache_path(profile_id, page_size=page_size, sort=sort), profile_id, page_size, sort)
    # An old UTF-8-only page lost text required for matching. Its intact rows still count.
    return page if page and (damaged_too or not damaged(page)) else None


def borrowed_profile(profile_id, *, page_size=20, sort=""):
    """The best page another run saved recently. A new run starts with no pages, and Scholar rations requests."""
    hours = f.CFG["gs_profile_reuse_hours"]
    if not f.RUN_DIR or not hours:
        return None
    own = os.path.abspath(f.RUN_DIR)
    name = os.path.basename(cache_path(profile_id, page_size=page_size, sort=sort))
    oldest = datetime.now(timezone.utc) - timedelta(hours=hours)
    found = []
    for path in glob.glob(os.path.join(glob.escape(os.path.dirname(own)), "*", "cache", name)):
        run = os.path.dirname(os.path.dirname(path))
        page = None if run == own else stored_profile(path, profile_id, page_size, sort)
        try:
            recent = page is not None and datetime.fromisoformat(page["retrieved_at"]) >= oldest
        except (KeyError, TypeError, ValueError):
            recent = False
        if recent:
            found.append((not damaged(page), page["retrieved_at"], os.path.basename(run), page))
    if not found:
        return None
    _, _, run, page = max(found, key=lambda item: item[:3])
    return dict(page, reused_from=page.get("reused_from") or run)


def save_profile(profile_id, page, *, page_size=20, sort=""):
    os.makedirs(f.CACHE_DIR, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".scholar-profile-", dir=f.CACHE_DIR)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(page, stream, ensure_ascii=False)
        os.replace(temporary, cache_path(profile_id, page_size=page_size, sort=sort))
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def collect(papers, *, refresh=False, page_size=20):
    supplement = supplemental_ids()
    linked = dblp_ids(papers)
    have_directory = True
    try:
        index = directory(f.fetch(CS_RANKINGS_URL, use_cache=not refresh))
    except (f.FetchError, ValueError) as error:
        f.log("   Scholar profiles: CSRankings directory unavailable (%s)." % error)
        index, have_directory = {}, False
    targets = [candidates(p, index, supplement, linked) for p in papers]
    ids = list(dict.fromkeys(profile_id for profiles, _ in targets for profile_id in profiles))
    failures, reused = {}, []

    def load(profile_id, sort=""):
        if refresh:
            return None
        own = saved_profile(profile_id, page_size=page_size, sort=sort, damaged_too=True)
        if own and not damaged(own):
            return own
        other = borrowed_profile(profile_id, page_size=page_size, sort=sort)
        if other and (not own or not damaged(other) or other["retrieved_at"] > own.get("retrieved_at", "")):
            save_profile(profile_id, other, page_size=page_size, sort=sort)
            reused.append(profile_id)
            return other
        return own

    pages = {profile_id: load(profile_id) for profile_id in ids}
    readers = defaultdict(list)
    for number, (profiles, _) in enumerate(targets):
        for profile_id in profiles:
            readers[profile_id].append(number)

    def outcome(number):
        profiles, ambiguous = targets[number]
        return result(papers[number], profiles, ambiguous, pages, failures, page_size=page_size)

    def counted():
        return sum(outcome(number)["gs"] is not None for number in range(len(papers)))

    def settled(number):
        # A merged entry can exceed the main record, so another author's page is still worth reading.
        row = outcome(number)
        records = cited_records(row.get("gs_cited_by_url"))
        return row["gs"] is not None and (records is None or len(records) == 1)

    def needed(profile_id):
        page = pages.get(profile_id)
        return any(not settled(number) and (page is None or hides(page, papers[number]))
                   for number in readers[profile_id])

    # Scholar limits how many pages it serves. Read only pages a paper still needs,
    # and read first the pages of papers that have no count at all.
    uncounted = {number for number in range(len(papers)) if outcome(number)["gs"] is None}
    pending = sorted((profile_id for profile_id in ids if not pages[profile_id] or damaged(pages[profile_id])),
                     key=lambda profile_id: not uncounted.intersection(readers[profile_id]))
    if reused:
        f.log("   Scholar profiles: reused %d pages that other runs saved in the last %s hours." % (
            len(reused), f.CFG["gs_profile_reuse_hours"]))
    f.log("   Scholar profiles: %d/%d papers have IDs; %d have a count from saved pages; %d first pages not saved, "
          "read only while a paper needs one (up to %d entries per page)." % (
              sum(bool(profiles) for profiles, _ in targets), len(papers), len(papers) - len(uncounted),
              sum(not pages[profile_id] for profile_id in pending), page_size))
    lo, hi = f.CFG["gs_delay_seconds"]
    progress = {"robots": None, "requested": 0, "stopped": ""}

    def read(profile_id, sort=""):
        """One paced request for a first page that robots.txt allows. None if nothing usable came back."""
        key = profile_id + ("|" + sort if sort else "")
        if progress["robots"] is None:
            status, robots = download(ROBOTS_URL)
            if status != 200 or not re.search(r"^\s*User-agent\s*:", robots, re.I | re.M):
                progress["stopped"] = "blocked" if status in (403, 429) else "robots_unavailable"
                f.log("   Scholar profiles: couldn't verify robots.txt. No profile pages requested.")
                return None
            progress["robots"] = robots
        url = profile_url(profile_id, page_size=page_size, sort=sort)
        if not allowed_by_robots(progress["robots"], url[len(SCHOLAR):]):
            failures[key] = "robots_disallowed"
            return None
        if progress["requested"]:
            time.sleep(random.uniform(lo, hi))
        status, html = download(url)
        progress["requested"] += 1
        if status in (403, 429, 503) or 300 <= status < 400 or f._gs_block_reason(html):
            progress["stopped"] = "blocked"
            f.log("   Scholar profiles: access blocked at request %d. No further Scholar requests." % progress["requested"])
            return None
        fetched = datetime.now(timezone.utc).isoformat(timespec="seconds")
        page = parse_profile(html, profile_id, fetched, page_size=page_size, sort=sort) if status == 200 else None
        if page is None:
            failures[key] = "profile_unavailable"
            return None
        save_profile(profile_id, page, page_size=page_size, sort=sort)
        return page

    for position, profile_id in enumerate(pending):
        if not needed(profile_id):
            continue
        page = read(profile_id)
        if progress["stopped"]:
            failures.update(dict.fromkeys(pending[position:], progress["stopped"]))
            break
        if page:
            pages[profile_id] = page
        if progress["requested"] % 10 == 0:
            f.log("   Scholar profiles: %d pages requested; %d/%d papers have a count." % (
                progress["requested"], counted(), len(papers)))

    # A first page lists the 100 most-cited entries. Sorted by title it lists a different 100,
    # which can reach a little-cited paper on a long profile.
    for number, (profiles, _) in enumerate(targets):
        title = f.norm_title(papers[number]["title"])
        for profile_id in list(profiles):
            page = pages.get(profile_id)
            if outcome(number)["gs"] is not None:
                break
            if (not page or len(page["rows"]) < page_size or hides(page, papers[number])
                    or any(f.norm_title(row["title"]) == title for row in page["rows"])):
                continue  # nothing further to list, or the entry is listed and could not be verified
            key = profile_id + "|title"
            if key not in pages and not progress["stopped"]:
                pages[key] = load(profile_id, "title") or read(profile_id, "title")
            if progress["stopped"] and not pages.get(key):
                failures[key] = progress["stopped"]
            profiles.append(key)

    results = [outcome(number) for number in range(len(papers))]
    if not have_directory:
        for row in results:
            if row["gs_profile_status"] == "no_profile":
                row["gs_profile_status"] = "directory_unavailable"
    summary = Counter(row["gs_profile_status"] for row in results)
    f.log("   Scholar profiles: %d pages requested; %d/%d papers have a count (%s)." % (
        progress["requested"], sum(row["gs"] is not None for row in results), len(papers),
        ", ".join("%s=%d" % (k, v) for k, v in sorted(summary.items()))))
    for paper, row in zip(papers, results):
        if row["gs"] is None:
            f.log("      no count, %s: %s" % (row["gs_profile_status"], paper["title"]))
    return results
