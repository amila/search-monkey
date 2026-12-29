"""Runs agents in containers. The only part that may talk to Docker, which is as good as root.

It is a process of its own that listens on a Unix socket, and does only what is below. The image,
the mounts and the limits are its own: whoever asks can choose none of them, but for memory and CPU
within bounds. Another platform, such as Kubernetes, is another class with Driver's methods.
"""

import ipaddress
import json
import os
import re
import secrets
import sys
import threading
from pathlib import Path, PurePosixPath
from typing import Protocol

import httpx
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from .settings import is_agent_id

AGENT_PORT = 8080
INTERNAL_PORT = 8100  # where agents reach the control plane
USER = "10001:10001"
LABEL, LAUNCH = "search-monkey.agent", "search-monkey.launch"
KEPT = "search-monkey-kept"  # a name for each version that agents use, as Docker may drop one without a name
PREFIX = "monkey-agent-"
# Those that collect documents from the internet. They are no agents: neither can reach the other.
CONNECTOR, RUN = "search-monkey.connector", "search-monkey.run"
CONNECTOR_PREFIX, CONNECTOR_NETWORK = "monkey-connector-", "monkey-connectors"
CONNECTOR_COMMAND = ["python", "-m", "search_monkey_connectors", "/collect"]
CONNECTOR_MEMORY_MB = 1024
# The one that turns what was collected into Markdown. It takes the place of the connector's, and has no network at all.
CONVERTER = "search-monkey.converter"
NEAR = "search-monkey.near"  # may reach private networks; only Kubernetes needs to know
CONVERTER_COMMAND = ["python", "-m", "search_monkey_connectors.convert", "/collect"]
CONVERTER_MEMORY_MB, CONVERTER_CPUS = 4096, 2  # its models alone take 2 GB
NO_CONVERTER = "This server cannot convert to Markdown yet. Whoever runs it can add that with ./monkey up --with-converter"
NO_CONNECTORS = "The part of Search Monkey that collects documents is not here. Whoever runs the server can add it with ./monkey up"
SHARE = "search-monkey.share"  # a label of the volumes that are shares, with the agent's id
MOUNT_ERRORS = {
    "permission denied": "it refuses this user and password, or this machine",
    "operation not permitted": "it refuses this machine, or this version of the protocol",
    "no such file": "there is no such path on it",
    "no route to host": "the host cannot be reached",
    "host is down": "the host does not answer to this protocol",
    "connection refused": "the host does not offer such shares",
    "timed out": "the host does not answer",
    "in progress": "the host does not answer",
    "no such host": "the name of the host is not known",
    "protocol not supported": "the host does not support this version of the protocol",
    "no such device": "this machine cannot mount such shares",
}
STOP_SECONDS = 15
MEMORY_MB, CPUS = (512, 16384), (0.25, 16.0)
LOG_LINES = 1000
FOLDERS = Path("/folders")  # where the launcher itself sees the folders that may be attached
MAX_FOLDERS = 500  # shown at once
Names = list[str]  # since list is also the name of a method below
Things = list[dict]


def container_name(agent_id: str) -> str:
    return PREFIX + agent_id


class LaunchError(RuntimeError):
    pass


def folder_in(root: Path, path: str) -> Path:
    """The folder that path leads to, links and all. Raises LaunchError if that is outside root."""
    try:
        found = (root / path).resolve(strict=True)
        good = found.is_dir()
    except (OSError, RuntimeError, ValueError, TypeError):
        raise LaunchError(f"There is no folder {path!r} on the server that can be attached") from None
    if not good or not found.is_relative_to(root.resolve()):
        raise LaunchError(f"{path!r} is not a folder inside the place for attached folders")
    return found


class NoAnswer(LaunchError):
    """From the host of a share. It is not the fault of the settings, so it may pass."""


# Says 1 if the host does not answer at all. Any other trouble is for the mount to find.
KNOCK = """
import errno, socket, sys
try:
    socket.create_connection((sys.argv[1], int(sys.argv[2])), timeout=5).close()
except OSError as exc:
    sys.exit(isinstance(exc, TimeoutError) or exc.errno == errno.EHOSTUNREACH)
"""

