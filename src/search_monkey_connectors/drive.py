"""Lists and fetches the files in a folder of Google Drive, OneDrive or SharePoint.

At Google, a service account signs in with its key file, and sees only the folders that people shared with it. At Microsoft it is an app that
an administrator registered, with a secret. Neither needs the password of a person, or someone who clicks through a page to sign in.
"""

import base64
import json
import re
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import quote, unquote, urlencode, urlsplit

from .asker import Asker, File, number, when
from .bucket import check_key
from .clouds import READ_DRIVE
from .flow import GUID, drive_site
from .reach import Refused, look_up

GOOGLE, MICROSOFT, LOGIN = "https://www.googleapis.com", "https://graph.microsoft.com", "https://login.microsoftonline.com"
DEEPEST, MAX_FOLDERS = 40, 20_000
TRIES, LONGEST_WAIT = 4, 60  # if the service says that it is asked too often
FOLDER = "application/vnd.google-apps.folder"
MADE = "application/vnd.google-apps."  # what is written in Google itself, and has no file
AS_PDF = {"document", "presentation"}  # with pages, which citations need
ENDINGS = {"application/pdf": ".pdf", "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
           "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx"}
# What Microsoft says when an app cannot sign in: https://learn.microsoft.com/entra/identity-platform/reference-error-codes
SIGN_IN = {"7000215": "the secret is wrong. Copy its value, and not its ID", "7000222": "the secret has expired. Make a new one",
           "700016": "there is no app with this application ID in this organisation", "90002": "there is no organisation with this tenant ID",
           "900023": "there is no organisation with this tenant ID"}


