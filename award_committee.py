"""Check reviewed committee members against archived Researchr and DBLP evidence."""

import csv
import gzip
import hashlib
import json
import re
from collections import defaultdict
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit


VENUES = ("ICSE", "FSE", "ASE")
YEARS = ("2024", "2025", "2026")


class _ResearchrCards(HTMLParser):
    """Read committee profile cards within Researchr's main content element."""

    def __init__(self):
        super().__init__()
        self.content_depth = 0
        self.href = ""
        self.heading = ""
        self.field = ""
        self.in_title = False
        self.titles = []
        self.cards = {}

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "div" and (self.content_depth or attrs.get("id") == "content"):
            self.content_depth += 1
        if tag == "h1":
            self.in_title = True
        if not self.content_depth:
            return
        if tag == "a" and "/profile/" in attrs.get("href", ""):
            self.href = attrs["href"]
            self.fields = defaultdict(list)
        if not self.href:
            return
        if tag in ("h3", "h4") and "media-heading" in (attrs.get("class") or "").split():
            self.heading = tag
            self.field = "name" if tag == "h3" else ""
        elif tag == "small" and self.heading:
            self.field = "role" if self.heading == "h3" else "country"
        elif self.heading == "h4" and "text-black" in (attrs.get("class") or "").split():
            self.field = "affiliation"

    def handle_endtag(self, tag):
        if tag == "div" and self.content_depth:
            self.content_depth -= 1
        if tag == "h1":
            self.in_title = False
        if tag == self.heading:
            self.heading = self.field = ""
        elif tag == "small" and self.heading:
            self.field = "name" if self.heading == "h3" else ""
        elif tag == "a" and self.href:
            if self.fields["name"]:
                slug = urlsplit(self.href).path.rstrip("/").rsplit("/", 1)[-1]
                fields = {key: " ".join(parts) for key, parts in self.fields.items()}
                self.cards.setdefault(slug, dict(fields, href=self.href))
            self.href = self.heading = self.field = ""

    def handle_data(self, data):
        value = data.strip()
        if self.in_title and value:
            self.titles.append(value)
        if self.href and self.field and value:
            self.fields[self.field].append(value)


def read_pc_memberships(snapshot_dir):
    """Read nine research-track pages and compare every row with the saved extract."""
    with gzip.open(snapshot_dir / "pc_source_pages.json.gz", "rt", encoding="utf-8") as src:
        pages = json.load(src)
    roster = []
    for page in pages:
        parser = _ResearchrCards()
        parser.feed(page["html"])
        parser.close()
        if page["heading_contains"].casefold() not in " ".join(parser.titles).casefold():
            raise ValueError("Research-track heading missing from " + page["url"])
        for slug, card in parser.cards.items():
            roster.append({
                "person_key": slug, "name": card["name"], "conference": page["conference"],
                "year": page["year"], "role": card.get("role") or "Committee Member",
                "affiliation": card.get("affiliation", ""), "country": card.get("country", ""),
                "profile_url": urljoin(page["url"], card["href"]), "source_url": page["url"],
                "fetched_at": page["fetched_at"],
                "affiliation_temporality": "profile_at_retrieval_not_verified_for_service_year",
            })
    with gzip.open(snapshot_dir / "pc_memberships.csv.gz", "rt", encoding="utf-8-sig", newline="") as src:
        rows = list(csv.DictReader(src))
    if rows != roster:
        raise ValueError("Parsed research-track rosters differ from the archived CSV extract")
    services = {(r["conference"], r["year"]) for r in roster}
    if services != {(venue, year) for venue in VENUES for year in YEARS}:
        raise ValueError("Incomplete or unexpected set of research-track rosters")
    if len({(r["person_key"], r["conference"], r["year"]) for r in roster}) != len(roster):
        raise ValueError("Duplicate person within a research-track roster")
    return roster


def _publications(profile):
    """Group raw DBLP bindings by publication URI, retaining author identifiers."""
    body = profile["body"]
    encoded = json.dumps(body, ensure_ascii=False, sort_keys=True).encode()
    if hashlib.sha256(encoded).hexdigest() != profile["sha256"]:
        raise ValueError("DBLP snapshot checksum mismatch for " + profile["pid"])
    rows = body["results"]["bindings"]
    if not rows or len(rows) != body["meta"]["result-size-total"] or len(rows) >= 50001:
        raise ValueError("Empty or incomplete DBLP publication query for " + profile["pid"])
    pubs = defaultdict(set)
    for row in rows:
        uri = row["pub"]["value"]
        pid_url = row["coauthor"]["value"]
        if not uri.startswith("https://dblp.org/rec/") or not pid_url.startswith("https://dblp.org/pid/"):
            raise ValueError("Unexpected DBLP publication or author URI")
        pubs[uri].add(pid_url[len("https://dblp.org/pid/"):])
    if any(profile["pid"] not in authors for authors in pubs.values()):
        raise ValueError("Publication missing queried DBLP author " + profile["pid"])
    return pubs


