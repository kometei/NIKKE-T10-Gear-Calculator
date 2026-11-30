"""Exact MDP Solver for NIKKE T10 Overload Gear Effect Type Rerolling (变更效果).

Uses exact equivalence-class state compression (zero approximation), exact
weighted-without-replacement transitions, Keep-vs-Apply self-loop elimination,
and supports both Permanent Locks (Custom Modules) and Temporary Locks (Custom Locks).
"""

from __future__ import annotations
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple
from functools import lru_cache
import math

from .constants import AFFIXES, AFFIX_ORDER, SLOT_PROBS, CostConfig

EMPTY = 0  # Symbol ID for an empty slot


@dataclass(frozen=True)
class AffixClass:
    sym_id: int
    label: str
    codes: Tuple[str, ...]
    multiplicity: int
    base_weight: int
    is_required: bool
    is_desired: bool
    score_weight: float


@dataclass
class EffectTarget:
    mode: str = "count"  # "count" or "score"
    required: Tuple[str, ...] = ()
    desired: Tuple[str, ...] = ("ELEM", "ATK", "AMMO")
    target_count: int = 2
    weights: Optional[Dict[str, float]] = None
    min_score: float = 2.0
    forbidden: Tuple[str, ...] = ()  # e.g. AMMO for Summer Anis!


def _build_classes(target: EffectTarget) -> Tuple[List[AffixClass], Dict[str, int]]:
    """Group the 9 official affixes into exact equivalence classes."""
    req_set = set(target.required)
    des_set = set(target.desired) | req_set
    forb_set = set(target.forbidden)
    weights_map = target.weights or {}

    groups: Dict[tuple, List[str]] = {}
    for code in AFFIX_ORDER:
        bw = AFFIXES[code]["weight"]
        is_req = code in req_set
        is_forb = code in forb_set
        if target.mode == "score":
            sw = round(float(weights_map.get(code, 0.0)), 4)
            is_des = sw > 0
            sig = (is_req, is_forb, sw, bw)
        else:
            is_des = (code in des_set) and not is_forb
            sw = 1.0 if is_des else 0.0
            sig = (is_req, is_forb, is_des, bw)
        groups.setdefault(sig, []).append(code)

    classes: List[AffixClass] = []
    code_to_sym: Dict[str, int] = {}
    for idx, (sig, codes) in enumerate(groups.items(), start=1):
        bw = AFFIXES[codes[0]]["weight"]
        is_req = codes[0] in req_set
        is_forb = codes[0] in forb_set
        if target.mode == "score":
            sw = round(float(weights_map.get(codes[0], 0.0)), 4)
            is_des = sw > 0
        else:
            is_des = (codes[0] in des_set) and not is_forb
            sw = 1.0 if is_des else 0.0

        short_names = "/".join(AFFIXES[c]["short"] for c in codes)
        if is_forb:
            label = f"避雷({short_names})"
        elif is_req:
            label = f"必选({short_names})"
        elif is_des:
            label = f"有效({short_names})"
        else:
            label = f"无效({bw}%)"

        cls = AffixClass(
            sym_id=idx,
            label=label,
            codes=tuple(codes),
            multiplicity=len(codes),
            base_weight=bw,
            is_required=is_req,
            is_desired=is_des,
            score_weight=sw,
        )
        classes.append(cls)
        for c in codes:
            code_to_sym[c] = idx

    return classes, code_to_sym


