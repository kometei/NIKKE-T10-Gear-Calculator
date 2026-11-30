"""Exact 3-Weight-Bucket Unified MDP Solver for NIKKE T10 Overload Gear (变更效果 + 重设数值 联合最优).

Solves the full two-operation decision process in ONE joint MDP with ZERO tier-compression
error on Reset Values (T1-T15 exact equivalence buckets):
- Official T1-T15 tiers partition into exactly 3 uniform-weight groups:
  - T1-T5  (12% each, 60% total)
  - T6-T10 (7% each,  35% total)
  - T11-T15 (1% each, 5% total)
- Splitting each target affix class along (tier < target_tier vs tier >= target_tier) x (3 weight
  groups) yields at most 3-4 mathematically exact equivalence buckets per class. Under Rule 2
  (re-rolling value never repeats the slot's current tier), every tier inside a bucket has
  the exact same exclusion denominator (1 - w) and transition distribution.
- Naturally discovers optimal Rule-2 tactics including intentional downgrade to T1-T5 (12%
  exclusion boost) when chasing T15 from T11-T14 or T6-T10.
- Uses integer-indexed precompiled transitions, locked-slice sorted prefix-sum Keep-vs-Apply
  self-loop elimination, Modified Policy Iteration acceleration, and LRU solver caching.
"""

from __future__ import annotations
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Dict, List, Optional, Sequence, Tuple
import bisect
import math

from .constants import (
    AFFIXES,
    AFFIX_ORDER,
    SLOT_PROBS,
    TIER_PROBS,
    CostConfig,
    affix_value,
    tier_color,
    tier_hit_prob,
    tier_hit_prob_excluding,
)

EMPTY_SYM = 0  # Symbol 0 = empty slot

# The 3 official uniform-weight tier groups (inclusive range, per-tier probability)
_TIER_WEIGHT_GROUPS: Tuple[Tuple[Tuple[int, ...], float], ...] = (
    ((1, 2, 3, 4, 5), 0.12),
    ((6, 7, 8, 9, 10), 0.07),
    ((11, 12, 13, 14, 15), 0.01),
)


@dataclass(frozen=True)
class BucketSym:
    """Exact tier-equivalence bucket symbol for a UnifiedAffixClass."""
    sym_id: int
    cls_id: int
    is_high: bool        # True iff all tiers in this bucket satisfy >= target_tier
    min_tier: int        # Lowest tier in this bucket (1..15)
    max_tier: int        # Highest tier in this bucket (1..15)
    tier_prob: float     # Per-tier probability weight (0.12 / 0.07 / 0.01)
    mass: float          # Fresh roll probability mass of this bucket
    label_range: str     # Human-readable range, e.g. "T1-5", "T6-10", "T11-14", "T15"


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
    p_hit: float         # P(tier >= target_tier) on fresh roll
    syms: Tuple[BucketSym, ...]
    overload_sym: int    # Symbol ID corresponding to initial T11
    high_bucket_count: int
    # Exact Rule-2 Reset-Values transition table: src_sym_id -> tuple of (dst_sym_id, prob)
    val_trans: Dict[int, Tuple[Tuple[int, float], ...]]

    def tier_to_sym(self, tier: int) -> int:
        if len(self.syms) == 1:
            return self.syms[0].sym_id
        t = max(1, min(15, int(tier)))
        for b in self.syms:
            if b.min_tier <= t <= b.max_tier:
                return b.sym_id
        return self.syms[-1].sym_id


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

    def cache_key(self) -> tuple:
        req = tuple(sorted(set(self.required)))
        des = tuple(sorted(set(self.desired)))
        forb = tuple(sorted(set(self.forbidden)))
        tiers = tuple(sorted((k, max(1, min(15, int(v)))) for k, v in (self.target_tiers or {}).items()))
        wts = tuple(sorted((k, round(float(v), 4)) for k, v in (self.weights or {}).items()))
        return (self.mode, req, des, int(self.target_count), tiers, wts, round(float(self.min_score), 4), forb)


