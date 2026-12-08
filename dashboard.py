#!/usr/bin/env python3
"""Build one self-contained web page that shows the CSV files of an output folder.

    python3 dashboard.py                      # reads output/, writes output/dashboard.html
    python3 dashboard.py runs/<run-id>/output # another output folder
    python3 dashboard.py output page.html     # another file name

The page needs no network and this script needs only the standard library. Every table is written
into the file itself, so the page can also be read in viewers that do not run scripts, such as the
file previews of phone, mail and chat apps. In a normal browser the same page adds tabs, search,
filters and sorting.
"""
import csv
from html import escape as esc
import json
import os
import re
import sys

here = os.path.dirname(os.path.abspath(__file__))
if len(sys.argv) > 3 or any(a.startswith("-") for a in sys.argv[1:]):
    sys.exit(__doc__)
out_dir = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(here, "output"))
html_path = os.path.abspath(sys.argv[2]) if len(sys.argv) > 2 else os.path.join(out_dir, "dashboard.html")
if not os.path.exists(os.path.join(out_dir, "citations.csv")):
    sys.exit("No citations.csv in %s. Run the pipeline steps first." % out_dir)


TEMPLATE = r"""<!DOCTYPE html>
<html lang="en" class="nojs">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>FSE 2027 Test-of-Time Award: papers and committee</title>
<style>
:root {
  --bg: #f6f7f9; --panel: #ffffff; --ink: #1b2430; --muted: #5d6b7c; --line: #dfe4ea; --soft: #eef1f5;
  --accent: #2456a6; --accent-soft: #e4ecf8;
  --ok: #1d6b45; --ok-soft: #e0f2e8; --warn: #8a5a00; --warn-soft: #fbefd3;
  --bad: #a0322b; --bad-soft: #fbe6e3; --neutral-soft: #e9edf2;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #12161c; --panel: #1a2029; --ink: #e6eaf0; --muted: #9aa7b6; --line: #2c3541; --soft: #222a35;
    --accent: #8db4f2; --accent-soft: #223452;
    --ok: #7fd0a3; --ok-soft: #173427; --warn: #e8c06a; --warn-soft: #3a2f12;
    --bad: #f0958c; --bad-soft: #40201d; --neutral-soft: #262f3b;
  }
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--ink);
  font: 14px/1.45 system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif; }
a { color: var(--accent); text-decoration: none; }
a:hover { text-decoration: underline; }
header { padding: 22px 28px 0; }
h1 { margin: 0 0 4px; font-size: 21px; font-weight: 650; letter-spacing: -0.01em; }
.sub { color: var(--muted); margin: 0 0 16px; }
nav { display: flex; gap: 2px; flex-wrap: wrap; border-bottom: 1px solid var(--line); }
nav button { font: inherit; color: var(--muted); background: none; border: 0; border-bottom: 2px solid transparent;
  padding: 9px 14px; cursor: pointer; margin-bottom: -1px; }
nav button:hover { color: var(--ink); }
nav button[aria-selected="true"] { color: var(--accent); border-bottom-color: var(--accent); font-weight: 600; }
nav .n { font-variant-numeric: tabular-nums; color: var(--muted); font-weight: 400; margin-left: 4px; }
main { padding: 20px 28px 48px; }
section[hidden] { display: none; }
h2 { font-size: 15px; margin: 0 0 10px; font-weight: 650; }
.note { color: var(--muted); margin: 0 0 12px; max-width: 90ch; }
.kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 12px; margin-bottom: 20px; }
.kpi { background: var(--panel); border: 1px solid var(--line); border-radius: 8px; padding: 14px 16px; }
.kpi .v { font-size: 26px; font-weight: 650; font-variant-numeric: tabular-nums; line-height: 1.1; }
.kpi .l { color: var(--muted); margin-top: 4px; }
.kpi .d { color: var(--muted); font-size: 12.5px; margin-top: 2px; }
.grid2 { display: grid; grid-template-columns: minmax(0, 3fr) minmax(0, 2fr); gap: 16px; align-items: start; }
@media (max-width: 980px) { .grid2 { grid-template-columns: 1fr; } }
.card { background: var(--panel); border: 1px solid var(--line); border-radius: 8px; padding: 16px; margin-bottom: 16px; }
.bars { display: grid; grid-template-columns: 22px minmax(0, 1fr) minmax(90px, 38%) 44px; gap: 6px 10px; align-items: center; }
.bars .t { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.bars .r, .bars .c { color: var(--muted); font-variant-numeric: tabular-nums; text-align: right; }
.bars .c { color: var(--ink); }
.bars .bar { height: 12px; background: var(--soft); border-radius: 3px; overflow: hidden; }
.bars .bar i { display: block; height: 100%; background: var(--accent); border-radius: 3px; }
.people { list-style: none; margin: 0; padding: 0; }
.people li { display: flex; gap: 10px; padding: 6px 0; border-top: 1px solid var(--line); }
.people li:first-child { border-top: 0; }
.people .o { color: var(--muted); width: 20px; text-align: right; font-variant-numeric: tabular-nums; flex: none; }
.people .a { color: var(--muted); font-size: 12.5px; }
ul.plain { margin: 0; padding-left: 18px; color: var(--muted); }
ul.plain li { margin: 3px 0; }
.tools { display: flex; gap: 10px; flex-wrap: wrap; align-items: center; margin-bottom: 10px; }
.tools input[type=search], .tools select { font: inherit; color: var(--ink); background: var(--panel);
  border: 1px solid var(--line); border-radius: 6px; padding: 6px 10px; }
.tools input[type=search] { width: min(340px, 100%); }
.tools .count { color: var(--muted); margin-left: auto; font-variant-numeric: tabular-nums; }
.wrap { background: var(--panel); border: 1px solid var(--line); border-radius: 8px; overflow-x: auto; }
table { border-collapse: collapse; width: 100%; }
th, td { padding: 8px 12px; text-align: left; vertical-align: top; border-bottom: 1px solid var(--line); }
tbody tr:last-child td { border-bottom: 0; }
tbody tr:hover { background: var(--soft); }
th { font-size: 12px; font-weight: 600; color: var(--muted); white-space: nowrap; background: var(--panel);
  position: sticky; top: 0; cursor: pointer; user-select: none; }
th.nosort { cursor: default; }
th .arrow { display: inline-block; width: 10px; color: var(--accent); }
td.num, th.num { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }
td .small { color: var(--muted); font-size: 12.5px; }
td.nw { white-space: nowrap; }
td.title { min-width: 280px; max-width: 520px; }
td.wide { min-width: 220px; max-width: 420px; }
.badge { display: inline-block; padding: 1px 8px; border-radius: 10px; font-size: 12px; font-weight: 600; white-space: nowrap; }
.b-ok { background: var(--ok-soft); color: var(--ok); }
.b-accent { background: var(--accent-soft); color: var(--accent); }
.b-warn { background: var(--warn-soft); color: var(--warn); }
.b-bad { background: var(--bad-soft); color: var(--bad); }
.b-neutral { background: var(--neutral-soft); color: var(--muted); }
.svc { display: flex; flex-wrap: wrap; gap: 2px 10px; }
.svc b { font-weight: 600; font-size: 12px; color: var(--muted); margin-right: 3px; }
.svc span { white-space: nowrap; font-variant-numeric: tabular-nums; }
.pager { display: flex; gap: 8px; align-items: center; justify-content: flex-end; margin-top: 10px; color: var(--muted); }
.pager button { font: inherit; color: var(--ink); background: var(--panel); border: 1px solid var(--line);
  border-radius: 6px; padding: 4px 10px; cursor: pointer; }
.pager button:disabled { opacity: .45; cursor: default; }
.empty { padding: 24px; text-align: center; color: var(--muted); }
h2.gap { margin-top: 22px; }
/* Shown as-is when scripts do not run (file previews in mail and chat apps): every section, no controls. */
.nojs nav, .nojs .tools, .nojs .pager { display: none; }
.only-nojs { display: none; }
.nojs .only-nojs { display: block; }
h2.sec { font-size: 18px; margin: 28px 0 10px; padding-top: 14px; border-top: 1px solid var(--line); }
@media (max-width: 640px) {
  header { padding: 16px 14px 0; } main { padding: 14px 14px 40px; }
  th, td { padding: 7px 9px; } td.title { min-width: 220px; } td.wide { min-width: 170px; }
}
</style>
</head>
<body>
<header>
  <h1>FSE 2027 Test-of-Time Award</h1>
  <p class="sub" id="sub">__SUB__</p>
  <nav role="tablist" id="nav"></nav>
</header>
<main>
  <section id="overview">__OVERVIEW__</section>
  <h2 class="only-nojs sec">Papers</h2>
  <section id="papers">__PAPERS__</section>
  <h2 class="only-nojs sec">Committee and reserves</h2>
  <section id="committee">__COMMITTEE__</section>
  <h2 class="only-nojs sec">PC pool</h2>
  <section id="pool">__POOL__</section>
  <h2 class="only-nojs sec">Candidate authors</h2>
  <section id="authors">__AUTHORS__</section>
</main>
<script id="data" type="application/json">__DATA__</script>
<script>
"use strict";
document.documentElement.classList.remove("nojs");
const D = JSON.parse(document.getElementById("data").textContent);
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const num = (s) => (s === "" || s == null || isNaN(+s) ? null : +s);
const fmt = (s) => (num(s) == null ? "" : (+s).toLocaleString("en-US"));
const badge = (text, kind) => text ? `<span class="badge b-${kind}">${esc(text)}</span>` : "";
const safeUrl = (u) => /^https?:\/\//.test(u || "") ? u : "";
const link = (url, text) => safeUrl(url) ? `<a href="${esc(url)}" target="_blank" rel="noopener">${text}</a>` : text;
const list = (s) => (s || "").split(";").map((x) => x.trim()).filter(Boolean);

// ---- derive ----
const candByKey = {};
D.candidates.forEach((c) => { candByKey[c.doi || c.title] = c; });
D.citations.forEach((p) => {
  const c = candByKey[p.doi || p.title];
  p.status = c ? (c.status === "SHORTLIST" ? "Shortlist" : "Backup") : "";
  p.main = c && c.main_list === "yes";
  p.cand = c || null;
});
const picked = {};
D.shortlist.forEach((s) => { picked[s.name] = s.status === "SHORTLIST" ? "Committee" : "Reserve"; });
D.pool.forEach((m) => {
  m.state = picked[m.name] || (m.conflicts ? "Conflict"
    : m.seniority === "junior" ? "Junior"
    : m.seniority ? "Eligible, not picked" : "Not assessed");
});
const STATE_KIND = {"Committee": "ok", "Reserve": "accent", "Conflict": "bad", "Junior": "warn",
                    "Eligible, not picked": "accent", "Not assessed": "neutral"};
const SOURCE_NAME = {gs: "Google Scholar", openalex: "OpenAlex", s2: "Semantic Scholar", crossref: "Crossref", max: "highest of OpenAlex, Semantic Scholar and Crossref"};
const committee = D.shortlist.filter((s) => s.status === "SHORTLIST");
const reserve = D.shortlist.filter((s) => s.status !== "SHORTLIST");
const count = (arr, f) => arr.filter(f).length;

function services(s) {
  const groups = {};
  list(s).forEach((x) => { const m = /^([A-Za-z]+)(\d{4})$/.exec(x); if (m) (groups[m[1]] = groups[m[1]] || []).push("’" + m[2].slice(2)); });
  return `<div class="svc">` + Object.keys(groups).map((g) => `<span><b>${esc(g)}</b>${esc(groups[g].join(" "))}</span>`).join("") + `</div>`;
}
const SHORT = {gs: "Scholar", openalex: "OpenAlex", s2: "Semantic Scholar", crossref: "Crossref"};
const sources = (s) => esc(list(s).map((x) => SHORT[x] || x).join(", "));
const lines = (s) => list(s).map(esc).join("<br>");

// ---- generic table ----
function makeTable(host, opt) {
  const st = {q: "", f: "", key: opt.sort || null, dir: opt.dir || 1, page: 0};
  const size = opt.pageSize || 0;
  host.innerHTML = `<div class="tools">
      <input type="search" placeholder="${esc(opt.placeholder || "Search")}" aria-label="Search">
      ${opt.filter ? `<select aria-label="${esc(opt.filter.label)}"><option value="">${esc(opt.filter.label)}: all</option>${opt.filter.values.map((v) => `<option>${esc(v)}</option>`).join("")}</select>` : ""}
      <span class="count"></span></div>
    <div class="wrap"><table><thead><tr></tr></thead><tbody></tbody></table></div><div class="pager"></div>`;
  const input = host.querySelector("input"), select = host.querySelector("select");
  const head = host.querySelector("thead tr"), body = host.querySelector("tbody");
  const hay = new Map(opt.rows.map((r) => [r, Object.values(r).filter((v) => typeof v === "string").join(" ").toLowerCase()]));
  function draw() {
    const words = st.q.toLowerCase().split(/\s+/).filter(Boolean);
    let rows = opt.rows.filter((r) => (!st.f || opt.filter.get(r) === st.f) && words.every((w) => hay.get(r).includes(w)));
    const col = opt.cols.find((c) => c.k === st.key);
    if (col) {
      const val = col.val || ((r) => r[col.k]);
      rows = rows.slice().sort((a, b) => {
        let x = val(a), y = val(b);
        if (col.num) { x = num(x); y = num(y); if (x == null || y == null) return (x == null) - (y == null); return (x - y) * st.dir; }
        x = String(x || ""); y = String(y || "");
        if (!x || !y) return !x - !y;
        return x.localeCompare(y) * st.dir;
      });
    }
    head.innerHTML = opt.cols.map((c) => `<th class="${c.num ? "num" : ""}${c.nosort ? " nosort" : ""}" data-k="${c.nosort ? "" : c.k}"${c.tip ? ` title="${esc(c.tip)}"` : ""}>${esc(c.label)}<span class="arrow">${st.key === c.k && !c.nosort ? (st.dir > 0 ? "▲" : "▼") : ""}</span></th>`).join("");
    const pages = size ? Math.max(1, Math.ceil(rows.length / size)) : 1;
    st.page = Math.min(st.page, pages - 1);
    const shown = size ? rows.slice(st.page * size, (st.page + 1) * size) : rows;
    body.innerHTML = shown.length ? shown.map((r) => `<tr>${opt.cols.map((c) => `<td class="${c.num ? "num" : ""} ${c.cls || ""}">${c.html ? c.html(r) : c.num ? fmt(r[c.k]) : esc(r[c.k])}</td>`).join("")}</tr>`).join("")
      : `<tr><td class="empty" colspan="${opt.cols.length}">No rows match.</td></tr>`;
    host.querySelector(".count").textContent = rows.length === opt.rows.length ? `${rows.length.toLocaleString("en-US")} rows` : `${rows.length.toLocaleString("en-US")} of ${opt.rows.length.toLocaleString("en-US")} rows`;
    const pager = host.querySelector(".pager");
    pager.innerHTML = pages > 1 ? `<button data-d="-1" ${st.page ? "" : "disabled"}>Previous</button><span>Page ${st.page + 1} of ${pages}</span><button data-d="1" ${st.page < pages - 1 ? "" : "disabled"}>Next</button>` : "";
  }
  input.addEventListener("input", () => { st.q = input.value; st.page = 0; draw(); });
  if (select) select.addEventListener("change", () => { st.f = select.value; st.page = 0; draw(); });
  head.addEventListener("click", (e) => {
    const th = e.target.closest("th"); if (!th || !th.dataset.k) return;
    const c = opt.cols.find((x) => x.k === th.dataset.k);
    if (st.key === c.k) st.dir = -st.dir; else { st.key = c.k; st.dir = c.num && !c.asc ? -1 : 1; }
    st.page = 0; draw();
  });
  host.querySelector(".pager").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) { st.page += +b.dataset.d; draw(); host.scrollIntoView({block: "start"}); } });
  draw();
}

// ---- overview ----
(function () {
  const rankBy = D.meta.rank_by || "gs";
  $("sub").textContent = `Candidate papers from FSE 2017 and a proposed selection committee.` +
    (D.meta.generated ? ` Data generated ${D.meta.generated}.` : "") + ` Every row needs a human check before use.`;
  const shortlistN = count(D.citations, (p) => p.status === "Shortlist"), backupN = count(D.citations, (p) => p.status === "Backup");
  const conflicts = count(D.pool, (m) => m.conflicts), assessed = count(D.pool, (m) => m.seniority);
  const top = D.citations.filter((p) => p.main).sort((a, b) => num(a.rank) - num(b.rank));
  const key = D.citations.some((p) => num(p[rankBy]) != null) && rankBy !== "max" ? rankBy : "openalex";
  const maxV = Math.max(1, ...top.map((p) => num(p[key]) || 0));
  const manualGs = count(D.citations, (p) => list(p.manual_sources).includes("gs"));
  const countries = new Set(committee.map((m) => m.country).filter(Boolean)).size;
  const person = (m) => `<li><span class="o">${esc(m.order)}</span><div>${link(m.dblp_url, esc(m.name))}<div class="a">${esc(m.affiliation)}${m.country ? " · " + esc(m.country) : ""}${m.seniority ? " · " + esc(m.seniority) : ""}</div></div></li>`;
  $("overview").innerHTML = `
    <div class="kpis">
      <div class="kpi"><div class="v">${D.citations.length}</div><div class="l">FSE 2017 research papers</div><div class="d">ranked by ${esc(SOURCE_NAME[rankBy] || rankBy)}</div></div>
      <div class="kpi"><div class="v">${shortlistN + backupN}</div><div class="l">Candidate papers</div><div class="d">${shortlistN} shortlisted, ${backupN} backup</div></div>
      <div class="kpi"><div class="v">${D.authors.length}</div><div class="l">Candidate authors</div><div class="d">checked for conflicts</div></div>
      <div class="kpi"><div class="v">${D.pool.length.toLocaleString("en-US")}</div><div class="l">PC members in the pool</div><div class="d">${conflicts} with a conflict, ${assessed} assessed for seniority</div></div>
      <div class="kpi"><div class="v">${committee.length}</div><div class="l">Proposed committee</div><div class="d">${reserve.length} reserves, ${countries} countries</div></div>
    </div>
    <div class="grid2">
      <div>
        <div class="card"><h2>Main list: top ${top.length} papers by ${esc(SOURCE_NAME[key] || key)} citations</h2>
          <div class="bars">${top.map((p) => `<div class="r">${esc(p.rank)}</div><div class="t" title="${esc(p.title)}">${link(p.doi ? "https://doi.org/" + p.doi : "", esc(p.title))}</div><div class="bar"><i style="width:${(100 * (num(p[key]) || 0) / maxV).toFixed(1)}%"></i></div><div class="c">${fmt(p[key])}</div>`).join("")}</div>
        </div>
        <div class="card"><h2>Before using these results</h2>
          <ul class="plain">
            ${manualGs ? `<li>${manualGs} of ${D.citations.length} Google Scholar counts were entered by hand; none were verified from Scholar profiles by the script.</li>` : ""}
            <li>Citation counts differ per source and change daily.</li>
            <li>Not detectable automatically: advisor and advisee relations, personal or family ties, joint grants without joint papers, very recent moves.</li>
            <li>Seniority is years since the first DBLP paper; a DBLP match marked ambiguous may be a namesake.</li>
            <li>Balance checks are limited to a per-country cap and one person per institution.</li>
          </ul>
        </div>
      </div>
      <div>
        <div class="card"><h2>Proposed committee (${committee.length})</h2><ul class="people">${committee.map(person).join("")}</ul></div>
      </div>
    </div>`;
})();

// ---- papers ----
(function () {
  const withRank = (k) => (p) => fmt(p[k]) + (p.cand && p.cand["rank_" + k] ? `<div class="small">#${esc(p.cand["rank_" + k])}</div>` : "");
  $("papers").innerHTML = `<p class="note">All ${D.citations.length} research papers with their citation counts per source. For candidate papers, the small number under a count is the paper's position within that source. A paper is shortlisted if any source puts it in its top group, and a backup if it falls in the group after that.</p><div id="papersT"></div>`;
  makeTable($("papersT"), {
    rows: D.citations, sort: "rank", placeholder: "Search title or author",
    filter: {label: "Status", values: ["Shortlist", "Backup", "Not a candidate"], get: (p) => p.status || "Not a candidate"},
    cols: [
      {k: "rank", label: "Rank", num: true, asc: true},
      {k: "title", label: "Paper", cls: "title", html: (p) => `${link(p.doi ? "https://doi.org/" + p.doi : "", esc(p.title))}<div class="small">${esc(list(p.authors).join(", "))}</div>`},
      {k: "status", label: "Status", tip: "Sources that selected the paper are listed under the status", html: (p) => badge(p.status, p.status === "Shortlist" ? "ok" : "accent") + (p.cand ? `<div class="small">${sources(p.cand.shortlist_sources || p.cand.backup_sources)}</div>` : "")},
      {k: "gs", label: "Scholar", num: true, html: withRank("gs")},
      {k: "openalex", label: "OpenAlex", num: true, html: withRank("openalex")},
      {k: "s2", label: "Semantic Scholar", num: true, html: withRank("s2")},
      {k: "crossref", label: "Crossref", num: true, html: withRank("crossref")},
      {k: "manual_sources", label: "Entered by hand", html: (p) => sources(p.manual_sources)},
      {k: "gs_url", label: "", nosort: true, html: (p) => link(p.gs_url, "Scholar")},
    ],
  });
})();

// ---- committee ----
(function () {
  const cols = [
    {k: "order", label: "#", num: true, asc: true},
    {k: "name", label: "Name", cls: "nw", html: (m) => `${link(m.dblp_url, esc(m.name))}${m.dblp_match && m.dblp_match !== "exact" ? `<div class="small">DBLP match: ${esc(m.dblp_match)}</div>` : ""}`},
    {k: "affiliation", label: "Affiliation", cls: "wide", html: (m) => `${esc(m.affiliation)}<div class="small">${esc(m.country)}</div>`},
    {k: "seniority", label: "Seniority", html: (m) => `${esc(m.seniority)}<div class="small">first paper ${esc(m.first_pub_year)}</div>`},
    {k: "n_pubs", label: "Papers", num: true, tip: "Publications on DBLP"},
    {k: "n_core", label: "Core venue", num: true, tip: "Publications in core software-engineering venues"},
    {k: "n_services", label: "PCs", num: true, tip: "Number of ICSE/FSE/ASE program committees served on"},
    {k: "services", label: "PC service", nosort: true, cls: "wide", html: (m) => services(m.services)},
    {k: "roles", label: "Chair roles", cls: "wide", html: (m) => `<span class="small">${lines(m.roles)}</span>`},
    {k: "soft_flags", label: "Flags to review", cls: "wide", html: (m) => m.soft_flags ? `<span class="small">${lines(m.soft_flags)}</span>` : ""},
    {k: "score", label: "Score", num: true, html: (m) => esc(m.score)},
  ];
  $("committee").innerHTML = `<p class="note">People are ordered by a score built from PC service, chair roles, core-venue publications and seniority, with at most one person per institution and a cap per country. Flags do not exclude a person but should be reviewed.</p>
    <h2>Proposed committee (${committee.length})</h2><div id="commT"></div>
    <h2 class="gap">Reserve list (${reserve.length})</h2><div id="resT"></div>`;
  makeTable($("commT"), {rows: committee, cols, sort: "order", placeholder: "Search committee"});
  makeTable($("resT"), {rows: reserve, cols, sort: "order", placeholder: "Search reserves"});
})();

// ---- pool ----
(function () {
  const order = ["Committee", "Reserve", "Eligible, not picked", "Junior", "Conflict", "Not assessed"];
  $("pool").innerHTML = `<p class="note">Everyone who served on a research-track program committee in the collected years. "Conflict" means the person is an author of a candidate paper, a recent co-author of one, or at the same institution. "Not assessed" means no seniority lookup was done for the person, for example because they served on too few committees.</p><div id="poolT"></div>`;
  makeTable($("poolT"), {
    rows: D.pool, sort: "n_services", dir: -1, pageSize: 100, placeholder: "Search name, affiliation, country, conflict",
    filter: {label: "Outcome", values: order.filter((s) => D.pool.some((m) => m.state === s)), get: (m) => m.state},
    cols: [
      {k: "name", label: "Name", cls: "nw", html: (m) => link(m.dblp_url, esc(m.name))},
      {k: "state", label: "Outcome", html: (m) => badge(m.state, STATE_KIND[m.state])},
      {k: "affiliation", label: "Affiliation", cls: "wide", html: (m) => `${esc(m.affiliation)}<div class="small">${esc(m.country)}</div>`},
      {k: "n_services", label: "PCs", num: true, tip: "Number of ICSE/FSE/ASE program committees served on"},
      {k: "services", label: "PC service", nosort: true, cls: "wide", html: (m) => services(m.services)},
      {k: "roles", label: "Chair roles", cls: "wide", html: (m) => `<span class="small">${lines(m.roles)}</span>`},
      {k: "conflicts", label: "Conflicts and flags", cls: "wide", html: (m) => `<span class="small">${lines([m.conflicts, m.soft_flags].filter(Boolean).join("; "))}</span>`},
      {k: "seniority", label: "Seniority", html: (m) => m.seniority ? `${esc(m.seniority)}<div class="small">first paper ${esc(m.first_pub_year)}</div>` : ""},
      {k: "score", label: "Score", num: true, html: (m) => m.seniority ? esc(m.score) : ""},
    ],
  });
})();

// ---- authors ----
(function () {
  $("authors").innerHTML = `<p class="note">Authors of the candidate papers and the affiliations used for the conflict checks. "Paper rank" is the main-ranking position of the author's candidate paper or papers.</p><div id="authT"></div>`;
  makeTable($("authT"), {
    rows: D.authors, sort: "candidate_paper_ranks", placeholder: "Search author or institution",
    cols: [
      {k: "author", label: "Author", html: (a) => link(a.dblp_url, esc(a.author))},
      {k: "candidate_paper_ranks", label: "Paper rank", num: true, asc: true, val: (a) => list(a.candidate_paper_ranks)[0], html: (a) => esc(list(a.candidate_paper_ranks).join(", "))},
      {k: "affiliation_dblp", label: "Affiliation (DBLP)", cls: "wide"},
      {k: "affiliation_openalex_current", label: "Current affiliations (OpenAlex)", cls: "wide", html: (a) => `<span class="small">${lines(a.affiliation_openalex_current)}</span>`},
      {k: "affiliation_at_paper_time", label: "Affiliation in 2017", cls: "wide"},
      {k: "n_coauthors_dblp", label: "Co-authors", num: true, tip: "Number of co-authors on DBLP"},
    ],
  });
})();

// ---- tabs ----
(function () {
  const tabs = [["overview", "Overview", ""], ["papers", "Papers", D.citations.length], ["committee", "Committee", D.shortlist.length],
                ["pool", "PC pool", D.pool.length.toLocaleString("en-US")], ["authors", "Candidate authors", D.authors.length]];
  const nav = $("nav");
  nav.innerHTML = tabs.map(([id, label, n]) => `<button role="tab" data-id="${id}">${label}${n !== "" ? `<span class="n">${n}</span>` : ""}</button>`).join("");
  function show(id) {
    if (!tabs.some((t) => t[0] === id)) id = "overview";
    tabs.forEach(([t]) => { $(t).hidden = t !== id; });
    nav.querySelectorAll("button").forEach((b) => b.setAttribute("aria-selected", b.dataset.id === id));
    if (location.hash && location.hash.slice(1) !== id || (!location.hash && id !== "overview")) history.replaceState(null, "", "#" + id);
  }
  nav.addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) show(b.dataset.id); });
  show(location.hash.slice(1));
})();
</script>
</body>
</html>
"""


