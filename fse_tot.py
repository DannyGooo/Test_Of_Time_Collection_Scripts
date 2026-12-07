#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
FSE 2027 Test-of-Time Award helper  (backup pipeline)
=====================================================

Steps (each one caches what it downloads, so re-running is cheap and resumable):

  papers      FSE 2017 "Research Papers" from DBLP
  citations   citation counts: Google Scholar + OpenAlex + Semantic Scholar + Crossref
  candidates  top-N papers by citations, with all their authors + affiliations
  pc          ICSE/FSE/ASE research-track PC members of the last three years (conf.researchr.org)
  committee   10-15 mid-career/senior PC members without conflicts with candidate authors
  all         everything above, in order

Google Scholar uses your normal browser with count entry or saved-HTML import.
The default workflow uses the Python 3.8+ standard library (see README.md).

    python3 fse_tot.py all
    python3 fse_tot.py citations --gs-top 30      # only query Google Scholar for the 30 best papers
    python3 fse_tot.py committee --size 15

See README.md for details, manual fallbacks and caveats.
"""
import argparse
import csv
import difflib
import hashlib
import html
import json
import math
import os
import random
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from html.entities import name2codepoint
from html.parser import HTMLParser

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE_DIR = os.path.join(HERE, "cache")
OUT_DIR = os.path.join(HERE, "output")
MANUAL_DIR = os.path.join(HERE, "manual")

# --------------------------------------------------------------------------- #
# Configuration (override any key in config.json next to this script)
# --------------------------------------------------------------------------- #
DEFAULT_CONFIG = {
    "contact_email": "",                 # put your e-mail here: OpenAlex/Crossref/DBLP "polite pool"
    "award_year": 2027,
    "dblp_toc": "db/conf/sigsoft/fse2017",
    "dblp_section_regex": r"research\s+papers",
    "expected_paper_count": 72,          # FSE 2017 accepted 72 research papers; only used for a sanity warning
    "top_n": 10,
    "rank_by": "auto",                   # auto | gs | openalex | s2 | crossref | max
    "pc_conferences": ["icse", "fse", "ase"],
    "pc_years": [2024, 2025, 2026],
    # Explicit committee pages (full URLs). If a "conf-year" key is present, auto-discovery is skipped for it.
    "pc_urls": {},
    "coauthor_since": 2022,              # co-authorship with a candidate author in/after this year = conflict
    "mid_career_years": 12,              # years since first DBLP publication
    "senior_years": 18,
    "min_pc_services": 2,                # must have served on >= this many of the (conf, year) PCs
    "max_dblp_lookups": 300,             # seniority look-ups (2 DBLP requests each)
    "committee_size": 15,
    "reserve_size": 15,
    "max_country_share": 0.34,           # diversity: at most this share of the committee from one country
    "exclude_names": ["Yonghui Liu"],    # the award chair, FSE 2027 PC/general chairs, ...
    "core_venue_prefixes": ["conf/icse/", "conf/sigsoft/", "conf/kbse/", "conf/issta/",
                            "journals/tse/", "journals/tosem/", "journals/pacmse/", "journals/ese/"],
    "gs_delay_seconds": [12, 25],        # random pause between Google Scholar queries
}


def load_config():
    cfg = dict(DEFAULT_CONFIG)
    path = os.path.join(HERE, "config.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            user = json.load(f)
        cfg.update({k: v for k, v in user.items() if not k.startswith("_")})
    return cfg


CFG = load_config()
OFFLINE = False
REFRESH = False


def log(*a):
    print(*a, file=sys.stderr, flush=True)


# --------------------------------------------------------------------------- #
# Text normalisation helpers
# --------------------------------------------------------------------------- #
def strip_accents(s):
    s = s.replace("ß", "ss").replace("ø", "o").replace("Ø", "O").replace("ł", "l").replace("đ", "d")
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def clean_person(name):
    """DBLP homonym suffix ('Wei Li 0001') and extra whitespace removed."""
    return re.sub(r"\s+\d{4}$", "", re.sub(r"\s+", " ", name or "").strip())


def norm_name(name):
    s = strip_accents(clean_person(name)).lower()
    s = re.sub(r"[^a-z0-9 ]+", " ", s.replace("-", " "))
    return re.sub(r"\s+", " ", s).strip()


def name_keys(name):
    """Keys used to match the same person across sources (full name, and without middle initials)."""
    full = norm_name(name)
    toks = full.split()
    keys = {full}
    if len(toks) > 2:
        no_initials = [t for i, t in enumerate(toks) if len(t) > 1 or i in (0, len(toks) - 1)]
        keys.add(" ".join(no_initials))
    keys.discard("")
    return keys


def norm_title(t):
    t = strip_accents(html.unescape(t or "")).lower()
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", t)).strip()


def norm_insts(aff):
    """Affiliation string -> set of normalised institution names."""
    out = set()
    for part in re.split(r"\s*[&/;|]\s*", aff or ""):
        s = strip_accents(html.unescape(part)).lower()
        s = re.sub(r"\(.*?\)", " ", s)
        m = re.match(r"\s*(university of california)\s*,\s*([a-z ]+)", s)
        s = (m.group(1) + " " + m.group(2).split(",")[0]) if m else s.split(",")[0]
        s = re.sub(r"[^a-z0-9 ]+", " ", s)
        s = re.sub(r"\b(the|usa|china|uk)\b", " ", s)
        s = re.sub(r"\s+", " ", s).strip()
        if len(s) >= 3:
            out.add(s)
    return out


def inst_overlap(a_set, b_set):
    for a in a_set:
        for b in b_set:
            if a == b:
                return a
            short, long_ = (a, b) if len(a) <= len(b) else (b, a)
            if len(short) >= 8 and re.search(r"(^| )" + re.escape(short) + r"( |$)", long_):
                return short
    return ""


# --------------------------------------------------------------------------- #
# HTTP with on-disk cache, politeness delays, retries and a curl fallback
# --------------------------------------------------------------------------- #
BROWSER_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
_last_hit = {}
HOST_DELAY = {"dblp.org": 1.5, "api.semanticscholar.org": 3.0, "conf.researchr.org": 1.0,
              "api.openalex.org": 0.3, "api.crossref.org": 0.3, "serpapi.com": 1.0}


class FetchError(Exception):
    pass


def bot_ua():
    mail = CFG.get("contact_email") or "unknown"
    return "fse-tot-award-script/1.0 (academic use; mailto:%s)" % mail


def _cache_path(key):
    return os.path.join(CACHE_DIR, hashlib.sha1(key.encode("utf-8")).hexdigest() + ".txt")


def _curl(url, headers, data):
    if not shutil.which("curl"):
        raise FetchError("SSL problem and curl not available")
    cmd = ["curl", "-sS", "-L", "--max-time", "60", "-w", "\n%{http_code}"]
    for k, v in headers.items():
        cmd += ["-H", "%s: %s" % (k, v)]
    if data is not None:
        cmd += ["--data-binary", data.decode("utf-8")]
    cmd.append(url)
    p = subprocess.run(cmd, capture_output=True)
    if p.returncode != 0:
        raise FetchError("curl failed: " + p.stderr.decode("utf-8", "replace")[:200])
    body, _, code = p.stdout.decode("utf-8", "replace").rpartition("\n")
    return int(code or 0), body, {}


def _urlopen(url, headers, data):
    req = urllib.request.Request(url, data=data, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read().decode("utf-8", "replace"), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace"), dict(e.headers or {})
    except urllib.error.URLError as e:
        if isinstance(e.reason, ssl.SSLError) or "CERTIFICATE" in str(e).upper():
            return _curl(url, headers, data)      # python.org builds on macOS often lack CA certs
        raise FetchError(str(e))
    except (TimeoutError, ConnectionError, OSError) as e:
        raise FetchError(str(e))


def fetch(url, *, headers=None, data=None, cache_key=None, use_cache=True, retries=4, bad=None):
    """GET/POST with cache. `bad(body)` may return a reason string to reject (and not cache) a response."""
    key = cache_key or (url + ("|" + hashlib.sha1(data).hexdigest() if data else ""))
    path = _cache_path(key)
    if use_cache and not REFRESH and os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return f.read()
    if OFFLINE:
        raise FetchError("offline and not cached: " + url)
    host = urllib.parse.urlparse(url).netloc
    hdrs = {"User-Agent": bot_ua(), "Accept": "*/*"}
    hdrs.update(headers or {})
    last = ""
    for attempt in range(retries):
        wait = HOST_DELAY.get(host, 1.0) - (time.time() - _last_hit.get(host, 0))
        if wait > 0:
            time.sleep(wait)
        try:
            status, body, rh = _urlopen(url, hdrs, data)
        except FetchError as e:
            status, body, rh, last = 0, "", {}, str(e)
        _last_hit[host] = time.time()
        if status == 200:
            reason = bad(body) if bad else None
            if reason:
                raise FetchError("%s: %s" % (reason, url))
            os.makedirs(CACHE_DIR, exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write(body)
            return body
        if status == 404:
            raise FetchError("HTTP 404: " + url)
        last = last or "HTTP %s" % status
        if status in (429, 500, 502, 503, 504, 0):
            ra = rh.get("Retry-After") or rh.get("retry-after") or ""
            pause = min(int(ra), 180) if ra.isdigit() else 5 * (2 ** attempt)
            log("   %s from %s - retrying in %ss" % (last, host, pause))
            if attempt < retries - 1:
                time.sleep(pause)
            continue
        break
    raise FetchError("%s: %s" % (last or "failed", url))


def manual_file(*names):
    for n in names:
        p = os.path.join(MANUAL_DIR, n)
        if os.path.exists(p):
            with open(p, encoding="utf-8", errors="replace") as f:
                return p, f.read()
    return None, None


# --------------------------------------------------------------------------- #
# CSV / JSON output helpers
# --------------------------------------------------------------------------- #
def write_csv(name, rows, fields):
    os.makedirs(OUT_DIR, exist_ok=True)
    path = os.path.join(OUT_DIR, name)
    with open(path, "w", newline="", encoding="utf-8-sig") as f:      # BOM so Excel opens UTF-8 correctly
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: ("; ".join(map(str, v)) if isinstance(v, (list, tuple, set)) else v)
                        for k, v in r.items()})
    log("   wrote", os.path.relpath(path, HERE), "(%d rows)" % len(rows))
    return path


def save_json(name, obj):
    os.makedirs(OUT_DIR, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix="." + name, dir=OUT_DIR)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporary, os.path.join(OUT_DIR, name))
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def load_json(name, needed_step):
    path = os.path.join(OUT_DIR, name)
    if not os.path.exists(path):
        sys.exit("Missing %s - run `python3 fse_tot.py %s` first." % (name, needed_step))
    with open(path, encoding="utf-8") as f:
        return json.load(f)


# --------------------------------------------------------------------------- #
# DBLP
# --------------------------------------------------------------------------- #
def _xml_root(text):
    """Parse DBLP XML; named HTML entities (&uuml;) are converted first because there is no DTD."""
    def ent(m):
        n = m.group(1)
        if n in ("amp", "lt", "gt", "quot", "apos"):
            return m.group(0)
        return chr(name2codepoint[n]) if n in name2codepoint else m.group(0)
    text = re.sub(r"&([A-Za-z][A-Za-z0-9]*);", ent, text)
    text = re.sub(r"<!DOCTYPE[^>]*>", "", text)
    return ET.fromstring(text.encode("utf-8"))


def _not_dblp(body):
    if "Anubis" in body[:3000] or "Oh noes" in body[:3000]:
        return "DBLP bot protection page"
    return None


def _pub_from_xml(pub, section):
    authors = [{"name": clean_person("".join(a.itertext())), "dblp_name": "".join(a.itertext()).strip(),
                "pid": a.get("pid", "")} for a in pub.findall("author")]
    doi = ""
    for ee in pub.findall("ee"):
        m = re.search(r"doi\.org/(10\.[^\s]+)", "".join(ee.itertext()))
        if m:
            doi = m.group(1).lower()
            break
    title = re.sub(r"\s+", " ", "".join(pub.find("title").itertext())).strip().rstrip(".")
    return {"dblp_key": pub.get("key", ""), "title": title, "authors": authors, "doi": doi,
            "pages": (pub.findtext("pages") or ""), "year": pub.findtext("year") or "", "section": section}


def parse_toc_xml(text, section_re):
    root = _xml_root(text)
    papers, headers, active, level, section = [], [], False, 0, ""
    for el in root.iter():
        if re.fullmatch(r"h[1-6]", el.tag):
            lv, txt = int(el.tag[1]), re.sub(r"\s+", " ", "".join(el.itertext())).strip()
            headers.append("%s: %s" % (el.tag, txt))
            if re.search(section_re, txt, re.I):
                active, level, section = True, lv, txt
            elif active and lv <= level:
                active = False
        elif el.tag == "inproceedings" and active:
            papers.append(_pub_from_xml(el, section))
    return papers, headers


def parse_toc_html(text, section_re):
    papers, headers, active, level, section = [], [], False, 0, ""
    pat = re.compile(r'<h([1-6])[^>]*>(.*?)</h\1>|<li class="entry inproceedings[^"]*" id="([^"]+)"', re.S)
    ms = list(pat.finditer(text))
    for i, m in enumerate(ms):
        if m.group(1):
            lv, txt = int(m.group(1)), html.unescape(re.sub(r"<[^>]+>", "", m.group(2))).strip()
            headers.append("h%d: %s" % (lv, txt))
            if re.search(section_re, txt, re.I):
                active, level, section = True, lv, txt
            elif active and lv <= level:
                active = False
            continue
        if not active:
            continue
        seg = text[m.start(): ms[i + 1].start() if i + 1 < len(ms) else len(text)]
        authors = []
        for am in re.finditer(r'itemprop="author".*?href="https://dblp\.org/pid/([^"]+?)\.html".*?'
                              r'itemprop="name"[^>]*>([^<]+)<', seg, re.S):
            nm = html.unescape(am.group(2))
            authors.append({"name": clean_person(nm), "dblp_name": nm.strip(), "pid": am.group(1)})
        tm = re.search(r'<span class="title" itemprop="name">(.*?)</span>', seg, re.S)
        dm = re.search(r'href="https://doi\.org/(10\.[^"]+)"', seg)
        pm = re.search(r'itemprop="pagination">([^<]+)<', seg)
        papers.append({"dblp_key": m.group(3),
                       "title": html.unescape(re.sub(r"<[^>]+>", "", tm.group(1))).strip().rstrip(".") if tm else "",
                       "authors": authors, "doi": dm.group(1).lower() if dm else "",
                       "pages": pm.group(1) if pm else "", "year": "", "section": section})
    return papers, headers


def archived_proceedings(toc):
    """Recover the archived FSE 2017 table of contents after a failed download."""
    if toc != "db/conf/sigsoft/fse2017":
        return None, None
    original = os.path.join(HERE, "manual_original")
    html_path = os.path.join(original, "dblp_fse2017.html")
    if os.path.isfile(html_path):
        try:
            with open(html_path, encoding="utf-8") as stream:
                return html_path, stream.read()
        except (OSError, UnicodeDecodeError) as e:
            log("   Could not read archived proceedings from %s (%s)" % (html_path, e))
    for directory in (MANUAL_DIR, original):
        archive = os.path.join(directory, "award_2026_12_08", "paper_sources.zip")
        if os.path.isfile(archive):
            try:
                with zipfile.ZipFile(archive) as source:
                    return archive + "!dblp_fse2017.html", source.read("dblp_fse2017.html").decode("utf-8")
            except (OSError, KeyError, zipfile.BadZipFile, UnicodeDecodeError) as e:
                log("   Could not read archived proceedings from %s (%s)" % (archive, e))
    return None, None


def step_papers(args):
    log("[1/5] FSE 2017 research papers from DBLP")
    if not REFRESH and os.path.exists(os.path.join(OUT_DIR, "papers.json")):
        papers = load_json("papers.json", "papers")
        if papers:
            log("   reusing output/papers.json (%d papers)" % len(papers))
            return papers
    toc, sec = CFG["dblp_toc"], CFG["dblp_section_regex"]
    base = os.path.basename(toc)
    path, text = manual_file("dblp_%s.xml" % base, "dblp_%s.html" % base)
    if path:
        log("   using manual file", path)
    else:
        try:
            text = fetch("https://dblp.org/%s.xml" % toc, bad=_not_dblp)
        except FetchError as e:
            log("   XML failed (%s); trying the HTML page" % e)
            try:
                text = fetch("https://dblp.org/%s.html" % toc, headers={"User-Agent": BROWSER_UA}, bad=_not_dblp)
            except FetchError as e2:
                path, text = archived_proceedings(toc)
                if not path:
                    sys.exit("Could not download the DBLP page (%s).\nFallback: open https://dblp.org/%s.html in your "
                             "browser, 'Save page as' (HTML only) to manual/dblp_%s.html and re-run." % (e2, toc, base))
                log("   HTML failed (%s); using archived DBLP proceedings from %s" % (e2, path))
    is_xml = text.lstrip().startswith("<?xml") or "<dblpcites" in text or "<bht" in text[:500]
    papers, headers = (parse_toc_xml if is_xml else parse_toc_html)(text, sec)
    papers = [p for p in papers if p["title"] and p["authors"]]
    if not papers:
        sys.exit("No papers found under a header matching /%s/. Headers on the page:\n  %s\n"
                 "Adjust dblp_section_regex in config.json." % (sec, "\n  ".join(headers) or "(none)"))
    exp = CFG.get("expected_paper_count")
    if exp and len(papers) != exp:
        log("   WARNING: found %d papers, expected %d - check output/papers.csv" % (len(papers), exp))
    for p in papers:
        p["n_pages"] = ""
        m = re.match(r"(\d+)-(\d+)$", p["pages"])
        if m:
            p["n_pages"] = int(m.group(2)) - int(m.group(1)) + 1
    save_json("papers.json", papers)
    write_csv("papers.csv", [dict(p, authors=[a["name"] for a in p["authors"]]) for p in papers],
              ["title", "authors", "doi", "pages", "n_pages", "section", "dblp_key"])
    return papers


# --------------------------------------------------------------------------- #
# Citations
# --------------------------------------------------------------------------- #
def _mailto():
    return CFG.get("contact_email") or ""


def openalex_works(dois, *, use_cache=True):
    out = {}
    key = os.environ.get("OPENALEX_API_KEY", "")
    for i in range(0, len(dois), 40):
        chunk = dois[i:i + 40]
        q = {"filter": "doi:" + "|".join(chunk), "per-page": "100",
             "select": "id,doi,title,cited_by_count,authorships"}
        if _mailto():
            q["mailto"] = _mailto()
        if key:
            q["api_key"] = key
        try:
            js = json.loads(fetch("https://api.openalex.org/works?" + urllib.parse.urlencode(q), use_cache=use_cache))
        except (FetchError, ValueError) as e:
            log("   OpenAlex batch failed:", e)
            continue
        for w in js.get("results", []):
            d = (w.get("doi") or "").lower().replace("https://doi.org/", "")
            if d and (d not in out or (w.get("cited_by_count") or 0) > (out[d].get("cited_by_count") or 0)):
                out[d] = w
    return out


def s2_counts(dois, *, use_cache=True):
    out = {}
    hdr = {"Content-Type": "application/json"}
    if os.environ.get("S2_API_KEY"):
        hdr["x-api-key"] = os.environ["S2_API_KEY"]
    for i in range(0, len(dois), 100):
        chunk = dois[i:i + 100]
        body = json.dumps({"ids": ["DOI:" + d for d in chunk]}).encode("utf-8")
        try:
            js = json.loads(fetch("https://api.semanticscholar.org/graph/v1/paper/batch?fields=citationCount,title",
                                  headers=hdr, data=body, retries=6, use_cache=use_cache))
        except (FetchError, ValueError) as e:
            log("   Semantic Scholar batch failed:", e)
            continue
        for d, rec in zip(chunk, js if isinstance(js, list) else []):
            if rec and rec.get("citationCount") is not None:
                out[d] = rec["citationCount"]
    return out


def crossref_counts(dois, *, use_cache=True):
    out = {}
    for n, d in enumerate(dois, 1):
        url = "https://api.crossref.org/works/" + urllib.parse.quote(d, safe="/")
        if _mailto():
            url += "?mailto=" + urllib.parse.quote(_mailto())
        try:
            out[d] = json.loads(fetch(url, use_cache=use_cache))["message"].get("is-referenced-by-count")
        except (FetchError, ValueError, KeyError) as e:
            log("   Crossref failed for %s: %s" % (d, e))
        if n % 20 == 0:
            log("   Crossref %d/%d" % (n, len(dois)))
    return out


class ScholarBlocked(Exception):
    pass


def gs_search_url(title):
    return "https://scholar.google.com/scholar?hl=en&as_sdt=0,5&q=" + urllib.parse.quote('"%s"' % title)


def _gs_parse(page, title):
    """-> (citations or None, matched_title). Looks for the result whose title matches."""
    want = norm_title(title)
    best = (None, "", 0.0)
    for block in re.split(r'<div class="gs_r gs_or', page)[1:]:
        tm = re.search(r'<h3 class="gs_rt"[^>]*>(.*?)</h3>', block, re.S)
        if not tm:
            continue
        got_raw = html.unescape(re.sub(r"<[^>]+>", "", tm.group(1)))
        got = norm_title(re.sub(r"^\s*(\[[A-Z]+\]\s*)+", "", got_raw))
        ratio = difflib.SequenceMatcher(None, want, got).ratio()
        if ratio < 0.85 and not (len(got) > 25 and (got in want or want in got)):
            continue
        cm = re.search(r">Cited by (\d+)<", block)
        cites = int(cm.group(1)) if cm else 0
        if ratio > best[2] or (ratio == best[2] and (best[0] or 0) < cites):
            best = (cites, got_raw.strip(), ratio)
    return best[0], best[1]


def _gs_block_reason(body):
    low = body.lower()
    if any(marker in low for marker in (
            "gs_captcha", "unusual traffic", "recaptcha", "not a robot",
            "verifying your request", "please wait while we verify your session")):
        return "Google Scholar returned a verification/CAPTCHA page instead of search results"
    return None


def gs_lookup(title, *, use_cache=True):
    """Google Scholar citation count for one title. Raises ScholarBlocked on CAPTCHA / rate limiting."""
    key = os.environ.get("SERPAPI_KEY", "")
    if key:
        url = "https://serpapi.com/search.json?" + urllib.parse.urlencode(
            {"engine": "google_scholar", "q": '"%s"' % title, "hl": "en", "api_key": key})
        js = json.loads(fetch(url, cache_key="serpapi|" + norm_title(title), use_cache=use_cache))
        want = norm_title(title)
        for r in js.get("organic_results", []):
            got = norm_title(r.get("title", ""))
            if difflib.SequenceMatcher(None, want, got).ratio() >= 0.85 or (len(got) > 25 and got in want):
                return (((r.get("inline_links") or {}).get("cited_by") or {}).get("total") or 0), "serpapi"
        return None, "serpapi:not_found"

    cache_key = "gs|" + norm_title(title)
    cached = use_cache and os.path.exists(_cache_path(cache_key)) and not REFRESH
    try:
        page = fetch(gs_search_url(title), cache_key=cache_key, retries=1, bad=_gs_block_reason, use_cache=use_cache,
                     headers={"User-Agent": BROWSER_UA, "Accept-Language": "en-US,en;q=0.9",
                              "Accept": "text/html,application/xhtml+xml"})
    except FetchError as e:
        raise ScholarBlocked(str(e))
    # fetch() returns cached bodies without validation; older runs may have
    # cached a verification page as a successful HTTP 200 response.
    reason = _gs_block_reason(page)
    if reason:
        raise ScholarBlocked(reason)
    if not cached:
        lo, hi = CFG["gs_delay_seconds"]
        time.sleep(random.uniform(lo, hi))
    cites, _ = _gs_parse(page, title)
    return cites, ("scholar" if cites is not None else "scholar:not_found")


def read_manual_gs():
    """manual/gs_citations.csv with columns doi (or title) and gs_citations overrides everything else."""
    path = os.path.join(MANUAL_DIR, "gs_citations.csv")
    out = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                v = (row.get("gs_citations") or "").replace(",", "").strip()
                if v.isdigit():
                    out[(row.get("doi") or "").strip().lower() or norm_title(row.get("title", ""))] = int(v)
        log("   manual/gs_citations.csv: %d values" % len(out))
    return out


def _alt(p):
    vals = [p.get(k) for k in ("openalex", "s2", "crossref") if isinstance(p.get(k), int)]
    return max(vals) if vals else -1


def rank_papers(papers, top_n):
    mode = CFG["rank_by"]
    have_gs = [p for p in papers if isinstance(p.get("gs"), int)]
    note = ""
    if mode == "auto":
        by_alt = sorted(papers, key=_alt, reverse=True)
        if len(have_gs) == len(papers):
            mode = "gs"
        elif len(have_gs) >= top_n and all(isinstance(p.get("gs"), int) for p in by_alt[:2 * top_n]):
            mode = "gs"
            note = ("Google Scholar counts are available for the %d best papers by the other sources (%d of %d "
                    "papers overall); papers without a Scholar count are ranked below them."
                    % (2 * top_n, len(have_gs), len(papers)))
        else:
            mode = "max"
            note = ("Google Scholar counts are incomplete (%d of %d papers) - ranking uses the maximum of "
                    "OpenAlex / Semantic Scholar / Crossref instead. Fill manual/gs_citations.csv or re-run "
                    "`citations` later, then re-run `candidates`." % (len(have_gs), len(papers)))
    keyf = {"gs": lambda p: (p["gs"] if isinstance(p.get("gs"), int) else -1, _alt(p)),
            "openalex": lambda p: (p.get("openalex") if isinstance(p.get("openalex"), int) else -1, _alt(p)),
            "s2": lambda p: (p.get("s2") if isinstance(p.get("s2"), int) else -1, _alt(p)),
            "crossref": lambda p: (p.get("crossref") if isinstance(p.get("crossref"), int) else -1, _alt(p)),
            "max": lambda p: (_alt(p), p["gs"] if isinstance(p.get("gs"), int) else -1)}[mode]
    ranked = sorted(papers, key=keyf, reverse=True)
    for i, p in enumerate(ranked, 1):
        p["rank"] = i
    return ranked, mode, note


CIT_FIELDS = ["rank", "title", "authors", "gs", "gs_source", "openalex", "s2", "crossref", "doi", "pages",
              "gs_url", "dblp_key", "gs_matched_title", "gs_matched_authors", "gs_cited_by_url", "gs_retrieved_at",
              "gs_collection_method"]


def _has_count(value):
    return type(value) is int and value >= 0


def _citation_key(paper):
    return (paper.get("doi") or "").strip().lower() or paper.get("dblp_key") or norm_title(paper["title"])


def _citation_checkpoint(papers):
    ranked, mode, note = rank_papers(papers, CFG["top_n"])
    save_json("citations.json", {"rank_mode": mode, "note": note, "papers": ranked,
                                 "retrieved": time.strftime("%Y-%m-%d")})
    return ranked, mode, note


def step_citations(args):
    explicit_browser = getattr(args, "gs_browser", False)
    if explicit_browser and (OFFLINE or args.no_gs):
        sys.exit("--gs-browser requires online mode and cannot be combined with --no-gs.")
    browser_mode = not (args.no_gs or OFFLINE) and not getattr(args, "gs_direct", False)
    papers = load_json("papers.json", "papers")
    previous_path = os.path.join(OUT_DIR, "citations.json")
    has_previous = os.path.exists(previous_path)
    previous = load_json("citations.json", "citations").get("papers", []) if has_previous else []
    previous = {_citation_key(p): p for p in previous}
    log("[2/5] Citation counts for %d papers (%s)" %
        (len(papers), "refreshing; preserving saved values if requests fail" if REFRESH else
         "resuming saved results" if has_previous else "new run"))
    provenance = ("gs_matched_title", "gs_matched_authors", "gs_cited_by_url", "gs_retrieved_at", "gs_collection_method")
    for p in papers:
        old = previous.get(_citation_key(p), {})
        for field in ("openalex", "s2", "crossref", "gs"):
            p[field] = old.get(field) if _has_count(old.get(field)) else None
        p["openalex_authorships"] = old.get("openalex_authorships", [])
        p["gs_source"] = old.get("gs_source", "") if _has_count(p["gs"]) else ""
        p["gs_url"] = old.get("gs_url") or gs_search_url(p["title"])
        for field in provenance:
            p[field] = old.get(field, "") if _has_count(p["gs"]) else ""

    # On resume, missing values must be retried online, not replayed from a
    # cached null / not-found response. Offline mode may only use existing cache.
    use_cache = OFFLINE or (not REFRESH and not has_previous)
    for source, label, lookup in (("openalex", "OpenAlex", openalex_works),
                                   ("s2", "Semantic Scholar", s2_counts),
                                   ("crossref", "Crossref", crossref_counts)):
        pending = [p for p in papers if p["doi"] and (REFRESH or not _has_count(p[source]))]
        log("   %s: %d saved; %d to %s" %
            (label, sum(_has_count(p[source]) for p in papers), len(pending),
             "refresh" if REFRESH else "retry/fill"))
        if pending:
            data = lookup(list(dict.fromkeys(p["doi"] for p in pending)), use_cache=use_cache)
            for p in pending:
                record = data.get(p["doi"])
                count = record.get("cited_by_count") if source == "openalex" and record else record
                if not _has_count(count):
                    continue  # a failed refresh never erases a known value
                p[source] = count
                if source == "openalex":
                    p["openalex_authorships"] = [
                        {"name": a.get("author", {}).get("display_name", ""),
                         "id": a.get("author", {}).get("id", ""),
                         "institutions": [i.get("display_name", "") for i in a.get("institutions", [])]}
                        for a in record.get("authorships", [])]
        log("   %s: %d/%d" % (label, sum(_has_count(p[source]) for p in papers), len(papers)))
        _citation_checkpoint(papers)

    manual = read_manual_gs()
    from scholar_browser import collect, load_records, paper_key

    def apply_saved_scholar(records):
        for p in papers:
            mv = manual.get(p["doi"]) if p["doi"] else None
            if mv is None:
                mv = manual.get(norm_title(p["title"]))
            if mv is not None:
                p["gs"], p["gs_source"] = mv, "manual"
                for field in provenance:
                    p[field] = ""
            elif paper_key(p) in records:
                record = records[paper_key(p)]
                p["gs"], p["gs_source"] = record["gs"], "scholar:browser"
                p["gs_matched_title"] = record["matched_title"]
                p["gs_matched_authors"] = record.get("matched_authors", "")
                p["gs_cited_by_url"] = record.get("cited_by_url", "")
                p["gs_retrieved_at"] = record["retrieved_at"]
                p["gs_collection_method"] = record.get("collection_method", "playwright:reviewed")
                p["gs_url"] = record.get("search_url") or p["gs_url"]

    try:
        apply_saved_scholar(load_records())
    except ValueError as e:
        sys.exit(str(e))
    order = sorted(papers, key=_alt, reverse=True)
    selected = order if not args.gs_top else order[:args.gs_top]
    todo = [p for p in selected if p["gs_source"] != "manual"
            and (REFRESH or not _has_count(p["gs"]))]
    log("   Scholar: %d/%d saved; %d pending in selected papers" %
        (sum(_has_count(p["gs"]) for p in papers), len(papers), len(todo)))
    _citation_checkpoint(papers)
    problem = None
    if browser_mode and todo:
        try:
            apply_saved_scholar(collect(todo, refresh=REFRESH))
        except (RuntimeError, ValueError) as e:
            problem = str(e)
            # Browser may have stopped after accepting some papers.
            apply_saved_scholar(load_records())
    elif not (args.no_gs or OFFLINE):
        for n, p in enumerate(todo, 1):
            try:
                count, source = gs_lookup(p["title"], use_cache=use_cache)
                if _has_count(count):
                    p["gs"], p["gs_source"] = count, source
                    for field in provenance:
                        p[field] = ""
                    _citation_checkpoint(papers)
                log("   Scholar %d/%d: %s  <- %s" % (n, len(todo), count, p["title"][:60]))
            except ScholarBlocked as e:
                log("   Google Scholar blocked us (%s). Saved counts retained; rerun without --gs-direct for browser review." % e)
                break
            except (FetchError, ValueError) as e:
                log("   Scholar lookup failed for '%s': %s" % (p["title"][:50], e))
    ranked, mode, note = _citation_checkpoint(papers)
    if note:
        log("   NOTE:", note)
    write_csv("citations.csv", [dict(p, authors=[a["name"] for a in p["authors"]]) for p in ranked], CIT_FIELDS)
    write_csv("gs_manual_template.csv",
              [{"rank_other_sources": i, "title": p["title"], "doi": p["doi"],
                "gs_citations": p["gs"] if p["gs"] is not None else "", "gs_url": p["gs_url"]}
               for i, p in enumerate(order, 1)],
              ["rank_other_sources", "title", "doi", "gs_citations", "gs_url"])
    if problem:
        sys.exit("Progress saved. " + problem)
    return ranked


# --------------------------------------------------------------------------- #
# DBLP persons
# --------------------------------------------------------------------------- #
def dblp_person(pid):
    """-> dict(name, affiliations, pubs=[{key, year, authors=[(name, pid)]}]) or None."""
    try:
        root = _xml_root(fetch("https://dblp.org/pid/%s.xml" % pid, bad=_not_dblp))
    except (FetchError, ET.ParseError) as e:
        log("   DBLP person %s failed: %s" % (pid, e))
        return None
    affs = [("".join(n.itertext())).strip() for n in root.findall("./person/note") if n.get("type") == "affiliation"
            and not n.get("label")]
    past = [("".join(n.itertext())).strip() for n in root.findall("./person/note") if n.get("type") == "affiliation"
            and n.get("label")]
    pubs = []
    for r in root.findall("r"):
        if not len(r):
            continue
        pub = r[0]
        y = pub.findtext("year") or ""
        pubs.append({"key": pub.get("key", ""), "year": int(y) if y.isdigit() else 0, "type": pub.tag,
                     "authors": [(clean_person("".join(a.itertext())), a.get("pid", ""))
                                 for a in pub.findall("author")]})
    return {"pid": pid, "name": clean_person(root.get("name", "")), "affiliations": affs,
            "past_affiliations": past, "pubs": pubs}


def dblp_find_author(name, affiliation=""):
    """Resolve a name to a DBLP pid. -> (pid, status) with status exact|affiliation|ambiguous|not_found."""
    url = "https://dblp.org/search/author/api?" + urllib.parse.urlencode({"q": name, "format": "json", "h": "40"})
    try:
        js = json.loads(fetch(url, bad=_not_dblp))
    except (FetchError, ValueError) as e:
        log("   DBLP author search failed for %s: %s" % (name, e))
        return "", "error"
    hits = (js.get("result", {}).get("hits", {}) or {}).get("hit", []) or []
    keys, cands = name_keys(name), []
    for h in hits:
        info = h.get("info", {})
        al = (info.get("aliases") or {}).get("alias", [])
        names = [info.get("author", "")] + (al if isinstance(al, list) else [al])
        if not any(name_keys(n) & keys for n in names):
            continue
        notes = (info.get("notes") or {}).get("note", [])
        notes = notes if isinstance(notes, list) else [notes]
        aff = " ; ".join(n.get("text", "") for n in notes if isinstance(n, dict) and n.get("@type") == "affiliation")
        m = re.search(r"/pid/(.+)$", info.get("url", ""))
        if m:
            cands.append((m.group(1), aff))
    if not cands:
        return "", "not_found"
    if len(cands) == 1:
        return cands[0][0], "exact"
    want = norm_insts(affiliation)
    for pid, aff in cands:
        if want and inst_overlap(want, norm_insts(aff)):
            return pid, "affiliation"
    return cands[0][0], "ambiguous"


# --------------------------------------------------------------------------- #
# Candidates (top-N papers + authors)
# --------------------------------------------------------------------------- #
def openalex_current_insts(author_ids):
    out = {}
    ids = [a.rsplit("/", 1)[-1] for a in author_ids if a]
    for i in range(0, len(ids), 40):
        q = {"filter": "openalex:" + "|".join(ids[i:i + 40]), "per-page": "100",
             "select": "id,display_name,last_known_institutions"}
        if _mailto():
            q["mailto"] = _mailto()
        if os.environ.get("OPENALEX_API_KEY"):
            q["api_key"] = os.environ["OPENALEX_API_KEY"]
        try:
            js = json.loads(fetch("https://api.openalex.org/authors?" + urllib.parse.urlencode(q)))
        except (FetchError, ValueError) as e:
            log("   OpenAlex authors failed:", e)
            continue
        for a in js.get("results", []):
            out[a["id"]] = [x.get("display_name", "") for x in (a.get("last_known_institutions") or [])]
    return out


def step_candidates(args):
    data = load_json("citations.json", "citations")
    papers = data["papers"]
    ranked, mode, note = rank_papers(papers, CFG["top_n"])   # re-rank (config may have changed)
    top = ranked[:CFG["top_n"]]
    log("[3/5] Top %d candidates (ranked by: %s) and their authors" % (len(top), mode))
    cutoff = top[-1]
    ties = [p for p in ranked[CFG["top_n"]:] if mode in ("gs", "openalex", "s2", "crossref")
            and p.get(mode) == cutoff.get(mode) and p.get(mode) is not None]
    if ties:
        log("   NOTE: %d paper(s) tie with rank %d - see citations.csv" % (len(ties), CFG["top_n"]))
    oa_ids = [a["id"] for p in top for a in p.get("openalex_authorships", [])]
    oa_now = openalex_current_insts(oa_ids)
    authors = {}
    for p in top:
        oas = p.get("openalex_authorships", [])
        for idx, a in enumerate(p["authors"]):
            oa = oas[idx] if len(oas) == len(p["authors"]) else next(
                (o for o in oas if name_keys(o["name"]) & name_keys(a["name"])), None)
            key = a["pid"] or norm_name(a["name"])
            rec = authors.setdefault(key, {"name": a["name"], "pid": a["pid"], "papers": [], "aff_paper": set(),
                                           "aff_openalex": set(), "aff_dblp": [], "aff_dblp_past": []})
            rec["papers"].append(p["rank"])
            if oa:
                rec["aff_paper"].update(oa["institutions"])
                rec["aff_openalex"].update(oa_now.get(oa["id"], []))
    log("   %d distinct authors; fetching their DBLP records (affiliation + co-authors)" % len(authors))
    for n, rec in enumerate(authors.values(), 1):
        rec["coauthors"] = {}
        person = dblp_person(rec["pid"]) if rec["pid"] else None
        if person:
            rec["aff_dblp"], rec["aff_dblp_past"] = person["affiliations"], person["past_affiliations"]
            for pub in person["pubs"]:
                for nm, pid in pub["authors"]:
                    if pid == rec["pid"]:
                        continue
                    c = rec["coauthors"].setdefault(pid or norm_name(nm), {"name": nm, "pid": pid, "last": 0, "n": 0})
                    c["last"], c["n"] = max(c["last"], pub["year"]), c["n"] + 1
        else:
            log("   WARNING: no DBLP record for %s - co-author conflicts for this author cannot be checked" % rec["name"])
        if n % 10 == 0:
            log("   DBLP %d/%d" % (n, len(authors)))
    rows = []
    for rec in sorted(authors.values(), key=lambda r: (min(r["papers"]), r["name"])):
        rec["aff_paper"], rec["aff_openalex"] = sorted(rec["aff_paper"]), sorted(rec["aff_openalex"])
        rows.append({"author": rec["name"], "candidate_paper_ranks": rec["papers"],
                     "affiliation_dblp": rec["aff_dblp"], "affiliation_openalex_current": rec["aff_openalex"],
                     "affiliation_at_paper_time": rec["aff_paper"], "n_coauthors_dblp": len(rec["coauthors"]),
                     "dblp_url": "https://dblp.org/pid/%s.html" % rec["pid"] if rec["pid"] else ""})
    write_csv("candidate_authors.csv", rows, list(rows[0].keys()))
    write_csv("candidates_top%d.csv" % CFG["top_n"],
              [dict(p, authors=[a["name"] for a in p["authors"]]) for p in top], CIT_FIELDS)
    save_json("candidates.json", {"rank_mode": mode, "note": note, "top": top, "authors": list(authors.values()),
                                  "all_fse17_authors": sorted({norm_name(a["name"]) for p in papers
                                                               for a in p["authors"]})})
    return top


# --------------------------------------------------------------------------- #
# PC members from conf.researchr.org
# --------------------------------------------------------------------------- #
ROLE_RE = re.compile(r"chair|area|senior|member|reviewer|committee|coordinator|lead", re.I)


class CommitteeParser(HTMLParser):
    """Members are <a href=".../profile/<conf>/<user>"> blocks: <h3>name <small>role</small></h3> <h4>affil</h4> <h5>country</h5>."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.members, self.cur, self.stack = [], None, []

    def handle_starttag(self, tag, attrs):
        href = dict(attrs).get("href") or ""
        m = re.search(r"/profile/[^/]+/([^/?#]+)", href) if tag == "a" else None
        if m:
            self.cur = {"user": m.group(1), "h3": [], "small": [], "h4": [], "h5": [], "chunks": []}
            self.stack = []
        elif self.cur is not None and tag in ("h1", "h2", "h3", "h4", "h5", "h6", "small"):
            self.stack.append(tag)

    def handle_endtag(self, tag):
        if self.cur is None:
            return
        if tag == "a":
            self._finish()
        elif self.stack and self.stack[-1] == tag:
            self.stack.pop()

    def handle_data(self, data):
        if self.cur is None:
            return
        t = re.sub(r"\s+", " ", data).strip()
        if not t:
            return
        self.cur["chunks"].append(t)
        if self.stack:
            where = "small" if "small" in self.stack else self.stack[-1]
            if where in self.cur:
                self.cur[where].append(t)

    def _finish(self):
        c, self.cur = self.cur, None
        name, role = " ".join(c["h3"]), " ".join(c["small"])
        aff, country = " ".join(c["h4"]), " ".join(c["h5"])
        if not name:                              # fallback when the markup has no headings
            ch = list(c["chunks"])
            if not ch:
                return
            name = ch.pop(0)
            if ch and ROLE_RE.search(ch[0]) and len(ch[0]) < 40:
                role = ch.pop(0)
            if len(ch) >= 2:
                country = ch.pop()
            aff = " ".join(ch)
        if name and len(name) < 80 and not name.lower().startswith(("tbd", "no members")):
            self.members.append({"user": c["user"], "name": name.strip(), "role": role.strip(),
                                 "affiliation": aff.strip(), "country": country.strip()})


