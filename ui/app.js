/* NIKKE T10 Ark Tactical Edition — Frontend Controller */

const PREFS_KEY = "nikke_t10_ark_prefs_v1";

let BOOT = null;
let showAllActions = false;
let lastSingleResult = null;

// Inline SVG Library (100% offline, crisp vector icons)
const SVG = {
  stone: `<svg viewBox="0 0 20 20" width="16" height="16" fill="none" style="flex-shrink:0;">
    <polygon points="10,1.5 17.5,5.8 17.5,14.2 10,18.5 2.5,14.2 2.5,5.8" fill="rgba(56,189,248,0.22)" stroke="#38BDF8" stroke-width="1.5"/>
    <polygon points="10,5.2 14,7.5 14,12.5 10,14.8 6,12.5 6,7.5" fill="#38BDF8"/>
  </svg>`,
  lockClosed: `<svg viewBox="0 0 16 16" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">
    <rect x="3" y="7.2" width="10" height="7" rx="1.6" fill="currentColor" fill-opacity="0.18"/>
    <path d="M5.2 7.2V5a2.8 2.8 0 0 1 5.6 0v2.2"/>
    <circle cx="8" cy="10.7" r="1" fill="currentColor"/>
  </svg>`,
  lockOpen: `<svg viewBox="0 0 16 16" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">
    <rect x="3" y="7.2" width="10" height="7" rx="1.6"/>
    <path d="M5.2 7.2V5a2.8 2.8 0 0 1 5.2-1.4"/>
  </svg>`,
  gear: {
    head: `<svg viewBox="0 0 18 18" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round">
      <path d="M3 10a6 6 0 0 1 12 0v3.5l-2.5 1.5h-7L3 13.5V10z"/>
      <path d="M5.5 9.5h7M9 4v3"/>
    </svg>`,
    chest: `<svg viewBox="0 0 18 18" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round">
      <path d="M5 3h8l2.5 3.5-2 2V15h-9V8.5l-2-2L5 3z"/>
      <path d="M7.5 3l1.5 2.5L10.5 3"/>
    </svg>`,
    gloves: `<svg viewBox="0 0 18 18" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round">
      <path d="M5 9V4.5a1 1 0 0 1 2 0V8m0-4.2a1 1 0 0 1 2 0V8m0-3.5a1 1 0 0 1 2 0V8.5m0-2.5a1 1 0 0 1 2 0V12a3.5 3.5 0 0 1-3.5 3.5H8A3.5 3.5 0 0 1 4.5 12V9.5a1 1 0 0 1 .5-.5z"/>
    </svg>`,
    boots: `<svg viewBox="0 0 18 18" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round">
      <path d="M5 3h5v7l4 1.8a1.5 1.5 0 0 1 .8 1.3V15H4.5V3H5z"/>
      <path d="M4.5 12.5h10"/>
    </svg>`,
  },
};

// Reactive App State (Gear slots ALWAYS start empty on launch)
const state = {
  cost: {
    perm_lock_1_stones: 2,
    perm_lock_2_stones: 3,
    temp_lock_1_keys: 20,
    temp_lock_2_keys: 30,
    keys_per_stone: 60,
    allow_temp_lock: true,
    temp_lock_adds_roll_stone: true,
  },
  available_keys: "",
  single: {
    slots: [null, null, null],
    tiers: [11, 11, 11],
    locks: [false, false, false],
    mode: "count",
    target_count: 2,
    required: ["ELEM"],
    desired: ["ELEM", "ATK", "AMMO"],
    forbidden: [],
    target_tiers: {
      ELEM: 1, ATK: 1, AMMO: 1, HIT: 1, CSPD: 1, CHG_DMG: 1, CRIT_RATE: 1, CRIT_DMG: 1, DEF: 1,
    },
    weights: {
      ELEM: 1.5, ATK: 1.2, AMMO: 0.9, HIT: 0, CSPD: 0, CHG_DMG: 0, CRIT_RATE: 0, CRIT_DMG: 0, DEF: 0,
    },
    min_score: 2.4,
  },
  quad: {
    pieces: [
      { slots: [null, null, null], locks: [false, false, false] },
      { slots: [null, null, null], locks: [false, false, false] },
      { slots: [null, null, null], locks: [false, false, false] },
      { slots: [null, null, null], locks: [false, false, false] },
    ],
    global_needs: { ELEM: 4, ATK: 4, AMMO: 2 },
    desired_pool: ["ELEM", "ATK", "AMMO"],
    forbidden: [],
    min_total_lines: 10,
  },
};

// ---------------- API Bridge ----------------
async function apiCall(method, payload = {}) {
  const opts = method === "get_bootstrap"
    ? { method: "GET" }
    : {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      };
  const resp = await fetch(`/api/${method}`, opts);
  return await resp.json();
}

function savePrefs() {
  try {
    localStorage.setItem(PREFS_KEY, JSON.stringify({
      cost: state.cost,
      available_keys: state.available_keys,
    }));
  } catch (_) {}
}

function loadPrefs() {
  try {
    const raw = localStorage.getItem(PREFS_KEY);
    if (!raw) return;
    const saved = JSON.parse(raw);
    if (saved.cost) Object.assign(state.cost, saved.cost);
    if (saved.available_keys !== undefined) state.available_keys = saved.available_keys;
  } catch (_) {}
}

function debounce(fn, ms = 120) {
  let t = null;
  return (...args) => {
    clearTimeout(t);
    t = setTimeout(() => fn(...args), ms);
  };
}

// ---------------- Helpers ----------------
function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function affixPct(code, tier) {
  if (!code || !BOOT.affixes[code] || tier < 1 || tier > 15) return "-";
  return BOOT.affixes[code].values[tier - 1].toFixed(2) + "%";
}

function tierPillClass(tier) {
  if (tier >= 15) return "tier-black";
  if (tier >= 12) return "tier-blue";
  if (tier === 11) return "tier-t11";
  return "tier-std";
}