def rows(name, keep):
    path = os.path.join(out_dir, name)
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8-sig", newline="") as stream:
        return [{k: (r.get(k) or "").strip() for k in keep} for r in csv.DictReader(stream)]


data = {
    "citations": rows("citations.csv", ["rank", "title", "authors", "gs", "gs_source", "openalex", "s2", "crossref",
                                        "manual_sources", "doi", "pages", "gs_url", "gs_retrieved_at"]),
    "candidates": rows("candidates.csv", ["title", "doi", "status", "main_list", "rank_gs", "rank_openalex", "rank_s2",
                                          "rank_crossref", "shortlist_sources", "backup_sources"]),
    "shortlist": rows("committee_shortlist.csv", ["status", "order", "name", "affiliation", "country", "seniority",
                                                  "first_pub_year", "career_years", "n_pubs", "n_core", "n_services",
                                                  "services", "roles", "score", "soft_flags", "dblp_match", "dblp_url"]),
    "pool": rows("pc_members_assessed.csv", ["name", "affiliation", "country", "seniority", "first_pub_year", "n_pubs",
                                             "n_core", "n_services", "services", "roles", "score", "soft_flags",
                                             "dblp_match", "dblp_url", "conflicts"]),
    "authors": rows("candidate_authors.csv", ["author", "candidate_paper_ranks", "affiliation_dblp",
                                              "affiliation_openalex_current", "affiliation_at_paper_time",
                                              "n_coauthors_dblp", "dblp_url"]),
    "meta": {"generated": "", "rank_by": ""},
}
report = os.path.join(out_dir, "report.md")
if os.path.exists(report):
    text = open(report, encoding="utf-8").read()
    m = re.search(r"Generated (\d{4}-\d{2}-\d{2})", text)
    data["meta"]["generated"] = m.group(1) if m else ""
    m = re.search(r"ranked by: (\w+)", text)
    data["meta"]["rank_by"] = m.group(1) if m else ""



