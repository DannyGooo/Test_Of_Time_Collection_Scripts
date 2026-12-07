#!/usr/bin/env python3
"""Script 2/3 - top-10 candidate papers and their authors.

Needs the output of 1_citations.py. Takes the 10 most-cited papers and collects every
author, with affiliation (DBLP / OpenAlex) and DBLP coauthors (used for conflict checks).

Output: output/candidates_top10.csv, output/candidate_authors.csv

    python3 2_candidates.py
"""
import _runner
import fse_tot

ap = _runner.make_parser(__doc__)
_runner.run(ap.parse_args(), [fse_tot.step_candidates])
