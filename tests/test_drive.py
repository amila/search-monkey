"""Folders of Google Drive, OneDrive and SharePoint. Small stand-ins answer in place of Google and Microsoft."""

import json
from urllib.parse import parse_qs, unquote

import httpx
import pytest

from search_monkey_connectors import collect
from search_monkey_connectors.collect import Collector, Fetcher, look
from search_monkey_connectors.drive import Drive, check_drive_key
from search_monkey_connectors.flow import _drive, check, drive_folder, signs_in, simple
from search_monkey_connectors.reach import Refused
from test_bucket import GOOGLE as KEY_FILE

APP, TENANT, HOST = "11111111-2222-3333-4444-555555555555", "contoso.onmicrosoft.com", "contoso.sharepoint.com"
STEPS = {"google": {"address": "https://drive.google.com/drive/u/0/folders/top-folder-1?usp=sharing", "user": KEY_FILE["client_email"]},
         "microsoft": {"service": "microsoft", "user": APP, "tenant": TENANT,
                       "address": f"https://{HOST}/sites/Planning/Shared%20Documents/Forms/AllItems.aspx?id=%2Fsites%2FPlanning%2FShared%20Documents%2FRules&viewid=x"}}
SECRETS = {"google": check_drive_key({"service": "google", "user": KEY_FILE["client_email"]}, json.dumps(KEY_FILE)), "microsoft": "s~cret"}
APPS = "application/vnd.google-apps."


class Service:
    """What both have in common: a token, two entries on each page of a list, and a mood."""

    def __init__(self):
        self.asked, self.waited, self.answers = [], [], []

    def __call__(self, request):
        host, path = request.headers["host"], unquote(request.url.raw_path.decode().partition("?")[0])
        query = {key: one[0] for key, one in parse_qs(request.url.query.decode()).items()}
        assert request.url.scheme == "https" and request.url.host == "93.184.215.14" and request.extensions["sni_hostname"] == host
        if request.method == "POST":
            return self.token(host, path, parse_qs(request.content.decode()))
        self.asked.append((host, path))
        if host != self.elsewhere:
            assert request.headers["authorization"] == "Bearer token"
        return self.answers.pop(0) if self.answers else self.answer(host, path, query, request)

    @property
    def fetched(self):
        return [path for _, path in self.asked if path.endswith(self.fetches)]


class Google(Service):
    name, elsewhere, fetches = "google", None, ("plan-1", "text-1", "/export")
    list_path = "/drive/v3/files"

    def __init__(self):
        super().__init__()
        self.inside = {"top-folder-1": [
            {"id": "plan-1", "name": "Plan A/B.pdf", "mimeType": "application/pdf", "size": "9", "modifiedTime": "2026-03-01T10:00:00.000Z", "md5Checksum": "m1"},
            {"id": "sub-1", "name": "Rules", "mimeType": APPS + "folder"},
            {"id": "sheet-1", "name": "Budget", "mimeType": APPS + "spreadsheet", "modifiedTime": "2026-03-01T10:00:00.000Z"},
            {"id": "short-1", "name": "Loop", "mimeType": APPS + "shortcut", "modifiedTime": "2026-03-01T10:00:00.000Z"}],
            "sub-1": [{"id": "doc-1", "name": "Houses", "mimeType": APPS + "document", "modifiedTime": "2026-03-02T10:00:00.000Z"},
                      {"id": "text-1", "name": "Letter", "mimeType": "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "size": "4",
                       "modifiedTime": "2026-03-01T10:00:00.000Z", "md5Checksum": "m2"}]}

    def token(self, host, path, form):
        assert host == "oauth2.googleapis.com" and "assertion" in form
        return httpx.Response(200, json={"access_token": "token"})

    def answer(self, host, path, query, request):
        assert host == "www.googleapis.com"
        if path == "/drive/v3/files":
            assert query["includeItemsFromAllDrives"] == query["supportsAllDrives"] == "true"
            found, begin = self.inside[query["q"].split("'")[1]], int(query.get("pageToken", 0))
            return httpx.Response(200, json={"files": found[begin:begin + 2]} | ({"nextPageToken": str(begin + 2)} if len(found) > begin + 2 else {}))
        if path.endswith("/export"):
            assert query["mimeType"] == "application/pdf"
            return httpx.Response(200, content=b"%PDF houses")
        if query.get("alt") == "media":
            return httpx.Response(200, content=b"%PDF plan")
        return httpx.Response(200, json={"mimeType": APPS + "folder"}) if path.endswith("/top-folder-1") else httpx.Response(404)


