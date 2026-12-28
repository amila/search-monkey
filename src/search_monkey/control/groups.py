"""How a group is written. Keycloak puts a slash before each, /HR or /Staff/Night shift. Nobody else should have to
know that, so here it is HR or Staff/Night shift, and only what goes to Keycloak or to an agent has the slash."""

import re


def from_keycloak(path: str) -> str:
    """Takes off one slash and no more: a group that was itself named /HR, in Keycloak, must not pass for HR."""
    return path.strip().removeprefix("/")


def to_keycloak(name: str) -> str:
    return f"/{name}"


def as_typed(name: str) -> str:
    """What someone meant who wrote /HR, HR/ or Staff//Night shift."""
    return re.sub(r"/{2,}", "/", name).strip("/ ")
