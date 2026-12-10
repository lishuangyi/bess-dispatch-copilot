"""The seal manifest and the stress helpers (invariance, replaced prices), on synthetic data and temporary files."""

import datetime as dt

import numpy as np
from synthetic import sources

from copilot.cases import invariance, pre_gate, replace_day_prices
from copilot.replay import replay_day
from copilot.scenario import Scenario
from copilot.seal import check_manifest, sealed_files, write_manifest
from copilot.settings import SiteSettings

D = dt.date(2026, 3, 10)
S = SiteSettings.load()


def test_manifest_lists_sealed_files_and_the_scripts_they_name(tmp_path):
    (tmp_path / "evals/cases/sealed").mkdir(parents=True)
    (tmp_path / "evals/events").mkdir(parents=True)
    (tmp_path / "evals/events/normal.yaml").write_text("name: normal\n")
    (tmp_path / "evals/events/other.yaml").write_text("name: other\n")
    case = tmp_path / "evals/cases/sealed/s01.yaml"
    case.write_text("scenario: evals/events/normal.yaml\n")
    assert sorted(p.name for p in sealed_files(tmp_path)) == ["normal.yaml", "s01.yaml"]
    write_manifest(tmp_path)
    assert check_manifest(tmp_path) == []
    (tmp_path / "evals/events/normal.yaml").write_text("name: changed\n")
    assert check_manifest(tmp_path) == ["evals/events/normal.yaml changed since sealing"]
    (tmp_path / "evals/cases/sealed/s02.yaml").write_text("x: 1\n")
    assert "evals/cases/sealed/s02.yaml is sealed but not listed" in check_manifest(tmp_path)


def test_the_committed_seal_holds():
    assert check_manifest() == []


def run(events_extra=(), src=None):
    sc = Scenario.model_validate(
        {
            "name": "t",
            "approvals": [{"at": "D-1 11:00", "draft": 1, "action": "approve", "role": "trader"}],
            "events": list(events_extra),
        }
    )
    return replay_day(
        D,
        S,
        src or sources(),
        sc.build_events(D, S.release, S.site_id),
        "0" * 64,
        world_specs=(sc.da_result, sc.settlement),
    )


def test_replacing_the_days_prices_changes_settlement_but_no_pre_gate_record():
    base = sources()
    swapped = replace_day_prices(base, D, 1.5)
    a, b = base.market.series("quarterhour"), swapped.market.series("quarterhour")
    assert not np.allclose(a.day_prices(D), b.day_prices(D))
    assert np.allclose(a.day_prices(D - dt.timedelta(days=1)), b.day_prices(D - dt.timedelta(days=1)))
    r1, r2 = run(), run(src=swapped)
    assert invariance(D, r2.records, r1.records) == []
    assert r1.records[-1].model_dump() != r2.records[-1].model_dump()  # the statement's cash differs


def test_a_pre_gate_derate_breaks_invariance_and_one_after_the_gate_does_not():
    derate = {"kind": "asset_status", "from": "D 20:00", "until": "D+1 00:00", "available_mw": 0.0}
    plain = run()
    assert invariance(D, run([derate | {"at": "D-1 12:10"}]).records, plain.records) == []
    diffs = invariance(D, run([derate | {"at": "D-1 11:10"}]).records, plain.records)
    assert diffs and len(pre_gate(plain.records)) == 4