# --------------------------------------------------------------------------- #
# The same content as plain HTML, shown when scripts do not run. The script in the page
# rebuilds every section when it does run, so keep the two in step.
# --------------------------------------------------------------------------- #
SOURCE_NAME = {"gs": "Google Scholar", "openalex": "OpenAlex", "s2": "Semantic Scholar", "crossref": "Crossref",
               "max": "highest of OpenAlex, Semantic Scholar and Crossref"}
SHORT = {"gs": "Scholar", "openalex": "OpenAlex", "s2": "Semantic Scholar", "crossref": "Crossref"}
STATE_KIND = {"Committee": "ok", "Reserve": "accent", "Conflict": "bad", "Junior": "warn",
              "Eligible, not picked": "accent", "Not assessed": "neutral"}


def num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def fmt(value):
    n = num(value)
    return "" if n is None else ("{:,}".format(int(n)) if n == int(n) else str(n))


def parts(value):
    return [x.strip() for x in (value or "").split(";") if x.strip()]


def link(url, text):
    if re.match(r"https?://", url or ""):
        return '<a href="%s" target="_blank" rel="noopener">%s</a>' % (esc(url), text)
    return text


def badge(text, kind):
    return '<span class="badge b-%s">%s</span>' % (kind, esc(text)) if text else ""


