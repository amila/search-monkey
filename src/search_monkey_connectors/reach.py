"""Which addresses a connector may connect to, and what it says if it may not."""

import ipaddress
import socket


class Refused(Exception):
    """Why something was not fetched, for people. gone: the site says that it is there no more."""

    def __init__(self, why: str, gone: bool = False):
        super().__init__(why)
        self.gone = gone


def public(ip: str) -> bool:
    found = ipaddress.ip_address(ip.partition("%")[0])
    if found.version == 6:
        # These hold an IPv4 address, which may be a private one.
        if inner := found.ipv4_mapped or found.sixtofour or (found.teredo and found.teredo[1]):
            return public(str(inner))
        if found in ipaddress.ip_network("64:ff9b::/96"):
            return public(str(ipaddress.IPv4Address(int(found) & 0xFFFFFFFF)))
    return found.is_global and not found.is_multicast


def near(ip: str) -> bool:
    """In a private network, such as that of an office. Not this machine itself, nor the address where clouds hand out keys."""
    found = ipaddress.ip_address(ip.partition("%")[0])
    return found.is_private and not (found.is_loopback or found.is_link_local or found.is_unspecified or found.is_multicast or found.is_reserved)


def look_up(host: str, port: int) -> list[str]:
    try:
        return list(dict.fromkeys(found[4][0] for found in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)))
    except (OSError, UnicodeError):
        raise Refused(f"There is no site called {host}") from None
