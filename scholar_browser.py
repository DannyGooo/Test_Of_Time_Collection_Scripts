#!/usr/bin/env python3
"""Collect Google Scholar counts in a browser.

Automatic (the default of fse_tot.py citations): Playwright drives your
installed Chrome, searches each title and saves the count of the matching result.
No prompts and no API key. It never answers a verification page: it waits a while
for you to do so in the window, then stops and keeps what it has.

Manual (--gs-browser): read a count in your normal browser and enter it, or save
HTML for local extraction. No extra packages needed.
Optional reviewed Playwright mode (--controlled) needs Playwright + Chromium.

Standalone: python3 scholar_browser.py [--auto] (uses output/papers.csv).
"""
import argparse
from datetime import datetime, timezone
import difflib
from html.parser import HTMLParser
import json
import os
import random
import re
import sys
import tempfile
import time
import webbrowser
from urllib.parse import urljoin, urlparse

import fse_tot as f

CARDS = "div.gs_r.gs_or"        # one Scholar result


def paper_key(paper):
    return paper.get("doi", "").strip().lower() or f.norm_title(paper["title"])


def records_path():
    return os.path.join(f.MANUAL_DIR, "gs_browser.json")


def load_records():
    path = records_path()
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as stream:
        data = json.load(stream)
    if data.get("version") != 1 or not isinstance(data.get("records"), dict):
        raise ValueError("Invalid browser progress file: " + path)
    for record in data["records"].values():
        if (not isinstance(record, dict) or type(record.get("gs")) is not int
                or record["gs"] < 0 or not record.get("matched_title")
                or not record.get("retrieved_at")):
            raise ValueError("Invalid browser citation record in " + path)
    return data["records"]


def save_records(records):
    """Replace atomically so interrupting a run cannot truncate saved progress."""
    os.makedirs(f.MANUAL_DIR, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".gs_browser-", dir=f.MANUAL_DIR)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump({"version": 1, "records": records}, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, records_path())
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def citation_count(text):
    match = re.fullmatch(r"Cited by\s+([0-9][0-9,\s]*)", text.strip(), re.I)
    return int(re.sub(r"[,\s]", "", match.group(1))) if match else None


def ranked_results(results, title):
    want = f.norm_title(title)
    ranked = []
    for result in results:
        item = dict(result)
        name = re.sub(r"^\s*(\[[A-Z]+\]\s*)+", "", item.get("title", ""))
        if not name.strip():
            continue
        item["title"] = name.strip()
        item["similarity"] = difflib.SequenceMatcher(None, want, f.norm_title(name)).ratio()
        item["gs"] = None
        item["cited_by_url"] = ""
        for link in item.get("links", []):
            count = citation_count(link.get("text", ""))
            if count is not None:
                item["gs"] = count
                item["cited_by_url"] = link.get("url", "")
                break
        ranked.append(item)
    return sorted(ranked, key=lambda item: item["similarity"], reverse=True)


class SavedResultsParser(HTMLParser):
    """Extract cards from a browser-saved Scholar HTML page, entirely locally."""
    VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack, self.results = [], []
        self.card = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = set(attrs.get("class", "").split())
        marker, link = None, None
        if self.card is None and tag == "div" and {"gs_r", "gs_or"} <= classes:
            self.card = {"title": "", "authors": "", "links": [], "result_url": ""}
            marker = "card"
        elif self.card is not None:
            if "gs_rt" in classes:
                marker = "title"
            elif "gs_a" in classes:
                marker = "authors"
            elif tag == "a":
                link = {"text": "", "url": urljoin("https://scholar.google.com/", attrs.get("href", ""))}
                self.card["links"].append(link)
                if any(m == "title" for _, m, _ in self.stack):
                    self.card["result_url"] = link["url"]
        if tag not in self.VOID:
            self.stack.append((tag, marker, link))

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                ended, self.stack = self.stack[i:], self.stack[:i]
                if any(marker == "card" for _, marker, _ in ended):
                    self.results.append(self.card)
                    self.card = None
                break

    def handle_data(self, data):
        if self.card is None:
            return
        for _, marker, link in self.stack:
            if marker in ("title", "authors"):
                self.card[marker] += data
            if link is not None:
                link["text"] += data


