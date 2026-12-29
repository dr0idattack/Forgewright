"""Minimal App Store Connect API client (read-only use by the status page).
FACTORY_ASC_APPS=repo:app id,... names each project's app; FACTORY_ASC_APP_ID alone names the primary project's."""
import base64, json, os, subprocess, sys, time, urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # the shared scripts in the repo root
from localcfg import get  # noqa: E402

KID, ISS = get("FACTORY_ASC_KEY_ID"), get("FACTORY_ASC_ISSUER_ID")
KEY = os.path.expanduser(f"~/.appstoreconnect/private_keys/AuthKey_{KID}.p8")
APP = get("FACTORY_ASC_APP_ID")
_b = lambda d: base64.urlsafe_b64encode(d).rstrip(b"=")


def token():
    h = _b(json.dumps({"alg": "ES256", "kid": KID, "typ": "JWT"}).encode()); now = int(time.time())
    p = _b(json.dumps({"iss": ISS, "iat": now, "exp": now + 1100, "aud": "appstoreconnect-v1"}).encode())
    der = subprocess.run(["openssl", "dgst", "-sha256", "-sign", KEY], input=h + b"." + p, capture_output=True, check=True).stdout
    i = 2 if der[1] < 0x80 else 3
    rl = der[i + 1]; r = der[i + 2:i + 2 + rl]; j = i + 2 + rl; sl = der[j + 1]; s = der[j + 2:j + 2 + sl]
    sig = r.lstrip(b"\0").rjust(32, b"\0") + s.lstrip(b"\0").rjust(32, b"\0")
    return (h + b"." + p + b"." + _b(sig)).decode()


def get(path):
    req = urllib.request.Request("https://api.appstoreconnect.apple.com" + path, headers={"Authorization": "Bearer " + token()})
    return json.load(urllib.request.urlopen(req, timeout=20))