function buildAffixOptionsHtml(selected, excludeSet = new Set(), allowEmpty = true) {
  let html = allowEmpty ? `<option value="">— 空栏位 —</option>` : "";
  for (const code of BOOT.affix_order) {
    const a = BOOT.affixes[code];
    const disabled = excludeSet.has(code) && code !== selected ? "disabled" : "";
    const sel = code === selected ? "selected" : "";
    html += `<option value="${code}" ${sel} ${disabled}>${a.short} · ${a.name} (${a.weight}%)</option>`;
  }
  return html;
}

function buildTargetTierOptionsHtml(code, selectedTier) {
  let html = `<option value="1" ${selectedTier === 1 ? "selected" : ""}>不限 (T1+)</option>`;
  for (let t = 2; t <= 15; t++) {
    const pct = affixPct(code, t);
    const tag = t === 15 ? "黑字" : t >= 12 ? "蓝字" : t === 11 ? "初毕业" : "";
    const sel = t === selectedTier ? "selected" : "";
    html += `<option value="${t}" ${sel}>≥T${t} (${pct})${tag ? " · " + tag : ""}</option>`;
  }
  return html;
}

// ---------------- Navigation & Global Controls ----------------
function switchToTab(tabName) {
  document.querySelectorAll("#nav-tabs .nav-seg-btn").forEach((b) => {
    const on = b.dataset.tab === tabName;
    b.classList.toggle("active", on);
    b.setAttribute("aria-selected", on ? "true" : "false");
  });
  document.querySelectorAll(".tab-panel").forEach((p) => {
    p.classList.toggle("active", p.id === `tab-${tabName}`);
  });
  refreshActiveTab();
}

function getActiveTab() {
  const active = document.querySelector("#nav-tabs .nav-seg-btn.active");
  return active ? active.dataset.tab : "single";
}

function refreshActiveTab() {
  if (getActiveTab() === "single") solveSingleUI();
  else solveQuadUI();
}

function bindGlobalControls() {
  const allowTemp = document.getElementById("cfg-allow-temp");
  const kps = document.getElementById("cfg-keys-per-stone");
  const availKeys = document.getElementById("cfg-avail-keys");
  const perm1 = document.getElementById("cfg-perm1");
  const perm2 = document.getElementById("cfg-perm2");
  const temp1 = document.getElementById("cfg-temp1");
  const temp2 = document.getElementById("cfg-temp2");
  const tempAdds = document.getElementById("cfg-temp-adds-stone");

  allowTemp.checked = state.cost.allow_temp_lock;
  kps.value = state.cost.keys_per_stone;
  availKeys.value = state.available_keys;
  perm1.value = state.cost.perm_lock_1_stones;
  perm2.value = state.cost.perm_lock_2_stones;
  temp1.value = state.cost.temp_lock_1_keys;
  temp2.value = state.cost.temp_lock_2_keys;
  tempAdds.checked = state.cost.temp_lock_adds_roll_stone;

  const syncRateChips = () => {
    document.querySelectorAll(".rate-presets .chip-tac").forEach((btn) => {
      btn.classList.toggle("active", Number(btn.dataset.rate) === Number(state.cost.keys_per_stone));
    });
    document.getElementById("key-rate-group").style.opacity = state.cost.allow_temp_lock ? "1" : "0.42";
  };
  syncRateChips();

  const onCostChange = debounce(() => {
    savePrefs();
    if (getActiveTab() === "single") {
      markSingleTargetDirty();
    } else {
      solveQuadUI();
    }
  }, 120);

  const onAvailKeysChange = debounce(() => {
    savePrefs();
    if (getActiveTab() === "single") {
      if (!singleTargetDirty) solveSingleUI();
    } else {
      solveQuadUI();
    }
  }, 120);

  allowTemp.addEventListener("change", () => {
    state.cost.allow_temp_lock = allowTemp.checked;
    syncRateChips();
    onCostChange();
  });
  kps.addEventListener("input", () => {
    state.cost.keys_per_stone = Math.max(1, Number(kps.value) || 60);
    syncRateChips();
    onCostChange();
  });
  document.querySelectorAll(".rate-presets .chip-tac").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.cost.keys_per_stone = Number(btn.dataset.rate);
      state.cost.allow_temp_lock = true;
      allowTemp.checked = true;
      kps.value = state.cost.keys_per_stone;
      syncRateChips();
      onCostChange();
    });
  });
  availKeys.addEventListener("input", () => {
    state.available_keys = availKeys.value;
    onAvailKeysChange();
  });

  [
    [perm1, "perm_lock_1_stones"],
    [perm2, "perm_lock_2_stones"],
    [temp1, "temp_lock_1_keys"],
    [temp2, "temp_lock_2_keys"],
  ].forEach(([el, key]) => {
    el.addEventListener("input", () => {
      state.cost[key] = Math.max(0, Number(el.value) || 0);
      onCostChange();
    });
  });

  tempAdds.addEventListener("change", () => {
    state.cost.temp_lock_adds_roll_stone = tempAdds.checked;
    onCostChange();
  });

  document.getElementById("btn-advanced-rules").addEventListener("click", () => {
    document.getElementById("advanced-drawer").classList.toggle("hidden");
  });

  document.getElementById("btn-top-clear").addEventListener("click", () => {
    if (getActiveTab() === "single") {
      clearSingleGear();
    } else {
      clearQuadGear();
    }
  });

  document.querySelectorAll("#nav-tabs .nav-seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => switchToTab(btn.dataset.tab));
  });
}

// ---------------- TAB 1: UNIFIED SINGLE PIECE ----------------
let singleTargetDirty = false;
let singleReqSeq = 0;

function setSingleDirty(dirty) {
  singleTargetDirty = dirty;
  const btn = document.getElementById("btn-compute-single");
  const banner = document.getElementById("single-dirty-banner");
  if (btn) {
    btn.classList.toggle("is-dirty", dirty);
    const span = btn.querySelector("span");
    if (span) span.textContent = dirty ? "目标已更新 · 点击计算" : "执行最优解计算";
  }
  if (banner) {
    banner.classList.toggle("hidden", !dirty);
  }
}

