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


def test_p1_unlock_to_temp_reroll_guide_regression():
    """Regression test for P1 audit fix: PERM_UNLOCK/LOCK -> TEMP_REROLL must inherit temp mask in guide."""
    cost = CostConfig(keys_per_stone=60.0, allow_temp_lock=True)

    # 1. Unified solver: required=('ELEM', 'ATK'), both >= T12
    u_tgt = UnifiedTarget(
        mode="count",
        required=("ELEM", "ATK"),
        desired=("ELEM", "ATK"),
        target_count=2,
        target_tiers={"ELEM": 12, "ATK": 12},
    )
    u_sol = UnifiedMDPSolver(u_tgt, cost)
    # Check normalization of all precomputed distributions
    assert abs(sum(p for _, p in u_sol.overload_dist) - 1.0) < 1e-12
    for sig, dist in u_sol.eff_dists.items():
        assert abs(sum(p for _, p in dist) - 1.0) < 1e-12, f"Unnormalized eff_dist {sig}"

    checked_unified = 0
    for st_idx, (cfg_idx, pm) in enumerate(u_sol.states):
        act = u_sol.policy[st_idx]
        if act[0] == "PERM_UNLOCK":
            nxt_pm = pm & ~act[1]
            nxt_st = u_sol.state_to_idx[(cfg_idx, nxt_pm)]
            nxt_act = u_sol.policy[nxt_st]
            if nxt_act[0] in ("EFF_TEMP_REROLL", "VAL_TEMP_REROLL"):
                cfg = u_sol.configs[cfg_idx]
                # Synthesize concrete slots/tiers matching cfg
                slots = [None, None, None]
                tiers = [0, 0, 0]
                used_codes = set()
                for i, sym in enumerate(cfg):
                    if sym == 0:
                        continue
                    cid, is_h = u_sol.sym_info[sym]
                    cls = u_sol.cls_by_id[cid]
                    code = next(c for c in cls.codes if c not in used_codes)
                    used_codes.add(code)
                    slots[i] = code
                    tiers[i] = cls.target_tier if is_h else max(1, cls.target_tier - 1)

                guide = u_sol._build_keep_apply_guide(st_idx, act, slots, tiers)
                assert guide is not None
                eff_tm = nxt_act[1]
                if nxt_act[0] == "EFF_TEMP_REROLL":
                    expected_dist = u_sol._compute_eff_dist(
                        u_sol._locked_sig(cfg, nxt_pm | eff_tm),
                        is_initial_overload=False,
                        cur_slots=slots,
                        cur_tiers=tiers,
                    )
                else:
                    expected_dist = u_sol._reset_values_dist(cfg, nxt_pm | eff_tm, cur_tiers=tiers)
                v_ref = u_sol.V[nxt_st]
                expected_apply = round(
                    sum(p for nc, p in expected_dist if u_sol.V[u_sol.state_to_idx[(nc, nxt_pm)]] < v_ref - 1e-10) * 100,
                    2,
                )
                assert abs(guide["apply_total_prob"] - expected_apply) < 1e-9, (
                    f"Unified guide mismatch at state {st_idx}: got {guide['apply_total_prob']}, expected {expected_apply}"
                )
                checked_unified += 1
    assert checked_unified > 0, "Expected at least one PERM_UNLOCK -> TEMP_REROLL state in UnifiedMDPSolver"

    # 2. Pure effects solver: default 2-target scenario
    e_tgt = EffectTarget(mode="count", required=("ELEM", "ATK"), desired=("ELEM", "ATK"), target_count=2)
    e_sol = EffectsMDPSolver(e_tgt, cost)
    for sig, dist in e_sol.roll_dists.items():
        assert abs(sum(p for _, p in dist) - 1.0) < 1e-12, f"Unnormalized roll_dist {sig}"

    checked_effects = 0
    for st_idx, (cfg_idx, pm) in enumerate(e_sol.states):
        act = e_sol.policy[st_idx]
        if act[0] in ("PERM_LOCK", "PERM_UNLOCK"):
            nxt_pm = (pm | act[1]) if act[0] == "PERM_LOCK" else (pm & ~act[1])
            nxt_st = e_sol.state_to_idx[(cfg_idx, nxt_pm)]
            nxt_act = e_sol.policy[nxt_st]
            if nxt_act[0] == "TEMP_REROLL":
                cfg = e_sol.configs[cfg_idx]
                guide = e_sol._build_keep_apply_guide(st_idx, act)
                assert guide is not None
                sig = e_sol._locked_sig(cfg, nxt_pm | nxt_act[1])
                v_ref = e_sol.V[nxt_st]
                expected_apply = round(
                    sum(p for nc, p in e_sol.roll_dists[sig] if e_sol.V[e_sol.state_to_idx[(nc, nxt_pm)]] < v_ref - 1e-10) * 100,
                    2,
                )
                assert abs(guide["apply_total_prob"] - expected_apply) < 1e-9, (
                    f"Effects guide mismatch at state {st_idx}: got {guide['apply_total_prob']}, expected {expected_apply}"
                )
                checked_effects += 1
    assert checked_effects > 0, "Expected at least one PERM_LOCK/UNLOCK -> TEMP_REROLL state in EffectsMDPSolver"
    print(f"[PASS] P1 guide regression passed (unified={checked_unified} states, effects={checked_effects} states)")


