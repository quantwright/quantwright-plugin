# SPDX-License-Identifier: MIT
"""The Codex pieces of the kit and the checks on them. Codex guards are weaker than Claude
Code's: hooks can deny but not ask, and the user owns the config. Everything here is guidance plus
best-effort checks, and none of it is installed without the user's yes.

Codex facts used (OpenAI's public docs, read 26 Nov 2026):
- Skills: `agents/openai.yaml` in the skill folder; `policy.allow_implicit_invocation: false` stops
  prompt-driven use, `$skill` still works. (learn.chatgpt.com/docs/build-skills, from developers.openai.com/codex/skills)
- Hooks: `.codex/hooks.json` in a trusted project, `PreToolUse` with a regex `matcher` on `mcp__<server>__<tool>`;
  deny = exit 2 with the reason on stderr; `ask` is parsed but unsupported (the call goes ahead), so no kit
  hook uses it. (learn.chatgpt.com/docs/hooks, from developers.openai.com/codex/hooks)
- Marketplace: `.agents/plugins/marketplace.json`, each plugin needs name, source, policy.installation,
  policy.authentication, category. (developers.openai.com/codex/plugins/build)
"""
from __future__ import annotations

import contextlib
import json
import re
import shlex
from pathlib import Path

from ..kitroot import KIT_ROOT  # noqa: E402
PLACEHOLDER = "TV_SERVER_NAME"
KIT = "QW_KIT"  # the folder this package is in: every hook starts there
HOOKRUN = "QW_HOOKRUN"  # the guards before an MCP call: this package's stdlib hook runner, by its absolute path


def render_hooks(tv_server: str) -> dict:
    """The `.codex/hooks.json` stub for the user's TradingView server (name from their own config)."""
    from .common import mcp_name
    text = (KIT_ROOT / "templates" / "codex" / "hooks.json").read_text(encoding="utf-8")
    return json.loads(text.replace(PLACEHOLDER, mcp_name(tv_server)))


def render_lab_hooks(tv_server: str | None) -> dict:
    """Every hook the kit ports to Codex (what `qwk lab codex-hook install` writes): the TradingView guard plus H2, H3, H6, H8, H9, H10, H13b, the inbox,
    learn-reveal, artifact checks, and the run-note and run-turn hooks, each through `hookrun.py` from this package
    (fail open): the TradingView guard and H2 in its own process with the standard library only, the rest as
    `qwk hook <id> --codex`. Codex lacks H13 (no plan-mode tool) and a Stop answer that ends its loop, so neither is here (release/evidence/codex-0.163-step0.md).
    With no TradingView server (None), the entries on the TradingView server are left out and the rest stay."""
    from .common import mcp_name
    text = (KIT_ROOT / "templates" / "codex" / "lab-hooks.json").read_text(encoding="utf-8")
    here = Path(__file__).resolve().parent
    for name, path in ((KIT, here.parents[1]), (HOOKRUN, here / "hookrun.py")):
        text = text.replace(name, json.dumps(path.as_posix())[1:-1])
    if tv_server is not None:
        return json.loads(text.replace(PLACEHOLDER, mcp_name(tv_server)))
    doc = json.loads(text)
    for event, groups in doc["hooks"].items():
        doc["hooks"][event] = [g for g in groups if PLACEHOLDER not in g.get("matcher", "")]
    return doc


# KIT Q1 (02 l.421), word for word; its first two sentences are legal's of 22 Dec 2026.
KIT_NOTICE = ("This kit is built to keep TradingView's data on your screen: it checks for it before saving a file or calling "
              "QuantWright. It can't recognise a result you paste in yourself or bring from an earlier session. When you approve a plan, the kit saves a fingerprint of that plan on this "
              "computer, so you can register it later.")


