import pandas as pd
import pytest

from gridline import forecast, model


def test_self_sufficient_region_is_green():
    r = model.assess_hour({"A": 100}, {"A": 120}, {})
    assert r.status["A"] == "green"


def test_neighbor_with_real_spare_makes_region_yellow():
    # A needs 100*1.1 - 90 = 20 MW. B has 200 - 100*1.1 = 90 MW reliable spare.
    r = model.assess_hour({"A": 100, "B": 100}, {"A": 90, "B": 200}, {("B", "A"): 50})
    assert r.status["A"] == "yellow"
    assert r.covered["A"] == pytest.approx(20)
    assert r.transfers == [("B", "A", pytest.approx(20))]


def test_donor_keeps_its_own_reserve():
    # B can technically spare 5 MW (105 - 100) but only by dropping below its
    # 10% reserve. Reliable plan gives nothing; donor-blind check counts 5.
    r = model.assess_hour({"A": 100, "B": 100}, {"A": 100, "B": 105}, {("B", "A"): 50})
    assert r.covered["A"] == 0
    assert r.naive_covered["A"] == pytest.approx(5)
    assert r.status["A"] == "red"


def test_line_limit_caps_transfer():
    r = model.assess_hour({"A": 100, "B": 100}, {"A": 80, "B": 500}, {("B", "A"): 10})
    assert r.covered["A"] == pytest.approx(10)
    assert r.status["A"] == "red"


def test_two_regions_cannot_claim_same_spare():
    # D has 20 MW spare; A and C each need 20. Only 20 MW total can move.
    need = {"A": 20, "C": 20}
    covered, transfers = model.allocate(need, {"D": 20}, {("D", "A"): 100, ("D", "C"): 100})
    assert sum(covered.values()) == pytest.approx(20)
    assert sum(mw for *_, mw in transfers) == pytest.approx(20)


def test_generation_only_ba_is_pure_donor():
    r = model.assess_hour({"A": 100}, {"A": 90, "G": 30}, {("G", "A"): 30})
    assert r.status["A"] == "yellow"


def test_cold_derate_curve():
    assert model.cold_derate(40) == 0
    assert model.cold_derate(20) == 0
    assert model.cold_derate(10) == pytest.approx(0.11)
    assert model.cold_derate(0) == pytest.approx(0.22)
    assert model.cold_derate(-30) == pytest.approx(0.30)  # capped
    assert model.cold_derate(float("nan")) == 0


def test_forecast_never_trains_on_the_month_it_predicts():
    idx = pd.date_range("2021-01-01", "2022-03-31 23:00", freq="h")
    temp = pd.Series(50.0, index=idx)
    demand = pd.Series(1000.0, index=idx)
    demand.loc["2022-03"] = 5000.0  # a jump the model must not have seen
    f = forecast.forecast_ba(demand, temp, "TVA", "2022-03-01", "2022-03-31 23:00")
    assert f.max() < 1500


def test_plan_uses_high_end_only_in_rare_weather():
    import numpy as np
    from gridline import forecast as fc
    idx = pd.date_range("2018-01-01", "2022-12-31 23:00", freq="h")
    rng = np.random.default_rng(0)
    temp = pd.Series(50 + 15 * np.sin(np.arange(len(idx)) * 2 * np.pi / 8766) + rng.normal(0, 3, len(idx)), index=idx)
    temp.loc["2022-12-23"] = -20.0  # far colder than anything in training
    demand = 1000 + 20 * np.maximum(0, 65 - temp) + rng.normal(0, 20, len(idx))
    bal = pd.DataFrame({"ba": "TVA", "utc": idx, "demand": demand.values})
    wx = pd.DataFrame({"ba": "TVA", "utc": idx, "temp_f": temp.values})
    p = fc.plan(bal, wx, "2022-12-01", "2022-12-31 23:00").set_index("utc")
    rare_day, normal_day = p.loc["2022-12-23"], p.loc["2022-12-10"]
    assert rare_day.rare.all() and not normal_day.rare.any()
    assert (rare_day.gl_fcst >= rare_day.gl_expected).all()
    assert (normal_day.gl_fcst == normal_day.gl_expected).all()