def saved_results(path, title):
    with open(path, encoding="utf-8", errors="replace") as stream:
        content = stream.read()
    if f._gs_block_reason(content):
        raise ValueError("The saved HTML is a verification page. Save the actual search results instead.")
    parser = SavedResultsParser()
    parser.feed(content)
    return ranked_results(parser.results, title)


def file_stamp(path):
    try:
        stat = os.stat(path)
        return stat.st_mtime_ns, stat.st_size
    except FileNotFoundError:
        return None


def collect_normal(papers, records):
    """User navigates normally; no WebDriver, automated DOM access, or CAPTCHA handling."""
    os.makedirs(f.MANUAL_DIR, exist_ok=True)
    capture = os.path.join(f.MANUAL_DIR, "scholar_current.html")
    print("Using your normal default browser. Verify the paper's title and authors before recording a count.")
    print("You can type the displayed count, or save the results as HTML only to:", capture)
    for n, paper in enumerate(papers, 1):
        print("\n[%d/%d] %s" % (n, len(papers), paper["title"]))
        print("Authors:", "; ".join(a["name"] for a in paper.get("authors", [])))
        url = f.gs_search_url(paper["title"])
        old_stamp = file_stamp(capture)
        try:
            opened = webbrowser.open(url, new=2)
        except webbrowser.Error:
            opened = False
        if not opened:
            print("Open this search in your normal browser:", url)
        while True:
            action = prompt("Verified citation count; Enter = import saved HTML; s = skip; q = save and quit: ")
            if action == "q":
                return records
            if action == "s":
                break
            value = action.replace(",", "")
            selected = None
            if value.isdigit():
                selected = {"gs": int(value), "title": paper["title"], "authors": "",
                            "result_url": "", "cited_by_url": ""}
                method = "normal-browser:entered"
            elif not action:
                stamp = file_stamp(capture)
                if stamp is None or stamp == old_stamp:
                    print("Save this paper's results as a NEW HTML file to", capture)
                    continue
                try:
                    results = saved_results(capture, paper["title"])
                except (OSError, ValueError) as exc:
                    print(exc)
                    continue
                candidates = [r for r in results if r["similarity"] >= 0.85]
                for i, result in enumerate(candidates, 1):
                    print("  %d. %s | %s | citations: %s" %
                          (i, result["title"], result.get("authors", ""),
                           result["gs"] if result["gs"] is not None else "unknown"))
                if not candidates:
                    print("No matching paper found in this HTML. Save the correct results or enter the count yourself.")
                    continue
                choice = prompt("Matching result number to accept; Enter = cancel; q = quit: ")
                if choice == "q":
                    return records
                if not choice.isdigit() or not 1 <= int(choice) <= len(candidates):
                    continue
                selected = candidates[int(choice) - 1]
                if selected["gs"] is None:
                    print("No citation count detected. Enter a count verified in the browser; missing does not mean zero.")
                    continue
                method = "normal-browser:saved-html"
            if selected is None:
                print("Enter a non-negative count (for example 123), or use Enter, s, or q.")
                continue
            records[paper_key(paper)] = {
                "title": paper["title"], "doi": paper.get("doi", ""), "gs": selected["gs"],
                "matched_title": selected["title"], "matched_authors": selected.get("authors", ""),
                "search_url": url, "result_url": selected.get("result_url", ""),
                "cited_by_url": selected.get("cited_by_url", ""), "collection_method": method,
                "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "reviewed": True,
            }
            save_records(records)
            print("Saved:", selected["gs"], "citations")
            break
    return records


def read_results(page, title):
    """Read rendered result cards, not the challenge HTML cached by urllib."""
    results = page.locator(CARDS).evaluate_all("""cards => cards.map(card => ({
        title: card.querySelector('.gs_rt')?.innerText || '',
        authors: card.querySelector('.gs_a')?.innerText || '',
        result_url: card.querySelector('.gs_rt a')?.href || '',
        links: Array.from(card.querySelectorAll('.gs_fl a'), a => ({
            text: a.innerText, url: a.href
        }))
    }))""")
    return ranked_results(results, title)


def prompt(message):
    try:
        return input(message).strip().lower()
    except (EOFError, KeyboardInterrupt):
        return "q"


