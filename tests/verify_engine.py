"""Verification suite for the updated official table, Unified Joint MDP, and Quad Planner."""

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine.constants import AFFIXES, TIER_PROBS, CostConfig, affix_value, tier_hit_prob
from engine.solver_effects import EffectTarget, EffectsMDPSolver
from engine.solver_unified import UnifiedTarget, UnifiedMDPSolver, solve_unified_comparison
from app import OptimizerAPI


def test_official_table_exactness():
    # Exact tier probability distribution: 60% / 35% / 5%
    assert abs(sum(TIER_PROBS[:5]) - 0.60) < 1e-12
    assert abs(sum(TIER_PROBS[5:10]) - 0.35) < 1e-12
    assert abs(sum(TIER_PROBS[10:]) - 0.05) < 1e-12
    assert abs(tier_hit_prob(6) - 0.40) < 1e-12
    assert abs(tier_hit_prob(11) - 0.05) < 1e-12
    assert abs(tier_hit_prob(15) - 0.01) < 1e-12

    # Exact appearance weights from user's official table
    assert sum(a["weight"] for a in AFFIXES.values()) == 100
    assert AFFIXES["CRIT_RATE"]["weight"] == 10
    assert AFFIXES["DEF"]["weight"] == 10
    assert AFFIXES["ATK"]["weight"] == 10
    assert AFFIXES["ELEM"]["weight"] == 10
    assert AFFIXES["CSPD"]["weight"] == 12
    assert AFFIXES["HIT"]["weight"] == 12
    assert AFFIXES["CHG_DMG"]["weight"] == 12
    assert AFFIXES["CRIT_DMG"]["weight"] == 12
    assert AFFIXES["AMMO"]["weight"] == 12

    # Spot-check exact updated tier percentages
    assert affix_value("ELEM", 11) == 23.56
    assert affix_value("ATK", 7) == 9.00
    assert affix_value("CSPD", 7) == 3.75
    assert affix_value("CRIT_RATE", 7) == 4.35
    assert affix_value("CRIT_RATE", 12) == 6.05
    assert affix_value("CRIT_DMG", 15) == 20.39
    assert affix_value("AMMO", 8) == 56.60
    assert affix_value("AMMO", 11) == 68.93
    print("[PASS] Official weights (CRIT_RATE=10%, CRIT_DMG=12%) & 1-15 tier table verified!")


def test_unified_matches_pure_effects_when_tier_1():
    """When all target tiers are 1, UnifiedMDPSolver must match EffectsMDPSolver identically."""
    cost = CostConfig(keys_per_stone=60.0, allow_temp_lock=True)
    e_tgt = EffectTarget(mode="count", required=("ELEM",), desired=("ELEM", "ATK", "AMMO"), target_count=3)
    u_tgt = UnifiedTarget(
        mode="count", required=("ELEM",), desired=("ELEM", "ATK", "AMMO"), target_count=3, target_tiers={}
    )
    e_sol = EffectsMDPSolver(e_tgt, cost)
    u_sol = UnifiedMDPSolver(u_tgt, cost)

    slots = ["DEF", "HIT", "ELEM"]
    ve = e_sol.V[e_sol.encode_gear(slots, [False, False, False])]
    vu = u_sol.V[u_sol.encode_gear(slots, [5, 5, 11], [False, False, False])]
    assert abs(ve - vu) < 1e-5, f"Mismatch: Effects={ve}, Unified={vu}"
    print(f"[PASS] Unified(T1) == Effects exact match: {vu:.4f} eq stones")


def test_unified_reset_values_exact_closed_form():
    """Check closed-form math when affix types are already complete and only tiers need upgrades."""
    tgt = UnifiedTarget(
        mode="count",
        required=("ELEM", "ATK"),
        desired=("ELEM", "ATK"),
        target_count=2,
        target_tiers={"ELEM": 11, "ATK": 10},
    )
    # Case A1: HARDER line ELEM T12 (p=0.05) is MET, EASIER line ATK T4 (p=0.12, ~8.3 rolls > 6 breakeven) is UNMET
    # Optimal: PERM_LOCK ELEM (2) + VAL_REROLL (2 / 0.12 = 16.67) => exact 18.67 stones!
    res_a1 = solve_unified_comparison(
        ["ELEM", "ATK", None], [12, 4, 0], [False, False, False],
        tgt, CostConfig(keys_per_stone=60.0, allow_temp_lock=True),
    )
    assert res_a1["best_action"]["type"] == "PERM_LOCK", res_a1["best_action"]
    assert abs(res_a1["expected"]["eq_stones"] - (2.0 + 2.0 / 0.12)) < 0.05, res_a1["expected"]
    print(f"[PASS] Closed-form Case A1 (lock rarer T11 ELEM -> PERM_LOCK): {res_a1['expected']['eq_stones']} eq (exact 18.67)")

    # Case A2: EASIER line ATK T12 (p=0.12) is MET, HARDER line ELEM T4 (p=0.05) is UNMET
    # Brilliant MDP insight: do NOT lock ATK (42.0 stones)! Naked Reset Values (1 stone/roll) until ELEM hits T11+,
    # then lock ELEM to roll ATK => (1 + 0.044 * 18.6667) / 0.05 = 36.43 stones (saves 5.57 stones)!
    res_a2 = solve_unified_comparison(
        ["ELEM", "ATK", None], [4, 12, 0], [False, False, False],
        tgt, CostConfig(keys_per_stone=60.0, allow_temp_lock=True),
    )
    assert res_a2["best_action"]["type"] == "VAL_REROLL", res_a2["best_action"]
    assert abs(res_a2["expected"]["eq_stones"] - 36.43) < 0.1, res_a2["expected"]
    print(f"[PASS] Closed-form Case A2 (don't lock easier line -> naked VAL_REROLL): {res_a2['expected']['eq_stones']} eq (exact 36.43 vs 42.0 locking ATK!)")

    # Case B: ELEM T12 (need >=11, met!) + ATK T4 (need >=6, p=0.40 => 2.5 rolls < 6.0 breakeven!)
    # Temp lock ELEM: (2 + 20/60) / 0.40 = 5.833 eq stones < Perm lock (2 + 2/0.40 = 7.0)
    tgt_b = UnifiedTarget(
        mode="count",
        required=("ELEM", "ATK"),
        desired=("ELEM", "ATK"),
        target_count=2,
        target_tiers={"ELEM": 11, "ATK": 6},
    )
    res_b = solve_unified_comparison(
        ["ELEM", "ATK", None], [12, 4, 0], [False, False, False],
        tgt_b, CostConfig(keys_per_stone=60.0, allow_temp_lock=True),
    )
    assert res_b["best_action"]["type"] == "VAL_TEMP_REROLL", res_b["best_action"]
    assert abs(res_b["expected"]["eq_stones"] - 5.83) < 0.05, res_b["expected"]
    print(f"[PASS] Closed-form Case B (short roll count -> VAL_TEMP_REROLL): {res_b['expected']['eq_stones']} eq (exact 5.83)")


