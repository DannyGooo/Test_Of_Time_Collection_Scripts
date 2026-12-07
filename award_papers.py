"""Replay the FSE 2017 paper and citation tables from the 8 December 2026 snapshot."""

import csv
import io
import json
from pathlib import Path
from zipfile import ZipFile

from fse_tot import parse_toc_html


SOURCES = Path(__file__).resolve().parent / "manual" / "award_2026_12_08" / "paper_sources.zip"


def write_csv(path, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def count(value):
    if type(value) is not int or value < 0:
        raise ValueError(f"Invalid citation count in archived record: {value!r}")
    return value


def replay(output_dir):
    """Rebuild four CSVs and return the ten candidate papers' distinct author PIDs."""
    output_dir = Path(output_dir)
    with ZipFile(SOURCES) as archive:
        papers, _ = parse_toc_html(archive.read("dblp_fse2017.html").decode("utf-8"), r"^Research Papers$")
        dois = [paper["doi"] for paper in papers]
        if len(dois) != 72 or len(set(dois)) != 72 or not all(dois):
            raise ValueError("Expected 72 distinct DOIs in the DBLP Research Papers section.")

        spreadsheet = archive.read("gs_citations.csv").decode("utf-8-sig")
        scholar = list(csv.DictReader(io.StringIO(spreadsheet)))
        by_doi = {row["doi"]: row for row in scholar}
        if len(scholar) != 72 or set(by_doi) != set(dois):
            raise ValueError("Google Scholar and DBLP DOI sets differ.")

        openalex = {}
        for name in ("openalex/1.json", "openalex/2.json"):
            for work in json.loads(archive.read(name))["results"]:
                doi = work["doi"].lower().split("doi.org/", 1)[1]
                # The collection script selects the largest count when OpenAlex
                # returns several records for the same DOI.
                if doi not in openalex or work["cited_by_count"] > openalex[doi]["cited_by_count"]:
                    openalex[doi] = work
        if set(openalex) != set(dois):
            raise ValueError("OpenAlex and DBLP DOI sets differ.")

        # A Semantic Scholar batch response is ordered and has no per-item DOI.
        request_ids = json.loads(archive.read("s2/request.json"))["ids"]
        response = json.loads(archive.read("s2/response.json"))
        if request_ids != ["DOI:" + doi for doi in dois] or len(response) != len(dois):
            raise ValueError("Semantic Scholar batch does not match the archived DOI list.")

        bibliography, citations = [], []
        for paper, s2 in zip(papers, response):
            doi = paper["doi"]
            gs = by_doi[doi]
            crossref = json.loads(archive.read("crossref/" + doi + ".json"))["message"]
            if crossref["DOI"].lower() != doi or gs["title"] != paper["title"]:
                raise ValueError(f"Archived citation evidence disagrees with DBLP for {doi}.")
            metadata = {
                "doi": doi,
                "title": paper["title"],
                "authors": "; ".join(a["name"] for a in paper["authors"]),
                "pages": paper["pages"],
                "section": paper["section"],
                "dblp_key": paper["dblp_key"],
            }
            bibliography.append(metadata)
            citations.append({
                "rank": None, **metadata, "gs": count(int(gs["gs_citations"])),
                "openalex": count(openalex[doi]["cited_by_count"]),
                "s2": None if s2 is None else count(s2["citationCount"]),
                "crossref": count(crossref["is-referenced-by-count"]),
                "gs_source": gs["source"], "snapshot_date": gs["source_date"],
                "openalex_url": openalex[doi]["id"],
                "s2_url": "" if s2 is None else "https://www.semanticscholar.org/paper/" + s2["paperId"],
                "crossref_url": "https://api.crossref.org/works/" + doi,
            })

    # Same Google Scholar tie-break as rank_papers(), independent of live config.json.
    def rank_key(row):
        return row["gs"], max(row["openalex"], row["s2"] or 0, row["crossref"])

    citations.sort(key=rank_key, reverse=True)
    if [r["doi"] for r in citations] != [r["doi"] for r in scholar]:
        raise ValueError("Recomputed ranks differ from the workbook's All papers order.")
    for rank, row in enumerate(citations, 1):
        row["rank"] = rank

    authors = {}
    paper_authors = {p["doi"]: p["authors"] for p in papers}
    for row in citations[:10]:
        for author in paper_authors[row["doi"]]:
            pid = author["pid"]
            entry = authors.setdefault(pid, {
                "author": author["name"], "pid": pid, "candidate_paper_ranks": [],
                "dblp_url": f"https://dblp.org/pid/{pid}.html",
            })
            entry["candidate_paper_ranks"].append(row["rank"])
    if "" in authors or len(authors) != 41:
        raise ValueError("Expected 41 distinct nominee DBLP PIDs.")
    author_rows = sorted(authors.values(), key=lambda a: (a["candidate_paper_ranks"][0], a["author"]))
    for author in author_rows:
        author["candidate_paper_ranks"] = "; ".join(map(str, author["candidate_paper_ranks"]))

    output_dir.mkdir(parents=True, exist_ok=True)
    write_csv(output_dir / "papers.csv", bibliography)
    write_csv(output_dir / "citations.csv", citations)
    write_csv(output_dir / "candidates_top10.csv", citations[:10])
    write_csv(output_dir / "candidate_authors.csv", author_rows)
    return set(authors)
