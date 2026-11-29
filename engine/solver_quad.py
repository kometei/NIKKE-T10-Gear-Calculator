"""Exact 4-Piece Global Stone Allocation Optimizer (四件套全局石头最优分配).

Given the current 3-slot state of all 4 T10 gear pieces (Head, Chest, Gloves, Boots)
and character-wide target counts (e.g. 4 ELEM + 4 ATK + 2 AMMO + 1 CSPD), finds:
1. The globally minimum expected stone/key assignment of target subsets across all 4 pieces
2. Exact single-piece optimal action (including Permanent vs Temporary Lock) for every piece
3. Ranked priority order of WHICH piece to invest your next Custom Module into!
"""

from __future__ import annotations
from itertools import combinations
from typing import Dict, List, Optional, Sequence, Tuple
import math

from .constants import AFFIXES, GEAR_SLOTS, CostConfig
from .solver_effects import EffectTarget, EffectsMDPSolver


def _subset_key(req_tuple: Tuple[str, ...]) -> Tuple[Tuple[int, ...], int]:
    """Canonical symmetry signature for caching identical-structure MDP solves."""
    w10 = sum(1 for c in req_tuple if AFFIXES[c]["weight"] == 10)
    w12 = sum(1 for c in req_tuple if AFFIXES[c]["weight"] == 12)
    return ((w10, w12), len(req_tuple))