def small(text):
    return '<div class="small">%s</div>' % text


def lines(value):
    return "<br>".join(esc(x) for x in parts(value))


def sources(value):
    return esc(", ".join(SHORT.get(x, x) for x in parts(value)))


def services(value):
    groups = {}
    for item in parts(value):
        m = re.fullmatch(r"([A-Za-z]+)(\d{4})", item)
        if m:
            groups.setdefault(m.group(1), []).append("’" + m.group(2)[2:])
    return '<div class="svc">%s</div>' % "".join(
        "<span><b>%s</b>%s</span>" % (esc(g), esc(" ".join(years))) for g, years in groups.items())


def table(columns, records):
    """columns: (label, css class, cell function)."""
    head = "".join('<th class="nosort %s">%s</th>' % ("num" if "num" in css.split() else "", esc(label))
                   for label, css, _ in columns)
    body = "".join("<tr>%s</tr>" % "".join('<td class="%s">%s</td>' % (css, cell(r)) for _, css, cell in columns)
                   for r in records) or '<tr><td class="empty" colspan="%d">No rows.</td></tr>' % len(columns)
    return '<div class="wrap"><table><thead><tr>%s</tr></thead><tbody>%s</tbody></table></div>' % (head, body)


candidate = {c["doi"] or c["title"]: c for c in data["candidates"]}
papers = []
for p in data["citations"]:
    c = candidate.get(p["doi"] or p["title"])
    papers.append(dict(p, cand=c, status=("Shortlist" if c["status"] == "SHORTLIST" else "Backup") if c else "",
                       main=bool(c) and c["main_list"] == "yes"))
