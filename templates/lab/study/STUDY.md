# Study: {name}

Started {date} with `qwk study new`.

| File | What it holds |
|---|---|
| `question.md` | The question, the one measure, and the decision on pass or fail. To fill in before the first run |
| `predictions.md` | What you expect before each run, and what came out |
| `kill.md` | When to stop. To fill in before the first run |
| `study.py` | The study's code, empty until somebody writes it. Its first lines pin the packages (PEP 723): `uv run study.py` runs it with them |
| `study.json` | The hash of those pins, for the run manifest |

The files start empty: a line in `<!-- -->` is a hint, not an answer. Every version run through `qwk run` is counted and listed in the lab's own log, so there is no list to keep here. The best of many tries is not one try.
