"""How this control plane is set up: the environment, and files for what is secret."""

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from cryptography.fernet import Fernet

from ..server.oidc import is_safe

ROLES = ("viewer", "operator", "admin")  # each may do what those before it may


class SetupError(ValueError):
    pass


@dataclass(frozen=True)
class ControlSettings:
    public_url: str  # what people open
    data_dir: Path  # a folder for each agent, which its container sees parts of
    db_path: Path | str
    box: Fernet = field(repr=False)  # encrypts what is secret in the database
    launcher_socket: str = "/run/launcher/launcher.sock"
    issuer: str = ""  # without one, nobody can sign in, and only tokens work
    client_id: str = "search-monkey"
    client_secret: str = field(default="", repr=False)
    user_claim: str = "preferred_username"
    roles_claim: str = "roles"
    groups_claim: str = "groups"
    role_names: dict[str, str] = field(
        default_factory=lambda: {f"monkey-{role}": role for role in ROLES}
    )
    ollama_url: str = "http://host.docker.internal:11434"
    token_audience: str = "search-monkey-api"  # what an access token must be for, to count here
    tools_client_id: str = ""  # with which AI tools sign people in; empty: they use API tokens

    @property
    def secure(self) -> bool:
        return self.public_url.startswith("https://")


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
    issuer = env.get("OIDC_ISSUER", "")
    if issuer and not is_safe(issuer):
        raise SetupError("OIDC_ISSUER must be an https address")
    secret = _secret_file(env, "OIDC_CLIENT_SECRET")
    if issuer and not secret:
        raise SetupError("OIDC_ISSUER is set, so OIDC_CLIENT_SECRET_FILE must name a file with the secret")
    given = {
        name: env[variable]
        for name, variable in (
            ("client_id", "OIDC_CLIENT_ID"), ("user_claim", "OIDC_USER_CLAIM"),
            ("roles_claim", "OIDC_ROLES_CLAIM"), ("groups_claim", "OIDC_GROUPS_CLAIM"),
            ("launcher_socket", "LAUNCHER_SOCKET"), ("ollama_url", "OLLAMA_URL"),
            ("token_audience", "OIDC_TOKEN_AUDIENCE"), ("tools_client_id", "OIDC_TOOLS_CLIENT_ID"),
        )
        if env.get(variable)
    }
    settings = ControlSettings(
        public_url=url, data_dir=Path(env.get("DATA_DIR", "/data")),
        db_path=Path(env.get("CONTROL_DB", "/control/control.db")), box=box,
        issuer=issuer, client_secret=secret, **given,
    )
    if settings.token_audience == settings.client_id:
        raise SetupError("OIDC_TOKEN_AUDIENCE must not be the client ID: what signs in a browser would count as an API token")
    return settings


AGENT_ID = re.compile(r"[a-z0-9]([a-z0-9-]{0,46}[a-z0-9])?")


def is_agent_id(text) -> bool:
    """Safe as the name of a folder, a container and a network."""
    return isinstance(text, str) and AGENT_ID.fullmatch(text) is not None
