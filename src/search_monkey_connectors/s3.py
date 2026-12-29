"""How to talk to storage that speaks S3: the signature, and what its answers mean. The control plane uses it too."""

import hashlib
import hmac
import re
import xml.etree.ElementTree as ElementTree
from datetime import datetime, timezone
from urllib.parse import quote, urlsplit

NOTHING = hashlib.sha256(b"").hexdigest()


def signed(method: str, endpoint: str, path: str, query: dict[str, str], region: str, key_id: str, secret: str,
           now: float, extra: dict[str, str] | None = None, content: str = NOTHING) -> tuple[str, dict[str, str]]:
    """The whole address, and the headers with AWS's signature, version 4. path is as people write it. content: the
    SHA-256 of what is sent."""
    host = urlsplit(endpoint).netloc
    path = quote(path, safe="/-_.~")
    line = "&".join(f"{quote(k, safe='-_.~')}={quote(v, safe='-_.~')}" for k, v in sorted(query.items()))
    when = datetime.fromtimestamp(now, timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    headers = {"host": host, "x-amz-content-sha256": content, "x-amz-date": when} | (extra or {})
    names = ";".join(sorted(headers))
    listed = "".join(f"{name}:{headers[name].strip()}\n" for name in sorted(headers))
    canonical = f"{method}\n{path}\n{line}\n{listed}\n{names}\n{content}"
    scope = f"{when[:8]}/{region}/s3/aws4_request"
    text = f"AWS4-HMAC-SHA256\n{when}\n{scope}\n{hashlib.sha256(canonical.encode()).hexdigest()}"
    key = f"AWS4{secret}".encode()
    for part in (when[:8], region, "s3", "aws4_request"):
        key = hmac.new(key, part.encode(), hashlib.sha256).digest()
    signature = hmac.new(key, text.encode(), hashlib.sha256).hexdigest()
    if key_id:  # without one, the bucket must be open to everyone
        headers["authorization"] = (
            f"AWS4-HMAC-SHA256 Credential={key_id}/{scope},SignedHeaders={names},Signature={signature}")
    return f"{endpoint}{path}" + (f"?{line}" if line else ""), headers


REASONS = {
    "AccessDenied": "the key or its secret is wrong, or it may not read this bucket",
    "InvalidAccessKeyId": "the storage does not know this key ID",
    "SignatureDoesNotMatch": "the secret key is wrong",
    "NoSuchBucket": "there is no such bucket",
    "NoSuchKey": "the file is gone",
    "PreconditionFailed": "the file has changed meanwhile",
    "AuthorizationHeaderMalformed": "the region is probably wrong",
    "RequestTimeTooSkewed": "the clocks of this server and the storage differ too much",
}


def reason(status: int, body: bytes) -> str:
    try:
        code = ElementTree.fromstring(body).findtext("Code") or ""
    except ElementTree.ParseError:
        code = ""
    if status in (301, 307, 308):
        return "the bucket is at another address or in another region"
    if code in REASONS:
        return REASONS[code]
    if status == 412:
        return REASONS["PreconditionFailed"]
    return f"it answered with status {status}" + (f" ({code})" if re.fullmatch(r"\w{1,60}", code) else "")
