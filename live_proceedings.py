"""Collect the FSE 2017 research track from the live conference program and bibliographic services."""

from html import unescape
from html.parser import HTMLParser
import json
import re
import sys
import unicodedata
from urllib.parse import unquote, urlencode, urlsplit


PROGRAM_URL = "https://esec-fse17.uni-paderborn.de/program_research_track.php.html"
SPARQL = "https://sparql.dblp.org/sparql"
CROSSREF = "https://api.crossref.org/works?" + urlencode({
    "filter": "container-title:Proceedings of the 2017 11th Joint Meeting on Foundations of Software Engineering,"
              "type:proceedings-article",
    "rows": 1000, "select": "DOI,title,page,author",
})
TRACK = "Research Papers"
PAPER_COUNT = 72
DOI = re.compile(r"10\.1145/3106237\.\d+", re.I)

GRAPH_QUERY = """PREFIX dblp: <https://dblp.org/rdf/schema#>
SELECT DISTINCT ?pub ?doi ?title ?pages ?name ?person ?ordinal ?count WHERE {
  ?pub dblp:publishedAsPartOf <https://dblp.org/rec/conf/sigsoft/2017> ;
       dblp:doi ?doi ; dblp:title ?title ; dblp:pagination ?pages ;
       dblp:numberOfCreators ?count ; dblp:hasSignature ?signature .
  ?signature a dblp:AuthorSignature ; dblp:signatureCreator ?person ;
             dblp:signatureDblpName ?name ; dblp:signatureOrdinal ?ordinal .
} LIMIT 10001"""


def _title_key(value):
    return "".join(c for c in unicodedata.normalize("NFKD", value).lower() if c.isalnum())


def _proceedings_doi(value):
    value = unquote(value.strip())
    if "://" in value:
        url = urlsplit(value)
        if url.hostname not in ("doi.org", "dx.doi.org", "dl.acm.org"):
            return ""
        value = url.path.lstrip("/")
        if url.hostname == "dl.acm.org":
            value = re.sub(r"^doi/(?:abs/|full/)?", "", value)
    return value.lower() if DOI.fullmatch(value) else ""


