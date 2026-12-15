"""Phone push through ntfy (owner 2026-12-06): the owner is often away from linuxbox, so every owner alert
also goes to the ntfy topic FACTORY_NTFY_TOPIC in factory.local.env. Keep the text short: card numbers and titles."""
import os
import urllib.request

from localcfg import get

SERVER = "https://ntfy.sh"


def push(title, text, url="", priority="high", limit=500):
    """Send one push. Returns True when sent. No topic, or a network error, never stops the factory."""
    topic = get("FACTORY_NTFY_TOPIC")
    if not topic or os.environ.get("FORGEWRIGHT_NO_POPUPS") or os.environ.get("FORGEWRIGHT_NO_PHONE"):
        return False
    headers = {"Title": title.encode("ascii", "replace").decode()[:200], "Priority": priority, "Tags": "robot"}
    if url:
        headers["Click"] = url
    req = urllib.request.Request(f"{SERVER}/{topic}", data=(text or title)[:limit].encode(), headers=headers, method="POST")
    try:
        urllib.request.urlopen(req, timeout=15)
        return True
    except OSError:
        return False
