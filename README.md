# FSE 2027 Test-of-Time Award helper

Scripts that rank the FSE 2017 research papers by citations and propose a selection committee without conflicts of interest.

The work is done in **five steps that you run one at a time**. Each step reads a CSV file, writes a CSV file, and stops. You can open any of these files in a spreadsheet, correct it, and the next step uses your version.

## 1. Setup

The pipeline needs Python 3.8 or newer and nothing else: it uses only the standard library. A virtual environment pins which Python runs it.

```bash
cd /Users/yonghuiliu/Documents/research/conference_management/Test_Of_Time_Collection_Scripts
python3 -m venv .venv            # once; skip if .venv/ already exists
source .venv/bin/activate        # in every new terminal (Windows: .venv\Scripts\activate)
python3 -c "import sys; print(sys.executable)"    # should print a path inside .venv
```

- Leave the environment with `deactivate`. To rebuild it, delete `.venv/` and repeat the commands.
- Without activating, call the interpreter directly: `.venv/bin/python fse_tot.py papers`.
- Playwright is optional. Install it (`python3 -m pip install playwright`) only for the legacy browser-driven Scholar modes; the default `profiles-100` mode does not use it.

## 2. Step-by-step workflow

Run the steps in order from the project directory. All of them read and write `output/`.

| Step | Command | Input | Output | What you may edit afterwards |
|---|---|---|---|---|
| 1. Papers | `python3 fse_tot.py papers` | DBLP proceedings of FSE 2017 | `papers.csv` | normally nothing |
| 2. Citations | `python3 fse_tot.py citations` | `papers.csv` | `citations.csv` | the count cells `gs`, `openalex`, `s2`, `crossref` |
| 3. Candidates | `python3 fse_tot.py candidates` | `citations.csv` | `candidates.csv` | delete rows (papers to drop) |
| 4. PC lists | `python3 fse_tot.py pc` | conf.researchr.org | `pc_members.csv` | delete rows (people to drop) |
| 5. Committee | `python3 fse_tot.py committee` | `candidates.csv`, `pc_members.csv` | `committee_shortlist.csv`, `candidate_authors.csv`, `pc_members_assessed.csv`, `report.md` | delete rows of `committee_shortlist.csv` |

Downloads are cached in `cache/`, so repeating a step does not download the same page twice. Add `--refresh` to download again, or `--offline` to use only what is cached.

### Step 1: paper collection

```bash
python3 fse_tot.py papers
```

Reads the "Research Papers" section of the FSE 2017 proceedings on DBLP and writes `output/papers.csv`: one row per paper with title, authors, DBLP author ids, DOI and pages. Expect 72 rows; the step warns if the count differs. If `papers.csv` already exists it is reused; `--refresh` collects it again.

### Step 2: citation collection

```bash
python3 fse_tot.py citations
```

Looks up every paper in Google Scholar, OpenAlex, Semantic Scholar and Crossref and writes `output/citations.csv`, sorted by the main ranking (see `rank_by` below). The columns you will look at:

| Column | Meaning |
|---|---|
| `rank` | position in the main ranking |
| `gs`, `openalex`, `s2`, `crossref` | citation count per source; blank means no count was found |
| `gs_profile_status` | why Scholar has or lacks a count (`matched`, `no_profile`, `blocked`, ...) |
| `gs_profile_evidence` | the Scholar author profiles that list the paper, with their counts |
| `gs_url` | a Scholar search link for the paper, for looking the count up yourself |
| `manual_sources` | which counts in this row came from you |
| `collected_gs`, `collected_openalex`, ... | what the script itself found; do not edit these |

**Filling in missing or wrong counts.** The step ends with a line such as `Missing counts: gs 29, s2 1`. Open `output/citations.csv`, type the numbers into the `gs`, `openalex`, `s2` or `crossref` cells, and save as CSV. That is all:

- A count you typed is used by step 3 and is listed in `manual_sources`.
- It is kept when you run step 2 again, and that source is not queried again for that paper.
- A cell you leave blank or clear changes nothing: the script's own value, if any, is used.
- To undo an edit, clear the cell.

Running step 2 again only looks up what is still missing, so it is the cheap way to retry after Scholar rate-limits you. `--no-gs` skips Scholar for that run.

### Step 3: candidate papers

```bash
python3 fse_tot.py candidates
```

Reads `citations.csv` (with your edits), re-ranks, and writes `output/candidates.csv`. It uses no network. For each citation source it takes the top `top_n` papers and the next `paper_reserve_size` as backups, then merges the lists:

| Column | Meaning |
|---|---|
| `rank` | position in the main ranking |
| `status` | `SHORTLIST` if any source has the paper in its top `top_n`, otherwise `BACKUP` |
| `main_list` | `yes` for the top `top_n` of the main ranking: the list shown first in the report |
| `rank_gs`, `rank_openalex`, `rank_s2`, `rank_crossref` | position within each source; blank without a count |
| `shortlist_sources`, `backup_sources` | which sources selected the paper |

