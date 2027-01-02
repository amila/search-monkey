"""What the control plane remembers, in one SQLite file that nothing else opens."""

import json
import sqlite3
import threading
import time
from pathlib import Path

from search_monkey_connectors import flow

from .groups import as_typed, from_keycloak, to_keycloak

SCHEMA = """
CREATE TABLE IF NOT EXISTS agents (
    id TEXT PRIMARY KEY,
    version INTEGER NOT NULL,            -- the newest definition
    wanted TEXT NOT NULL DEFAULT 'stopped',
    restart INTEGER NOT NULL DEFAULT 0,  -- asked for, and not done yet
    launch TEXT NOT NULL DEFAULT '',     -- names one start of the container
    launched_version INTEGER,
    ended TEXT NOT NULL DEFAULT '',      -- the last launch that is known to be over
    secret BLOB,                         -- encrypted; new with every launch
    secret_hash TEXT NOT NULL DEFAULT '',
    failures INTEGER NOT NULL DEFAULT 0, -- in a row
    next_try REAL NOT NULL DEFAULT 0,
    error TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    created_by TEXT NOT NULL,
    image TEXT NOT NULL DEFAULT '',        -- the version of search-monkey it runs; empty before its first start
    image_before TEXT NOT NULL DEFAULT '', -- to go back to, until the new one has proved itself
    upgrade INTEGER NOT NULL DEFAULT 0,    -- asked for, and waiting its turn
    learning TEXT NOT NULL DEFAULT '',     -- how far it was with its documents when it was stopped, as JSON; empty: done
    told TEXT NOT NULL DEFAULT ''          -- what alerts have said, as JSON
);
CREATE TABLE IF NOT EXISTS versions (
    agent TEXT NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    definition TEXT NOT NULL,
    created_at REAL NOT NULL,
    created_by TEXT NOT NULL,
    PRIMARY KEY (agent, version)
);
CREATE TABLE IF NOT EXISTS providers (
    name TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    base_url TEXT NOT NULL DEFAULT '',
    key BLOB,                            -- its name in the vault; see passwords.py
    embedding_models TEXT NOT NULL DEFAULT '', -- JSON, a list of names; empty: those known for its kind
    rerank_models TEXT NOT NULL DEFAULT '',     -- the same, for re-sorting what was found
    answer_models TEXT NOT NULL DEFAULT ''      -- the same, for writing answers
);
CREATE TABLE IF NOT EXISTS choices (     -- of the administrators, for Search Monkey itself
    name TEXT PRIMARY KEY,
    value TEXT NOT NULL                  -- JSON
);
CREATE TABLE IF NOT EXISTS folders (     -- of the server, that agents may be given
    name TEXT PRIMARY KEY,
    path TEXT NOT NULL                   -- inside SERVER_FOLDERS
);
CREATE TABLE IF NOT EXISTS stores (      -- buckets and shares elsewhere; no name is also one of folders
    name TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    settings TEXT NOT NULL,              -- JSON
    secret BLOB                          -- its name in the vault
);
CREATE TABLE IF NOT EXISTS write_keys (  -- of the buckets that connectors may put documents in
    store TEXT PRIMARY KEY REFERENCES stores(name) ON DELETE CASCADE,
    secret BLOB NOT NULL,                -- its name in the vault; the key's id is among the store's settings
    groups TEXT                          -- a JSON list of those that may set up connectors for it; NULL: everyone
);
CREATE TABLE IF NOT EXISTS connectors (  -- no name is also one of folders or stores; see connectors.py
    name TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    flow TEXT NOT NULL DEFAULT '{}',     -- JSON; see flow.py of search_monkey_connectors
    drawn TEXT NOT NULL DEFAULT '',      -- the part of the flow that its documents were named and placed by
    stores TEXT NOT NULL DEFAULT '[]',   -- JSON, where it may have documents: buckets of stores; empty: this server's disk
    run TEXT NOT NULL DEFAULT '',        -- names the container at work; empty: there is none
    run_at REAL NOT NULL DEFAULT 0,      -- when it began
    next_at REAL,                        -- NULL: only when someone asks
    trim INTEGER NOT NULL DEFAULT 0,     -- whether the next run may remove most of the documents
    state TEXT NOT NULL DEFAULT 'new',   -- new, good or look: someone should look at it
    note TEXT NOT NULL DEFAULT '',       -- why
    last TEXT NOT NULL DEFAULT '{}',     -- what the last run did, as JSON
    last_at REAL,
    failures INTEGER NOT NULL DEFAULT 0, -- in a row
    documents INTEGER NOT NULL DEFAULT 0,
    deleted INTEGER NOT NULL DEFAULT 0,  -- asked for, and not done yet
    created_at REAL NOT NULL,
    created_by TEXT NOT NULL,
    owner TEXT NOT NULL DEFAULT '',      -- whose it is; empty: that person is gone
    groups TEXT NOT NULL DEFAULT '[]',   -- JSON, those that it is shared with
    people TEXT NOT NULL DEFAULT '[]',
    editor_groups TEXT NOT NULL DEFAULT '[]', -- JSON, those that may also change it
    editor_people TEXT NOT NULL DEFAULT '[]',
    call_hash TEXT NOT NULL DEFAULT '',  -- of what is secret in the address that starts it; empty: it has none
    stopped TEXT NOT NULL DEFAULT ''     -- user, or admin: then only an administrator starts it again
);
CREATE TABLE IF NOT EXISTS tokens (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    hash TEXT NOT NULL UNIQUE,
    owner TEXT NOT NULL,
    role TEXT NOT NULL,
    groups TEXT NOT NULL,
    agents TEXT,                         -- a JSON list, or NULL for all
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    used_at REAL
);
CREATE TABLE IF NOT EXISTS sessions (
    hash TEXT PRIMARY KEY,
    user TEXT NOT NULL,
    role TEXT NOT NULL,
    groups TEXT NOT NULL,
    refresh BLOB,                        -- encrypted
    checked_at REAL NOT NULL,
    expires_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS links (       -- that sign someone in once; see sign_in_link.py
    hash TEXT PRIMARY KEY,
    expires_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS changed (     -- when what someone may do changed; see Auth.access_token
    user TEXT PRIMARY KEY,
    at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS usage (       -- tokens, as the model providers count them
    agent TEXT NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
    day TEXT NOT NULL,                   -- in UTC
    input INTEGER NOT NULL,
    output INTEGER NOT NULL,
    calls INTEGER NOT NULL,
    PRIMARY KEY (agent, day)
);
CREATE TABLE IF NOT EXISTS webhooks (
    name TEXT PRIMARY KEY,
    url BLOB NOT NULL,                   -- its name in the vault, since it often holds a secret
    host TEXT NOT NULL,
    sent_at REAL,
    problem TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY,
    time REAL NOT NULL,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    agent TEXT,
    detail TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS seen (        -- up to where each administrator has seen the notices in audit
    user TEXT PRIMARY KEY,
    audit INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS services (    -- that connectors collect from; see services.py
    name TEXT PRIMARY KEY, kind TEXT NOT NULL, settings TEXT NOT NULL,
    secret BLOB,                         -- a name in the vault, for all its passwords and keys together
    host_key TEXT NOT NULL DEFAULT '',   -- by which an SFTP server is known again
    near INTEGER NOT NULL DEFAULT 0,     -- it is in a private network, and an administrator allowed that
    groups TEXT                          -- whose connectors may use it; NULL: everyone's
);
CREATE TABLE IF NOT EXISTS directories ( -- sign-in services whose groups are read; see directory.py
    name TEXT PRIMARY KEY,               -- as Keycloak has the service
    kind TEXT NOT NULL,
    tenant TEXT NOT NULL,
    client_id TEXT NOT NULL,
    secret BLOB,                         -- its name in the vault
    ends TEXT NOT NULL DEFAULT '',       -- the day until which the secret is good, if someone said so
    enter INTEGER NOT NULL DEFAULT 1,    -- whether everyone in the chosen groups may come in
    is_on INTEGER NOT NULL DEFAULT 1,
    tried_at REAL NOT NULL DEFAULT 0,
    good_at REAL NOT NULL DEFAULT 0,     -- when the groups were last read
    problem TEXT NOT NULL DEFAULT '',
    told TEXT NOT NULL DEFAULT ''        -- what alerts have said, as JSON
);
CREATE TABLE IF NOT EXISTS directory_groups (  -- those that an administrator chose
    directory TEXT NOT NULL REFERENCES directories(name) ON DELETE CASCADE,
    theirs TEXT NOT NULL,                -- its ID there, which stays when it is renamed
    ours TEXT NOT NULL UNIQUE,           -- the ID of the group in Keycloak
    name TEXT NOT NULL,                  -- what it is called there
    members TEXT NOT NULL DEFAULT '[]',  -- as last read, as JSON
    PRIMARY KEY (directory, theirs)
);
CREATE TABLE IF NOT EXISTS add_ons (     -- those that are on; see add_ons.py
    name TEXT PRIMARY KEY,               -- as in add_ons.json
    secret BLOB,                         -- a name in the vault, for its key or its sign-in
    tools TEXT NOT NULL,                 -- what it can do, and which of that monkeys may use, as JSON
    problem TEXT NOT NULL DEFAULT '',
    used_at REAL,
    added_at REAL NOT NULL,
    added_by TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS loose (       -- names in the vault that may be unused, to delete there; see passwords.py
    name TEXT PRIMARY KEY,
    since REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS agents_secret ON agents(secret_hash);
"""
SCHEMA_VERSION = 23
UPDATES = {  # to each version, from the one before; tables that are new are made by SCHEMA
    2: (
        "ALTER TABLE agents ADD COLUMN image TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE agents ADD COLUMN image_before TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE agents ADD COLUMN upgrade INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE agents ADD COLUMN told TEXT NOT NULL DEFAULT ''",
    ),
    3: (),
    4: (),
    5: (),
    6: ("ALTER TABLE providers ADD COLUMN embedding_models TEXT NOT NULL DEFAULT ''",),
    7: (),
    8: ("ALTER TABLE providers ADD COLUMN rerank_models TEXT NOT NULL DEFAULT ''",),
    # An agent without a model had the usual one of that time. By name it keeps it, whatever comes first in the new list.
    9: (
        "ALTER TABLE providers ADD COLUMN answer_models TEXT NOT NULL DEFAULT ''",
        *(f"UPDATE versions SET definition = json_set(definition, '$.model', '{model}') "
          "WHERE trim(coalesce(json_extract(definition, '$.model'), '')) = '' AND json_extract(definition, '$.provider') "
          f"IN (SELECT name FROM providers WHERE kind = '{kind}')"
          for kind, model in (("ollama", "qwen3.5:9b"), ("gemini", "gemini-3.8-flash"), ("anthropic", "claude-opus-5-6"))),
    ),
    # Groups are kept without Keycloak's slash.
    10: (
        "UPDATE versions SET definition = plain_access(definition)",
        "UPDATE sessions SET groups = plain_groups(groups)",
        "UPDATE tokens SET groups = plain_groups(groups)",
    ),
    11: ("ALTER TABLE agents ADD COLUMN learning TEXT NOT NULL DEFAULT ''",),
    12: (),
    13: (),  # and passwords.py moves passwords into the vault, which earlier versions do not know
    # A connector belongs to whoever made it, also if that was with a token.
    14: (
        "ALTER TABLE write_keys ADD COLUMN groups TEXT",
        "ALTER TABLE connectors ADD COLUMN owner TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE connectors ADD COLUMN groups TEXT NOT NULL DEFAULT '[]'",
        "ALTER TABLE connectors ADD COLUMN people TEXT NOT NULL DEFAULT '[]'",
        "ALTER TABLE connectors ADD COLUMN stopped TEXT NOT NULL DEFAULT ''",
        "UPDATE connectors SET owner = CASE WHEN instr(created_by, ' (token ') THEN "
        "substr(created_by, 1, instr(created_by, ' (token ') - 1) ELSE created_by END",
    ),
    15: (
        "ALTER TABLE connectors ADD COLUMN flow TEXT NOT NULL DEFAULT '{}'",
        "ALTER TABLE connectors ADD COLUMN drawn TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE connectors ADD COLUMN stores TEXT NOT NULL DEFAULT '[]'",
        "UPDATE connectors SET flow = flow_of(sources, every, store), stores = json_array(store)",
        "UPDATE connectors SET drawn = drawn_by(flow)",  # so that nothing is fetched again
        *(f"ALTER TABLE connectors DROP COLUMN {name}" for name in ("sources", "every", "store")),
    ),
    16: (),
    17: (),
    18: ("ALTER TABLE connectors ADD COLUMN call_hash TEXT NOT NULL DEFAULT ''",),
    # Versions 17 and 18 had sources with a password, and stores at Azure and Google. The passwords are noted as unused, so that
    # passwords.py deletes them from the vault.
    19: (
        "INSERT OR IGNORE INTO loose SELECT substr(CAST(secret AS TEXT), 6), 0 FROM sign_ins",
        "INSERT OR IGNORE INTO loose SELECT substr(CAST(secret AS TEXT), 6), 0 FROM write_keys WHERE store IN (SELECT name FROM stores WHERE kind IN ('azure', 'google'))",
        "INSERT OR IGNORE INTO loose SELECT substr(CAST(secret AS TEXT), 6), 0 FROM stores WHERE kind IN ('azure', 'google')",
        "DELETE FROM stores WHERE kind IN ('azure', 'google')",
        "DELETE FROM choices WHERE name = 'near_servers'",
        "DROP TABLE sign_ins",
        "UPDATE connectors SET flow = without_gone(flow), stopped = CASE stopped WHEN '' THEN 'user' ELSE stopped END, next_at = NULL WHERE flow != without_gone(flow)",
    ),
    20: (),  # services, a new table
    21: (),  # directories and their groups, new tables
    # Those a connector was shared with could also change it. From here on they only use it, until its owner says otherwise.
    22: (
        "ALTER TABLE connectors ADD COLUMN editor_groups TEXT NOT NULL DEFAULT '[]'",
        "ALTER TABLE connectors ADD COLUMN editor_people TEXT NOT NULL DEFAULT '[]'",
    ),
    23: (),  # add-ons, a new table
}
NEW_SETTINGS = {  # that older definitions do not have
    "folders": {}, "daily_tokens": None, "people": {},
    "search": "words", "embedding_provider": "ollama", "embedding_model": "", "chunks": "passages",
    "rerank_provider": "", "rerank_model": "", "add_ons": [],
}
# Columns that set() may change, so that no name ever comes from outside.
AGENT_COLUMNS = frozenset((
    "wanted", "restart", "launch", "launched_version", "ended", "secret", "secret_hash",
    "failures", "next_try", "error", "image", "image_before", "upgrade", "told", "learning",
))


