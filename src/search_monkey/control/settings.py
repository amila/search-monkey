"""How this control plane is set up: the environment, and files for what is secret."""

import ipaddress
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from cryptography.fernet import Fernet

from ..server.oidc import is_safe
from .passwords import OpenBao, Remembered, Vault

ROLES = ("viewer", "operator", "admin")  # each may do what those before it may
# Keycloak, the sign-in service that comes along
REALM = "search-monkey"
CLIENT = "search-monkey"  # signs people in at our page, and manages accounts for administrators
TOOLS_CLIENT = "search-monkey-tools"  # with which AI tools sign people in
AUDIENCE = "search-monkey-api"  # what an access token must be for, to count here
DIRECTORY_ID = "monkeyDirectoryId"  # of an account in Keycloak: who they are in the directory of their company, see directory.py
ADMIN_SCOPE = "kc-admin-api"  # which Keycloak wants to see before it lets a program manage accounts
KEYCLOAK_PATH = "/keycloak"  # of our own address


class SetupError(ValueError):
    pass


@dataclass(frozen=True)
class ControlSettings:
    public_url: str  # what people open
    data_dir: Path  # a folder for each agent, which its container sees parts of
    db_path: Path | str
    box: Fernet = field(repr=False)  # encrypts what is secret in the database: sessions, and agents' own secrets
    vault: Vault = field(repr=False)  # has the passwords for other services; use it through Passwords
    launcher_socket: str = "/run/launcher/launcher.sock"
    keycloak_url: str = ""  # where we reach it, such as http://keycloak:8080/keycloak; empty: only links and tokens
    client_secret: str = field(default="", repr=False)
    role_names: dict[str, str] = field(
        default_factory=lambda: {f"monkey-{role}": role for role in ROLES}
    )
    ollama_url: str = "http://host.docker.internal:11434"
    agent_subnets: ipaddress.IPv4Network | None = None  # with Docker: where agents are, and people are not
    desktop: bool = False  # for one person on their own computer; see desktop.py
    updates: object = field(default=None, repr=False)  # of the app with a window, which replaces itself; see updates.py

    @property
    def secure(self) -> bool:
        return self.public_url.startswith("https://")

    @property
    def issuer(self) -> str:
        """As people and tokens know it. We ask at realm_url instead, which needs no name or certificate."""
        return f"{self.public_url}{KEYCLOAK_PATH}/realms/{REALM}" if self.keycloak_url else ""

    @property
    def realm_url(self) -> str:
        return f"{self.keycloak_url}/realms/{REALM}"


def _secret_file(env, name: str) -> str:
    """The first line of the file that NAME_FILE names, so that secrets are not in the environment."""
    path = env.get(f"{name}_FILE", "")
    try:
        return Path(path).read_text(encoding="utf-8").strip() if path else ""
    except OSError as exc:
        raise SetupError(f"Cannot read {path} ({name}_FILE): {exc.strerror}") from exc


def load_settings(env=os.environ) -> ControlSettings:
    url = env.get("PUBLIC_URL", "").rstrip("/").lower()
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc or url != f"{parts.scheme}://{parts.netloc}":
        raise SetupError("PUBLIC_URL must be like https://monkeys.example.com, with nothing after it")
    if not is_safe(url):
        raise SetupError("PUBLIC_URL must be https, or localhost: sign-in cookies would cross the network unencrypted")
    try:
        box = Fernet(_secret_file(env, "MASTER_KEY"))
    except ValueError:
        raise SetupError("MASTER_KEY_FILE must name a file with a key from deploy/setup.sh") from None
    vault_url, vault_password = env.get("VAULT_URL", ""), _secret_file(env, "VAULT_PASSWORD")
    if urlsplit(vault_url).scheme not in ("http", "https") or not vault_password:
        raise SetupError("VAULT_URL must be the address of the vault, such as http://vault:8200, and VAULT_PASSWORD_FILE "
                         "name a file with the password for it. ./monkey up sets both")
    if env.get("OIDC_ISSUER"):
        raise SetupError("OIDC_ISSUER is from an earlier version. Accounts are built in now, and other sign-in services "
                         "connect to them on the People page. Run ./monkey up, which changes this")
    keycloak_url = env.get("KEYCLOAK_URL", "").rstrip("/")
    if keycloak_url and urlsplit(keycloak_url).scheme not in ("http", "https"):
        raise SetupError("KEYCLOAK_URL must be like http://keycloak:8080/keycloak")
    secret = _secret_file(env, "KEYCLOAK_CLIENT_SECRET")
    if keycloak_url and not secret:
        raise SetupError("KEYCLOAK_URL is set, so KEYCLOAK_CLIENT_SECRET_FILE must name a file with the secret")
    try:
        subnets = ipaddress.IPv4Network(env["AGENT_SUBNETS"]) if env.get("AGENT_SUBNETS") else None
    except ValueError as exc:
        raise SetupError(f"AGENT_SUBNETS must be like 10.222.0.0/16: {exc}") from None
    given = {
        name: env[variable]
        for name, variable in (("launcher_socket", "LAUNCHER_SOCKET"), ("ollama_url", "OLLAMA_URL"))
        if env.get(variable)
    }
    return ControlSettings(
        public_url=url, data_dir=Path(env.get("DATA_DIR", "/data")),
        db_path=Path(env.get("CONTROL_DB", "/control/control.db")), box=box,
        vault=Remembered(OpenBao(vault_url, vault_password)),
        keycloak_url=keycloak_url, client_secret=secret, agent_subnets=subnets, **given,
    )


AGENT_ID = re.compile(r"[a-z0-9]([a-z0-9-]{0,46}[a-z0-9])?")


def is_agent_id(text) -> bool:
    """Safe as the name of a folder, a container and a network."""
    return isinstance(text, str) and AGENT_ID.fullmatch(text) is not None