def parse_committee(page):
    p = CommitteeParser()
    p.feed(page)
    seen, out = set(), []
    for m in p.members:
        if m["user"] not in seen:
            seen.add(m["user"])
            out.append(m)
    return out


SKIP_SLUG = re.compile(r"shadow|emergency|artifact|student|doctoral|competition|volunteer|journal|industry|"
                       r"demo|tool|nier|poster|workshop|tutorial|organizing|steering|award|mentor", re.I)


def discover_pc_urls(conf, year):
    """Find the research-track committee pages from the conference's navigation menu."""
    cy = "%s-%d" % (conf, year)
    path, page = manual_file("home_%s.html" % cy)
    if not page:
        page = fetch("https://conf.researchr.org/home/" + cy, headers={"User-Agent": BROWSER_UA})
    urls = []
    for m in re.finditer(r'href="((?:https://conf\.researchr\.org)?/committee/%s/(%s-[^"#?]+))"' % (cy, cy), page):
        slug = m.group(2)[len(cy) + 1:]
        if re.match(r"(research|technical|papers|main)", slug) and not SKIP_SLUG.search(slug):
            u = m.group(1) if m.group(1).startswith("http") else "https://conf.researchr.org" + m.group(1)
            if u not in urls:
                urls.append(u)
    return urls


