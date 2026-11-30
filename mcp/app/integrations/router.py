"""Send each light's commands to the adapter for its protocol (WiZ, OpenRGB or iCUE)."""

from collections import Counter

from app.integrations import icue, openrgb
from app.integrations.icue import ICueAdapter, ICueAddress
from app.integrations.openrgb import OpenRGBAdapter, OpenRGBAddress


def lead_color(keys: dict[str, str], color: str | None) -> str | None:
    """The color a one-color light shows for a keyboard's keys: the first key's, so it flickers, fades, and
    chases in time with the keyboard; black keys count only if all are black."""
    return next((value.upper() for value in keys.values() if value.upper() != "#000000"), color)


def spread(keys: dict[str, str], names: list[str]) -> dict[str, str]:
    """Lay a keyboard's key colors along a light's own LEDs, in the keys' order, so a scheme's mix of colors
    and its chases show on a mouse, a banner, or a fan the way they do on the keyboard."""
    values = list(keys.values())
    return {name: values[index * len(values) // len(names)] for index, name in enumerate(names)}


class LightRouter:
    def __init__(self, wiz, openrgb_adapter: OpenRGBAdapter, icue_adapter: ICueAdapter | None = None) -> None:
        self.wiz, self.openrgb, self.icue = wiz, openrgb_adapter, icue_adapter or ICueAdapter()
        self.names: dict[str, list[str]] = {}  # each PC light's own key or LED names, in order, asked once

    async def _own(self, address: str, adapter) -> list[str] | None:
        """A PC light's own keys or LEDs by name, in order; None for bulbs, or a light that cannot say."""
        if adapter not in (self.icue, self.openrgb):
            return None
        if address not in self.names:
            try:
                found = await (self.icue.keys(address) if adapter is self.icue else self.openrgb.leds(address))
            except Exception:  # an older bridge, or a PC that is off
                return None
            self.names[address] = [key["key"] for key in found]
        return self.names[address]

    async def _has_any(self, address: str, adapter, keys: dict[str, str]) -> bool:
        """Whether the light has any of these keys or LEDs; a light that cannot say is given them all."""
        if adapter is self.openrgb:
            return any(openrgb.LED_NAME.fullmatch(name.strip()) for name in keys)
        if adapter is self.icue:
            own = await self._own(address, adapter)
            return True if own is None else bool(set(own) & set(icue.expand_keys(keys)))
        return False

    def _for(self, address: str):
        if OpenRGBAddress.is_openrgb(address):
            return self.openrgb
        return self.icue if ICueAddress.is_icue(address) else self.wiz

    async def apply(self, address: str, keys: dict[str, str] | None = None, **state) -> None:
        adapter = self._for(address)
        if keys and state.get("on") is not False and not await self._has_any(address, adapter, keys):
            # A scheme made for a keyboard still plays on the mouse and the case, spread along their LEDs,
            # and on bulbs, which follow its first key.
            own = await self._own(address, adapter)
            if own:
                keys = spread(keys, own)
            else:
                state["color"], keys = lead_color(keys, state.get("color")), None
        if keys is not None and adapter in (self.icue, self.openrgb):
            await adapter.apply(address, keys=keys, **state)
        else:
            await adapter.apply(address, **state)

    async def keys(self, address: str) -> list[dict]:
        """Every key or LED of a PC light, by name, with its position."""
        if OpenRGBAddress.is_openrgb(address):
            return await self.openrgb.leds(address)
        if not ICueAddress.is_icue(address):
            raise ValueError("Only PC lights (iCUE and OpenRGB devices) take colors per key or LED")
        return await self.icue.keys(address)

    async def status(self, address: str) -> dict:
        return await self._for(address).status(address)


def light_address(light: dict) -> str:
    """The address a light's adapter understands: its IP, or a URL for PC devices."""
    if light.get("protocol") == "openrgb":
        port = light.get("port") or openrgb.DEFAULT_PORT
        return str(OpenRGBAddress(light["ip_address"], light["device"], port, light.get("zone"), light.get("leds")))
    if light.get("protocol") == "icue":
        port = light.get("port") or icue.DEFAULT_PORT
        return str(ICueAddress(light["ip_address"], light["device"], port))
    return light["ip_address"]
