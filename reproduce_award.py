#!/usr/bin/env python3
"""Reproduce the December 2026 FSE award review from dated local evidence."""

import argparse
import csv
import hashlib
import json
from pathlib import Path
import tempfile

import award_committee
import award_papers
import award_selection


ROOT = Path(__file__).resolve().parent
SNAPSHOT = ROOT / "manual" / "award_2026_12_08"
DEFAULT_OUTPUT = ROOT / "output" / "reproduced_2026_12_08"


def read_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def reviewed_input(filename, expected_digest):
    path = SNAPSHOT / filename
    if hashlib.sha256(path.read_bytes()).hexdigest() != expected_digest:
        raise ValueError(f"Saved worksheet values changed in {filename}")
    return read_rows(path)


def paper_digest(rows):
    fields = ("rank", "doi", "title", "gs", "openalex", "s2", "crossref")
    values = [[row[field] for field in fields] + [row["authors"].replace("; ", ", ")] for row in rows]
    encoded = json.dumps(values, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def reproduce(directory):
    proof = json.loads((SNAPSHOT / "workbook_checks.json").read_text(encoding="utf-8"))
    pids = award_papers.replay(directory)
    all_papers = read_rows(directory / "citations.csv")
    top = read_rows(directory / "candidates_top10.csv")
    if paper_digest(all_papers) != proof["all_papers_sha256"] or paper_digest(top) != proof["top10_sha256"]:
        raise ValueError("Recomputed titles, counts, ranks or authors differ from the workbook.")

    authors = read_rows(directory / "candidate_authors.csv")
    affiliations = reviewed_input("reviewed_affiliations.csv", proof["affiliations_sha256"])
    by_author = {row["author"]: row for row in authors}
    if len(affiliations) != len(authors) or {r["Nominee author"] for r in affiliations} != set(by_author):
        raise ValueError("The reviewed affiliations and the recomputed nominee authors differ.")
    for row in affiliations:
        author = by_author[row["Nominee author"]]
        if set(row["Paper rank"].split(", ")) != set(author["candidate_paper_ranks"].split("; ")):
            raise ValueError(f"Nominee paper ranks differ for {author['author']}.")
        row["DBLP PID"] = author["pid"]
    award_papers.write_csv(directory / "author_affiliations.csv", affiliations)

    members = reviewed_input("reviewed_committee.csv", proof["committee_sha256"])
    nominees = [{"pid": author["pid"], "name": author["author"]} for author in authors]
    audits, pairs = award_committee.verify_committee(SNAPSHOT, members, nominees)
    memberships = award_committee.read_pc_memberships(SNAPSHOT)
    if len({(p["member_pid"], p["nominee_pid"]) for p in pairs}) != len(members) * len(pids):
        raise ValueError("The reviewed committee check is missing candidate-author comparisons.")

    pool, ranked = award_selection.select_committee(SNAPSHOT, pids)
    identity_order = "\n".join(r["pid"] for r in ranked).encode("utf-8")
    if hashlib.sha256(identity_order).hexdigest() != proof["ranked_committee_pids_sha256"]:
        raise ValueError("The ranked committee differs from the archived December 7 selection.")
    award_papers.write_csv(directory / "committee_assessed.csv", pool)
    award_papers.write_csv(directory / "committee_ranked.csv", ranked)
    award_papers.write_csv(directory / "committee_reviewed.csv", members)
    award_papers.write_csv(directory / "committee_evidence.csv", audits)
    award_papers.write_csv(directory / "committee_coauthor_pairs.csv", pairs)
    award_papers.write_csv(directory / "pc_memberships.csv", memberships)

    lines = [
        f"{len(all_papers)} FSE 2017 research papers. All ranks, citation counts and author lists match the workbook.",
        f"{len(top)} candidate papers and {len(pids)} distinct authors.",
        f"{len(memberships)} memberships across {len({(m['conference'], m['year']) for m in memberships})} research-track PCs "
        f"({len({m['person_key'] for m in memberships})} distinct profiles).",
        f"{len(members)} reviewed committee members from the workbook.",
        f"{len(pool)} PC members assessed, {sum(bool(r['eligible']) for r in pool)} eligible under the recorded rules. "
        f"The {len(ranked)} ranked names match the December 7 selection in order. "
        f"{len({r['pid'] for r in ranked} & {r['member_pid'] for r in audits})} also appear in the reviewed list.",
        f"{len(pairs)} reviewed member-author comparisons. "
        f"{sum(bool(p['shared_works']) or p['self_match'] for p in pairs)} pairs with shared DBLP works or the same identity.",
        f"{sum(bool(r['Publicly reported affiliation']) for r in affiliations)} of {len(authors)} nominee affiliations recorded. "
        "Conflict declarations are pending for all reviewed members in the workbook.",
    ]
    for row in audits:
        if row["differences"]:
            lines.append(f"{row['member']} — {row['differences']}. "
                         f"Archived DBLP works: {row['dblp_works_checked']}. Workbook: {row['workbook_dblp_works_checked']}.")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="destination directory for replay results")
    destination = parser.parse_args().output.resolve()
    destination.mkdir(parents=True, exist_ok=True)
    # Validate the complete run before publishing any tables. Repeated runs
    # replace only their own generated files in the requested directory.
    with tempfile.TemporaryDirectory(dir=destination) as tmp:
        stage = Path(tmp)
        summary = reproduce(stage)
        (stage / "verification.txt").write_text(summary + "\n", encoding="utf-8")
        for result in sorted(stage.iterdir()):
            result.replace(destination / result.name)
    print(f"{summary}\nResults in {destination}")


if __name__ == "__main__":
    main()
