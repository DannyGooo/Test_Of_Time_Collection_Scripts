> **Archived.** This is the previous README, kept for its notes on the legacy Scholar browser modes. It predates the CSV-only workflow: `1_citations.py`, `2_candidates.py`, `3_committee.py`, `reproduce_award.py` and the JSON outputs it mentions no longer exist. Use `python3 fse_tot.py <step>` as described in the [current README](../README.md).

# FSE 2027 Test-of-Time Award 辅助脚本（backup 版）

English instructions for reproducing the papers, citations, and committees are in the [reproducibility guide](README_REPRODUCIBILITY.md).

## 离线复现 2026 年 12 月 8 日的完整结果

在 Terminal 运行以下两行。需要 Python 3，只用标准库。脚本从归档输入开始，默认把结果写到 `output/reproduced_2026_12_08/`。

```bash
cd /Users/yonghuiliu/Documents/research/conference_management/version_claude
python3 reproduce_award.py
```

要在另一个空目录验证，可运行 `python3 reproduce_award.py --output /tmp/fse2017-replay`。干净副本只需 `reproduce_award.py`、`award_papers.py`、`award_committee.py`、`award_selection.py`、`fse_tot.py` 和整个 `manual/award_2026_12_08/` 目录。

| 输出 | 复现方法 |
|---|---|
| `papers.csv`、`citations.csv` | 重新解析 DBLP 会议目录中的 Research Papers，按 DOI 合并工作簿记录的 Google Scholar 计数与归档的 OpenAlex、Semantic Scholar、Crossref API 响应。72 篇全覆盖，Semantic Scholar 有 1 篇空值。 |
| `candidates_top10.csv`、`candidate_authors.csv` | 按 Scholar 计数排序，同分时按另外三个来源中的最大值排序。核验全部 72 行和前 10 名的排名、题名、各来源计数和作者顺序。前 10 篇共 41 位不同作者。 |
| `pc_memberships.csv` | 2024–2026 年 ICSE、FSE、ASE 共 9 届研究轨 PC 的 2,514 条任职记录，保留来源和采集时间。 |
| `committee_reviewed.csv`、`committee_evidence.csv`、`committee_coauthor_pairs.csv` | 读取工作簿已审阅的 11 人名单，核对每位成员的 PC 任职年份，并依据归档的 DBLP 作者标识和论文记录，重新比较 11 × 41 对委员与候选论文作者。 |
| `committee_assessed.csv`、`committee_ranked.csv` | 独立重跑 12 月 7 日记录的委员会筛选和排序规则，使用这次 Scholar 前十名的作者。历史流程从 1,042 个 PC 个人档案中选取 200 人进行评估，32 人通过记录的资格筛选，产生 15 人建议名单。其中 8 人也在已审阅的 11 人名单中。 |
| `author_affiliations.csv`、`verification.txt` | 导出工作簿记录的作者单位及核验状态，并报告重跑结果和证据差异。 |

**结果解读。** Google Scholar 是 12 月 8 日的快照；其中 Android GUI testing 论文采用主条目的 543 次引用，另一条目的 60 次可能重叠。现有记录没有给出从全部 PC 成员中唯一选出已审阅 11 人的规则。独立筛选先考虑资格、冲突标记和合著资料的完整度，再按 PC 任职次数和发表年限排序。两个委员会文件对应不同的决策过程。