def review(page, paper):
    """Return (accepted record or None, quit). Never infer zero from a missing link."""
    while True:
        parsed = urlparse(page.url)
        body = page.locator("body").inner_text(timeout=10000)
        blocked = f._gs_block_reason(body) or parsed.path.startswith("/sorry")
        on_scholar = parsed.hostname == "scholar.google.com" and parsed.path == "/scholar"
        if blocked or not on_scholar:
            print("\nThe browser is on a verification or non-results page.")
            print("Complete any verification yourself, then return to the Scholar results.")
            action = prompt("Enter to inspect again; s = skip; q = save and quit: ")
            if action in ("s", "q"):
                return None, action == "q"
            continue

        results = read_results(page, paper["title"])
        print("\nTarget:", paper["title"])
        print("Authors:", "; ".join(a["name"] for a in paper.get("authors", [])))
        for number, result in enumerate(results, 1):
            count = result["gs"] if result["gs"] is not None else "unknown"
            print("  %d. [%s citations; title match %.0f%%] %s" %
                  (number, count, result["similarity"] * 100, result["title"]))
            print("     " + result.get("authors", ""))
        if not results:
            print("No result cards recognized. Search/edit the query in the browser, then press r.")
        # Only offer Enter for an unambiguous exact title; all results still require review.
        exact = [r for r in results if r["similarity"] == 1.0]
        default = len(exact) == 1 and exact[0]["gs"] is not None
        choices = "Enter = accept #1; " if default else ""
        action = prompt(choices + "number = select; r = re-read; s = skip; q = save and quit: ")
        if action in ("s", "q"):
            return None, action == "q"
        if not action and default:
            action = "1"
        if not action.isdigit() or not 1 <= int(action) <= len(results):
            continue
        selected = dict(results[int(action) - 1])
        if selected["gs"] is None:
            raw = prompt("No 'Cited by' count detected. Enter a count verified in the browser "
                         "(including 0 only if verified), or r to re-read: ")
            if raw == "q":
                return None, True
            raw = raw.replace(",", "")
            if not raw.isdigit():
                continue
            selected["gs"] = int(raw)
        return {
            "title": paper["title"], "doi": paper.get("doi", ""),
            "gs": selected["gs"], "matched_title": selected["title"],
            "matched_authors": selected.get("authors", ""),
            "search_url": page.url, "result_url": selected.get("result_url", ""),
            "cited_by_url": selected["cited_by_url"],
            "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "reviewed": True,
        }, False


def pending(papers, records, refresh=False):
    """Papers that still need a count: not saved by an earlier browser run. (Papers whose count you typed
    into citations.csv never get here: the citations step leaves them out.)"""
    return [p for p in papers if refresh or paper_key(p) not in records]


# --------------------------------------------------------------------------- #
# Automatic collection: the script drives the browser and asks nobody anything
# --------------------------------------------------------------------------- #
class BrowserUnavailable(RuntimeError):
    """Playwright, or a browser it can start, is missing. The pipeline then falls back to direct requests."""


class ScholarStopped(RuntimeError):
    """Scholar shows something other than results and nobody cleared it."""


CHALLENGE = "#gs_captcha_f, #gs_captcha_ccl, #captcha-form, #recaptcha, iframe[src*='recaptcha']"
REFUSAL = re.compile(r"automated queries|can(?:'|\u2019|no)t process your request|too many requests"
                     r"|that(?:'|\u2019)s an error", re.I)
SETTLE = 10                     # seconds an interstitial ("verifying your request") gets to finish by itself
FOOTER = re.compile(r"Cite|Save|Related articles|All \d+ versions")
AUTO_MATCH = 0.85               # title similarity accepted as the same paper, as in fse_tot._gs_parse
SAME_TITLE = 0.97               # titles this close differ by a character or two at most
BROWSER_NAMES = {"chrome": "Google Chrome", "msedge": "Microsoft Edge", "chromium": "Chromium"}


def _brief(exc):
    lines = str(exc).strip().splitlines()
    return lines[0][:200] if lines else type(exc).__name__


def _words(text):
    return set(re.findall(r"[a-z0-9]+", f.strip_accents(text or "").lower()))