class Microsoft(Service):
    name, elsewhere, fetches = "microsoft", "files.example.com", ("/content",)
    list_path = "/v1.0/drives/b!d1/items/root-1/children"

    def __init__(self):
        super().__init__()
        self.said, self.direct = {"access_token": "token"}, False
        at = "2026-03-01T10:00:00Z"
        self.inside = {"root-1": [{"id": "plan-1", "name": "Plan #1.pdf", "size": 9, "file": {}, "lastModifiedDateTime": at, "cTag": "c1"},
                                  {"id": "sub-1", "name": "Old", "folder": {}}, {"id": "book", "name": "Notes", "package": {"type": "oneNote"}}],
                       "sub-1": [{"id": "word-1", "name": "Houses.docx", "size": 9, "file": {}, "lastModifiedDateTime": at, "cTag": "c2"}]}

    def token(self, host, path, form):
        assert (host, path) == ("login.microsoftonline.com", f"/{TENANT}/oauth2/v2.0/token")
        assert form["client_id"] == [APP] and form["client_secret"] == ["s~cret"] and form["grant_type"] == ["client_credentials"]
        return httpx.Response(200 if "access_token" in self.said else 400, json=self.said)

    def answer(self, host, path, query, request):
        folder = {"id": "root-1", "folder": {}, "webUrl": f"https://{HOST}/sites/Planning/Shared%20Documents/Rules", "parentReference": {"driveId": "b!d1"}}
        if host == self.elsewhere:
            assert "authorization" not in request.headers
            return httpx.Response(200, content=b"%PDF plan")
        assert host == "graph.microsoft.com"
        found = {f"/v1.0/sites/{HOST}:/sites/Planning": {"id": f"{HOST},s1,w1"}, f"/v1.0/sites/{HOST}": {"id": f"{HOST},s0,w0"},
                 f"/v1.0/sites/{HOST},s1,w1/drives": {"value": [{"id": "b!d0", "webUrl": f"https://{HOST}/sites/Planning/Shared"},
                                                                {"id": "b!d1", "webUrl": f"https://{HOST}/sites/Planning/Shared%20Documents"}]},
                 "/v1.0/drives/b!d1/root:/Rules": folder, f"/v1.0/sites/{HOST},s0,w0/drive/root": folder}.get(path)
        if path.startswith("/v1.0/shares/u!"):
            found = folder
        if path.endswith("/children"):
            some, begin = self.inside[path.split("/")[-2]], int(query.get("$skiptoken", 0))
            found = {"value": some[begin:begin + 2]} | ({"@odata.nextLink": f"https://graph.microsoft.com{path}?$skiptoken={begin + 2}"} if len(some) > begin + 2 else {})
        if path.endswith("/content"):
            return httpx.Response(200, content=b"%PDF plan") if self.direct else httpx.Response(302, headers={"location": "https://files.example.com/x?tempauth=1"})
        return httpx.Response(200, json=found) if found else httpx.Response(404)


@pytest.fixture(params=[Google, Microsoft], ids=["google", "microsoft"])
def service(request):
    return request.param()


@pytest.fixture
def out(tmp_path):
    (tmp_path / "out").mkdir()
    return tmp_path / "out"


def opened(service, **change):
    return Drive(_drive(**STEPS[service.name] | change), SECRETS[service.name], lambda host, port: ["93.184.215.14"], httpx.MockTransport(service), sleep=service.waited.append)


def drawn(service, **change):
    return check(simple([{"kind": "drive", **STEPS[service.name], **change}], {"kind": "appears"}))


def run(service, out, known=None, **change):
    return Collector({"flow": drawn(service, **change), "known": known or {}}, out, Fetcher(), lambda step: opened(service, **change)).run()


def names(found):
    return sorted(one["name"] for one in found["files"].values())


