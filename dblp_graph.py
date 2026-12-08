"""Batch author data through DBLP's public SPARQL endpoint."""
import json
import re

import fse_tot as f


URL = "https://sparql.dblp.org/sparql"
SCHEMA = "https://dblp.org/rdf/schema#"
PERSON = "https://dblp.org/pid/"
PUBLICATION = "https://dblp.org/rec/"
PID = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z")


class Truncated(ValueError):
    pass


def pid_from_iri(uri):
    pid = uri[len(PERSON):] if uri.startswith(PERSON) else ""
    return pid if PID.fullmatch(pid) else ""


def person_values(pids):
    return " ".join("<" + PERSON + pid + ">" for pid in pids if PID.fullmatch(pid))


def query_rows(query, limit):
    body = ("PREFIX dblp: <%s>\n%s\nLIMIT %d" % (SCHEMA, query, limit)).encode("utf-8")

    def parse(text):
        try:
            obj = json.loads(text)
            rows = obj["results"]["bindings"]
            if not isinstance(rows, list):
                raise ValueError("Missing bindings.")
            total = int(obj.get("meta", {}).get("result-size-total", len(rows)))
            if len(rows) >= limit or total != len(rows):
                raise Truncated("DBLP did not return the complete result set.")
            return [{name: item["value"] for name, item in row.items()} for row in rows]
        except Truncated:
            raise
        except (KeyError, ValueError, TypeError, AttributeError) as error:
            raise ValueError("Expected DBLP SPARQL result bindings.") from error

    def validate(text):
        try:
            parse(text)
        except Truncated:
            raise
        except ValueError as error:
            return str(error)
        return None

    return parse(f.fetch(URL, headers={"Accept": "application/sparql-results+json",
                                      "Content-Type": "application/sparql-query"},
                         data=body, bad=validate, retries=2))


def batches(values, build_query, *, size, limit, label):
    values = sorted(set(values))

    def get(chunk):
        try:
            yield from query_rows(build_query(chunk), limit)
        except Truncated:
            if len(chunk) < 2:
                f.log("   DBLP graph %s incomplete for %s." % (label, chunk[0]))
                return
            mid = len(chunk) // 2
            yield from get(chunk[:mid])
            yield from get(chunk[mid:])

    for start in range(0, len(values), size):
        try:
            yield from get(values[start:start + size])
        except (f.FetchError, ValueError) as error:
            f.log("   DBLP graph %s unavailable (%s)." % (label, error))
            break
        if len(values) > size:
            f.log("   DBLP graph %s: %d/%d inputs checked." % (label, min(start + size, len(values)), len(values)))


def publication_query(pids):
    return """SELECT ?person ?pub ?year ?author ?authorName WHERE {
        VALUES ?person { %s }
        ?pub dblp:createdBy ?person .
        OPTIONAL { ?pub dblp:yearOfPublication ?year }
        OPTIONAL {
          ?pub dblp:authoredBy ?person, ?author .
          OPTIONAL { ?author dblp:primaryCreatorName ?authorName }
        }
    }""" % person_values(pids)


def affiliation_query(pids):
    return """SELECT ?person ?name ?institution ?raw ?primary WHERE {
        VALUES ?person { %s }
        ?person dblp:primaryCreatorName ?name .
        OPTIONAL {
          ?person dblp:hasAffiliation ?affiliation .
          OPTIONAL { ?affiliation dblp:affiliationInstitution/dblp:primaryInstitutionName ?institution }
          OPTIONAL { ?affiliation dblp:affiliationInstitutionRawString ?raw }
          OPTIONAL { ?affiliation a ?primary . FILTER (?primary = dblp:PrimaryAffiliation) }
        }
    }""" % person_values(pids)


def affiliations(pids):
    records = {}
    for row in batches([p for p in pids if PID.fullmatch(p)], affiliation_query, size=40, limit=2001, label="affiliations"):
        pid = pid_from_iri(row.get("person", ""))
        if not pid:
            continue
        record = records.setdefault(pid, {"affiliations": set(), "past_affiliations": set(), "name": ""})
        if row.get("name"):
            record["name"] = f.clean_person(row["name"])
        name = (row.get("raw") or row.get("institution") or "").strip()
        if name:
            field = "affiliations" if row.get("primary") == SCHEMA + "PrimaryAffiliation" else "past_affiliations"
            record[field].add(name)
    for record in records.values():
        record["past_affiliations"] = sorted(record["past_affiliations"] - record["affiliations"])
        record["affiliations"] = sorted(record["affiliations"])
    return records


def people(pids):
    """Return the same publication/affiliation shape as the author XML reader."""
    selected = {pid for pid in pids if PID.fullmatch(pid)}
    by_pid = {}
    for row in batches(selected, publication_query, size=10, limit=20001, label="publication histories"):
        pid, pub = pid_from_iri(row.get("person", "")), row.get("pub", "")
        if pid not in selected or not pub.startswith(PUBLICATION):
            continue
        key = pub[len(PUBLICATION):]
        year = row.get("year", "")
        record = by_pid.setdefault(pid, {}).setdefault(key, {"key": key, "year": 0, "authors": {}})
        if year.isdigit():
            record["year"] = max(record["year"], int(year))
        coauthor = pid_from_iri(row.get("author", ""))
        if coauthor:
            record["authors"][coauthor] = f.clean_person(row.get("authorName", ""))
    info = affiliations(by_pid)
    results = {}
    for pid, pats in by_pid.items():
        records = []
        for rec in pats.values():
            rec["authors"] = [(name, coauthor) for coauthor, name in sorted(rec["authors"].items())]
            records.append(rec)
        results[pid] = {"pid": pid, "name": "", "affiliations": [], "past_affiliations": [],
                        **info.get(pid, {}), "pubs": records, "source": URL}
    return results


def name_query(names):
    # JSON string escaping is valid for the double-quoted SPARQL string literals here.
    return """SELECT ?query ?person WHERE {
        VALUES ?query { %s }
        ?person dblp:creatorName ?query .
    }""" % " ".join(json.dumps(name, ensure_ascii=False) for name in names)


def find_authors(people_to_resolve):
    """Resolve exact DBLP names/aliases and require a unique affiliation tie-break."""
    group = {}
    for row in batches([item["name"] for item in people_to_resolve], name_query, size=40, limit=2501, label="author lookup"):
        pid = pid_from_iri(row.get("person", ""))
        if pid and row.get("query"):
            group.setdefault(row["query"], set()).add(pid)
    homonyms = {pid for ids in group.values() if len(ids) > 1 for pid in ids}
    info = affiliations(homonyms) if homonyms else {}
    found = {}
    for item in people_to_resolve:
        name = item["name"]
        hits = group.get(name, set())
        if len(hits) == 1:
            found[name] = (next(iter(hits)), "exact")
        elif len(hits) > 1:
            wanted = f.norm_insts(item.get("affiliation") or "")
            matches = [pid for pid in hits if f.inst_overlap(wanted, f.norm_insts(" ; ".join(
                info.get(pid, {}).get("affiliations", []))))]
            found[name] = (matches[0], "affiliation") if len(matches) == 1 else ("", "ambiguous")
    return found