class EffectsMDPSolver:
    """Exact MDP solver for single-piece T10 Change Effects optimization."""

    def __init__(self, target: EffectTarget, cost: CostConfig):
        self.target = target
        self.cost = cost
        self.classes, self.code_to_sym = _build_classes(target)
        self.cls_by_id: Dict[int, AffixClass] = {c.sym_id: c for c in self.classes}
        self.forb_syms = {
            self.code_to_sym[c] for c in target.forbidden if c in self.code_to_sym
        }
        self.req_classes = [c for c in self.classes if c.is_required]

        # Enumerate all valid 3-slot configurations (s0, s1, s2)
        # Note: s0 == EMPTY only represents an un-overloaded T9M piece (all 3 empty)
        self.configs: List[Tuple[int, int, int]] = []
        self.config_to_idx: Dict[Tuple[int, int, int], int] = {}
        self._enumerate_configs()

        # Enumerate valid (cfg_idx, perm_mask) states
        self.states: List[Tuple[int, int]] = []
        self.state_to_idx: Dict[Tuple[int, int], int] = {}
        self.is_goal: List[bool] = []
        self._enumerate_states()

        # Precompute roll transition distributions keyed by locked_sig = (l0, l1, l2)
        # where li is sym_id (>=1) if locked, or -1 if unlocked.
        self.roll_dists: Dict[Tuple[int, int, int], List[Tuple[int, float]]] = {}
        self._build_roll_distributions()

        # Solve MDP
        self.V: List[float] = []
        self.policy: List[Tuple[str, int]] = []  # (action_type, param)
        self.exp_stones: List[float] = []
        self.exp_keys: List[float] = []
        self.exp_rolls: List[float] = []
        self._solve()

    def _enumerate_configs(self) -> None:
        # Un-overloaded starting state (0, 0, 0)
        self.configs.append((EMPTY, EMPTY, EMPTY))
        self.config_to_idx[(EMPTY, EMPTY, EMPTY)] = 0

        sym_ids = [c.sym_id for c in self.classes]
        mult = {c.sym_id: c.multiplicity for c in self.classes}

        for s0 in sym_ids:
            # Slot 1 is always populated on T10
            for s1 in [EMPTY] + sym_ids:
                if s1 != EMPTY and s1 == s0 and mult[s0] < 2:
                    continue
                for s2 in [EMPTY] + sym_ids:
                    if s2 != EMPTY:
                        used = (1 if s0 == s2 else 0) + (1 if s1 == s2 else 0)
                        if used >= mult[s2]:
                            continue
                    cfg = (s0, s1, s2)
                    self.config_to_idx[cfg] = len(self.configs)
                    self.configs.append(cfg)

    def _check_goal(self, cfg: Tuple[int, int, int]) -> bool:
        if cfg == (EMPTY, EMPTY, EMPTY):
            return False
        counts: Dict[int, int] = {}
        for s in cfg:
            if s != EMPTY:
                counts[s] = counts.get(s, 0) + 1

        # Forbidden affix check (e.g. Max Ammo for Summer Anis)
        for fs in self.forb_syms:
            if counts.get(fs, 0) > 0:
                return False

        # All required affixes must be present (count == multiplicity for each req class)
        for rc in self.req_classes:
            if counts.get(rc.sym_id, 0) < rc.multiplicity:
                return False

        if self.target.mode == "score":
            total_score = sum(
                self.cls_by_id[s].score_weight for s in cfg if s != EMPTY
            )
            return total_score + 1e-9 >= self.target.min_score
        else:
            des_count = sum(
                1 for s in cfg if s != EMPTY and self.cls_by_id[s].is_desired
            )
            return des_count >= self.target.target_count

    def _enumerate_states(self) -> None:
        for cfg_idx, cfg in enumerate(self.configs):
            goal = self._check_goal(cfg)
            if cfg == (EMPTY, EMPTY, EMPTY):
                self.state_to_idx[(cfg_idx, 0)] = len(self.states)
                self.states.append((cfg_idx, 0))
                self.is_goal.append(False)
                continue

            # Valid permanent lock masks: only non-empty slots can be locked, at most 2 locked
            # (allow 3-locked only as a convenience input state if user enters all 3 locked)
            for mask in range(8):
                # Cannot lock an empty slot
                valid = True
                for i in range(3):
                    if (mask & (1 << i)) and cfg[i] == EMPTY:
                        valid = False
                        break
                if not valid:
                    continue
                self.state_to_idx[(cfg_idx, mask)] = len(self.states)
                self.states.append((cfg_idx, mask))
                self.is_goal.append(goal)

    def _compute_roll_dist(self, locked_sig: Tuple[int, int, int]) -> List[Tuple[int, float]]:
        """Compute exact distribution over resulting cfg_idx given locked slots (-1 = unlocked)."""
        base_used: Dict[int, int] = {}
        for v in locked_sig:
            if v > 0:
                base_used[v] = base_used.get(v, 0) + 1

        # Recursive draw across slots 0, 1, 2
        dist: Dict[Tuple[int, int, int], float] = {}

        def recurse(slot_idx: int, cur_slots: List[int], used: Dict[int, int], prob: float) -> None:
            if prob <= 0.0:
                return
            if slot_idx == 3:
                key = (cur_slots[0], cur_slots[1], cur_slots[2])
                dist[key] = dist.get(key, 0.0) + prob
                return

            if locked_sig[slot_idx] > 0:
                cur_slots[slot_idx] = locked_sig[slot_idx]
                recurse(slot_idx + 1, cur_slots, used, prob)
                return

            p_appear = SLOT_PROBS[slot_idx]
            # Branch 1: slot stays empty
            if p_appear < 1.0:
                cur_slots[slot_idx] = EMPTY
                recurse(slot_idx + 1, cur_slots, used, prob * (1.0 - p_appear))

            # Branch 2: slot appears -> weighted draw without replacement
            total_w = 0
            avail: List[Tuple[int, int]] = []
            for c in self.classes:
                rem = c.multiplicity - used.get(c.sym_id, 0)
                if rem > 0:
                    w = rem * c.base_weight
                    avail.append((c.sym_id, w))
                    total_w += w

            if total_w > 0:
                for sid, w in avail:
                    cur_slots[slot_idx] = sid
                    used[sid] = used.get(sid, 0) + 1
                    recurse(slot_idx + 1, cur_slots, used, prob * p_appear * (w / total_w))
                    used[sid] -= 1

        recurse(0, [EMPTY, EMPTY, EMPTY], dict(base_used), 1.0)
        out = [(self.config_to_idx[cfg], p) for cfg, p in dist.items()]
        total_p = sum(p for _, p in out)
        if abs(total_p - 1.0) > 1e-9:
            raise ValueError(f"Roll distribution not normalized: sum={total_p}")
        return out

    def _build_roll_distributions(self) -> None:
        # Collect all unique locked_sig tuples needed by any roll action
        sigs = set()
        sigs.add((-1, -1, -1))
        for cfg in self.configs:
            if cfg == (EMPTY, EMPTY, EMPTY):
                continue
            for total_mask in range(7):  # 0..6 (at most 2 lines locked when rolling)
                if bin(total_mask).count("1") > 2:
                    continue
                ok = True
                sig = []
                for i in range(3):
                    if total_mask & (1 << i):
                        if cfg[i] == EMPTY:
                            ok = False
                            break
                        sig.append(cfg[i])
                    else:
                        sig.append(-1)
                if ok:
                    sigs.add(tuple(sig))

        for sig in sigs:
            self.roll_dists[sig] = self._compute_roll_dist(sig)

    def _locked_sig(self, cfg: Tuple[int, int, int], total_mask: int) -> Tuple[int, int, int]:
        return (
            cfg[0] if (total_mask & 1) else -1,
            cfg[1] if (total_mask & 2) else -1,
            cfg[2] if (total_mask & 4) else -1,
        )

    def _legal_actions(self, state_idx: int) -> List[Tuple[str, int]]:
        """List all legal actions at state_idx."""
        if self.is_goal[state_idx]:
            return [("STOP", 0)]

        cfg_idx, perm_mask = self.states[state_idx]
        cfg = self.configs[cfg_idx]

        # Special case: un-overloaded T9M piece
        if cfg == (EMPTY, EMPTY, EMPTY):
            return [("OVERLOAD", 0)]

        actions: List[Tuple[str, int]] = []
        k_perm = bin(perm_mask).count("1")

        # 1. Permanent unlock actions (cost 0)
        for i in range(3):
            if perm_mask & (1 << i):
                actions.append(("PERM_UNLOCK", 1 << i))

        # 2. Permanent lock actions (up to 2 permanent locks)
        if k_perm < 2:
            for i in range(3):
                if not (perm_mask & (1 << i)) and cfg[i] != EMPTY:
                    actions.append(("PERM_LOCK", 1 << i))

        # 3. Standard reroll keeping current perm_mask (only if < 3 locked)
        if k_perm < 3:
            actions.append(("REROLL", 0))

        # 4. Temporary lock reroll actions (Custom Lock)
        if self.cost.allow_temp_lock and self.cost.keys_per_stone > 0 and k_perm < 2:
            for temp_mask in range(1, 7):
                if temp_mask & perm_mask:
                    continue
                k_temp = bin(temp_mask).count("1")
                if k_perm + k_temp > 2:
                    continue
                # Every temp-locked slot must be non-empty
                ok = True
                for i in range(3):
                    if (temp_mask & (1 << i)) and cfg[i] == EMPTY:
                        ok = False
                        break
                if ok:
                    actions.append(("TEMP_REROLL", temp_mask))

        return actions

    def _eval_action(
        self,
        state_idx: int,
        action: Tuple[str, int],
        V: List[float],
    ) -> float:
        """Exact Q-value with algebraic self-loop elimination for Keep-vs-Apply."""
        act_type, param = action
        cfg_idx, perm_mask = self.states[state_idx]
        cfg = self.configs[cfg_idx]

        if act_type == "STOP":
            return 0.0

        if act_type == "OVERLOAD":
            dist = self.roll_dists[(-1, -1, -1)]
            return 1.0 + sum(p * V[self.state_to_idx[(nxt_cfg, 0)]] for nxt_cfg, p in dist)

        if act_type == "PERM_UNLOCK":
            nxt_idx = self.state_to_idx[(cfg_idx, perm_mask & ~param)]
            return V[nxt_idx]

        if act_type == "PERM_LOCK":
            k_perm = bin(perm_mask).count("1")
            nxt_idx = self.state_to_idx[(cfg_idx, perm_mask | param)]
            return self.cost.perm_lock_cost(k_perm) + V[nxt_idx]

        # REROLL or TEMP_REROLL
        k_perm = bin(perm_mask).count("1")
        temp_mask = param if act_type == "TEMP_REROLL" else 0
        k_temp = bin(temp_mask).count("1")
        eq_cost, _, _ = self.cost.roll_eq_cost(k_perm, k_temp)

        total_mask = perm_mask | temp_mask
        sig = self._locked_sig(cfg, total_mask)
        dist = self.roll_dists[sig]

        v_self = V[state_idx]
        p_better = 0.0
        weighted_better = 0.0
        for nxt_cfg, p in dist:
            # After roll, temp locks auto-release; permanent locks persist!
            nxt_idx = self.state_to_idx[(nxt_cfg, perm_mask)]
            vn = V[nxt_idx]
            if vn < v_self - 1e-12:
                p_better += p
                weighted_better += p * vn

        if p_better <= 1e-15:
            return 1e9
        return (eq_cost + weighted_better) / p_better

    def _solve(self) -> None:
        n = len(self.states)
        # Initialize: 0 for goal states, large finite upper bound for others
        V = [0.0 if self.is_goal[i] else 1e6 for i in range(n)]
        policy: List[Tuple[str, int]] = [("STOP", 0)] * n

        # Pre-cache legal actions per state
        legal = [self._legal_actions(i) for i in range(n)]

        # Check feasibility: is any goal state reachable?
        if not any(self.is_goal):
            self.V = [math.inf] * n
            self.policy = [("IMPOSSIBLE", 0)] * n
            self.exp_stones = [math.inf] * n
            self.exp_keys = [math.inf] * n
            self.exp_rolls = [math.inf] * n
            return

        # Fast Gauss-Seidel Value Iteration with self-loop elimination
        for _ in range(120):
            max_diff = 0.0
            for i in range(n):
                if self.is_goal[i]:
                    V[i] = 0.0
                    policy[i] = ("STOP", 0)
                    continue
                best_q = V[i]
                best_act = policy[i]
                # Evaluate all actions; slightly prefer simpler action on exact tie
                for act in legal[i]:
                    q = self._eval_action(i, act, V)
                    if q < best_q - 1e-11:
                        best_q = q
                        best_act = act
                if best_q < 1e6:
                    diff = abs(V[i] - best_q)
                    if diff > max_diff:
                        max_diff = diff
                    V[i] = best_q
                    policy[i] = best_act
            if max_diff < 1e-9:
                break

        # Final clean greedy policy pass using converged V
        for i in range(n):
            if self.is_goal[i]:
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
        """Compute exact separate expected stones, keys, and roll counts under optimal policy."""
        n = len(self.states)
        S = [0.0] * n
        K = [0.0] * n
        R = [0.0] * n

        for _ in range(80):
            max_diff = 0.0
            for i in range(n):
                if self.is_goal[i]:
                    continue
                act_type, param = self.policy[i]
                cfg_idx, perm_mask = self.states[i]
                cfg = self.configs[cfg_idx]

                if act_type == "OVERLOAD":
                    dist = self.roll_dists[(-1, -1, -1)]
                    ns = 1.0 + sum(p * S[self.state_to_idx[(nc, 0)]] for nc, p in dist)
                    nk = sum(p * K[self.state_to_idx[(nc, 0)]] for nc, p in dist)
                    nr = 1.0 + sum(p * R[self.state_to_idx[(nc, 0)]] for nc, p in dist)
                elif act_type == "PERM_UNLOCK":
                    nxt = self.state_to_idx[(cfg_idx, perm_mask & ~param)]
                    ns, nk, nr = S[nxt], K[nxt], R[nxt]
                elif act_type == "PERM_LOCK":
                    k_perm = bin(perm_mask).count("1")
                    nxt = self.state_to_idx[(cfg_idx, perm_mask | param)]
                    ns = self.cost.perm_lock_cost(k_perm) + S[nxt]
                    nk = K[nxt]
                    nr = R[nxt]
                elif act_type in ("REROLL", "TEMP_REROLL"):
                    k_perm = bin(perm_mask).count("1")
                    temp_mask = param if act_type == "TEMP_REROLL" else 0
                    k_temp = bin(temp_mask).count("1")
                    _, roll_s, roll_k = self.cost.roll_eq_cost(k_perm, k_temp)
                    sig = self._locked_sig(cfg, perm_mask | temp_mask)
                    dist = self.roll_dists[sig]
                    v_self = self.V[i]
                    p_better = 0.0
                    ws = wk = wr = 0.0
                    for nc, p in dist:
                        nxt = self.state_to_idx[(nc, perm_mask)]
                        if self.V[nxt] < v_self - 1e-10:
                            p_better += p
                            ws += p * S[nxt]
                            wk += p * K[nxt]
                            wr += p * R[nxt]
                    if p_better <= 1e-15:
                        ns = nk = nr = math.inf
                    else:
                        ns = (roll_s + ws) / p_better
                        nk = (roll_k + wk) / p_better
                        nr = (1.0 + wr) / p_better
                else:
                    ns = nk = nr = 0.0

                diff = max(abs(S[i] - ns), abs(K[i] - nk), abs(R[i] - nr))
                if diff > max_diff:
                    max_diff = diff
                S[i], K[i], R[i] = ns, nk, nr
            if max_diff < 1e-8:
                break

        self.exp_stones = S
        self.exp_keys = K
        self.exp_rolls = R

    def encode_gear(
        self, slots: Sequence[Optional[str]], locks: Sequence[bool]
    ) -> int:
        """Map concrete 3-slot gear input to exact state index."""
        syms = [
            self.code_to_sym[s] if (s and s in self.code_to_sym) else EMPTY
            for s in slots
        ]
        # If slot 0 is empty, treat as un-overloaded T9M
        if syms[0] == EMPTY:
            return self.state_to_idx[(0, 0)]
        mask = 0
        for i in range(3):
            if locks[i] and syms[i] != EMPTY:
                mask |= (1 << i)
        cfg = (syms[0], syms[1], syms[2])
        return self.state_to_idx[(self.config_to_idx[cfg], mask)]

    def format_action(
        self,
        action: Tuple[str, int],
        slots: Sequence[Optional[str]],
        locks: Sequence[bool],
    ) -> dict:
        act_type, param = action
        slot_names = []
        for i in range(3):
            if param & (1 << i):
                sname = AFFIXES[slots[i]]["short"] if slots[i] in AFFIXES else "空"
                slot_names.append(f"{i+1}号位({sname})")

        k_perm = sum(1 for x in locks if x)

        if act_type == "STOP":
            return {
                "type": "STOP",
                "param": 0,
                "title": "已达成目标，立刻收手！",
                "subtitle": "当前词条已满足你的毕业条件，无需再消耗蓝石头。",
                "badge": "毕业收手",
                "badge_style": "success",
            }
        if act_type == "OVERLOAD":
            return {
                "type": "OVERLOAD",
                "param": 0,
                "title": "晋升为 T10 企业装备",
                "subtitle": "消耗 1 蓝石头开启 T10（初始固定 11 档）。",
                "badge": "首次晋升",
                "badge_style": "info",
            }
        if act_type == "PERM_UNLOCK":
            return {
                "type": "PERM_UNLOCK",
                "param": param,
                "title": f"先解锁 {' + '.join(slot_names)}",
                "subtitle": "当前锁住该词条反而拖慢毕业期望（解锁免费，之后按更优策略洗练）。",
                "badge": "建议解锁",
                "badge_style": "warn",
            }
        if act_type == "PERM_LOCK":
            cost_s = self.cost.perm_lock_cost(k_perm)
            return {
                "type": "PERM_LOCK",
                "param": param,
                "title": f"用蓝石头永久锁定 {' + '.join(slot_names)}",
                "subtitle": f"一次性投入 {cost_s:.0f} 蓝石头永久锁，后续每次洗练消耗 {k_perm + 2} 蓝石头。",
                "badge": "蓝石头永久锁",
                "badge_style": "primary",
            }
        if act_type == "TEMP_REROLL":
            k_temp = bin(param).count("1")
            _, rs, rk = self.cost.roll_eq_cost(k_perm, k_temp)
            return {
                "type": "TEMP_REROLL",
                "param": param,
                "title": f"用自订密钥临时锁 {' + '.join(slot_names)} 后洗练",
                "subtitle": f"本次消耗 {rk:.0f} 自订密钥 + {rs:.0f} 蓝石头（洗完自动解锁，比永久锁更省）。",
                "badge": "自订密钥临时锁",
                "badge_style": "accent",
            }
        # REROLL
        _, rs, _ = self.cost.roll_eq_cost(k_perm, 0)
        if k_perm == 0:
            return {
                "type": "REROLL",
                "param": 0,
                "title": "不锁直接裸洗（变更效果）",
                "subtitle": f"每次仅耗 {rs:.0f} 蓝石头，继续搏高概率/3号位有效词条。",
                "badge": "裸洗",
                "badge_style": "neutral",
            }
        else:
            locked_desc = [
                f"{i+1}号位({AFFIXES[slots[i]]['short']})"
                for i in range(3) if locks[i] and slots[i] in AFFIXES
            ]
            return {
                "type": "REROLL",
                "param": 0,
                "title": f"保持 {' + '.join(locked_desc)} 锁定，直接洗练",
                "subtitle": f"当前 {k_perm} 条永久锁，本次变更效果消耗 {rs:.0f} 蓝石头。",
                "badge": "带锁洗练",
                "badge_style": "primary",
            }

    def analyze_state(
        self,
        slots: Sequence[Optional[str]],
        locks: Sequence[bool],
        available_keys: Optional[int] = None,
    ) -> dict:
        """Return full decision analysis for a concrete gear state."""
        state_idx = self.encode_gear(slots, locks)
        cfg_idx, perm_mask = self.states[state_idx]
        cfg = self.configs[cfg_idx]
        k_perm = bin(perm_mask).count("1")

        if math.isinf(self.V[state_idx]):
            return {
                "feasible": False,
                "error": "当前目标配置无法达成（请检查必选词条数量是否超过3条，或与避雷词条冲突）。",
            }

        best_act = self.policy[state_idx]
        best_v = self.V[state_idx]

        # Evaluate EVERY legal action from current state
        legal = self._legal_actions(state_idx)
        action_rows = []
        for act in legal:
            q = self._eval_action(state_idx, act, self.V)
            if q >= 1e8:
                continue
            fmt = self.format_action(act, slots, locks)
            # Compute immediate next-roll improvement probability for roll actions
            improve_p = None
            exp_rolls_step = None
            if act[0] in ("REROLL", "TEMP_REROLL"):
                temp_mask = act[1] if act[0] == "TEMP_REROLL" else 0
                sig = self._locked_sig(cfg, perm_mask | temp_mask)
                dist = self.roll_dists[sig]
                p_b = sum(
                    p for nc, p in dist
                    if self.V[self.state_to_idx[(nc, perm_mask)]] < self.V[state_idx] - 1e-10
                )
                improve_p = round(p_b * 100, 2)
                exp_rolls_step = round(1.0 / p_b, 2) if p_b > 1e-9 else None
            elif act[0] == "PERM_LOCK":
                # Expected rolls after permanently locking this line
                nxt_idx = self.state_to_idx[(cfg_idx, perm_mask | act[1])]
                exp_rolls_step = round(self.exp_rolls[nxt_idx], 2)

            action_rows.append({
                **fmt,
                "eq_cost": round(q, 2),
                "delta": round(q - best_v, 2),
                "improve_prob": improve_p,
                "exp_rolls_from_here": exp_rolls_step,
                "is_best": (act == best_act),
            })

        action_rows.sort(key=lambda r: (r["eq_cost"], 0 if r["is_best"] else 1))

        # Head-to-head Permanent Lock vs Temporary Lock verdict!
        lock_verdict = self._build_lock_verdict(state_idx, slots, locks, available_keys)

        # Keep-vs-Apply guide for the recommended roll action
        keep_apply = self._build_keep_apply_guide(state_idx, best_act)

        return {
            "feasible": True,
            "is_goal": self.is_goal[state_idx],
            "best_action": self.format_action(best_act, slots, locks),
            "expected": {
                "eq_stones": round(best_v, 2),
                "stones": round(self.exp_stones[state_idx], 2),
                "keys": round(self.exp_keys[state_idx], 1),
                "rolls": round(self.exp_rolls[state_idx], 2),
            },
            "actions": action_rows,
            "lock_verdict": lock_verdict,
            "keep_apply": keep_apply,
        }

    def _build_lock_verdict(
        self,
        state_idx: int,
        slots: Sequence[Optional[str]],
        locks: Sequence[bool],
        available_keys: Optional[int],
    ) -> Optional[dict]:
        """Compare Permanent Lock (Blue Stone) vs Temporary Lock (Custom Lock) explicitly."""
        if self.is_goal[state_idx]:
            return None
        cfg_idx, perm_mask = self.states[state_idx]
        cfg = self.configs[cfg_idx]
        if cfg == (EMPTY, EMPTY, EMPTY):
            return None

        k_perm = bin(perm_mask).count("1")
        if k_perm >= 2:
            return {
                "applicable": False,
                "headline": "当前已永久锁定 2 条词条",
                "detail": "最多只能同时锁定 2 条词条；当前直接洗练剩下一条，或先解锁低价值词条。",
            }

        # Find best single-line candidate to lock among unlocked non-empty slots
        candidates = []
        for i in range(3):
            if (perm_mask & (1 << i)) or cfg[i] == EMPTY:
                continue
            bit = 1 << i
            q_perm = self._eval_action(state_idx, ("PERM_LOCK", bit), self.V)
            q_temp = (
                self._eval_action(state_idx, ("TEMP_REROLL", bit), self.V)
                if (self.cost.allow_temp_lock and self.cost.keys_per_stone > 0)
                else math.inf
            )
            q_free = self._eval_action(state_idx, ("REROLL", 0), self.V)
            nxt_perm_idx = self.state_to_idx[(cfg_idx, perm_mask | bit)]

            # Exact single-step break-even roll count between perm lock & temp lock
            upfront_stones = self.cost.perm_lock_cost(k_perm)
            per_roll_keys = self.cost.temp_lock_keys(k_perm, 1)
            per_roll_key_eq = self.cost.key_to_stone(per_roll_keys)
            # If temp lock does NOT add roll stone, saving per roll is (1 - key_eq)
            if self.cost.temp_lock_adds_roll_stone:
                breakeven_rolls = (
                    upfront_stones / per_roll_key_eq if per_roll_key_eq > 1e-9 else math.inf
                )
            else:
                breakeven_rolls = math.inf

            # Expected number of rolls in this locked phase before improving/finishing
            sig = self._locked_sig(cfg, perm_mask | bit)
            dist = self.roll_dists[sig]
            p_improve_locked = sum(
                p for nc, p in dist
                if self.V[self.state_to_idx[(nc, perm_mask | bit)]] < self.V[nxt_perm_idx] - 1e-10
            )
            exp_phase_rolls = (1.0 / p_improve_locked) if p_improve_locked > 1e-9 else math.inf

            candidates.append({
                "slot": i + 1,
                "affix": AFFIXES[slots[i]]["short"] if slots[i] in AFFIXES else "?",
                "q_perm": round(q_perm, 2) if q_perm < 1e8 else None,
                "q_temp": round(q_temp, 2) if q_temp < 1e8 else None,
                "q_free": round(q_free, 2) if q_free < 1e8 else None,
                "upfront_stones": upfront_stones,
                "per_roll_keys": per_roll_keys,
                "breakeven_rolls": round(breakeven_rolls, 1) if breakeven_rolls < 1e5 else None,
                "exp_phase_rolls": round(exp_phase_rolls, 1) if exp_phase_rolls < 1e5 else None,
                "best_q": min(q_perm, q_temp),
            })

        # Also check locking 2 lines at once if k_perm == 0 and >=2 non-empty unlocked slots
        if k_perm == 0:
            non_empty = [i for i in range(3) if cfg[i] != EMPTY]
            if len(non_empty) >= 2:
                for idx_a in range(len(non_empty)):
                    for idx_b in range(idx_a + 1, len(non_empty)):
                        i, j = non_empty[idx_a], non_empty[idx_b]
                        mask2 = (1 << i) | (1 << j)
                        nxt2 = self.state_to_idx[(cfg_idx, mask2)]
                        q_perm2 = self.cost.perm_lock_1_stones + self.cost.perm_lock_2_stones + self.V[nxt2]
                        q_temp2 = (
                            self._eval_action(state_idx, ("TEMP_REROLL", mask2), self.V)
                            if (self.cost.allow_temp_lock and self.cost.keys_per_stone > 0)
                            else math.inf
                        )
                        q_free = self._eval_action(state_idx, ("REROLL", 0), self.V)
                        upfront2 = self.cost.perm_lock_1_stones + self.cost.perm_lock_2_stones
                        keys2 = self.cost.temp_lock_keys(0, 2)
                        key_eq2 = self.cost.key_to_stone(keys2)
                        be2 = (upfront2 / key_eq2) if (self.cost.temp_lock_adds_roll_stone and key_eq2 > 1e-9) else math.inf

                        sig2 = self._locked_sig(cfg, mask2)
                        p_imp2 = sum(
                            p for nc, p in self.roll_dists[sig2]
                            if self.V[self.state_to_idx[(nc, mask2)]] < self.V[nxt2] - 1e-10
                        )
                        exp_r2 = (1.0 / p_imp2) if p_imp2 > 1e-9 else math.inf
                        candidates.append({
                            "slot": f"{i+1}+{j+1}",
                            "affix": f"{AFFIXES[slots[i]]['short']}+{AFFIXES[slots[j]]['short']}",
                            "q_perm": round(q_perm2, 2) if q_perm2 < 1e8 else None,
                            "q_temp": round(q_temp2, 2) if q_temp2 < 1e8 else None,
                            "q_free": round(q_free, 2) if q_free < 1e8 else None,
                            "upfront_stones": upfront2,
                            "per_roll_keys": keys2,
                            "breakeven_rolls": round(be2, 1) if be2 < 1e5 else None,
                            "exp_phase_rolls": round(exp_r2, 1) if exp_r2 < 1e5 else None,
                            "best_q": min(q_perm2, q_temp2),
                        })

        if not candidates:
            return None

        candidates.sort(key=lambda c: c["best_q"])
        top = candidates[0]
        q_free = top["q_free"] if top["q_free"] is not None else 1e9
        q_perm = top["q_perm"] if top["q_perm"] is not None else 1e9
        q_temp = top["q_temp"] if top["q_temp"] is not None else 1e9

        best_choice = "FREE"
        if min(q_perm, q_temp) < q_free - 1e-6:
            best_choice = "TEMP" if q_temp < q_perm - 1e-6 else "PERM"

        key_warning = None
        if best_choice == "TEMP" and available_keys is not None:
            if available_keys < top["per_roll_keys"]:
                key_warning = (
                    f"你当前仅有 {available_keys} 个自订密钥，不足本次临时锁所需的 "
                    f"{top['per_roll_keys']:.0f} 个；建议改用蓝石头永久锁或先攒密钥。"
                )

        if best_choice == "FREE":
            headline = "本步无需上锁（裸洗最省）"
            detail = (
                f"即使锁定最优位置 [{top['slot']}号位·{top['affix']}]，"
                f"永久锁期望 {q_perm:.2f} 石"
                + (f" / 临时锁期望 {q_temp:.2f} 等效石" if q_temp < 1e8 else "")
                + f"，均高于直接裸洗的 {q_free:.2f} 石。"
            )
        elif best_choice == "TEMP":
            be_txt = f"临界 {top['breakeven_rolls']} 次" if top["breakeven_rolls"] else "临时锁恒优"
            detail = (
                f"锁定 [{top['slot']}号位·{top['affix']}] 时：自订密钥临时锁总期望 {q_temp:.2f} 等效石 "
                f"< 蓝石头永久锁 {q_perm:.2f} 石（节省 {q_perm - q_temp:.2f} 等效石）。"
                f"原因：当前阶段期望洗练 {top['exp_phase_rolls']} 次，按 {self.cost.keys_per_stone:.0f} 密钥=1 石折算，"
                f"盈亏平衡点为 {be_txt}，短线搏出货用临时锁免去了 {top['upfront_stones']:.0f} 石上锁沉没成本！"
            )
            headline = f"推荐【自订密钥临时锁】{top['slot']}号位（{top['affix']}）"
        else:
            be_txt = f"{top['breakeven_rolls']} 次" if top["breakeven_rolls"] else "-"
            temp_txt = f" vs 临时锁 {q_temp:.2f} 等效石" if q_temp < 1e8 else "（当前未启用临时锁）"
            detail = (
                f"锁定 [{top['slot']}号位·{top['affix']}] 时：蓝石头永久锁总期望 {q_perm:.2f} 石{temp_txt}。"
                f"原因：当前阶段预计需要洗约 {top['exp_phase_rolls']} 次，高于永久锁/临时锁的盈亏平衡点（{be_txt}），"
                f"一次性花 {top['upfront_stones']:.0f} 蓝石头硬锁摊薄后更划算！"
            )
            headline = f"推荐【蓝石头永久锁】{top['slot']}号位（{top['affix']}）"

        return {
            "applicable": True,
            "choice": best_choice,  # "FREE" | "TEMP" | "PERM"
            "headline": headline,
            "detail": detail,
            "key_warning": key_warning,
            "top_candidate": top,
            "all_candidates": candidates[:4],
        }

    def _build_keep_apply_guide(
        self, state_idx: int, best_act: Tuple[str, int]
    ) -> Optional[dict]:
        """Explain what next-roll outcomes should be Applied vs Kept."""
        cfg_idx, perm_mask = self.states[state_idx]
        cfg = self.configs[cfg_idx]
        act_type, param = best_act

        # If best action is PERM_LOCK or PERM_UNLOCK, follow the policy chain to the next roll
        eff_state = state_idx
        eff_perm = perm_mask
        cur_act = best_act
        visited = {eff_state}
        while cur_act[0] in ("PERM_LOCK", "PERM_UNLOCK"):
            if cur_act[0] == "PERM_LOCK":
                eff_perm = eff_perm | cur_act[1]
            else:
                eff_perm = eff_perm & ~cur_act[1]
            eff_state = self.state_to_idx[(cfg_idx, eff_perm)]
            if eff_state in visited:
                return None
            visited.add(eff_state)
            cur_act = self.policy[eff_state]

        eff_temp = 0
        if cur_act[0] == "TEMP_REROLL":
            eff_temp = cur_act[1]
        elif cur_act[0] != "REROLL":
            return None

        sig = self._locked_sig(cfg, eff_perm | eff_temp)
        dist = self.roll_dists[sig]
        v_ref = self.V[eff_state]

        apply_items = []
        p_apply_total = 0.0
        for nc, p in dist:
            nxt_idx = self.state_to_idx[(nc, eff_perm)]
            vn = self.V[nxt_idx]
            if vn < v_ref - 1e-10:
                p_apply_total += p
                ncfg = self.configs[nc]
                desc = " | ".join(
                    self.cls_by_id[s].label if s != EMPTY else "空"
                    for s in ncfg
                )
                apply_items.append({
                    "desc": desc,
                    "prob": round(p * 100, 2),
                    "new_v": round(vn, 2),
                    "saved": round(v_ref - vn, 2),
                    "is_goal": self.is_goal[nxt_idx],
                })

        apply_items.sort(key=lambda x: (-int(x["is_goal"]), x["new_v"], -x["prob"]))
        return {
            "apply_total_prob": round(p_apply_total * 100, 2),
            "keep_total_prob": round((1.0 - p_apply_total) * 100, 2),
            "top_apply": apply_items[:6],
        }


