"""Experiment 3: the capacity-quote brain's menu, brief (no dates, no realised marginal of D) and reply parsing."""

import datetime as dt
import json

import numpy as np

from copilot.brain import bidding as bd


def row(js_level: int = 3) -> dict:
    q = np.log(np.linspace(0.8, 2.0, len(bd.TAUS)))
    r = {"ref": 10.0}
    r |= {f"q{j:02d}": float(q[j]) for j in range(len(bd.TAUS))}
    return r


def test_shift_zero_is_bess_quote_and_shifts_are_clipped_levels():
    r = row()
    m = bd.menu_quotes(r)
    q = np.array([r[f"q{j:02d}"] for j in range(len(bd.TAUS))])
    b = 10.0 * np.exp(q + bd.OFFSET)
    js = int(np.argmax(b * (1 - bd.TAUS)))
    assert m[0] == b[js]
    assert m[-4] == b[max(js - 4, 0)] and m[4] == b[min(js + 4, len(b) - 1)]
    assert m[-4] <= m[-2] <= m[0] <= m[2] <= m[4]


def situation() -> bd.BidSituation:
    s = bd.BidSituation(
        day=dt.date(2026, 5, 12),
        weekday="Tuesday",
        holiday=None,
        da_1={"mean": 80.0, "min": -5.0, "max": 150.0, "neg_hours": 2},
        solar=(200.0, 150.0),
        wind=(6.0, 7.0),
    )
    for p in bd.PRODUCTS:
        s.products.append(bd.Product(p, {k: 10.0 + k for k in bd.SHIFTS}, [12.0] * 7, 11.0, 5.0, 10.0, True))
    return s


def test_the_brief_has_every_product_and_no_date():
    b = bd.render(situation())
    assert all(p in b for p in bd.PRODUCTS)
    assert "2026" not in b and "05-12" not in b and "12.05" not in b
    assert "Tuesday" in b


def test_the_inputs_never_read_the_realised_marginal_of_the_bids_file():
    import inspect

    src = inspect.getsource(bd.BidInputs.__init__)
    assert '"m"' not in src and "columns=cols" in src


def test_reply_parsing_falls_back_to_bess_quote_per_product():
    good = {"assessment": "ok", "shifts": {p: 2 for p in bd.PRODUCTS}}
    sh, a, bad = bd.parse(json.dumps(good))
    assert a == "ok" and bad == [] and set(sh.values()) == {2}
    broken = {"assessment": "x", "shifts": {bd.PRODUCTS[0]: 3, bd.PRODUCTS[1]: True}}
    sh, _, bad = bd.parse(json.dumps(broken))
    assert sh[bd.PRODUCTS[0]] == 0 and sh[bd.PRODUCTS[1]] == 0 and len(bad) == len(bd.PRODUCTS)


def test_the_schema_allows_only_the_menu():
    props = bd.SCHEMA["properties"]["shifts"]["properties"]
    assert set(props) == set(bd.PRODUCTS)
    assert all(v["enum"] == list(bd.SHIFTS) for v in props.values())


def test_static_policy_and_the_loop_feed_back_own_quotes():
    class FakeInputs:
        def available(self, d):
            return True

        def situation(self, d, own):
            s = situation()
            s.day = d
            for p in s.products:
                p.own_quote_1 = None if own is None else own[p.name]
            self.last_own = own
            return s

    inp = FakeInputs()
    df = bd.run(bd.Static(2), inp, dt.date(2026, 5, 1), dt.date(2026, 5, 2))
    assert df.height == 24 and set(df["shift"]) == {2}
    assert inp.last_own == {p: 12.0 for p in bd.PRODUCTS}  # quotes of the previous day


def test_tool_brief_shows_estimates_and_pick_and_the_pick_is_the_fallback():
    s = situation()
    for p in s.products:
        p.tool = {-4: 1.0, -2: 0.95, 0: 0.9, 2: 0.8, 4: 0.3}  # quotes 6, 8, 10, 12, 14: pay 6, 7.6, 9, 9.6, 4.2
    assert {bd.tool_pick(p) for p in s.products} == {2}
    b = bd.render(s)
    assert b.count("tool: P(accepted)") == len(bd.PRODUCTS) and "pick +2" in b and "+2: 38.4" in b
    assert "2026" not in b
    default = {p: bd.tool_pick(q) for p, q in zip(bd.PRODUCTS, s.products, strict=True)}
    sh, _, bad = bd.parse(json.dumps({"assessment": "x", "shifts": {bd.PRODUCTS[0]: -2}}), default)
    assert sh[bd.PRODUCTS[0]] == -2 and sh[bd.PRODUCTS[1]] == 2 and len(bad) == len(bd.PRODUCTS) - 1


def test_tool_prompt_extends_the_model_prompt():
    assert bd.SYSTEM_TOOL.startswith(bd.SYSTEM.split("Think briefly:")[0])
    assert "Start from the tool's pick" in bd.SYSTEM_TOOL and bd.PROMPT_VERSION_TOOL != bd.PROMPT_VERSION
