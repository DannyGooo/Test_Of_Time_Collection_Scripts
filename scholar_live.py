"""Unattended, uncached Google Scholar lookups through the SerpApi API."""
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import json
import time
from urllib.parse import urlencode

import fse_tot as f
from scholar_browser import auto_select, ranked_results


class SerpApiError(RuntimeError):
    """A provider error that can be logged without exposing the API key."""


class SerpApiLimit(SerpApiError):
    def __init__(self, headers):
        super().__init__("SerpApi returned HTTP 429.")
        self.headers = headers


def retry_delay(headers):
    value = headers.get("Retry-After") or headers.get("retry-after") or ""
    if value.isdigit():
        return max(1, int(value))
    if value:
        try:
            return max(1, parsedate_to_datetime(value).timestamp() - time.time())
        except (TypeError, ValueError, OverflowError):
            pass
    return 3601  # allow a full hourly quota window to clear without a reset time


def wait_for_quota(seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        time.sleep(max(0, min(60, deadline - time.monotonic())))


def matching_result(payload, paper):
    """Use the existing Scholar title/author selector, with explicit API counts only."""
    cards = []
    for row in payload.get("organic_results") or []:
        if not isinstance(row, dict) or not isinstance(row.get("title"), str):
            continue
        cited = (row.get("inline_links") or {}).get("cited_by") or {}
        count = cited.get("total")
        if not f._has_count(count):
            continue
        info = row.get("publication_info") or {}
        summary = info.get("summary") or ""
        authors = summary.split(" - ", 1)[0] if " - " in summary else ""
        if not authors:
            authors = ", ".join(a.get("name") or "" for a in info.get("authors") or [])
        cards.append({"title": row["title"], "authors": authors,
                      "links": [{"text": "Cited by %d" % count, "url": cited.get("link") or ""}]})
    surnames = {parts[-1] for parts in (f.norm_name(a["name"]).split() for a in paper["authors"]) if parts}
    eligible = []
    for card in ranked_results(cards, paper["title"]):
        listed = set(f.norm_name(card["authors"]).split())
        if surnames and (listed or card["similarity"] < 1) and not (surnames & listed):
            continue
        eligible.append(card)
    return auto_select(eligible, paper)


class SerpApi:
    def __init__(self, key):
        self.key = key

    def request(self, path, **params):
        url = "https://serpapi.com/" + path + "?" + urlencode(dict(params, api_key=self.key))
        for attempt in range(3):
            try:
                status, body, headers = f._urlopen(url, {"Accept": "application/json"}, None)
            except f.FetchError:
                status = 0
            if status == 200:
                try:
                    payload = json.loads(body)
                except ValueError:
                    raise SerpApiError("SerpApi returned invalid JSON.") from None
                if not isinstance(payload, dict):
                    raise SerpApiError("SerpApi returned an invalid response.")
                return payload
            if status == 429:
                raise SerpApiLimit(headers)
            if status in (401, 403):
                raise SerpApiError("SerpApi rejected the API key or account (HTTP %d)." % status)
            if status not in (0, 500, 502, 503, 504) or attempt == 2:
                reason = "HTTP %d" % status if status else "network error"
                raise SerpApiError("SerpApi request failed (%s)." % reason)
            time.sleep(2 ** attempt)

    def check_allowance(self, needed):
        # The account response contains the key. Read it in memory only.
        account = self.request("account.json")
        if account.get("error"):
            raise SerpApiError("SerpApi could not report the account allowance.")
        left = account.get("total_searches_left")
        if f._has_count(left) and left < needed:
            raise SerpApiError("SerpApi has %d searches left. At least %d are needed." % (left, needed))

    def search(self, query):
        params = {"engine": "google_scholar", "q": query, "hl": "en", "num": 20, "no_cache": "true"}
        try:
            return self.request("search.json", **params)
        except SerpApiLimit as limit:
            self.check_allowance(1)  # distinguish an hourly limit from exhausted credits
            seconds = retry_delay(limit.headers)
            f.log("   SerpApi hourly limit reached; waiting %.0f s and retrying automatically." % seconds)
            wait_for_quota(seconds)
        return self.request("search.json", **params)

    def paper(self, paper):
        for exact in (True, False):
            title = paper["title"]
            payload = self.search('"%s"' % title if exact else title)
            status = (payload.get("search_metadata") or {}).get("status")
            # SerpApi reports even a legitimately empty search as Success.
            if status not in (None, "Success") or (payload.get("error") and status != "Success"):
                raise SerpApiError("SerpApi could not complete a Scholar search.")
            result = matching_result(payload, paper)
            if result is not None:
                return {"gs": result["gs"], "gs_source": "serpapi", "gs_url": f.gs_search_url(title, exact),
                        "gs_matched_title": result["title"], "gs_matched_authors": result["authors"],
                        "gs_cited_by_url": result["cited_by_url"], "gs_collection_method": f.LIVE_GS_METHOD,
                        "gs_retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        return None