picked = {m["name"]: "Committee" if m["status"] == "SHORTLIST" else "Reserve" for m in data["shortlist"]}
pool = [dict(m, state=picked.get(m["name"]) or ("Conflict" if m["conflicts"] else "Junior" if m["seniority"] == "junior"
                                                else "Eligible, not picked" if m["seniority"] else "Not assessed"))
        for m in data["pool"]]
committee = [m for m in data["shortlist"] if m["status"] == "SHORTLIST"]
reserve = [m for m in data["shortlist"] if m["status"] != "SHORTLIST"]
order = lambda key: (lambda r: (num(r[key]) is None, num(r[key]) or 0))      # noqa: E731


def doi_link(p):
    return link("https://doi.org/" + p["doi"] if p["doi"] else "", esc(p["title"]))


def render_overview():
    rank_by = data["meta"]["rank_by"] or "gs"
    shortlisted = sum(p["status"] == "Shortlist" for p in papers)
    backups = sum(p["status"] == "Backup" for p in papers)
    top = sorted((p for p in papers if p["main"]), key=order("rank"))
    key = rank_by if rank_by != "max" and any(num(p.get(rank_by)) is not None for p in papers) else "openalex"
    highest = max([num(p[key]) or 0 for p in top] + [1])
    by_hand = sum("gs" in parts(p["manual_sources"]) for p in papers)
    kpis = [
        (len(papers), "FSE 2017 research papers", "ranked by %s" % SOURCE_NAME.get(rank_by, rank_by)),
        (shortlisted + backups, "Candidate papers", "%d shortlisted, %d backup" % (shortlisted, backups)),
        (len(data["authors"]), "Candidate authors", "checked for conflicts"),
        ("{:,}".format(len(pool)), "PC members in the pool", "%d with a conflict, %d assessed for seniority" % (
            sum(bool(m["conflicts"]) for m in pool), sum(bool(m["seniority"]) for m in pool))),
        (len(committee), "Proposed committee", "%d reserves, %d countries" % (
            len(reserve), len({m["country"] for m in committee if m["country"]}))),
    ]
    bars = "".join(
        '<div class="r">%s</div><div class="t" title="%s">%s</div><div class="bar"><i style="width:%.1f%%"></i></div>'
        '<div class="c">%s</div>' % (esc(p["rank"]), esc(p["title"]), doi_link(p),
                                     100 * (num(p[key]) or 0) / highest, fmt(p[key])) for p in top)
    people = "".join(
        '<li><span class="o">%s</span><div>%s<div class="a">%s</div></div></li>' % (
            esc(m["order"]), link(m["dblp_url"], esc(m["name"])),
            esc(" · ".join(x for x in (m["affiliation"], m["country"], m["seniority"]) if x))) for m in committee)
    caveats = [
        "%d of %d Google Scholar counts were entered by hand; none were verified from Scholar profiles by the script."
        % (by_hand, len(papers)) if by_hand else "",
        "Citation counts differ per source and change daily.",
        "Not detectable automatically: advisor and advisee relations, personal or family ties, joint grants without "
        "joint papers, very recent moves.",
        "Seniority is years since the first DBLP paper; a DBLP match marked ambiguous may be a namesake.",
        "Balance checks are limited to a per-country cap and one person per institution.",
    ]
    return (
        '<div class="kpis">%s</div><div class="grid2"><div>'
        '<div class="card"><h2>Main list: top %d papers by %s citations</h2><div class="bars">%s</div></div>'
        '<div class="card"><h2>Before using these results</h2><ul class="plain">%s</ul></div></div>'
        '<div><div class="card"><h2>Proposed committee (%d)</h2><ul class="people">%s</ul></div></div></div>' % (
            "".join('<div class="kpi"><div class="v">%s</div><div class="l">%s</div><div class="d">%s</div></div>'
                    % (v, esc(label), esc(detail)) for v, label, detail in kpis),
            len(top), esc(SOURCE_NAME.get(key, key)), bars,
            "".join("<li>%s</li>" % esc(c) for c in caveats if c), len(committee), people))


