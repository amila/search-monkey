"""The groups of a company's own directory, such as Microsoft Entra ID, and who is in them.

Keycloak signs people in, and keeps which groups they are in. For the groups that an administrator chose, this reads who is
in them at the company and has Keycloak say the same: when someone signs in, and every quarter of an hour. Everything else,
such as access and API tokens, goes by Keycloak and knows nothing of this.

To add another directory, write a class with the methods of Directory, and name it in KINDS.
"""

import json
import re
import sys
import threading
import time
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from typing import Protocol
from urllib.parse import quote

import httpx

from .alerts import Alerts
from .auth import Auth
from .db import Database
from .passwords import Passwords, VaultError
from .people import MICROSOFT_LOGIN, AccountsError, People

EVERY, SOONER = 900, 120  # seconds between looks, and after one that failed
KEEP = 86400  # how long the last known groups count while the directory cannot be reached
WARN = 30  # days before the client secret ends
MOST_GROUPS, MOST_MEMBERS, SHOWN = 100, 20_000, 50
GRAPH = "https://graph.microsoft.com/v1.0"
ID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")


class DirectoryError(ValueError):
    """Told to the administrator: what is wrong, and what to do about it."""


@dataclass(frozen=True)
class Member:
    id: str
    user: str  # what Keycloak will call them, or nothing if that is not known before they come
    name: str


class Directory(Protocol):
    """What Search Monkey needs of a directory. All may raise DirectoryError."""

    def test(self) -> None:
        """Whether groups and people can be read."""

    def find(self, text: str) -> list[dict]:
        """Groups with this in their name, each with id, name and about. Some of all, if it is empty."""

    def group(self, group_id: str) -> str | None:
        """Its name. None: it is gone."""

    def members(self, group_id: str) -> list[Member]:
        """Everyone in it, also through groups inside it."""

    def groups_of(self, person_id: str, among: list[str]) -> set[str]:
        """Which of these groups someone is in."""