def _plain_access(definition: str) -> str:
    found = json.loads(definition)
    if not found.get("access"):
        return definition
    plain: dict[str, list[str]] = {}
    # Where both /HR and HR are there, only the one with the slash ever counted, so it is the one to keep.
    for who in sorted(found["access"], key=lambda who: who != to_keycloak(as_typed(who))):
        if name := as_typed(who):
            plain.setdefault(name, found["access"][who])
    return json.dumps(found | {"access": plain}, ensure_ascii=False)


def _plain_groups(groups: str) -> str:
    return json.dumps(sorted({name for group in json.loads(groups) if (name := from_keycloak(group))}))


def _flow_of(sources: str, every: str, store: str) -> str:
    start = {"kind": "asked"} if every == "asked" else {"kind": "timed", "every": every}
    return json.dumps(flow.check(flow.simple(json.loads(sources), start, store)), ensure_ascii=False)


GONE = ("sftp", "bucket", "drive")  # sources that there were in versions 17 and 18


def _without_gone(text: str) -> str:
    """A source of these becomes a website without an address, which people see and can change or remove. What it collected stays."""
    found = json.loads(text)
    if not any(one["kind"] in (*GONE, "appears") for one in found.get("steps", ())):
        return text
    found["steps"] = [{"id": one["id"], "kind": "website", "address": "", "x": one["x"], "y": one["y"]} if one["kind"] in GONE else
                      {"id": one["id"], "kind": "asked", "x": one["x"], "y": one["y"]} if one["kind"] == "appears" else one for one in found["steps"]]
    return json.dumps(found, ensure_ascii=False)