function markSingleTargetDirty() {
  setSingleDirty(true);
}

const debouncedAutoSolveGear = debounce(() => {
  if (!singleTargetDirty) solveSingleUI();
}, 90);

function clearSingleGear() {
  state.single.slots = [null, null, null];
  state.single.tiers = [11, 11, 11];
  state.single.locks = [false, false, false];
  showAllActions = false;
  renderSingleEditor();
  if (!singleTargetDirty) solveSingleUI();
}

function renderSingleEditor() {
  const sg = state.single;
  const slotContainer = document.getElementById("eff-slot-editor");
  const used = new Set(sg.slots.filter(Boolean));
  const probs = ["100%", "50%", "30%"];

  slotContainer.innerHTML = [0, 1, 2]
    .map((i) => {
      const code = sg.slots[i];
      const tier = sg.tiers[i] || 11;
      const locked = sg.locks[i];
      const otherUsed = new Set([...used].filter((x) => x !== code));
      const pCls = tierPillClass(tier);

      return `
        <div class="ol-slot-card ${locked ? "is-locked" : ""}">
          ${locked ? `<span class="locked-corner-tag">LOCKED</span>` : ""}
          <div class="ol-slot-top">
            <div class="slot-meta-tag">
              <span class="sm-id">SLOT 0${i + 1}</span>
              <span class="sm-prob">${probs[i]}</span>
            </div>
            <select class="tac-select" data-slot="${i}">
              ${buildAffixOptionsHtml(code || "", otherUsed, true)}
            </select>
            <button class="svg-lock-btn ${locked ? "locked" : ""}" data-lock="${i}" ${!code ? "disabled" : ""} title="${locked ? "点击解除永久锁" : "标记为已用蓝石头永久锁"}">
              ${locked ? SVG.lockClosed : SVG.lockOpen}
            </button>
          </div>
          ${
            code
              ? `
            <div class="ol-slot-tier-row">
              <span style="font-size:11px;color:var(--text-muted);white-space:nowrap;">当前等级</span>
              <input type="range" min="1" max="15" value="${tier}" data-slottier="${i}" />
              <span class="tier-pill ${pCls}" id="slot-tier-lbl-${i}">T${tier} · ${affixPct(code, tier)}</span>
            </div>
          `
              : ""
          }
        </div>
      `;
    })
    .join("");

  // Live single-roll cost indicator (with inline SVG hexagonal Blue Stone)
  const kLocked = sg.locks.filter((v, i) => v && sg.slots[i]).length;
  const isFresh = !sg.slots[0];
  const rollCost = isFresh ? 1 : kLocked >= 3 ? 0 : 1 + kLocked;
  const costLabel = isFresh
    ? "首次晋升消耗"
    : kLocked >= 3
    ? "3 条全锁无法洗练"
    : `当前带锁单次洗练`;
  document.getElementById("live-roll-cost").innerHTML = `
    ${SVG.stone}
    <span>${costLabel}</span>
    <span class="roll-cost-num">${rollCost > 0 ? "×" + rollCost : "—"}</span>
  `;

  slotContainer.querySelectorAll("select.tac-select").forEach((sel) => {
    sel.addEventListener("change", () => {
      const idx = Number(sel.dataset.slot);
      sg.slots[idx] = sel.value || null;
      if (!sg.slots[idx]) sg.locks[idx] = false;
      else if (!sg.tiers[idx]) sg.tiers[idx] = 11;
      showAllActions = false;
      renderSingleEditor();
      if (!singleTargetDirty) solveSingleUI();
    });
  });

  slotContainer.querySelectorAll("button.svg-lock-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const idx = Number(btn.dataset.lock);
      if (!sg.slots[idx]) return;
      sg.locks[idx] = !sg.locks[idx];
      renderSingleEditor();
      if (!singleTargetDirty) solveSingleUI();
    });
  });

  slotContainer.querySelectorAll("[data-slottier]").forEach((rng) => {
    rng.addEventListener("input", () => {
      const idx = Number(rng.dataset.slottier);
      const t = Number(rng.value);
      sg.tiers[idx] = t;
      const lbl = document.getElementById(`slot-tier-lbl-${idx}`);
      if (lbl && sg.slots[idx]) {
        lbl.className = `tier-pill ${tierPillClass(t)}`;
        lbl.textContent = `T${t} · ${affixPct(sg.slots[idx], t)}`;
      }
      debouncedAutoSolveGear();
    });
  });

  // Mode toggle
  document.querySelectorAll("#eff-mode-seg .seg-mini-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.mode === sg.mode);
  });
  document.getElementById("eff-mode-count").classList.toggle("hidden", sg.mode !== "count");
  document.getElementById("eff-mode-score").classList.toggle("hidden", sg.mode !== "score");

  document.querySelectorAll("#eff-target-count .seg-mini-btn").forEach((b) => {
    b.classList.toggle("active", Number(b.dataset.cnt) === sg.target_count);
  });

  // Role Grid
  const roleGrid = document.getElementById("eff-role-grid");
  roleGrid.innerHTML = BOOT.affix_order
    .map((code) => {
      const a = BOOT.affixes[code];
      let cls = "ign";
      let stText = "忽略";
      let showTier = false;
      if (sg.forbidden.includes(code)) {
        cls = "forb";
        stText = "✕ 避雷";
      } else if (sg.required.includes(code)) {
        cls = "req";
        stText = "★ 必选";
        showTier = true;
      } else if (sg.desired.includes(code)) {
        cls = "des";
        stText = "✓ 有效";
        showTier = true;
      }
      const tgtT = sg.target_tiers[code] || 1;
      return `
        <div class="role-chip ${cls}">
          <div class="role-chip-click" data-code="${code}">
            <div class="rc-top">
              <span class="rc-name">${a.short}</span>
              <span class="rc-prob">${a.weight}%</span>
            </div>
            <span class="rc-state">${stText}</span>
          </div>
          ${
            showTier
              ? `<select class="rc-tier-select ${tgtT > 1 ? "has-goal" : ""}" data-tgttier="${code}">${buildTargetTierOptionsHtml(code, tgtT)}</select>`
              : ""
          }
        </div>
      `;
    })
    .join("");

  roleGrid.querySelectorAll(".role-chip-click").forEach((el) => {
    el.addEventListener("click", () => {
      const code = el.dataset.code;
      const isReq = sg.required.includes(code);
      const isDes = sg.desired.includes(code);
      const isForb = sg.forbidden.includes(code);

      sg.required = sg.required.filter((c) => c !== code);
      sg.desired = sg.desired.filter((c) => c !== code);
      sg.forbidden = sg.forbidden.filter((c) => c !== code);

      if (!isReq && !isDes && !isForb) {
        sg.desired.push(code);
      } else if (isDes && !isReq) {
        sg.required.push(code);
        sg.desired.push(code);
        if (sg.target_count < sg.required.length) {
          sg.target_count = Math.min(3, sg.required.length);
        }
      } else if (isReq) {
        sg.forbidden.push(code);
      }
      renderSingleEditor();
      markSingleTargetDirty();
    });
  });

  roleGrid.querySelectorAll(".rc-tier-select").forEach((sel) => {
    sel.addEventListener("change", () => {
      sg.target_tiers[sel.dataset.tgttier] = Number(sel.value) || 1;
      renderSingleEditor();
      markSingleTargetDirty();
    });
  });

  // Score Mode
  document.getElementById("eff-min-score").value = sg.min_score;
  const wList = document.getElementById("eff-weight-list");
  wList.innerHTML = BOOT.affix_order
    .map((code) => {
      const a = BOOT.affixes[code];
      const val = sg.weights[code] ?? 0;
      const tgtT = sg.target_tiers[code] || 1;
      return `
        <div class="weight-box">
          <label><span>${a.short}</span><span class="mono" style="color:var(--text-muted)">${a.weight}%</span></label>
          <input type="number" step="0.1" min="-5" max="5" value="${val}" data-wcode="${code}" />
          ${
            val > 0
              ? `<select class="rc-tier-select ${tgtT > 1 ? "has-goal" : ""}" data-wtgt="${code}">${buildTargetTierOptionsHtml(code, tgtT)}</select>`
              : ""
          }
        </div>
      `;
    })
    .join("");

  wList.querySelectorAll("input[data-wcode]").forEach((inp) => {
    inp.addEventListener(
      "input",
      debounce(() => {
        sg.weights[inp.dataset.wcode] = Number(inp.value) || 0;
        renderSingleEditor();
        markSingleTargetDirty();
      }, 150)
    );
  });

  wList.querySelectorAll("select[data-wtgt]").forEach((sel) => {
    sel.addEventListener("change", () => {
      sg.target_tiers[sel.dataset.wtgt] = Number(sel.value) || 1;
      markSingleTargetDirty();
    });
  });
}

