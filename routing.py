"""Shared issue routing and model-tier selection for Linear and GitHub backends.

Pure functions with zero module-level I/O or host state so both backends share
the exact same classifier parsing, agent routing, load balancing, and tier rules.
"""
import json
import re
import sys

KINDS = ("art", "sound", "writing", "design", "code")
DIFFICULTIES = ("easy", "medium", "hard")
DIFFICULTY_TIER = {"easy": "easy", "medium": "exec", "hard": "plan"}
NEVER_MODELS = re.compile(r"astra|sol\b|argon", re.I)  # owner: never Astra or Sol; never Argon (2026-11-27)
TAG_RE = re.compile(r"(?:agent|builder)=[a-z]+")
DEFAULT_POOL = ("opencode", "codex", "antigravity", "grok")
DEFAULT_SPECIALISTS = {"design": "antigravity", "sound": "antigravity"}
DEFAULT_COST_WEIGHTS = {"opencode": 0.0, "antigravity": 0.30, "codex": 0.55, "claude": 0.85, "grok": 0.50}
OUTCOME_PERIOD = 28 * 86400
QUOTA_PERIOD = 7 * 86400
TRIAL_INTERVAL = 7 * 86400
PACE_WINDOW = 86400
PACE_FREE_RUNS = 3
VENDOR_ALIASES = {
    "agy": "antigravity", "antigravity": "antigravity",
    "local": "opencode", "oc": "opencode", "opencode": "opencode",
    "cl": "claude", "claude": "claude",
}


def canonical_vendor(name):
    s = str(name or "").strip().lower()
    return VENDOR_ALIASES.get(s, s)


def parse_dict_setting(val, name="setting"):
    """Parse a dict setting from TOML (dict) or env var (JSON object string); invalid strings warn and return {}."""
    if isinstance(val, dict):
        return val
    if isinstance(val, str) and val.strip():
        try:
            parsed = json.loads(val)
            if isinstance(parsed, dict):
                return parsed
            print(f"routing: {name} must be a JSON object, got {type(parsed).__name__}", file=sys.stderr)
        except ValueError as e:
            print(f"routing: invalid JSON for {name}: {e}", file=sys.stderr)
    return {}


def parse_list_setting(val):
    """Parse a vendor list setting from TOML (list/tuple) or env var (JSON list or comma-separated string)."""
    if isinstance(val, (list, tuple)):
        items = val
    elif isinstance(val, str) and val.strip():
        try:
            parsed = json.loads(val)
            items = parsed if isinstance(parsed, list) else [x.strip() for x in val.split(",") if x.strip()]
        except ValueError:
            items = [x.strip() for x in val.split(",") if x.strip()]
    else:
        return ()
    return tuple(canonical_vendor(x) for x in items if str(x).strip())


def merge_tiers(base, overrides):
    """Deep-merge projectcfg `tiers` overrides over default TIERS. Vendors whose base tiers are
    (model, effort) tuples (e.g. antigravity, grok) always normalize to 2-tuples so unpacking never fails."""
    merged = {v: dict(t) for v, t in (base or {}).items()}
    for vendor, tbl in parse_dict_setting(overrides, "tiers").items():
        if not isinstance(tbl, dict):
            continue
        cv = canonical_vendor(vendor)
        dst = merged.setdefault(cv, {})
        tuple_vendor = any(isinstance(v, tuple) for v in dst.values()) or cv in ("antigravity", "grok")
        for tier, val in tbl.items():
            default_effort = dst[tier][1] if isinstance(dst.get(tier), tuple) and len(dst[tier]) >= 2 else "medium"
            if isinstance(val, (list, tuple)):
                if tuple_vendor:
                    model = val[0] if len(val) >= 1 else ""
                    effort = val[1] if len(val) >= 2 else default_effort
                    dst[tier] = (model, effort)
                else:
                    dst[tier] = tuple(val)
            elif isinstance(val, str) and tuple_vendor:
                dst[tier] = (val, default_effort)
            else:
                dst[tier] = val
    return merged

PLANNING_WORDS = re.compile(
    r"\b(architect(ure)?|design|plan|planning|spec(ification)?|rfc|proposal|audit|"
    r"investigat(e|ion)|root[- ]?cause|review|research|strategy|roadmap|prd|schema|redesign)\b",
    re.I,
)
BUILD_WORDS = re.compile(r"\b(add|build|implement|fix|paint|make|create|wire|ship)\b", re.I)
EASY_WORDS = re.compile(r"\b(typo|rename|wording|label|colou?r|bump|tweak|small|simple|easy|one[- ]line)\b", re.I)


