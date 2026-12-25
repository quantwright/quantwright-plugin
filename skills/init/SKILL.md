---
name: init
description: "Set up a QuantWright lab in this folder: shows one plan, takes one yes, then writes the lab's files. The user types this one, because it writes to their folder."
disable-model-invocation: true
---

# Set up a lab here

A lab keeps the log of tries, the hidden years and the user's ideas in this folder. Everything else in the kit works without one. `qwk lab init` does the file work and never overwrites a file the user changed.

1. **Look.** `qwk lab init --plan` writes nothing. It lists each file it would write or keep, whether a TradingView server is in the user's settings, and whether Codex is there. If `qwk` isn't found, the plugin is still building it: start a new session. If that doesn't help, `uv` or Python 3.11 is missing. `qwk doctor` says what else needs doing.
2. **Show the plan as printed and ask once: "Write these files?"** List the optional parts in the same message, all off, and ask which of them they want by name. A plain "yes" means the files alone: leave every optional part off, and say at the end that they can still ask for one.
   - the count of tries in the status line (`qwk lab band install`);
   - the three worked cases for `learn`;
   - in Claude Code, a limit that keeps the agent's file reads inside this folder;
   - with Codex, the lab's hooks for it (`.codex/hooks.json`).
   With a TradingView server, add that one question about its data follows. On a no, nothing is written.
3. **Write.** `qwk lab init --apply`. A file the user has changed stays, and the new version lands beside it as `<name>.new`. The command prints the difference: show it, and leave both files for the user to choose. If a write fails, it puts back what it changed and says why.
4. **TradingView, if it was found.** `qwk lab guard install` adds a rule that asks before a TradingView tool runs. If it can't tell which server is TradingView's, ask. It prints a question about training on their data; show it word for word and let the user answer.
5. **Codex, on a yes.** From Claude Code, run `qwk lab codex-hook install --server <name>`, or with `--no-tradingview`. Codex's own sandbox can't write that folder, so there the user types the line in their own terminal. It works only after they trust the folder in Codex, type `/hooks` and trust the QuantWright entry.
6. **Worked cases, if they asked for them.** `cp -R "$(qwk path learn/lab)" lab`, then run each case's `build` line from `lab/cases.json`. Leave the `holdout` lines: that look is the learner's.
7. **The limit on file reads, if they asked for it, always last:** `qwk lab read-limit`. From then on the kit's own folder can't be read either, so finish step 6 first.

Finish with what was written and what was kept, and what to say next: a trading idea in their own words, or a file to add.

Good to know: running it again changes nothing if nothing changed. The weekly debrief count is off, and it sends nothing; the user turns it on with `qwk settings debrief-count on` in their own terminal. A monthly limit for Databento is set in Databento's own portal, where no agent can move it. To remove the lab, delete the files whose hash still matches `lab.toml` and our marked blocks; `research/` stays.

No measured gain yet from this skill.