def step_pc(args):
    log("[4/5] ICSE/FSE/ASE research-track PC members")
    people, services, problems = {}, [], []
    for year in CFG["pc_years"]:
        for conf in CFG["pc_conferences"]:
            cy = "%s-%d" % (conf, year)
            label = "%s%d" % (conf.upper(), year)
            urls = CFG["pc_urls"].get(cy)
            members = []
            mpath, mpage = manual_file("pc_%s.html" % cy)
            try:
                if mpage:
                    log("   %s: using manual file %s" % (label, mpath))
                    members = parse_committee(mpage)
                else:
                    if not urls:
                        urls = discover_pc_urls(conf, year)
                    for u in urls:
                        got = parse_committee(fetch(u, headers={"User-Agent": BROWSER_UA}))
                        log("   %s: %4d members  %s" % (label, len(got), u))
                        members += got
            except FetchError as e:
                problems.append("%s: %s" % (label, e))
            if len(members) < 30:
                problems.append("%s: only %d members found (urls: %s)" % (label, len(members), urls or "none found"))
            services.append({"service": label, "members": len(members), "urls": urls or []})
            for m in members:
                key = norm_name(m["name"])
                rec = people.setdefault(key, {"name": m["name"], "services": [], "roles": [], "affiliation": "",
                                              "country": "", "all_affiliations": []})
                if label not in rec["services"]:
                    rec["services"].append(label)
                if m["role"] and not re.fullmatch(r"(pc |committee )?member", m["role"], re.I):
                    rec["roles"].append("%s (%s)" % (m["role"], label))
                if m["affiliation"]:
                    if m["affiliation"] not in rec["all_affiliations"]:
                        rec["all_affiliations"].append(m["affiliation"])
                    rec["affiliation"], rec["country"] = m["affiliation"], m["country"] or rec["country"]
    for pr in problems:
        log("   WARNING:", pr)
    if problems:
        log("   -> Fix: put the right committee URL(s) in config.json under pc_urls {\"icse-2026\": [\"https://...\"]},\n"
            "      or save the committee page from your browser as manual/pc_<conf>-<year>.html, then re-run `pc`.")
    rows = sorted(people.values(), key=lambda r: (-len(r["services"]), r["name"]))
    for r in rows:
        r["n_services"] = len(r["services"])
    if not rows:
        sys.exit("No PC members collected.")
    save_json("pc_members.json", {"people": rows, "services": services, "problems": problems})
    write_csv("pc_members.csv", rows, ["name", "affiliation", "country", "n_services", "services", "roles"])
    return rows


