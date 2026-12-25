# SPDX-License-Identifier: MIT
"""Three-line callbacks that log each hyperparameter trial as one version with `qwk record`.

The search behind a model is the biggest hidden count there is. These log each trial on your machine (logged, not
counted by a server), in the study `idea`. The settings and the result name the version: another model or another
feature set with the same settings is a new try, an identical rerun is not. If qwk can't log a trial, the search goes
on and one line on stderr says so.

One callback per search: LightGBM inside an Optuna search with both on counts each trial twice.

Pass `record=` to test without the CLI. Imports of optuna, scikit-learn and lightgbm are the caller's: nothing here
imports them.
"""
from __future__ import annotations

import json
import shlex
import subprocess
import sys
from typing import Callable, Optional

QWK = ["qwk"]
_told: set = set()  # the ideas whose user has read that tries were not logged


def qwk_record(idea: str, label: str) -> None:
    try:
        r = subprocess.run([*QWK, "record", "--study", idea, "--label", label], stderr=subprocess.PIPE, text=True)
        why = r.stderr.strip() if r.returncode else None
    except OSError as e:
        why = f"qwk didn't start: {e}"
    if why is not None and idea not in _told:
        _told.add(idea)
        print(f"Tries of this search were NOT logged ({why}). The search goes on. Afterwards, log them with: "
              f"qwk tries-declared <n> --study {shlex.quote(idea)}, where <n> is every version tried for this idea so "
              "far, this search included.", file=sys.stderr)


def _recorder(idea: str, what: str, record: Optional[Callable[[str], None]]):
    def log(params: dict, result) -> None:
        label = f"{idea}: {what} {json.dumps(params, sort_keys=True, default=str)} -> {json.dumps(result, default=float)}"
        record(label) if record else qwk_record(idea, label)
    return log


def optuna_callback(idea: str, record: Optional[Callable[[str], None]] = None):
    """study.optimize(objective, n_trials=50, callbacks=[optuna_callback('my-idea')])"""
    log = _recorder(idea, "optuna trial", record)

    def cb(study, trial):
        log(trial.params, trial.values or trial.intermediate_values)  # a pruned trial has only what it reported
    return cb


def lightgbm_callback(idea: str, record: Optional[Callable[[str], None]] = None, name: str = ""):
    """lgb.train(params, data, valid_sets=[valid], callbacks=[lightgbm_callback('my-idea')])

    The result is the first round's score on the validation sets. Without one, pass `name=` (the model and its
    features), or two runs with the same params count as one."""
    log = _recorder(idea, "lightgbm run", record)

    def cb(env):
        if env.iteration == env.begin_iteration:
            log(env.params, [name, *(list(r[:3]) for r in env.evaluation_result_list or [])])
    return cb


def log_search_cv(idea: str, search, record: Optional[Callable[[str], None]] = None):
    """After `search.fit(X, y)`: logs one version per setting tried. Works on any *SearchCV."""
    log = _recorder(idea, "search setting", record)
    results = search.cv_results_
    scores = sorted(k for k in results if k.startswith("mean_test_"))
    for i, params in enumerate(results["params"]):
        log(params, {k: results[k][i] for k in scores})
    return len(results["params"])