function bindSingleStaticButtons() {
  document.getElementById("eff-reset-gear").addEventListener("click", clearSingleGear);
  document.getElementById("btn-compute-single").addEventListener("click", () => solveSingleUI());
  const bannerBtn = document.getElementById("btn-banner-compute");
  if (bannerBtn) bannerBtn.addEventListener("click", () => solveSingleUI());

  document.querySelectorAll("#eff-mode-seg .seg-mini-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.single.mode = btn.dataset.mode;
      renderSingleEditor();
      markSingleTargetDirty();
    });
  });

  document.querySelectorAll("#eff-target-count .seg-mini-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.single.target_count = Number(btn.dataset.cnt);
      renderSingleEditor();
      markSingleTargetDirty();
    });
  });

  document.getElementById("eff-min-score").addEventListener(
    "input",
    debounce((e) => {
      state.single.min_score = Number(e.target.value) || 1.0;
      markSingleTargetDirty();
    }, 150)
  );

  document.querySelectorAll("#batch-tier-btns .tier-preset-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const t = Number(btn.dataset.btier) || 1;
      const sg = state.single;
      for (const code of BOOT.affix_order) {
        const active =
          sg.mode === "score"
            ? (sg.weights[code] || 0) > 0
            : sg.required.includes(code) || sg.desired.includes(code);
        if (active) sg.target_tiers[code] = t;
      }
      renderSingleEditor();
      markSingleTargetDirty();
    });
  });
}

function buildApplyRingSvg(pct) {
  const r = 30;
  const circ = 2 * Math.PI * r;
  const clamped = Math.max(0, Math.min(100, pct));
  const dash = (clamped / 100) * circ;
  return `
    <svg class="ka-ring-svg" viewBox="0 0 76 76">
      <circle cx="38" cy="38" r="${r}" fill="none" stroke="#1E293B" stroke-width="6"/>
      <circle cx="38" cy="38" r="${r}" fill="none" stroke="#10B981" stroke-width="6"
        stroke-linecap="round"
        stroke-dasharray="${dash.toFixed(2)} ${circ.toFixed(2)}"
        transform="rotate(-90 38 38)"
        style="transition: stroke-dasharray 0.35s cubic-bezier(0.22, 1, 0.36, 1);"/>
      <text x="38" y="37" text-anchor="middle" class="ka-ring-pct">${pct}%</text>
      <text x="38" y="49" text-anchor="middle" class="ka-ring-lbl">应用变更</text>
    </svg>
  `;
}

