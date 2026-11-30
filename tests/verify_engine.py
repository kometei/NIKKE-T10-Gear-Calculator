"""Verification suite for official in-game probabilities, Rule 1+2 non-repeat MDP, and Quad Planner."""

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine.constants import AFFIXES, TIER_PROBS, CostConfig, affix_value, tier_hit_prob, tier_hit_prob_excluding
from engine.solver_effects import EffectTarget, EffectsMDPSolver
from engine.solver_unified import UnifiedTarget, UnifiedMDPSolver, solve_unified_comparison
from app import OptimizerAPI


def test_official_ingame_probabilities():
    assert abs(sum(TIER_PROBS[:5]) - 0.60) < 1e-12
    assert abs(sum(TIER_PROBS[5:10]) - 0.35) < 1e-12
    assert abs(sum(TIER_PROBS[10:]) - 0.05) < 1e-12
    assert abs(tier_hit_prob(6) - 0.40) < 1e-12
    assert abs(tier_hit_prob(11) - 0.05) < 1e-12
    assert abs(tier_hit_prob(15) - 0.01) < 1e-12

    # In-game official probability notice: CRIT_RATE=12%, CRIT_DMG=10% (max 20.36%)
    assert sum(a["weight"] for a in AFFIXES.values()) == 100
    assert AFFIXES["ELEM"]["weight"] == 10
    assert AFFIXES["ATK"]["weight"] == 10
    assert AFFIXES["CRIT_DMG"]["weight"] == 10
    assert AFFIXES["DEF"]["weight"] == 10
    assert AFFIXES["HIT"]["weight"] == 12
    assert AFFIXES["AMMO"]["weight"] == 12
    assert AFFIXES["CHG_DMG"]["weight"] == 12
    assert AFFIXES["CSPD"]["weight"] == 12
    assert AFFIXES["CRIT_RATE"]["weight"] == 12
    assert affix_value("CRIT_DMG", 15) == 20.36

    # Rule 2 exact non-repeat conditional probabilities
    assert abs(tier_hit_prob_excluding(15, 5) - (0.01 / 0.88)) < 1e-12
    assert abs(tier_hit_prob_excluding(15, 8) - (0.01 / 0.93)) < 1e-12
    assert abs(tier_hit_prob_excluding(15, 15) - 0.0) < 1e-12
    assert abs(tier_hit_prob_excluding(12, 12) - (0.03 / 0.99)) < 1e-12
    print("[PASS] Official in-game weights (CRIT_RATE=12%, CRIT_DMG=10%, max=20.36%) & Rule 2 formulas verified!")


def test_unified_matches_pure_effects_when_tier_1():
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


def test_rule2_reset_values_exact_closed_form():
    """Verify Rule 2 non-repeat exact closed-form expectations on Reset Values."""
    tgt = UnifiedTarget(
        mode="count",
        required=("ELEM", "ATK"),
        desired=("ELEM", "ATK"),
        target_count=2,
        target_tiers={"ELEM": 11, "ATK": 10},
    )
    # Case A1: ELEM T12 (met, harder), ATK T4 (pi=0.12 -> p_hit_excl = 0.12 / 0.88 = 13.636%)
    # Perm lock ELEM (2) + 2 / (0.12 / 0.88) = 2 + 14.6667 = 16.67 stones!
    res_a1 = solve_unified_comparison(
        ["ELEM", "ATK", None], [12, 4, 0], [False, False, False],
        tgt, CostConfig(keys_per_stone=60.0, allow_temp_lock=True),
    )
    exact_a1 = 2.0 + 2.0 / (0.12 / 0.88)
    assert res_a1["best_action"]["type"] == "PERM_LOCK", res_a1["best_action"]
    assert abs(res_a1["expected"]["eq_stones"] - exact_a1) < 0.05, res_a1["expected"]
    print(f"[PASS] Rule 2 Case A1 (ELEM T12 + ATK T4 -> PERM_LOCK): {res_a1['expected']['eq_stones']} eq (exact {exact_a1:.2f})")

    # Case B: ELEM T12 (met), ATK T4 (need >=T6, p_excl = 0.40 / 0.88 = 45.45% -> 2.2 rolls < 6.0 breakeven!)
    # Temp lock ELEM: (2 + 20/60) / (0.40 / 0.88) = 5.133 eq stones!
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
    exact_b = (2.0 + 20.0 / 60.0) / (0.40 / 0.88)
    assert res_b["best_action"]["type"] == "VAL_TEMP_REROLL", res_b["best_action"]
    assert abs(res_b["expected"]["eq_stones"] - exact_b) < 0.05, res_b["expected"]
    print(f"[PASS] Rule 2 Case B (short roll -> VAL_TEMP_REROLL): {res_b['expected']['eq_stones']} eq (exact {exact_b:.2f})")

    # Case C: Single unlocked line chasing T15 from T5 (88.0 rolls) vs from T8 (93.0 rolls)
    tgt_c = UnifiedTarget(
        mode="count",
        required=("ELEM",),
        desired=("ELEM",),
        target_count=1,
        target_tiers={"ELEM": 15},
    )
    res_t5 = solve_unified_comparison(["ELEM", None, None], [5, 0, 0], [False, False, False], tgt_c, CostConfig())
    res_t8 = solve_unified_comparison(["ELEM", None, None], [8, 0, 0], [False, False, False], tgt_c, CostConfig())
    assert abs(res_t5["expected"]["eq_stones"] - 88.0) < 0.05, res_t5["expected"]
    assert abs(res_t8["expected"]["eq_stones"] - 93.0) < 0.05, res_t8["expected"]
    print(f"[PASS] Rule 2 Case C (T15 chase): from T5={res_t5['expected']['eq_stones']} (exact 88.0) < from T8={res_t8['expected']['eq_stones']} (exact 93.0)")


def test_keep_apply_no_raw_html_and_api():
    api = OptimizerAPI()
    boot = api.get_bootstrap()
    assert boot["affixes"]["CRIT_RATE"]["weight"] == 12
    assert boot["affixes"]["CRIT_DMG"]["weight"] == 10

    ka_res = api.solve_unified({
        "slots": ["ELEM", "ATK", "CRIT_DMG"],
        "tiers": [5, 6, 7],
        "locks": [False, False, False],
        "target": {
            "mode": "count",
            "required": [],
            "desired": ["ELEM", "ATK", "CRIT_DMG"],
            "target_count": 3,
            "target_tiers": {"ELEM": 15, "ATK": 15, "CRIT_DMG": 15},
        },
        "cost": boot["default_cost"],
    })
    ka = ka_res["keep_apply"]
    for item in ka["top_apply"]:
        for pill in item["pills"]:
            assert "<" not in pill["text"] and ">" not in pill["text"], f"Raw angle bracket in pill: {pill}"
    sum_p = sum(x["prob"] for x in ka["top_apply"])
    assert abs(sum_p - ka["apply_total_prob"]) < 0.15
    print(f"[PASS] Keep-or-Apply pills clean (no raw '<', total={ka['apply_total_prob']}%, sum={sum_p:.2f}%)")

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
    print(f"[PASS] Quad API ok: total={q_res['totals']['eq_stones']} eq stones")


if __name__ == "__main__":
    test_official_ingame_probabilities()
    test_unified_matches_pure_effects_when_tier_1()
    test_rule2_reset_values_exact_closed_form()
    test_keep_apply_no_raw_html_and_api()
    print("\nALL RULE 1+2 & OFFICIAL PROBABILITY TESTS PASSED!")