def test_unified_joint_eff_and_val_speed():
    """Stress-test joint 3-desired with 3 different target tiers."""
    tgt = UnifiedTarget(
        mode="count",
        required=("ELEM",),
        desired=("ELEM", "ATK", "AMMO"),
        target_count=2,
        target_tiers={"ELEM": 11, "ATK": 10, "AMMO": 8},
    )
    t0 = time.perf_counter()
    res = solve_unified_comparison(
        ["ATK", "DEF", "ELEM"], [6, 5, 11], [False, False, False],
        tgt, CostConfig(keys_per_stone=60.0, allow_temp_lock=True),
    )
    dt = (time.perf_counter() - t0) * 1000
    assert res["feasible"]
    print(f"[PASS] Joint Effects+Values MDP ({dt:.1f}ms): {res['best_action']['title']} | eq={res['expected']['eq_stones']}")


def test_api_endpoints():
    api = OptimizerAPI()
    boot = api.get_bootstrap()
    assert len(boot["affixes"]) == 9

    u_res = api.solve_unified({
        "slots": ["ATK", "DEF", "ELEM"],
        "tiers": [6, 5, 11],
        "locks": [False, False, False],
        "target": {
            "mode": "count",
            "required": ["ELEM"],
            "desired": ["ELEM", "ATK", "AMMO"],
            "target_count": 2,
            "target_tiers": {"ELEM": 11, "ATK": 10, "AMMO": 1},
        },
        "cost": boot["default_cost"],
    })
    assert u_res["feasible"]

    q_res = api.solve_quad({
        "pieces": [
            {"slots": ["ELEM", "AMMO", None], "locks": [False, False, False]},
            {"slots": ["ATK", "DEF", None], "locks": [False, False, False]},
            {"slots": ["HIT", None, None], "locks": [False, False, False]},
            {"slots": ["ELEM", "ATK", None], "locks": [False, False, False]},
        ],
        "global_needs": {"ELEM": 4, "ATK": 4, "AMMO": 2},
        "desired_pool": ["ELEM", "ATK", "AMMO"],
        "min_total_lines": 10,
        "cost": boot["default_cost"],
    })
    assert q_res["feasible"]
    print(f"[PASS] API endpoints ok: Unified eq={u_res['expected']['eq_stones']}, Quad total={q_res['totals']['eq_stones']}")

    # Verify upgraded keep_apply merges junk into "其他" and sums to full apply_total_prob
    ka_res = api.solve_unified({
        "slots": ["ATK", "AMMO", "ELEM"],
        "tiers": [6, 5, 11],
        "locks": [False, False, True],
        "target": {
            "mode": "count",
            "required": [],
            "desired": ["ELEM", "ATK", "CRIT_DMG"],
            "target_count": 3,
            "target_tiers": {"ELEM": 11, "ATK": 12, "CRIT_DMG": 12},
        },
        "cost": boot["default_cost"],
    })
    ka = ka_res["keep_apply"]
    sum_p = sum(x["prob"] for x in ka["top_apply"])
    assert abs(sum_p - ka["apply_total_prob"]) < 0.2, f"sum_p={sum_p} vs total={ka['apply_total_prob']}"
    # Top non-goal item must be the high-probability practical outcome (~5.54%), not 0.03%!
    non_goals = [x for x in ka["top_apply"] if not x["is_goal"]]
    assert non_goals[0]["prob"] > 5.0, non_goals[0]
    print(f"[PASS] Keep-or-Apply grouping: total={ka['apply_total_prob']}%, sum_rows={sum_p:.2f}%, top_practical={non_goals[0]['prob']}%")


if __name__ == "__main__":
    test_official_table_exactness()
    test_unified_matches_pure_effects_when_tier_1()
    test_unified_reset_values_exact_closed_form()
    test_unified_joint_eff_and_val_speed()
    test_api_endpoints()
    print("\nALL UNIFIED VERIFICATION TESTS PASSED!")
