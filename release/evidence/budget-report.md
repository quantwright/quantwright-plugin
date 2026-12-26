# Context budget: measured at Claude Code 2.1.345 since 13 Dec (2.1.335 before; earlier static estimate kept below)

```gate-evidence
gate: budget_report
commit: e3ba3e4cdf0e9fa607e6e96137d50646292d395c
files_sha256: 379fdac52d29658b40b0ccae85ff0223571b34cdc7776c0b5e18c75dd57cd3e8
date: 2026-12-26
result: pass
```

The raw files named below (`release/evidence/measure/`) aren't in the public repository.

## Measured 24 Dec 2026, version 0.1.2

Claude Code 2.1.345 on Linux, `measure_context.sh` unchanged, the same stand-in servers, a dead proxy, no login, no model call. The lab folder was written fresh
by this kit's own `qwk lab init --apply`.

| Start (tokens) | off | alpha | Limit (13 Dec) |
|---|---:|---:|---|
| Net start, Claude Code's count, without the lab's memory files | 417 | 929 | |
| CLAUDE.md block 59 + LAB.md 2,155 (6,678 bytes at 3.1 a token) | 2,214 | 2,214 | |
| **Sum, the way the limit was set** | **2,631** | **3,143** | 2,700 off, 3,200 alpha: within both |
| Claude Code's own count of everything, memory files 2,274 | 2,691 | 3,203 | |

This time Claude Code loaded CLAUDE.md and LAB.md itself and counted them at 2,274, 60 more than our counter gives. By its count the `alpha` start is 3,203,
3 tokens above the 3,200 that was set with our counter; `off` is within its limit both ways. The `alpha` stand-in carries server instructions of 1,562 characters (526
tokens). The next words added to LAB.md need others taken out.

With tool search off, by Claude Code's count: 8,283 off and 9,815 alpha, stated without a limit.

Measured on 6ad4215. After that, 0.1.2 changed four files this report speaks for: the text of the `data` skill, its record, the rule for files in `data/`
and one line of the hook that watches raw files. None of them is loaded at the start; every description, LAB.md, CLAUDE.md and the
session start's text are the same, so the measurement was not repeated.
It also changed the bodies of `my-trades` and `init` with their records, the `inbox` hook, what `qwk lab init --apply` prints, and one row of
`hooks/README.md`. None of that is loaded at the start either. One description changed at the end, that of `data`: 13 bytes, 3 tokens more by our
counter. That makes 2,634 off and 3,146 alpha, and by Claude Code's count about 2,694 and 3,206: `off` stays within its limit both ways, `alpha` by our counter.

For 0.1.3, compared with 0.1.2: the CLAUDE.md block, the connector's file, the session start's text and all descriptions but two are the same. Those two didn't grow: `check` is
2 bytes shorter, `tradingview-data` as long as before. LAB.md was reworded and is 2 bytes longer (6,680), 1 token by our counter: at most 2,635 off and 3,147 alpha.
Everything else that changed is loaded only when it is used: the bodies of `check`, `idea`, `learn`, `my-trades`, `prop-rules-sim` and `tradingview-data`, TradingView templates, test cases, a row of
`hooks/README.md`, the words of the `search-cap` hook, the check of figures and the lesson's handling of a cut-off answer. So the measurement was not repeated.

For 0.1.4, compared with 0.1.3: the session start says one sentence more, to look in the folder before asking (87 bytes, 28 tokens by our counter), and the description of `idea` is 27 bytes
longer (9 tokens). That makes at most 2,672 off and 3,184 alpha by our counter, within both limits. LAB.md and CLAUDE.md are the same. The measurement was not repeated.

## History (not evidence)


## Counted again 22 Dec (both halves joined: f032f58 into e68b2ff, with the last LAB.md words)

By the static counter, Tue 22 Dec 2026, 16:31 EET; Claude Code was not run again. The net start is the measurement below (05:24 to 05:27 EET). It still holds: since then the skills' and agents' descriptions, the stand-in tool lists and the session start's own text in a fresh lab have not changed. Only LAB.md has.

| Start, with the static add | off | alpha | Frozen bar (13 Dec) |
|---|---:|---:|---|
| Net start, measured (tool search on) | 409 | 935 | |
| CLAUDE.md block, counted | 59 | 59 | |
| LAB.md, 6,694 bytes at 3.1 a token | 2,160 | 2,160 | |
| **Sum** | **2,628** | **3,154** | <= 2,700 off / <= 3,200 alpha: **PASS** both, with 72 and 46 to spare |