def _default_builder_for(description):
    m = re.search(r"(?:agent|builder)=([a-z]+)", (description or "").replace("\\", ""))
    return m.group(1) if m else "claude"


def is_planning_task(title, description, planning_words=PLANNING_WORDS, build_words=BUILD_WORDS):
    """Detect if an issue is open-ended planning/design vs concrete execution."""
    desc = (description or "").replace("\\", "")
    tier_m = re.search(r"\btier=(plan|exec)\b", desc, re.I)
    if tier_m:
        return tier_m.group(1).lower() == "plan"
    text = f"{title} {desc}"
    if re.search(r"(design only|no code|do not write code)", text, re.I):
        return True
    return bool(planning_words.search(text)) and not build_words.search(text)


def task_tier(title, description, plan_mark="Local model plan",
              planning_words=PLANNING_WORDS, build_words=BUILD_WORDS, easy_words=EASY_WORDS):
    """plan, exec (hard build) or easy (straightforward build)."""
    desc = (description or "").replace("\\", "")
    m = re.search(r"\btier=(plan|exec|easy)\b", desc, re.I)
    if m:
        return m.group(1).lower()
    if plan_mark in desc:
        return "easy"  # the work is already planned
    if is_planning_task(title, desc, planning_words=planning_words, build_words=build_words):
        return "plan"
    return "easy" if easy_words.search(f"{title} {desc}") else "exec"


def agent_config(agent, title, description, tiers, art=False, difficulty=None, plan_mark="Local model plan",
                 planning_words=PLANNING_WORDS, build_words=BUILD_WORDS, easy_words=EASY_WORDS):
    """Resolve model and effort for a given agent and issue context. The router's difficulty picks the tier
    (owner 2026-11-22: easy Haiku, medium Sonnet, hard Opus; owner 2026-12-22: Helium easy/med exec,
    Neon hard/plan/art); a tier= tag still wins; no label: keywords."""
    desc = (description or "").replace("\\", "")
    tier = task_tier(title, desc, plan_mark=plan_mark,
                     planning_words=planning_words, build_words=build_words, easy_words=easy_words)
    if difficulty in DIFFICULTY_TIER and not re.search(r"\btier=", desc):
        if not (agent == "antigravity" and tier == "plan" and difficulty in ("medium", "hard")):
            tier = DIFFICULTY_TIER[difficulty]
    if tier not in tiers.get(agent, {}):
        tier = "exec"

    m_override = re.search(r"\[model=([^\]\\]+)\]", desc) or re.search(r"\bmodel=([\w./:-]+)", desc)
    e_override = re.search(r"\beffort=([a-z]+)", desc)

    if agent in ("antigravity", "grok"):
        default_model, default_effort = tiers[agent]["art" if art else tier]
        model = m_override.group(1).strip() if m_override and not NEVER_MODELS.search(m_override.group(1)) else default_model
        if e_override:
            effort = e_override.group(1)
        elif re.search(r"\((?:Low|Medium|High|XHigh|Max)\)$", model or ""):
            effort = ""  # model name already encodes effort (e.g. "Claude Sonnet 5.5 (Medium)")
        else:
            effort = default_effort
        return {"agent": agent, "tier": tier, "model": model, "effort": effort}

    default_model = tiers.get(agent, {}).get(tier)
    if agent == "codex" and art:  # owner, Nov 15: Terra builds images, Luna builds code
        default_model = tiers["codex"]["plan"]
    if agent == "claude" and art:  # owner, Nov 19: only Opus drives `paint`; Haiku quits
        default_model = tiers["claude"]["art"]
    model = m_override.group(1) if m_override and not NEVER_MODELS.search(m_override.group(1)) else default_model
    return {"agent": agent, "tier": tier, "model": model}


def parse_label(text):
    """A valid {kind, difficulty, reason} from model output (fences and think blocks allowed), else None."""
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S)
    dec = json.JSONDecoder()
    for i, ch in enumerate(text):
        if ch != "{":
            continue
        try:
            v, _ = dec.raw_decode(text[i:])
        except ValueError:
            continue
        if isinstance(v, dict) and v.get("kind") in KINDS and v.get("difficulty") in DIFFICULTIES:
            return {"kind": v["kind"], "difficulty": v["difficulty"], "reason": str(v.get("reason", ""))[:80]}
    return None


def no_opencode(label):
    """Art and hard work never go to the weak free/local models."""
    return bool(label) and (label["kind"] == "art" or label["difficulty"] == "hard")