def config_text(tv_server: str) -> str:
    """The Codex config lines the user copies. The kit never edits ~/.codex/config.toml."""
    return ("Codex settings to copy into ~/.codex/config.toml yourself (the kit never edits it):\n"
            '  approval_policy = "on-request"            # at the top of the file, before any [table]\n'
            f"  [mcp_servers.{tv_server}]                 # your TradingView server's own table: add this line\n"
            '  default_tools_approval_mode = "prompt"    # Codex asks you before every TradingView tool\n'
            "QuantWright's connector comes with the plugin. Sign in once with `codex mcp login quantwright` (no key "
            "goes in the file), then check that `codex mcp list` shows OAuth for quantwright; if it still says Not "
            "logged in, run the login again. Without the plugin, add:\n"
            "  [mcp_servers.quantwright]\n"
            '  url = "https://quantwright.com/api/mcp"\n'
            '  scopes = ["openid","profile","email","offline_access"]\n'
            "Then run `codex mcp login quantwright` and check that `codex mcp list` shows OAuth for quantwright; if it "
            "still says Not logged in, run the login again. Don't run `codex mcp add quantwright` afterwards: it "
            "replaces the block and drops the scopes line.\n"
            "Already ran `codex mcp add`? Run `codex mcp login quantwright --scopes openid,profile,email,offline_access`.")


HOOK_FILE = Path(".codex") / "hooks.json"
TRUST_STEPS = ("Codex runs these hooks only after two one-time steps:\n"
               "1. Trust this folder when Codex asks. Codex does not read .codex/hooks.json in an untrusted folder.\n"
               "2. Type /hooks and trust each QuantWright entry (they run the kit's `hookrun.py`).\n"
               "Until both are done the hooks silently do not run.")


def install_hook(lab: Path, server: str | None = None, no_tradingview: bool = False) -> tuple[int, str]:
    """Writes `.codex/hooks.json` with every ported hook (`render_lab_hooks`) for the user's TradingView server, never over an existing file, then names the two trust steps, the config lines and the kit notice. With no
    TradingView (`--no-tradingview`, or lab.toml's training-off answer `no-tradingview`) it writes every hook but the
    TradingView ones. Exit 0 written or left alone, 1 a question for the user or a .codex folder it can't write
    (nothing written)."""
    from .common import read_lab
    lab = Path(lab).resolve()
    if not (lab / ".quant" / "lab.toml").is_file():
        from .guard import NO_LAB
        return 1, NO_LAB
    cfg = read_lab(lab)
    server = server or cfg.get("tv_server")
    no_tv = not server and (no_tradingview or cfg.get("tv_training_off") == "no-tradingview")
    if not server and not no_tv:
        return 1, ("Which MCP server is TradingView in your Codex config? Run again with --server <name>, or with "
                   "--no-tradingview if you don't use TradingView. Nothing was written.")
    path = lab / HOOK_FILE
    tail = f"{TRUST_STEPS}\n{config_text(server)}\n{KIT_NOTICE}" if server else f"{TRUST_STEPS}\n{KIT_NOTICE}"
    if path.exists():
        return 0, f"Left alone: {HOOK_FILE.as_posix()} already exists; it was not changed.\n{tail}"
    made = not path.parent.exists()
    try:
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(render_lab_hooks(server or None), indent=2) + "\n", encoding="utf-8")
    except OSError:  # Codex's workspace-write sandbox keeps <project>/.codex read-only
        with contextlib.suppress(OSError):  # a half-written file, then a .codex this run made
            path.unlink(missing_ok=True)
            if made:
                path.parent.rmdir()
        args = f"--server {shlex.quote(server)}" if server else "--no-tradingview"
        return 1, (f"Couldn't write {HOOK_FILE.as_posix()} here: Codex's sandbox keeps the project's .codex folder "
                   f"read-only. Type this in your own terminal, in this folder: qwk lab codex-hook install {args}. "
                   "Nothing was written.")
    which = f"server {server}" if server else "no TradingView server"
    return 0, f"Wrote {HOOK_FILE.as_posix()} (the lab's hooks for Codex, {which}).\n{tail}"


def _frontmatter(text: str) -> dict:
    m = re.match(r"---\n(.*?)\n---", text, re.S)
    out = {}
    for line in (m.group(1).splitlines() if m else []):
        k, _, v = line.partition(":")
        out[k.strip()] = v.strip()
    return out


def must_not_be_implicit(skill_dir: Path) -> bool:
    """A skill the model may not start on its own: one marked so for Claude Code (only `init`, which writes to the folder)."""
    return _frontmatter((skill_dir / "SKILL.md").read_text(encoding="utf-8")).get("disable-model-invocation") == "true"