To take a paper out of consideration, delete its row. Step 5 works only with the rows that remain.

### Step 4: PC member lists

```bash
python3 fse_tot.py pc
```

Collects the research-track program committees of the conferences in `pc_conferences` for the years in `pc_years` from conf.researchr.org, and writes `output/pc_members.csv`: one row per person with affiliation, country, the PCs served on (`services`, `n_services`) and chair-type roles. The log prints the member count per conference; a count under 30 means the page was not found (see Troubleshooting).

To exclude someone from the start, delete their row.

### Step 5: committee

```bash
python3 fse_tot.py committee            # size from config.json
python3 fse_tot.py committee --size 12
```

This step:

1. takes the authors of every paper still in `candidates.csv` and looks up their affiliations (DBLP, OpenAlex) and DBLP co-authors;
2. flags every PC member in `pc_members.csv` who has a conflict with one of those authors;
3. looks up the remaining members' publication history on DBLP to estimate seniority;
4. picks `committee_size` members and `reserve_size` reserves.

| Output | Use |
|---|---|
| `committee_shortlist.csv` | the proposed committee (`SHORTLIST`) and reserves (`RESERVE`), in order |
| `pc_members_assessed.csv` | every PC member with seniority, score, and the `conflicts` that excluded them |
| `candidate_authors.csv` | the candidate authors and the affiliations the checks used |
| `report.md` | a summary of papers, committee and checks, ready to forward |

**Manual conflict review.** The script cannot see advisor/advisee relations, family or close personal ties, joint projects without joint papers, or very recent moves. Go through `committee_shortlist.csv` and then either:

- delete the rows of people you rule out and promote reserves by hand, or
- add their names to `exclude_names` in `config.json` and run step 5 again, which picks replacements under the same rules.

Rows marked `dblp_match = ambiguous` have a namesake on DBLP: open `dblp_url` and check that it is the right person.

### Web page of the results

```bash
python3 dashboard.py
```

Writes `output/dashboard.html`: one file showing the papers, the committee, the PC pool and the candidate authors, with search and sorting. Run it again after any step to refresh it. It also opens in the file previews of phone, mail and chat apps, which show all tables on one long page.

## 3. Configuration (`config.json`)

`config.json` sits next to the scripts and is read once when a script starts.

- A key you leave out takes the default from `DEFAULT_CONFIG` in `fse_tot.py`.
- A key you set replaces the default completely. Lists are not merged.
- Keys starting with `_` are ignored, so they can serve as comments.
- A misspelled key is silently ignored, so check the spelling when a setting seems to have no effect.

"Now" is the value in this repository's `config.json` where it differs from the default.

### General

| Key | Default | Meaning |
|---|---|---|
| `contact_email` | `""` | Sent in the User-Agent of every request and as the `mailto` parameter to OpenAlex and Crossref, which gives politer rate limits. |
| `award_year` | `2027` | Career length is `award_year` minus the year of a person's first DBLP paper. |
| `dblp_toc` | `db/conf/sigsoft/fse2017` | DBLP path of the proceedings. |
| `dblp_section_regex` | `research\s+papers` | Which section heading of the proceedings to take papers from (case-insensitive). |
| `expected_paper_count` | `72` | Step 1 warns when it finds a different number. `0` turns the check off. |

### Paper ranking

| Key | Default | Meaning |
|---|---|---|
| `top_n` | `10` (now `20`) | Papers shortlisted per citation source, and the length of the main list. |
| `paper_reserve_size` | `10` | Backup papers per source after the shortlist. `0` means none. |
| `rank_by` | `gs` | Source of the main ranking: `gs` (Google Scholar), `openalex`, `s2` (Semantic Scholar), `crossref`, or `max` (the highest of OpenAlex, Semantic Scholar and Crossref). |

Papers with no count in the `rank_by` source are ranked last and stay out of the main list; the log and the report say how many. With `gs`, fill the missing Scholar counts in `citations.csv` first. Any other value, including the former `auto`, stops the script at start-up.

### Google Scholar

| Key | Default | Meaning |
|---|---|---|
| `google_scholar.provider` | none (now `profiles-100`) | `profiles-100`: read the first page (100 entries) of the authors' public Scholar profiles; no key, no browser. `profiles`: the same with 20 entries. `serpapi`: live counts through SerpApi, which needs a key. Without a `google_scholar` block, the legacy browser mode is used. |
| `google_scholar.serpapi_key` | `""` | Key for `serpapi`. If empty, the `SERPAPI_KEY` environment variable is used. |
| `gs_delay_seconds` | `[12, 25]` | Shortest and longest pause, in seconds, between two Scholar requests. |
| `gs_profile_reuse_hours` | `72` | In a `runs/` test run, reuse profile pages another run saved within this many hours. `0` means never. |
| `gs_browser_channels`, `gs_browser_headless`, `gs_verification_wait_seconds`, `gs_browser_profile_dir` | | Legacy browser mode only. |