def test_a_folder_is_collected_with_those_below_it(service, out):
    found = run(service, out)
    assert found["whole"] and not found["failed"]
    if service.name == "google":  # what was written in Google comes as a PDF, for its pages
        assert names(found) == ["drive.google.com/Plan A-B.pdf", "drive.google.com/Rules/Houses.pdf", "drive.google.com/Rules/Letter.docx"]
        assert "https://drive.google.com/file/d/doc-1/view" in found["files"] and found["left_out"] == {".spreadsheet": 1, ".shortcut": 1}
    else:
        assert names(found) == [f"{HOST}/Old/Houses.docx", f"{HOST}/Plan #1.pdf"]
        assert f"https://{HOST}/sites/Planning/Shared%20Documents/Rules/Plan%20%231.pdf" in found["files"]


def test_only_what_changed_is_fetched_again(service, out):
    before = run(service, out)["files"]
    known = {address: {key: value for key, value in one.items() if key != "file"} for address, one in before.items()}
    service.asked.clear()
    again = run(service, out, known)
    assert set(again["files"]) == set(before) and not service.fetched
    one = next(iter(service.inside.values()))[0]
    one |= {"md5Checksum": "m9"} if service.name == "google" else {"cTag": "c9"}
    run(service, out, known)
    assert len(service.fetched) == 1


def test_a_look_fetches_nothing(service, out):
    found = look({"flow": drawn(service)}, out, Fetcher(), lambda step: opened(service))
    assert found["count"] == (3 if service.name == "google" else 2) and not service.fetched


def test_a_folder_that_fails_keeps_what_is_known_of_it(service, out):
    del service.inside["sub-1"]
    ask = service.answer
    service.answer = lambda host, path, query, request: httpx.Response(500) if "sub-1" in path + query.get("q", "") else ask(host, path, query, request)
    found = run(service, out)
    assert not found["whole"] and len(found["files"]) == 1 and "error 500" in next(iter(found["failed"].values()))


def test_it_waits_if_it_asks_too_often(service, out):
    service.answers = [httpx.Response(429, headers={"retry-after": "7"}), httpx.Response(503)]
    assert run(service, out)["whole"] and service.waited == [7, 4]
    service.answers = [httpx.Response(429, headers={"retry-after": "900"}) for _ in range(9)]
    found = run(service, out)
    assert not found["files"] and "too often" in str(found["failed"]) and max(service.waited) == 60


def test_a_private_address_is_refused(service):
    there = Drive(_drive(**STEPS[service.name]), SECRETS[service.name], lambda host, port: ["10.0.0.7"], httpx.MockTransport(service))
    with pytest.raises(Refused, match="private network"):
        list(there.files())


@pytest.mark.parametrize("status, body, why", [
    (404, "", "not shared with reader@x.iam.gserviceaccount.com yet"), (403, "accessNotConfigured", "not switched on"), (403, "", "error 403")])
def test_what_google_refuses(status, body, why):
    service = Google()
    service.answers = [httpx.Response(status, content=body.encode())]
    with pytest.raises(Refused, match=why):
        list(opened(service).files())


def test_a_document_that_google_does_not_hand_out(out):
    service, ask = Google(), Google.answer
    service.answer = lambda host, path, query, request: httpx.Response(403, content=b"exportSizeLimitExceeded") if path.endswith("export") else ask(
        service, host, path, query, request)
    found = run(service, out)
    assert len(found["files"]) == 2 and list(found["failed"].values()) == ["Google hands out documents written in Google only up to 10 MB"]


@pytest.mark.parametrize("said, why", [("AADSTS7000215: Invalid client secret", "Copy its value"), ("AADSTS7000222: expired", "expired"),
                                       ("AADSTS90002: Tenant", "no organisation"), ("AADSTS1: x", "error 1"), ("", "no reason")])
def test_an_app_that_microsoft_does_not_let_in(said, why):
    service = Microsoft()
    service.said = {"error": "invalid_client", "error_description": said}
    with pytest.raises(Refused, match=why) as refused:
        list(opened(service).files())
    assert "s~cret" not in str(refused.value)


def test_other_links_of_microsoft(out):
    service = Microsoft()
    assert len(list(opened(service, address=f"https://{HOST}/:f:/s/Planning/EabcDEF?e=x").files())) == 2
    assert len(list(opened(service, address=HOST).files())) == 2
    with pytest.raises(Refused, match="no such folder"):
        list(opened(service, address=f"https://{HOST}/sites/Planning/Other/Rules").files())
    with pytest.raises(Refused, match="no such site"):
        list(opened(service, address=f"https://{HOST}/sites/Gone").files())
    service.answers = [httpx.Response(403)]
    with pytest.raises(Refused, match="An administrator of Microsoft 365"):
        list(opened(service).files())


