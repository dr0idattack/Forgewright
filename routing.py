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
DEFAULT_POOL = ("opencode", "codex", "grok")
DEFAULT_SPECIALISTS = {"design": "antigravity", "sound": "antigravity"}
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

    m_override = re.search(r"\bmodel=([\w./:-]+)", desc)
    e_override = re.search(r"\beffort=([a-z]+)", desc)

    if agent in ("antigravity", "grok"):
        default_model, default_effort = tiers[agent]["art" if art else tier]
        model = m_override.group(1) if m_override and not NEVER_MODELS.search(m_override.group(1)) else default_model
        effort = e_override.group(1) if e_override else default_effort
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


def balance(agent, art, codex_ok, loads, opencode_ok=True, agy_ok=True, grok_ok=False, pool=None):
    """Spread general work over the least busy builder in `pool`. Specialists keep their builder.
    Art/hard never goes to opencode. Default pool keeps antigravity out of general builds (opencode, then codex)."""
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
    # Give opencode (local + free models) a -1 load bias so it takes two general builds before spilling
    # to paid Codex quota, saving Claude and Codex for planning, reviews, hard/art cards, and rescues.
    return min(candidates, key=lambda a: (loads.get(a, 0) - (1 if a == "opencode" else 0), candidates.index(a)))


def route_github_issue(issue, label, available_lanes, loads, lane_ok_map,
                       builder_fn=None, keyword_fn=None, specialists=None, pool=None):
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
    default_order = ("opencode", "claude", "codex", "grok")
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
    )
    if picked in available:
        return picked
    return available[0] if available else "opencode"