DBLP 的 451 对比较中未发现同一作者或共同论文。Eray Tüzün 的归档 DBLP 查询含 133 个不同的论文记录，工作簿记录 132；核验文件并列保留两个值。11 位中的 8 位有第二份职务证据，另外 3 位的职务沿用工作簿。41 位候选作者中有 5 位的现单位待核实，11 位拟邀委员的利益冲突声明均待收集。原工作簿保留 Scholar、职务及其他审阅证据的超链接。[FSE2017_award_review.xlsx](https://chatgpt.com/library?file_id=libfile_fde3_f-4c0f61f8b3888191b657775c9567e618_3c59f171b40c819189ae23ab8b2333aa&account_id=personal)

## 使用现有采集脚本更新数据

`config.json` 的 `google_scholar.provider` 选择引用来源。默认 `profiles-100` 按公开作者主页采集，每位作者的第一页最多请求 100 条记录，不需要 key 或浏览器。也可用 `profiles` 请求默认的 20 条，或用 `serpapi` 配置 API key 并要求全部论文的实时 Scholar 计数。三种方式都不需要人工逐篇操作。

```bash
python3 fse_tot.py all          # 在项目目录运行，从头开始 5 步
```

在线 `all` 会在 `runs/` 下创建新的运行目录，不导入工作簿中的归档引用数。需要复现归档日期的结果时，单独使用 `reproduce_award.py`。

建议先在 `config.json` 里填 `contact_email`（OpenAlex / Crossref / DBLP 对带邮箱的请求更友好）。
所有下载都缓存在 `cache/`，中断后重跑会从断点继续；`--refresh` 强制重新下载。

### 默认断点续跑

```bash
python3 1_citations.py
```

有上次结果时，读取 `output/papers.json` 和 `output/citations.json`，保留每篇论文各来源已取得的数值（包括 0），只重试缺失值。
例如 OpenAlex 72/72、Semantic Scholar 71/72、Crossref 72/72、Scholar 0/72：
只重新查询 1 篇缺失的 Semantic Scholar 记录，并自动在浏览器窗口中采集 72 篇 Scholar 记录。
缺失值会重新在线查询，不会反复使用缓存中的 null / not-found。没有上次结果时按新任务采集。
每完成一个来源立即安全保存进度；浏览器中每采集一篇也立即保存。

`--no-gs` 暂不采集 Scholar，但仍保留已有 Scholar 值并补齐其它来源。
`--refresh` 主动更新所有来源，查询失败时保留原有计数。
`--gs-top N` 只限制本次 Scholar 查询范围，不会删除范围外已有值。
`--offline` 只使用已保存数据和缓存，不打开浏览器或访问网络。

## 五个步骤（可单独运行）

| 命令 | 做什么 | 主要输出（`output/`） |
|---|---|---|
| `papers` | 从 DBLP 取 FSE 2017 “Research Papers” 小节下的论文 | `papers.csv` |
| `citations` | 引用数：Google Scholar + OpenAlex + Semantic Scholar + Crossref | `citations.csv`、`gs_manual_template.csv` |
| `candidates` | 各引用来源的前 `top_n` 篇及候补论文，合并收集作者、单位和 DBLP 合作者 | `candidates_top<N>_<source>.csv`、`candidates_by_source.csv`、`candidates_pool.csv`、`candidate_authors.csv` |
| `pc` | 2024–2026 年 ICSE/FSE/ASE research track PC 名单（conf.researchr.org） | `pc_members.csv` |
| `committee` | 排除冲突、筛 mid-career/senior，给出 15 人名单 + 15 人候补 | `committee_shortlist.csv`、`pc_members_assessed.csv`、`report.md` |

`report.md` 是汇总（候选论文表 + 委员会名单 + 冲突检查说明），可以直接转发或贴进邮件。

## Google Scholar（最容易出问题的一步）

### 在 `config.json` 选择 Scholar 来源

不使用 API key（默认）：

```json
"google_scholar": {
  "provider": "profiles-100",
  "serpapi_key": ""
}
```

`profiles-100` 为主页的第一页添加 `pagesize=100`，不使用 `cstart`，也不翻页。若要使用默认 20 条的主页，将 `provider` 改成 `profiles`。两种主页模式分别缓存，续跑时不会将 20 条的旧缓存当作 100 条使用。

主页模式按三个来源查作者的主页 ID：`scholar_profile_ids.json`（用 DBLP PID 补充已核实的主页 ID 和来源链接，不保存引用数）、DBLP 为作者登记的 Google Scholar 标识（同样按 PID 对应，通过 DBLP 的 SPARQL 服务读取），以及 [CSRankings 的 `scholarid`](https://raw.githubusercontent.com/emeryberger/CSrankings/gh-pages/csrankings.csv)。CSRankings 按姓名匹配，可能过期或指向同名者，所以排在最后。

脚本按 Scholar 当前的 [robots.txt](https://scholar.google.com/robots.txt) 只读允许访问的公开主页第一页，按页面字符集解码作者姓名，并仅接受标题、年份及按顺序排列的作者姓氏和首字母都吻合的明确计数。Scholar 会把较长的作者列表截短并以 `...` 结尾，这时要求页面列出的每位作者都按顺序吻合。作者可以把同一论文的其他版本合并进自己主页的条目，所以不同主页的计数可能不一致。此时采用只统计主记录的条目的计数，`gs_profile_status` 记为 `matched_main_record`；主记录指单独列出的记录中引用最多、且被每个合并条目包含的那一条。如果没有任何条目只统计主记录，为了不让已有计数的论文变成空值，采用合并版本最少的条目，`gs_profile_status` 记为 `matched_merged_record`。同一组记录先后读到的计数不同，说明引用数在两次读取之间有变化，取最近一次读到的值。其余条目的计数都保留在 `citations.json` 的匹配证据中。只有匹配不到任何条目时才保留空值。

Scholar 对主页请求限流，所以脚本只请求仍有论文需要的主页：先读还没有任何计数的论文的作者主页；一篇论文一旦得到未合并其他版本的计数，就不再为它请求其余作者的主页。若某位作者的第一页已满（20 或 100 条）却没有列出该论文，脚本再读一次该主页按标题排序的第一页（主页“标题”列标题所链接的 `view_op=list_works&sortby=title`，同样不使用 `cstart`、不翻页），用来找到引用较少的论文。新运行会复用 `runs/` 下其他运行在 `gs_profile_reuse_hours`（默认 72，设为 0 则不复用）小时内保存的主页，匹配证据保留原来的读取时间；`--refresh` 不使用已保存的主页。旧版本保存的主页若有重音字母损坏，完好的条目照常使用，只有论文可能落在损坏条目上时才重新请求该主页。遇限流或验证则停止 Scholar 请求并保留已核实的值，日志逐篇列出没有计数的论文及原因；之后用 `--resume-run` 续跑，只请求仍然缺少的主页。

`citations.csv` 与 `gs_manual_template.csv` 的 `gs_profile_status` 说明原因，`citations.csv` 的 `gs_profile_page_size` 记录请求的页大小，`citations.json` 保存匹配证据。主页模式不保证覆盖全部论文，排名仍按 `rank_by` 并注明数据来源。

使用 SerpApi：

```json
"google_scholar": {
  "provider": "serpapi",
  "serpapi_key": "YOUR_SERPAPI_KEY"
}
```

把占位符替换为 [SerpApi API key](https://serpapi.com/manage-api-key)，不要将包含真实 key 的配置提交到 Git。配置中 key 留空时也可从 `SERPAPI_KEY` 环境变量读取。此模式请求实时结果，不使用旧引用数。触发每小时配额时会等待并自动重试，缺少任何论文的 Scholar 计数时不生成候选排名。也可用 `--gs-live` 显式选择此模式。

三种方式均使用 `python3 fse_tot.py all` 开始新运行，使用 `python3 fse_tot.py all --resume-run runs/<run-id>` 继续同一次运行。

### 原有自动浏览器采集（旧版配置）

没有 `google_scholar` 配置块时仍支持旧版 Playwright 模式，以下说明仅适用于未选择上述来源的旧配置。

```bash
python3 fse_tot.py all                               # 新的一次完整运行
python3 fse_tot.py all --resume-run runs/<run-id>    # 继续某次运行，只补缺失的 Scholar 计数
python3 1_citations.py                               # 只跑引用数这一步
```

- 脚本打开一个 Chrome 窗口并自己逐篇搜索，终端逐篇打印结果，不需要任何输入。两次搜索间隔 `gs_delay_seconds`（默认 12–25 秒），72 篇约 20 多分钟。
- 匹配规则：先搜索带引号的完整标题，没有可用结果时再不带引号搜索一次。标题相似度 ≥ 0.85 才接受；标题不完全相同时还要求结果的作者中至少有一位论文作者。多条结果标题相同时，取作者匹配且引用数最高的一条。读到了结果的页脚链接但其中没有 “Cited by” 记为 0；页脚读不到则不记录。
- 每篇立即写入 `manual/gs_browser.json`（`collection_method=browser:auto`、`reviewed=false`，并保存匹配到的标题、作者、标题相似度和引用链接，便于事后抽查）。`output/citations.csv` 中对应 `gs_source=scholar:browser`、`gs_collection_method=browser:auto`。
- 遇到人机验证或同意页面：脚本不会绕过或代为回答。窗口可见时最多等待 `gs_verification_wait_seconds`（默认 300 秒，设为 0 则立即停止）供你在窗口里完成；超时则停止 Scholar 采集并继续后面的步骤。连续 3 篇没有任何搜索结果也会停止（通常说明 Scholar 没有正常应答）。之后用 `--resume-run` 重跑，只补缺失的论文。
- 不小心关掉了窗口：脚本会重新打开一次并继续；再关一次则停止 Scholar 采集（已采集的计数已保存）。
- 浏览器配置目录放在项目之外，各次运行共用（macOS：`~/Library/Caches/fse-tot-scholar/`，其它系统：`~/.cache/fse-tot-scholar/`），所以完成过一次的验证在之后的运行中仍然有效，也不会被误提交到 git。可用 `gs_browser_profile_dir` 修改。
- 相关配置（`config.json`）：`gs_browser_channels`（默认 `["chrome", "msedge", "chromium"]`）、`gs_browser_headless`（默认 `false`）、`gs_verification_wait_seconds`、`gs_delay_seconds`。

### 人工核对模式 `--gs-browser`

自己在浏览器里读数并录入。先试 3 篇，再采集全部 72 篇：

```bash
python3 1_citations.py --gs-browser --gs-top 3
python3 1_citations.py --gs-browser
```

脚本在系统默认的普通浏览器中打开论文搜索页面，在终端显示目标标题和作者。
核对匹配后有两种录入方式：

1. 在浏览器中读取 “Cited by N”，回终端输入数字 N。
2. 在浏览器中按 Cmd+S，选择“仅 HTML”（Safari 请选“页面源代码”，不是 Web Archive），
   保存到脚本打印的完整路径 `manual/scholar_current.html`。回终端按 Enter，脚本从本地 HTML 中提取候选结果和引用数，
   核对后输入结果编号接受。下一篇仍存到相同位置并覆盖旧 HTML；脚本拒绝使用未更新的旧文件。

`s` 跳过，`q` 保存进度并退出。缺少 “Cited by” 链接不会自动当作 0，只输入核实的数量。
该模式不控制浏览器或直接读取其 DOM，浏览器中的验证由你自己处理。

每确认一篇立即写入 `manual/gs_browser.json`，重跑会跳过已保存记录。
采集结束或按 `q` 后，已接受的计数会合并到 `output/citations.csv`：
`gs_source=scholar:browser`，`gs_collection_method` 区分手工输入和本地 HTML 导入，记录 UTC 采集时间。
HTML 导入还保留匹配结果中的标题、作者及引用链接；仅输入数字时不会推测作者或引用链接。
`manual/gs_citations.csv` 手工值仍有最高优先级。
未完成的论文保留空白；原有自动排名规则仍可能回退到其它来源，请检查输出的排名说明。

合并已保存结果、补齐其它来源，不打开浏览器：

```bash
python3 1_citations.py --no-gs
```

只采集 Scholar（需先有 `output/papers.json`）：`python3 scholar_browser.py`。
重新核对已有浏览器计数：`python3 scholar_browser.py --refresh`，之后用上面的 `--no-gs` 命令合并。
浏览器仍可能被 Scholar 限制；若验证无法完成，请按 `q`，以后再从保存的进度继续。

可选的原有 Playwright 人工确认模式（逐篇自动读取页面，由你确认每一条结果）：

```bash
python3 -m pip install playwright
python3 -m playwright install chromium
python3 scholar_browser.py --controlled
python3 1_citations.py --no-gs
```

该可选模式使用独立的 `cache/scholar_browser_profile/`，逐篇自动读取页面，需人工确认结果及处理验证。

### 原有直接请求模式

只有显式指定 `--gs-direct`、设置了 `SERPAPI_KEY`（此时使用 SerpAPI），或未安装 Playwright 时才使用直接请求模式。Scholar 通常直接以 HTTP 429 拒绝这类请求。
Google Scholar 没有官方 API，该模式慢速（每次间隔 12–25 秒）逐篇搜索标题并读取 “Cited by N”。
一旦出现验证码/限流，脚本会**停止 Scholar 查询**（不会尝试绕过），其余来源照常完成。查询顺序按其它来源的引用数从高到低，所以被拦时最重要的论文通常已经查完。几种补救办法：

1. 过几个小时或换个网络再跑 `python3 fse_tot.py citations`（已查到的在缓存里，不会重复查）。
2. `python3 fse_tot.py citations --gs-top 30`：只查其它来源排前 30 的论文（前 10 名几乎一定在其中）。
3. 手工补：打开 `output/gs_manual_template.csv`，点 `gs_url`，把 “Cited by” 数字填到 `gs_citations` 列，另存为 `manual/gs_citations.csv`，再跑 `citations`。手工值优先级最高。
4. （可选）有 SerpAPI key 的话：`SERPAPI_KEY=xxx python3 fse_tot.py citations`，走其 Google Scholar API。

主排名规则（`rank_by: auto`）：Scholar 覆盖全部论文 → 按 Scholar；覆盖了其它来源前 `2 * top_n` 名 → 仍按 Scholar；否则按 OpenAlex/S2/Crossref 的最大值，并在报告里注明。

### 各来源排名与论文候补

`top_n` 现在也控制每个引用来源的入围篇数；`paper_reserve_size` 控制每个来源紧接着的候补篇数，与委员会候补人数 `reserve_size` 无关。当前 `config.json` 为每个来源前 20 篇 + 10 篇候补。设置 `paper_reserve_size: 0` 可关闭额外候补，仍保留各来源前 N 篇。

- `candidates_top<N>.csv`：保留 `rank_by` 决定的主排名前 N 篇，新增 `rank_gs`、`rank_openalex`、`rank_s2`、`rank_crossref` 以比较来源。
- `candidates_top<N>_<source>.csv`：分别按 `gs`、`openalex`、`s2`、`crossref` 输出前 N 篇；`source_rank` 是该来源排名，`rank` 始终是主排名。
- `candidates_by_source.csv`：各来源的前 N 篇和随后候补，`ranking_source`、`source_rank`、`source_status` 标明该来源的排名与身份。
- `candidates_pool.csv`：所有入围及候补论文合并去重。任一来源入围即标为 `SHORTLIST`，只在候补区间的论文标为 `BACKUP`；`shortlist_sources`、`backup_sources` 说明入选原因。
- `candidates_backup.csv`：合并后仅为候补的论文；某篇在一个来源候补、另一个来源入围时，只在总池中标为入围。
- `candidates.json` 保存主名单 `top`、合并入围 `shortlist`、合并候补 `backup`、完整候选池 `pool` 和各来源列表 `rankings`。`candidate_authors.csv` 与委员会冲突检查覆盖完整候选池，包括候补作者；作者的 `candidate_paper_ranks` 引用主排名。

缺失计数不参加该来源排名，也不补足 N；0 是有效计数。排名是顺序位置，同分按 OpenAlex/S2/Crossref 最大值打破，再相同则保留已保存的输入顺序；不会因同分自动扩大名额，日志会提示入围边界同分。`rank_by: max` 时主排名入围和候补也纳入总池。合并后的篇数可能超过 `top_n + paper_reserve_size`，取决于各来源的重叠程度。

在已有采集结果上重新生成：`python3 fse_tot.py candidates --resume-run runs/<run-id>`（只用缓存时加 `--offline`）。随后重跑 `committee --resume-run runs/<run-id>` 更新冲突检查和报告；报告列出各来源入围与候补名单。

## 冲突（conflict）判定

候选作者和委员会成员的 DBLP 论文记录通过 [DBLP 的公开 SPARQL 服务](https://blog.dblp.org/2024/09/09/introducing-our-public-sparql-query-service/) 分批读取，不需要通过 XML 页面的人机验证。缺少记录时仍可使用 XML 回退，遇拦截则停止继续访问 XML。`candidate_authors.csv` 的 `dblp_profile_source` 显示记录来源。若日志仍报告作者记录缺失，则合著冲突检查尚不完整。只重跑候选作者数据可用 `python3 fse_tot.py candidates --resume-run runs/<run-id>`。

硬冲突（直接排除）：
- 本人是候选论文作者；
- `coauthor_since`（默认 2022）以来与任一候选论文作者在 DBLP 上有合著；
- 与任一候选论文作者当前单位相同（DBLP / OpenAlex / researchr 上的单位，名称做了归一化，宁可错杀）；
- `exclude_names` 里的人（默认只有你自己；建议把 FSE 2027 的 General/PC Chairs 也加进去）。

软标记（保留但扣分，在 Notes 列显示）：更早的合著、是 FSE 2017 其它论文的作者、与合作者重名但 DBLP id 不同。

**脚本查不到的**：师生关系、亲属/密切私人关系、无合著的共同项目、刚换单位。最终名单请人工过一遍。

## mid-career / senior 的判定

用 “距第一篇 DBLP 论文的年数” 近似：≥12 年为 mid-career，≥18 年为 senior（`config.json` 可调）。
打分 = PC 服务次数 + chair/area chair 角色 + ICSE/FSE/ASE/ISSTA/TSE/TOSEM/EMSE 论文数 + 资历；
选人时每个单位最多 1 人、单个国家不超过约 1/3。`dblp_match = ambiguous` 的行表示重名，请点 `dblp_url` 核实。

## 出问题时

- **DBLP 目录返回 HTTP 202**。XML 和 HTML 下载均失败时，脚本会读取 `manual_original/dblp_fse2017.html`，或从 `manual/`、`manual_original/` 下的 `award_2026_12_08/paper_sources.zip` 读取会议目录。后续引用采集仍使用当前运行目录的数据。旧版脚本可在项目目录执行 `cp -n manual_original/dblp_fse2017.html manual/`，再运行 `python3 fse_tot.py all`。缺少归档时，可从 [DBLP](https://dblp.org/db/conf/sigsoft/fse2017.html) 保存仅 HTML 页面到 `manual/dblp_fse2017.html`。
- **某届 PC 人数异常少 / 找不到页面**（researchr 各届 URL 命名不统一，脚本从导航栏自动发现）：
  把正确的 committee 页面 URL 写进 `config.json`，如 `"pc_urls": {"ase-2026": ["https://conf.researchr.org/committee/ase-2026/..."]}`，
  或把页面存成 `manual/pc_ase-2026.html`，再跑 `pc`。
- **OpenAlex 要求 key / S2 限流**：`OPENALEX_API_KEY=...`、`S2_API_KEY=...` 环境变量可选；缺一个来源不影响其它来源。
- **DBLP 查询太慢**：`committee` 一步每人 2 次请求（默认最多 300 人，约 15 分钟），`max_dblp_lookups` 可调小。
- 论文数不是 72 会有 WARNING，检查 `papers.csv`（`dblp_section_regex` 可调）。
