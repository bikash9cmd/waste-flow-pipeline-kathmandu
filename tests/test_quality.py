"""The gold gate, check by check, on small hand-built tables."""
import numpy as np
import pandas as pd
import pytest

from fohor import analysis, config, pipeline, quality
from fohor.source import LocalSource
from fohor.storage import read_json
from tests.conftest import RELEASE_A, make_release


def _gold(**overrides) -> dict[str, pd.DataFrame]:
    lgs = config.VALLEY_LOCAL_GOVS
    tpd = config.LANDFILL_TONNES_PER_DAY / len(lgs)
    mw = pd.DataFrame({
        "name_en": [lg.name_en for lg in lgs],
        "population": [160_000] * len(lgs),
        "haul_km_mean": [25.0] * len(lgs),
        "tonnes_per_day": [tpd] * len(lgs),
        "implied_kg_per_person_day": [0.486] * len(lgs),
    })
    reg = pd.DataFrame({"kind": ["drop_off", "drop_off", "bin", "collector"], "active": [True, True, True, True]})
    gold = {"municipality_waste": mw, "facility_registry": reg}
    gold.update(overrides)
    return gold


def _checks(gold, previous=None) -> set[str]:
    return {i["check"] for i in quality.gold_checks(gold, previous) if i["severity"] == "block"}


def test_clean_gold_passes():
    assert quality.decide(quality.gold_checks(_gold(), None))["passed"]


@pytest.mark.parametrize("mutate, check", [
    (lambda mw: mw.iloc[1:], "local_gov_count"),
    (lambda mw: mw.assign(population=[0] + [160_000] * 17), "population_positive"),
    (lambda mw: mw.assign(haul_km_mean=[np.nan] + [25.0] * 17), "haul_present"),
    (lambda mw: mw.assign(haul_km_mean=[120.0] + [25.0] * 17), "haul_range"),
    (lambda mw: mw.assign(tonnes_per_day=mw["tonnes_per_day"] * 0.9), "tonnage_conserved"),
])
def test_each_municipality_check_blocks(mutate, check):
    gold = _gold()
    gold["municipality_waste"] = mutate(gold["municipality_waste"])
    assert check in _checks(gold)


def test_no_active_drop_offs_blocks_even_without_a_previous_release():
    reg = pd.DataFrame({"kind": ["drop_off", "bin", "bin", "collector"], "active": [False, True, True, True]})
    assert _checks(_gold(facility_registry=reg)) == {"drop_offs_active"}


def test_losing_drop_offs_blocks_when_the_total_barely_moves():
    before = pd.DataFrame({"kind": ["drop_off"] + ["bin"] * 9, "active": [True] * 10})
    after = pd.DataFrame({"kind": ["bin"] * 9, "active": [True] * 9})
    assert _checks(_gold(facility_registry=after), {"facility_registry": before}) == {"drop_offs_active"}


def test_drop_off_access_is_missing_not_infinite_without_drop_offs():
    pts = pd.DataFrame({"gers_id": ["a", "a", "b"], "lon": [85.3, 85.31, 85.4], "lat": [27.7, 27.7, 27.7],
                        "weight": [1.0, 2.0, 1.0]})
    fac = pd.DataFrame({"kind": ["bin"], "active": [True], "lon": [85.3], "lat": [27.7]})
    out = analysis.drop_off_access(pts, fac)
    assert out["nearest_drop_off_m_median"].isna().all()
    assert (out["share_within_2000m"] == 0).all()


def test_release_with_bins_but_no_drop_offs_is_not_published(upstream, lake):
    make_release(upstream, RELEASE_A, drop_offs=False)
    src = LocalSource(upstream)
    res = pipeline.run_all(src, src, lake, RELEASE_A)
    assert res["status"] == "blocked", res
    assert not lake.list("gold/_current.json")
    report = read_json(lake, lake.list(f"quality/release={RELEASE_A}/")[-1])
    assert [i["check"] for i in report["blocking"]] == ["drop_offs_active"]