def _build_class_buckets(
    cls_id: int, target_tier: int, start_sym: int
) -> Tuple[Tuple[BucketSym, ...], int, int, int]:
    """Create exact tier-weight bucket symbols for a class."""
    if target_tier <= 1:
        b = BucketSym(
            sym_id=start_sym,
            cls_id=cls_id,
            is_high=True,
            min_tier=1,
            max_tier=15,
            tier_prob=0.01,
            mass=1.0,
            label_range="T1-15",
        )
        return (b,), start_sym, 1, start_sym + 1

    buckets: List[BucketSym] = []
    nxt = start_sym
    overload_sym = start_sym
    high_cnt = 0

    for tiers_tuple, w in _TIER_WEIGHT_GROUPS:
        low_ts = [t for t in tiers_tuple if t < target_tier]
        high_ts = [t for t in tiers_tuple if t >= target_tier]
        if low_ts:
            lbl = f"T{low_ts[0]}" if len(low_ts) == 1 else f"T{low_ts[0]}-{low_ts[-1]}"
            b = BucketSym(
                sym_id=nxt,
                cls_id=cls_id,
                is_high=False,
                min_tier=low_ts[0],
                max_tier=low_ts[-1],
                tier_prob=w,
                mass=len(low_ts) * w,
                label_range=lbl,
            )
            if 11 in low_ts:
                overload_sym = nxt
            buckets.append(b)
            nxt += 1
        if high_ts:
            lbl = f"T{high_ts[0]}" if len(high_ts) == 1 else f"T{high_ts[0]}-{high_ts[-1]}"
            b = BucketSym(
                sym_id=nxt,
                cls_id=cls_id,
                is_high=True,
                min_tier=high_ts[0],
                max_tier=high_ts[-1],
                tier_prob=w,
                mass=len(high_ts) * w,
                label_range=lbl,
            )
            if 11 in high_ts:
                overload_sym = nxt
            buckets.append(b)
            high_cnt += 1
            nxt += 1

    mass_sum = sum(b.mass for b in buckets)
    if abs(mass_sum - 1.0) > 1e-12:
        raise ValueError(f"Bucket masses do not sum to 1: {mass_sum}")
    return tuple(buckets), overload_sym, high_cnt, nxt


def _build_bucket_val_trans(
    syms: Tuple[BucketSym, ...]
) -> Dict[int, Tuple[Tuple[int, float], ...]]:
    """Exact Rule-2 Reset-Values transition table between exact tier-weight buckets."""
    if len(syms) == 1:
        s = syms[0]
        return {s.sym_id: ((s.sym_id, 1.0),)}

    out: Dict[int, Tuple[Tuple[int, float], ...]] = {}
    for src in syms:
        denom = 1.0 - src.tier_prob
        row: List[Tuple[int, float]] = []
        for dst in syms:
            num = dst.mass - (src.tier_prob if dst.sym_id == src.sym_id else 0.0)
            if num > 1e-12:
                row.append((dst.sym_id, num / denom))
        total_p = sum(p for _, p in row)
        if abs(total_p - 1.0) > 1e-11:
            raise ValueError(f"Bucket val_trans not normalized: {total_p}")
        out[src.sym_id] = tuple(row)
    return out


def _build_unified_classes(
    target: UnifiedTarget,
) -> Tuple[List[UnifiedAffixClass], Dict[str, UnifiedAffixClass], Dict[int, BucketSym]]:
    """Compress the 9 official affixes into exact equivalence classes with 3-weight tier buckets."""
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

        t_min = max(1, min(15, int(tiers_map.get(code, 1)))) if (is_des or is_req) else 1
        sig = (is_req, is_forb, is_des, sw, bw, t_min)
        groups.setdefault(sig, []).append(code)

    classes: List[UnifiedAffixClass] = []
    code_to_cls: Dict[str, UnifiedAffixClass] = {}
    sym_info: Dict[int, BucketSym] = {}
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

        syms, ov_sym, high_cnt, next_sym = _build_class_buckets(cls_id, t_min, next_sym)
        val_trans = _build_bucket_val_trans(syms)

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
            syms=syms,
            overload_sym=ov_sym,
            high_bucket_count=high_cnt,
            val_trans=val_trans,
        )
        classes.append(cls)
        for c in codes:
            code_to_cls[c] = cls
        for b in syms:
            sym_info[b.sym_id] = b

    return classes, code_to_cls, sym_info