def profile_root():
    """Browser profiles of the automatic mode. Outside the project so they are never committed,
    and shared by all runs so Scholar sees the same browser (and any verification you completed) again."""
    configured = f.CFG.get("gs_browser_profile_dir")
    if configured:
        return os.path.expanduser(configured)
    if sys.platform == "darwin":
        base = os.path.expanduser("~/Library/Caches")
    else:
        base = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    return os.path.join(base, "fse-tot-scholar")


def open_browser(playwright, error, headless):
    """-> (persistent browser context, channel). Prefers the installed Chrome or Edge, which need no
    separate download, over Playwright's own Chromium. Nothing about the browser is disguised."""
    problems = []
    for channel in f.CFG.get("gs_browser_channels") or ["chrome", "msedge", "chromium"]:
        options = {"headless": headless, "locale": "en-US", "viewport": {"width": 1280, "height": 900}}
        if channel != "chromium":
            options["channel"] = channel
        profile = os.path.join(profile_root(), channel)     # one per browser: they cannot share a profile
        os.makedirs(profile, exist_ok=True)
        try:
            return playwright.chromium.launch_persistent_context(profile, **options), channel
        except error as exc:
            problems.append("%s: %s" % (channel, _brief(exc)))
    raise BrowserUnavailable("no browser could be started (%s). Install Google Chrome, or run: %s -m playwright "
                             "install chromium" % ("; ".join(problems), sys.executable or "python3"))


def page_state(page, status=None):
    """What the browser shows now: 'results', 'blocked' (verification or refusal) or 'other'."""
    if page.locator(CARDS).count():
        return "results"
    parsed = urlparse(page.url)
    if status in (403, 429, 503) or parsed.path.startswith("/sorry") or page.locator(CHALLENGE).count():
        return "blocked"
    text = page.locator("body").inner_text(timeout=10000)
    if f._gs_block_reason(text) or REFUSAL.search(text):
        return "blocked"
    if parsed.hostname == "scholar.google.com" and parsed.path == "/scholar":
        return "results"        # a results page without any hit
    return "other"


def wait_for_results(page, seconds, transient=()):
    """Poll while the person at the screen answers a verification. True once results are shown."""
    waited = 0
    while waited < seconds:
        page.wait_for_timeout(2000)
        waited += 2
        try:
            if page_state(page) == "results":
                return True
        except transient:
            pass                # the page is navigating
    return False


def auto_select(results, paper):
    """The result (from ranked_results) that is this paper, with its count, or None when no result
    can be accepted without a person looking at it."""
    want = f.norm_title(paper["title"])
    surnames = {name[-1] for name in (f.norm_name(a.get("name", "")).split() for a in paper.get("authors", []))
                if name}
    best_key, best = None, None
    for item in results:
        got = f.norm_title(item["title"])
        if item["similarity"] < AUTO_MATCH and not (len(got) > 25 and (got in want or want in got)):
            continue
        listed = _words(re.split(r"\s+-\s+", item.get("authors", "").replace("\xa0", " "), maxsplit=1)[0])
        shared = bool(surnames & listed)
        same = item["similarity"] >= SAME_TITLE
        # The same title is the paper itself; a looser title must also share an author.
        if not same and surnames and listed and not shared:
            continue
        count = item["gs"]
        if count is None and any(FOOTER.fullmatch(link.get("text", "").strip()) for link in item.get("links", [])):
            count = 0           # the footer links were read and none of them is "Cited by N"
        cited = -1 if count is None else count
        # Same title first, then a shared author. Records with the same title are versions of the paper
        # and the most cited one is the main record; among looser titles the closest one wins.
        key = (same, shared, cited, item["similarity"]) if same else (same, shared, item["similarity"], cited)
        if best_key is None or key > best_key:
            best_key, best = key, dict(item, gs=count)
    return best