def solve_quad_allocation(
    pieces: Sequence[dict],
    global_needs: Dict[str, int],
    cost: CostConfig,
    forbidden: Sequence[str] = (),
    min_total_lines: int = 0,
    desired_pool: Optional[Sequence[str]] = None,
    available_keys: Optional[int] = None,
) -> dict:
    """Solve exact 4-piece global target assignment and next-stone priority."""
    # Filter positive global needs (each capped at 4 since there are 4 gear pieces)
    needs: Dict[str, int] = {
        code: min(4, max(0, int(cnt)))
        for code, cnt in global_needs.items()
        if code in AFFIXES and int(cnt) > 0
    }

    if not needs:
        return {
            "feasible": False,
            "error": "请至少设置 1 项全身词条目标数量（例如：优越代码 4 条、攻击力 3 条）。",
        }

    total_required_slots = sum(needs.values())
    if total_required_slots > 12:
        return {
            "feasible": False,
            "error": f"全身 4 件装备最多共 12 个词条位，但当前总需求为 {total_required_slots} 条，请调低目标。",
        }

    forb_set = set(forbidden)
    for code in needs:
        if code in forb_set:
            return {
                "feasible": False,
                "error": f"词条「{AFFIXES[code]['name']}」同时在目标与避雷列表中，请检查。",
            }

    need_codes = sorted(needs.keys(), key=lambda c: (-needs[c], c))
    need_vec = tuple(needs[c] for c in need_codes)
    m = len(need_codes)

    # Extra filler pool if min_total_lines > sum(needs)
    pool_codes = list(
        dict.fromkeys(
            list(need_codes) + [c for c in (desired_pool or []) if c in AFFIXES and c not in forb_set]
        )
    )

    # Enumerate all candidate target subsets S of need_codes with |S| <= 3
    subsets: List[Tuple[str, ...]] = [()]
    for r in range(1, min(3, m) + 1):
        for comb in combinations(need_codes, r):
            subsets.append(comb)

    # Solve exact single-piece MDP for every subset S (shared solver instance across all 4 pieces!)
    # Wait: if min_total_lines > total_required_slots, we also allow extra non-required desired lines
    # up to 3 lines on each piece! To keep it super clean & exact, track (subset_of_needs, extra_lines).
    extra_needed_total = max(0, min_total_lines - total_required_slots)
    has_extra_pool = len(pool_codes) > len(need_codes)

    # Candidate per-piece target spec: (req_subset, target_count)
    piece_targets: List[Tuple[Tuple[str, ...], int]] = []
    for sub in subsets:
        piece_targets.append((sub, len(sub)))
        if extra_needed_total > 0 and has_extra_pool and len(sub) < 3:
            for tc in range(len(sub) + 1, min(3, len(sub) + extra_needed_total) + 1):
                piece_targets.append((sub, tc))

    # Build/cache solvers for each distinct target spec
    solvers: Dict[Tuple[Tuple[str, ...], int], Optional[EffectsMDPSolver]] = {}
    for sub, tc in piece_targets:
        if len(sub) == 0 and tc == 0:
            solvers[(sub, tc)] = None  # Free (no requirement on this piece)
            continue
        tgt = EffectTarget(
            mode="count",
            required=sub,
            desired=tuple(pool_codes) if tc > len(sub) else sub,
            target_count=tc,
            forbidden=tuple(forb_set),
        )
        solvers[(sub, tc)] = EffectsMDPSolver(tgt, cost)

    # Compute cost matrix cost_mat[p_idx][(sub, tc)] = (eq_cost, stones, keys, rolls)
    cost_mat: List[Dict[Tuple[Tuple[str, ...], int], Tuple[float, float, float, float]]] = []
    for p_idx in range(4):
        p_data = pieces[p_idx]
        p_slots = p_data["slots"]
        p_locks = p_data["locks"]
        row = {}
        for spec, solver in solvers.items():
            if solver is None:
                row[spec] = (0.0, 0.0, 0.0, 0.0)
            else:
                st_idx = solver.encode_gear(p_slots, p_locks)
                v = solver.V[st_idx]
                row[spec] = (
                    v,
                    solver.exp_stones[st_idx],
                    solver.exp_keys[st_idx],
                    solver.exp_rolls[st_idx],
                )
        cost_mat.append(row)

    # Exact 4-Piece Combinatorial DP!
    # State after processing p pieces: (c_0, ..., c_{m-1}, total_lines_capped) -> top-K assignments
    TOP_K = 3
    init_key = (0,) * m + (0,)
    # dp[state_vec] = list of (total_eq, total_s, total_k, total_r, [spec_p0, ...])
    dp: Dict[Tuple[int, ...], List[tuple]] = {init_key: [(0.0, 0.0, 0.0, 0.0, [])]}

    code_to_pos = {c: i for i, c in enumerate(need_codes)}
    # Precompute increment vectors for each spec
    spec_incs: Dict[Tuple[Tuple[str, ...], int], Tuple[int, ...]] = {}
    for spec in piece_targets:
        sub, tc = spec
        inc = [0] * (m + 1)
        for c in sub:
            inc[code_to_pos[c]] = 1
        inc[m] = tc
        spec_incs[spec] = tuple(inc)

    max_cap = list(need_vec) + [max(total_required_slots, min_total_lines)]

    for p_idx in range(4):
        next_dp: Dict[Tuple[int, ...], List[tuple]] = {}
        rem_pieces = 3 - p_idx
        row = cost_mat[p_idx]

        for st_vec, entries in dp.items():
            for spec in piece_targets:
                eq, stn, kys, rls = row[spec]
                if math.isinf(eq):
                    continue
                inc = spec_incs[spec]
                nxt_vec_list = []
                pruned = False
                for i in range(m):
                    nv = min(max_cap[i], st_vec[i] + inc[i])
                    # Prune if remaining pieces cannot possibly meet need i
                    if nv + rem_pieces < max_cap[i]:
                        pruned = True
                        break
                    nxt_vec_list.append(nv)
                if pruned:
                    continue
                nv_tot = min(max_cap[m], st_vec[m] + inc[m])
                if nv_tot + rem_pieces * 3 < max_cap[m]:
                    continue
                nxt_vec_list.append(nv_tot)
                nxt_vec = tuple(nxt_vec_list)

                bucket = next_dp.setdefault(nxt_vec, [])
                for t_eq, t_s, t_k, t_r, path in entries:
                    bucket.append((t_eq + eq, t_s + stn, t_k + kys, t_r + rls, path + [spec]))

        # Keep only Top-K best distinct paths per state
        for k_vec, bucket in next_dp.items():
            bucket.sort(key=lambda x: x[0])
            next_dp[k_vec] = bucket[:TOP_K]
        dp = next_dp

    goal_vec = tuple(max_cap)
    solutions = dp.get(goal_vec, [])
    if not solutions:
        return {
            "feasible": False,
            "error": "无法在 4 件装备内分配满足当前全部约束的目标，请检查总词条数限制。",
        }

    best_eq, best_s, best_k, best_r, best_specs = solutions[0]

    # Detailed analysis for each of the 4 pieces under the globally optimal blueprint
    piece_results = []
    for p_idx in range(4):
        spec = best_specs[p_idx]
        sub, tc = spec
        p_data = pieces[p_idx]
        solver = solvers[spec]
        meta = GEAR_SLOTS[p_idx]

        if solver is None:
            analysis = {
                "feasible": True,
                "is_goal": True,
                "best_action": {
                    "type": "STOP",
                    "title": "本件无需额外洗练",
                    "subtitle": "全局最优分配已将其余词条交给其他部位完成。",
                    "badge": "无需投入",
                    "badge_style": "success",
                },
                "expected": {"eq_stones": 0.0, "stones": 0.0, "keys": 0.0, "rolls": 0.0},
                "lock_verdict": None,
            }
        else:
            analysis = solver.analyze_state(
                p_data["slots"], p_data["locks"], available_keys=available_keys
            )

        # Count how many of its assigned required affixes are already present on this piece
        cur_set = {s for s in p_data["slots"] if s}
        already_have = [c for c in sub if c in cur_set]
        missing = [c for c in sub if c not in cur_set]
        extra_slots_target = max(0, tc - len(sub))

        # Priority score: unfinished pieces ranked by lowest expected stones per missing milestone
        # (fast ROI first! E.g. pieces close to graduation or lacking core ELEM get top priority)
        exp_eq = analysis["expected"]["eq_stones"]
        is_done = analysis["is_goal"]
        missing_count = max(1, len(missing) + extra_slots_target)
        cost_per_gain = exp_eq / missing_count if not is_done else 1e9

        piece_results.append({
            "slot_id": meta["id"],
            "slot_name": meta["name"],
            "slot_en": meta["en"],
            "assigned_required": list(sub),
            "assigned_required_names": [AFFIXES[c]["short"] for c in sub],
            "assigned_target_count": tc,
            "extra_effective_count": extra_slots_target,
            "already_have": [AFFIXES[c]["short"] for c in already_have],
            "missing": [AFFIXES[c]["short"] for c in missing],
            "is_done": is_done,
            "expected": analysis["expected"],
            "best_action": analysis["best_action"],
            "lock_verdict": analysis.get("lock_verdict"),
            "cost_per_gain": round(cost_per_gain, 2) if not is_done else None,
        })

    # Determine recommended roll order ("下一颗石头砸哪件")
    unfinished = [p for p in piece_results if not p["is_done"]]
    unfinished.sort(key=lambda p: (p["cost_per_gain"], p["expected"]["eq_stones"]))
    for rank, p in enumerate(unfinished, start=1):
        p["priority_rank"] = rank
    for p in piece_results:
        if p["is_done"]:
            p["priority_rank"] = 0

    next_stone_rec = unfinished[0] if unfinished else None

    # Format alternative top blueprints
    alt_blueprints = []
    for idx, (aeq, as_, ak, ar, aspecs) in enumerate(solutions):
        alt_blueprints.append({
            "rank": idx + 1,
            "total_eq": round(aeq, 2),
            "total_stones": round(as_, 2),
            "total_keys": round(ak, 1),
            "total_rolls": round(ar, 1),
            "delta": round(aeq - best_eq, 2),
            "assignments": [
                {
                    "slot_name": GEAR_SLOTS[i]["name"],
                    "affixes": [AFFIXES[c]["short"] for c in aspecs[i][0]],
                    "extra": max(0, aspecs[i][1] - len(aspecs[i][0])),
                }
                for i in range(4)
            ],
        })

    # Current overall progress counts across the 4 pieces
    cur_counts = {c: 0 for c in need_codes}
    for p_data in pieces:
        pset = {s for s in p_data["slots"] if s}
        for c in need_codes:
            if c in pset:
                cur_counts[c] += 1

    progress_bars = [
        {
            "code": c,
            "name": AFFIXES[c]["short"],
            "current": cur_counts[c],
            "target": needs[c],
            "done": cur_counts[c] >= needs[c],
        }
        for c in need_codes
    ]

    return {
        "feasible": True,
        "all_done": len(unfinished) == 0,
        "totals": {
            "eq_stones": round(best_eq, 2),
            "stones": round(best_s, 2),
            "keys": round(best_k, 1),
            "rolls": round(best_r, 1),
        },
        "progress": progress_bars,
        "next_stone_target": next_stone_rec,
        "pieces": piece_results,
        "blueprints": alt_blueprints,
    }