class UnifiedMDPSolver:
    """Exact 3-weight-bucket joint MDP solver for NIKKE T10 Change Effects + Reset Values."""

    def __init__(self, target: UnifiedTarget, cost: CostConfig):
        self.target = target
        self.cost = cost
        self.classes, self.code_to_cls, self.sym_info = _build_unified_classes(target)
        self.cls_by_id: Dict[int, UnifiedAffixClass] = {c.cls_id: c for c in self.classes}
        self.req_classes = [c for c in self.classes if c.is_required]
        self.forb_cls_ids = {c.cls_id for c in self.classes if c.is_forbidden}
        self.has_tier_goals = any(len(c.syms) > 1 for c in self.classes)

        # Enumerate all valid 3-slot configurations (s0, s1, s2) using bucket sym IDs
        self.configs: List[Tuple[int, int, int]] = []
        self.config_to_idx: Dict[Tuple[int, int, int], int] = {}
        self._enumerate_configs()

        # Enumerate valid (cfg_idx, perm_mask) states
        self.states: List[Tuple[int, int]] = []
        self.state_to_idx: Dict[Tuple[int, int], int] = {}
        self.is_goal: List[bool] = []
        self._enumerate_states()

        # Precompute Change-Effects distributions keyed by locked_sig = (l0, l1, l2)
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
        self.configs.append((EMPTY_SYM, EMPTY_SYM, EMPTY_SYM))
        self.config_to_idx[(EMPTY_SYM, EMPTY_SYM, EMPTY_SYM)] = 0

        all_syms = list(self.sym_info.keys())
        mult = {c.cls_id: c.multiplicity for c in self.classes}
        sym_cls = {sid: b.cls_id for sid, b in self.sym_info.items()}

        for s0 in all_syms:
            c0 = sym_cls[s0]
            for s1 in [EMPTY_SYM] + all_syms:
                if s1 != EMPTY_SYM:
                    c1 = sym_cls[s1]
                    if c1 == c0 and mult[c0] < 2:
                        continue
                else:
                    c1 = 0
                for s2 in [EMPTY_SYM] + all_syms:
                    if s2 != EMPTY_SYM:
                        c2 = sym_cls[s2]
                        used = (1 if c0 == c2 else 0) + (1 if c1 == c2 else 0)
                        if used >= mult[c2]:
                            continue
                    cfg = (s0, s1, s2)
                    self.config_to_idx[cfg] = len(self.configs)
                    self.configs.append(cfg)

    def _check_goal(self, cfg: Tuple[int, int, int]) -> bool:
        if cfg == (EMPTY_SYM, EMPTY_SYM, EMPTY_SYM):
            return False

        for s in cfg:
            if s != EMPTY_SYM and self.sym_info[s].cls_id in self.forb_cls_ids:
                return False

        high_counts: Dict[int, int] = {}
        des_high_cnt = 0
        total_score = 0.0
        for s in cfg:
            if s == EMPTY_SYM:
                continue
            b = self.sym_info[s]
            if b.is_high:
                cid = b.cls_id
                high_counts[cid] = high_counts.get(cid, 0) + 1
                cls = self.cls_by_id[cid]
                if cls.is_desired:
                    des_high_cnt += 1
                    total_score += cls.score_weight

        for rc in self.req_classes:
            if high_counts.get(rc.cls_id, 0) < rc.multiplicity:
                return False

        if self.target.mode == "score":
            return total_score + 1e-9 >= self.target.min_score
        return des_high_cnt >= self.target.target_count

    def _enumerate_states(self) -> None:
        for cfg_idx, cfg in enumerate(self.configs):
            if cfg == (EMPTY_SYM, EMPTY_SYM, EMPTY_SYM):
                self.state_to_idx[(cfg_idx, 0)] = len(self.states)
                self.states.append((cfg_idx, 0))
                self.is_goal.append(False)
                continue

            goal = self._check_goal(cfg)
            for mask in range(8):
                if ((mask & 1) and cfg[0] == EMPTY_SYM) or ((mask & 2) and cfg[1] == EMPTY_SYM) or ((mask & 4) and cfg[2] == EMPTY_SYM):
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
                cid = self.sym_info[sym].cls_id
                base_used[cid] = base_used.get(cid, 0) + 1

        dist: Dict[Tuple[int, int, int], float] = {}

        def recurse(slot_idx: int, cur: List[int], used: Dict[int, int], prob: float) -> None:
            if prob <= 1e-18:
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
                    if len(c.syms) == 1:
                        cur[slot_idx] = c.syms[0].sym_id
                        recurse(slot_idx + 1, cur, used, p_cls)
                    elif is_initial_overload:
                        cur[slot_idx] = c.overload_sym
                        recurse(slot_idx + 1, cur, used, p_cls)
                    elif existing_code and existing_tier > 0 and existing_code in c.codes:
                        # Rule 2: if unlocked slot rolls the exact same affix at the same position,
                        # its value tier cannot match existing_tier (renormalized over remaining 14)
                        p_same = 1.0 / rem
                        src_sym = c.tier_to_sym(existing_tier)
                        excl_map = dict(c.val_trans[src_sym])
                        for b in c.syms:
                            p_b = p_same * excl_map.get(b.sym_id, 0.0) + (1.0 - p_same) * b.mass
                            if p_b > 1e-18:
                                cur[slot_idx] = b.sym_id
                                recurse(slot_idx + 1, cur, used, p_cls * p_b)
                    else:
                        for b in c.syms:
                            cur[slot_idx] = b.sym_id
                            recurse(slot_idx + 1, cur, used, p_cls * b.mass)
                    used[c.cls_id] -= 1

        recurse(0, [EMPTY_SYM, EMPTY_SYM, EMPTY_SYM], dict(base_used), 1.0)
        out = [(self.config_to_idx[cfg], p) for cfg, p in dist.items()]
        total_p = sum(p for _, p in out)
        if abs(total_p - 1.0) > 1e-9:
            raise ValueError(f"Effect distribution not normalized: sum={total_p}")
        return out

    def _build_effect_distributions(self) -> None:
        self.overload_dist = self._compute_eff_dist((-1, -1, -1), is_initial_overload=True)
        sigs = {(-1, -1, -1)}
        for cfg in self.configs:
            if cfg == (EMPTY_SYM, EMPTY_SYM, EMPTY_SYM):
                continue
            for total_mask in range(7):
                if bin(total_mask).count("1") > 2:
                    continue
                if ((total_mask & 1) and cfg[0] == EMPTY_SYM) or ((total_mask & 2) and cfg[1] == EMPTY_SYM) or ((total_mask & 4) and cfg[2] == EMPTY_SYM):
                    continue
                sigs.add((
                    cfg[0] if (total_mask & 1) else -1,
                    cfg[1] if (total_mask & 2) else -1,
                    cfg[2] if (total_mask & 4) else -1,
                ))

        for sig in sigs:
            self.eff_dists[sig] = self._compute_eff_dist(sig, is_initial_overload=False)

    def _reset_values_dist(
        self,
        cfg: Tuple[int, int, int],
        total_lock_mask: int,
        cur_tiers: Optional[Sequence[int]] = None,
    ) -> List[Tuple[int, float]]:
        """Exact distribution over resulting cfg_idx on Reset Values (Rule 2 per-slot non-repeat).

        Because each BucketSym represents tiers with identical per-tier weight (12% / 7% / 1%),
        this distribution is mathematically exact for all tiers T1-T15.
        """
        var_slots: List[Tuple[int, Tuple[Tuple[int, float], ...]]] = []
        for i in range(3):
            if (total_lock_mask & (1 << i)) or cfg[i] == EMPTY_SYM:
                continue
            b = self.sym_info[cfg[i]]
            cls = self.cls_by_id[b.cls_id]
            if len(cls.syms) > 1:
                src_sym = cls.tier_to_sym(int(cur_tiers[i])) if (cur_tiers and cur_tiers[i]) else b.sym_id
                var_slots.append((i, cls.val_trans[src_sym]))

        if not var_slots:
            return [(self.config_to_idx[cfg], 1.0)]

        out: List[Tuple[int, float]] = []
        n_var = len(var_slots)

        def rec(idx: int, cur: List[int], prob: float) -> None:
            if idx == n_var:
                if prob > 0.0:
                    out.append((self.config_to_idx[(cur[0], cur[1], cur[2])], prob))
                return
            slot_i, trans = var_slots[idx]
            for dst_sym, p in trans:
                cur[slot_i] = dst_sym
                rec(idx + 1, cur, prob * p)

        rec(0, list(cfg), 1.0)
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
        """Check whether at least one unlocked slot has a multi-bucket tier goal."""
        if not self.has_tier_goals:
            return False
        for i in range(3):
            if (total_lock_mask & (1 << i)) or cfg[i] == EMPTY_SYM:
                continue
            if len(self.cls_by_id[self.sym_info[cfg[i]].cls_id].syms) > 1:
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

        # 4. Standard Reset Values (keeping perm_mask)
        if k_perm < 3 and self._can_improve_via_reset_values(cfg, perm_mask):
            actions.append(("VAL_REROLL", 0))

        # 5. Temporary lock actions (Custom Lock) for BOTH Change Effects and Reset Values
        if self.cost.allow_temp_lock and self.cost.keys_per_stone > 0 and k_perm < 2:
            for temp_mask in range(1, 7):
                if temp_mask & perm_mask:
                    continue
                k_temp = bin(temp_mask).count("1")
                if k_perm + k_temp > 2:
                    continue
                if ((temp_mask & 1) and cfg[0] == EMPTY_SYM) or ((temp_mask & 2) and cfg[1] == EMPTY_SYM) or ((temp_mask & 4) and cfg[2] == EMPTY_SYM):
                    continue
                actions.append(("EFF_TEMP_REROLL", temp_mask))
                if self._can_improve_via_reset_values(cfg, perm_mask | temp_mask):
                    actions.append(("VAL_TEMP_REROLL", temp_mask))

        return actions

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
        state_to_idx = self.state_to_idx
        is_goal = self.is_goal

        # Precompile all transitions directly to integer dst_state_idx (zero dict lookups in VI!)
        # Action kind codes: 0=OVERLOAD, 1=PERM_UNLOCK, 2=PERM_LOCK, 3=VAL_REROLL, 4=VAL_TEMP_REROLL
        eff_groups_raw: Dict[Tuple[int, int, Tuple[int, int, int]], List[int]] = {}
        fast_actions: List[List[Tuple[int, int, float, object]]] = [[] for _ in range(n)]
        val_dist_cfg_cache: Dict[Tuple[int, int], List[Tuple[int, float]]] = {}

        ov_compiled = tuple((state_to_idx[(nc, 0)], p) for nc, p in self.overload_dist)

        for i in range(n):
            if is_goal[i]:
                continue
            ci, pm = self.states[i]
            cfg = self.configs[ci]
            if cfg == (EMPTY_SYM, EMPTY_SYM, EMPTY_SYM):
                fast_actions[i].append((0, 0, 1.0, ov_compiled))
                continue

            kp = bin(pm).count("1")
            for s in range(3):
                if pm & (1 << s):
                    bit = 1 << s
                    fast_actions[i].append((1, bit, 0.0, state_to_idx[(ci, pm & ~bit)]))

            if kp < 2:
                lc = self.cost.perm_lock_cost(kp)
                for s in range(3):
                    if not (pm & (1 << s)) and cfg[s] != EMPTY_SYM:
                        bit = 1 << s
                        fast_actions[i].append((2, bit, lc, state_to_idx[(ci, pm | bit)]))

            if kp < 3:
                sig = self._locked_sig(cfg, pm)
                eff_groups_raw.setdefault((pm, 0, sig), []).append(i)
                if self._can_improve_via_reset_values(cfg, pm):
                    ck = (ci, pm)
                    d = val_dist_cfg_cache.get(ck)
                    if d is None:
                        d = self._reset_values_dist(cfg, pm)
                        val_dist_cfg_cache[ck] = d
                    compiled = tuple((state_to_idx[(nc, pm)], p) for nc, p in d)
                    eq_c, _, _ = self.cost.roll_eq_cost(kp, 0)
                    fast_actions[i].append((3, 0, eq_c, compiled))

            if self.cost.allow_temp_lock and self.cost.keys_per_stone > 0 and kp < 2:
                for tm in range(1, 7):
                    if tm & pm:
                        continue
                    kt = bin(tm).count("1")
                    if kp + kt > 2:
                        continue
                    if ((tm & 1) and cfg[0] == EMPTY_SYM) or ((tm & 2) and cfg[1] == EMPTY_SYM) or ((tm & 4) and cfg[2] == EMPTY_SYM):
                        continue
                    tmask = pm | tm
                    sig = self._locked_sig(cfg, tmask)
                    eff_groups_raw.setdefault((pm, tm, sig), []).append(i)
                    if self._can_improve_via_reset_values(cfg, tmask):
                        ck = (ci, tmask)
                        d = val_dist_cfg_cache.get(ck)
                        if d is None:
                            d = self._reset_values_dist(cfg, tmask)
                            val_dist_cfg_cache[ck] = d
                        compiled = tuple((state_to_idx[(nc, pm)], p) for nc, p in d)
                        eq_c, _, _ = self.cost.roll_eq_cost(kp, kt)
                        fast_actions[i].append((4, tm, eq_c, compiled))

        eff_groups: List[Tuple[float, Tuple[str, int], Tuple[Tuple[int, float], ...], List[int]]] = []
        for (pm, tm, sig), st_list in eff_groups_raw.items():
            kp = bin(pm).count("1")
            kt = bin(tm).count("1")
            eq_c, _, _ = self.cost.roll_eq_cost(kp, kt)
            act = ("EFF_TEMP_REROLL", tm) if tm > 0 else ("EFF_REROLL", 0)
            compiled_dist = tuple((state_to_idx[(nc, pm)], p) for nc, p in self.eff_dists[sig])
            eff_groups.append((eq_c, act, compiled_dist, st_list))

        kind_names = ("OVERLOAD", "PERM_UNLOCK", "PERM_LOCK", "VAL_REROLL", "VAL_TEMP_REROLL")
        best_compiled: List[Optional[Tuple[int, float, object]]] = [None] * n
        bisect_left = bisect.bisect_left

        # Modified Policy Iteration + Locked-Slice Prefix-Sum Value Iteration
        for _ in range(100):
            max_diff = 0.0

            # Step A: EFF_REROLL / EFF_TEMP_REROLL slice sweeps
            for eq_c, act, cdist, st_list in eff_groups:
                items = [(V[dst], p) for dst, p in cdist]
                items.sort()
                vs = []
                pref_p = []
                pref_w = []
                cp = cw = 0.0
                for v_i, p_i in items:
                    vs.append(v_i)
                    cp += p_i
                    cw += p_i * v_i
                    pref_p.append(cp)
                    pref_w.append(cw)

                for i in st_list:
                    v_self = V[i]
                    pos = bisect_left(vs, v_self - 1e-11)
                    if pos > 0:
                        pb = pref_p[pos - 1]
                        if pb > 1e-15:
                            q = (eq_c + pref_w[pos - 1]) / pb
                            if q < v_self - 1e-11:
                                d = v_self - q
                                if d > max_diff:
                                    max_diff = d
                                V[i] = q
                                policy[i] = act
                                best_compiled[i] = None

            # Step B: Fast actions (OVERLOAD, PERM_UNLOCK, PERM_LOCK, VAL_REROLL, VAL_TEMP_REROLL)
            for i in range(n):
                if is_goal[i]:
                    continue
                v_self = V[i]
                best_q = v_self
                best_a = None
                for kind, param, cost_val, data in fast_actions[i]:
                    if kind == 1 or kind == 2:
                        q = cost_val + V[data]  # type: ignore[index]
                    elif kind == 0:
                        s = 0.0
                        for dst, p in data:  # type: ignore[union-attr]
                            s += p * V[dst]
                        q = cost_val + s
                    else:
                        pb = wb = 0.0
                        for dst, p in data:  # type: ignore[union-attr]
                            vn = V[dst]
                            if vn < v_self - 1e-11:
                                pb += p
                                wb += p * vn
                        q = (cost_val + wb) / pb if pb > 1e-15 else 1e9
                    if q < best_q - 1e-11:
                        best_q = q
                        best_a = (kind, param, cost_val, data)

                if best_a is not None:
                    d = v_self - best_q
                    if d > max_diff:
                        max_diff = d
                    V[i] = best_q
                    policy[i] = (kind_names[best_a[0]], best_a[1])
                    best_compiled[i] = (best_a[0], best_a[2], best_a[3])

            if max_diff < 1e-9:
                break

            # Step C: 4 quick Gauss-Seidel policy-eval sweeps on fast actions
            for _ in range(4):
                eval_diff = 0.0
                for i in range(n):
                    bc = best_compiled[i]
                    if bc is None:
                        continue
                    kind, cost_val, data = bc
                    v_self = V[i]
                    if kind == 1 or kind == 2:
                        q = cost_val + V[data]  # type: ignore[index]
                    elif kind == 0:
                        s = 0.0
                        for dst, p in data:  # type: ignore[union-attr]
                            s += p * V[dst]
                        q = cost_val + s
                    else:
                        pb = wb = 0.0
                        for dst, p in data:  # type: ignore[union-attr]
                            vn = V[dst]
                            if vn < v_self - 1e-11:
                                pb += p
                                wb += p * vn
                        if pb <= 1e-15:
                            continue
                        q = (cost_val + wb) / pb
                    if q < v_self - 1e-11:
                        d = v_self - q
                        if d > eval_diff:
                            eval_diff = d
                        V[i] = q
                if eval_diff < 1e-10:
                    break

        # Final clean greedy policy pass (ensures strict Bellman consistency across all actions)
        best_V = list(V)
        for i in range(n):
            if is_goal[i]:
                best_V[i] = 0.0
                policy[i] = ("STOP", 0)
                continue
            v_self = V[i]
            best_q = math.inf
            best_act = policy[i]
            for kind, param, cost_val, data in fast_actions[i]:
                if kind == 1 or kind == 2:
                    q = cost_val + V[data]  # type: ignore[index]
                elif kind == 0:
                    q = cost_val + sum(p * V[dst] for dst, p in data)  # type: ignore[union-attr]
                else:
                    pb = wb = 0.0
                    for dst, p in data:  # type: ignore[union-attr]
                        vn = V[dst]
                        if vn < v_self - 1e-10:
                            pb += p
                            wb += p * vn
                    q = (cost_val + wb) / pb if pb > 1e-15 else 1e9
                if q < best_q - 1e-10:
                    best_q = q
                    best_act = (kind_names[kind], param)
            best_V[i] = best_q
            policy[i] = best_act

        for eq_c, act, cdist, st_list in eff_groups:
            items = [(V[dst], p) for dst, p in cdist]
            items.sort()
            vs = []
            pref_p = []
            pref_w = []
            cp = cw = 0.0
            for v_i, p_i in items:
                vs.append(v_i)
                cp += p_i
                cw += p_i * v_i
                pref_p.append(cp)
                pref_w.append(cw)
            for i in st_list:
                v_self = V[i]
                pos = bisect_left(vs, v_self - 1e-10)
                if pos > 0 and pref_p[pos - 1] > 1e-15:
                    q = (eq_c + pref_w[pos - 1]) / pref_p[pos - 1]
                    if q < best_V[i] - 1e-10:
                        best_V[i] = q
                        policy[i] = act

        self.V = best_V
        self.policy = policy
        self._evaluate_metrics(val_dist_cfg_cache)

    def _evaluate_metrics(
        self, val_dist_cfg_cache: Dict[Tuple[int, int], List[Tuple[int, float]]]
    ) -> None:
        """Exact separate expected stones, keys, and roll counts under optimal policy."""
        n = len(self.states)
        S = [0.0] * n
        K = [0.0] * n
        R = [0.0] * n
        V = self.V
        state_to_idx = self.state_to_idx
        is_goal = self.is_goal

        # Precompile per-state policy transition for fast zero-dict-lookup Gauss-Seidel sweeps
        # Entry types:
        #   0: goal/stop
        #   1: (1, nxt_idx, add_s)  [PERM_UNLOCK / PERM_LOCK]
        #   2: (2, [(dst, p), ...]) [OVERLOAD]
        #   3: (3, roll_s, roll_k, p_b, [(dst, p), ...]) [ROLL with filtered improving transitions]
        compiled_pol: List[tuple] = [(0,)] * n
        for i in range(n):
            if is_goal[i]:
                continue
            at, param = self.policy[i]
            ci, pm = self.states[i]
            cfg = self.configs[ci]

            if at == "OVERLOAD":
                compiled_pol[i] = (2, tuple((state_to_idx[(nc, 0)], p) for nc, p in self.overload_dist))
            elif at == "PERM_UNLOCK":
                compiled_pol[i] = (1, state_to_idx[(ci, pm & ~param)], 0.0)
            elif at == "PERM_LOCK":
                kp = bin(pm).count("1")
                compiled_pol[i] = (1, state_to_idx[(ci, pm | param)], self.cost.perm_lock_cost(kp))
            elif at in ("EFF_REROLL", "EFF_TEMP_REROLL", "VAL_REROLL", "VAL_TEMP_REROLL"):
                kp = bin(pm).count("1")
                tm = param if at in ("EFF_TEMP_REROLL", "VAL_TEMP_REROLL") else 0
                kt = bin(tm).count("1")
                _, roll_s, roll_k = self.cost.roll_eq_cost(kp, kt)
                tmask = pm | tm
                if at in ("EFF_REROLL", "EFF_TEMP_REROLL"):
                    dist = self.eff_dists[self._locked_sig(cfg, tmask)]
                else:
                    dist = val_dist_cfg_cache.get((ci, tmask))
                    if dist is None:
                        dist = self._reset_values_dist(cfg, tmask)
                v_self = V[i]
                imp = []
                p_b = 0.0
                for nc, p in dist:
                    nxt = state_to_idx[(nc, pm)]
                    if V[nxt] < v_self - 1e-10:
                        p_b += p
                        imp.append((nxt, p))
                compiled_pol[i] = (3, roll_s, roll_k, p_b, tuple(imp))

        for _ in range(120):
            max_diff = 0.0
            for i in range(n):
                cp = compiled_pol[i]
                kind = cp[0]
                if kind == 0:
                    continue
                if kind == 1:
                    nxt, add_s = cp[1], cp[2]
                    ns = add_s + S[nxt]
                    nk = K[nxt]
                    nr = R[nxt]
                elif kind == 2:
                    ws = wk = wr = 0.0
                    for dst, p in cp[1]:
                        ws += p * S[dst]
                        wk += p * K[dst]
                        wr += p * R[dst]
                    ns = 1.0 + ws
                    nk = wk
                    nr = 1.0 + wr
                else:
                    roll_s, roll_k, p_b, imp = cp[1], cp[2], cp[3], cp[4]
                    if p_b <= 1e-15:
                        ns = nk = nr = math.inf
                    else:
                        ws = wk = wr = 0.0
                        for dst, p in imp:
                            ws += p * S[dst]
                            wk += p * K[dst]
                            wr += p * R[dst]
                        ns = (roll_s + ws) / p_b
                        nk = (roll_k + wk) / p_b
                        nr = (1.0 + wr) / p_b

                d = max(abs(S[i] - ns), abs(K[i] - nk), abs(R[i] - nr))
                if d > max_diff:
                    max_diff = d
                S[i], K[i], R[i] = ns, nk, nr
            if max_diff < 1e-8:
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
        """Map concrete 3-slot (affix, tier, lock) gear input to exact 3-bucket state index."""
        syms = []
        for i in range(3):
            code = slots[i] if i < len(slots) else None
            if not code or code not in AFFIXES:
                syms.append(EMPTY_SYM)
            else:
                cls = self.code_to_cls[code]
                t = int(tiers[i]) if i < len(tiers) and tiers[i] else 11
                syms.append(cls.tier_to_sym(t))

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
                "subtitle": f"词条种类已就位！本次耗 {rs:.0f} 蓝石头只重随等级(1~15级)，按下方指南应用或维持。",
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
        Follows PERM_LOCK / PERM_UNLOCK chains with strict cycle detection so neither
        lock->unlock nor unlock->lock can ever form a false shortcut.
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

        if at in ("PERM_LOCK", "PERM_UNLOCK"):
            visited_pm = {pm}
            cur_pm = pm
            cur_act = act
            total_lock_c = 0.0
            while cur_act[0] in ("PERM_LOCK", "PERM_UNLOCK"):
                if cur_act[0] == "PERM_LOCK":
                    total_lock_c += self.cost.perm_lock_cost(bin(cur_pm).count("1"))
                    cur_pm = cur_pm | cur_act[1]
                else:
                    cur_pm = cur_pm & ~cur_act[1]
                if cur_pm in visited_pm:
                    # Reject lock->unlock or unlock->lock cycle
                    return 1e9, 1e9, 0.0, 1e9, None
                visited_pm.add(cur_pm)
                nxt_state = self.state_to_idx[(cfg_idx, cur_pm)]
                cur_act = self.policy[nxt_state]

            nxt_state = self.state_to_idx[(cfg_idx, cur_pm)]
            if cur_act[0] in ("VAL_REROLL", "VAL_TEMP_REROLL", "EFF_REROLL", "EFF_TEMP_REROLL"):
                ne, ns, nk, nr, _ = self._eval_exact_from_concrete(nxt_state, cur_act, slots, tiers)
                return total_lock_c + ne, total_lock_c + ns, nk, nr, None
            return (
                total_lock_c + self.V[nxt_state],
                total_lock_c + self.exp_stones[nxt_state],
                self.exp_keys[nxt_state],
                self.exp_rolls[nxt_state],
                None,
            )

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

        lock_verdict = self._build_lock_verdict(state_idx, slots, tiers, locks, available_keys)
        keep_apply = self._build_keep_apply_guide(state_idx, best_act, slots, tiers)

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

        q_free_eff = self._eval_exact_from_concrete(state_idx, ("EFF_REROLL", 0), slots, tiers)[0]
        q_free_val = (
            self._eval_exact_from_concrete(state_idx, ("VAL_REROLL", 0), slots, tiers)[0]
            if self._can_improve_via_reset_values(cfg, pm)
            else math.inf
        )
        q_free = min(q_free_eff, q_free_val)

        candidates = []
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
                        b = self.sym_info[s]
                        cls = self.cls_by_id[b.cls_id]
                        if not cls.is_desired and not cls.is_required:
                            if cls.is_forbidden:
                                pills.append({"slot": slot_i + 1, "text": "避雷", "style": "danger"})
                                sig_parts.append("FORB")
                            else:
                                pills.append({"slot": slot_i + 1, "text": "其他", "style": "junk"})
                                sig_parts.append("OTHER")
                        else:
                            short = "/".join(AFFIXES[c]["short"] for c in cls.codes)
                            if len(cls.syms) == 1:
                                pills.append({"slot": slot_i + 1, "text": f"{short} ✓", "style": "ok"})
                                sig_parts.append(f"OK:{cls.cls_id}")
                            elif b.is_high:
                                lbl = (
                                    f"{short}≥T{cls.target_tier} ✓"
                                    if cls.high_bucket_count == 1
                                    else f"{short} {b.label_range} ✓"
                                )
                                pills.append({"slot": slot_i + 1, "text": lbl, "style": "ok"})
                                sig_parts.append(f"H:{s}")
                            else:
                                # Detect Rule-2 intentional downgrade (higher exclusion weight bucket!)
                                is_downgrade = False
                                if op_mode == "VAL" and cfg[slot_i] != EMPTY_SYM:
                                    cur_b = self.sym_info[cfg[slot_i]]
                                    if cur_b.cls_id == b.cls_id and not cur_b.is_high and b.tier_prob > cur_b.tier_prob:
                                        is_downgrade = True
                                if is_downgrade:
                                    lbl = f"{short} {b.label_range} (降档提率)"
                                    pills.append({"slot": slot_i + 1, "text": lbl, "style": "downgrade"})
                                    sig_parts.append(f"D:{s}")
                                else:
                                    lbl = f"{short} {b.label_range}"
                                    pills.append({"slot": slot_i + 1, "text": lbl, "style": "low"})
                                    sig_parts.append(f"L:{s}")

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


