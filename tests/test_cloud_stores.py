"""Document stores at Azure and Google. The requests were tried against Azurite; here a small stand-in answers."""

import asyncio
import base64
import json
from urllib.parse import parse_qs, unquote, urlsplit

import pytest
from control_fakes import Plane
from test_bucket import ACCOUNT_KEY, GOOGLE
from test_connectors import SITE, connector, finish
from test_stores import gateway, response

from search_monkey_connectors.clouds import for_azure
from search_monkey_connectors.flow import simple

READS, WRITES = ACCOUNT_KEY, base64.b64encode(b"w" * 64).decode()
SAS = "sv=2023-11-03&sp=rl&sig=abc%3D"
STORES = {
    "azure": {"kind": "azure", "account": "contoso", "bucket": "docs", "prefix": "/hr/", "secret_key": READS},
    "google": {"kind": "google", "bucket": "docs", "prefix": "hr", "secret_key": json.dumps(GOOGLE)},
}
FOR_CONNECTORS = {"azure": {"connectors": "yes", "write_secret_key": WRITES}, "google": {"connectors": "yes", "write_secret_key": json.dumps(GOOGLE)}}


class Cloud:
    """Both services, with two files on each page of a list."""

    def __init__(self, service):
        self.service, self.asked, self.status, self.scopes = service, [], 200, []
        self.files = {"hr/a.pdf": b"%PDF one", "hr/deep/b c+#é.pdf": b"%PDF two", "hr/c.zip": b"PK", "hr/.x.pdf": b"%PDF", "law/x.pdf": b"%PDF x"}

    def __call__(self, request):
        parts = urlsplit(str(request.url))
        query = {key: one[0] for key, one in parse_qs(parts.query).items()}
        if parts.netloc == "oauth2.googleapis.com":
            claim = parse_qs(request.content.decode())["assertion"][0].split(".")[1]
            self.scopes.append(json.loads(base64.urlsafe_b64decode(claim + "=="))["scope"].rpartition(".")[2])
            return response(200, json.dumps({"access_token": self.scopes[-1]}).encode())
        self.asked.append((request.method, parts.path, query, request.headers))
        assert parts.netloc == ("contoso.blob.core.windows.net" if self.service == "azure" else "storage.googleapis.com")
        if self.status != 200:
            return response(self.status, b"<Error><Code>Nope</Code><Message>very-secret</Message></Error>")
        if request.method in ("PUT", "POST"):
            name = query["name"] if self.service == "google" else unquote(parts.path).removeprefix("/docs/")
            self.files[name] = self.sent(request)
            assert int(request.headers["content-length"]) == len(self.files[name]) and "transfer-encoding" not in request.headers
            return response(201 if self.service == "azure" else 200)
        name = unquote(parts.path.partition("/o/")[2]) if self.service == "google" else unquote(parts.path).removeprefix("/docs").removeprefix("/")
        if request.method == "DELETE":
            return response(404 if self.files.pop(name, None) is None else 202)
        if name:
            wanted = query.get("ifGenerationMatch") or request.headers.get("if-match", "").strip('"') or self.tag(name)
            return response(200, self.files[name]) if wanted == self.tag(name) else response(412)
        names = sorted(one for one in self.files if one.startswith(query["prefix"]))
        begin = int(query.get("marker") or query.get("pageToken") or 0)
        after = str(begin + 2) if len(names) > begin + 2 else ""
        return response(200, self.page(names[begin:begin + 2], after))

    @staticmethod
    def sent(request):
        async def all_of():
            return b"".join([piece async for piece in request.stream])

        import threading
        found = []
        one = threading.Thread(target=lambda: found.append(asyncio.run(all_of())))
        one.start()
        one.join()
        return found[0]

    def tag(self, name):
        return str(sum(self.files[name]) + 1)

    def page(self, names, after):
        if self.service == "google":
            return json.dumps({"items": [{"name": one, "size": str(len(self.files[one])), "generation": self.tag(one)} for one in names],
                               **({"nextPageToken": after} if after else {})}).encode()
        text = "".join(f"<Blob><Name>{one}</Name><Properties><Etag>{self.tag(one)}</Etag><Content-Length>{len(self.files[one])}</Content-Length></Properties></Blob>"
                       for one in names)
        return (f"\ufeff<?xml version=\"1.0\" encoding=\"utf-8\"?><EnumerationResults><Blobs>{text}<Blob><Name>hr/deep</Name><Properties><ResourceType>directory</ResourceType>"
                f"</Properties></Blob></Blobs><NextMarker>{after}</NextMarker></EnumerationResults>").encode()


@pytest.fixture(params=list(STORES))
def cloud(request):
    return Cloud(request.param)


@pytest.fixture
def plane(tmp_path, cloud):
    return Plane(tmp_path, upstream=cloud)


@pytest.fixture
def admin(plane):
    return plane.client("admin")


def saved(admin, cloud, **more):
    return admin.put("/api/stores/hr-docs", json=STORES[cloud.service] | more)