class Drive(Asker):
    """The folder of a step. All of it raises Refused, in words for people."""

    def __init__(self, step: dict, secret: str, look_up=look_up, transport=None, clock=time.time, sleep=time.sleep):
        """secret: as check_drive_key() left it."""
        super().__init__("Google Drive" if step["service"] == "google" else "Microsoft", False, look_up, transport, clock)
        self._step, self._secret, self._sleep, self._google = step, secret, sleep, step["service"] == "google"
        self._drive = self._begins = ""

    def files(self, _="") -> Iterator[File]:
        """All in this folder and in those below it. Shortcuts are not followed, since they can go in a circle."""
        waiting, seen = [(self._start(), "", 0)], 0
        while waiting:
            folder, path, deep = waiting.pop()
            seen += 1
            folders = []
            try:
                if deep > DEEPEST or seen > MAX_FOLDERS:
                    raise Refused("There are too many folders in it")
                for one in self._inside(folder):
                    name = str(one["name"]).replace("/", "-")
                    if not name.isprintable() or name.startswith((".", "~$")):
                        continue
                    if "folder" in one or one.get("mimeType") == FOLDER:
                        folders.append((str(one["id"]), f"{path}/{name}", deep + 1))
                    elif file := self._google_file(one, path, name) if self._google else self._microsoft_file(one, path, name):
                        yield file
            except (KeyError, TypeError, ValueError, AttributeError):
                raise Refused(f"{self._what} sent a list that cannot be read") from None
            except Refused as exc:
                if not path or not self.alive:
                    raise
                self.failed[quote(path)] = str(exc)
            waiting += sorted(folders, key=lambda one: one[1], reverse=True)

    def fetch(self, file: File, to: Path, most: int, seconds: float) -> tuple[str, int]:
        """Its SHA-256 and size."""
        with self._ask(file.id) as response:
            return self.save(response, to, most, seconds)

    # --- lists

    def _start(self) -> str:
        """The ID of the folder of the step."""
        if self._google:
            name = self._step["address"].rpartition("/")[2]
            try:
                found = self._json(f"/drive/v3/files/{name}?fields=mimeType&supportsAllDrives=true")
            except Refused as exc:
                if not exc.gone:
                    raise
                raise Refused(f"There is no such folder, or it is not shared with {self._step['user']} yet") from None
            if found.get("mimeType") != FOLDER:
                raise Refused("The link leads to a file and not to a folder")
            return name
        found = self._microsoft_folder()
        try:
            if "folder" not in found:
                raise Refused("The link leads to a file and not to a folder")
            self._drive, self._begins = str(found["parentReference"]["driveId"]), str(found["webUrl"]).rstrip("/")
            if not re.fullmatch(r"[\w!-]+", self._drive) or not self._begins.startswith("https://"):
                raise ValueError
            return str(found["id"])
        except (KeyError, TypeError, ValueError):
            raise Refused("Microsoft sent something that cannot be read") from None

    def _microsoft_folder(self) -> dict:
        host, (site, rest) = urlsplit(self._step["address"]).netloc, drive_site(self._step["address"])
        if site.startswith("/:"):  # only Microsoft knows where such a link leads
            link = base64.urlsafe_b64encode(self._step["address"].encode()).decode().rstrip("=")
            return self._json(f"/v1.0/shares/u!{link}/driveItem")
        try:
            home = str(self._json(f"/v1.0/sites/{host}{f':{site}' if site else ''}?$select=id").get("id", ""))
        except Refused as exc:
            raise Refused("There is no such site, or the app may not see it") if exc.gone else exc from None
        home = quote(home, safe=",.-")
        if not rest:
            return self._json(f"/v1.0/sites/{home}/drive/root")
        wanted = unquote(self._step["address"]).casefold()
        for one in self._pages(f"/v1.0/sites/{home}/drives?$select=id,webUrl"):
            begins = unquote(str(one.get("webUrl", ""))).rstrip("/")
            if begins and f"{wanted}/".startswith(f"{begins.casefold()}/"):
                below = quote(unquote(self._step["address"])[len(begins):].strip("/"), safe="/")
                try:
                    return self._json(f"/v1.0/drives/{quote(str(one['id']), safe='!')}/root" + (f":/{below}" if below else ""))
                except Refused as exc:
                    raise Refused("There is no such folder. It may have another name now") if exc.gone else exc from None
        raise Refused("There is no such folder in this site. Open it there, and copy the address again")

    def _inside(self, folder: str) -> Iterator[dict]:
        if not re.fullmatch(r"[\w!.-]+", folder):
            raise ValueError
        if self._google:
            yield from self._pages("/drive/v3/files?" + urlencode({
                "q": f"'{folder}' in parents and trashed = false", "pageSize": "1000", "supportsAllDrives": "true", "includeItemsFromAllDrives": "true",
                "fields": "nextPageToken,incompleteSearch,files(id,name,mimeType,size,modifiedTime,md5Checksum)"}, quote_via=quote))
        else:
            yield from self._pages(f"/v1.0/drives/{self._drive}/items/{folder}/children?$top=200&$select=id,name,size,file,folder,lastModifiedDateTime,cTag,eTag")

    def _google_file(self, one: dict, path: str, name: str) -> File:
        kind, get = str(one.get("mimeType", "")), f"/drive/v3/files/{one['id']}"
        made = kind.removeprefix(MADE) if kind.startswith(MADE) else ""
        if made:
            name += ".pdf" if made in AS_PDF else f".{made}"  # such as .spreadsheet, which is counted as left out
            get += "/export?mimeType=application/pdf"
        else:
            name += "" if name.lower().endswith(ENDINGS.get(kind, "")) else ENDINGS[kind]
            get += "?alt=media&supportsAllDrives=true"
        changed = str(one.get("modifiedTime", ""))
        return File(f"{path}/{name}", 0 if made else number(one.get("size", 0)), when(changed), str(one.get("md5Checksum") or changed),
                    f"https://drive.google.com/file/d/{one['id']}/view", get)

    def _microsoft_file(self, one: dict, path: str, name: str) -> File | None:
        if "file" not in one:  # such as a notebook of OneNote
            return None
        return File(f"{path}/{name}", number(one.get("size", 0)), when(one.get("lastModifiedDateTime")), str(one.get("cTag") or one.get("eTag") or ""),
                    f"{self._begins}{quote(f'{path}/{name}')}", f"/v1.0/drives/{self._drive}/items/{quote(str(one['id']), safe='!')}/content")

    # --- requests

    def _pages(self, path: str) -> Iterator[dict]:
        address, seen = path, set()
        while address:
            seen.add(address)
            page = self._json(address)
            if page.get("incompleteSearch"):
                raise Refused("Google Drive sent only a part of its list")
            yield from page.get("files" if self._google else "value", [])
            if self._google:
                address = f"{path}&pageToken={quote(str(page['nextPageToken']), safe='')}" if page.get("nextPageToken") else ""
            else:
                address = str(page.get("@odata.nextLink") or "")
                if address and not address.startswith(f"{MICROSOFT}/"):
                    raise Refused("Microsoft sent a list that cannot be read")
                address = address.removeprefix(MICROSOFT)
            if address in seen:
                raise Refused(f"{self._what} sent only a part of its list")

    def _json(self, path: str) -> dict:
        with self._ask(path) as response:
            text = self.all_of(response)
        try:
            found = json.loads(text)
        except ValueError:
            found = None
        if not isinstance(found, dict):
            raise Refused(f"{self._what} sent something that cannot be read")
        return found

    @contextmanager
    def _ask(self, path: str):
        for again in reversed(range(TRIES)):
            with self.send("GET", (GOOGLE if self._google else MICROSOFT) + path, {"authorization": f"Bearer {self._signed_in()}"}) as response:
                if response.status_code == 200:
                    yield response
                    return
                onward = response.headers.get("location", "") if response.status_code in (302, 307) else ""
                body, wait = self.all_of(response, 100_000), response.headers.get("retry-after", "")
                busy = response.status_code in (429, 503) or (response.status_code == 403 and b"ateLimitExceeded" in body)
            if onward and not self._google:
                # Where the file is. This address is good for this file and a few minutes, and must not get the token.
                if not onward.startswith("https://"):
                    raise Refused("Microsoft sent an address that cannot be used")
                with self.send("GET", onward, {}) as response:
                    if response.status_code != 200:
                        raise Refused(f"Microsoft did not send the file (error {response.status_code})")
                    yield response
                    return
            if not busy or not again:
                raise self._refusal(response.status_code, body)
            self._sleep(min(int(wait) if wait.isdecimal() else 2 ** (TRIES - again), LONGEST_WAIT))

    def _signed_in(self) -> str:
        if self._google:
            return self.google_token(self._secret, READ_DRIVE)
        form = {"client_id": self._step["user"], "client_secret": self._secret, "scope": f"{MICROSOFT}/.default", "grant_type": "client_credentials"}

        def refused(said: bytes) -> str:
            code = next(iter(re.findall(rb"AADSTS(\d+)", said)), b"").decode()
            return f"Microsoft does not let the app sign in: {SIGN_IN.get(code, f'error {code}' if code else 'it gave no reason')}"

        return self.token(f"{LOGIN}/{self._step['tenant']}/oauth2/v2.0/token", urlencode(form).encode(), refused)

    def _refusal(self, status: int, body: bytes) -> Refused:
        if status in (404, 410):
            return Refused("It is no longer there", gone=True)
        if status in (429, 503):
            return Refused(f"{self._what} is asked too often. The next time goes on")
        if self._google:
            for sign, why in ((b"exportSizeLimitExceeded", "Google hands out documents written in Google only up to 10 MB"),
                              (b"cannotDownload", "Its owner does not allow downloads"), (b"cannotExport", "Its owner does not allow downloads"),
                              (b"annotDownloadAbusiveFile", "Google takes this file for harmful, and does not hand it out"),
                              (b"accessNotConfigured", "The Google Drive API is not switched on in the project of the key file"),
                              (b"SERVICE_DISABLED", "The Google Drive API is not switched on in the project of the key file")):
                if sign in body:
                    return Refused(why)
        elif status in (401, 403):
            return Refused("Microsoft refused: the app may not read this" + (
                ". Copy the link from the address bar of the browser in place of the button Share" if "/:" in self._step["address"] else
                " site. An administrator of Microsoft 365 has to allow it"))
        return Refused(f"{self._what} refused (error {status})")


def check_drive_key(step: dict, given) -> str:
    """The key of a drive as it is kept. Raises ValueError, without any of it."""
    if step["service"] == "google":
        kept = check_key("google", given)
        if json.loads(kept)["client_email"].lower() != step["user"]:
            raise ValueError("The key file is for another service account. Choose it again")
        return kept
    if not isinstance(given, str) or not 0 < len(given.strip()) <= 500:
        raise ValueError("Enter the client secret")
    given = given.strip()
    if re.fullmatch(GUID, given.lower()):
        raise ValueError("This is the ID of the secret. Microsoft Entra shows its value beside it, but only right after it was made")
    if not given.isprintable() or not given.isascii() or " " in given:
        raise ValueError("The client secret has characters that cannot be right. Copy it again")
    return given
