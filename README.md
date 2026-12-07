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

默认使用系统的普通浏览器（Chrome/Safari 等）辅助采集 Scholar，只依赖 Python 3.8+ 标准库。
无需安装 Playwright；原有受控浏览器模式保留为可选功能。

```bash
cd ~/Documents/research/conference_management/version_claude
python3 fse_tot.py all          # 一次跑完 5 步
```

当前项目的 `manual/gs_citations.csv` 保存了工作簿中的 72 条 Scholar 计数，在线模式和 `--refresh` 都会优先使用它们。要从头采集新的引用数、作者信息和 PC 名单，可从本项目目录创建独立运行目录。以下命令只带入原会议目录，用它重新提取论文，随后在线采集数据，并在新目录的 `output/` 中生成一份 11 人建议名单。Scholar 逐篇核对需要在交互式终端中进行。

```bash
run_dir=$(mktemp -d "$PWD/live_run_XXXXXXXX")
mkdir "$run_dir/manual"
cp fse_tot.py scholar_browser.py config.json "$run_dir/"
cp manual/dblp_fse2017.html "$run_dir/manual/"
python3 "$run_dir/fse_tot.py" all --size 11
```

建议先在 `config.json` 里填 `contact_email`（OpenAlex / Crossref / DBLP 对带邮箱的请求更友好）。
所有下载都缓存在 `cache/`，中断后重跑会从断点继续；`--refresh` 强制重新下载。

### 默认断点续跑

```bash
python3 1_citations.py
```

有上次结果时，读取 `output/papers.json` 和 `output/citations.json`，保留每篇论文各来源已取得的数值（包括 0），只重试缺失值。
例如 OpenAlex 72/72、Semantic Scholar 71/72、Crossref 72/72、Scholar 0/72：
只重新查询 1 篇缺失的 Semantic Scholar 记录，并打开浏览器采集 72 篇 Scholar 记录。
缺失值会重新在线查询，不会反复使用缓存中的 null / not-found。没有上次结果时按新任务采集。
每完成一个来源立即安全保存进度；浏览器中每确认一篇也立即保存。

`--no-gs` 暂不采集 Scholar，但仍保留已有 Scholar 值并补齐其它来源。
`--refresh` 主动更新所有来源，查询失败时保留原有计数。
`--gs-top N` 只限制本次 Scholar 查询范围，不会删除范围外已有值。
`--offline` 只使用已保存数据和缓存，不打开浏览器或访问网络。

## 五个步骤（可单独运行）

| 命令 | 做什么 | 主要输出（`output/`） |
|---|---|---|
| `papers` | 从 DBLP 取 FSE 2017 “Research Papers” 小节下的论文 | `papers.csv` |
| `citations` | 引用数：Google Scholar + OpenAlex + Semantic Scholar + Crossref | `citations.csv`、`gs_manual_template.csv` |
| `candidates` | 引用前 10 的论文及全部作者、单位、DBLP 合作者 | `candidates_top10.csv`、`candidate_authors.csv` |
| `pc` | 2024–2026 年 ICSE/FSE/ASE research track PC 名单（conf.researchr.org） | `pc_members.csv` |
| `committee` | 排除冲突、筛 mid-career/senior，给出 15 人名单 + 15 人候补 | `committee_shortlist.csv`、`pc_members_assessed.csv`、`report.md` |

`report.md` 是汇总（候选论文表 + 委员会名单 + 冲突检查说明），可以直接转发或贴进邮件。

## Google Scholar（最容易出问题的一步）

### 浏览器辅助采集（无需 SerpAPI）

先试 3 篇，再采集全部 72 篇：

```bash
python3 1_citations.py --gs-browser --gs-top 3
python3 1_citations.py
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

可选的原有 Playwright 模式（普通浏览器能用但受控浏览器反复验证时，请使用上面的默认模式）：

```bash
python3 -m pip install playwright
python3 -m playwright install chromium
python3 scholar_browser.py --controlled
python3 1_citations.py --no-gs
```

该可选模式使用独立的 `cache/scholar_browser_profile/`，逐篇自动读取页面，需人工确认结果及处理验证。

### 原有直接请求模式

只有显式指定 `--gs-direct` 时才使用原有直接请求模式（若设置 `SERPAPI_KEY` 则使用 SerpAPI）。
Google Scholar 没有官方 API，该模式慢速（每次间隔 12–25 秒）逐篇搜索标题并读取 “Cited by N”。
一旦出现验证码/限流，脚本会**停止 Scholar 查询**（不会尝试绕过），其余来源照常完成。查询顺序按其它来源的引用数从高到低，所以被拦时最重要的论文通常已经查完。几种补救办法：

1. 过几个小时或换个网络再跑 `python3 fse_tot.py citations`（已查到的在缓存里，不会重复查）。
2. `python3 fse_tot.py citations --gs-top 30`：只查其它来源排前 30 的论文（前 10 名几乎一定在其中）。
3. 手工补：打开 `output/gs_manual_template.csv`，点 `gs_url`，把 “Cited by” 数字填到 `gs_citations` 列，另存为 `manual/gs_citations.csv`，再跑 `citations`。手工值优先级最高。
4. （可选）有 SerpAPI key 的话：`SERPAPI_KEY=xxx python3 fse_tot.py citations --gs-direct`，走其 Google Scholar API。

排名规则（`rank_by: auto`）：Scholar 覆盖全部论文 → 按 Scholar；只覆盖了其它来源前 20 名 → 仍按 Scholar；否则按 OpenAlex/S2/Crossref 的最大值，并在报告里注明。

## 冲突（conflict）判定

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