class Database:
    """Any thread may use it. One connection, one statement or transaction at a time."""

    def __init__(self, path: Path | str):
        self._lock = threading.RLock()
        if path != ":memory:":
            Path(path).touch(mode=0o600)
        self._conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode = WAL")
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.create_function("plain_access", 1, _plain_access)
        self._conn.create_function("plain_groups", 1, _plain_groups)
        self._conn.create_function("flow_of", 3, _flow_of)
        self._conn.create_function("drawn_by", 1, lambda text: flow.drawn_by(json.loads(text)))
        self._conn.create_function("without_gone", 1, _without_gone)
        found = self._conn.execute("PRAGMA user_version").fetchone()[0]
        if found > SCHEMA_VERSION:
            raise RuntimeError(f"{path} was made by a newer version of the control plane")
        with self._conn:
            self._conn.execute("BEGIN IMMEDIATE")
            there = {row[0] for row in self._conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            for number in range(found + 1, SCHEMA_VERSION + 1) if found else ():
                for change in UPDATES[number]:
                    # A table that is not there yet is made below, as it is now.
                    words = change.split()
                    if words[words.index("FROM") + 1 if words[0] in ("INSERT", "DELETE") else 2 if words[0] in ("ALTER", "DROP") else 1] in there:
                        self._conn.execute(change)
            if found:
                self._conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        self._conn.executescript(SCHEMA)
        self._conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def rows(self, sql: str, *values) -> list[dict]:
        with self._lock:
            return [dict(row) for row in self._conn.execute(sql, values)]

    def row(self, sql: str, *values) -> dict | None:
        return next(iter(self.rows(sql, *values)), None)

    def write(self, sql: str, *values) -> int:
        with self._lock:
            return self._conn.execute(sql, values).rowcount

    # --- agents

    def agents(self) -> list[dict]:
        return self.rows("SELECT * FROM agents ORDER BY created_at")

    def agent(self, agent_id: str) -> dict | None:
        return self.row("SELECT * FROM agents WHERE id = ?", agent_id)

    def definition(self, agent_id: str, version: int) -> dict:
        found = self.row(
            "SELECT definition FROM versions WHERE agent = ? AND version = ?", agent_id, version
        )
        return NEW_SETTINGS | json.loads(found["definition"])

    def versions(self, agent_id: str, most: int = 200) -> list[dict]:
        """Newest first."""
        return [
            row | {"definition": NEW_SETTINGS | json.loads(row["definition"])} for row in self.rows(
                "SELECT version, definition, created_at, created_by FROM versions WHERE agent = ? "
                "ORDER BY version DESC LIMIT ?", agent_id, most)
        ]

    def had_before(self, agent_id: str, version: int) -> dict[str, dict]:
        """For each datasource that the agent had and has no more in this version: the definition that had it last."""
        now = self.definition(agent_id, version)["datasources"]
        return {row["source"]: self.definition(agent_id, row["last"]) for row in self.rows(
            "SELECT value AS source, max(version) AS last FROM versions, json_each(definition, '$.datasources') "
            "WHERE agent = ? AND version <= ? GROUP BY value", agent_id, version) if row["source"] not in now}

    def add_agent(self, agent_id: str, definition: dict, who: str) -> None:
        now = time.time()
        with self._lock, self._conn:
            self._conn.execute("BEGIN")
            self._conn.execute(
                "INSERT INTO agents (id, version, created_at, created_by) VALUES (?, 1, ?, ?)",
                (agent_id, now, who),
            )
            self._add_version(agent_id, 1, definition, who, now)

    def change_agent(self, agent_id: str, expected: int, definition: dict, who: str) -> int | None:
        """The new version, or None if someone changed the agent since the expected one."""
        with self._lock, self._conn:
            self._conn.execute("BEGIN IMMEDIATE")
            changed = self._conn.execute(
                "UPDATE agents SET version = version + 1 WHERE id = ? AND version = ?",
                (agent_id, expected),
            ).rowcount
            if not changed:
                return None
            self._add_version(agent_id, expected + 1, definition, who, time.time())
            return expected + 1

    def _add_version(self, agent_id: str, version: int, definition: dict, who: str, now: float):
        self._conn.execute(
            "INSERT INTO versions VALUES (?, ?, ?, ?, ?)",
            (agent_id, version, json.dumps(definition, ensure_ascii=False), now, who),
        )

    def set(self, agent_id: str, **values) -> None:
        if unknown := set(values) - AGENT_COLUMNS:
            raise ValueError(f"not a column to change: {unknown}")
        names = ", ".join(f"{name} = ?" for name in values)
        self.write(f"UPDATE agents SET {names} WHERE id = ?", *values.values(), agent_id)

    # --- tokens used

    def count_tokens(self, agent_id: str, day: str, given: int, made: int) -> None:
        self.write(
            "INSERT INTO usage SELECT id, ?, ?, ?, 1 FROM agents WHERE id = ? ON CONFLICT (agent, day) DO UPDATE "
            "SET input = input + excluded.input, output = output + excluded.output, calls = calls + 1",
            day, given, made, agent_id,
        )

    def tokens_on(self, agent_id: str, day: str) -> int:
        found = self.row("SELECT input + output AS n FROM usage WHERE agent = ? AND day = ?", agent_id, day)
        return found["n"] if found else 0

    # --- the audit log

    def log(self, actor: str, action: str, agent: str | None = None, detail: str = "") -> None:
        self.write(
            "INSERT INTO audit (time, actor, action, agent, detail) VALUES (?, ?, ?, ?, ?)",
            time.time(), actor, action, agent, detail[:500],
        )
