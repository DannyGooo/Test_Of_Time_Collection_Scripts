#!/usr/bin/env python3
"""Collect Scholar counts using your normal browser; no extra packages needed.

Run: python3 1_citations.py
Read a count in your browser and enter it, or save HTML for local extraction.
Optional controlled-browser mode (--controlled) needs Playwright + Chromium.

Standalone: python3 scholar_browser.py (uses output/papers.json).
"""
import argparse
from datetime import datetime, timezone
import difflib
from html.parser import HTMLParser
import json
import os
import re
import sys
import tempfile
import time
import webbrowser
from urllib.parse import urljoin, urlparse

import fse_tot as f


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
    results = page.locator("div.gs_r.gs_or").evaluate_all("""cards => cards.map(card => ({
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


def collect(papers, refresh=False, controlled=False):
    records = load_records()
    manual = f.read_manual_gs()
    todo = [p for p in papers if paper_key(p) not in manual
            and f.norm_title(p["title"]) not in manual
            and (refresh or paper_key(p) not in records)]
    if not todo:
        print("All requested papers already have saved browser or manual counts.")
        return records
    if not sys.stdin.isatty():
        raise RuntimeError("Browser review needs an interactive terminal. Run python3 1_citations.py --gs-browser")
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
    parser.add_argument("--controlled", action="store_true", help="use the optional Playwright browser instead of your normal browser")
    args = parser.parse_args()
    try:
        collect(f.load_json("papers.json", "papers"), refresh=args.refresh, controlled=args.controlled)
    except (RuntimeError, ValueError) as exc:
        parser.exit(1, str(exc) + "\n")
    print("Merge saved counts with: python3 1_citations.py --no-gs")


if __name__ == "__main__":
    main()
