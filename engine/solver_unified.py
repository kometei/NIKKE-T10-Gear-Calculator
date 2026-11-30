"""Unified MDP Solver for NIKKE T10 Overload Gear (变更效果 + 重设数值 联合最优).

Solves the two-operation decision process in ONE joint MDP using LOW/HIGH tier compression:
- Actions at every state (slot_0, slot_1, slot_2, perm_lock_mask):
  1. STOP (when both affix types AND their target minimum tiers are satisfied)
  2. OVERLOAD (initial T9M -> T10, cost 1 stone, fixed Tier 11)
  3. PERM_LOCK / PERM_UNLOCK (blue stone permanent lock, upfront 2 / 3 stones, unlock free)
  4. CHANGE_EFFECTS (with 0 locks, perm locks, or Custom Lock temp locks):
     rerolls unlocked slots' existence (100%/50%/30%), affix types (exact weighted without
     replacement), AND random 1-15 tier (60%/35%/5% cumulative hit probability, with Rule 2
     non-repeat adjustment when an unlocked slot rolls the same affix at the same position).
  5. RESET_VALUES (with 0 locks, perm locks, or Custom Lock temp locks):
     keeps exact affix types intact and rerolls ONLY the 1-15 value tiers of unlocked slots
     with Rule 2 per-slot non-repeat renormalization.
- Modeling accuracy note:
  - The immediate step from the user's current gear uses exact concrete tiers (1-15).
  - Subsequent MDP states compress tiers into LOW (< target) / HIGH (>= target) with conditional
    expected Rule-2 transition probabilities (typical LOW-compression approximation error ~0.07%-0.11%
    when chasing high tiers, keeping joint solve time in milliseconds).
  - Pure-effect goals (all target tiers == 1) have zero tier-compression error.
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple
import bisect
import math

from .constants import (
    AFFIXES,
    AFFIX_ORDER,
    SLOT_PROBS,
    CostConfig,
    affix_value,
    expected_hit_prob_from_high,
    expected_hit_prob_from_low,
    tier_color,
    tier_hit_prob,
    tier_hit_prob_excluding,
)

EMPTY_SYM = 0  # Symbol 0 = empty slot


@dataclass(frozen=True)
class UnifiedAffixClass:
    cls_id: int          # 1..C
    label: str
    codes: Tuple[str, ...]
    multiplicity: int
    base_weight: int     # 10 or 12
    is_required: bool
    is_desired: bool
    is_forbidden: bool
    score_weight: float
    target_tier: int     # 1..15 (1 means any tier is automatically HIGH)
    p_hit: float         # P(tier >= target_tier) on fresh Change Effects roll
    p_val_from_low: float   # Conditional Reset Values hit prob from LOW (Rule 2 non-repeat)
    p_val_from_high: float  # Conditional Reset Values stay-HIGH prob from HIGH (Rule 2 non-repeat)
    overload_high: bool  # Whether initial T11 satisfies >= target_tier
    sym_high: int        # Symbol ID for (cls_id, HIGH)
    sym_low: int         # Symbol ID for (cls_id, LOW), or 0 if target_tier == 1


@dataclass
class UnifiedTarget:
    mode: str = "count"  # "count" or "score"
    required: Tuple[str, ...] = ()
    desired: Tuple[str, ...] = ("ELEM", "ATK", "AMMO")
    target_count: int = 2
    target_tiers: Dict[str, int] = field(default_factory=dict)  # code -> min tier (1..15)
    weights: Optional[Dict[str, float]] = None
    min_score: float = 2.0
    forbidden: Tuple[str, ...] = ()


def _build_unified_classes(
    target: UnifiedTarget,
) -> Tuple[List[UnifiedAffixClass], Dict[str, UnifiedAffixClass], Dict[int, Tuple[int, bool]]]:
    """Compress the 9 official affixes into exact equivalence classes with tier-threshold flags."""
    req_set = set(target.required)
    des_set = set(target.desired) | req_set
    forb_set = set(target.forbidden)
    weights_map = target.weights or {}
    tiers_map = target.target_tiers or {}

    groups: Dict[tuple, List[str]] = {}
    for code in AFFIX_ORDER:
        bw = AFFIXES[code]["weight"]
        is_req = code in req_set
        is_forb = code in forb_set
        if target.mode == "score":
            sw = round(float(weights_map.get(code, 0.0)), 4)
            is_des = (sw > 0) and not is_forb
        else:
            is_des = (code in des_set) and not is_forb
            sw = 1.0 if is_des else 0.0

        # Target tier only applies to desired/required affixes
        t_min = max(1, min(15, int(tiers_map.get(code, 1)))) if (is_des or is_req) else 1
        sig = (is_req, is_forb, is_des, sw, bw, t_min)
        groups.setdefault(sig, []).append(code)

    classes: List[UnifiedAffixClass] = []
    code_to_cls: Dict[str, UnifiedAffixClass] = {}
    # sym_info[sym_id] = (cls_id, is_high)
    sym_info: Dict[int, Tuple[int, bool]] = {}
    next_sym = 1

    for cls_id, (sig, codes) in enumerate(groups.items(), start=1):
        is_req, is_forb, is_des, sw, bw, t_min = sig
        short_names = "/".join(AFFIXES[c]["short"] for c in codes)
        tier_tag = f"≥T{t_min}" if t_min > 1 else ""
        if is_forb:
            label = f"避雷({short_names})"
        elif is_req:
            label = f"必选({short_names}{tier_tag})"
        elif is_des:
            label = f"有效({short_names}{tier_tag})"
        else:
            label = f"无效({bw}%)"

        sym_high = next_sym
        sym_info[sym_high] = (cls_id, True)
        next_sym += 1

        if t_min > 1:
            sym_low = next_sym
            sym_info[sym_low] = (cls_id, False)
            next_sym += 1
        else:
            sym_low = 0

        cls = UnifiedAffixClass(
            cls_id=cls_id,
            label=label,
            codes=tuple(codes),
            multiplicity=len(codes),
            base_weight=bw,
            is_required=is_req,
            is_desired=is_des,
            is_forbidden=is_forb,
            score_weight=sw,
            target_tier=t_min,
            p_hit=tier_hit_prob(t_min),
            p_val_from_low=expected_hit_prob_from_low(t_min),
            p_val_from_high=expected_hit_prob_from_high(t_min),
            overload_high=(11 >= t_min),
            sym_high=sym_high,
            sym_low=sym_low,
        )
        classes.append(cls)
        for c in codes:
            code_to_cls[c] = cls

    return classes, code_to_cls, sym_info


class UnifiedMDPSolver:
    """Exact joint MDP solver for NIKKE T10 Change Effects + Reset Values."""

    def __init__(self, target: UnifiedTarget, cost: CostConfig):
        self.target = target
        self.cost = cost
        self.classes, self.code_to_cls, self.sym_info = _build_unified_classes(target)
        self.cls_by_id: Dict[int, UnifiedAffixClass] = {c.cls_id: c for c in self.classes}
        self.req_classes = [c for c in self.classes if c.is_required]
        self.forb_cls_ids = {c.cls_id for c in self.classes if c.is_forbidden}
        self.has_tier_goals = any(c.target_tier > 1 for c in self.classes)

        # Enumerate all valid 3-slot configurations (s0, s1, s2) using sym IDs
        self.configs: List[Tuple[int, int, int]] = []
        self.config_to_idx: Dict[Tuple[int, int, int], int] = {}
        self._enumerate_configs()

        # Enumerate valid (cfg_idx, perm_mask) states
        self.states: List[Tuple[int, int]] = []
        self.state_to_idx: Dict[Tuple[int, int], int] = {}
        self.is_goal: List[bool] = []
        self._enumerate_states()

        # Precompute Change-Effects distributions keyed by locked_sig = (l0, l1, l2)
        # where li is sym_id (>0) if locked, or -1 if unlocked.
        self.eff_dists: Dict[Tuple[int, int, int], List[Tuple[int, float]]] = {}
        self.overload_dist: List[Tuple[int, float]] = []
        self._build_effect_distributions()

        # Solve MDP
        self.V: List[float] = []
        self.policy: List[Tuple[str, int]] = []
        self.exp_stones: List[float] = []
        self.exp_keys: List[float] = []
        self.exp_rolls: List[float] = []
        self._solve()

    def _enumerate_configs(self) -> None:
        # Config 0: un-overloaded T9M piece (all 3 empty)
        self.configs.append((EMPTY_SYM, EMPTY_SYM, EMPTY_SYM))
        self.config_to_idx[(EMPTY_SYM, EMPTY_SYM, EMPTY_SYM)] = 0

        all_syms = list(self.sym_info.keys())
        mult = {c.cls_id: c.multiplicity for c in self.classes}

        for s0 in all_syms:
            c0 = self.sym_info[s0][0]
            for s1 in [EMPTY_SYM] + all_syms:
                if s1 != EMPTY_SYM:
                    c1 = self.sym_info[s1][0]
                    if c1 == c0 and mult[c0] < 2:
                        continue
                else:
                    c1 = 0
                for s2 in [EMPTY_SYM] + all_syms:
                    if s2 != EMPTY_SYM:
                        c2 = self.sym_info[s2][0]
                        used = (1 if c0 == c2 else 0) + (1 if c1 == c2 else 0)
                        if used >= mult[c2]:
                            continue
                    cfg = (s0, s1, s2)
                    self.config_to_idx[cfg] = len(self.configs)
                    self.configs.append(cfg)

    def _check_goal(self, cfg: Tuple[int, int, int]) -> bool:
        if cfg == (EMPTY_SYM, EMPTY_SYM, EMPTY_SYM):
            return False

        # Check forbidden affixes (regardless of tier)
        for s in cfg:
            if s != EMPTY_SYM and self.sym_info[s][0] in self.forb_cls_ids:
                return False

        # Count HIGH-tier occurrences per class (required & desired must meet their target_tier!)
        high_counts: Dict[int, int] = {}
        for s in cfg:
            if s != EMPTY_SYM:
                cid, is_high = self.sym_info[s]
                if is_high:
                    high_counts[cid] = high_counts.get(cid, 0) + 1

        # All required classes must have all their members present at HIGH tier
        for rc in self.req_classes:
            if high_counts.get(rc.cls_id, 0) < rc.multiplicity:
                return False

        if self.target.mode == "score":
            total_score = sum(
                self.cls_by_id[self.sym_info[s][0]].score_weight
                for s in cfg
                if s != EMPTY_SYM and self.sym_info[s][1]
            )
            return total_score + 1e-9 >= self.target.min_score
        else:
            des_high_cnt = sum(
                1
                for s in cfg
                if s != EMPTY_SYM
                and self.sym_info[s][1]
                and self.cls_by_id[self.sym_info[s][0]].is_desired
            )
            return des_high_cnt >= self.target.target_count

    def _enumerate_states(self) -> None:
        for cfg_idx, cfg in enumerate(self.configs):
            goal = self._check_goal(cfg)
            if cfg == (EMPTY_SYM, EMPTY_SYM, EMPTY_SYM):
                self.state_to_idx[(cfg_idx, 0)] = len(self.states)
                self.states.append((cfg_idx, 0))
                self.is_goal.append(False)
                continue

            for mask in range(8):
                valid = True
                for i in range(3):
                    if (mask & (1 << i)) and cfg[i] == EMPTY_SYM:
                        valid = False
                        break
                if not valid:
                    continue
                self.state_to_idx[(cfg_idx, mask)] = len(self.states)
                self.states.append((cfg_idx, mask))
                self.is_goal.append(goal)

    def _compute_eff_dist(
        self,
        locked_sig: Tuple[int, int, int],
        is_initial_overload: bool = False,
        cur_slots: Optional[Sequence[Optional[str]]] = None,
        cur_tiers: Optional[Sequence[int]] = None,
    ) -> List[Tuple[int, float]]:
        """Exact distribution over resulting cfg_idx on Change Effects (Rule 1 + Rule 2)."""
        base_used: Dict[int, int] = {}
        for sym in locked_sig:
            if sym > 0:
                cid = self.sym_info[sym][0]
                base_used[cid] = base_used.get(cid, 0) + 1

        dist: Dict[Tuple[int, int, int], float] = {}

        def recurse(slot_idx: int, cur: List[int], used: Dict[int, int], prob: float) -> None:
            if prob <= 0.0:
                return
            if slot_idx == 3:
                key = (cur[0], cur[1], cur[2])
                dist[key] = dist.get(key, 0.0) + prob
                return

            if locked_sig[slot_idx] > 0:
                cur[slot_idx] = locked_sig[slot_idx]
                recurse(slot_idx + 1, cur, used, prob)
                return

            p_app = SLOT_PROBS[slot_idx]
            if p_app < 1.0:
                cur[slot_idx] = EMPTY_SYM
                recurse(slot_idx + 1, cur, used, prob * (1.0 - p_app))

            total_w = 0
            avail: List[Tuple[UnifiedAffixClass, int, int]] = []
            for c in self.classes:
                rem = c.multiplicity - used.get(c.cls_id, 0)
                if rem > 0:
                    w = rem * c.base_weight
                    avail.append((c, w, rem))
                    total_w += w

            if total_w > 0:
                existing_code = cur_slots[slot_idx] if cur_slots else None
                existing_tier = int(cur_tiers[slot_idx]) if (cur_tiers and cur_tiers[slot_idx]) else 0
                for c, w, rem in avail:
                    p_cls = prob * p_app * (w / total_w)
                    used[c.cls_id] = used.get(c.cls_id, 0) + 1
                    if c.sym_low == 0:
                        cur[slot_idx] = c.sym_high
                        recurse(slot_idx + 1, cur, used, p_cls)
                    elif is_initial_overload:
                        cur[slot_idx] = c.sym_high if c.overload_high else c.sym_low
                        recurse(slot_idx + 1, cur, used, p_cls)
                    else:
                        # Rule 2: if this slot rolls the exact same affix at the same position,
                        # its value tier cannot match existing_tier (re-rolls tier over remaining 14)
                        p_h = c.p_hit
                        if existing_code and existing_tier > 0 and existing_code in c.codes:
                            p_same_code = 1.0 / rem
                            p_excl = tier_hit_prob_excluding(c.target_tier, existing_tier)
                            p_h = p_same_code * p_excl + (1.0 - p_same_code) * c.p_hit
                        # Branch HIGH
                        cur[slot_idx] = c.sym_high
                        recurse(slot_idx + 1, cur, used, p_cls * p_h)
                        # Branch LOW
                        cur[slot_idx] = c.sym_low
                        recurse(slot_idx + 1, cur, used, p_cls * (1.0 - p_h))
                    used[c.cls_id] -= 1

        recurse(0, [EMPTY_SYM, EMPTY_SYM, EMPTY_SYM], dict(base_used), 1.0)
        out = [(self.config_to_idx[cfg], p) for cfg, p in dist.items()]
        total_p = sum(p for _, p in out)
        if abs(total_p - 1.0) > 1e-9:
            raise ValueError(f"Effect distribution not normalized: sum={total_p}")
        return out

    def _build_effect_distributions(self) -> None:
        self.overload_dist = self._compute_eff_dist((-1, -1, -1), is_initial_overload=True)
        sigs = set()
        sigs.add((-1, -1, -1))
        for cfg in self.configs:
            if cfg == (EMPTY_SYM, EMPTY_SYM, EMPTY_SYM):
                continue
            for total_mask in range(7):
                if bin(total_mask).count("1") > 2:
                    continue
                ok = True
                sig = []
                for i in range(3):
                    if total_mask & (1 << i):
                        if cfg[i] == EMPTY_SYM:
                            ok = False
                            break
                        sig.append(cfg[i])
                    else:
                        sig.append(-1)
                if ok:
                    sigs.add(tuple(sig))

        for sig in sigs:
            self.eff_dists[sig] = self._compute_eff_dist(sig, is_initial_overload=False)

    def _reset_values_dist(
        self,
        cfg: Tuple[int, int, int],
        total_lock_mask: int,
        cur_tiers: Optional[Sequence[int]] = None,
    ) -> List[Tuple[int, float]]:
        """Distribution over resulting cfg_idx on Reset Values (Rule 2 per-slot non-repeat; exact on cur_tiers, LOW/HIGH conditional average otherwise)."""
        var_slots: List[Tuple[int, UnifiedAffixClass, float]] = []
        for i in range(3):
            if (total_lock_mask & (1 << i)) or cfg[i] == EMPTY_SYM:
                continue
            cid, is_high_now = self.sym_info[cfg[i]]
            cls = self.cls_by_id[cid]
            if cls.sym_low != 0:
                if cur_tiers is not None and cur_tiers[i]:
                    p_h = tier_hit_prob_excluding(cls.target_tier, int(cur_tiers[i]))
                else:
                    p_h = cls.p_val_from_high if is_high_now else cls.p_val_from_low
                var_slots.append((i, cls, p_h))

        if not var_slots:
            return [(self.config_to_idx[cfg], 1.0)]

        out: List[Tuple[int, float]] = []
        n_var = len(var_slots)
        for bits in range(1 << n_var):
            cur = list(cfg)
            p = 1.0
            for bi, (slot_i, cls, p_h) in enumerate(var_slots):
                if bits & (1 << bi):
                    cur[slot_i] = cls.sym_high
                    p *= p_h
                else:
                    cur[slot_i] = cls.sym_low
                    p *= (1.0 - p_h)
            if p > 0.0:
                out.append((self.config_to_idx[(cur[0], cur[1], cur[2])], p))
        total_p = sum(p for _, p in out)
        if abs(total_p - 1.0) > 1e-9:
            raise ValueError(f"Reset-values distribution not normalized: sum={total_p}")
        return out

    def _locked_sig(self, cfg: Tuple[int, int, int], total_mask: int) -> Tuple[int, int, int]:
        return (
            cfg[0] if (total_mask & 1) else -1,
            cfg[1] if (total_mask & 2) else -1,
            cfg[2] if (total_mask & 4) else -1,
        )

    def _can_improve_via_reset_values(self, cfg: Tuple[int, int, int], total_lock_mask: int) -> bool:
        """Quick check: does at least one unlocked slot have a LOW symbol that could upgrade?"""
        if not self.has_tier_goals:
            return False
        for i in range(3):
            if (total_lock_mask & (1 << i)) or cfg[i] == EMPTY_SYM:
                continue
            cid, is_high = self.sym_info[cfg[i]]
            if not is_high and self.cls_by_id[cid].sym_low != 0:
                return True
        return False

    def _legal_actions(self, state_idx: int) -> List[Tuple[str, int]]:
        if self.is_goal[state_idx]:
            return [("STOP", 0)]

        cfg_idx, perm_mask = self.states[state_idx]
        cfg = self.configs[cfg_idx]
        if cfg == (EMPTY_SYM, EMPTY_SYM, EMPTY_SYM):
            return [("OVERLOAD", 0)]

        actions: List[Tuple[str, int]] = []
        k_perm = bin(perm_mask).count("1")

        # 1. Permanent unlock
        for i in range(3):
            if perm_mask & (1 << i):
                actions.append(("PERM_UNLOCK", 1 << i))

        # 2. Permanent lock (up to 2)
        if k_perm < 2:
            for i in range(3):
                if not (perm_mask & (1 << i)) and cfg[i] != EMPTY_SYM:
                    actions.append(("PERM_LOCK", 1 << i))

        # 3. Standard Change Effects (keeping perm_mask)
        if k_perm < 3:
            actions.append(("EFF_REROLL", 0))

        # 4. Standard Reset Values (keeping perm_mask) - only useful if an unlocked slot is LOW
        if k_perm < 3 and self._can_improve_via_reset_values(cfg, perm_mask):
            actions.append(("VAL_REROLL", 0))

        # 5. Temporary lock actions (Custom Lock) for BOTH Change Effects and Reset Values!
        if self.cost.allow_temp_lock and self.cost.keys_per_stone > 0 and k_perm < 2:
            for temp_mask in range(1, 7):
                if temp_mask & perm_mask:
                    continue
                k_temp = bin(temp_mask).count("1")
                if k_perm + k_temp > 2:
                    continue
                ok = True
                for i in range(3):
                    if (temp_mask & (1 << i)) and cfg[i] == EMPTY_SYM:
                        ok = False
                        break
                if not ok:
                    continue
                actions.append(("EFF_TEMP_REROLL", temp_mask))
                if self._can_improve_via_reset_values(cfg, perm_mask | temp_mask):
                    actions.append(("VAL_TEMP_REROLL", temp_mask))

        return actions

    def _eval_action(self, state_idx: int, action: Tuple[str, int], V: List[float]) -> float:
        at, param = action
        cfg_idx, perm_mask = self.states[state_idx]
        cfg = self.configs[cfg_idx]

        if at == "STOP":
            return 0.0

        if at == "OVERLOAD":
            return 1.0 + sum(
                p * V[self.state_to_idx[(nc, 0)]] for nc, p in self.overload_dist
            )

        if at == "PERM_UNLOCK":
            return V[self.state_to_idx[(cfg_idx, perm_mask & ~param)]]

        if at == "PERM_LOCK":
            kp = bin(perm_mask).count("1")
            return self.cost.perm_lock_cost(kp) + V[self.state_to_idx[(cfg_idx, perm_mask | param)]]

        kp = bin(perm_mask).count("1")
        is_temp = at in ("EFF_TEMP_REROLL", "VAL_TEMP_REROLL")
        tm = param if is_temp else 0
        kt = bin(tm).count("1")
        eq_cost, _, _ = self.cost.roll_eq_cost(kp, kt)
        total_mask = perm_mask | tm

        if at in ("EFF_REROLL", "EFF_TEMP_REROLL"):
            dist = self.eff_dists[self._locked_sig(cfg, total_mask)]
        else:
            dist = self._reset_values_dist(cfg, total_mask)

        v_self = V[state_idx]
        p_b = 0.0
        wb = 0.0
        for nc, p in dist:
            vn = V[self.state_to_idx[(nc, perm_mask)]]
            if vn < v_self - 1e-12:
                p_b += p
                wb += p * vn

        if p_b <= 1e-15:
            return 1e9
        return (eq_cost + wb) / p_b

    def _solve(self) -> None:
        n = len(self.states)
        if not any(self.is_goal):
            self.V = [math.inf] * n
            self.policy = [("IMPOSSIBLE", 0)] * n
            self.exp_stones = [math.inf] * n
            self.exp_keys = [math.inf] * n
            self.exp_rolls = [math.inf] * n
            return

        V = [0.0 if self.is_goal[i] else 1e6 for i in range(n)]
        policy: List[Tuple[str, int]] = [("STOP", 0)] * n
        legal = [self._legal_actions(i) for i in range(n)]

        # Pre-group states by (perm_mask, total_mask, locked_sig) for fast O(N log N) EFF_REROLL sweeps!
        # Group key: (perm_mask, is_temp, temp_mask, locked_sig) -> list of state_idx
        eff_groups: Dict[Tuple[int, int, Tuple[int, int, int]], List[int]] = {}
        for i in range(n):
            if self.is_goal[i]:
                continue
            cfg_idx, pm = self.states[i]
            cfg = self.configs[cfg_idx]
            if cfg == (EMPTY_SYM, EMPTY_SYM, EMPTY_SYM):
                continue
            for at, param in legal[i]:
                if at == "EFF_REROLL":
                    sig = self._locked_sig(cfg, pm)
                    eff_groups.setdefault((pm, 0, sig), []).append(i)
                elif at == "EFF_TEMP_REROLL":
                    sig = self._locked_sig(cfg, pm | param)
                    eff_groups.setdefault((pm, param, sig), []).append(i)

        # Precompute non-eff actions per state (small: <= 10 actions per state)
        fast_actions: List[List[Tuple[str, int]]] = [
            [a for a in legal[i] if a[0] not in ("EFF_REROLL", "EFF_TEMP_REROLL")]
            for i in range(n)
        ]

        # Hybrid Slice + Gauss-Seidel Value Iteration (converges in ~15-30 iterations!)
        for _ in range(90):
            max_diff = 0.0

            # Step A: Evaluate all EFF_REROLL / EFF_TEMP_REROLL actions in O(|G| log |G|) via prefix sums
            for (pm, tm, sig), st_list in eff_groups.items():
                kp = bin(pm).count("1")
                kt = bin(tm).count("1")
                eq_cost, _, _ = self.cost.roll_eq_cost(kp, kt)
                act = ("EFF_TEMP_REROLL", tm) if tm > 0 else ("EFF_REROLL", 0)

                dist = self.eff_dists[sig]
                items = [(V[self.state_to_idx[(nc, pm)]], p) for nc, p in dist]
                items.sort(key=lambda x: x[0])
                vs = [x[0] for x in items]
                pref_p = []
                pref_w = []
                cp = cw = 0.0
                for v_i, p_i in items:
                    cp += p_i
                    cw += p_i * v_i
                    pref_p.append(cp)
                    pref_w.append(cw)

                for i in st_list:
                    v_self = V[i]
                    pos = bisect.bisect_left(vs, v_self - 1e-11)
                    if pos > 0 and pref_p[pos - 1] > 1e-15:
                        q = (eq_cost + pref_w[pos - 1]) / pref_p[pos - 1]
                        if q < v_self - 1e-11:
                            d = abs(v_self - q)
                            if d > max_diff:
                                max_diff = d
                            V[i] = q
                            policy[i] = act

            # Step B: Evaluate OVERLOAD, PERM_LOCK, PERM_UNLOCK, VAL_REROLL, VAL_TEMP_REROLL
            for i in range(n):
                if self.is_goal[i]:
                    continue
                best_q = V[i]
                best_act = policy[i]
                for act in fast_actions[i]:
                    q = self._eval_action(i, act, V)
                    if q < best_q - 1e-11:
                        best_q = q
                        best_act = act
                if best_q < V[i] - 1e-11:
                    d = abs(V[i] - best_q)
                    if d > max_diff:
                        max_diff = d
                    V[i] = best_q
                    policy[i] = best_act

            if max_diff < 1e-8:
                break

        # Final clean greedy policy pass
        for i in range(n):
            if self.is_goal[i]:
                V[i] = 0.0
                policy[i] = ("STOP", 0)
                continue
            best_q = math.inf
            best_act = legal[i][0]
            for act in legal[i]:
                q = self._eval_action(i, act, V)
                if q < best_q - 1e-10:
                    best_q = q
                    best_act = act
            V[i] = best_q
            policy[i] = best_act

        self.V = V
        self.policy = policy
        self._evaluate_metrics()

    def _evaluate_metrics(self) -> None:
        """Exact separate expected stones, keys, and roll counts under optimal policy."""
        n = len(self.states)
        S = [0.0] * n
        K = [0.0] * n
        R = [0.0] * n

        # Group states whose optimal action is an EFF roll for fast evaluation
        for _ in range(70):
            max_diff = 0.0
            for i in range(n):
                if self.is_goal[i]:
                    continue
                at, param = self.policy[i]
                cfg_idx, pm = self.states[i]
                cfg = self.configs[cfg_idx]

                if at == "OVERLOAD":
                    ns = 1.0 + sum(p * S[self.state_to_idx[(nc, 0)]] for nc, p in self.overload_dist)
                    nk = sum(p * K[self.state_to_idx[(nc, 0)]] for nc, p in self.overload_dist)
                    nr = 1.0 + sum(p * R[self.state_to_idx[(nc, 0)]] for nc, p in self.overload_dist)
                elif at == "PERM_UNLOCK":
                    nxt = self.state_to_idx[(cfg_idx, pm & ~param)]
                    ns, nk, nr = S[nxt], K[nxt], R[nxt]
                elif at == "PERM_LOCK":
                    kp = bin(pm).count("1")
                    nxt = self.state_to_idx[(cfg_idx, pm | param)]
                    ns = self.cost.perm_lock_cost(kp) + S[nxt]
                    nk, nr = K[nxt], R[nxt]
                elif at in ("EFF_REROLL", "EFF_TEMP_REROLL", "VAL_REROLL", "VAL_TEMP_REROLL"):
                    kp = bin(pm).count("1")
                    tm = param if at in ("EFF_TEMP_REROLL", "VAL_TEMP_REROLL") else 0
                    kt = bin(tm).count("1")
                    _, roll_s, roll_k = self.cost.roll_eq_cost(kp, kt)
                    total_mask = pm | tm
                    if at in ("EFF_REROLL", "EFF_TEMP_REROLL"):
                        dist = self.eff_dists[self._locked_sig(cfg, total_mask)]
                    else:
                        dist = self._reset_values_dist(cfg, total_mask)
                    v_self = self.V[i]
                    p_b = ws = wk = wr = 0.0
                    for nc, p in dist:
                        nxt = self.state_to_idx[(nc, pm)]
                        if self.V[nxt] < v_self - 1e-10:
                            p_b += p
                            ws += p * S[nxt]
                            wk += p * K[nxt]
                            wr += p * R[nxt]
                    if p_b <= 1e-15:
                        ns = nk = nr = math.inf
                    else:
                        ns = (roll_s + ws) / p_b
                        nk = (roll_k + wk) / p_b
                        nr = (1.0 + wr) / p_b
                else:
                    ns = nk = nr = 0.0

                d = max(abs(S[i] - ns), abs(K[i] - nk), abs(R[i] - nr))
                if d > max_diff:
                    max_diff = d
                S[i], K[i], R[i] = ns, nk, nr
            if max_diff < 1e-7:
                break

        self.exp_stones = S
        self.exp_keys = K
        self.exp_rolls = R

    def encode_gear(
        self,
        slots: Sequence[Optional[str]],
        tiers: Sequence[int],
        locks: Sequence[bool],
    ) -> int:
        """Map concrete 3-slot (affix, tier, lock) gear input to exact state index."""
        syms = []
        for i in range(3):
            code = slots[i]
            if not code or code not in self.code_to_cls:
                syms.append(EMPTY_SYM)
            else:
                cls = self.code_to_cls[code]
                t = max(1, min(15, int(tiers[i]) if tiers[i] else 11))
                if cls.sym_low == 0 or t >= cls.target_tier:
                    syms.append(cls.sym_high)
                else:
                    syms.append(cls.sym_low)

        if syms[0] == EMPTY_SYM:
            return self.state_to_idx[(0, 0)]

        mask = 0
        for i in range(3):
            if locks[i] and syms[i] != EMPTY_SYM:
                mask |= (1 << i)
        cfg = (syms[0], syms[1], syms[2])
        return self.state_to_idx[(self.config_to_idx[cfg], mask)]

    def _slot_desc(self, idx: int, slots: Sequence[Optional[str]], tiers: Sequence[int]) -> str:
        code = slots[idx]
        if not code or code not in AFFIXES:
            return f"{idx+1}号位(空)"
        t = int(tiers[idx]) if tiers[idx] else 11
        return f"{idx+1}号位({AFFIXES[code]['short']} T{t})"

    def format_action(
        self,
        action: Tuple[str, int],
        slots: Sequence[Optional[str]],
        tiers: Sequence[int],
        locks: Sequence[bool],
    ) -> dict:
        at, param = action
        kp = sum(1 for i in range(3) if locks[i] and slots[i])
        names = [self._slot_desc(i, slots, tiers) for i in range(3) if param & (1 << i)]

        if at == "STOP":
            return {
                "type": "STOP",
                "op_kind": "STOP",
                "param": 0,
                "title": "词条与数值均已毕业，立刻收手！",
                "subtitle": "当前装备已同时满足你的词条种类与等级要求，无需再消耗蓝石头。",
                "badge": "双毕业收手",
                "badge_style": "success",
            }
        if at == "OVERLOAD":
            return {
                "type": "OVERLOAD",
                "op_kind": "OVERLOAD",
                "param": 0,
                "title": "晋升为 T10 企业装备",
                "subtitle": "消耗 1 蓝石头开启 T10（初次晋升词条数值固定为 11 级）。",
                "badge": "首次晋升",
                "badge_style": "info",
            }
        if at == "PERM_UNLOCK":
            return {
                "type": "PERM_UNLOCK",
                "op_kind": "LOCK",
                "param": param,
                "title": f"先解锁 {' + '.join(names)}",
                "subtitle": "继续锁着该词条会显著拖高总石头期望（解锁免费，解锁后再按更优路线洗练）。",
                "badge": "建议解锁",
                "badge_style": "warn",
            }
        if at == "PERM_LOCK":
            c = self.cost.perm_lock_cost(kp)
            return {
                "type": "PERM_LOCK",
                "op_kind": "LOCK",
                "param": param,
                "title": f"用蓝石头永久锁定 {' + '.join(names)}",
                "subtitle": f"一次性耗 {c:.0f} 蓝石头硬锁，之后每次洗练/重设消耗 {kp + 2} 蓝石头。",
                "badge": "蓝石头永久锁",
                "badge_style": "primary",
            }
        if at == "EFF_TEMP_REROLL":
            kt = bin(param).count("1")
            _, rs, rk = self.cost.roll_eq_cost(kp, kt)
            return {
                "type": "EFF_TEMP_REROLL",
                "op_kind": "EFFECTS",
                "param": param,
                "title": f"【变更效果】自订密钥临时锁 {' + '.join(names)} 后洗词条",
                "subtitle": f"本次消耗 {rk:.0f} 自订密钥 + {rs:.0f} 蓝石头（洗后自动解锁，短线更省）。",
                "badge": "密钥临时锁·洗词条",
                "badge_style": "accent",
            }
        if at == "VAL_TEMP_REROLL":
            kt = bin(param).count("1")
            _, rs, rk = self.cost.roll_eq_cost(kp, kt)
            return {
                "type": "VAL_TEMP_REROLL",
                "op_kind": "VALUES",
                "param": param,
                "title": f"【重设数值】自订密钥临时锁 {' + '.join(names)} 后洗数值",
                "subtitle": f"保留全部词条种类，本次耗 {rk:.0f} 密钥 + {rs:.0f} 蓝石头冲高档位。",
                "badge": "密钥临时锁·洗数值",
                "badge_style": "accent",
            }
        if at == "VAL_REROLL":
            _, rs, _ = self.cost.roll_eq_cost(kp, 0)
            return {
                "type": "VAL_REROLL",
                "op_kind": "VALUES",
                "param": 0,
                "title": "【重设数值】保持当前锁直接洗数值" if kp > 0 else "【重设数值】不锁直接重设数值",
                "subtitle": f"词条种类已就位！本次耗 {rs:.0f} 蓝石头只重随等级(1~15级)，高就应用、低就维持。",
                "badge": "带锁洗数值" if kp > 0 else "裸洗数值",
                "badge_style": "primary" if kp > 0 else "info",
            }
        # EFF_REROLL
        _, rs, _ = self.cost.roll_eq_cost(kp, 0)
        if kp == 0:
            return {
                "type": "EFF_REROLL",
                "op_kind": "EFFECTS",
                "param": 0,
                "title": "【变更效果】不锁直接裸洗词条",
                "subtitle": f"每次仅耗 {rs:.0f} 蓝石头，优先搏 3 号位核心词条或高档有效词条。",
                "badge": "裸洗词条",
                "badge_style": "neutral",
            }
        locked_desc = [self._slot_desc(i, slots, tiers) for i in range(3) if locks[i] and slots[i]]
        return {
            "type": "EFF_REROLL",
            "op_kind": "EFFECTS",
            "param": 0,
            "title": f"【变更效果】保持 {' + '.join(locked_desc)} 锁定并洗词条",
            "subtitle": f"当前 {kp} 条永久锁，本次变更效果消耗 {rs:.0f} 蓝石头。",
            "badge": "带锁洗词条",
            "badge_style": "primary",
        }

    def _eval_exact_from_concrete(
        self,
        state_idx: int,
        act: Tuple[str, int],
        slots: Sequence[Optional[str]],
        tiers: Sequence[int],
    ) -> Tuple[float, float, float, float, Optional[float]]:
        """Evaluate an action from the user's exact (slots, tiers) using Rule 2 non-repeat probs.
        Returns (eq_cost, exp_stones, exp_keys, exp_rolls, improve_prob_pct).
        """
        at, param = act
        cfg_idx, pm = self.states[state_idx]
        cfg = self.configs[cfg_idx]

        if at == "STOP":
            return 0.0, 0.0, 0.0, 0.0, None
        if at == "OVERLOAD":
            return (
                self.V[state_idx],
                self.exp_stones[state_idx],
                self.exp_keys[state_idx],
                self.exp_rolls[state_idx],
                None,
            )
        if at == "PERM_UNLOCK":
            nxt = self.state_to_idx[(cfg_idx, pm & ~param)]
            return self.V[nxt], self.exp_stones[nxt], self.exp_keys[nxt], self.exp_rolls[nxt], None
        if at == "PERM_LOCK":
            kp = bin(pm).count("1")
            nxt_pm = pm | param
            nxt = self.state_to_idx[(cfg_idx, nxt_pm)]
            lock_c = self.cost.perm_lock_cost(kp)
            nxt_act = self.policy[nxt]
            # Never treat a lock -> immediate unlock cycle as a valid shortcut
            if nxt_act[0] == "PERM_UNLOCK" and (nxt_pm & ~nxt_act[1]) == pm:
                return 1e9, 1e9, 0.0, 1e9, None
            if nxt_act[0] in ("VAL_REROLL", "VAL_TEMP_REROLL", "EFF_REROLL", "EFF_TEMP_REROLL"):
                ne, ns, nk, nr, _ = self._eval_exact_from_concrete(nxt, nxt_act, slots, tiers)
                return lock_c + ne, lock_c + ns, nk, nr, None
            return lock_c + self.V[nxt], lock_c + self.exp_stones[nxt], self.exp_keys[nxt], self.exp_rolls[nxt], None

        kp = bin(pm).count("1")
        tm = param if at in ("EFF_TEMP_REROLL", "VAL_TEMP_REROLL") else 0
        kt = bin(tm).count("1")
        eq_c, roll_s, roll_k = self.cost.roll_eq_cost(kp, kt)
        total_mask = pm | tm

        if at in ("EFF_REROLL", "EFF_TEMP_REROLL"):
            dist = self._compute_eff_dist(
                self._locked_sig(cfg, total_mask),
                is_initial_overload=False,
                cur_slots=slots,
                cur_tiers=tiers,
            )
        else:
            dist = self._reset_values_dist(cfg, total_mask, cur_tiers=tiers)

        v_self = self.V[state_idx]
        p_b = wv = ws = wk = wr = 0.0
        for nc, p in dist:
            nxt = self.state_to_idx[(nc, pm)]
            vn = self.V[nxt]
            if vn < v_self - 1e-10:
                p_b += p
                wv += p * vn
                ws += p * self.exp_stones[nxt]
                wk += p * self.exp_keys[nxt]
                wr += p * self.exp_rolls[nxt]
        if p_b <= 1e-15:
            return 1e9, 1e9, 0.0, 1e9, 0.0
        return (
            (eq_c + wv) / p_b,
            (roll_s + ws) / p_b,
            (roll_k + wk) / p_b,
            (1.0 + wr) / p_b,
            round(p_b * 100, 2),
        )

    def analyze_state(
        self,
        slots: Sequence[Optional[str]],
        tiers: Sequence[int],
        locks: Sequence[bool],
        available_keys: Optional[int] = None,
    ) -> dict:
        state_idx = self.encode_gear(slots, tiers, locks)

        if math.isinf(self.V[state_idx]):
            return {
                "feasible": False,
                "error": "当前目标配置无法达成（请检查必选词条是否超过 3 条，或与避雷词条冲突）。",
            }

        # Rank all legal actions using exact current-tier Rule 2 probabilities
        legal = self._legal_actions(state_idx)
        evaluated = []
        for act in legal:
            q, es, ek, er, imp_p = self._eval_exact_from_concrete(state_idx, act, slots, tiers)
            if q >= 1e8:
                continue
            evaluated.append((q, es, ek, er, imp_p, act))

        evaluated.sort(key=lambda x: x[0])
        best_v, best_s, best_k, best_r, _, best_act = evaluated[0]

        action_rows = []
        for q, es, ek, er, imp_p, act in evaluated:
            fmt = self.format_action(act, slots, tiers, locks)
            action_rows.append({
                **fmt,
                "eq_cost": round(q, 2),
                "delta": round(q - best_v, 2),
                "improve_prob": imp_p,
                "is_best": (act == best_act),
            })

        # Permanent Lock vs Temporary Lock verdict
        lock_verdict = self._build_lock_verdict(state_idx, slots, tiers, locks, available_keys)

        # Keep vs Apply guide (with exact current-tier Rule 2 probabilities)
        keep_apply = self._build_keep_apply_guide(state_idx, best_act, slots, tiers)

        # Current slot status summary
        slot_summary = []
        for i in range(3):
            code = slots[i]
            if not code or code not in AFFIXES:
                slot_summary.append({"slot": i + 1, "empty": True})
                continue
            t = max(1, min(15, int(tiers[i]) if tiers[i] else 11))
            cls = self.code_to_cls[code]
            excl_p = tier_hit_prob_excluding(cls.target_tier, t) if cls.target_tier > 1 else 1.0
            slot_summary.append({
                "slot": i + 1,
                "empty": False,
                "affix": code,
                "short": AFFIXES[code]["short"],
                "name": AFFIXES[code]["name"],
                "tier": t,
                "color": tier_color(t),
                "value_pct": affix_value(code, t),
                "target_tier": cls.target_tier,
                "target_pct": affix_value(code, cls.target_tier),
                "hit_prob": round(excl_p * 100, 2),
                "base_hit_prob": round(cls.p_hit * 100, 1),
                "is_desired": cls.is_desired,
                "is_required": cls.is_required,
                "is_forbidden": cls.is_forbidden,
                "tier_met": t >= cls.target_tier,
                "locked": bool(locks[i]),
            })

        return {
            "feasible": True,
            "is_goal": self.is_goal[state_idx],
            "has_tier_goals": self.has_tier_goals,
            "best_action": self.format_action(best_act, slots, tiers, locks),
            "expected": {
                "eq_stones": round(best_v, 2),
                "stones": round(best_s, 2),
                "keys": round(best_k, 1),
                "rolls": round(best_r, 2),
            },
            "actions": action_rows,
            "lock_verdict": lock_verdict,
            "keep_apply": keep_apply,
            "slot_summary": slot_summary,
        }

    def _build_lock_verdict(
        self,
        state_idx: int,
        slots: Sequence[Optional[str]],
        tiers: Sequence[int],
        locks: Sequence[bool],
        available_keys: Optional[int],
    ) -> Optional[dict]:
        if self.is_goal[state_idx]:
            return None
        cfg_idx, pm = self.states[state_idx]
        cfg = self.configs[cfg_idx]
        if cfg == (EMPTY_SYM, EMPTY_SYM, EMPTY_SYM):
            return None

        kp = bin(pm).count("1")
        if kp >= 2:
            return {
                "applicable": False,
                "headline": "当前已永久锁定 2 条词条",
                "detail": "最多同时锁定 2 条；可直接洗剩下 1 条，或按最优建议先解锁低价值词条。",
            }

        # Best free roll (either Change Effects or Reset Values) using exact Rule 2 probs
        q_free_eff = self._eval_exact_from_concrete(state_idx, ("EFF_REROLL", 0), slots, tiers)[0]
        q_free_val = (
            self._eval_exact_from_concrete(state_idx, ("VAL_REROLL", 0), slots, tiers)[0]
            if self._can_improve_via_reset_values(cfg, pm)
            else math.inf
        )
        q_free = min(q_free_eff, q_free_val)

        candidates = []
        # Check every single unlocked non-empty slot (and pairs when kp == 0)
        lock_masks_to_check: List[Tuple[int, str, str, int]] = []
        for i in range(3):
            if not (pm & (1 << i)) and cfg[i] != EMPTY_SYM:
                lock_masks_to_check.append(
                    (1 << i, f"{i+1}号位", self._slot_desc(i, slots, tiers), 1)
                )
        if kp == 0:
            non_empty = [i for i in range(3) if cfg[i] != EMPTY_SYM]
            for a_i in range(len(non_empty)):
                for b_i in range(a_i + 1, len(non_empty)):
                    i, j = non_empty[a_i], non_empty[b_i]
                    lock_masks_to_check.append((
                        (1 << i) | (1 << j),
                        f"{i+1}+{j+1}号位",
                        f"{self._slot_desc(i, slots, tiers)} + {self._slot_desc(j, slots, tiers)}",
                        2,
                    ))

        for lmask, slot_short, slot_full, add_cnt in lock_masks_to_check:
            nxt_pm = pm | lmask
            nxt_idx = self.state_to_idx[(cfg_idx, nxt_pm)]
            upfront = (
                self.cost.perm_lock_cost(kp)
                if add_cnt == 1
                else self.cost.perm_lock_1_stones + self.cost.perm_lock_2_stones
            )
            if add_cnt == 1:
                q_perm, _, _, exp_rolls_after, _ = self._eval_exact_from_concrete(
                    state_idx, ("PERM_LOCK", lmask), slots, tiers
                )
            else:
                q_perm = upfront + self.V[nxt_idx]
                exp_rolls_after = self.exp_rolls[nxt_idx]

            # Best temporary lock roll (Change Effects or Reset Values) using exact Rule 2 probs
            q_temp = math.inf
            temp_op = "变更效果"
            if self.cost.allow_temp_lock and self.cost.keys_per_stone > 0:
                qe = self._eval_exact_from_concrete(state_idx, ("EFF_TEMP_REROLL", lmask), slots, tiers)[0]
                qv = (
                    self._eval_exact_from_concrete(state_idx, ("VAL_TEMP_REROLL", lmask), slots, tiers)[0]
                    if self._can_improve_via_reset_values(cfg, nxt_pm)
                    else math.inf
                )
                if qv < qe:
                    q_temp = qv
                    temp_op = "重设数值"
                else:
                    q_temp = qe
                    temp_op = "变更效果"

            per_keys = self.cost.temp_lock_keys(kp, add_cnt)
            key_eq = self.cost.key_to_stone(per_keys)
            be_rolls = (
                upfront / key_eq
                if (self.cost.temp_lock_adds_roll_stone and key_eq > 1e-9)
                else math.inf
            )

            candidates.append({
                "slot": slot_short,
                "slot_full": slot_full,
                "temp_op": temp_op,
                "q_perm": round(q_perm, 2) if q_perm < 1e8 else None,
                "q_temp": round(q_temp, 2) if q_temp < 1e8 else None,
                "q_free": round(q_free, 2) if q_free < 1e8 else None,
                "upfront_stones": upfront,
                "per_roll_keys": per_keys,
                "breakeven_rolls": round(be_rolls, 1) if be_rolls < 1e5 else None,
                "exp_phase_rolls": round(exp_rolls_after, 1) if exp_rolls_after < 1e5 else None,
                "best_q": min(q_perm, q_temp),
            })

        if not candidates:
            return None
        candidates.sort(key=lambda c: c["best_q"])
        top = candidates[0]
        qp = top["q_perm"] if top["q_perm"] is not None else 1e9
        qt = top["q_temp"] if top["q_temp"] is not None else 1e9
        qf = top["q_free"] if top["q_free"] is not None else 1e9

        choice = "FREE"
        if min(qp, qt) < qf - 1e-6:
            choice = "TEMP" if qt < qp - 1e-6 else "PERM"

        key_warning = None
        if choice == "TEMP" and available_keys is not None and available_keys < top["per_roll_keys"]:
            key_warning = (
                f"你当前仅有 {available_keys} 个自订密钥，不足本次临时锁所需的 "
                f"{top['per_roll_keys']:.0f} 个；建议改用蓝石头永久锁或先攒密钥。"
            )

        if choice == "FREE":
            headline = "本步无需加锁（直接洗练最省）"
            detail = (
                f"不加新锁直接洗期望 {qf:.2f} 石，低于锁定 {top['slot_full']}"
                f"（蓝石头永久锁 {qp:.2f} 石"
                + (f" / 密钥临时锁 {qt:.2f} 等效石" if qt < 1e8 else "")
                + "）。"
            )
        elif choice == "TEMP":
            be_txt = f"临界 {top['breakeven_rolls']} 次" if top["breakeven_rolls"] else "临时锁恒优"
            headline = f"推荐【自订密钥临时锁】{top['slot_full']}（{top['temp_op']}）"
            detail = (
                f"用自订密钥临时锁总期望 {qt:.2f} 等效石 < 蓝石头永久锁 {qp:.2f} 石（省 {qp - qt:.2f} 等效石）。"
                f"按 {self.cost.keys_per_stone:.0f} 密钥=1 石折算，盈亏平衡点为 {be_txt}，"
                f"预计该阶段洗练约 {top['exp_phase_rolls']} 次，用临时锁免去了 {top['upfront_stones']:.0f} 石上锁沉没成本！"
            )
        else:
            be_txt = f"{top['breakeven_rolls']} 次" if top["breakeven_rolls"] else "-"
            temp_txt = f" < 密钥临时锁 {qt:.2f} 等效石" if qt < 1e8 else "（当前未启用临时锁）"
            headline = f"推荐【蓝石头永久锁】{top['slot_full']}"
            detail = (
                f"蓝石头永久锁总期望 {qp:.2f} 石{temp_txt}。"
                f"预计锁定后仍需洗练约 {top['exp_phase_rolls']} 次，超过盈亏平衡点（{be_txt}），"
                f"一次性花 {top['upfront_stones']:.0f} 蓝石头硬锁摊薄成本更划算！"
            )

        return {
            "applicable": True,
            "choice": choice,
            "headline": headline,
            "detail": detail,
            "key_warning": key_warning,
            "top_candidate": top,
        }

    def _build_keep_apply_guide(
        self,
        state_idx: int,
        best_act: Tuple[str, int],
        slots: Sequence[Optional[str]],
        tiers: Sequence[int],
    ) -> Optional[dict]:
        cfg_idx, pm = self.states[state_idx]
        cfg = self.configs[cfg_idx]
        at, param = best_act

        eff_state = state_idx
        eff_pm = pm
        cur_act = best_act
        visited = {eff_state}
        while cur_act[0] in ("PERM_LOCK", "PERM_UNLOCK"):
            if cur_act[0] == "PERM_LOCK":
                eff_pm = eff_pm | cur_act[1]
            else:
                eff_pm = eff_pm & ~cur_act[1]
            eff_state = self.state_to_idx[(cfg_idx, eff_pm)]
            if eff_state in visited:
                return None
            visited.add(eff_state)
            cur_act = self.policy[eff_state]

        eff_tm = 0
        op_mode = "EFF"
        if cur_act[0] == "EFF_REROLL":
            op_mode = "EFF"
        elif cur_act[0] == "EFF_TEMP_REROLL":
            op_mode = "EFF"
            eff_tm = cur_act[1]
        elif cur_act[0] == "VAL_REROLL":
            op_mode = "VAL"
        elif cur_act[0] == "VAL_TEMP_REROLL":
            op_mode = "VAL"
            eff_tm = cur_act[1]
        else:
            return None

        if op_mode == "EFF":
            dist = self._compute_eff_dist(
                self._locked_sig(cfg, eff_pm | eff_tm),
                is_initial_overload=False,
                cur_slots=slots,
                cur_tiers=tiers,
            )
        else:
            dist = self._reset_values_dist(cfg, eff_pm | eff_tm, cur_tiers=tiers)

        v_ref = self.V[eff_state]

        goal_prob = 0.0
        merged_non_goal: Dict[tuple, dict] = {}
        merged_goal: Dict[tuple, dict] = {}
        p_apply = 0.0

        for nc, p in dist:
            nxt_idx = self.state_to_idx[(nc, eff_pm)]
            vn = self.V[nxt_idx]
            if vn < v_ref - 1e-10:
                p_apply += p
                ncfg = self.configs[nc]
                pills = []
                sig_parts = []
                for slot_i, s in enumerate(ncfg):
                    if s == EMPTY_SYM:
                        pills.append({"slot": slot_i + 1, "text": "空", "style": "empty"})
                        sig_parts.append("EMPTY")
                    else:
                        cid, is_h = self.sym_info[s]
                        cls = self.cls_by_id[cid]
                        if not cls.is_desired and not cls.is_required:
                            if cls.is_forbidden:
                                pills.append({"slot": slot_i + 1, "text": "避雷", "style": "danger"})
                                sig_parts.append("FORB")
                            else:
                                pills.append({"slot": slot_i + 1, "text": "其他", "style": "junk"})
                                sig_parts.append("OTHER")
                        else:
                            short = "/".join(AFFIXES[c]["short"] for c in cls.codes)
                            if cls.sym_low != 0:
                                if is_h:
                                    lbl = f"{short}≥T{cls.target_tier} ✓"
                                    pills.append({"slot": slot_i + 1, "text": lbl, "style": "ok"})
                                    sig_parts.append(f"H:{cid}")
                                else:
                                    lbl = f"{short} 未达T{cls.target_tier}"
                                    pills.append({"slot": slot_i + 1, "text": lbl, "style": "low"})
                                    sig_parts.append(f"L:{cid}")
                            else:
                                lbl = f"{short} ✓"
                                pills.append({"slot": slot_i + 1, "text": lbl, "style": "ok"})
                                sig_parts.append(f"OK:{cid}")

                is_g = self.is_goal[nxt_idx]
                key = (tuple(sig_parts), round(vn, 2))
                bucket = merged_goal if is_g else merged_non_goal
                if key not in bucket:
                    bucket[key] = {
                        "pills": pills,
                        "prob_raw": p,
                        "new_v": round(vn, 2),
                        "saved": round(v_ref - vn, 2),
                        "is_goal": is_g,
                    }
                else:
                    bucket[key]["prob_raw"] += p

                if is_g:
                    goal_prob += p

        apply_items = []
        goal_rows = sorted(merged_goal.values(), key=lambda x: -x["prob_raw"])
        if len(goal_rows) <= 3:
            for item in goal_rows:
                apply_items.append({
                    "pills": item["pills"],
                    "summary": None,
                    "prob": round(item["prob_raw"] * 100, 2),
                    "new_v": 0.0,
                    "saved": round(v_ref, 2),
                    "is_goal": True,
                })
        elif goal_rows:
            apply_items.append({
                "pills": [],
                "summary": f"直接毕业（满足全部目标词条与数值，共 {len(goal_rows)} 种组合）",
                "prob": round(goal_prob * 100, 2),
                "new_v": 0.0,
                "saved": round(v_ref, 2),
                "is_goal": True,
            })

        non_goal_rows = sorted(
            merged_non_goal.values(), key=lambda x: (-x["prob_raw"], x["new_v"])
        )
        for item in non_goal_rows:
            apply_items.append({
                "pills": item["pills"],
                "summary": None,
                "prob": round(item["prob_raw"] * 100, 2),
                "new_v": item["new_v"],
                "saved": item["saved"],
                "is_goal": False,
            })

        return {
            "op_label": "重设数值" if op_mode == "VAL" else "变更效果",
            "apply_total_prob": round(p_apply * 100, 2),
            "keep_total_prob": round((1.0 - p_apply) * 100, 2),
            "top_apply": apply_items,
        }


def solve_unified_comparison(
    slots: Sequence[Optional[str]],
    tiers: Sequence[int],
    locks: Sequence[bool],
    target: UnifiedTarget,
    cost: CostConfig,
    available_keys: Optional[int] = None,
) -> dict:
    """Solve unified Effects+Values MDP with Custom Locks enabled vs Pure Blue Stones."""
    solver_full = UnifiedMDPSolver(target, cost)
    res_full = solver_full.analyze_state(slots, tiers, locks, available_keys=available_keys)
    if not res_full.get("feasible"):
        return res_full

    stone_cost = CostConfig(
        perm_lock_1_stones=cost.perm_lock_1_stones,
        perm_lock_2_stones=cost.perm_lock_2_stones,
        keys_per_stone=cost.keys_per_stone,
        allow_temp_lock=False,
        temp_lock_adds_roll_stone=cost.temp_lock_adds_roll_stone,
    )
    solver_stone = UnifiedMDPSolver(target, stone_cost)
    res_stone = solver_stone.analyze_state(slots, tiers, locks)

    res_full["comparison"] = {
        "with_temp_lock": res_full["expected"],
        "stone_only": res_stone["expected"],
        "stone_only_action": res_stone["best_action"],
        "temp_lock_saving_eq": round(
            res_stone["expected"]["eq_stones"] - res_full["expected"]["eq_stones"], 2
        ),
    }
    return res_full
