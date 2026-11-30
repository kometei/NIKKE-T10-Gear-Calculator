"""Official NIKKE T10 Overload Gear constants, probabilities, value tables, and presets.

Verified directly against the official in-game NIKKE probability notice:
- Slot appearance probabilities: Slot 1 = 100%, Slot 2 = 50%, Slot 3 = 30%
- Tier probabilities: T1-T5 = 12% each (60%), T6-T10 = 7% each (35%), T11-T15 = 1% each (5%)
- Affix base weights:
    10% group (40% total): ELEM, ATK, CRIT_DMG, DEF
    12% group (60% total): HIT, AMMO, CHG_DMG, CSPD, CRIT_RATE
- Non-repeat rule:
    1. Reset Values: unlocked slot cannot roll its existing tier (renormalized over remaining 14 tiers).
    2. Change Effects: roll affix first, then tier; if an unlocked slot rolls the exact same affix at the
       same position, its tier cannot equal the existing tier at that position.
"""

from __future__ import annotations
from dataclasses import dataclass
from typing import Dict, List, Tuple

# Official slot appearance probabilities on Change Effects
SLOT_PROBS: Tuple[float, float, float] = (1.0, 0.5, 0.3)

# Official 15-tier value probabilities (T1..T15)
# T1-5: 12% each (60%), T6-10: 7% each (35%), T11-15: 1% each (5%)
TIER_PROBS: Tuple[float, ...] = (
    0.12, 0.12, 0.12, 0.12, 0.12,
    0.07, 0.07, 0.07, 0.07, 0.07,
    0.01, 0.01, 0.01, 0.01, 0.01,
)

# Official 9 Overload sub-stat affixes (exact weights & 1-15 tier percentages)
AFFIXES: Dict[str, dict] = {
    "ELEM": {
        "code": "ELEM",
        "name": "优越代码增伤",
        "short": "优越",
        "weight": 10,
        "values": [
            9.54, 10.94, 12.34, 13.75, 15.15,
            16.55, 17.95, 19.35, 20.75, 22.15,
            23.56, 24.96, 26.36, 27.76, 29.16,
        ],
    },
    "ATK": {
        "code": "ATK",
        "name": "攻击力",
        "short": "攻击",
        "weight": 10,
        "values": [
            4.77, 5.47, 6.18, 6.88, 7.59,
            8.29, 9.00, 9.70, 10.40, 11.11,
            11.81, 12.52, 13.22, 13.93, 14.63,
        ],
    },
    "AMMO": {
        "code": "AMMO",
        "name": "最大装弹数",
        "short": "装弹",
        "weight": 12,
        "values": [
            27.84, 31.95, 36.06, 40.17, 44.28,
            48.39, 52.50, 56.60, 60.71, 64.82,
            68.93, 73.04, 77.15, 81.26, 85.37,
        ],
    },
    "HIT": {
        "code": "HIT",
        "name": "命中率",
        "short": "命中",
        "weight": 12,
        "values": [
            4.77, 5.47, 6.18, 6.88, 7.59,
            8.29, 9.00, 9.70, 10.40, 11.11,
            11.81, 12.52, 13.22, 13.93, 14.63,
        ],
    },
    "CSPD": {
        "code": "CSPD",
        "name": "蓄力速度",
        "short": "蓄速",
        "weight": 12,
        "values": [
            1.98, 2.28, 2.57, 2.86, 3.16,
            3.45, 3.75, 4.04, 4.33, 4.63,
            4.92, 5.21, 5.51, 5.80, 6.09,
        ],
    },
    "CHG_DMG": {
        "code": "CHG_DMG",
        "name": "蓄力伤害",
        "short": "蓄伤",
        "weight": 12,
        "values": [
            4.77, 5.47, 6.18, 6.88, 7.59,
            8.29, 9.00, 9.70, 10.40, 11.11,
            11.81, 12.52, 13.22, 13.93, 14.63,
        ],
    },
    "CRIT_RATE": {
        "code": "CRIT_RATE",
        "name": "暴击率",
        "short": "暴击",
        "weight": 12,
        "values": [
            2.30, 2.64, 2.98, 3.32, 3.66,
            4.00, 4.35, 4.69, 5.03, 5.37,
            5.70, 6.05, 6.39, 6.73, 7.07,
        ],
    },
    "CRIT_DMG": {
        "code": "CRIT_DMG",
        "name": "暴击伤害",
        "short": "爆伤",
        "weight": 10,
        "values": [
            6.64, 7.62, 8.60, 9.58, 10.56,
            11.54, 12.52, 13.50, 14.48, 15.46,
            16.44, 17.42, 18.40, 19.38, 20.36,
        ],
    },
    "DEF": {
        "code": "DEF",
        "name": "防御力",
        "short": "防御",
        "weight": 10,
        "values": [
            4.77, 5.47, 6.18, 6.88, 7.59,
            8.29, 9.00, 9.70, 10.40, 11.11,
            11.81, 12.52, 13.22, 13.93, 14.63,
        ],
    },
}

