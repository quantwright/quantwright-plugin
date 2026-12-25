# SPDX-License-Identifier: MIT
import importlib.util
import math
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from helpers_k5 import ROOT

from quantwright import records


def load(rel, name):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


C = load("combine/combine_example.py", "combine_example")
M = load("recipes/ml/trial_counter.py", "trial_counter")


def returns():
    rng = np.random.default_rng(5)
    dates = [f"d{i:03d}" for i in range(120)]
    return {k: dict(zip(dates, rng.normal(0.0005, s, 120))) for k, s in (("a", 0.01), ("b", 0.02), ("c", 0.005))}


def test_combined_n_is_exact():
    assert C.combined_n([10, 25, 40], 1) == 75
    assert C.combined_n([10, 25, 40], 2) == 76
    with pytest.raises(ValueError):
        C.combined_n([1], 0)


def test_inverse_vol_matches_hand_calculation():
    _, m = C.align(returns())
    w = C.inverse_vol_weights(m)
    sd = np.array([np.std(r, ddof=1) for r in m])
    assert math.isclose(w.sum(), 1.0, abs_tol=1e-12)
    assert np.allclose(w * sd, (w * sd)[0])  # weight times volatility is equal across rules


def test_correlation_and_drawdown():
    _, m = C.align(returns())
    assert np.allclose(C.correlation(m), np.corrcoef(m), atol=1e-12)
    dd, dur = C.max_drawdown(np.array([0.1, -0.2, -0.1, 0.05, 0.3]))
    eq = np.cumprod([1.1, 0.8, 0.9, 1.05, 1.3])
    assert math.isclose(dd, min(eq / np.maximum.accumulate(eq) - 1), abs_tol=1e-12)
    assert dur == 4


def test_odd_weights_and_few_days_are_said_not_refused(capsys):
    assert C.stated_weights([0.5, 0.2, 0.2]).tolist() == [0.5, 0.2, 0.2]
    assert "Weights add to 0.9, not 1; used as they are." in capsys.readouterr().out
    r = {"a": {f"d{i}": 0.0 for i in range(20)}, "b": {f"d{i}": 0.0 for i in range(20)}}
    assert C.align(r)[1].shape == (2, 20) and "Only 20 shared days" in capsys.readouterr().out


def trial(value=None, **params):
    return SimpleNamespace(params=params, values=None if value is None else [value], intermediate_values={})


def lgb_round(params, score=None, iteration=0, begin=0):
    scores = None if score is None else [("valid_0", "l2", score, False)]
    return SimpleNamespace(params=params, iteration=iteration, begin_iteration=begin, evaluation_result_list=scores)


def search(params, **scores):
    return SimpleNamespace(cv_results_={"params": params, **{f"mean_test_{k}": v for k, v in scores.items()}})


def test_ml_callbacks_log_one_version_per_trial():
    got = []
    cb = M.optuna_callback("idea", record=got.append)
    for i in range(50):
        cb(None, trial(0.1, depth=i))
    assert len(got) == 50
    got.clear()
    assert M.log_search_cv("idea", search([{"c": i} for i in range(24)], score=[0.5] * 24), record=got.append) == 24
    assert len(got) == 24
    got.clear()
    for i in range(10):
        lg = M.lightgbm_callback("idea", record=got.append)
        for it in range(5):
            lg(lgb_round({"num_leaves": i}, 0.5 - it / 10, it))
    assert len(got) == 10


@pytest.fixture
def real_qwk(tmp_path, monkeypatch):
    monkeypatch.setenv("PYTHONPATH", str(ROOT))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(M, "QWK", [sys.executable, "-P", "-m", "quantwright"])
    return lambda study: records.logged_tries(study, tmp_path)


def test_the_trials_are_versions_of_the_idea(real_qwk):
    """Through the real qwk: a setting with its result is one try of that study, whatever the search calls it, and an
    identical rerun adds none."""
    for _ in range(2):  # the second time round is the identical rerun
        cb = M.optuna_callback("rsi-dip")
        cb(None, trial(0.1, depth=3))
        cb(None, trial(0.2, depth=5))
        M.lightgbm_callback("rsi-dip")(lgb_round({"num_leaves": 15}, 0.4))
        M.log_search_cv("rsi-dip", search([{"c": 1}, {"c": 2}], score=[0.5, 0.6]))
    assert real_qwk("rsi-dip") == 5


def test_two_models_with_the_same_setting_names_are_two_sets_of_tries(real_qwk):
    settings = [{"max_depth": 3}, {"max_depth": 5}]
    M.log_search_cv("s", search(settings, score=[0.51, 0.52]))  # a forest
    M.log_search_cv("s", search(settings, score=[0.53, 0.54]))  # a boosting model
    assert real_qwk("s") == 4
    M.log_search_cv("m", search(settings, auc=[0.5, 0.5], loss=[0.1, 0.2]))  # more than one score
    M.log_search_cv("m", search(settings, auc=[0.5, 0.5], loss=[0.3, 0.2]))
    assert real_qwk("m") == 3
    for value in (0.1, 0.2):
        M.optuna_callback("o")(None, trial(value, max_depth=3))
    assert real_qwk("o") == 2
    for score in (0.1, 0.2):
        M.lightgbm_callback("l")(lgb_round({"max_depth": 3}, score))
    assert real_qwk("l") == 2
    for name in ("prices", "prices and volume"):  # no validation set, so no score: the caller names it
        M.lightgbm_callback("n", name=name)(lgb_round({"max_depth": 3}))
    assert real_qwk("n") == 2


def test_a_pruned_trial_is_told_apart_by_what_it_had_reported():
    got = []
    cb = M.optuna_callback("i", record=got.append)
    for reported in (0.1, 0.2):
        t = trial(depth=3)
        t.intermediate_values = {0: reported}
        cb(None, t)
    assert len(set(got)) == 2


def test_an_idea_name_with_a_colon_keeps_its_own_study(real_qwk):
    M.optuna_callback("gold: dip")(None, trial(0.1, depth=3))
    assert real_qwk("gold: dip") == 1 and real_qwk("gold") == 0


def test_a_lightgbm_model_trained_on_from_an_earlier_one_is_a_try():
    got = []
    lg = M.lightgbm_callback("i", record=got.append)
    for it in range(20, 25):
        lg(lgb_round({"num_leaves": 7}, 0.3, it, begin=20))
    assert len(got) == 1


@pytest.mark.parametrize("qwk", [["no-such-program-qwk"], [sys.executable, "-c", "import sys; sys.exit('the log is locked')"]])
def test_a_search_goes_on_without_qwk_and_says_once_that_nothing_was_logged(monkeypatch, capfd, qwk):
    monkeypatch.setattr(M, "QWK", qwk)
    monkeypatch.setattr(M, "_told", set())
    cb = M.optuna_callback("rsi: dip")
    for i in range(3):
        cb(None, trial(0.1, depth=i))
    err = capfd.readouterr().err
    assert err.count("NOT logged") == 1 and "qwk tries-declared <n> --study 'rsi: dip'" in err
    assert ("the log is locked" in err) == (qwk[0] == sys.executable)