@lru_cache(maxsize=32)
def _get_cached_unified_solver(target_key: tuple, cost: CostConfig) -> UnifiedMDPSolver:
    mode, req, des, target_count, tiers_t, wts_t, min_score, forb = target_key
    tgt = UnifiedTarget(
        mode=mode,
        required=req,
        desired=des,
        target_count=target_count,
        target_tiers=dict(tiers_t),
        weights=dict(wts_t) if wts_t else None,
        min_score=min_score,
        forbidden=forb,
    )
    return UnifiedMDPSolver(tgt, cost)


def solve_unified_comparison(
    slots: Sequence[Optional[str]],
    tiers: Sequence[int],
    locks: Sequence[bool],
    target: UnifiedTarget,
    cost: CostConfig,
    available_keys: Optional[int] = None,
) -> dict:
    """Solve unified Effects+Values MDP with Custom Locks enabled vs Pure Blue Stones (cached)."""
    t_key = target.cache_key()
    solver_full = _get_cached_unified_solver(t_key, cost)
    res_full = solver_full.analyze_state(slots, tiers, locks, available_keys=available_keys)
    if not res_full.get("feasible"):
        return res_full

    if not cost.allow_temp_lock:
        res_stone = res_full
    else:
        stone_cost = CostConfig(
            perm_lock_1_stones=cost.perm_lock_1_stones,
            perm_lock_2_stones=cost.perm_lock_2_stones,
            keys_per_stone=cost.keys_per_stone,
            allow_temp_lock=False,
            temp_lock_adds_roll_stone=cost.temp_lock_adds_roll_stone,
        )
        solver_stone = _get_cached_unified_solver(t_key, stone_cost)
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