# --------------------------------------------------------------------------- #
# Committee selection
# --------------------------------------------------------------------------- #
def step_committee(args):
    cand = load_json("candidates.json", "candidates")
    pc = load_json("pc_members.json", "pc")["people"]
    size = args.size or CFG["committee_size"]
    since, award_year = CFG["coauthor_since"], CFG["award_year"]
    log("[5/5] Selecting %d committee members from %d PC members" % (size, len(pc)))

    cand_authors = cand["authors"]
    author_keys, co_name, co_pid, cand_insts = {}, {}, {}, []
    for a in cand_authors:
        for k in name_keys(a["name"]):
            author_keys[k] = a
        cur = norm_insts(" ; ".join(a.get("aff_dblp", []) + a.get("aff_openalex", [])))
        cand_insts.append((a, cur))
        for c in a.get("coauthors", {}).values():
            item = (a["name"], c["last"], c["n"])
            for k in name_keys(c["name"]):
                if k not in co_name or co_name[k][1] < c["last"]:
                    co_name[k] = item
            if c["pid"] and (c["pid"] not in co_pid or co_pid[c["pid"]][1] < c["last"]):
                co_pid[c["pid"]] = item
    cand_pids = {a["pid"] for a in cand_authors if a.get("pid")}
    author_key_set = set(author_keys)
    fse17 = set(cand.get("all_fse17_authors", []))
    excluded = set()
    for n in CFG["exclude_names"]:
        excluded |= name_keys(n)
    # PC members who are themselves candidate authors tell us those authors' *current* affiliation
    for p in pc:
        for k in name_keys(p["name"]):
            if k in author_keys:
                for i, (a, cur) in enumerate(cand_insts):
                    if a is author_keys[k]:
                        cand_insts[i] = (a, cur | norm_insts(" ; ".join(p["all_affiliations"])))

    def conflicts(p, pid=""):
        hard, soft = [], []
        keys = name_keys(p["name"])
        if keys & excluded:
            hard.append("excluded by config")
        if keys & set(author_keys) or (pid and pid in cand_pids):
            hard.append("author of a candidate paper")
        hit = co_pid.get(pid) if pid else None
        if not hit:
            hit = next((co_name[k] for k in keys if k in co_name), None)
            if hit and pid:                       # same name but a different DBLP person
                soft.append("name collision with a co-author of %s (different DBLP id)" % hit[0])
                hit = None
        if hit:
            msg = "co-author of %s (last %s, %d joint papers)" % (hit[0], hit[1] or "?", hit[2])
            (hard if hit[1] >= since or not hit[1] else soft).append(msg)
        mine = norm_insts(" ; ".join(p["all_affiliations"]))
        for a, cur in cand_insts:
            ov = inst_overlap(mine, cur)
            if ov:
                hard.append("same institution as %s (%s)" % (a["name"], ov))
                break
        if not hard and (norm_name(p["name"]) in fse17):
            soft.append("author of another FSE 2017 research paper")
        return hard, soft

    # pass 1: name / institution level conflicts for everybody
    for p in pc:
        p["hard"], p["soft"] = conflicts(p)
        p.update({"dblp_pid": "", "dblp_match": "", "first_pub_year": "", "career_years": "", "n_pubs": "",
                  "n_core": "", "seniority": "", "score": 0.0})
    pool = [p for p in pc if not p["hard"] and p["n_services"] >= CFG["min_pc_services"]]
    pool.sort(key=lambda p: (-len(p["roles"]), -p["n_services"], p["name"]))
    log("   %d conflict-free PC members with >= %d services; resolving up to %d on DBLP for seniority"
        % (len(pool), CFG["min_pc_services"], CFG["max_dblp_lookups"]))
    core = tuple(CFG["core_venue_prefixes"])
    for n, p in enumerate(pool[:CFG["max_dblp_lookups"]], 1):
        pid, status = dblp_find_author(p["name"], p["affiliation"])
        p["dblp_pid"], p["dblp_match"] = pid, status
        person = dblp_person(pid) if pid else None
        if person and person["pubs"]:
            years = [x["year"] for x in person["pubs"] if x["year"]]
            p["first_pub_year"], p["n_pubs"] = min(years), len(person["pubs"])
            p["n_core"] = sum(1 for x in person["pubs"] if x["key"].startswith(core))
            p["career_years"] = award_year - p["first_pub_year"]
            p["seniority"] = ("senior" if p["career_years"] >= CFG["senior_years"] else
                              "mid-career" if p["career_years"] >= CFG["mid_career_years"] else "junior")
            p["hard"], p["soft"] = conflicts(p, pid)          # pass 2: precise check with the DBLP id
            # co-authorship seen from the PC member's own record (covers candidate authors without a pid)
            for x in person["pubs"]:
                for nm, apid in x["authors"]:
                    if apid != pid and (apid in cand_pids or name_keys(nm) & author_key_set) \
                            and x["year"] >= since:
                        msg = "co-author of %s (%d)" % (nm, x["year"])
                        if not any(nm in h for h in p["hard"]):
                            p["hard"].append(msg)
        if n % 25 == 0:
            log("   DBLP %d/%d" % (n, min(len(pool), CFG["max_dblp_lookups"])))

    for p in pc:
        chair = sum(1 for r in p["roles"] if re.search(r"chair|area|senior", r, re.I))
        car = p["career_years"] or 0
        p["score"] = round(1.5 * min(p["n_services"], 6) + 2.0 * min(chair, 2)
                           + 3.0 * math.log10(1 + (p["n_core"] or 0))
                           + (3.0 if p["seniority"] == "senior" else 1.5 if p["seniority"] == "mid-career" else 0)
                           + min(car, 30) / 15.0 - 1.5 * len(p["soft"])
                           - (1.0 if p["dblp_match"] == "ambiguous" else 0), 2)
        p["dblp_url"] = "https://dblp.org/pid/%s.html" % p["dblp_pid"] if p["dblp_pid"] else ""

    eligible = sorted([p for p in pc if not p["hard"] and p["seniority"] in ("mid-career", "senior")],
                      key=lambda p: -p["score"])
    cap = max(2, math.ceil(CFG["max_country_share"] * size))

    def pick(n, taken, relax=False):
        chosen, insts, countries = [], set(), {}
        for q in taken:
            insts |= norm_insts(q["affiliation"])
            countries[q["country"]] = countries.get(q["country"], 0) + 1
        for p in eligible:
            if len(chosen) >= n:
                break
            if any(p is q for q in taken) or any(p is q for q in chosen):
                continue
            mine = norm_insts(p["affiliation"])
            if inst_overlap(mine, insts):
                continue
            if not relax and p["country"] and countries.get(p["country"], 0) >= cap:
                continue
            chosen.append(p)
            insts |= mine
            countries[p["country"]] = countries.get(p["country"], 0) + 1
        return chosen

    short = pick(size, [])
    if len(short) < size:
        short += pick(size - len(short), short, relax=True)
    reserve = pick(CFG["reserve_size"], short, relax=True)
    for i, p in enumerate(short, 1):
        p["status"], p["order"] = "SHORTLIST", i
    for i, p in enumerate(reserve, 1):
        p["status"], p["order"] = "RESERVE", i
    fields = ["status", "order", "name", "affiliation", "country", "seniority", "first_pub_year", "career_years",
              "n_pubs", "n_core", "n_services", "services", "roles", "score", "soft_flags", "dblp_match", "dblp_url"]
    for p in pc:
        p["soft_flags"], p["conflicts"] = p["soft"], p["hard"]
    write_csv("committee_shortlist.csv", short + reserve, fields)
    rest = sorted(pc, key=lambda p: (bool(p["hard"]), -p["score"]))
    write_csv("pc_members_assessed.csv", rest, [f for f in fields if f not in ("status", "order")] + ["conflicts"])
    write_report(cand, short, reserve, pc, eligible)
    if len(short) < size:
        log("   WARNING: only %d eligible members found - lower min_pc_services or raise max_dblp_lookups" % len(short))
    return short


