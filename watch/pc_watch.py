"""Health check for Lumia's "host" watchers (corsair, pc-rgb, fancontrol in docker-compose.yaml).

    python pc_watch.py port   healthy while something listens on WATCH's port
    python pc_watch.py fans   healthy while the iCUE bridge's fan helper answers and FanControl runs

WATCH (host:port, from .env) is only where the PC was last. A PC on DHCP can come back from a reboot on a new
address, so when nothing answers there the check scans WATCH's /24 for the port (for the bridge, a host that
accepts TOKEN) and remembers the PC it found in /tmp/pc_host for the next checks.
"""

import json
import os
import socket
import sys
import tempfile
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

# In the watcher's own container, whose temporary folder no one else writes to.
CACHE = Path(tempfile.gettempdir()) / "pc_host"


def listening(host: str, port: int, timeout: float) -> bool:
    try:
        socket.create_connection((host, port), timeout).close()
        return True
    except OSError:
        return False


def fan_state(host: str, port: int, timeout: float) -> dict:
    request = urllib.request.Request(
        f"http://{host}:{port}/fans", headers={"Authorization": "Bearer " + os.environ.get("TOKEN", "")}
    )
    return json.load(urllib.request.urlopen(request, timeout=timeout))


def is_the_pc(kind: str, host: str, port: int, timeout: float) -> bool:
    """Whether ``host`` is a PC this watcher looks after: its port is open and, for the bridge, our token works."""
    if not listening(host, port, timeout):
        return False
    if kind == "port":
        return True
    try:
        fan_state(host, port, max(timeout, 3))
        return True
    except urllib.error.HTTPError as error:
        # 401: another PC's bridge. Any other answer still comes from our bridge, which is reachable.
        return error.code != 401
    except (OSError, ValueError):
        return False


def find(kind: str, last: str, port: int) -> str | None:
    """The address the PC answers on now: the remembered one, WATCH's, or one found on WATCH's /24."""
    remembered = CACHE.read_text().strip() if CACHE.exists() else ""
    for host in dict.fromkeys(filter(None, (remembered, last))):
        if is_the_pc(kind, host, port, 2):
            return host
    prefix = last.rsplit(".", 1)[0]
    hosts = [f"{prefix}.{n}" for n in range(1, 255) if f"{prefix}.{n}" not in (remembered, last)]
    with ThreadPoolExecutor(64) as pool:
        open_hosts = [host for host, up in zip(hosts, pool.map(lambda h: listening(h, port, 0.7), hosts)) if up]
    return next((host for host in open_hosts if is_the_pc(kind, host, port, 2)), None)


def main() -> None:
    kind = sys.argv[1]
    last, port = os.environ["WATCH"].rsplit(":", 1)
    port = int(port)
    host = find(kind, last, port)
    if host is None:
        sys.exit(f"Nothing answers on port {port} at {last} or elsewhere on {last.rsplit('.', 1)[0]}.0/24")
    CACHE.write_text(host)
    if kind == "fans":
        state = fan_state(host, port, 8)
        if not state.get("running"):
            sys.exit(f"{host}: the fan helper is not running")
        if state.get("error"):
            sys.exit(f"{host}: {state['error']}")
        if not state.get("fan_control"):
            sys.exit(f"{host}: FanControl is not running")
    moved = "" if host == last else f" (moved from {last}: update WATCH in .env)"
    print(f"{host}:{port} answers{moved}")


if __name__ == "__main__":
    main()