def test_multi_slot_reset_values_joint_probabilities():
    """Verify 2-slot and 3-slot simultaneous Reset Values probabilities equal exact Rule 2 products."""
    tgt = UnifiedTarget(
        mode="count",
        required=("ELEM", "ATK", "CRIT_DMG"),
        desired=("ELEM", "ATK", "CRIT_DMG"),
        target_count=3,
        target_tiers={"ELEM": 15, "ATK": 12, "CRIT_DMG": 10},
    )
    sol = UnifiedMDPSolver(tgt, CostConfig())

    # 3 unlocked slots at concrete tiers (T5, T8, T12)
    slots = ["ELEM", "ATK", "CRIT_DMG"]
    tiers = [5, 8, 12]
    st_idx = sol.encode_gear(slots, tiers, [False, False, False])
    cfg_idx, _ = sol.states[st_idx]
    cfg = sol.configs[cfg_idx]

    dist3 = sol._reset_values_dist(cfg, total_lock_mask=0, cur_tiers=tiers)
    assert abs(sum(p for _, p in dist3) - 1.0) < 1e-12
    assert len(dist3) == 8

    p0 = tier_hit_prob_excluding(15, 5)   # 0.01 / 0.88
    p1 = tier_hit_prob_excluding(12, 8)   # 0.04 / 0.93
    p2 = tier_hit_prob_excluding(10, 12)  # 0.11 / 0.99
    dist3_map = {sol.configs[nc]: p for nc, p in dist3}

    c0 = sol.code_to_cls["ELEM"]
    c1 = sol.code_to_cls["ATK"]
    c2 = sol.code_to_cls["CRIT_DMG"]
    for b0, s0, q0 in ((1, c0.sym_high, p0), (0, c0.sym_low, 1.0 - p0)):
        for b1, s1, q1 in ((1, c1.sym_high, p1), (0, c1.sym_low, 1.0 - p1)):
            for b2, s2, q2 in ((1, c2.sym_high, p2), (0, c2.sym_low, 1.0 - p2)):
                assert abs(dist3_map[(s0, s1, s2)] - q0 * q1 * q2) < 1e-12

    # 2 unlocked slots (slot 3 locked)
    dist2 = sol._reset_values_dist(cfg, total_lock_mask=4, cur_tiers=tiers)
    assert abs(sum(p for _, p in dist2) - 1.0) < 1e-12
    assert len(dist2) == 4
    dist2_map = {sol.configs[nc]: p for nc, p in dist2}
    for s0, q0 in ((c0.sym_high, p0), (c0.sym_low, 1.0 - p0)):
        for s1, q1 in ((c1.sym_high, p1), (c1.sym_low, 1.0 - p1)):
            assert abs(dist2_map[(s0, s1, cfg[2])] - q0 * q1) < 1e-12

    print("[PASS] Multi-slot Reset Values (2-slot & 3-slot) exact Rule 2 joint probabilities verified!")


if __name__ == "__main__":
    test_official_ingame_probabilities()
    test_unified_matches_pure_effects_when_tier_1()
    test_rule2_reset_values_exact_closed_form()
    test_keep_apply_no_raw_html_and_api()
    test_p1_unlock_to_temp_reroll_guide_regression()
    test_multi_slot_reset_values_joint_probabilities()
    print("\nALL RULE 1+2, P1 REGRESSION & OFFICIAL PROBABILITY TESTS PASSED!")