def solve_effects_comparison(
    slots: Sequence[Optional[str]],
    locks: Sequence[bool],
    target: EffectTarget,
    cost: CostConfig,
    available_keys: Optional[int] = None,
) -> dict:
    """Solve BOTH with Custom Lock enabled and Pure Blue Stone only, plus baseline."""
    solver_full = EffectsMDPSolver(target, cost)
    res_full = solver_full.analyze_state(slots, locks, available_keys=available_keys)
    if not res_full.get("feasible"):
        return res_full

    # Pure blue stone solver (temp lock disabled)
    stone_only_cost = CostConfig(
        perm_lock_1_stones=cost.perm_lock_1_stones,
        perm_lock_2_stones=cost.perm_lock_2_stones,
        temp_lock_1_keys=cost.temp_lock_1_keys,
        temp_lock_2_keys=cost.temp_lock_2_keys,
        keys_per_stone=cost.keys_per_stone,
        allow_temp_lock=False,
        temp_lock_adds_roll_stone=cost.temp_lock_adds_roll_stone,
    )
    solver_stone = EffectsMDPSolver(target, stone_only_cost)
    res_stone = solver_stone.analyze_state(slots, locks)

    # Pure unlocked baseline (never lock anything from scratch / current)
    no_lock_cost = CostConfig(
        perm_lock_1_stones=1e7,
        perm_lock_2_stones=1e7,
        allow_temp_lock=False,
    )
    solver_free = EffectsMDPSolver(target, no_lock_cost)
    free_idx = solver_free.encode_gear(slots, [False, False, False])
    free_stones = round(solver_free.V[free_idx], 2) if solver_free.V[free_idx] < 1e7 else None

    res_full["comparison"] = {
        "with_temp_lock": res_full["expected"],
        "stone_only": res_stone["expected"],
        "stone_only_action": res_stone["best_action"],
        "no_lock_stones": free_stones,
        "temp_lock_saving_eq": round(
            res_stone["expected"]["eq_stones"] - res_full["expected"]["eq_stones"], 2
        ),
        "vs_no_lock_saving": (
            round(free_stones - res_full["expected"]["eq_stones"], 2)
            if free_stones is not None
            else None
        ),
    }
    return res_full