def render_papers():
    def count(key):
        return lambda p: fmt(p[key]) + (small("#" + esc(p["cand"]["rank_" + key]))
                                        if p["cand"] and p["cand"]["rank_" + key] else "")
    columns = [
        ("Rank", "num", lambda p: fmt(p["rank"])),
        ("Paper", "title", lambda p: doi_link(p) + small(esc(", ".join(parts(p["authors"]))))),
        ("Status", "", lambda p: badge(p["status"], "ok" if p["status"] == "Shortlist" else "accent") + (
            small(sources(p["cand"]["shortlist_sources"] or p["cand"]["backup_sources"])) if p["cand"] else "")),
        ("Scholar", "num", count("gs")), ("OpenAlex", "num", count("openalex")),
        ("Semantic Scholar", "num", count("s2")), ("Crossref", "num", count("crossref")),
        ("Entered by hand", "", lambda p: sources(p["manual_sources"])),
        ("", "", lambda p: link(p["gs_url"], "Scholar")),
    ]
    return ('<p class="note">All %d research papers with their citation counts per source. For candidate papers, the '
            "small number under a count is the paper's position within that source. A paper is shortlisted if any "
            "source puts it in its top group, and a backup if it falls in the group after that.</p>" % len(papers)
            + table(columns, sorted(papers, key=order("rank"))))