function renderSingleResult(res) {
  const container = document.getElementById("eff-result-container");
  if (!res.feasible) {
    container.innerHTML = `<div class="error-box chamfer">${res.error || "目标不可达"}</div>`;
    return;
  }

  const ba = res.best_action;
  const ex = res.expected;
  const cmp = res.comparison;

  // 1. Hero Card: 下一步操作 (clean 4 KPIs, no redundant no-lock diff)
  let html = `
    <div class="hero-card chamfer ${ba.badge_style}">
      <div class="hero-top-row">
        <span class="next-step-tag"><i class="next-step-dot"></i>NEXT ACTION · 下一步操作</span>
        <span class="badge ${ba.badge_style}">${escapeHtml(ba.badge)}</span>
      </div>
      <div class="hero-title">${escapeHtml(ba.title)}</div>
      <div class="hero-sub">${escapeHtml(ba.subtitle)}</div>
      <div class="kpi-grid">
        <div class="kpi-box kpi-tac"><span>等效总蓝石头</span><strong>${ex.eq_stones}</strong></div>
        <div class="kpi-box kpi-mod"><span>实耗蓝石头</span><strong>${ex.stones}</strong></div>
        <div class="kpi-box kpi-key"><span>实耗自订密钥</span><strong>${ex.keys}</strong></div>
        <div class="kpi-box"><span>期望洗练次数</span><strong>${ex.rolls} 次</strong></div>
      </div>
    </div>
  `;

  // 2. 应用变更 或 维持不变 (with Inline SVG Ring Chart + properly escaped pills)
  if (res.keep_apply && !res.is_goal) {
    const ka = res.keep_apply;
    const itemsHtml = ka.top_apply
      .map((it) => {
        const leftContent = it.summary
          ? `<span class="ka-summary">🏆 <b>${escapeHtml(it.summary)}</b></span>`
          : `<div class="ka-pills">${it.is_goal ? `<span class="ka-trophy">🏆</span>` : ""}${it.pills
              .map(
                (p) =>
                  `<span class="slot-pill ${p.style}"><span class="sp-idx">${p.slot}:</span>${escapeHtml(p.text)}</span>`
              )
              .join("")}</div>`;
        return `
          <div class="ka-item ${it.is_goal ? "goal" : ""}">
            ${leftContent}
            <span class="ka-meta"><b>${it.prob}%</b> · 剩 <b>${it.new_v}</b> 石</span>
          </div>
        `;
      })
      .join("");

    html += `
      <div class="tac-panel chamfer">
        <div class="panel-head">
          <div class="panel-title-wrap">
            <span class="panel-code">DECIDE</span>
            <h2>点完【${ka.op_label}】后：应用变更 或 维持不变</h2>
          </div>
          <span class="mono" style="font-size:11.5px;color:#34D399;font-weight:700;">应用 ${ka.apply_total_prob}% / 维持 ${ka.keep_total_prob}%</span>
        </div>
        <div class="ka-layout">
          <div class="ka-ring-box">
            ${buildApplyRingSvg(ka.apply_total_prob)}
            <span class="ka-ring-sub">维持 ${ka.keep_total_prob}%</span>
          </div>
          <div class="ka-list">
            ${itemsHtml || `<div style="color:var(--text-muted);font-size:12px;">出现满足目标的新结果时点击「应用变更」，其余点击「维持不变」。</div>`}
          </div>
        </div>
      </div>
    `;
  }

  // 3. 当前词条与数值详情
  const slotRows = (res.slot_summary || [])
    .map((s) => {
      if (s.empty) {
        return `<tr><td class="mono"><b>SLOT 0${s.slot}</b></td><td colspan="3" style="color:var(--text-muted);">— 空栏位 —</td></tr>`;
      }
      let statusBadge = `<span class="badge neutral">无效词条</span>`;
      if (s.is_forbidden) statusBadge = `<span class="badge danger">✕ 避雷须洗掉</span>`;
      else if (s.is_desired && s.tier_met) statusBadge = `<span class="badge success">✓ 已达标</span>`;
      else if (s.is_desired && !s.tier_met) statusBadge = `<span class="badge warn">↑ 词条对·数值待提升</span>`;

      const tgtText = !s.is_desired
        ? "—"
        : s.target_tier === 1
        ? "不限等级"
        : `≥T${s.target_tier} (${s.target_pct}%) · 重设 ${s.hit_prob}%`;

      return `
        <tr>
          <td><span class="mono" style="color:var(--text-muted);margin-right:4px;">0${s.slot}</span><b>${s.short}</b> ${s.locked ? `<span style="color:var(--accent-tactical);">●</span>` : ""}</td>
          <td><span class="tier-pill ${tierPillClass(s.tier)}">T${s.tier} · ${s.value_pct}%</span></td>
          <td class="mono" style="font-size:11.5px;color:var(--text-secondary);">${tgtText}</td>
          <td>${statusBadge}</td>
        </tr>
      `;
    })
    .join("");

  html += `
    <div class="tac-panel chamfer">
      <div class="panel-head">
        <div class="panel-title-wrap">
          <span class="panel-code">STATUS</span>
          <h2>当前词条与数值详情</h2>
        </div>
        ${
          cmp && !res.is_goal && cmp.temp_lock_saving_eq > 0
            ? `<span class="mono" style="font-size:11.2px;color:var(--accent-key);">密钥方案省 ${cmp.temp_lock_saving_eq} 等效石</span>`
            : `<span class="mono" style="font-size:11.2px;color:var(--text-muted);">期望 ${ex.rolls} 次</span>`
        }
      </div>
      <table class="data-table">
        <thead><tr><th>栏位</th><th>当前数值</th><th>目标要求</th><th>状态</th></tr></thead>
        <tbody>${slotRows}</tbody>
      </table>
    </div>
  `;

  // 4. 永久锁（蓝石头）vs 临时锁（自订密钥）判断
  if (res.lock_verdict && res.lock_verdict.applicable) {
    const lv = res.lock_verdict;
    const top = lv.top_candidate;
    html += `
      <div class="tac-panel chamfer verdict-panel choice-${lv.choice}">
        <div class="panel-head">
          <div class="panel-title-wrap">
            <span class="panel-code">LOCK</span>
            <h2>永久锁（蓝石头）vs 临时锁（自订密钥）判断</h2>
          </div>
          <span class="badge ${lv.choice === "TEMP" ? "accent" : lv.choice === "PERM" ? "primary" : "success"}">
            ${lv.choice === "TEMP" ? "用临时锁" : lv.choice === "PERM" ? "用蓝石头硬锁" : "不锁最省"}
          </span>
        </div>
        <div class="verdict-headline">${lv.headline}</div>
        <div class="verdict-detail">${lv.detail}</div>
        ${lv.key_warning ? `<div class="verdict-warn">⚠ ${lv.key_warning}</div>` : ""}
        <div class="vs-mini-grid">
          <div class="vs-cell ${lv.choice === "FREE" ? "winner" : ""}">
            <span>不加新锁直接洗</span>
            <strong>${top.q_free !== null ? top.q_free + " 石" : "不可行"}</strong>
          </div>
          <div class="vs-cell ${lv.choice === "PERM" ? "winner" : ""}">
            <span>蓝石头永久锁 (${top.slot})</span>
            <strong>${top.q_perm !== null ? top.q_perm + " 石" : "—"}</strong>
          </div>
          <div class="vs-cell ${lv.choice === "TEMP" ? "winner" : ""}">
            <span>自订密钥临时锁 (${top.slot})</span>
            <strong>${top.q_temp !== null ? top.q_temp + " 等效石" : "未启用"}</strong>
          </div>
        </div>
      </div>
    `;
  }

  // 5. 可行操作期望排名（经典清晰 5 列表格样式）
  if (res.actions && res.actions.length > 0 && !res.is_goal) {
    const visible = showAllActions ? res.actions : res.actions.slice(0, 5);
    const hasMore = res.actions.length > 5;

    const rowsHtml = visible
      .map(
        (a) => `
        <tr class="${a.is_best ? "row-best" : ""}">
          <td>
            <div style="display:flex;align-items:center;gap:4px;">
              ${a.is_best ? `<span class="badge best-tag">BEST</span>` : ""}
              <span class="badge ${a.badge_style}">${a.badge}</span>
            </div>
          </td>
          <td><b>${a.title}</b></td>
          <td class="mono"><b>${a.eq_cost}</b></td>
          <td class="mono">${a.is_best ? `<span class="ar-delta-best">最优</span>` : `<span class="ar-delta-bad">+${a.delta}</span>`}</td>
          <td class="mono">${a.improve_prob !== null ? a.improve_prob + "%" : "-"}</td>
        </tr>
      `
      )
      .join("");

    html += `
      <div class="tac-panel chamfer">
        <div class="panel-head">
          <div class="panel-title-wrap">
            <span class="panel-code">RANK</span>
            <h2>可行操作期望排名（变更效果 + 重设数值）</h2>
          </div>
          ${
            hasMore
              ? `<button class="btn-tac-xs" id="btn-toggle-actions">${showAllActions ? "收起" : `展开全部 ${res.actions.length} 项`}</button>`
              : ""
          }
        </div>
        <table class="data-table">
          <thead>
            <tr><th>操作类型</th><th>具体方案</th><th>期望等效石</th><th>对比最优</th><th>提升率</th></tr>
          </thead>
          <tbody>${rowsHtml}</tbody>
        </table>
      </div>
    `;
  }

  container.innerHTML = html;

  const toggleBtn = document.getElementById("btn-toggle-actions");
  if (toggleBtn) {
    toggleBtn.addEventListener("click", () => {
      showAllActions = !showAllActions;
      renderSingleResult(lastSingleResult);
    });
  }
}

