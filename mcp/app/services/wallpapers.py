"""Desktop wallpapers: put a scheme's wallpaper on the desktop of each PC whose lights it plays on, or any
picture on a PC's desktop when asked.

A PC's lights (iCUE devices and OpenRGB ones) share its address, and its iCUE bridge sets the wallpaper there.
"""

import base64
import logging
import threading
import urllib.request
from collections.abc import Callable
from typing import Any

from app.integrations.icue import DEFAULT_PORT, ICueAdapter

LOG = logging.getLogger(__name__)
PC_PROTOCOLS = ("icue", "openrgb")
MAX_PICTURE_BYTES = 20 * 1024 * 1024


def fetch_picture(url: str, timeout: float = 15.0) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "LunaLumia"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        picture = response.read(MAX_PICTURE_BYTES + 1)
    if len(picture) > MAX_PICTURE_BYTES:
        raise ValueError("The wallpaper is larger than 20 MB")
    return picture


class DesktopWallpapers:
    """Send a scheme's wallpaper to the bridges of the PCs it plays on, in the background."""

    def __init__(self, icue: ICueAdapter, fetch: Callable[[str], bytes] = fetch_picture,
                 run: Callable[[Callable[[], None]], None] | None = None) -> None:
        self.icue, self.fetch = icue, fetch
        self.run = run or (lambda work: threading.Thread(target=work, daemon=True, name="lumia-wallpaper").start())
        self._cached: tuple[str, bytes] | None = None
        self._lock = threading.Lock()

    @staticmethod
    def bridges(targets: list[dict[str, Any]], every_light: list[dict[str, Any]]) -> list[tuple[str, int]]:
        """The (host, port) of each PC among ``targets``; the port is its iCUE lights' (6743 unless set)."""
        hosts = {str(light["ip_address"]) for light in targets if light.get("protocol") in PC_PROTOCOLS}
        ports = {str(light["ip_address"]): int(light.get("port") or DEFAULT_PORT)
                 for light in every_light if light.get("protocol") == "icue"}
        return sorted((host, ports.get(host, DEFAULT_PORT)) for host in hosts)

    def show(self, url: str | None, targets: list[dict[str, Any]], every_light: list[dict[str, Any]]) -> list[str]:
        """Start setting ``url`` as the wallpaper of the PCs among ``targets``; returns their hosts."""
        bridges = self.bridges(targets, every_light) if url else []
        if bridges:
            self.run(lambda: self._send(url, bridges))
        return [host for host, _ in bridges]

    def _picture(self, url: str) -> bytes:
        with self._lock:
            if self._cached and self._cached[0] == url:
                return self._cached[1]
        picture = self.fetch(url)
        with self._lock:
            self._cached = (url, picture)
        return picture

    def _send(self, url: str, bridges: list[tuple[str, int]]) -> None:
        try:
            self.put(url, bridges)
        except (OSError, ValueError) as error:
            LOG.warning("Could not fetch the wallpaper %s: %s", url, error)

    def put(self, url: str, bridges: list[tuple[str, int]]) -> dict[str, str | None]:
        """Set ``url`` as the wallpaper of each PC now: host -> None, or why that PC did not take it.

        Raises OSError or ValueError when the picture itself cannot be fetched.
        """
        encoded = base64.b64encode(self._picture(url)).decode()
        outcome: dict[str, str | None] = {}
        for host, port in bridges:
            try:
                self.icue.set_wallpaper(host, port, encoded)
                LOG.info("Set the desktop wallpaper on %s", host)
                outcome[host] = None
            except (LookupError, OSError) as error:
                LOG.warning("Could not set the desktop wallpaper on %s: %s", host, error)
                outcome[host] = str(error)
        return outcome