def is_specialist(label, specialists=None):
    """True when `label` matches an explicit specialist rule (so balance() must not move it)."""
    if not label:
        return False
    kind = label.get("kind")
    specs = dict(DEFAULT_SPECIALISTS)
    if specialists:
        specs.update(specialists)
    if kind in specs and not (kind == "writing" and label.get("difficulty") == "hard" and "writing" not in (specialists or {})):
        return True
    return kind == "writing" and label.get("difficulty") != "hard"


def route_agent(title, description, label=None, builder_fn=None, keyword_fn=None, specialists=None):
    """Pick the specialist agent for an issue, or 'codex' for general work to be load-balanced."""
    desc = (description or "").replace("\\", "")
    if TAG_RE.search(desc):
        return (builder_fn or _default_builder_for)(description)
    if re.search(r"model=(?:opus|sonnet|haiku|fable)\b", desc):
        return "claude"  # PLA-1052: a Claude model tag is Claude work; balance() must not move it to another vendor
    label = label or (keyword_fn(title, description) if keyword_fn else {"kind": "code", "difficulty": "medium"})
    kind = label["kind"]
    specs = dict(DEFAULT_SPECIALISTS)
    if specialists:
        specs.update(specialists)
    if kind in specs and not (kind == "writing" and label["difficulty"] == "hard" and "writing" not in (specialists or {})):
        return specs[kind]
    if kind == "writing" and label["difficulty"] != "hard":
        return "opencode"
    return "codex"


def merge_cost_weights(base, overrides):
    """Merge projectcfg `route_cost_weights` overrides over default subscription cost weights."""
    merged = dict(base or DEFAULT_COST_WEIGHTS)
    for vendor, val in parse_dict_setting(overrides, "route_cost_weights").items():
        try:
            merged[canonical_vendor(vendor)] = float(val)
        except (TypeError, ValueError):
            continue
    return merged


def recent_quota_hits(quota_hits, vendor, now=None, window=QUOTA_PERIOD):
    """Count recent quota hits for `vendor` within `window` seconds."""
    if not quota_hits:
        return 0
    raw = quota_hits.get(vendor) if isinstance(quota_hits, dict) else quota_hits
    if isinstance(raw, (int, float)):
        return int(raw)
    if not raw:
        return 0
    cutoff = (now - window) if now is not None else 0
    return sum(1 for ts in raw if isinstance(ts, (int, float)) and ts >= cutoff)