async function solveSingleUI() {
  const reqId = ++singleReqSeq;
  const bar = document.getElementById("single-loading-bar");
  const btn = document.getElementById("btn-compute-single");
  const btnSpan = btn ? btn.querySelector("span") : null;

  setSingleDirty(false);
  bar.classList.remove("hidden");
  if (btn) btn.disabled = true;
  if (btnSpan) btnSpan.textContent = "精确计算中…";

  const sg = state.single;
  try {
    const res = await apiCall("solve_unified", {
      slots: sg.slots,
      tiers: sg.tiers,
      locks: sg.locks,
      target: {
        mode: sg.mode,
        required: sg.required,
        desired: sg.desired,
        target_count: sg.target_count,
        target_tiers: sg.target_tiers,
        weights: sg.weights,
        min_score: sg.min_score,
        forbidden: sg.forbidden,
      },
      cost: state.cost,
      available_keys: state.available_keys,
    });
    if (reqId !== singleReqSeq) return;
    lastSingleResult = res;
    renderSingleResult(res);
  } finally {
    if (reqId === singleReqSeq) {
      bar.classList.add("hidden");
      if (btn) btn.disabled = false;
      if (btnSpan) btnSpan.textContent = singleTargetDirty ? "目标已更新 · 点击计算" : "执行最优解计算";
    }
  }
}

// ---------------- TAB 2: QUAD 4-PIECE PLANNER ----------------
function clearQuadGear() {
  state.quad.pieces = [0, 1, 2, 3].map(() => ({ slots: [null, null, null], locks: [false, false, false] }));
  renderQuadEditor();
  solveQuadUI();
}

