"""Atomic per-issue session leases and canonical [agent=]/[model=] description tag sync."""
import fcntl
import json
import os
import re
import time

LEASE_TTL = 120  # seconds: covers a 2-min pass gap while a newly woken Cyrus/side session starts


def lease_path(lease_dir, key):
    return os.path.join(lease_dir, f"{re.sub(r'[^A-Za-z0-9_.-]+', '_', str(key))}.json")


def lease_active(lease_dir, key, now=None):
    """True when another pass or job claimed a live wake/spawn lease for key within its TTL."""
    if not lease_dir or not key:
        return False
    now = time.time() if now is None else now
    try:
        data = json.load(open(lease_path(lease_dir, key)))
        return now - float(data.get("ts", 0)) < float(data.get("ttl", LEASE_TTL))
    except (OSError, ValueError, TypeError):
        return False


def claim_lease(lease_dir, key, owner, ttl=LEASE_TTL, now=None):
    """Atomically claim a short-lived wake/spawn lease for key. Returns False if an active lease already exists."""
    if not lease_dir or not key:
        return True
    now = time.time() if now is None else now
    os.makedirs(lease_dir, exist_ok=True)
    path = lease_path(lease_dir, key)
    with open(path + ".lock", "w") as lf:
        fcntl.lockf(lf, fcntl.LOCK_EX)
        try:
            data = json.load(open(path))
            if now - float(data.get("ts", 0)) < float(data.get("ttl", LEASE_TTL)):
                return False
        except (OSError, ValueError, TypeError):
            pass
        tmp = f"{path}.{os.getpid()}.tmp"
        with open(tmp, "w") as f:
            json.dump({"owner": owner, "pid": os.getpid(), "ts": now, "ttl": ttl}, f)
        os.replace(tmp, path)
        return True


def retag_model(desc, model):
    tag = f"[model={model}]"
    new, n = re.subn(r"\\?\[model=[^\]\\]*\\?\]", lambda _: tag, desc or "", count=1)
    return new if n else f"{tag}\n\n{desc or ''}"


def sync_agent_tags(desc, text):
    """If text names [agent=X] or [model=Y] that differs from desc, return desc updated with those tags, else None.
    Cyrus reads agent/model from the issue description, so a comment-only override silently re-runs the old builder."""
    clean_desc = (desc or "").replace("\\", "")
    clean_text = (text or "").replace("\\", "")
    m_agent = re.search(r"\[agent=([A-Za-z0-9._:/-]+)\]", clean_text)
    m_model = re.search(r"\[model=([A-Za-z0-9._:/-]+)\]", clean_text)
    if not m_agent and not m_model:
        return None
    cur_agent = re.search(r"\[agent=([A-Za-z0-9._:/-]+)\]", clean_desc)
    cur_model = re.search(r"\[model=([A-Za-z0-9._:/-]+)\]", clean_desc)
    want_agent = m_agent.group(1) if m_agent else None
    want_model = m_model.group(1) if m_model else None
    changed = False
    out = desc or ""
    if want_agent and (not cur_agent or cur_agent.group(1) != want_agent):
        out, n = re.subn(r"\\?\[agent=[^\]\\]*\\?\]", lambda _: f"[agent={want_agent}]", out, count=1)
        if not n:
            out = f"[agent={want_agent}]\n\n{out}" if out else f"[agent={want_agent}]"
        changed = True
    if want_model and (not cur_model or cur_model.group(1) != want_model):
        out = retag_model(out, want_model)
        changed = True
    return out if changed else None