def test_microsoft_may_send_the_file_at_once(out):
    """From April 2027 it no longer hands out addresses that work without a token."""
    service = Microsoft()
    service.direct = True
    assert len(run(service, out)["files"]) == 2 and not [host for host, _ in service.asked if host == service.elsewhere]


def test_a_list_that_leads_elsewhere(out):
    service = Microsoft()
    ask = service.answer
    service.answer = lambda host, path, query, request: httpx.Response(200, json={"value": [], "@odata.nextLink": "https://evil.example.com/"}) if path.endswith(
        "/children") else ask(host, path, query, request)
    assert "cannot be read" in str(run(service, out)["failed"])


@pytest.mark.parametrize("service, link, kept", [
    ("google", "drive.google.com/drive/folders/1AbC_d-EfGh?usp=drive_link", "https://drive.google.com/drive/folders/1AbC_d-EfGh"),
    ("microsoft", f"https://{HOST}/sites/Planning/SitePages/Home.aspx", f"https://{HOST}/sites/Planning"),
    ("microsoft", f"https://{HOST}/:f:/r/sites/Planning/Shared%20Documents/Rules?csf=1&web=1", f"https://{HOST}/sites/Planning/Shared%20Documents/Rules"),
    ("microsoft", "https://contoso-my.sharepoint.com/personal/ana_contoso_com/_layouts/15/onedrive.aspx?id=%2Fpersonal%2Fana%5Fcontoso%5Fcom%2FDocuments%2FTeam",
     "https://contoso-my.sharepoint.com/personal/ana_contoso_com/Documents/Team"),
    ("microsoft", f"https://{HOST}/:f:/s/Planning/EabcDEF?e=x", f"https://{HOST}/:f:/s/Planning/EabcDEF"),
])
def test_links_that_people_copy(service, link, kept):
    assert drive_folder(service, link) == kept == drive_folder(service, kept)


@pytest.mark.parametrize("service, link, why", [
    ("google", "https://drive.google.com/drive/my-drive", "/folders/"), ("google", "https://evil.example.com/drive/folders/1AbC_d-EfGh", "/folders/"),
    ("google", "", "/folders/"), ("microsoft", "https://1drv.ms/f/s!abc", "private OneDrive"), ("microsoft", "https://sharepoint.com.example.com/x", "not a link"),
    ("microsoft", "https://contoso-my.sharepoint.com/my", "whose OneDrive"), ("microsoft", f"https://{HOST}/sites/../x", "not a link"),
])
def test_links_that_are_refused(service, link, why):
    with pytest.raises(ValueError, match=why):
        drive_folder(service, link)


def test_a_saved_key_is_for_one_folder_or_site():
    """Since an account may see the folders of many people."""
    google, microsoft = _drive(**STEPS["google"]), _drive(**STEPS["microsoft"])
    assert signs_in({"kind": "drive", **google}) == f"{KEY_FILE['client_email']}@drive.google.com/drive/folders/top-folder-1"
    assert signs_in({"kind": "drive", **microsoft}) == f"{APP}@{HOST}/sites/Planning"
    shared = _drive(**STEPS["microsoft"] | {"address": f"https://{HOST}/:f:/s/Planning/EabcDEF"})
    assert signs_in({"kind": "drive", **shared}) == f"{APP}@{HOST}/:f:/s/Planning/EabcDEF"


@pytest.mark.parametrize("change, why", [({"tenant": "x"}, "tenant ID"), ({"user": "x"}, "application ID"), ({"service": "dropbox"}, "one of")])
def test_settings_that_are_refused(change, why):
    with pytest.raises(ValueError, match=why):
        _drive(**STEPS["microsoft"] | change)


def test_keys_that_are_refused():
    with pytest.raises(ValueError, match="another service account"):
        check_drive_key({"service": "google", "user": "other@x.iam.gserviceaccount.com"}, json.dumps(KEY_FILE))
    with pytest.raises(ValueError, match="ID of the secret"):
        check_drive_key({"service": "microsoft"}, APP)
    with pytest.raises(ValueError, match="cannot be right"):
        check_drive_key({"service": "microsoft"}, "two words")


def test_a_large_file_is_left_out(service, out, monkeypatch):
    monkeypatch.setattr(collect, "MAX_FILE", 8)
    assert "larger" in str(run(service, out)["failed"])
