"""How to sign requests to Azure Blob Storage and Google. The control plane uses it too."""

import base64
import hashlib
import hmac
import json
from email.utils import formatdate
from urllib.parse import quote, urlencode

AZURE_VERSION = "2023-11-03"
GOOGLE = "https://storage.googleapis.com"
TOKENS = "https://oauth2.googleapis.com/token"
TOKEN_SECONDS = 3000  # they last an hour
READ, WRITE, READ_DRIVE = "devstorage.read_only", "devstorage.read_write", "drive.readonly"  # what a token of Google is for


def azure_host(account: str) -> str:
    return f"{account}.blob.core.windows.net"


def for_azure(method: str, account: str, secret: str, path: str, query: dict[str, str], more: dict[str, str], now: float,
              size: int = 0) -> tuple[str, dict[str, str]]:
    """The whole address, and the headers. secret: an access key, a SAS token, or empty if everyone may read. path is as
    people write it. size: of what is sent."""
    path = quote(path, safe="/-_.~")
    headers = {"x-ms-date": formatdate(now, usegmt=True), "x-ms-version": AZURE_VERSION} | more
    token = secret if "sig=" in secret else ""
    if secret and not token:  # https://learn.microsoft.com/rest/api/storageservices/authorize-with-shared-key
        named = sorted(name for name in headers if name.startswith("x-ms-"))
        lines = [method, "", "", str(size or ""), "", "", "", "", headers.get("if-match", ""), "", "", "", *(f"{name}:{headers[name]}" for name in named),
                 f"/{account}{path}", *(f"{name}:{value}" for name, value in sorted(query.items()))]
        signature = hmac.new(base64.b64decode(secret), "\n".join(lines).encode(), hashlib.sha256).digest()
        headers["authorization"] = f"SharedKey {account}:{base64.b64encode(signature).decode()}"
    line = "&".join(filter(None, (urlencode(query, quote_via=quote), token)))
    return f"https://{azure_host(account)}{path}" + (f"?{line}" if line else ""), headers


def google_claim(secret: str, scope: str, now: float) -> bytes:
    """What to send to TOKENS as a form, to get a token for this key file."""
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding

    known = json.loads(secret)
    claim = {"iss": known["client_email"], "scope": f"https://www.googleapis.com/auth/{scope}", "aud": TOKENS,
             "iat": int(now), "exp": int(now) + 3600}
    text = b".".join(_url64(json.dumps(one).encode()) for one in ({"alg": "RS256", "typ": "JWT"}, claim))
    key = serialization.load_pem_private_key(known["private_key"].encode(), None)
    asked = text + b"." + _url64(key.sign(text, padding.PKCS1v15(), hashes.SHA256()))
    return urlencode({"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": asked.decode()}).encode()


def _url64(content: bytes) -> bytes:
    return base64.urlsafe_b64encode(content).rstrip(b"=")
