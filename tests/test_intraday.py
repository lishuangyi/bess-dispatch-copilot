"""Experiment 2: intraday trades on a frozen plan, the rule floor and their first-order settlement."""

import numpy as np
import pytest

from copilot.brain import intraday as ix

B = ix.Battery(p_max=1.0, e_max=2.0, eta_c=0.95, eta_d=0.95, max_cycles=2.0)
N = 96


def day(p=None, e0=1.0, cpos=0.0, cneg=0.0, fcr=0.0, da=None, idx=None) -> ix.Day:
    p = np.zeros(N) if p is None else np.asarray(p, float)
    e = e0 + np.r_[0.0, np.cumsum(ix.stored_rate(p, B) * 0.25)]
    da = np.full(N, 50.0) if da is None else np.asarray(da, float)
    return ix.Day(
        p=p,
        e=e,
        fcr_mw=np.full(N, fcr),
        band_h=0.25,
        cpos=np.full(N, cpos),
        cneg=np.full(N, cneg),
        block=np.arange(N) // 16,
        da=da,
        idx=da.copy() if idx is None else np.asarray(idx, float),
    )


def test_the_menu_holds_first_and_g2_trades_only_from_noon():
    m1, m2 = ix.menu("G1"), ix.menu("G2")
    assert m1[0] is None and m2[0] is None
    assert len(m1) == 1 + 6 * 5 * len(ix.SIZES)
    assert len(m2) == 1 + 3 * 2 * len(ix.SIZES)
    assert all(t.buy in ix.G2_BLOCKS and t.sell in ix.G2_BLOCKS for t in m2[1:])


def test_a_trade_ends_the_day_at_the_planned_stored_energy():
    d = day(p=np.r_[np.full(48, 0.3), np.full(48, -0.3)])  # plan discharges, then charges
    t = ix.Trade("G1", buy=1, sell=4, size=0.5)
    p1, e1 = ix.apply(d, ix.leg_rates(d, [t]), B)
    assert e1[-1] == pytest.approx(d.e[-1])
    assert e1[32] == pytest.approx(d.e[32] + 0.5)  # after the buy block
    # the buy nets against the planned discharge: grid energy saved is 0.5 MWh stored x eta_dis, not / eta_ch
    assert np.sum(p1[16:32] - d.p[16:32]) * 0.25 == pytest.approx(-0.5 * 0.95)
    # the sell nets against the planned charge: grid purchase saved is 0.5 / eta_ch
    assert np.sum(p1[64:80] - d.p[64:80]) * 0.25 == pytest.approx(0.5 / 0.95)


def test_cash_buys_cheap_and_sells_dear_less_the_cost():
    px = np.r_[np.full(16, 20.0), np.full(48, 50.0), np.full(16, 150.0), np.full(16, 50.0)]
    d = day(da=px)
    t = ix.Trade("G1", buy=0, sell=4, size=1.0)
    expected = (1.0 * 0.95) * 150.0 - (1.0 / 0.95) * 20.0 - ix.COST * (1.0 * 0.95 + 1.0 / 0.95)
    assert ix.cash(d, [t], B) == pytest.approx(expected)
    v, (t1, t2) = ix.best(d, B, gates=("G1",))
    assert t1 == t and t2 is None and v == pytest.approx(expected)


def test_the_floor_keeps_the_afrr_reservation_and_the_power_headroom():
    d = day(e0=1.0, cpos=0.9)  # 0.9 MW positive aFRR needs 0.9 / 0.95 MWh stored
    assert ix.floor_check(d, [ix.Trade("G1", buy=3, sell=1, size=0.25)], B) == "F1"  # sells first: below the band
    assert ix.floor_check(d, [ix.Trade("G1", buy=1, sell=3, size=0.25)], B) is None
    d2 = day(e0=1.0, cneg=0.9)  # only 0.1 MW of charging headroom left
    assert ix.floor_check(d2, [ix.Trade("G1", buy=1, sell=3, size=1.0)], B) in ("F1", "F2")


def test_a_plan_already_outside_the_band_may_not_go_further_out():
    d = day(e0=0.2, cpos=0.9)  # already below the aFRR reservation all day
    assert ix.floor_check(d, [ix.Trade("G1", buy=1, sell=3, size=0.25)], B) is None  # moves towards the band
    assert ix.floor_check(d, [ix.Trade("G1", buy=3, sell=1, size=0.25)], B) == "F1"


def test_price_sanity_no_buying_above_the_cap_no_selling_below_the_floor():
    px = np.full(N, 50.0)
    px[20] = 600.0  # block 1
    px[70] = -5.0  # block 4
    d = day(da=px)
    assert ix.floor_check(d, [ix.Trade("G1", buy=1, sell=3, size=0.25)], B) == "F4"
    assert ix.floor_check(d, [ix.Trade("G1", buy=0, sell=4, size=0.25)], B) == "F4"
    assert ix.floor_check(d, [ix.Trade("G1", buy=4, sell=1, size=0.25)], B) is None


def test_the_cycle_cap_counts_the_stored_charge_of_the_day():
    assert ix.floor_check(day(), [ix.Trade("G1", buy=0, sell=1, size=0.5)], B) is None
    # charge 4 h / discharge 4 h at 0.4 MW, three times: 4.56 MWh stored charge, above 2 cycles x 2 MWh
    heavy = day(p=np.tile(np.r_[np.full(16, -0.4), np.full(16, 0.4)], 3), e0=0.4)
    assert ix.floor_check(heavy, [ix.Trade("G1", buy=4, sell=5, size=0.25)], B) == "F3"  # adds charge