def verify_committee(snapshot_dir, members, nominee_authors):
    """Return member-level and nominee-pair evidence for the supplied reviewed list.

    Members use the workbook's visible column names. Nominees have name and pid.
    Every member is joined by their saved profile slug and each author by DBLP PID.
    The input member list supplies the reviewed selection and presentation order.
    """
    with gzip.open(snapshot_dir / "committee_dblp.json.gz", "rt", encoding="utf-8") as src:
        profiles = json.load(src)
    nominees = {}
    for author in nominee_authors:
        pid, name = author["pid"], author["name"]
        if not pid or not name or (pid in nominees and nominees[pid] != name):
            raise ValueError("Missing or inconsistent nominee identity")
        nominees[pid] = name
    if not nominees:
        raise ValueError("Empty nominee set")
    by_person = defaultdict(list)
    for membership in read_pc_memberships(snapshot_dir):
        by_person[membership["person_key"]].append(membership)

    audits, pairs = [], []
    for row in members:
        name = row["Member"]
        profile = profiles[name]
        pid = profile["pid"]
        pubs = _publications(profile)
        works_by_nominee = defaultdict(list)
        for uri, authors in pubs.items():
            for nominee_pid in nominees.keys() & authors:
                works_by_nominee[nominee_pid].append(uri)
        for nominee_pid, nominee_name in nominees.items():
            works = works_by_nominee.get(nominee_pid, [])
            pairs.append({
                "member": name, "member_pid": pid,
                "nominee_author": nominee_name, "nominee_pid": nominee_pid,
                "self_match": pid == nominee_pid, "shared_works": len(works),
                "shared_work_urls": " | ".join(sorted(works)),
            })

        differences = []
        roster = by_person[profile["person_key"]]
        years = {}
        for venue in VENUES:
            found = sorted(r["year"] for r in roster if r["conference"] == venue)
            recorded = sorted(re.findall(r"\b20\d{2}\b", str(row[venue + " years"])))
            years[venue] = ", ".join(found)
            if found != recorded:
                differences.append(venue + " service years")
        if len(roster) != int(row["PC services"]):
            differences.append("PC service count")
        if len(pubs) != int(row["DBLP works checked"]):
            differences.append("DBLP work count")
        coauthors = len(set(works_by_nominee) - {pid})
        if coauthors != int(row["Nominee coauthors"]):
            differences.append("nominee coauthor count")
        if pid in nominees:
            differences.append("committee member is a nominee")

        role = profile["role_evidence"] or {}
        if role:
            if row["Position"].casefold() not in role["role"].casefold():
                differences.append("role wording")
            if row["Current institution"].casefold() != role["institution"].casefold():
                differences.append("institution wording")
            if row["Career stage"].casefold().replace("-", "_") != role["stage"]:
                differences.append("career stage")

        audits.append({
            "member": name, "member_pid": pid,
            "icse_years": years["ICSE"], "fse_years": years["FSE"], "ase_years": years["ASE"],
            "pc_services": len(roster), "workbook_pc_services": row["PC services"],
            "role_evidence_scope": "separate dated role record" if role else "workbook only",
            "separate_role": role.get("role", ""), "separate_institution": role.get("institution", ""),
            "separate_career_stage": role.get("stage", ""), "role_source": role.get("evidence_url", ""),
            "role_checked_on": role.get("checked_on", ""),
            "pid_match_method": profile["identity_status"], "identity_source": profile["identity_evidence"],
            "dblp_query": profile["url"], "dblp_retrieved_at": profile["fetched_at"],
            "dblp_works_checked": len(pubs), "workbook_dblp_works_checked": row["DBLP works checked"],
            "nominees_checked": len(nominees), "nominee_coauthors": coauthors,
            "workbook_nominee_coauthors": row["Nominee coauthors"], "self_match": pid in nominees,
            "differences": ", ".join(differences),
        })
    return audits, pairs