def person_columns():
    return [
        ("Affiliation", "wide", lambda m: esc(m["affiliation"]) + small(esc(m["country"]))),
        ("PCs", "num", lambda m: fmt(m["n_services"])),
        ("PC service", "wide", lambda m: services(m["services"])),
        ("Chair roles", "wide", lambda m: '<span class="small">%s</span>' % lines(m["roles"])),
    ]


def seniority(m):
    return esc(m["seniority"]) + small("first paper " + esc(m["first_pub_year"])) if m["seniority"] else ""


def render_committee():
    affiliation, pcs, service, roles = person_columns()
    columns = [
        ("#", "num", lambda m: fmt(m["order"])),
        ("Name", "nw", lambda m: link(m["dblp_url"], esc(m["name"])) + (
            small("DBLP match: " + esc(m["dblp_match"])) if m["dblp_match"] not in ("", "exact") else "")),
        affiliation, ("Seniority", "", seniority),
        ("Papers", "num", lambda m: fmt(m["n_pubs"])), ("Core venue", "num", lambda m: fmt(m["n_core"])),
        pcs, service, roles,
        ("Flags to review", "wide", lambda m: '<span class="small">%s</span>' % lines(m["soft_flags"])),
        ("Score", "num", lambda m: esc(m["score"])),
    ]
    return ('<p class="note">People are ordered by a score built from PC service, chair roles, core-venue publications '
            "and seniority, with at most one person per institution and a cap per country. Flags do not exclude a "
            "person but should be reviewed.</p>"
            "<h2>Proposed committee (%d)</h2>%s<h2 class=\"gap\">Reserve list (%d)</h2>%s" % (
                len(committee), table(columns, sorted(committee, key=order("order"))),
                len(reserve), table(columns, sorted(reserve, key=order("order")))))