function renderQuadEditor() {
  const grid = document.getElementById("quad-gear-grid");
  grid.innerHTML = BOOT.gear_slots
    .map((meta, pIdx) => {
      const piece = state.quad.pieces[pIdx];
      const used = new Set(piece.slots.filter(Boolean));
      const slotsHtml = [0, 1, 2]
        .map((sIdx) => {
          const code = piece.slots[sIdx];
          const locked = piece.locks[sIdx];
          const otherUsed = new Set([...used].filter((x) => x !== code));
          return `
            <div class="qslot-mini">
              <select class="tac-select q-sel" data-p="${pIdx}" data-s="${sIdx}">
                ${buildAffixOptionsHtml(code || "", otherUsed, true)}
              </select>
              <button class="svg-lock-mini ${locked ? "locked" : ""}" data-qp="${pIdx}" data-qs="${sIdx}" title="永久锁状态" ${!code ? "disabled" : ""}>
                ${locked ? SVG.lockClosed : SVG.lockOpen}
              </button>
            </div>
          `;
        })
        .join("");

      return `
        <div class="qgear-card">
          <div class="qgear-head">
            <div class="qgear-title">
              <span class="qgear-icon">${SVG.gear[meta.id] || ""}</span>
              <strong>${meta.name}</strong>
            </div>
            <span>${meta.en}</span>
          </div>
          ${slotsHtml}
        </div>
      `;
    })
    .join("");

  grid.querySelectorAll(".q-sel").forEach((sel) => {
    sel.addEventListener("change", () => {
      const p = Number(sel.dataset.p);
      const s = Number(sel.dataset.s);
      state.quad.pieces[p].slots[s] = sel.value || null;
      if (!state.quad.pieces[p].slots[s]) state.quad.pieces[p].locks[s] = false;
      renderQuadEditor();
      debouncedSolveQuad();
    });
  });

  grid.querySelectorAll(".svg-lock-mini").forEach((btn) => {
    btn.addEventListener("click", () => {
      const p = Number(btn.dataset.qp);
      const s = Number(btn.dataset.qs);
      if (!state.quad.pieces[p].slots[s]) return;
      state.quad.pieces[p].locks[s] = !state.quad.pieces[p].locks[s];
      renderQuadEditor();
      debouncedSolveQuad();
    });
  });

  document.getElementById("quad-min-total").value = state.quad.min_total_lines;
  const needsGrid = document.getElementById("quad-needs-grid");
  needsGrid.innerHTML = BOOT.affix_order
    .map((code) => {
      const a = BOOT.affixes[code];
      const cnt = state.quad.global_needs[code] || 0;
      return `
        <div class="need-card ${cnt > 0 ? "active" : ""}">
          <span class="nc-name">${a.short}</span>
          <div class="stepper">
            <button data-ndec="${code}">-</button>
            <span>${cnt}</span>
            <button data-ninc="${code}">+</button>
          </div>
        </div>
      `;
    })
    .join("");

  needsGrid.querySelectorAll("[data-ndec]").forEach((b) => {
    b.addEventListener("click", () => {
      const c = b.dataset.ndec;
      state.quad.global_needs[c] = Math.max(0, (state.quad.global_needs[c] || 0) - 1);
      renderQuadEditor();
      debouncedSolveQuad();
    });
  });
  needsGrid.querySelectorAll("[data-ninc]").forEach((b) => {
    b.addEventListener("click", () => {
      const c = b.dataset.ninc;
      state.quad.global_needs[c] = Math.min(4, (state.quad.global_needs[c] || 0) + 1);
      if (!state.quad.desired_pool.includes(c)) state.quad.desired_pool.push(c);
      const sumNeeds = Object.values(state.quad.global_needs).reduce((a, x) => a + (x || 0), 0);
      if (state.quad.min_total_lines < sumNeeds) state.quad.min_total_lines = Math.min(12, sumNeeds);
      renderQuadEditor();
      debouncedSolveQuad();
    });
  });

  const forbBox = document.getElementById("quad-forb-chips");
  forbBox.innerHTML = BOOT.affix_order
    .map((code) => {
      const active = state.quad.forbidden.includes(code);
      return `<button class="forb-chip ${active ? "active" : ""}" data-qf="${code}">${BOOT.affixes[code].short}</button>`;
    })
    .join("");
  forbBox.querySelectorAll(".forb-chip").forEach((b) => {
    b.addEventListener("click", () => {
      const c = b.dataset.qf;
      if (state.quad.forbidden.includes(c)) {
        state.quad.forbidden = state.quad.forbidden.filter((x) => x !== c);
      } else {
        state.quad.forbidden.push(c);
        state.quad.global_needs[c] = 0;
      }
      renderQuadEditor();
      debouncedSolveQuad();
    });
  });
}

const debouncedSolveQuad = debounce(() => solveQuadUI(), 180);

function bindQuadStaticButtons() {
  document.getElementById("btn-solve-quad").addEventListener("click", () => solveQuadUI());
  document.getElementById("quad-clear-all").addEventListener("click", clearQuadGear);
  document.getElementById("quad-min-total").addEventListener(
    "input",
    debounce((e) => {
      state.quad.min_total_lines = Math.max(1, Math.min(12, Number(e.target.value) || 1));
      solveQuadUI();
    }, 180)
  );
}