# A share's address ends up among the options of a mount, which commas separate.
HOST = re.compile(r"[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?")
SHARE_FIELDS = {"smb": {"host", "path", "user", "domain", "password"}, "nfs": {"host", "path", "version"}}


def check_share(share: dict) -> dict:
    """Raises ValueError unless it is an SMB or NFS share, and nothing but that."""
    kind = share.get("kind") if isinstance(share, dict) else None
    if kind not in SHARE_FIELDS or set(share) != SHARE_FIELDS[kind] | {"kind"}:
        raise ValueError("not a share")
    for name, value in share.items():
        if not isinstance(value, str) or len(value) > 1000 or not value.isprintable():
            raise ValueError(f"{name} must be text")
        if "," in value or "\\" in value:
            raise ValueError(f"{name} cannot have a comma or a backslash in it, since mounts do not allow that")
    if not HOST.fullmatch(share["host"]):
        raise ValueError("host must be a name or an IPv4 address")
    path = share["path"]
    parts = path.removeprefix("/").split("/") if kind == "nfs" else path.split("/")
    whole = kind == "nfs" and path == "/"
    if not whole and ((kind == "nfs") != path.startswith("/") or any(part in ("", ".", "..") for part in parts)):
        raise ValueError("path must be like /export/documents" if kind == "nfs" else "path must be like documents/reports")
    if kind == "nfs" and share["version"] not in ("3", "4"):
        raise ValueError("version must be 3 or 4")
    return share


def share_options(share: dict, utf8: bool = True) -> dict[str, str]:
    """For Docker's local volumes. All but the address and who signs in is decided here."""
    safe = "ro,nosuid,nodev,noexec"
    if share["kind"] == "nfs":
        version = "nfsvers=4" if share["version"] == "4" else "nfsvers=3,nolock"
        # soft: a server that is gone gives errors, and does not hang the agent for ever.
        return {"type": "nfs", "device": f":{share['path']}",
                "o": f"addr={share['host']},{version},soft,timeo=50,retrans=3,{safe}"}
    who = f"username={share['user']},password={share['password']}" if share["user"] else "guest"
    if share["domain"]:
        who += f",domain={share['domain']}"
    uid = USER.partition(":")[0]
    return {"type": "cifs", "device": f"//{share['host']}/{share['path']}",
            "o": f"addr={share['host']},{who},uid={uid},gid={uid},file_mode=0400,dir_mode=0500,"
                 f"soft,echo_interval=10,{'iocharset=utf8,' if utf8 else ''}{safe}"}


def _is_image(text) -> bool:
    return isinstance(text, str) and re.fullmatch(r"sha256:[0-9a-f]{64}", text) is not None


def _kept(image: str) -> str:
    return f"{KEPT}:{image.removeprefix('sha256:')[:32]}"


class Driver(Protocol):
    """All of these can be repeated without harm."""

    def list(self) -> list[dict]:
        """id, launch, running, exit_code, out_of_memory and attached, for every agent there is."""

    def attach(self) -> None:
        """Make every agent reachable for the control plane, such as after that was replaced."""

    def start(self, agent_id: str, launch: str, memory_mb: int, cpus: float,
              folders: dict[str, str], image: str, shares: dict[str, dict]) -> None:
        """folders: by datasource, the server folder that is attached for it. image: one of images.
        shares: by datasource, the SMB or NFS share that is mounted for it."""

    def try_share(self, share: dict) -> int:
        """How many files and folders are at its top. Raises LaunchError if an agent could not read it."""

    def can_attach(self) -> bool:
        """Whether agents can be given shares, and folders of this machine."""

    def images(self) -> dict:
        """current: the newest version of search-monkey; built: when each that is there was built, by id."""

    def forget_images(self, images: Names) -> None:
        """These are no longer needed to go back to."""

    def folders(self, path: str) -> Names:
        """The names of the folders in a folder that may be attached. Raises LaunchError for others."""

    def stop(self, agent_id: str) -> None: ...
    def kill(self, agent_id: str) -> None: ...
    def remove(self, agent_id: str) -> None: ...
    def logs(self, agent_id: str, lines: int) -> str: ...

    def collect(self, name: str, run: str, near: bool = False) -> None:
        """Start the container of a connector. It sees its own job and out, and the internet, but no agent.
        near: it collects from a server in a private network, that an administrator allowed."""

    def collectors(self) -> Things:
        """id, run, running, converts and out_of_memory, for each of these containers there is, also those that convert."""

    def can_convert(self) -> bool:
        """Whether the image that converts documents is here. It is large, so whoever runs the server chooses to have it."""

    def convert(self, name: str, run: str) -> None:
        """Start the container that converts what this connector collected. It sees its job, out and made, and nothing else."""

    def drop_collector(self, name: str) -> None: ...


