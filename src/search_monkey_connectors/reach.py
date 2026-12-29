"""Which addresses a connector may connect to, and what it says if it may not."""

import ipaddress
import socket
import sys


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


class Guard:
    """Holds back every connection of this process that is not to a public address, whichever library makes it. In force until the
    process ends. allowed: addresses of the company's own servers, if an administrator said that the service is there."""

    def __init__(self, allowed: set[str] = frozenset()):
        self.allowed, self.held_back = set(allowed), 0
        sys.addaudithook(self._see)

    def _see(self, event: str, args: tuple) -> None:
        if event not in ("socket.connect", "socket.sendto", "socket.sendmsg"):
            return
        address = args[1]
        if address is None:  # of a socket that is connected already
            return
        ip = address[0] if isinstance(address, tuple) else ""
        try:
            good = ip in self.allowed or public(ip)
        except ValueError:
            good = False  # a name, or a socket of this machine
        if not good:
            self.held_back += 1
            raise PermissionError("not a public address")


def own(hosts: list[str], look_up=look_up) -> set[str]:
    """The addresses of the company's own servers, by name. Raises Refused."""
    return {ip for host in hosts for ip in look_up(host, 0) if near(ip)}