class Microsoft:
    """Entra ID, by Microsoft Graph. It may read the names of people and groups, and who is in them, and nothing more."""

    def __init__(self, tenant: str, client_id: str, secret: str, http: httpx.Client):
        self._tenant, self._client_id, self._secret, self._http = tenant, client_id, secret, http
        self._token = ""

    def _sign_in(self) -> str:
        try:
            reply = self._http.post(f"{MICROSOFT_LOGIN}/{quote(self._tenant, safe='')}/oauth2/v2.0/token", data={
                "grant_type": "client_credentials", "client_id": self._client_id, "client_secret": self._secret,
                "scope": "https://graph.microsoft.com/.default"})
            given = reply.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise DirectoryError("Microsoft does not answer. The server needs to reach login.microsoftonline.com and graph.microsoft.com.") from exc
        if reply.status_code == 200 and isinstance(given, dict) and isinstance(given.get("access_token"), str):
            return given["access_token"]
        codes = given.get("error_codes") if isinstance(given, dict) else None
        codes = set(codes) if isinstance(codes, list) and all(isinstance(code, int) for code in codes) else set()
        if codes & {90002, 900023, 900021}:
            raise DirectoryError("Microsoft does not know this Directory (tenant) ID. Copy it again from the Overview page.")
        if codes & {700016, 90013, 900144}:
            raise DirectoryError("Microsoft does not know this Application (client) ID. Copy it again from the Overview page.")
        if codes & {7000215, 7000216}:
            raise DirectoryError("Microsoft does not accept the client secret. Copy its Value, and not its Secret ID.")
        if 7000222 in codes:
            raise DirectoryError("The client secret has ended. Make a new one at Microsoft, and type it in here.")
        raise DirectoryError(f"Microsoft refused the connection{f' (AADSTS{min(codes)})' if codes else ''}. Look at the IDs and the client secret again.")

    def _ask(self, path: str, needs: str, data=None, missing: bool = False) -> dict | None:
        """path: below GRAPH, or the whole address of a next page. missing: None if there is no such thing."""
        url = path if path.startswith("https://") else f"{GRAPH}{path}"
        if not url.startswith(f"{GRAPH}/"):  # our token goes nowhere else
            raise DirectoryError("Microsoft sent us on to another address.")
        self._token = self._token or self._sign_in()
        try:
            reply = self._http.request("GET" if data is None else "POST", url, json=data,
                                       headers={"Authorization": f"Bearer {self._token}", "ConsistencyLevel": "eventual"})
            if missing and reply.status_code == 404:
                return None
            if reply.status_code in (401, 403):
                raise DirectoryError(f"Microsoft does not let us read this. Under API permissions, add {needs} as an application permission and "
                                     "press Grant admin consent. It can take a few minutes until it counts.")
            if reply.status_code != 200:
                raise DirectoryError(f"Microsoft answered with status {reply.status_code}. It is tried again by itself.")
            found = reply.json()
        except httpx.HTTPError as exc:
            raise DirectoryError("Microsoft does not answer. It is tried again by itself.") from exc
        except json.JSONDecodeError as exc:
            raise DirectoryError("Microsoft gave an answer that makes no sense.") from exc
        if not isinstance(found, dict):
            raise DirectoryError("Microsoft gave an answer that makes no sense.")
        return found

    def test(self) -> None:
        self._ask("/groups?$top=1&$select=id,displayName", "GroupMember.Read.All")
        self._ask("/users?$top=1&$select=id,displayName,userPrincipalName", "User.ReadBasic.All")

    def find(self, text: str) -> list[dict]:
        wanted = re.sub(r'["\\]', " ", text).strip()
        search = f"&$search={quote(chr(34) + 'displayName:' + wanted + chr(34), safe='')}" if wanted else ""
        found = self._ask(f"/groups?$top={SHOWN}&$count=true&$select=id,displayName,groupTypes,visibility{search}", "GroupMember.Read.All")
        return sorted(
            ({"id": one["id"], "name": _plain(one.get("displayName")) or one["id"],
              "about": "Microsoft 365 group" if "Unified" in (one.get("groupTypes") or ()) else "Security group"}
             for one in found.get("value", ()) if ID.fullmatch(str(one.get("id"))) and one.get("visibility") != "HiddenMembership"),
            key=lambda one: one["name"].lower())

    def group(self, group_id: str) -> str | None:
        found = self._ask(f"/groups/{group_id}?$select=id,displayName", "GroupMember.Read.All", missing=True)
        return None if found is None else _plain(found.get("displayName")) or group_id

    def members(self, group_id: str) -> list[Member]:
        found: list[Member] = []
        page = f"/groups/{group_id}/transitiveMembers?$top=999&$select=id,displayName,userPrincipalName"
        while page:
            some = self._ask(page, "GroupMember.Read.All and User.ReadBasic.All", missing=True)
            if some is None:
                return []
            for one in some.get("value", ()):
                if one.get("@odata.type") == "#microsoft.graph.user" and ID.fullmatch(str(one.get("id"))):
                    user = _plain(one.get("userPrincipalName")).lower()
                    # A guest signs in with an address of their own, which this is not.
                    found.append(Member(one["id"], "" if "#ext#" in user else user, _plain(one.get("displayName"))))
            if len(found) > MOST_MEMBERS:
                raise DirectoryError(f"One of the groups has more than {MOST_MEMBERS:,} people, which is too many. Choose smaller ones.")
            page = some.get("@odata.nextLink") or ""
        return found

    def groups_of(self, person_id: str, among: list[str]) -> set[str]:
        found: set[str] = set()
        for i in range(0, len(among), 20):  # as many as Microsoft takes at once
            some = self._ask(f"/users/{person_id}/checkMemberGroups", "GroupMember.Read.All and User.ReadBasic.All",
                             {"groupIds": among[i:i + 20]}, missing=True)
            found.update((some or {}).get("value", ()))
        return found & set(among)


KINDS = {"microsoft": Microsoft}


def _plain(value) -> str:
    return "".join(c for c in value if c.isprintable()).strip()[:200] if isinstance(value, str) else ""