class DockerDriver:
    """One container and one network for each agent, on this machine."""

    def __init__(self, image: str, volume: str, control: str, subnets: str = "10.222.0.0/16",
                 server_folders: str = "", connector_image: str = "", converter_image: str = ""):
        import docker

        self._errors = docker.errors
        self._types = docker.types
        self._docker = docker.from_env(version="auto", timeout=60)
        self._tag, self._volume, self._control = image, volume, control
        self._connector_image, self._converter_image = connector_image, converter_image
        self._subnets = ipaddress.ip_network(subnets)
        self._server_folders = server_folders  # the same place as FOLDERS, as Docker sees it
        self._utf8 = True  # until the kernel turns out not to have it
        self._network_lock = threading.Lock()  # so that two agents do not pick the same subnet
        # Of trials that were cut short. The volume of one can have a password in it.
        for container in self._docker.containers.list(all=True, filters={"label": f"{SHARE}="}):
            container.remove(force=True)
        for volume in self._docker.volumes.list(filters={"label": f"{SHARE}="}):
            volume.remove(force=True)

    def _container(self, agent_id: str):
        try:
            found = self._docker.containers.get(container_name(agent_id))
        except self._errors.NotFound:
            return None
        if found.labels.get(LABEL) != agent_id:
            raise LaunchError(f"{container_name(agent_id)} is not a container of ours")
        return found

    def _networks(self):
        return self._docker.networks.list(filters={"label": LABEL})

    def _control_networks(self) -> dict:
        try:
            return self._docker.containers.get(self._control).attrs["NetworkSettings"]["Networks"]
        except self._errors.NotFound:
            return {}

    def list(self) -> list[dict]:
        reachable = self._control_networks()
        agents = []
        for container in self._docker.containers.list(all=True, filters={"label": LABEL}, ignore_removed=True):
            state, name = container.attrs["State"], container.labels[LABEL]
            agents.append({
                "id": name,
                "launch": container.labels.get(LAUNCH, ""),
                "running": state["Status"] in ("running", "paused", "restarting"),
                "exit_code": state["ExitCode"],
                "out_of_memory": state["OOMKilled"],
                "attached": container_name(name) in reachable,
            })
        return agents

    def attach(self) -> None:
        reachable = self._control_networks()
        for network in self._networks():
            if network.name not in reachable:
                try:
                    network.connect(self._control, aliases=["control"])
                except self._errors.APIError as exc:
                    if "already exists" not in str(exc):
                        raise

    def _free_subnet(self) -> str:
        taken = [
            ipaddress.ip_network(entry["Subnet"])
            for network in self._docker.networks.list()
            for entry in (network.attrs.get("IPAM", {}).get("Config") or ())
            if entry.get("Subnet")
        ]
        for subnet in self._subnets.subnets(new_prefix=28):
            if not any(subnet.version == other.version and subnet.overlaps(other) for other in taken):
                return str(subnet)
        raise LaunchError(f"No free subnet is left in {self._subnets}")

    def _network(self, agent_id: str):
        name = container_name(agent_id)
        with self._network_lock:
            for network in self._networks():
                if network.name == name:
                    return network
            return self._docker.networks.create(
                name, driver="bridge", internal=True, labels={LABEL: agent_id},
                # Internal alone still lets a container reach services of the host, such as SSH.
                options={"com.docker.network.bridge.gateway_mode_ipv4": "isolated"},
                ipam=self._types.IPAMConfig(
                    pool_configs=[self._types.IPAMPool(subnet=self._free_subnet())]
                ),
            )

    def _folder(self, path: str) -> Path:
        if not self._server_folders:
            raise LaunchError("No place for attached folders is set. See SERVER_FOLDERS in docs/use/documents.md")
        return folder_in(FOLDERS, path)

    def folders(self, path: str) -> Names:
        try:
            with os.scandir(self._folder(path)) as found:
                names = sorted(e.name for e in found if e.is_dir(follow_symlinks=False) and e.name[0] != ".")
        except OSError as exc:
            raise LaunchError(f"{path!r} cannot be read: {exc.strerror}") from None
        return names[:MAX_FOLDERS]

    def images(self) -> dict:
        try:
            current = self._docker.images.get(self._tag)
        except self._errors.ImageNotFound:
            raise LaunchError(f"There is no image called {self._tag}") from None
        ours = self._docker.images.list(name=KEPT)
        return {"current": current.id, "built": {i.id: i.attrs.get("Created", "") for i in [current, *ours]}}

    def forget_images(self, images: Names) -> None:
        for image in images:
            try:
                self._docker.images.remove(_kept(image))  # only this name of it
            except self._errors.ImageNotFound:
                pass

    def _drop_volume(self, name: str) -> None:
        try:
            volume = self._docker.volumes.get(name)
        except self._errors.NotFound:
            return
        if SHARE not in (volume.attrs.get("Labels") or {}):
            raise LaunchError(f"{name} is not a volume of ours")
        volume.remove(force=True)

    def _share(self, name: str, agent_id: str, share: dict) -> None:
        """A volume that is the share. Docker mounts it when a container uses it."""
        self._drop_volume(name)
        self._docker.volumes.create(name, driver="local", driver_opts=share_options(share, self._utf8), labels={SHARE: agent_id})

    def _without_utf8(self, exc: Exception) -> bool:
        """Whether to try again, since this kernel turned out to have no names in UTF-8 for SMB. Then
        names come in Latin-1, which the ingestion understands."""
        if not self._utf8 or "needed shared library" not in str(exc):
            return False
        self._utf8 = False
        return True

    def _share_error(self, exc: Exception, shares) -> LaunchError:
        text = str(getattr(exc, "explanation", None) or exc)
        for share in shares:
            if share.get("password"):
                text = text.replace(share["password"], "***")
        why = next((why for sign, why in MOUNT_ERRORS.items() if sign in text.lower()), "")
        return LaunchError(f"The share cannot be mounted: {why or text[-300:]}")

    def _knock(self, share: dict) -> None:
        """A mount of a host that is gone would take minutes to say so. This looks from the machine's own
        network, as the mount does."""
        container = self._docker.containers.create(
            self.images()["current"], ["python", "-c", KNOCK, share["host"], "445" if share["kind"] == "smb" else "2049"],
            network_mode="host", user=USER, read_only=True, cap_drop=["ALL"], security_opt=["no-new-privileges:true"],
            mem_limit="128m", pids_limit=32, labels={SHARE: ""},
        )
        try:
            container.start()
            if container.wait(timeout=30)["StatusCode"] == 1:
                raise NoAnswer(f"The share cannot be mounted: {share['host']} does not answer")
        except OSError as exc:  # of the wait
            raise NoAnswer(f"The share cannot be mounted: {share['host']} could not be looked for") from exc
        finally:
            container.remove(force=True)

    def try_share(self, share: dict) -> int:
        self._knock(share)
        name = f"{PREFIX}try-{secrets.token_hex(6)}"
        self._share(name, "", share)
        container = None
        try:
            container = self._docker.containers.create(
                self.images()["current"], ["python", "-c", "import os; print(len(os.listdir('/share')))"], name=name,
                labels={SHARE: ""},
                mounts=[self._types.Mount("/share", name, type="volume", read_only=True, no_copy=True)],
                network_mode="none", user=USER, read_only=True, cap_drop=["ALL"],
                security_opt=["no-new-privileges:true"], mem_limit="128m", pids_limit=32,
            )
            container.start()
            failed = container.wait(timeout=30)["StatusCode"]
            said = container.logs(tail=1).decode(errors="replace").strip()
            if failed or not said.isdigit():
                raise LaunchError(f"The share is there, but monkeys cannot read it: {said[-300:]}")
            return int(said)
        except (self._errors.APIError, httpx.HTTPError, OSError) as exc:
            again = self._without_utf8(exc)
            if not again:
                raise self._share_error(exc, [share]) from None
        finally:
            if container:
                container.remove(force=True)
            self._drop_volume(name)
        return self.try_share(share)

    def start(self, agent_id: str, launch: str, memory_mb: int, cpus: float,
              folders: dict[str, str], image: str, shares: dict[str, dict]) -> None:
        if image not in self.images()["built"]:
            raise LaunchError("That version of Search Monkey is not on this machine")
        self._docker.images.get(image).tag(*_kept(image).split(":"))
        # Looked at anew at each start, since a link can be changed to lead elsewhere.
        attached = {
            source: str(PurePosixPath(self._server_folders) / self._folder(path).relative_to(FOLDERS.resolve()))
            for source, path in folders.items()
        }
        if old := self._container(agent_id):
            old.remove(force=True)
        for share in shares.values():
            self._knock(share)
        self._drop_shares(agent_id)
        volumes = {source: f"{container_name(agent_id)}-{source}" for source in shares}
        for source, share in shares.items():
            self._share(volumes[source], agent_id, share)
        network = self._network(agent_id)
        self.attach()

        def mount(part: str, read_only: bool):
            return self._types.Mount(
                f"/agent/{part}", self._volume, type="volume", read_only=read_only,
                no_copy=True, subpath=f"agents/{agent_id}/{part}",
            )

        made = self._docker.containers.create(
            image,
            ["search-monkey", "serve", "/agent/config"],
            name=container_name(agent_id),
            labels={LABEL: agent_id, LAUNCH: launch},
            network=network.name,
            environment={
                "MONKEY_CONTROL_URL": f"http://control:{INTERNAL_PORT}",
                "MONKEY_STATE_DIR": "/agent/state",
                "HOME": "/tmp",
            },
            mounts=[
                mount("config", True), mount("documents", True), mount("state", False),
                *(self._types.Mount(f"/agent/documents/{source}", path, type="bind", read_only=True)
                  for source, path in attached.items()),
                *(self._types.Mount(f"/agent/documents/{source}", name, type="volume", read_only=True, no_copy=True)
                  for source, name in volumes.items()),
            ],
            user=USER,
            read_only=True,
            tmpfs={"/tmp": "size=256m,noexec,nosuid,nodev,mode=1777"},
            cap_drop=["ALL"],
            security_opt=["no-new-privileges:true"],
            mem_limit=f"{memory_mb}m",
            memswap_limit=f"{memory_mb}m",
            nano_cpus=int(cpus * 1e9),
            pids_limit=256,
            init=True,
            restart_policy={"Name": "no"},  # only the control plane starts agents
            log_config=self._types.LogConfig(type="json-file", config={"max-size": "5m", "max-file": "3"}),
        )
        try:
            made.start()
        except self._errors.APIError as exc:
            if self._without_utf8(exc):
                return self.start(agent_id, launch, memory_mb, cpus, folders, image, shares)
            if any(sign in str(exc) for sign in ("mount local volume", "mounting volume")):
                raise self._share_error(exc, shares.values()) from None
            raise

    def _drop_shares(self, agent_id: str) -> None:
        for volume in self._docker.volumes.list(filters={"label": f"{SHARE}={agent_id}"}):
            volume.remove(force=True)

    def stop(self, agent_id: str) -> None:
        if container := self._container(agent_id):
            container.stop(timeout=STOP_SECONDS)

    def kill(self, agent_id: str) -> None:
        if container := self._container(agent_id):
            try:
                container.kill()
            except self._errors.APIError as exc:
                if exc.status_code != 409:  # it is not running
                    raise

    def remove(self, agent_id: str) -> None:
        if container := self._container(agent_id):
            container.remove(force=True)
        self._drop_shares(agent_id)
        for network in self._networks():
            if network.name == container_name(agent_id):
                for name in list(network.attrs.get("Containers") or ()) + [self._control]:
                    try:
                        network.disconnect(name, force=True)
                    except self._errors.APIError:
                        pass  # it was not connected
                network.remove()

    def logs(self, agent_id: str, lines: int) -> str:
        container = self._container(agent_id)
        return container.logs(tail=lines, timestamps=True).decode(errors="replace") if container else ""

    # --- connectors

    def _outside(self) -> str:
        """A network with the internet. Containers in it cannot reach each other, and the control plane is not in it."""
        with self._network_lock:
            for network in self._docker.networks.list(filters={"label": CONNECTOR}):
                if network.name == CONNECTOR_NETWORK:
                    return network.name
            return self._docker.networks.create(
                CONNECTOR_NETWORK, driver="bridge", labels={CONNECTOR: ""},
                options={"com.docker.network.bridge.enable_icc": "false"},
                ipam=self._types.IPAMConfig(pool_configs=[self._types.IPAMPool(subnet=self._free_subnet())]),
            ).name

    def _collector(self, name: str):
        try:
            found = self._docker.containers.get(CONNECTOR_PREFIX + name)
        except self._errors.NotFound:
            return None
        if found.labels.get(CONNECTOR) != name:
            raise LaunchError(f"{CONNECTOR_PREFIX}{name} is not a container of ours")
        return found

    def _run_for(self, name: str, image: str, command: Names, labels: dict, network: dict, parts: dict[str, bool],
                 tmp_mb: int, memory_mb: int, cpus: int, pids: int) -> None:
        """parts: the folders of the connector that it sees, and whether it may only read them."""
        mounts = [self._types.Mount(f"/collect/{part}", self._volume, type="volume", read_only=read_only, no_copy=True,
                                    subpath=f"connectors/{name}/{part}") for part, read_only in parts.items()]
        self._docker.containers.create(
            image, command, name=CONNECTOR_PREFIX + name, labels={CONNECTOR: name} | labels,
            **network, environment={"HOME": "/tmp"}, mounts=mounts,
            user=USER, read_only=True, tmpfs={"/tmp": f"size={tmp_mb}m,noexec,nosuid,nodev,mode=1777"}, cap_drop=["ALL"],
            security_opt=["no-new-privileges:true"], mem_limit=f"{memory_mb}m",
            memswap_limit=f"{memory_mb}m", nano_cpus=cpus * 10**9, pids_limit=pids, init=True,
            restart_policy={"Name": "no"},
            log_config=self._types.LogConfig(type="json-file", config={"max-size": "1m", "max-file": "1"}),
        ).start()

    def _image_id(self, name: str) -> str | None:
        try:
            return self._docker.images.get(name).id if name else None
        except (self._errors.ImageNotFound, self._errors.NullResource):
            return None

    def collect(self, name: str, run: str, near: bool = False) -> None:
        self.drop_collector(name)
        if not (image := self._image_id(self._connector_image)):
            raise LaunchError(NO_CONNECTORS)
        self._run_for(name, image, CONNECTOR_COMMAND, {RUN: run}, {"network": self._outside()}, {"job": True, "out": False},
                      64, CONNECTOR_MEMORY_MB, 1, 64)

    def can_attach(self) -> bool:
        return True

    def can_convert(self) -> bool:
        return self._image_id(self._converter_image) is not None

    def convert(self, name: str, run: str) -> None:
        self.drop_collector(name)
        if not (image := self._image_id(self._converter_image)):
            raise LaunchError(NO_CONVERTER)
        self._run_for(name, image, CONVERTER_COMMAND, {RUN: run, CONVERTER: ""}, {"network_mode": "none"},
                      {"job": True, "out": True, "made": False}, 512, CONVERTER_MEMORY_MB,
                      min(CONVERTER_CPUS, self._docker.info().get("NCPU") or 1), 256)

    def collectors(self) -> Things:
        return [{
            "id": one.labels[CONNECTOR], "run": one.labels.get(RUN, ""), "converts": CONVERTER in one.labels,
            "running": one.attrs["State"]["Status"] in ("running", "paused", "restarting"),
            "out_of_memory": one.attrs["State"]["OOMKilled"],
        } for one in self._docker.containers.list(all=True, filters={"label": CONNECTOR}, ignore_removed=True)]

    def drop_collector(self, name: str) -> None:
        if container := self._collector(name):
            container.remove(force=True)