def test_an_agent_reads_it(plane, admin, cloud):
    made = saved(admin, cloud)
    assert made.status_code == 200 and made.json()["has_secret"] and not made.json()["for_connectors"]
    assert "secret_key" not in made.text and "docs/hr/ at " in made.json()["where"]
    assert admin.post("/api/stores/hr-docs/test").json() == {"said": "It can be read. Documents in it: 2"}
    agent = plane.create(datasources=["documents"], folders={"documents": "hr-docs"})
    client = gateway(plane, plane.run(agent))
    files = client.get("/documents/documents").json()["files"]
    assert [one["name"] for one in files] == ["a.pdf", "c.zip", "deep/b c+#é.pdf"]
    assert client.get("/documents/documents/deep/b%20c%2B%23%C3%A9.pdf", params={"tag": files[2]["tag"]}).content == b"%PDF two"
    old = client.get("/documents/documents/a.pdf", params={"tag": "7"})
    assert old.status_code == 502 and "changed meanwhile" in old.text
    assert client.get("/documents/documents/..%2Flaw%2Fx.pdf", params={"tag": "1"}).status_code in (404, 502)
    # The page and the gateway each asked Google for one token, which may only read.
    assert cloud.scopes == (["read_only"] * 2 if cloud.service == "google" else [])


def test_a_connector_puts_documents_in_it(plane, admin, cloud):
    operator = plane.client("operator")
    into = {"title": "Town", "flow": simple([SITE], store="hr-docs")}
    saved(admin, cloud)
    assert operator.post("/api/connectors", json=into).status_code == 400  # not opened for connectors
    assert saved(admin, cloud, connectors="yes").status_code == 400  # without a key
    made = saved(admin, cloud, **FOR_CONNECTORS[cloud.service])
    assert made.json()["for_connectors"] and operator.get("/api/connectors").json()["places"] == ["hr-docs"]
    name = operator.post("/api/connectors", json=into).json()["name"]
    plane.connectors.tick()
    finish(plane, name, {"a b.pdf": b"%PDF a", "c.pdf": b"%PDF c"})
    assert cloud.files["hr/town/town.example/a b.pdf"] == b"%PDF a" and connector(plane, name)["state"] == "good"
    assert cloud.scopes[-1:] == (["read_write"] if cloud.service == "google" else [])
    operator.post(f"/api/connectors/{name}/collect")
    plane.connectors.tick()
    finish(plane, name, {"a b.pdf": b"%PDF new"}, same=["c.pdf"])
    operator.post(f"/api/connectors/{name}/collect")
    plane.connectors.tick()
    finish(plane, name, {"a b.pdf": b"%PDF newer"})
    assert sorted(one for one in cloud.files if "town" in one) == ["hr/town/town.example/a b.pdf"]
    assert admin.delete("/api/stores/hr-docs").status_code == 409


def test_why_it_cannot_be_read(admin, cloud):
    saved(admin, cloud)
    for cloud.status, why in ((403, "the key is wrong or has expired"), (404, "there is no such"), (500, "status 500")):
        reply = admin.post("/api/stores/hr-docs/test")
        assert reply.status_code == 502 and why in reply.text and "very-secret" not in reply.text


def test_its_key_stays_only_for_the_same_account(admin, cloud):
    saved(admin, cloud, **FOR_CONNECTORS[cloud.service])
    same = {key: one for key, one in STORES[cloud.service].items() if key != "secret_key"}
    kept = admin.put("/api/stores/hr-docs", json=same | {"bucket": "other", "connectors": "yes"}).json()
    assert kept["has_secret"] and kept["for_connectors"]
    if cloud.service == "azure":
        reply = admin.put("/api/stores/hr-docs", json=same | {"account": "evilaccount"})
        assert reply.status_code == 400 and "storage account" in reply.text
    assert not admin.put("/api/stores/hr-docs", json=same | {"connectors": "no"}).json()["for_connectors"]
    assert admin.put("/api/stores/hr-docs", json=same | {"connectors": "yes"}).status_code == 400  # that key is gone


@pytest.mark.parametrize("change", [
    {"bucket": "a/b"}, {"bucket": ""}, {"prefix": "../x"}, {"secret_key": "not a key"}, {"secret_key": ""}, {"connectors": "maybe"},
    {"connectors": "no", "write_secret_key": SAS}, {"endpoint": "https://x.example"}, {"account": "Not An Account"},
])
def test_what_is_refused(admin, cloud, change):
    assert saved(admin, cloud, **change).status_code == 400


def test_what_azure_gets():
    address, headers = for_azure("GET", "contoso", SAS, "/docs/a b.pdf", {}, {"if-match": '"1"'}, 0)
    assert address == f"https://contoso.blob.core.windows.net/docs/a%20b.pdf?{SAS}" and "authorization" not in headers and headers["if-match"] == '"1"'
    signed = [for_azure("PUT", "contoso", READS, "/docs/a.pdf", {}, {"x-ms-blob-type": kind}, 0, size)[1]["authorization"] for kind, size in (("BlockBlob", 1), ("BlockBlob", 2), ("X", 1))]
    assert len(set(signed)) == 3 and all(one.startswith("SharedKey contoso:") for one in signed)