class Directories:
    """Any thread may use it."""

    def __init__(self, db: Database, people: People, auth: Auth, passwords: Passwords, alerts: Alerts,
                 http: httpx.Client | None = None, clock=time.time):
        self._db, self._people, self._auth, self._passwords, self._alerts, self._clock = db, people, auth, passwords, alerts, clock
        self._http = http or httpx.Client(timeout=30, follow_redirects=False, trust_env=False)
        self._changing = threading.RLock()  # who is in which group, in Keycloak
        self._came: dict[str, float] = {}  # when someone was last looked at by themselves
        self._stopping = threading.Event()
        self._thread = threading.Thread(target=self._run, name="directories", daemon=True)

    # --- what is kept

    def _row(self, name: str) -> dict | None:
        return self._db.row("SELECT * FROM directories WHERE name = ?", name)

    def _groups(self, name: str) -> list[dict]:
        return self._db.rows("SELECT * FROM directory_groups WHERE directory = ? ORDER BY name COLLATE NOCASE", name)

    def _open(self, row: dict) -> Directory:
        return KINDS[row["kind"]](row["tenant"], row["client_id"], self._passwords.open(row["secret"]), self._http)

    def about(self, name: str) -> dict | None:
        """For the administrators. None: this service only signs people in."""
        row = self._row(name)
        if row is None:
            return None
        paths = {group["id"]: group["path"] for group in self._people.groups()}
        return {
            "ends": row["ends"], "enter": bool(row["enter"]), "good_at": row["good_at"], "problem": row["problem"],
            "groups": [{"id": group["theirs"], "name": group["name"], "path": paths[group["ours"]],
                        "members": [{"user": member["user"], "name": member["name"]} for member in json.loads(group["members"])]}
                       for group in self._groups(name) if group["ours"] in paths],
        }

    def user_names(self) -> set[str]:
        """Of those in the chosen groups, also before they ever came."""
        return {member["user"] for row in self._db.rows("SELECT members FROM directory_groups")
                for member in json.loads(row["members"]) if member["user"]}

    def entering(self) -> set[str]:
        """The groups, as Keycloak's ids, whose people may come in as viewers."""
        return {row["ours"] for row in self._db.rows(
            "SELECT ours FROM directory_groups JOIN directories ON directory = directories.name WHERE enter")}

    def all_groups(self) -> dict[str, dict]:
        """Those that companies decide about, by Keycloak's id."""
        return {row["ours"]: {"from": self._label(row["directory"]), "enter": bool(row["enter"]),
                              "members": [{"user": one["user"], "name": one["name"]} for one in json.loads(row["members"])]}
                for row in self._db.rows("SELECT directory, ours, members, enter FROM directory_groups JOIN directories ON directory = directories.name")}

    def held(self, ours: str) -> set[str]:
        """The accounts, by their id, that the company decides about for this group. Someone else may be in it by hand."""
        row = self._db.row("SELECT directory FROM directory_groups WHERE ours = ?", ours)
        return {account.id for account in self._people.from_service(row["directory"])} if row else set()

    @property
    def problem(self) -> str:
        """What administrators should see on every page."""
        for row in self._db.rows("SELECT * FROM directories WHERE is_on ORDER BY name"):
            told = json.loads(row["told"] or "{}")
            if told.get("failing"):
                return f"The groups of {self._label(row['name'])} cannot be read: {row['problem']}"
            if told.get("ends"):
                return f"The client secret of {self._label(row['name'])} ends on {row['ends']}. Make a new one there, and type it in under Company sign-in."
        return ""

    @staticmethod
    def _label(name: str) -> str:
        return name.capitalize()

    # --- setting it up

    def _with(self, name: str, kind, tenant, client_id, secret) -> tuple[Directory, str]:
        """With the secret that was typed in, or the one that is kept for this very connection. And which one that is."""
        if kind not in KINDS:
            raise ValueError("Groups can only be read from Microsoft")
        if not all(isinstance(value, str) and len(value) <= 2000 and value.isprintable() for value in (tenant, client_id, secret)):
            raise ValueError("Send tenant, client_id and client_secret, each as text.")
        tenant, client_id, secret = tenant.strip().lower(), client_id.strip().lower(), secret.strip()
        for value, what in ((tenant, "Directory (tenant) ID"), (client_id, "Application (client) ID")):
            if not ID.fullmatch(value):
                raise ValueError(f"The {what} looks like 1234abcd-12ab-34cd-56ef-1234567890ab. Copy it from the Overview page at Microsoft.")
        row = self._row(name)
        if not secret:
            if row is None:
                raise ValueError("Type in the client secret, its Value. To read groups it is needed once more, even if people sign in with it already.")
            if (row["tenant"], row["client_id"]) != (tenant, client_id):
                raise ValueError("With other IDs, the client secret is needed again.")
            secret = self._passwords.open(row["secret"])
        return KINDS[kind](tenant, client_id, secret, self._http), secret

    def try_out(self, data: dict) -> None:
        self._with(data.get("name", ""), data.get("kind"), data.get("tenant", ""), data.get("client_id", ""), data.get("client_secret", ""))[0].test()

    def find(self, data: dict) -> list[dict]:
        text = data.get("find", "")
        if not isinstance(text, str) or len(text) > 100:
            raise ValueError("find must be text of up to 100 characters")
        return self._with(data.get("name", ""), data.get("kind"), data.get("tenant", ""), data.get("client_id", ""),
                          data.get("client_secret", ""))[0].find(text)

    def prepare(self, name: str, data: dict) -> dict:
        """Checks all that can be checked, before anything is changed."""
        ids, ends, enter = data.get("company_groups"), data.get("ends", ""), data.get("enter", True)
        if not isinstance(ids, list) or not all(isinstance(one, str) and ID.fullmatch(one) for one in ids):
            raise ValueError("company_groups must be a list of the IDs of groups")
        if len(ids := list(dict.fromkeys(ids))) > MOST_GROUPS:
            raise ValueError(f"Choose up to {MOST_GROUPS} groups")
        if type(enter) is not bool:
            raise ValueError("enter must be true or false")
        try:
            assert isinstance(ends, str)
            if ends:
                ends = date.fromisoformat(ends).isoformat()
        except (AssertionError, ValueError):
            raise ValueError("ends must be a day, such as 2027-06-30, or left out") from None
        directory, secret = self._with(name, data.get("kind"), data.get("tenant", ""), data.get("client_id", ""), data.get("client_secret", ""))
        directory.test()
        have = {group["theirs"] for group in self._groups(name)}
        names = {}
        for one in ids:
            if one not in have:
                if (found := directory.group(one)) is None:
                    raise ValueError("One of the groups is not there any more. Look for it again.")
                names[one] = found
        return {"kind": data["kind"], "tenant": data["tenant"].strip().lower(), "client_id": data["client_id"].strip().lower(),
                "secret": secret, "ends": ends, "enter": enter, "ids": ids, "names": names}

    def leaving(self, name: str, ids: Iterable[str]) -> list[str]:
        """The groups here, as Keycloak's ids, that are no longer among the chosen ones."""
        return [group["ours"] for group in self._groups(name) if group["theirs"] not in ids]

    def save(self, name: str, wanted: dict, mapped: dict[str, str]) -> None:
        """mapped: groups that were connected by hand before, their ID to the path here. They stay the same group, with its access."""
        with self._changing:
            before = self._row(name)
            held = self._passwords.keep(wanted["secret"])
            self._db.write(
                "INSERT INTO directories (name, kind, tenant, client_id, secret, ends, enter) VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (name) DO UPDATE SET kind = excluded.kind, tenant = excluded.tenant, client_id = excluded.client_id, "
                "secret = excluded.secret, ends = excluded.ends, enter = excluded.enter",
                name, wanted["kind"], wanted["tenant"], wanted["client_id"], held, wanted["ends"], wanted["enter"])
            if before:
                self._passwords.forget(before["secret"])
            groups = {group["path"]: group["id"] for group in self._people.groups()}
            taken = {row["ours"] for row in self._db.rows("SELECT ours FROM directory_groups")}
            for theirs, called in wanted["names"].items():
                ours = groups.get(mapped.get(theirs, ""))
                if ours is None or ours in taken:
                    path = self._free_name(called, name, groups)
                    self._people.add_group(path)
                    groups = {group["path"]: group["id"] for group in self._people.groups()}
                    ours = groups[path]
                taken.add(ours)
                self._db.write("INSERT INTO directory_groups (directory, theirs, ours, name) VALUES (?, ?, ?, ?)", name, theirs, ours, called)
            for group in self._groups(name):
                self._people.lets_in(group["ours"], wanted["enter"])
        if before and before["enter"] != wanted["enter"]:
            self.tell_all(name)

    def _free_name(self, called: str, service: str, there: Iterable[str]) -> str:
        """A group that is here already has people and access of its own, so another with its name is told apart."""
        name = re.sub(r"\s+", " ", re.sub(r"[/,]", " ", called)).strip()[:70] or "Group"
        taken = {path.lower() for path in there}
        for free in (name, f"{name} ({self._label(service)})", *(f"{name} ({self._label(service)} {i})" for i in range(2, 1000))):
            if free.lower() not in taken:
                return free
        raise ValueError(f"There are too many groups called {name}")

    def forget_group(self, ours: str) -> None:
        self._db.write("DELETE FROM directory_groups WHERE ours = ?", ours)

    def turn(self, name: str, on: bool) -> None:
        self._db.write("UPDATE directories SET is_on = ?, tried_at = 0 WHERE name = ?", on, name)

    def remove(self, name: str) -> None:
        """The groups stay, with their access and whoever was put into them by hand."""
        with self._changing:
            self._apply(name, {}, all_out=True)
            for group in self._groups(name):
                self._people.lets_in(group["ours"], False)
            row = self._row(name)
            self._db.write("DELETE FROM directory_groups WHERE directory = ?", name)
            self._db.write("DELETE FROM directories WHERE name = ?", name)
            if row:
                self._passwords.forget(row["secret"])

    # --- looking

    def look(self, name: str) -> str:
        """Reads who is in each group, and has Keycloak say the same. The problem, or nothing."""
        row, began = self._row(name), self._clock()
        if row is None:
            return ""
        problem, good = "", False
        try:
            directory, found = self._open(row), {}
            for group in self._groups(name):
                if (called := directory.group(group["theirs"])) is None:
                    problem = f"The group {group['name']} is not there any more, so nobody is in it."
                    found[group["theirs"]] = group["name"], []
                else:
                    found[group["theirs"]] = called, directory.members(group["theirs"])
            good = True
        except (DirectoryError, VaultError) as exc:
            problem = str(exc)
        with self._changing:
            if (row := self._row(name)) is None or not row["is_on"]:
                return ""
            if good:
                for theirs, (called, members) in found.items():
                    self._db.write("UPDATE directory_groups SET name = ?, members = ? WHERE directory = ? AND theirs = ?", called,
                                   json.dumps([vars(member) for member in members], ensure_ascii=False), name, theirs)
                self._db.write("UPDATE directories SET good_at = ? WHERE name = ?", began, name)
            try:
                if good:
                    self._apply(name, {theirs: {member.id for member in members} for theirs, (_, members) in found.items()}, began)
                elif self._too_old(row):
                    self._apply(name, {}, all_out=True)
            except AccountsError as exc:
                problem, good = str(exc), False
            self._db.write("UPDATE directories SET tried_at = ?, problem = ? WHERE name = ?", self._clock(), problem, name)
            self._tell(row, good, problem)
        return problem

    def _too_old(self, row: dict) -> bool:
        return self._clock() - row["good_at"] > KEEP

    def _apply(self, name: str, wanted: dict[str, set[str]], began: float = 0, all_out: bool = False) -> None:
        """Only for people who come from there: someone else may be in the group by hand. wanted: who is in each, by its ID there."""
        accounts = self._people.from_service(name)
        changed: dict[str, str] = {}
        there = {group["id"] for group in self._people.groups()}
        for group in self._groups(name):
            if group["ours"] not in there:  # deleted in Keycloak itself
                self.forget_group(group["ours"])
                continue
            if not all_out and group["theirs"] not in wanted:  # chosen while we were reading
                continue
            have = self._people.members(group["ours"])
            should = wanted.get(group["theirs"], set())
            add, remove = [], []
            for account in accounts:
                # Someone who signed in since then was looked at more recently. Without an ID, they have not come back since groups are read.
                if not all_out and (not account.directory_id or self._came.get(account.id, 0) >= began):
                    continue
                if (is_in := account.id in have) != (account.directory_id in should):
                    (remove if is_in else add).append(account.id)
                    changed[account.id] = account.user
            if add or remove:
                self._people.change_members(group["ours"], add, remove)
        for account_id, user in changed.items():
            self._told_of(account_id, user, name)

    def tell_all(self, name: str) -> None:
        """After a change to what the groups give, and not to who is in them."""
        for account in self._people.from_service(name):
            role, groups = self._people.standing(account.id)
            self._auth.person_changed(account.user, role, groups)

    def _told_of(self, account_id: str, user: str, name: str) -> None:
        role, groups = self._people.standing(account_id)
        self._auth.person_changed(user, role, groups)
        self._db.log(name, "change person", detail=f"{user}: {role or 'no role'}, {', '.join(groups) or 'no groups'}")

    def arrived(self, user: str) -> bool:
        """Someone is signing in. Whether that changed their groups, so that what Keycloak just said of them is old.

        It never keeps anyone from signing in: with a problem, they have the groups that they had."""
        if not self._db.row("SELECT 1 AS found FROM directory_groups JOIN directories ON directory = directories.name WHERE is_on"):
            return False
        try:
            account, name = self._people.came_from(user)
            row = self._row(name) if name else None
            groups = self._groups(name) if row and row["is_on"] else []
            if not groups or not account.directory_id or not ID.fullmatch(account.directory_id):
                return False
            now = self._clock()
            try:
                inside = self._open(row).groups_of(account.directory_id, [group["theirs"] for group in groups])
            except (DirectoryError, VaultError):
                inside = set() if self._too_old(row) else {
                    group["theirs"] for group in groups if any(member["id"] == account.directory_id for member in json.loads(group["members"]))}
            with self._changing:
                self._came[account.id] = now
                there, before = {group["id"] for group in self._people.groups()}, self._people.group_ids(account.id)
                change = [(group["ours"], group["theirs"] in inside) for group in self._groups(name)
                          if group["ours"] in there and (group["ours"] in before) != (group["theirs"] in inside)]
                for ours, is_in in sorted(change, key=lambda one: one[1]):  # what goes, goes first
                    self._people.change_members(ours, [account.id] if is_in else [], [] if is_in else [account.id])
                if change:
                    self._told_of(account.id, account.user, name)
            return bool(change)
        except (AccountsError, httpx.HTTPError) as exc:
            print(f"  directories: {type(exc).__name__} as {user} came", file=sys.stderr, flush=True)
            return False

    # --- telling

    def _tell(self, row: dict, good: bool, problem: str) -> None:
        name, label, told = row["name"], self._label(row["name"]), json.loads(row["told"] or "{}")
        now = dict(told)
        now["missed"] = 0 if good else told.get("missed", 0) + 1
        if good and told.get("failing"):
            now["failing"] = False
            self._alerts.announce("directory_recovered", f"The groups of {label} can be read again.", "#company-sign-in")
        elif not good and now["missed"] == 2:  # one miss is not worth a word
            now["failing"] = True
            self._alerts.announce("directory_failing", f"The groups of {label} cannot be read. The last known ones count for a day.", "#company-sign-in")
        near = bool(row["ends"]) and (date.fromisoformat(row["ends"]) - date.fromtimestamp(self._clock())).days <= WARN
        now["ends"] = row["ends"] if near else ""
        if near and told.get("ends") != row["ends"]:
            self._alerts.announce("directory_secret_ends", f"The client secret of {label} ends on {row['ends']}. After that, nobody can sign in with it.",
                                  "#company-sign-in")
        if now != told:
            self._db.write("UPDATE directories SET told = ? WHERE name = ?", json.dumps(now), name)

    def round(self) -> None:
        now = self._clock()
        self._came = {person: at for person, at in list(self._came.items()) if now - at < 3600}
        for row in self._db.rows("SELECT name, tried_at, told FROM directories WHERE is_on"):
            if now - row["tried_at"] >= (SOONER if json.loads(row["told"] or "{}").get("missed") else EVERY):
                self.look(row["name"])

    def _run(self) -> None:
        while not self._stopping.wait(10):
            try:
                self.round()
            except Exception as exc:  # tried again at the next round
                print(f"  directories: {type(exc).__name__}", file=sys.stderr, flush=True)

    def begin(self) -> None:
        self._thread.start()

    def end(self) -> None:
        self._stopping.set()
        self._thread.join(timeout=10)