In `serpapi` mode every Scholar count must be live: edits to the `gs` column are ignored and the main ranking is always by Scholar.

### PC lists

| Key | Default | Meaning |
|---|---|---|
| `pc_conferences` | `["icse", "fse", "ase"]` | Conferences whose research-track PCs are collected. |
| `pc_years` | `[2024, 2025, 2026]` | Years of those conferences. |
| `pc_urls` | `{}` | Committee page URLs for an edition whose page is not found automatically, e.g. `{"ase-2026": ["https://conf.researchr.org/committee/..."]}`. |

### Committee

| Key | Default | Meaning |
|---|---|---|
| `coauthor_since` | `2022` (now `2021`) | A joint paper with a candidate author in or after this year excludes the person. An older one is only noted. |
| `mid_career_years` | `12` | Career length from which someone counts as mid-career. Shorter is junior and not eligible. |
| `senior_years` | `18` | Career length from which someone counts as senior. |
| `min_pc_services` | `2` (now `5`) | Minimum number of PCs (conference and year) a person must have served on. |
| `max_dblp_lookups` | `300` | At most this many PC members are looked up on DBLP for seniority; the rest cannot be selected. |
| `committee_size` | `15` (now `10`) | Size of the proposed committee. `--size` overrides it for one run. |
| `reserve_size` | `15` (now `20`) | Size of the reserve list. |
| `max_country_share` | `0.34` | At most this share of the committee from one country (never fewer than 2 allowed). Not applied to reserves. |
| `exclude_names` | `["Yonghui Liu"]` (now `[]`) | People who are never selected: the award chair, the FSE 2027 chairs, anyone you rule out by hand. The current `[]` excludes nobody. |
| `core_venue_prefixes` | ICSE, FSE, ASE, ISSTA, TSE, TOSEM, PACMSE, EMSE | DBLP venues counted as core software-engineering publications in the score. |

Optional environment variables: `OPENALEX_API_KEY` and `S2_API_KEY` are sent to those services when set; `SERPAPI_KEY` is described above.

## 4. Testing the whole pipeline

```bash
python3 fse_tot.py all
```

Runs the five steps in a row, with no pause for edits. Use it to check that everything works end to end, not for the real selection. Each run starts empty in its own directory, `runs/<date>-<time>-<id>/`, with its own `cache/` and `output/`, so it never touches the step-by-step files in `output/`.

| Command | Effect |
|---|---|
| `python3 fse_tot.py all` | new run from scratch |
| `python3 fse_tot.py all --resume-run runs/<run-id>` | continue that run: keep what it has, fetch only what is missing |
| `python3 fse_tot.py <step> --resume-run runs/<run-id>` | run one step inside that run |
| `... --resume-run runs/<run-id> --offline` | rebuild the outputs from that run's cache without network |
| `... --no-gs` | skip Google Scholar |

Runs made before the steps switched to CSV hold JSON files and cannot be resumed.

## 5. How ranking and conflicts work

**Ranking.** Each source ranks the papers that have a count from it; a count of 0 is a count, a blank is not. Ties are broken by the highest count among OpenAlex, Semantic Scholar and Crossref. A paper is a candidate if any source puts it in its top `top_n` (shortlist) or the following `paper_reserve_size` (backup).

**Excluded from the committee** (shown in the `conflicts` column):

- an author of a candidate paper;
- a co-author of a candidate author since `coauthor_since`, according to DBLP;
- someone at the same current institution as a candidate author (DBLP, OpenAlex and researchr affiliations; names are normalised and matched generously);
- a name in `exclude_names`.

**Noted only** (`soft_flags`, lowers the score): older co-authorship, authorship of another FSE 2017 paper, a name shared with a co-author who is a different DBLP person.

**Selection.** Eligible members are mid-career or senior with no conflict. They are ordered by a score built from PC service, chair roles, core-venue publications and seniority, and picked with at most one person per institution and the country cap.

## 6. Troubleshooting

- **Scholar stops answering (HTTP 429 or a verification page).** The step keeps the counts it has and lists the missing ones. Wait some hours and run step 2 again, or type the missing counts into `citations.csv`.
- **Step 1 cannot reach DBLP (HTTP 202).** Save https://dblp.org/db/conf/sigsoft/fse2017.html from your browser as `manual/dblp_fse2017.html` and run step 1 again.
- **A PC has very few members or its page is not found.** Put the committee page URL in `pc_urls`, or save the page as `manual/pc_<conf>-<year>.html`, then run step 4 again.
- **"no DBLP record for ..." in step 5.** Co-author checks for that author are incomplete; check that person by hand.
- **"only N eligible members found".** Lower `min_pc_services` or raise `max_dblp_lookups`.
- **`config.json: rank_by ...` at start-up.** Set `rank_by` to one of the five values listed above.