def render_pool():
    affiliation, pcs, service, roles = person_columns()
    columns = [
        ("Name", "nw", lambda m: link(m["dblp_url"], esc(m["name"]))),
        ("Outcome", "", lambda m: badge(m["state"], STATE_KIND[m["state"]])),
        affiliation, pcs, service, roles,
        ("Conflicts and flags", "wide", lambda m: '<span class="small">%s</span>' % lines(
            "; ".join(x for x in (m["conflicts"], m["soft_flags"]) if x))),
        ("Seniority", "", seniority),
        ("Score", "num", lambda m: esc(m["score"]) if m["seniority"] else ""),
    ]
    return ('<p class="note">Everyone who served on a research-track program committee in the collected years. '
            '"Conflict" means the person is an author of a candidate paper, a recent co-author of one, or at the same '
            'institution. "Not assessed" means no seniority lookup was done for the person, for example because they '
            "served on too few committees.</p>"
            + table(columns, sorted(pool, key=lambda m: -(num(m["n_services"]) or 0))))


def render_authors():
    first = lambda a: num((parts(a["candidate_paper_ranks"]) or [""])[0])      # noqa: E731
    columns = [
        ("Author", "", lambda a: link(a["dblp_url"], esc(a["author"]))),
        ("Paper rank", "num", lambda a: esc(", ".join(parts(a["candidate_paper_ranks"])))),
        ("Affiliation (DBLP)", "wide", lambda a: esc(a["affiliation_dblp"])),
        ("Current affiliations (OpenAlex)", "wide",
         lambda a: '<span class="small">%s</span>' % lines(a["affiliation_openalex_current"])),
        ("Affiliation in 2017", "wide", lambda a: esc(a["affiliation_at_paper_time"])),
        ("Co-authors", "num", lambda a: fmt(a["n_coauthors_dblp"])),
    ]
    return ('<p class="note">Authors of the candidate papers and the affiliations used for the conflict checks. '
            '"Paper rank" is the main-ranking position of the author\'s candidate paper or papers.</p>'
            + table(columns, sorted(data["authors"], key=lambda a: (first(a) is None, first(a) or 0))))


subtitle = "Candidate papers from FSE 2017 and a proposed selection committee.%s Every row needs a human check before use." % (
    " Data generated %s." % data["meta"]["generated"] if data["meta"]["generated"] else "")
payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
page = TEMPLATE
for mark, content in (("__SUB__", esc(subtitle)), ("__OVERVIEW__", render_overview()), ("__PAPERS__", render_papers()),
                      ("__COMMITTEE__", render_committee()), ("__POOL__", render_pool()),
                      ("__AUTHORS__", render_authors()), ("__DATA__", payload)):       # data last: it is not scanned
    assert page.count(mark) == 1, mark
    page = page.replace(mark, content)
with open(html_path, "w", encoding="utf-8") as stream:
    stream.write(page)
print("wrote %s (%d KB)" % (html_path, os.path.getsize(html_path) // 1024))