class Searcher:
    """Scholar searches in one browser page, spaced the way a person would make them."""

    def __init__(self, page, patience, transient=()):
        self.page, self.patience, self.transient = page, patience, transient
        self.last_search = None
        self.explained = False

    def results(self, paper, exact):
        """-> (search URL, result cards). ScholarStopped if Scholar shows something else and it does not clear."""
        page, patience = self.page, self.patience
        if self.last_search is not None:
            low, high = f.CFG["gs_delay_seconds"]
            pause = random.uniform(low, high) - (time.monotonic() - self.last_search)
            if pause > 0:
                page.wait_for_timeout(pause * 1000)
        url = f.gs_search_url(paper["title"], exact=exact)
        response = page.goto(url, wait_until="domcontentloaded", timeout=60000)
        if (page_state(page, response.status if response else None) != "results"
                and not wait_for_results(page, SETTLE, self.transient)):
            if not patience:
                raise ScholarStopped("Scholar asked for a verification instead of answering")
            if not self.explained:
                f.log("   Scholar is showing a verification or consent page in the browser window instead of results.")
                f.log("   The script does not answer it. Complete it in that window and collection continues;")
                f.log("   otherwise it stops here in %d s and the other sources rank the remaining papers." % patience)
                self.explained = True
            else:
                f.log("   Scholar asks for a verification again; waiting up to %d s" % patience)
            if not wait_for_results(page, patience, self.transient):
                raise ScholarStopped("the verification page was not cleared within %d s" % patience)
            f.log("   Scholar: verification cleared, continuing")
        self.last_search = time.monotonic()
        return url, read_results(page, paper["title"])

    def find(self, paper):
        """-> (search URL, the paper's result or None, whether Scholar listed anything at all)."""
        url, results = self.results(paper, True)
        card, listed = auto_select(results, paper), bool(results)
        if card is None:        # the exact phrase found nothing usable: search for the words instead
            url, results = self.results(paper, False)
            card, listed = auto_select(results, paper), listed or bool(results)
        return url, card, listed


def run_searches(page, papers, records, patience, transient=(), reopen=None):
    """Find every paper on Scholar and save its count at once. Returns when done or when Scholar stops
    answering. `transient` are the browser's own errors; `reopen()` gives a new page if the window is closed."""
    searcher = Searcher(page, patience, transient)
    failures = empty = 0
    for number, paper in enumerate(papers, 1):
        label = "   Scholar %d/%d:" % (number, len(papers))
        short = paper["title"][:60]
        try:
            try:
                url, card, listed = searcher.find(paper)
            except transient:
                # The window was closed, perhaps by accident, but the browser is still running:
                # carry on in a new window, once. Closing that one too ends the collection.
                if reopen is None or not searcher.page.is_closed():
                    raise
                searcher.page, reopen = reopen(), None
                f.log("   Scholar: the browser window was closed; continuing in a new one (close it again to stop)")
                url, card, listed = searcher.find(paper)
        except ScholarStopped as exc:
            f.log("%s stopped - %s" % (label, exc))
            return
        except transient as exc:
            if searcher.page.is_closed():
                raise
            failures += 1
            f.log("%s search failed (%s)  <- %s" % (label, _brief(exc), short))
            if failures == 3:
                f.log("   Scholar: stopped - three searches in a row failed")
                return
            continue
        failures = 0
        empty = 0 if listed else empty + 1
        if card is None:
            f.log("%s no result with this title  <- %s" % (label, short))
            if empty == 3:
                # Every one of these papers is in Scholar, so empty pages mean it is not answering normally.
                f.log("   Scholar: stopped - three papers in a row came back without a single result")
                return
        elif card["gs"] is None:
            f.log("%s found, but its count could not be read  <- %s" % (label, short))
        else:
            records[paper_key(paper)] = {
                "title": paper["title"], "doi": paper.get("doi", ""), "gs": card["gs"],
                "matched_title": card["title"], "matched_authors": card.get("authors", ""),
                "title_similarity": round(card["similarity"], 3),
                "search_url": url, "result_url": card.get("result_url", ""),
                "cited_by_url": card.get("cited_by_url", ""), "collection_method": "browser:auto",
                "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "reviewed": False,
            }
            save_records(records)
            f.log("%s %d  <- %s" % (label, card["gs"], short))