AFFIX_ORDER: List[str] = [
    "ELEM", "ATK", "AMMO", "HIT", "CSPD", "CHG_DMG", "CRIT_RATE", "CRIT_DMG", "DEF"
]

GEAR_SLOTS: List[dict] = [
    {"id": "head", "name": "头盔", "en": "HEAD"},
    {"id": "chest", "name": "胸甲", "en": "CHEST"},
    {"id": "gloves", "name": "手套", "en": "GLOVES"},
    {"id": "boots", "name": "鞋子", "en": "BOOTS"},
]


@dataclass(frozen=True)
class CostConfig:
    """Cost parameters for permanent locks, temporary custom locks, and rerolls."""
    # Upfront permanent lock stone cost: 0->1 costs 2, 1->2 costs 3
    perm_lock_1_stones: float = 2.0
    perm_lock_2_stones: float = 3.0
    # Per-roll temporary lock Custom Lock key cost: 0->1 costs 20, 1->2 costs 30 (0->2 costs 50)
    temp_lock_1_keys: float = 20.0
    temp_lock_2_keys: float = 30.0
    # Conversion rate: how many Custom Lock keys equal 1 Custom Module (stone)
    keys_per_stone: float = 60.0
    allow_temp_lock: bool = True
    # Official NIKKE rule: each locked line (permanent or temporary) adds +1 stone to the roll
    temp_lock_adds_roll_stone: bool = True

    def perm_lock_cost(self, current_perm_locked: int) -> float:
        if current_perm_locked == 0:
            return self.perm_lock_1_stones
        if current_perm_locked == 1:
            return self.perm_lock_2_stones
        return 1e9

    def temp_lock_keys(self, current_perm_locked: int, add_temp_count: int) -> float:
        if add_temp_count == 0:
            return 0.0
        if current_perm_locked == 0 and add_temp_count == 1:
            return self.temp_lock_1_keys
        if current_perm_locked == 1 and add_temp_count == 1:
            return self.temp_lock_2_keys
        if current_perm_locked == 0 and add_temp_count == 2:
            return self.temp_lock_1_keys + self.temp_lock_2_keys
        return 1e9

    def roll_stones(self, perm_locked: int, temp_locked: int) -> float:
        if self.temp_lock_adds_roll_stone:
            return float(1 + perm_locked + temp_locked)
        return float(1 + perm_locked)

    def key_to_stone(self, keys: float) -> float:
        if keys <= 0:
            return 0.0
        if self.keys_per_stone <= 0:
            return 1e9
        return keys / self.keys_per_stone

    def roll_eq_cost(self, perm_locked: int, temp_locked: int) -> Tuple[float, float, float]:
        """Return (equivalent_stones, actual_stones, actual_keys)."""
        stones = self.roll_stones(perm_locked, temp_locked)
        keys = self.temp_lock_keys(perm_locked, temp_locked)
        eq = stones + self.key_to_stone(keys)
        return eq, stones, keys


def tier_color(tier: int) -> str:
    if tier >= 15:
        return "black"
    if tier >= 12:
        return "blue"
    return "white"


def affix_value(code: str, tier: int) -> float:
    if code not in AFFIXES or tier < 1 or tier > 15:
        return 0.0
    return AFFIXES[code]["values"][tier - 1]


def tier_hit_prob(min_tier: int) -> float:
    """Cumulative probability of rolling tier >= min_tier on a fresh 1-15 roll."""
    t = max(1, min(15, int(min_tier)))
    return sum(TIER_PROBS[t - 1:])


def tier_hit_prob_excluding(min_tier: int, cur_tier: int) -> float:
    """Exact probability of rolling tier >= min_tier given new tier != cur_tier (Rule 2)."""
    mt = max(1, min(15, int(min_tier)))
    ct = max(1, min(15, int(cur_tier)))
    rem_mass = 1.0 - TIER_PROBS[ct - 1]
    if rem_mass <= 1e-12:
        return 0.0
    hit_mass = sum(TIER_PROBS[t - 1] for t in range(mt, 16) if t != ct)
    return hit_mass / rem_mass


def expected_hit_prob_from_low(min_tier: int) -> float:
    """Single-step conditional average Reset-Values hit prob over compressed LOW tiers (tier < min_tier).

    Used as a fast LOW/HIGH compression approximation for future MDP states (~0.07%-0.11% error vs full T1-T15).
    """
    mt = max(1, min(15, int(min_tier)))
    if mt <= 1:
        return 1.0
    low_mass = sum(TIER_PROBS[: mt - 1])
    if low_mass <= 1e-12:
        return 1.0
    return sum(
        (TIER_PROBS[t - 1] / low_mass) * tier_hit_prob_excluding(mt, t)
        for t in range(1, mt)
    )