LAB.md was 2,133 in the table below and 2,205 right after the join.

## Re-measured 22 Dec

M0 (no model). Run Tue 22 Dec 2026, 05:24 to 05:27 EET. Claude Code 2.1.345, the pinned binary, `measure_context.sh` unchanged, the same stand-ins, dead proxy, no login, no model call. The lab folder was written fresh by each kit's own `qwk lab init --apply`. The base of both rounds (90e36fd) was measured in the same run, so "before" is the same setup, not the files of 18 Dec. The raw files in `release/evidence/measure/` are the merged kit's.

| Net start (tokens, Claude Code's count) | off before | off now | alpha before | alpha now |
|---|---:|---:|---:|---:|
| Default (tool search on) | 501 | **409** | 1,027 | **935** |
| Tool search off | 6,107 | **6,015** | 7,639 | **7,547** |

Categories (the same in off and alpha unless two figures are given), before then now:
- plugin skills: 576 (7 skills), then **943** (16: the agent may open every skill but `init`; the five old names are 18 to 22 each);
- agents: 336 (4), then 244 (3);
- MCP tools (off / alpha): 4,838 / 5,844, unchanged; MCP server instructions: 0 / 526, unchanged;
- SessionStart hook output: 325, unchanged.

The Skills line rose by 367 and Claude Code's own System tools line fell by the same 367, as in the earlier runs, so the net start moved only by the agents' 92.

Static add (CLAUDE.md block 59 + LAB.md by the 3.1-byte counter): 59 + 2,230 = 2,289 before, 59 + 2,133 = 2,192 now.

| Start, with the static add | off before | off now | alpha before | alpha now | Frozen bar (13 Dec) |
|---|---:|---:|---:|---:|---|
| Plugin skills | 576 | 943 | 576 | 943 | none: the old limit of 384 is dropped (22 Dec) |
| Default (tool search on) | 2,790 | **2,601** | 3,316 | **3,127** | <= 2,700 off / <= 3,200 alpha: **PASS** both (the base was over both) |
| Tool search off | 8,396 | 8,207 | 9,928 | 9,739 | stated, no bar |

**The limit is the net start with the static add** (2,700 off / 3,200 alpha): that is what a user pays. The skills line alone has no limit since 22 Dec 2026. The agent may open every skill but `init`, and what the line gains, Claude Code's own System tools line loses. The 384 in the sections below is history.

The static counter against these files (`tests/kr2/test_budget_pin.py`): skills 966 against 943, agents 279 against 244.

## Re-measured 18 Dec

M0 (no model). Run Fri 18 Dec 2026, 01:04 to 01:05 EET. **Claude Code version: 2.1.345**, the pinned binary `<work folder>/bin/claude` (`--version`: 2.1.345), with `DISABLE_AUTOUPDATER=1` (set by the script). The files before this one were taken at 2.1.335 until 6 Dec and at the Claude app's 2.1.345 on 13 and 14 Dec; `measure_context.sh` takes any binary as `$B` and was not changed. Same stand-ins (`measure/mcp_stub.py` serving `tools-off.json` / `tools-alpha.json` unchanged, one stdio process per server), dead proxy, no login, no model call. The lab folder was written fresh by this kit's `qwk lab init --apply`. All six configurations were rerun; the raw files in `release/evidence/measure/` are now these. Baseline: 12,610 default / 26,587 with tool search off (14 Dec: 12,616 / 26,593; the 6 tokens are in Claude Code's own system prompt and appear in every configuration).

Since this change data-starter, import and data-audit start on their own (the extra always-on tokens are accepted), so plugin skills at start are now 7.

| Net start (tokens, Claude Code's count) | off 14 Dec | off 18 Dec | alpha 14 Dec | alpha 18 Dec |
|---|---:|---:|---:|---:|
| Default (tool search on) | 501 | 501 | 1,015 | 1,015 |
| Tool search off | 6,095 | 6,095 | 7,627 | 7,627 |

Categories, tool search off (alpha / off), 14 Dec then 18 Dec:
- plugin skills: 359 / 359 (4 skills), then **556 / 556** (7 skills: data-adapter 77, data-audit 69, data-starter 60, deflated-sharpe 95, idea 95, import 68, trades-needed 92);
- agents: 336 / 336, then 336 / 336;
- MCP tools: 5,844 / 4,838, then 5,844 / 4,838;
- MCP server instructions: 526 / 0, then 526 / 0;
- SessionStart hook output: 297 / 297, then 307 / 307;
- Claude Code's System tools line: 23,057, then 22,860.

Net start did not move: the Skills line rose by 197 and the System tools line fell by the same 197, as on 14 Dec.

Static add (CLAUDE.md block 59 + today's LAB.md 1,476 = 1,535; on 14 Dec 1,536):

| Start, with the 1,535 added | off | alpha | Frozen bar (KIT-DISCOVERY-CHECK, 13 Dec) |
|---|---:|---:|---|
| Plugin skills | 556 | 556 | ≤ 384: **over the bar by 172**, accepted on 18 Dec |
| Default (tool search on) | **2,036** | **2,550** | ≤ 2,700 off / ≤ 3,200 alpha, against 7,000: **PASS** both |
| Tool search off | 7,630 | 9,162 | stated, no bar; over 7,000 as before |

The kit's static counter (3.1 bytes a token), checked against these files by `tests/kr2/test_budget_pin.py`: off 6,050 against 6,095 measured, alpha 7,547 against 7,627; skills 552 against 556. All 11 pin tests pass (no number edited).

## Re-measured 14 Dec

M0 (no model). Run Mon 14 Dec 2026, 12:53 to 12:54 EET. This version makes `idea` model-invocable, so plugin skills at start are now 4. Same Claude Code 2.1.345 binary (the Claude app's, found as `QW_M1_CLAUDE` finds it), same `measure_context.sh`, same stand-ins (`measure/mcp_stub.py` serving `tools-off.json` / `tools-alpha.json` unchanged), dead proxy, no login, no model call. All six configurations were rerun; the raw files in `release/evidence/measure/` are now these, and `budget_model.measured` reads them. The lab folder was written fresh by this kit's `qwk lab init --apply`. Baseline: 12,616 default / 26,593 with tool search off (13 Dec: 12,613 / 26,590; the 3 tokens are in Claude Code's own system prompt and appear in every configuration).

| Net start (tokens, Claude Code's count) | off 13 Dec | off 14 Dec | alpha 13 Dec | alpha 14 Dec |
|---|---:|---:|---:|---:|
| Default (tool search on) | 501 | 501 | 1,015 | 1,015 |
| Tool search off | 6,095 | 6,095 | 7,627 | 7,627 |

Categories, tool search off (alpha / off), 13 Dec then 14 Dec:
- plugin skills: 264 / 264 (3 skills), then **359 / 359** (4 skills: data-adapter 77, deflated-sharpe 95, idea 95, trades-needed 92);
- agents: 336 / 336, then 336 / 336;
- MCP tools: 5,844 / 4,838, then 5,844 / 4,838;
- MCP server instructions: 526 / 0, then 526 / 0;
- SessionStart hook output: 297 / 297, then 297 / 297;
- what the plugin adds to Claude Code's System tools line: 504, then 409.

Net start did not move. The Skills line rose by 95 (idea) and the System tools line fell by the same 95, so Claude Code's total is unchanged in all four configurations.

Static add (CLAUDE.md block 59 + today's LAB.md 1,477 = 1,536; on 13 Dec 1,514):

| Start, with the 1,536 added | off | alpha | Frozen bar (KIT-DISCOVERY-CHECK, 13 Dec) |
|---|---:|---:|---|
| Plugin skills | 359 | 359 | ≤ 384: **PASS** |
| Default (tool search on) | **2,037** (13 Dec 2,015) | **2,551** (13 Dec 2,529) | ≤ 2,700 off / ≤ 3,200 alpha, against 7,000: **PASS** both |
| Tool search off | 7,631 (13 Dec 7,609) | 9,163 (13 Dec 9,141) | stated, no bar; over 7,000 as before |

The kit's static counter (3.1 bytes a token), checked against these files by `tests/kr2/test_budget_pin.py`: off 5,843 against 6,095 measured (-4.1%), alpha 7,340 against 7,627 (-3.8%); skills 355 against 359. All 11 pin tests pass (no number edited).

## Re-measured 13 Dec 2026 on the kit RC (`s/kit-rc` after 70b9062), Claude Code 2.1.345

This version makes three skills auto (deflated-sharpe, trades-needed, data-adapter), so plugin skill text at start fell from 743 tokens (8 skills) to 264 (3). The pinned 2.1.335 binary was not on this machine. All six configurations, baseline included, were re-run with the Claude app's 2.1.345 (same `measure_context.sh`, stand-ins, dead proxy, no login, no model call). The raw files in `release/evidence/measure/` are now these. Baseline: 12,613 default / 26,590 with tool search off.

| Net start (tokens, Claude Code's count) | off | alpha |
|---|---:|---:|
| Default (tool search on) | 501 | 1,015 |
| Tool search off | 6,095 | 7,627 |

Categories (tool search off; alpha / off): plugin skills 264 / 264, agents 336 / 336, MCP tools 5,844 / 4,838, instructions 526 / 0, SessionStart hook output 297 / 297. Net start rose a little although skills fell by 479: on 2.1.345 the plugin adds about 540 tokens to Claude Code's own system tools. With CLAUDE.md block 59 + LAB.md 1,455 (static count of today's LAB.md) = 1,514 added: default **2,015** (off) and **2,529** (alpha), **PASS** against 7,000; tool search off 7,609 and 9,141, over 7,000 as before. The 6 Dec text below is kept as it was.

- Kit sha: `e867033` (branch `s/kit-rel-ev`). Date: Sun 6 Dec 2026 (run 14:37 EET).
- Counter: **ESTIMATE**, ceil(UTF-8 bytes / 3.5). This is **not** the provider token-count figure; that is the release figure and is not part of this run.
- Limits (contextBudget.ts, app repo `2f38b4f7`): total 20,000, session start 7,000, 400 a call on average over 30 calls; server instructions at most 4,096 characters (what Claude Code shows the model).
- Reproduce: `PYTHONPATH=<checkout> python release/evidence/budget_static.py` (no model, no network).

## Verdict, 6 Dec: PASS in the default configuration; the worst case is stated beside it

- **Gate figure** (what the gate counts: the configuration customers get at the pinned Claude Code 2.1.335, with tool search on, so MCP tool definitions are deferred): session start **2,250** (alpha) and **1,724** (switches off) against 7,000: **PASS**. Total and per call: **PASS**.
- **Worst case, stated beside it:** with tool search **off**, alpha measures **8,863**, which is **1,863 over** the 7,000 bar (switches off: 7,331, 331 over). This applies when a user turns tool search off (`ENABLE_TOOL_SEARCH=false`). It also applies to other MCP clients that do not defer tool definitions: they load the full tool list at start (Codex, claude.ai, Claude Desktop; not measured here).
- No trim now: it passes in the default, and the worst case is documented. Later: trim the server's tool descriptions (3,095 to 7,448 tokens, depending on the flags) if a measurement on Codex or claude.ai shows they push a first turn over 7,000.

## MEASURED (supersedes the estimate verdicts below): Claude Code's own breakdown, no model call

- Claude Code **2.1.335** (the app's own binary the h2h driver clones), model `claude-sonnet-5-5`, 1M window. Date: Sun 6 Dec 2026, 14:50 EET.
- Command (`release/evidence/measure_context.sh`): `claude -p --input-format stream-json --output-format stream-json --verbose --model claude-sonnet-5-5 --plugin-dir <kit worktree> --mcp-config <stand-ins> --strict-mcp-config`, fed one `get_context_usage` control request and no user turn, in a fresh HOME and a lab folder holding the kit's lab files (`.quant/LAB.md`, `.claude/rules/*`, `CLAUDE.md` block). Run behind a dead proxy (`127.0.0.1:9`), so no network call, no model call, and no contact with staging or production was possible. `ENABLE_CLAUDEAI_MCP_SERVERS=false`; no login was used.
- The server and the TradingView stand-in are local stdio stand-ins (`measure/mcp_stub.py`) serving exactly the tool lists rendered from the app source (`measure/tools-*.json`, from wt-r `cc342a72`): configuration **alpha** = v2 descriptions + trade list on, 7 tools, with its instructions; **off** = switches off, 6 tools, no instructions. Raw figures: `release/evidence/measure/{baseline,off,alpha}-{default,nosearch}.json`.
- "Net start" = Claude Code's total for the configuration minus the same measurement with no plugin and no server (12,546 default / 26,487 with tool search off), so Claude Code's own system prompt, built-in tools and built-in skills are not charged to us.

| Net start (tokens, Claude Code's count) | off | alpha | Limit |
|---|---:|---:|---:|
| Default (tool search on: MCP tool definitions are deferred, not loaded at start) | 426 | 952 | 7,000 |
| Tool search off (`ENABLE_TOOL_SEARCH=false`: every definition loaded) | 6,033 | 7,565 | 7,000 |

Raw categories, tool search off, alpha: plugin skills 743 (8 skills), agents 336, MCP tools 5,844 (12 tools: our 7 at 4,496, the 5 stub tools at 1,348), MCP server instructions 526, SessionStart hook output 238 (as Claude Code wraps it); off: skills 743, agents 336, MCP tools 4,838, instructions 0, hooks 238. With tool search on, the same 5,844 / 4,838 are listed as "MCP tools (deferred)" and are not in the total.

**The 29 `disable-model-invocation` skills are not loaded.** Claude Code lists 8 plugin skills (743 tokens) and 21 skills in all with its 13 built-ins; the 29 do not appear. The app model's count of all 37 (2,699 estimated) overstates start by about 2,000.

**Not measurable without a model turn:** Claude Code loads `CLAUDE.md` and its `@LAB.md` import with the first user turn (`memoryFiles` is empty in a no-turn measurement; checked with a 1,400-token CLAUDE.md as well). They are added from the static count: block 59 + LAB.md 1,239 = 1,298 tokens (estimate).

| Start, with that 1,298 added | off | alpha | Verdict against 7,000 |
|---|---:|---:|---|
| Default (tool search on) | 1,724 | 2,250 | **PASS** both |
| Tool search off | 7,331 | 8,863 | **FAIL** both (331 and 1,863 over) |

Total over 30 calls (start + 315 hook tokens, static): at most 9,178, **PASS** against 20,000; average 10.5 a call (hooks, static), **PASS** against 400. Hook output per tool call is not something a no-turn measurement shows; the 315 is the static figure from the section below. The hooks' measured SessionStart output is 238 tokens (the estimate said 44: Claude Code wraps each hook's output).

Which verdict counts depends on whether tool search is on: it is Claude Code 2.1.335's default here (`toolSearch: {enabled: true, mode: "tst"}`), so the default verdict is the one a customer on this build gets; a customer who turns tool search off, or a client without it, gets the second. Deferred definitions still enter the context when the model fetches them.

**Drift of the counters against this measurement** (net start, tool search off): the kit's loaded-set counter at 3.1 bytes a token is +2.2% (off) and +1.3% (alpha), and is pinned within 10% by `tests/kr2/test_budget_pin.py` (recorded fixture, no Claude Code run). The same counter at the flat 3.5 is -9.0% and -9.9% in total, and -12% on the tool definitions alone: bytes/3.5 undercounts JSON-heavy text. `contextBudget.ts` as it stands (flat 3.5, all 37 skills counted, no agents) gives 7,945 for alpha against 8,863 measured with the memory files, -10.4%; its mistakes are partly offsetting (skills over, tools under), and it is blind to tool search.

## Estimate sections below (earlier today; kept for the record, superseded by the measurement above)

## Method, and what `measure_hook_cost.py` can and cannot do

`release/measure_hook_cost.py` measures hook launches and milliseconds per call, not tokens. It cannot produce a 30-call token figure by itself. This report therefore (1) counts the kit's always-on text from the files at `e867033`, (2) runs every hooks.json command that Claude Code would run for the call types in the scripted session (same shims and environment as `measure_hook_cost.py`, fresh temp HOME, the PyPI `venv` hook not run) and counts the stdout the model would read, and (3) counts the server `instructions` from the app source (a hand port of `apiMcpInstructions`, both the default and the `QW_API_TRADE_LIST=1` wording).

## Breakdown

| Phase | Source | Bytes | Tokens (est.) |
|---|---|---:|---:|
| start | skills front matter, all 37 (the app's counting model counts all; an over-count) | 9,379 | 2,699 |
| start | agents front matter (4 agents) | 1,159 | 333 |
| start | CLAUDE.md block (`templates/lab/claude-block.md`) | 205 | 59 |
| start | `LAB.md`, @-imported by that block (the app model counts only the block; counted here as it is loaded) | 4,336 | 1,239 |
| start | SessionStart hook output (h8; venv hook prints nothing the model reads) | 154 | 44 |
| start | server instructions, default wording | 1,330 | 380 |
| start | server instructions, `QW_API_TRADE_LIST=1` wording (the larger; used below) | 1,562 | 447 |
| per call | hook output, QuantWright call (before + after) | 0 | 0 |
| per call | hook output, TradingView-shaped call (before; upper bound, applied to all 5 stub calls) | 219 | 63 |
| 30 calls | 25 x 0 + 5 x 63 | | 315 (10.5 a call) |

Skill note: 29 of the 37 skills carry `disable-model-invocation: true`; if Claude Code leaves those descriptions out, the loaded skills are 8 and 651 tokens, not 2,699. Not assumed here. `templates/lab/rules/*.md` (2,393 bytes) are lab rules loaded by the lab, not counted as always-on.

## Follow-up (same day): server tool definitions, stub tools, second plugin, counted

Server tool definitions were rendered without a network call: a script (no longer kept) was bundled with esbuild from the app's source and called the real `registerApiTools` with a capturing stand-in for the MCP server, under a cleared environment. Each tool is counted as `{name, description, inputSchema}`, as contextBudget.ts counts it (output schemas are not counted: Claude Code does not show them to the model; with them the six-tool list would be 17,644 tokens, so a client that did forward them would fail every limit). The list depends on the server's switches, so three configurations are given. Stub TradingView tools: `simStub/tools.ts` (5 tools, 1,168 tokens).

"Both plugins": the kit, and the TradingView-shaped stand-in (its 5 tool definitions; it has no skills, hooks or instructions). The private `quantwright-extras` pack is a template only in this repo (`release/extras-manifest.template.json`); its text is not available here and is **not counted**.

| Start, tokens (estimate) | A: switches off (6 tools) | B: tool descriptions v2 + trade list on (7 tools) | C: every flag on (14 tools) |
|---|---:|---:|---:|
| server tool definitions | 3,095 | 3,975 | 7,448 |
| stub TradingView tool definitions | 1,168 | 1,168 | 1,168 |
| skills front matter, all 37 | 2,699 | 2,699 | 2,699 |
| CLAUDE.md block + SessionStart hook | 103 | 103 | 103 |
| **Start, as contextBudget.ts counts** | **7,065** | **7,945** | **11,418** |
| agents front matter + LAB.md import + server instructions | 1,572 | 2,019 | 2,019 |
| **Start, everything loaded** | **8,637** | **9,964** | **13,437** |
| Start, everything loaded, only the 8 model-invocable skills (651) | 6,589 | 7,916 | 11,389 |
| Added over 30 calls (hooks) | 315 | 315 | 315 |
| **Total, as the app counts / everything loaded** | **7,380 / 8,952** | **8,260 / 10,279** | **11,733 / 13,752** |

## Verdict against each limit (bytes/3.5 ESTIMATE, not the provider count)

| Limit | A | B | C |
|---|---|---|---|
| Start at most 7,000 | **FAIL** (7,065 app count; 8,637 all) | **FAIL** (7,945; 9,964) | **FAIL** (11,418; 13,437) |
| Total at most 20,000 | **PASS** | **PASS** | **PASS** |
| At most 400 a call (average, hooks) | **PASS** (10.5) | **PASS** | **PASS** |
| Server instructions at most 4,096 characters | PASS (off; 1,330 if on) | PASS (1,562) | PASS (1,562) |

Start passes only in A and B if Claude Code leaves out the 29 skills marked `disable-model-invocation` (6,589 in A passes; 7,916 in B does not), and only counting that way. The counting model counts all skills, so the report's verdict is **FAIL on start**, narrowly in the switches-off case (65 tokens over) and clearly in the others. The 7,000 limit is the one the app's `BUDGET` sets; the levers are skill descriptions (2,699), the 6 to 14 tool definitions (3,095 to 7,448) and the stub (1,168).

## Not counted

- The private `quantwright-extras` pack (not in this repo) and the real TradingView plugin (only the stand-in's tools are counted).
- The provider token count (this is the estimate), result cards, and which configuration production runs.