# --- the service


def create_app(driver: Driver) -> Starlette:
    async def do(function, *args) -> JSONResponse:
        try:
            result = await run_in_threadpool(function, *args)
        except Exception as exc:
            print(f"{type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
            return JSONResponse({"error": str(exc)[:500], "passing": isinstance(exc, NoAnswer)}, 502)
        return JSONResponse({"result": result})

    def agent_id(request: Request) -> str:
        found = request.path_params["id"]
        if not is_agent_id(found):
            raise ValueError("not an agent id")
        return found

    async def every(request: Request) -> JSONResponse:
        return await do(driver.list)

    async def attach(request: Request) -> JSONResponse:
        return await do(driver.attach)

    async def act(request: Request) -> JSONResponse:
        action = request.path_params["action"]
        try:
            name = agent_id(request)
            if action != "start":
                return await do({"stop": driver.stop, "kill": driver.kill, "remove": driver.remove}[action], name)
            data = json.loads(await request.body())
            launch, memory, cpus = data["launch"], data["memory_mb"], data["cpus"]
            folders, image, shares = data["folders"], data["image"], data["shares"]
            if not isinstance(shares, dict) or not all(is_agent_id(source) for source in shares):
                raise ValueError("shares must give a share for each datasource")
            for share in shares.values():
                check_share(share)
            if not re.fullmatch(r"[0-9a-f]{16}", launch):
                raise ValueError("not a launch")
            if not _is_image(image):
                raise ValueError("not an image")
            if type(memory) is not int or not MEMORY_MB[0] <= memory <= MEMORY_MB[1]:
                raise ValueError("memory_mb is out of bounds")
            if type(cpus) not in (int, float) or not CPUS[0] <= cpus <= CPUS[1]:
                raise ValueError("cpus is out of bounds")
            if not isinstance(folders, dict) or not all(
                is_agent_id(source) and isinstance(path, str) for source, path in folders.items()
            ):
                raise ValueError("folders must give a path for each datasource")
        except (KeyError, TypeError, ValueError) as exc:
            return JSONResponse({"error": f"Not understood: {exc}"}, 400)
        return await do(driver.start, name, launch, memory, cpus, folders, image, shares)

    async def collectors(request: Request) -> JSONResponse:
        return await do(driver.collectors)

    async def can_attach(request: Request) -> JSONResponse:
        return await do(driver.can_attach)

    async def can_convert(request: Request) -> JSONResponse:
        return await do(driver.can_convert)

    async def collector(request: Request) -> JSONResponse:
        try:
            name = agent_id(request)
            if request.path_params["action"] == "drop":
                return await do(driver.drop_collector, name)
            given = await request.json()
            run, near = given["run"], given.get("near", False)
            work = {"collect": driver.collect, "convert": driver.convert}.get(request.path_params["action"])
            if work is None or not re.fullmatch(r"[0-9a-f]{16}", run) or type(near) is not bool:
                raise ValueError("not a run")
        except (KeyError, TypeError, ValueError) as exc:
            return JSONResponse({"error": f"Not understood: {exc}"}, 400)
        return await do(work, name, run, *([near] if work == driver.collect else []))

    async def try_share(request: Request) -> JSONResponse:
        try:
            share = check_share(await request.json())
        except ValueError as exc:
            return JSONResponse({"error": f"Not understood: {exc}"}, 400)
        return await do(driver.try_share, share)

    async def images(request: Request) -> JSONResponse:
        return await do(driver.images)

    async def forget(request: Request) -> JSONResponse:
        try:
            found = (await request.json())["images"]
            if not isinstance(found, list) or not all(map(_is_image, found)):
                raise ValueError
        except (ValueError, KeyError, TypeError):
            return JSONResponse({"error": "Not a request of the control plane"}, 400)
        return await do(driver.forget_images, found)

    async def folders(request: Request) -> JSONResponse:
        return await do(driver.folders, request.query_params.get("path", ""))

    async def logs(request: Request) -> JSONResponse:
        try:
            lines = min(max(int(request.query_params.get("lines", "200")), 1), LOG_LINES)
            return await do(driver.logs, agent_id(request), lines)
        except ValueError as exc:
            return JSONResponse({"error": f"Not understood: {exc}"}, 400)

    return Starlette(routes=[
        Route("/agents", every),
        Route("/attach", attach, methods=["POST"]),
        Route("/folders", folders),
        Route("/shares/try", try_share, methods=["POST"]),
        Route("/images", images),
        Route("/images/forget", forget, methods=["POST"]),
        Route("/agents/{id}/logs", logs),
        Route("/agents/{id}/{action}", act, methods=["POST"]),
        Route("/connectors", collectors),
        Route("/attaches", can_attach),
        Route("/converter", can_convert),
        Route("/connectors/{id}/{action}", collector, methods=["POST"]),
    ])


class LauncherClient:
    """The Driver, as the control plane sees it: over the socket."""

    def __init__(self, socket_path: str):
        self._http = httpx.Client(
            transport=httpx.HTTPTransport(uds=socket_path), base_url="http://launcher", timeout=90,
            trust_env=False,
        )

    def _call(self, method: str, path: str, **options):
        try:
            response = self._http.request(method, path, **options)
            data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise LaunchError(f"The launcher does not answer: {exc}") from exc
        if response.status_code != 200:
            kind = NoAnswer if data.get("passing") else LaunchError
            raise kind(data.get("error", f"status {response.status_code}"))
        return data["result"]

    def list(self) -> list[dict]:
        return self._call("GET", "/agents")

    def attach(self) -> None:
        self._call("POST", "/attach")

    def start(self, agent_id: str, launch: str, memory_mb: int, cpus: float,
              folders: dict[str, str], image: str, shares: dict[str, dict]) -> None:
        self._call("POST", f"/agents/{agent_id}/start", json={
            "launch": launch, "memory_mb": memory_mb, "cpus": cpus, "folders": folders, "image": image,
            "shares": shares})

    def try_share(self, share: dict) -> int:
        return self._call("POST", "/shares/try", json=share)

    def images(self) -> dict:
        return self._call("GET", "/images")

    def forget_images(self, images: Names) -> None:
        self._call("POST", "/images/forget", json={"images": images})

    def folders(self, path: str) -> Names:
        return self._call("GET", "/folders", params={"path": path})

    def stop(self, agent_id: str) -> None:
        self._call("POST", f"/agents/{agent_id}/stop")

    def kill(self, agent_id: str) -> None:
        self._call("POST", f"/agents/{agent_id}/kill")

    def remove(self, agent_id: str) -> None:
        self._call("POST", f"/agents/{agent_id}/remove")

    def logs(self, agent_id: str, lines: int) -> str:
        return self._call("GET", f"/agents/{agent_id}/logs", params={"lines": lines})

    def collect(self, name: str, run: str, near: bool = False) -> None:
        self._call("POST", f"/connectors/{name}/collect", json={"run": run, "near": near})

    def collectors(self) -> Things:
        return self._call("GET", "/connectors")

    def can_attach(self) -> bool:
        return self._call("GET", "/attaches")

    def can_convert(self) -> bool:
        return self._call("GET", "/converter")

    def convert(self, name: str, run: str) -> None:
        self._call("POST", f"/connectors/{name}/convert", json={"run": run})

    def drop_collector(self, name: str) -> None:
        self._call("POST", f"/connectors/{name}/drop")


def main() -> None:
    import uvicorn

    path = os.environ.get("LAUNCHER_SOCKET", "/run/launcher/launcher.sock")
    driver = DockerDriver(
        os.environ["AGENT_IMAGE"], os.environ["DATA_VOLUME"], os.environ["CONTROL_CONTAINER"],
        os.environ.get("AGENT_SUBNETS") or "10.222.0.0/16",
        os.environ.get("SERVER_FOLDERS", "").rstrip("/"), os.environ.get("CONNECTOR_IMAGE", ""),
        os.environ.get("CONVERTER_IMAGE", ""),
    )
    uvicorn.run(create_app(driver), uds=path, log_level="warning", access_log=False)


if __name__ == "__main__":
    main()