async function solveQuadUI() {
  const bar = document.getElementById("quad-loading-bar");
  const container = document.getElementById("quad-result-container");
  bar.classList.remove("hidden");

  try {
    const res = await apiCall("solve_quad", {
      pieces: state.quad.pieces,
      global_needs: state.quad.global_needs,
      desired_pool: state.quad.desired_pool,
      forbidden: state.quad.forbidden,
      min_total_lines: state.quad.min_total_lines,
      cost: state.cost,
      available_keys: state.available_keys,
    });

    if (!res.feasible) {
      container.innerHTML = `<div class="error-box chamfer">${res.error}</div>`;
      return;
    }

    const tot = res.totals;
    const nxt = res.next_stone_target;

    const progHtml = res.progress
      .map(
        (pr) => `
        <div class="prog-pill ${pr.done ? "done" : ""}">
          <span>${pr.name}</span>
          <b>${pr.current} / ${pr.target}</b>
        </div>
      `
      )
      .join("");

    let html = `
      <div class="hero-card chamfer ${res.all_done ? "success" : "info"}">
        <div class="hero-top-row">
          <span class="next-step-tag"><i class="next-step-dot"></i>NEXT ACTION · 下一步操作</span>
          <span class="badge ${res.all_done ? "success" : "info"}">
            ${res.all_done ? "四件套词条毕业" : "下一颗蓝石头最优投向"}
          </span>
        </div>
        <div class="hero-title">
          ${
            res.all_done
              ? "全身 4 件装备已全部凑齐目标词条！"
              : `优先砸【${nxt.slot_name}】→ ${nxt.best_action.title}`
          }
        </div>
        <div class="hero-sub">
          ${
            res.all_done
              ? "可点击下方部位「导入单件精算」，继续设定蓝字/黑字等级目标。"
              : `【${nxt.slot_name}】分配目标：[${nxt.assigned_required_names.join(" + ") || "任意有效"}]，预计该件还需 ${nxt.expected.eq_stones} 等效石（每条仅耗 ${nxt.cost_per_gain} 石）。`
          }
        </div>
        <div class="kpi-grid">
          <div class="kpi-box kpi-tac"><span>全身总等效石头</span><strong>${tot.eq_stones}</strong></div>
          <div class="kpi-box kpi-mod"><span>全身实耗蓝石头</span><strong>${tot.stones}</strong></div>
          <div class="kpi-box kpi-key"><span>全身实耗密钥</span><strong>${tot.keys}</strong></div>
          <div class="kpi-box"><span>全身期望洗练</span><strong>${tot.rolls} 次</strong></div>
        </div>
        <div class="prog-strip">${progHtml}</div>
      </div>
    `;

    const cardsHtml = res.pieces
      .map((p, idx) => {
        const rankBadge = p.is_done
          ? `<span class="badge success">已达标</span>`
          : p.priority_rank === 1
          ? `<span class="badge best-tag">PRIORITY #1</span>`
          : `<span class="badge neutral">优先级 #${p.priority_rank}</span>`;
        const lv = p.lock_verdict;
        const lockHint =
          !p.is_done && lv && lv.applicable
            ? `<div style="font-size:11.4px;color:${lv.choice === "TEMP" ? "var(--accent-key)" : lv.choice === "PERM" ? "var(--accent-module)" : "var(--accent-success)"};">🔑 ${lv.headline}</div>`
            : "";
        return `
          <div class="qres-card chamfer ${p.priority_rank === 1 ? "rank-1" : ""} ${p.is_done ? "done" : ""}">
            <div style="display:flex;justify-content:space-between;align-items:center;">
              <div class="qgear-title">
                <span class="qgear-icon">${SVG.gear[p.slot_id] || ""}</span>
                <strong style="font-size:14px;">${p.slot_name}</strong>
              </div>
              ${rankBadge}
            </div>
            <div class="tag-row">
              ${p.already_have.map((n) => `<span class="mini-tag have">✓ ${n}</span>`).join("")}
              ${p.missing.map((n) => `<span class="mini-tag miss">○ ${n}</span>`).join("")}
              ${p.extra_effective_count > 0 ? `<span class="mini-tag miss">+${p.extra_effective_count}条备选有效</span>` : ""}
              ${p.assigned_target_count === 0 ? `<span class="mini-tag have">无需投入</span>` : ""}
            </div>
            <div style="font-size:11.8px;color:#E2E8F0;background:var(--bg-card);padding:7px 8px;border-radius:6px;border:1px solid var(--border-subtle);">
              <div style="font-weight:700;margin-bottom:2px;">下一步：${p.best_action.title}</div>
              <div class="mono" style="font-size:11px;color:var(--text-muted);">期望 ${p.expected.eq_stones} 等效石（${p.expected.stones}石 + ${p.expected.keys}密钥）</div>
            </div>
            ${lockHint}
            <button class="btn-tac-xs send-to-single" data-pidx="${idx}" style="margin-top:auto;">
              → 导入单件精算（含等级）
            </button>
          </div>
        `;
      })
      .join("");

    html += `<div class="quad-result-grid">${cardsHtml}</div>`;

    if (res.blueprints && res.blueprints.length > 1) {
      const bpRows = res.blueprints
        .map(
          (bp) => `
          <tr class="${bp.rank === 1 ? "row-best" : ""}">
            <td class="mono"><b>#${bp.rank}</b></td>
            ${bp.assignments
              .map((a) => `<td>${a.affixes.join("+") || "无"}${a.extra > 0 ? ` (+${a.extra}有效)` : ""}</td>`)
              .join("")}
            <td class="mono"><b>${bp.total_eq}</b></td>
            <td class="mono">${bp.rank === 1 ? `<span class="ar-delta-best">全局最优</span>` : `<span class="ar-delta-bad">+${bp.delta}</span>`}</td>
          </tr>
        `
        )
        .join("");
      html += `
        <div class="tac-panel chamfer">
          <div class="panel-head">
            <div class="panel-title-wrap">
              <span class="panel-code">BLUEPRINT</span>
              <h2>全身毕业分工 Top 3 候选蓝图</h2>
            </div>
          </div>
          <table class="data-table">
            <thead><tr><th>方案</th><th>头盔</th><th>胸甲</th><th>手套</th><th>鞋子</th><th>总等效石</th><th>差距</th></tr></thead>
            <tbody>${bpRows}</tbody>
          </table>
        </div>
      `;
    }

    container.innerHTML = html;

    container.querySelectorAll(".send-to-single").forEach((btn) => {
      btn.addEventListener("click", () => {
        const pIdx = Number(btn.dataset.pidx);
        const pState = state.quad.pieces[pIdx];
        const pRes = res.pieces[pIdx];
        const sg = state.single;

        sg.slots = [...pState.slots];
        sg.locks = [...pState.locks];
        sg.tiers = [11, 11, 11];
        sg.mode = "count";
        sg.required = [...pRes.assigned_required];
        sg.desired = Array.from(new Set([...pRes.assigned_required, ...state.quad.desired_pool]));
        sg.target_count = Math.max(1, pRes.assigned_target_count || 1);
        sg.forbidden = [...state.quad.forbidden];

        renderSingleEditor();
        switchToTab("single");
      });
    });
  } finally {
    bar.classList.add("hidden");
  }
}

// ---------------- Init ----------------
async function init() {
  BOOT = await apiCall("get_bootstrap");
  loadPrefs();
  bindGlobalControls();
  bindSingleStaticButtons();
  bindQuadStaticButtons();

  renderSingleEditor();
  renderQuadEditor();
  await solveSingleUI();
}

init();
