"""Buckets at each service. The requests were tried against Amazon, Google, Azurite and rclone; here a small stand-in answers."""

import base64
import hashlib
import json
from urllib.parse import parse_qs, unquote

import httpx
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from search_monkey_connectors import collect
from search_monkey_connectors.bucket import Bucket, check_key
from search_monkey_connectors.collect import Collector, Fetcher, look
from search_monkey_connectors.flow import _bucket, check, host_of, signs_in, simple
from search_monkey_connectors.reach import Refused

ACCOUNT_KEY = base64.b64encode(b"k" * 64).decode()
RSA = rsa.generate_private_key(65537, 2048)
GOOGLE = {"type": "service_account", "client_email": "reader@x.iam.gserviceaccount.com", "project_id": "x", "private_key": RSA.private_bytes(
    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()}
STEPS = {
    "amazon": {"bucket": "reports", "key_id": "AKIA1", "folder": "2026"},
    "other": {"service": "other", "address": "s3.example.com:9000", "bucket": "reports", "key_id": "AKIA1", "folder": "2026"},
    "azure": {"service": "azure", "address": "contoso", "bucket": "reports", "folder": "2026"},
    "google": {"service": "google", "bucket": "reports", "folder": "2026"},
}
KEYS = {"amazon": "secret", "other": "secret", "azure": ACCOUNT_KEY, "google": check_key("google", json.dumps(GOOGLE))}
BEGINS = {"amazon": "s3://reports", "other": "https://s3.example.com:9000/reports", "azure": "https://contoso.blob.core.windows.net/reports", "google": "gs://reports"}
WHEN = {"amazon": "2026-03-01T10:00:00.000Z", "other": "2026-03-01T10:00:00Z", "azure": "Sun, 01 Mar 2026 10:00:00 GMT", "google": "2026-03-01T10:00:00.123456Z"}


class Cloud:
    """All four services, with two files on each page of a list."""

    def __init__(self, service):
        self.service, self.asked, self.region, self.tokens, self.most = service, [], "us-east-1", 0, 2
        self.files = {"2026/a/plan #1.pdf": b"%PDF plan", "2026/b.docx": b"PK b", "2026/.hidden.pdf": b"%PDF", "2026/c.xlsx": b"PK", "2025/old.pdf": b"%PDF"}

    def __call__(self, request):
        host, query = request.headers["host"], {key: one[0] for key, one in parse_qs(request.url.query.decode()).items()}
        path = unquote(request.url.raw_path.decode().partition("?")[0])
        assert request.url.host == "93.184.215.14" and request.extensions["sni_hostname"] == host.partition(":")[0]
        self.asked.append((host, path, query, request.headers))
        if host == "oauth2.googleapis.com":
            return self.token(request)
        refused = self.refuse(request)
        if refused:
            return refused
        name = path.partition("/o/")[2] if self.service == "google" else path.removeprefix("/reports").removeprefix("/")
        if name:
            wanted = query.get("ifGenerationMatch") or request.headers["if-match"].strip('"')
            if name not in self.files:
                return httpx.Response(404)
            return httpx.Response(200, content=self.files[name]) if wanted == self.tag(name) else httpx.Response(412)
        names = sorted(one for one in self.files if one.startswith(query["prefix"]))
        begin = int(query.get("continuation-token") or query.get("marker") or query.get("pageToken") or 0)
        return self.page(names[begin:begin + self.most], str(begin + self.most) if len(names) > begin + self.most else "")

    def tag(self, name):
        return str(int(hashlib.sha256(self.files[name]).hexdigest()[:8], 16))

    def refuse(self, request):
        if self.service in ("amazon", "other") and f"/{self.region}/s3/" not in request.headers.get("authorization", f"/{self.region}/s3/"):
            return httpx.Response(400, content=f"<Error><Code>AuthorizationHeaderMalformed</Code><Region>{self.region}</Region></Error>".encode())
        return None

    def token(self, request):
        self.tokens += 1
        head, claim, signature = parse_qs(request.content.decode())["assertion"][0].split(".")
        RSA.public_key().verify(base64.urlsafe_b64decode(signature + "=="), f"{head}.{claim}".encode(), padding.PKCS1v15(), hashes.SHA256())
        claim = json.loads(base64.urlsafe_b64decode(claim + "=="))
        assert claim["iss"] == GOOGLE["client_email"] and claim["scope"].endswith("read_only")
        return httpx.Response(200, json={"access_token": f"token-{self.tokens}"})

    def page(self, names, after):
        when = WHEN[self.service]
        if self.service == "google":
            items = [{"name": one, "size": str(len(self.files[one])), "updated": when, "generation": self.tag(one)} for one in names]
            return httpx.Response(200, json={"items": items} | ({"nextPageToken": after} if after else {}))
        if self.service == "azure":
            text = "".join(f"<Blob><Name>{one}</Name><Properties><Last-Modified>{when}</Last-Modified><Etag>{self.tag(one)}</Etag>"
                           f"<Content-Length>{len(self.files[one])}</Content-Length></Properties></Blob>" for one in names)
            return httpx.Response(200, content=f"\ufeff<EnumerationResults><Blobs>{text}<Blob><Name>2026/folder</Name><Properties><ResourceType>directory"
                                               f"</ResourceType></Properties></Blob></Blobs><NextMarker>{after}</NextMarker></EnumerationResults>".encode())
        text = "".join(f"<Contents><Key>{one}</Key><Size>{len(self.files[one])}</Size><LastModified>{when}</LastModified>"
                       f"<ETag>&quot;{self.tag(one)}&quot;</ETag></Contents>" for one in names)
        return httpx.Response(200, content=f'<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">{text}<IsTruncated>{str(bool(after)).lower()}'
                                           f"</IsTruncated><NextContinuationToken>{after}</NextContinuationToken></ListBucketResult>".encode())


@pytest.fixture(params=list(STEPS))
def cloud(request):
    return Cloud(request.param)


@pytest.fixture
def out(tmp_path):
    (tmp_path / "out").mkdir()
    return tmp_path / "out"


def opened(cloud, secret=None, ip="93.184.215.14", allowed=False, **change):
    step = _bucket(**STEPS[cloud.service] | change)
    return Bucket(step, KEYS[cloud.service] if secret is None else secret, allowed, lambda host, port: [ip], httpx.MockTransport(cloud), lambda: 1_790_000_000.0)


def drawn(cloud, **change):
    return check(simple([{"kind": "bucket"} | STEPS[cloud.service] | change]))


def run(cloud, out, known=None, **given):
    for one in out.iterdir():
        one.unlink()
    return Collector({"flow": drawn(cloud), "known": known or {}}, out, Fetcher(httpx.MockTransport(lambda request: None)), lambda step: opened(cloud, **given)).run()


def fetched(cloud):
    return [path for _, path, _, _ in cloud.asked if "plan" in path or "b.docx" in path]


def test_a_folder_of_it_is_collected(cloud, out):
    found, begin = run(cloud, out), BEGINS[cloud.service]
    assert {address: one["name"] for address, one in found["files"].items()} == {
        f"{begin}/2026/a/plan%20%231.pdf": "reports/a/plan #1.pdf", f"{begin}/2026/b.docx": "reports/b.docx"}
    one = found["files"][f"{begin}/2026/a/plan%20%231.pdf"]
    assert (out / one["file"]).read_bytes() == b"%PDF plan" and one["modified"] == "Sun, 01 Mar 2026 10:00:00 GMT"
    assert found["whole"] and not found["failed"] and found["left_out"] == {".xlsx": 1} and found["host_keys"] == {}
    assert cloud.tokens == (cloud.service == "google")


def test_only_what_is_new_or_changed_is_fetched(cloud, out):
    known = run(cloud, out)["files"]
    cloud.asked.clear()
    cloud.files["2026/b.docx"] = b"PK another"
    found = run(cloud, out, known)
    assert len(fetched(cloud)) == 1 and "b.docx" in fetched(cloud)[0] and len(found["files"]) == 2 and found["whole"]


def test_a_look_fetches_nothing(cloud, out):
    found = look({"flow": drawn(cloud)}, out, Fetcher(httpx.MockTransport(lambda request: None)), lambda step: opened(cloud))
    assert found["count"] == 2 and found["kinds"] == {".pdf": 1, ".docx": 1} and not fetched(cloud)


def test_what_changes_meanwhile_waits(cloud, out):
    with opened(cloud) as bucket:
        file = next(bucket.files("2026"))
        cloud.files[file.path] = b"%PDF other"
        with pytest.raises(Refused, match="changed meanwhile"):
            bucket.fetch(file, out / "x", 100, 5)
        del cloud.files[file.path]
        with pytest.raises(Refused, match="no such file") as gone:
            bucket.fetch(file, out / "x", 100, 5)
        assert gone.value.gone
        with pytest.raises(Refused, match="larger than"):
            bucket.fetch(list(bucket.files("2026"))[0], out / "x", 2, 5)


@pytest.mark.parametrize("status, body, secret, why", [
    (403, b"", None, "The storage refused"), (403, b"", "", "a key is needed"), (404, b"", None, "of the name reports"), (200, b"<html>", None, "The storage sent")])
def test_a_storage_that_refuses(cloud, status, body, secret, why):
    cloud.refuse = lambda request: httpx.Response(status, content=body)
    open_ = {"open": True, "key_id": ""} if secret == "" else {}
    with opened(cloud, secret, **open_) as bucket, pytest.raises(Refused, match=why) as told:
        list(bucket.files(""))
    assert KEYS[cloud.service] not in str(told.value)


def test_one_that_is_open_to_everyone_gets_no_key(cloud):
    with opened(cloud, "", open=True) as bucket:
        assert len(list(bucket.files("2026"))) == 3
    assert not cloud.tokens and not any("authorization" in headers for *_, headers in cloud.asked)
    assert signs_in({"kind": "bucket"} | _bucket(**STEPS[cloud.service] | {"open": True})) == ""


def test_a_private_network_is_refused_unless_it_is_allowed(cloud):
    for ip, allowed in (("192.168.1.9", False), ("127.0.0.1", True), ("169.254.169.254", True)):
        with opened(cloud, ip=ip, allowed=allowed) as bucket, pytest.raises(Refused, match="private network"):
            list(bucket.files(""))
    assert not cloud.asked


def test_a_bucket_in_another_region_is_found(out):
    cloud = Cloud("amazon")
    cloud.region = "eu-central-1"
    assert len(run(cloud, out)["files"]) == 2
    assert [host for host, *_ in cloud.asked[:3]] == ["s3.us-east-1.amazonaws.com", "s3.eu-central-1.amazonaws.com", "s3.eu-central-1.amazonaws.com"]
    cloud = Cloud("other")
    cloud.region = "garage"
    assert len(run(cloud, out)["files"]) == 2 and {host for host, *_ in cloud.asked} == {"s3.example.com:9000"}


def test_what_azure_is_sent():
    """The signature is one that Azurite, Microsoft's stand-in for Azure, took."""
    cloud = Cloud("azure")
    with opened(cloud) as bucket:
        list(bucket.files("2026"))
    assert cloud.asked[0][3]["authorization"] == "SharedKey contoso:c613KVjF164yUiKNZLcFEqzIzGHjPHc3USI2l5+yRG0="
    token = check_key("azure", "https://contoso.blob.core.windows.net/reports?sp=rl&sv=2022-11-02&sig=a%2Bb%3D")
    with opened(cloud, token) as bucket:
        list(bucket.files("2026"))
    assert cloud.asked[-1][2]["sig"] == "a+b=" and "authorization" not in cloud.asked[-1][3]


def test_it_gives_up_when_the_storage_is_gone(out, monkeypatch):
    cloud = Cloud("amazon")
    cloud.most = 100
    cloud.files |= {f"2026/{i:02d}.pdf": b"%PDF" for i in range(20)}

    def broken(request):
        if "/2026/" in str(request.url):
            raise httpx.ConnectError("no")
        return cloud(request)

    found = Collector({"flow": drawn(cloud), "known": {}}, out, Fetcher(httpx.MockTransport(lambda request: None)),
                      lambda step: Bucket(step, "secret", False, lambda host, port: ["93.184.215.14"], httpx.MockTransport(broken))).run()
    assert not found["files"] and not found["whole"] and len(found["failed"]) == 5 and "cannot be reached" in found["failed"]["s3://reports/2026"]


@pytest.mark.parametrize("change", [
    {"service": "ftp"}, {"bucket": ""}, {"bucket": "a/b"}, {"bucket": "a..b"}, {"key_id": ""}, {"key_id": "a b"}, {"open": 1}, {"folder": "a/../b"}, {"folder": "a//b"},
    {"service": "azure", "address": ""}, {"service": "azure", "address": "contoso.example"}, {"service": "other", "address": ""},
    {"service": "other", "address": "https://s3.example.com/docs"}, {"service": "other", "address": "https://me:word@s3.example.com"}])
def test_settings_that_are_refused(change):
    with pytest.raises(ValueError):
        _bucket(**STEPS["amazon"] | change)


def test_whom_a_key_is_for():
    steps = {name: {"kind": "bucket"} | _bucket(**one) for name, one in STEPS.items()}
    assert {name: signs_in(one) for name, one in steps.items()} == {
        "amazon": "AKIA1@s3.amazonaws.com", "other": "AKIA1@s3.example.com:9000", "azure": "contoso.blob.core.windows.net", "google": "storage.googleapis.com"}
    assert {name: host_of(one) for name, one in steps.items()} == {"amazon": "", "other": "s3.example.com", "azure": "", "google": ""}


@pytest.mark.parametrize("service, given", [
    ("google", "{}"), ("google", "word"), ("google", json.dumps(GOOGLE | {"private_key": "x"})), ("google", json.dumps(GOOGLE | {"type": "authorized_user"})),
    ("azure", "short"), ("azure", "sig=abc"), ("azure", "not base64!" * 9), ("amazon", ""), ("amazon", "a b"), ("amazon", 5), ("other", "ü")])
def test_keys_that_are_refused(service, given):
    with pytest.raises(ValueError):
        check_key(service, given)


def test_only_what_is_needed_of_a_key_file_is_kept():
    assert set(json.loads(KEYS["google"])) == {"client_email", "private_key"}


def test_a_large_file_is_left_out(cloud, out, monkeypatch):
    monkeypatch.setattr(collect, "MAX_FILE", 5)
    found = run(cloud, out)
    assert len(found["files"]) == 1 and "larger than" in next(iter(found["failed"].values())) and not found["whole"]