class _Program(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.header = None
        self.in_track = False
        self.link_text = None
        self.link_doi = ""
        self.dois = set()

    def handle_starttag(self, tag, attrs):
        if tag == "h2":
            self.in_track = False
            self.header = []
        if self.in_track and tag == "a":
            self.link_doi = _proceedings_doi(dict(attrs).get("href") or "")
            self.link_text = []

    def handle_data(self, text):
        if self.header is not None:
            self.header.append(text)
        elif self.link_text is not None:
            self.link_text.append(text)

    def handle_endtag(self, tag):
        if tag == "a" and self.link_text is not None:
            if self.link_doi and _title_key("".join(self.link_text)) == "publishersversion":
                self.dois.add(self.link_doi)
            self.link_text = None
        if tag == "h2" and self.header is not None:
            self.in_track = _title_key("".join(self.header)) == _title_key(TRACK)
            self.header = None


def _from_graph(data, program_dois):
    rows = data["results"]["bindings"]
    if len(rows) >= 10001 or len(rows) != int(data.get("meta", {}).get("result-size-total", len(rows))):
        raise ValueError("The DBLP author-signature query was truncated.")
    records = {}
    for binding in rows:
        row = {k: v["value"] for k, v in binding.items()}
        doi = _proceedings_doi(row["doi"])
        if doi not in program_dois:
            continue
        pub = row["pub"]
        person = row["person"]
        if not pub.startswith("https://dblp.org/rec/conf/sigsoft/") or not person.startswith("https://dblp.org/pid/"):
            raise ValueError(f"Unexpected DBLP publication or author identifier for {doi}.")
        record = records.setdefault(doi, {
            "key": pub.split("/rec/", 1)[1], "title": row["title"].rstrip("."),
            "pages": row["pages"], "count": int(row["count"]), "by_position": {},
        })
        if pub != "https://dblp.org/rec/" + record["key"]:
            raise ValueError(f"More than one DBLP record has DOI {doi}.")
        name = row["name"].strip()
        author = {"name": re.sub(r"\s+\d{4}$", "", name), "dblp_name": name, "pid": person.split("/pid/", 1)[1]}
        index = int(row["ordinal"])
        if record["by_position"].setdefault(index, author) != author:
            raise ValueError(f"Conflicting authors in DBLP position {index} for {doi}.")
    for doi, record in records.items():
        by_position = record["by_position"]
        if set(by_position) != set(range(1, record["count"] + 1)):
            raise ValueError(f"Incomplete DBLP authors for {doi}.")
        yield {"doi": doi, "dblp_key": record["key"], "title": record["title"], "pages": record["pages"],
               "authors": [by_position[i] for i in sorted(by_position)], "bibliography_source": SPARQL}


def _crossref_paper(item, url):
    title = unescape(re.sub(r"<[^>]+>", "", item["title"][0])).strip().rstrip(".")
    authors = []
    for a in item.get("author", []):
        name = a.get("name") or " ".join(filter(None, (a.get("given"), a.get("family"))))
        authors.append({"name": name.strip(), "dblp_name": "", "pid": ""})
    return {"doi": _proceedings_doi(item["DOI"]), "dblp_key": "", "title": title,
            "pages": item.get("page", ""), "authors": authors, "bibliography_source": url}


def _store(selected, paper):
    doi = paper["doi"]
    if doi in selected or not paper["title"] or not paper["authors"] or not all(a["name"] for a in paper["authors"]):
        raise ValueError(f"Duplicate or incomplete bibliographic record for {doi}.")
    selected[doi] = dict(paper, section=TRACK, year="2017", membership_source=PROGRAM_URL)


def _request_json(fetch, url):
    try:
        return json.loads(fetch(url, headers={"Accept": "application/json"}, use_cache=False))
    except Exception as exc:
        # Both the standalone CLI and imported callers supply their own HTTP exceptions.
        raise ValueError(f"Could not retrieve bibliographic JSON from {url.split('?')[0]} ({exc})") from exc


def _metadata(fetch, program_dois):
    papers = {}
    graph_url = SPARQL + "?" + urlencode({"query": GRAPH_QUERY, "format": "json"})
    try:
        for paper in _from_graph(_request_json(fetch, graph_url), program_dois):
            _store(papers, paper)
    except (IndexError, KeyError, TypeError, ValueError) as exc:
        print(f"   Live DBLP graph unavailable or incomplete ({exc}).", file=sys.stderr)
        papers.clear()

    missing = program_dois - papers.keys()
    if missing:
        print(f"   Looking up {len(missing)} research papers in Crossref. "
              "DBLP author IDs for these records will be unknown.", file=sys.stderr)
        try:
            items = _request_json(fetch, CROSSREF)["message"]["items"]
            bulk = {}
            for item in items:
                if _proceedings_doi(item["DOI"]) in missing:
                    _store(bulk, _crossref_paper(item, CROSSREF))
            papers.update(bulk)
        except (IndexError, KeyError, TypeError, ValueError) as exc:
            print(f"   Crossref proceedings query incomplete ({exc}); fetching missing DOIs directly.", file=sys.stderr)
        for doi in sorted(program_dois - papers.keys()):
            url = "https://api.crossref.org/works/" + doi
            try:
                paper = _crossref_paper(_request_json(fetch, url)["message"], url)
            except (IndexError, KeyError, TypeError, ValueError) as exc:
                raise ValueError(f"Could not verify the live Crossref record for {doi}: {exc}") from exc
            if paper["doi"] != doi:
                raise ValueError(f"Crossref returned a different DOI for {doi}.")
            _store(papers, paper)
    return papers


def collect_live(fetch, section_regex):
    """Return 72 papers from new requests, retaining blank PIDs for Crossref-only authors."""
    if not re.search(section_regex, TRACK, re.I):
        raise ValueError(f"The alternative FSE 2017 source only covers the {TRACK} section.")
    program = _Program()
    program.feed(fetch(PROGRAM_URL, use_cache=False))
    program.close()
    if len(program.dois) != PAPER_COUNT:
        raise ValueError(f"Expected {PAPER_COUNT} distinct proceedings DOIs linked as Publisher's Version "
                         f"in the official research track; found {len(program.dois)} at {PROGRAM_URL}.")
    papers = _metadata(fetch, program.dois)
    if set(papers) != program.dois:
        raise ValueError("Bibliographic records do not cover the exact set of official research-track DOIs.")
    def page_order(paper):
        start = re.match(r"\d+", paper["pages"])
        return (int(start[0]) if start else float("inf"), paper["doi"])
    return sorted(papers.values(), key=page_order)