def vendor_stats(vendor, outcomes, model=None, kind=None, difficulty=None, now=None, window=OUTCOME_PERIOD):
    """Rolling 28-day outcome summary for `(vendor, model)`, preferring `(kind, difficulty)` when n >= 3."""
    cutoff = (now - window) if now is not None else 0
    rows = []
    for r in outcomes or ():
        if len(r) < 6 or r[0] < cutoff or r[1] != vendor:
            continue
        if model and r[2] and r[2] != model:
            continue
        rows.append(r)
    last_ts = max((r[0] for r in rows), default=None)
    day_cutoff = (now - PACE_WINDOW) if now is not None else None
    runs_24h = sum(1 for r in rows if day_cutoff is not None and r[0] >= day_cutoff)
    if kind and difficulty:
        bucket = [r for r in rows if r[3] == kind and r[4] == difficulty]
        if len(bucket) >= 3:
            rows = bucket
    n = len(rows)
    passes = sum(1 for r in rows if r[5] == "pass_1st")
    takeovers = sum(1 for r in rows if r[5] in ("takeover", "hang"))
    times = sorted(r[6] for r in rows if len(r) > 6 and isinstance(r[6], (int, float)) and r[6] > 0)
    median_s = times[len(times) // 2] if times else None
    return {
        "n": n,
        "passes": passes,
        "takeovers": takeovers,
        "pass_rate": (passes + 3 * 0.60) / (n + 3),
        "takeover_rate": takeovers / (n + 3),
        "median_s": median_s,
        "last_ts": last_ts,
        "runs_24h": runs_24h,
    }


def builder_score(vendor, outcomes=None, model=None, kind=None, difficulty=None, load=0,
                  quota_hits=0, cost_weights=None, now=None):
    """Deterministic score combining 1st-try pass rate, takeovers/hangs, speed, subscription cost,
    recent quota pressure, 24h pacing (for paid subs), active load, and periodic trial exploration."""
    stats = vendor_stats(vendor, outcomes or (), model=model, kind=kind, difficulty=difficulty, now=now)
    weights = DEFAULT_COST_WEIGHTS if cost_weights is None else {**DEFAULT_COST_WEIGHTS, **cost_weights}
    cost = weights.get(vendor, 0.50)
    cost_pen = cost * 0.35
    fail_pen = stats["takeover_rate"] * 0.35
    median_s = stats["median_s"]
    speed_pen = 0.0 if median_s is None else min(0.25, max(0.0, (median_s - 300.0) / 3600.0) * 0.25)
    q_count = recent_quota_hits(quota_hits, vendor, now=now) if isinstance(quota_hits, dict) else int(quota_hits or 0)
    quota_pen = min(0.30, 0.10 * max(0, q_count))
    pace_pen = min(0.20, 0.04 * max(0, stats["runs_24h"] - PACE_FREE_RUNS)) if cost > 0 else 0.0
    load_pen = 0.25 * max(0, load)
    has_history = bool(outcomes)
    needs_trial = stats["n"] < 3 or (now is not None and stats["last_ts"] is not None and now - stats["last_ts"] >= TRIAL_INTERVAL)
    explore = 0.15 if (has_history and load == 0 and needs_trial) else 0.0
    return stats["pass_rate"] - fail_pen - cost_pen - speed_pen - quota_pen - pace_pen - load_pen + explore


def balance(agent, art, codex_ok, loads, opencode_ok=True, agy_ok=True, grok_ok=False, pool=None,
            outcomes=None, models=None, quota_hits=None, cost_weights=None, kind=None, difficulty=None, now=None):
    """Pick the highest-scoring healthy builder in `pool`. Specialists keep their builder.
    Art/hard never goes to opencode. Cold start prefers opencode twice, then codex, then antigravity."""
    if agent != "codex":
        return agent
    candidates = list(DEFAULT_POOL if pool is None else pool)
    if art and "opencode" in candidates:
        candidates.remove("opencode")
    if not codex_ok and "codex" in candidates:
        candidates.remove("codex")
    if not opencode_ok and "opencode" in candidates:
        candidates.remove("opencode")
    if not agy_ok and "antigravity" in candidates:
        candidates.remove("antigravity")
    if not grok_ok and "grok" in candidates:
        candidates.remove("grok")
    if not candidates:
        return "claude"
    return max(
        candidates,
        key=lambda a: (
            round(builder_score(
                a, outcomes=outcomes, model=(models or {}).get(a), kind=kind, difficulty=difficulty,
                load=loads.get(a, 0), quota_hits=quota_hits, cost_weights=cost_weights, now=now,
            ), 6),
            -candidates.index(a),
        ),
    )


def route_github_issue(issue, label, available_lanes, loads, lane_ok_map,
                       builder_fn=None, keyword_fn=None, specialists=None, pool=None,
                       outcomes=None, models=None, quota_hits=None, cost_weights=None, now=None):
    """Route an untagged GitHub issue using the same route_agent -> balance logic as Linear,
    restricted to the project's enabled and healthy GitHub lanes."""
    title = issue.get("title") or ""
    desc = issue.get("description") or ""
    available = tuple(available_lanes)
    agent = route_agent(title, desc, label, builder_fn=builder_fn, keyword_fn=keyword_fn, specialists=specialists)
    specialist = is_specialist(label, specialists=specialists) or bool(TAG_RE.search(desc.replace("\\", "")))
    if agent != "codex" or specialist:
        if agent in available and lane_ok_map.get(agent, True):
            return agent
        if "claude" in available and lane_ok_map.get("claude", True):
            return "claude"
        # Fall through to balance over whatever lanes are enabled and up
        agent = "codex"
    default_order = ("opencode", "claude", "codex", "antigravity", "grok")
    order = tuple(pool) if pool else default_order
    enabled_pool = tuple(l for l in order if l in available and lane_ok_map.get(l, True))
    picked = balance(
        agent,
        no_opencode(label),
        codex_ok=lane_ok_map.get("codex", False),
        loads=loads,
        opencode_ok=lane_ok_map.get("opencode", True),
        agy_ok=lane_ok_map.get("antigravity", True),
        grok_ok=lane_ok_map.get("grok", False),
        pool=enabled_pool,
        outcomes=outcomes,
        models=models,
        quota_hits=quota_hits,
        cost_weights=cost_weights,
        kind=(label or {}).get("kind"),
        difficulty=(label or {}).get("difficulty"),
        now=now,
    )
    if picked in available:
        return picked
    return available[0] if available else "opencode"
