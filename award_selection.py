"""Recalculate the 7 December 2026 committee selection from the assessed PC pool."""
import gzip
import json
import re
import unicodedata
from pathlib import Path

from award_committee import read_pc_memberships


def _norm(value):
    value = unicodedata.normalize("NFKC", value or "").casefold()
    return " ".join(re.sub(r"[^\w]+", " ", value).split())


def _institutions(person, aliases):
    return {_norm(aliases.get(_norm(aff["name"]), aff["name"])) for aff in person["affiliations"]}


def _assess(person, profile, nominees, aliases, rules):
    pid = profile["pid"]
    as_of = rules["as_of_year"]
    since = rules["coauthor_since_year"]
    coauthors = set()
    unknowns = {"affiliation_history_and_dates_unverified", "affiliation_alias_coverage_incomplete",
                "dblp_coverage_not_exhaustive", "personal_financial_advisory_conflicts_not_assessed"}
    for year, authors in profile["works"]:
        if "" in authors:
            unknowns.add("publication_author_pid_missing")
        if pid not in authors or not pid:
            continue
        other_ids = set(authors) - {pid, ""}
        if year is not None and year > as_of:
            if other_ids.intersection(nominees):
                unknowns.add("future_dated_publication")
            continue
        if since is not None and year is not None and year < since:
            continue
        if year is None and other_ids.intersection(nominees):
            unknowns.add("coauthorship_date_unknown")
        coauthors.update(other_ids)

    flags = set()
    institutions = _institutions(profile, aliases)
    assessed = bool(pid) and profile["profile_status"] == "retrieved"
    if not assessed:
        unknowns.add("coauthorship_not_assessed")
    if not pid:
        unknowns.add("identity_missing")
    if profile["identity_status"] != "manual_evidence":
        unknowns.add("candidate_identity_requires_confirmation")
    for author_pid, author in nominees.items():
        if pid == author_pid:
            flags.add("nominee_author")
        elif _norm(person["name"]) == _norm(author["name"]):
            flags.add("possible_nominee_author_name")
        if profile["openalex_author_id"] and profile["openalex_author_id"] == author["openalex_author_id"]:
            flags.add("nominee_author_openalex_identity")
        if assessed and author_pid in coauthors:
            flags.add("coauthorship_evidence")
        if institutions.intersection(author["institutions"]):
            flags.add("possible_shared_affiliation")
        if not institutions or not author["institutions"]:
            unknowns.add("affiliation_missing")

    first = min((year for year, _ in profile["works"] if year), default=profile["first_year"])
    span = as_of - first if first and first <= as_of else None
    role = profile["role"]
    if role:
        senior = role["stage"] in ("mid_career", "senior")
        status = "mid_senior_role_supported_requires_review" if senior else "career_stage_needs_manual_review"
    else:
        senior = span is not None and span >= rules["min_publication_span_years"]
        status = "mid_senior_proxy_requires_confirmation" if senior else "unknown_or_below_proxy_threshold"
    service_count = len(person["services"])
    return {
        "name": person["name"], "person_key": person["person_key"], "pid": pid,
        "service_count": service_count, "services": "; ".join(sorted(person["services"])),
        "first_publication_year": first, "publication_span_years": span, "career_status": status,
        "professional_role": role.get("role", ""), "role_source": role.get("evidence_url", ""),
        "career_method": profile["career_method"], "career_source": profile["career_source"],
        "identity_status": profile["identity_status"],
        "profile_status": profile["profile_status"], "openalex_author_id": profile["openalex_author_id"],
        "score": 10 * service_count + min(span or 0, 30), "eligible": senior and not flags,
        "unknown_coauthorship_pairs": 0 if assessed else len(nominees),
        "potential_conflict_flags": "; ".join(sorted(flags)), "unknowns": "; ".join(sorted(unknowns)),
    }


def _rank_pool(snapshot_dir, nominee_pids):
    with gzip.open(Path(snapshot_dir) / "selection_profiles.json.gz", "rt", encoding="utf-8") as stream:
        evidence = json.load(stream)
    nominees = evidence["nominees"]
    if not nominees or set(nominee_pids) != set(nominees):
        raise ValueError("The reproduced nominee authors differ from the dated screening evidence.")
    for author in nominees.values():
        author["institutions"] = _institutions(author, evidence["aliases"])

    people = {}
    for row in read_pc_memberships(snapshot_dir):
        key = row["person_key"]
        person = people.setdefault(key, {"person_key": key, "name": row["name"], "services": set()})
        person["services"].add(row["conference"] + " " + row["year"])
    cohort = sorted(people.values(), key=lambda p: (-len(p["services"]), _norm(p["name"]), p["person_key"]))
    rules = evidence["rules"]
    cohort = cohort[:rules["max_candidate_profiles"]]
    profiles = evidence["candidates"]
    if {p["person_key"] for p in cohort} != set(profiles):
        raise ValueError("The service-ranked PC cohort differs from the dated candidate profile set.")
    rows = [_assess(p, profiles[p["person_key"]], nominees, evidence["aliases"], rules) for p in cohort]
    rows.sort(key=lambda r: (not r["eligible"], r["unknown_coauthorship_pairs"], -r["score"], _norm(r["name"])))
    return rows, rules["committee_size"]


def select_committee(snapshot_dir, nominee_pids):
    """Return the full ranked assessment and its provisional, deduplicated shortlist."""
    rows, limit = _rank_pool(snapshot_dir, nominee_pids)
    shortlist, seen_names, seen_ids = [], set(), set()
    for row in rows:
        name = _norm(row["name"])
        ids = {(field, row[field]) for field in ("pid", "openalex_author_id") if row[field]}
        if not row["eligible"] or name in seen_names or seen_ids.intersection(ids):
            continue
        seen_names.add(name)
        seen_ids.update(ids)
        shortlist.append({"rank": len(shortlist) + 1, **row, "selection_status": "provisional_manual_review_required"})
        if len(shortlist) == limit:
            break
    return rows, shortlist