def write_report(cand, short, reserve, pc, eligible):
    L = []
    L.append("# FSE 2027 Test-of-Time Award - candidate papers and selection committee (draft)")
    L.append("")
    L.append("Generated %s by fse_tot.py. **Every row needs a human check before use** (see Caveats)." % time.strftime("%Y-%m-%d"))
    L.append("")
    L.append("## Top %d FSE 2017 research papers (ranked by: %s)" % (len(cand["top"]), cand["rank_mode"]))
    if cand.get("note"):
        L.append("")
        L.append("> " + cand["note"])
    L.append("")
    L.append("| # | Paper | Authors | Scholar | OpenAlex | S2 | Crossref |")
    L.append("|---|---|---|---|---|---|---|")
    f = lambda v: "-" if v is None else str(v)
    for p in cand["top"]:
        L.append("| %d | %s | %s | %s | %s | %s | %s |" % (
            p["rank"], p["title"].replace("|", "/"), ", ".join(a["name"] for a in p["authors"]),
            f(p.get("gs")), f(p.get("openalex")), f(p.get("s2")), f(p.get("crossref"))))
    L.append("")
    L.append("## Proposed selection committee (%d) " % len(short))
    L.append("")
    L.append("| # | Name | Affiliation | Country | Seniority (first DBLP paper) | PC service | Notes |")
    L.append("|---|---|---|---|---|---|---|")
    def row(i, p):
        notes = "; ".join(p["roles"][:2] + p["soft"] + (["DBLP match ambiguous - verify"] if p["dblp_match"] == "ambiguous" else []))
        return "| %d | %s | %s | %s | %s (%s) | %s | %s |" % (
            i, p["name"], p["affiliation"], p["country"], p["seniority"], p["first_pub_year"],
            ", ".join(p["services"]), notes.replace("|", "/"))
    L += [row(i, p) for i, p in enumerate(short, 1)]
    L.append("")
    L.append("## Reserve list (%d)" % len(reserve))
    L.append("")
    L.append("| # | Name | Affiliation | Country | Seniority (first DBLP paper) | PC service | Notes |")
    L.append("|---|---|---|---|---|---|---|")
    L += [row(i, p) for i, p in enumerate(reserve, 1)]
    L.append("")
    L.append("## How conflicts were checked")
    L.append("")
    L.append("- Excluded: authors of a candidate paper; anyone who co-authored with a candidate author since %d "
             "(DBLP); anyone at the same current institution as a candidate author (DBLP / OpenAlex / researchr "
             "affiliations); names listed in `exclude_names`." % CFG["coauthor_since"])
    L.append("- Flagged only: older co-authorships; authors of other FSE 2017 research papers; name collisions.")
    L.append("- Pool: %d PC members in total, %d eligible (conflict-free, mid-career or senior)." % (len(pc), len(eligible)))
    L.append("")
    L.append("## Caveats (not detectable automatically)")
    L.append("")
    L.append("- Advisor/advisee relations, close personal or family ties, joint grants without joint papers, "
             "and very recent moves between institutions.")
    L.append("- Seniority is approximated by years since the first DBLP publication; DBLP name matching can pick "
             "the wrong homonym (rows marked `ambiguous`).")
    L.append("- Gender, regional and topic balance: only a per-country cap and one-person-per-institution rule are applied.")
    L.append("- Citation counts differ per source and change daily. Saved/cached counts may predate this run; "
             "browser collection dates are recorded in citations.csv (gs_retrieved_at).")
    os.makedirs(OUT_DIR, exist_ok=True)
    with open(os.path.join(OUT_DIR, "report.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(L) + "\n")
    log("   wrote output/report.md")


# --------------------------------------------------------------------------- #
def main():
    global OFFLINE, REFRESH
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("step", choices=["papers", "citations", "candidates", "pc", "committee", "all"])
    ap.add_argument("--gs-top", type=int, default=0,
                    help="query Google Scholar only for the N best papers by the other sources (0 = all)")
    gs = ap.add_mutually_exclusive_group()
    gs.add_argument("--no-gs", action="store_true", help="skip Scholar queries (saved browser/manual counts still used)")
    gs.add_argument("--gs-browser", action="store_true", help="collect Scholar counts in a visible browser with human review")
    gs.add_argument("--gs-direct", action="store_true", help="use legacy direct Scholar requests (or SERPAPI_KEY) instead of the default browser")
    ap.add_argument("--size", type=int, default=0, help="committee size (default from config: 15)")
    ap.add_argument("--offline", action="store_true", help="use cached downloads only")
    ap.add_argument("--refresh", action="store_true", help="refresh saved data; keep existing counts if a lookup fails")
    args = ap.parse_args()
    OFFLINE, REFRESH = args.offline, args.refresh
    for d in (CACHE_DIR, OUT_DIR, MANUAL_DIR):
        os.makedirs(d, exist_ok=True)
    steps = {"papers": step_papers, "citations": step_citations, "candidates": step_candidates,
             "pc": step_pc, "committee": step_committee}
    for name in (list(steps) if args.step == "all" else [args.step]):
        steps[name](args)
    log("Done. Results are in", OUT_DIR)


if __name__ == "__main__":
    main()
