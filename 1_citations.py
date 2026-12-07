#!/usr/bin/env python3
"""Script 1/3 - citations of FSE 2017 Research Papers.

Reads the "Research Papers" section of https://dblp.org/db/conf/sigsoft/fse2017.html
and collects citation counts from Google Scholar plus OpenAlex, Semantic Scholar and Crossref.

Output: output/papers.csv, output/citations.csv, output/gs_manual_template.csv
Resumes saved counts by default; only missing values are queried.
Scholar uses browser review unless --no-gs or --gs-direct is specified.

    python3 1_citations.py
    python3 1_citations.py --gs-top 30   # query Google Scholar only for the 30 best papers
    python3 1_citations.py --gs-browser # review Scholar results in a visible browser
"""
import _runner
import fse_tot

ap = _runner.make_parser(__doc__)
ap.add_argument("--gs-top", type=int, default=0,
                help="query Google Scholar only for the N best papers by the other sources (0 = all)")
gs = ap.add_mutually_exclusive_group()
gs.add_argument("--no-gs", action="store_true", help="skip Scholar queries (saved browser/manual counts still used)")
gs.add_argument("--gs-browser", action="store_true", help="collect Scholar counts in a visible browser with human review")
gs.add_argument("--gs-direct", action="store_true", help="use legacy direct Scholar requests (or SERPAPI_KEY) instead of the default browser")
_runner.run(ap.parse_args(), [fse_tot.step_papers, fse_tot.step_citations])