def expected_hit_prob_from_high(min_tier: int) -> float:
    """Single-step conditional average Reset-Values stay-HIGH prob over compressed HIGH tiers (tier >= min_tier).

    Exact for min_tier >= 11 (uniform 1% tier weights); conditional average approximation for min_tier <= 10.
    """
    mt = max(1, min(15, int(min_tier)))
    high_mass = sum(TIER_PROBS[mt - 1:])
    if high_mass <= 1e-12:
        return 0.0
    return sum(
        (TIER_PROBS[t - 1] / high_mass) * tier_hit_prob_excluding(mt, t)
        for t in range(mt, 16)
    )


CHARACTER_PRESETS: List[dict] = [
    {
        "id": "red_hood",
        "name": "小红帽 (Red Hood)",
        "tag": "全能朝圣主C",
        "desc": "核心 4优越 + 4攻击 + 2装弹（蓄速/蓄伤可锦上添花）",
        "single": {
            "mode": "count",
            "required": ["ELEM"],
            "desired": ["ELEM", "ATK", "AMMO", "CSPD", "CHG_DMG"],
            "target_count": 2,
            "target_tiers": {"ELEM": 1, "ATK": 1, "AMMO": 1, "CSPD": 1, "CHG_DMG": 1},
            "weights": {"ELEM": 1.5, "ATK": 1.2, "AMMO": 0.9, "CSPD": 0.6, "CHG_DMG": 0.5},
            "min_score": 2.4,
        },
        "quad": {
            "global_needs": {"ELEM": 4, "ATK": 4, "AMMO": 2},
            "desired_pool": ["ELEM", "ATK", "AMMO", "CSPD", "CHG_DMG"],
            "min_total_lines": 10,
        },
    },
    {
        "id": "sbs",
        "name": "暗影红莲 / 黑莲 (SBS)",
        "tag": "风压顶配主C",
        "desc": "核心 4优越 + 4攻击 + 2装弹 + 1~2蓄速（约10%蓄速吃满分配伤害）",
        "single": {
            "mode": "count",
            "required": ["ELEM"],
            "desired": ["ELEM", "ATK", "AMMO", "CSPD"],
            "target_count": 2,
            "target_tiers": {"ELEM": 1, "ATK": 1, "AMMO": 1, "CSPD": 1},
            "weights": {"ELEM": 1.6, "ATK": 1.2, "AMMO": 0.9, "CSPD": 0.8},
            "min_score": 2.5,
        },
        "quad": {
            "global_needs": {"ELEM": 4, "ATK": 4, "AMMO": 2, "CSPD": 1},
            "desired_pool": ["ELEM", "ATK", "AMMO", "CSPD"],
            "min_total_lines": 11,
        },
    },
    {
        "id": "cinderella",
        "name": "灰姑娘 (Cinderella)",
        "tag": "电击核弹主C",
        "desc": "核心 4优越 + 4攻击 + 2~3装弹，暴击/爆伤次选",
        "single": {
            "mode": "count",
            "required": ["ELEM"],
            "desired": ["ELEM", "ATK", "AMMO", "CRIT_RATE", "CRIT_DMG"],
            "target_count": 2,
            "target_tiers": {"ELEM": 1, "ATK": 1, "AMMO": 1, "CRIT_RATE": 1, "CRIT_DMG": 1},
            "weights": {"ELEM": 1.6, "ATK": 1.2, "AMMO": 0.9, "CRIT_RATE": 0.5, "CRIT_DMG": 0.5},
            "min_score": 2.5,
        },
        "quad": {
            "global_needs": {"ELEM": 4, "ATK": 4, "AMMO": 2},
            "desired_pool": ["ELEM", "ATK", "AMMO", "CRIT_RATE", "CRIT_DMG"],
            "min_total_lines": 10,
        },
    },
    {
        "id": "rapi_rh",
        "name": "拉毗：小红帽 (Rapi: RH)",
        "tag": "燃烧/铁甲双优主C",
        "desc": "核心 4优越 + 4攻击 + 3装弹（机枪高射速吃装弹极明显）",
        "single": {
            "mode": "count",
            "required": ["ELEM"],
            "desired": ["ELEM", "ATK", "AMMO", "CRIT_RATE", "CRIT_DMG"],
            "target_count": 2,
            "target_tiers": {"ELEM": 1, "ATK": 1, "AMMO": 1, "CRIT_RATE": 1, "CRIT_DMG": 1},
            "weights": {"ELEM": 1.6, "ATK": 1.2, "AMMO": 1.0, "CRIT_RATE": 0.4, "CRIT_DMG": 0.4},
            "min_score": 2.6,
        },
        "quad": {
            "global_needs": {"ELEM": 4, "ATK": 4, "AMMO": 3},
            "desired_pool": ["ELEM", "ATK", "AMMO"],
            "min_total_lines": 11,
        },
    },
    {
        "id": "alice",
        "name": "爱丽丝 (Alice)",
        "tag": "极限手操速射C",
        "desc": "刚需 2蓄速（凑≥7.18%实现99%+速射）+ 3装弹 + 4优越 + 3攻击",
        "single": {
            "mode": "count",
            "required": ["ELEM"],
            "desired": ["ELEM", "ATK", "AMMO", "CSPD"],
            "target_count": 3,
            "target_tiers": {"ELEM": 1, "ATK": 1, "AMMO": 1, "CSPD": 7},
            "weights": {"ELEM": 1.5, "CSPD": 1.3, "AMMO": 1.2, "ATK": 1.1},
            "min_score": 3.4,
        },
        "quad": {
            "global_needs": {"ELEM": 4, "ATK": 3, "AMMO": 3, "CSPD": 2},
            "desired_pool": ["ELEM", "ATK", "AMMO", "CSPD"],
            "min_total_lines": 12,
        },
    },
    {
        "id": "modernia",
        "name": "神罚 (Modernia)",
        "tag": "燃烧推图/长轴MG",
        "desc": "核心 4优越 + 4攻击 + 3装弹 + 1命中（触发被动稳态）",
        "single": {
            "mode": "count",
            "required": ["ELEM"],
            "desired": ["ELEM", "ATK", "AMMO", "HIT"],
            "target_count": 2,
            "target_tiers": {"ELEM": 1, "ATK": 1, "AMMO": 1, "HIT": 1},
            "weights": {"ELEM": 1.5, "ATK": 1.2, "AMMO": 1.1, "HIT": 0.7},
            "min_score": 2.5,
        },
        "quad": {
            "global_needs": {"ELEM": 4, "ATK": 4, "AMMO": 3, "HIT": 1},
            "desired_pool": ["ELEM", "ATK", "AMMO", "HIT"],
            "min_total_lines": 12,
        },
    },
    {
        "id": "crown",
        "name": "皇冠 (Crown)",
        "tag": "人权爆裂II辅助/副C",
        "desc": "优先 3~4装弹（加快叠层循环）+ 4优越 + 3攻击",
        "single": {
            "mode": "count",
            "required": ["AMMO"],
            "desired": ["AMMO", "ELEM", "ATK"],
            "target_count": 2,
            "target_tiers": {"AMMO": 1, "ELEM": 1, "ATK": 1},
            "weights": {"AMMO": 1.4, "ELEM": 1.2, "ATK": 1.0},
            "min_score": 2.2,
        },
        "quad": {
            "global_needs": {"AMMO": 3, "ELEM": 4, "ATK": 3},
            "desired_pool": ["AMMO", "ELEM", "ATK"],
            "min_total_lines": 10,
        },
    },
    {
        "id": "summer_anis",
        "name": "阿妮斯：闪耀夏日 (水阿)",
        "tag": "电击末弹流主C",
        "desc": "严禁装弹！核心 4优越 + 4攻击，次选命中/暴击/爆伤",
        "single": {
            "mode": "count",
            "required": ["ELEM"],
            "desired": ["ELEM", "ATK", "HIT", "CRIT_RATE", "CRIT_DMG"],
            "target_count": 2,
            "target_tiers": {"ELEM": 1, "ATK": 1, "HIT": 1, "CRIT_RATE": 1, "CRIT_DMG": 1},
            "weights": {"ELEM": 1.6, "ATK": 1.3, "HIT": 0.5, "CRIT_RATE": 0.5, "CRIT_DMG": 0.5},
            "min_score": 2.6,
        },
        "quad": {
            "global_needs": {"ELEM": 4, "ATK": 4},
            "desired_pool": ["ELEM", "ATK", "HIT", "CRIT_RATE", "CRIT_DMG"],
            "min_total_lines": 8,
        },
    },
    {
        "id": "generic_dps_high",
        "name": "单突顶配毕业（优越11级+攻击10级）",
        "tag": "词条+数值双毕业",
        "desc": "示例：必出优越(≥11级 23.56%) + 攻击(≥10级 11.11%)，联合求解变更效果与重设数值",
        "single": {
            "mode": "count",
            "required": ["ELEM", "ATK"],
            "desired": ["ELEM", "ATK"],
            "target_count": 2,
            "target_tiers": {"ELEM": 11, "ATK": 10},
            "weights": {"ELEM": 1.6, "ATK": 1.2},
            "min_score": 2.8,
        },
        "quad": {
            "global_needs": {"ELEM": 4, "ATK": 4, "AMMO": 2},
            "desired_pool": ["ELEM", "ATK", "AMMO"],
            "min_total_lines": 10,
        },
    },
]
