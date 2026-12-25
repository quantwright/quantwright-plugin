# SPDX-License-Identifier: MIT
"""Join the template, `qwk artifact footer` output and `qwk card --json` output into one HTML file.

The skill runs this as a shell command so the model never types a figure. The card block is the
card text byte for byte; nothing here rewrites it.
usage: python3 join.py TEMPLATE FOOTER_HTML CARD_JSON OUT_HTML [PREVIEW_HTML] [--lab DIR]
PREVIEW_HTML is the output of `qwk mode2-preview` (empty for any card but a mode-2 one).

The report also gets, where the template has their markers: the tries tree from the lab's log (`--lab`, else
the current folder's), as a data block the page draws, and the verify line, a command that checks this file
(`qwk artifact check <OUT_HTML's name>`, or `qwk verify <record link>` for a server record). Both need the kit's
`quantwright` package; without it the page says the tree isn't available and has no verify line.
"""
import json
import sys
from pathlib import Path


def _artifact():
    """quantwright.artifact, from the installed package or the kit this file ships in (source copy, plugin or wheel)."""
    try:
        from quantwright import artifact
        return artifact
    except ImportError:
        here = Path(__file__).resolve()
        for root in here.parents[2:4]:
            if (root / "quantwright" / "artifact.py").exists():
                sys.path.insert(0, str(root))
                try:
                    from quantwright import artifact
                    return artifact
                except ImportError:
                    sys.path.pop(0)
    return None


def join(template: str, footer: str, card_json: str, preview: str = "", tries: dict | None = None,
         verify: str = "") -> str:
    if "</script" in card_json.lower():
        raise ValueError("card text contains a closing script tag; refusing")
    block = '<script id="qw-card" type="application/json">' + card_json + "</script>"
    for marker in ("<!--qw:footer-->", "<!--qw:card-->"):
        if template.count(marker) != 1:
            raise ValueError(f"template must hold {marker} once")
    out = template.replace("<!--qw:footer-->", footer).replace("<!--qw:card-->", block)
    tree = json.dumps(tries if tries is not None else {"schema": "qw-tries-1", "studies": None}, ensure_ascii=True)
    out = out.replace("<!--qw:tries-->", '<script id="qw-tries" type="application/json">'
                      + tree.replace("<", "\\u003c") + "</script>")
    out = out.replace("<!--qw:verify-->", verify)
    return out.replace("<!--qw:preview-->", preview.strip())


def main(argv: list[str]) -> int:
    args = list(argv)
    lab = None
    if "--lab" in args:
        i = args.index("--lab")
        lab = args[i + 1]
        del args[i:i + 2]
    tpl, foot, card, out = (Path(a) for a in args[:4])
    prev = Path(args[4]).read_text(encoding="utf-8") if len(args) > 4 else ""
    card_text = card.read_text(encoding="utf-8")
    art = _artifact()
    tries = art.tries_tree(lab) if art else None
    verify = art.verify_line(json.loads(card_text), out.name) if art else ""
    Path(out).write_text(join(tpl.read_text(encoding="utf-8"), foot.read_text(encoding="utf-8"), card_text, prev, tries, verify), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