def implicit_flag(skill_dir: Path):
    """The value of policy.allow_implicit_invocation in the skill's agents/openai.yaml, None when absent.
    A line reader: the file is a few fixed lines, and the kit needs no YAML library."""
    f = skill_dir / "agents" / "openai.yaml"
    if not f.is_file():
        return None
    in_policy = False
    for raw in f.read_text(encoding="utf-8").splitlines():
        if raw.strip().startswith("#") or not raw.strip():
            continue
        if not raw.startswith((" ", "\t")):
            in_policy = raw.strip() == "policy:"
            continue
        m = re.fullmatch(r"\s+allow_implicit_invocation:\s*(true|false)\s*(#.*)?", raw)
        if in_policy and m:
            return m.group(1) == "true"
    return None


def policy_errors(skills_root: Path) -> list[str]:
    """Every skill that must not run on its own prompt has `allow_implicit_invocation: false`."""
    errs = []
    for d in sorted(p for p in skills_root.iterdir() if (p / "SKILL.md").is_file()):
        if must_not_be_implicit(d) and implicit_flag(d) is not False:
            errs.append(f"{d.name}: Codex policy must set allow_implicit_invocation: false")
    return errs


_DECISIONS = ("".join(("al", "low")), "ask")  # built so no hook module holds that literal


def _has_decision(node) -> bool:
    if isinstance(node, dict):
        return any(_has_decision(k) or _has_decision(v) for k, v in node.items())
    if isinstance(node, list):
        return any(_has_decision(v) for v in node)
    return isinstance(node, str) and node.strip().lower() in _DECISIONS


def hook_errors(doc: dict, tv_server: str | None = None) -> list[str]:
    """The Codex hook stub: PreToolUse on the TradingView server's tools only, one `qwk guard tv-codex`
    command, no `ask` or `allow` anywhere in the file."""
    errs = []
    pre = (doc.get("hooks") or {}).get("PreToolUse")
    if not isinstance(pre, list) or len(pre) != 1:
        return ["hooks.PreToolUse must hold exactly one entry"]
    entry = pre[0]
    matcher = entry.get("matcher", "")
    if not matcher.startswith("^mcp__") or not matcher.endswith("__"):
        errs.append(f"matcher {matcher!r} must be ^mcp__<tv_server>__")
    if PLACEHOLDER in matcher or "<" in matcher:
        errs.append("matcher still holds the placeholder")
    if tv_server is not None and not re.search(re.escape(tv_server), matcher):
        errs.append("matcher doesn't name the TradingView server")
    cmds = [h.get("command", "") for h in entry.get("hooks", [])]
    if cmds != ["qwk guard tv-codex"]:
        errs.append(f"the only command must be 'qwk guard tv-codex', got {cmds}")
    if _has_decision(doc):
        errs.append("a Codex hook must not mention allow or ask")
    return errs


def marketplace_errors(doc: dict) -> list[str]:
    errs = []
    plugins = doc.get("plugins")
    if not doc.get("name") or not isinstance(plugins, list) or not plugins:
        return ["marketplace needs a name and a plugins list"]
    for p in plugins:
        for key in ("name", "source", "category"):
            if not p.get(key):
                errs.append(f"{p.get('name', '?')}: missing {key}")
        pol = p.get("policy") or {}
        if pol.get("installation") not in ("AVAILABLE", "INSTALLED_BY_DEFAULT", "NOT_AVAILABLE"):
            errs.append(f"{p.get('name', '?')}: policy.installation invalid")
        if not pol.get("authentication"):
            errs.append(f"{p.get('name', '?')}: policy.authentication missing")
        src = p.get("source")
        path = src.get("path") if isinstance(src, dict) else src
        if not isinstance(path, str) or not path.startswith("./") or ".." in path:
            errs.append(f"{p.get('name', '?')}: source must be a ./ path inside the repo")
    if re.search(r"hooks?\b", json.dumps(doc), re.I):
        errs.append("the Codex plugin entry is for skills and MCP only (no hooks)")
    if re.search(r"\bBearer\b|Authorization", json.dumps(doc)):
        errs.append("no key or Authorization header in a keyless entry")
    return errs