def collect_auto(papers, records):
    """Search Scholar for each paper in a browser window and save the matching result's count."""
    try:
        from playwright.sync_api import sync_playwright, Error
    except ImportError as exc:
        raise BrowserUnavailable("Playwright is not installed for this Python. Install it once with: "
                                 "%s -m pip install playwright" % (sys.executable or "python3")) from exc
    headless = bool(f.CFG.get("gs_browser_headless"))
    patience = 0 if headless else int(f.CFG.get("gs_verification_wait_seconds") or 0)
    low, high = f.CFG["gs_delay_seconds"]
    with sync_playwright() as playwright:
        context, channel = open_browser(playwright, Error, headless)
        f.log("   Scholar: searching %d papers in a %s window, %s-%s s apart (about %d min). No input needed."
              % (len(papers), BROWSER_NAMES.get(channel, channel), low, high,
                 round(len(papers) * (low + high) / 120.0) or 1))
        try:
            page = context.pages[0] if context.pages else context.new_page()
            run_searches(page, papers, records, patience, (Error,), context.new_page)
        except Error as exc:
            f.log("   Scholar: the browser stopped (%s). Counts collected so far are saved." % _brief(exc))
        finally:
            try:
                context.close()
            except Error:
                pass
    return records


def collect_automatic(papers, refresh=False):
    """Scholar counts for the pipeline without asking anyone anything. -> all saved records."""
    records = load_records()
    todo = pending(papers, records, refresh)
    return collect_auto(todo, records) if todo else records


# --------------------------------------------------------------------------- #
# Reviewed collection: a person confirms every count
# --------------------------------------------------------------------------- #
def collect(papers, refresh=False, controlled=False):
    records = load_records()
    todo = pending(papers, records, refresh)
    if not todo:
        print("All requested papers already have saved browser or manual counts.")
        return records
    if not sys.stdin.isatty():
        raise RuntimeError("Browser review needs an interactive terminal. Run python3 fse_tot.py citations --gs-browser")
    if not controlled:
        return collect_normal(todo, records)
    try:
        from playwright.sync_api import sync_playwright, Error, TimeoutError as PlaywrightTimeout
    except ImportError as exc:
        raise RuntimeError("Browser mode needs Playwright. Run:\n"
                           "  python3 -m pip install playwright\n"
                           "  python3 -m playwright install chromium") from exc

    profile = os.path.join(f.CACHE_DIR, "scholar_browser_profile")
    print("Browser review: %d papers pending. Confirm titles/authors before accepting a count." % len(todo))
    print("Progress is saved after each accepted paper to", records_path())
    context = None
    try:
        with sync_playwright() as playwright:
            try:
                context = playwright.chromium.launch_persistent_context(
                    profile, headless=False, locale="en-US", viewport={"width": 1280, "height": 900})
                page = context.pages[0] if context.pages else context.new_page()
                last_navigation = 0.0
                for number, paper in enumerate(todo, 1):
                    print("\n[%d/%d] %s" % (number, len(todo), paper["title"]))
                    pause = 15 - (time.monotonic() - last_navigation)
                    if pause > 0:
                        print("Waiting %.0fs before the next search..." % pause)
                        page.wait_for_timeout(pause * 1000)
                    last_navigation = time.monotonic()
                    try:
                        page.goto(f.gs_search_url(paper["title"]), wait_until="domcontentloaded", timeout=60000)
                    except PlaywrightTimeout:
                        print("Navigation timed out. Check the browser; you can wait or skip this paper.")
                        if prompt("Enter to inspect; q = save and quit: ") == "q":
                            break
                    record, stop = review(page, paper)
                    if record is not None:
                        records[paper_key(paper)] = record
                        save_records(records)
                        print("Saved:", record["gs"], "citations")
                    if stop:
                        break
            finally:
                if context is not None:
                    context.close()
    except KeyboardInterrupt:
        print("\nStopped. Previously accepted counts are saved.")
    except Error as exc:
        raise RuntimeError("Browser stopped; accepted counts are saved. "
                           "If Chromium is missing, run python3 -m playwright install chromium.\n" + str(exc)) from exc
    return records


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--refresh", action="store_true", help="review saved counts again; preserve old counts until replaced")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--auto", action="store_true", help="let the script drive the browser and accept matching titles; no prompts")
    mode.add_argument("--controlled", action="store_true", help="use the optional Playwright browser instead of your normal browser")
    args = parser.parse_args()
    try:
        papers = f.load_papers()
        if args.auto:
            collect_automatic(papers, refresh=args.refresh)
        else:
            collect(papers, refresh=args.refresh, controlled=args.controlled)
    except (RuntimeError, ValueError) as exc:
        parser.exit(1, str(exc) + "\n")
    print("Merge saved counts with: python3 fse_tot.py citations --no-gs")


if __name__ == "__main__":
    main()
