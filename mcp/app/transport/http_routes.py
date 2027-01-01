"""REST routes used by the Luna Lumia Streamlit dashboard."""

import inspect

import asyncio
from collections.abc import Callable
from decimal import Decimal
from typing import Any

import anyio
import psycopg
from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel, ValidationError
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, Response

from app.transport.auth import APIAuthenticator
from app.transport.branding import ServerBranding
from app.core.errors import NotFoundError
from app.core.models import (
    GroupCreate,
    GroupMembersUpdate,
    GroupUpdate,
    HotkeyCreate,
    KeyGroupCreate,
    LightCreate,
    LedPaint,
    LightImageUpdate,
    LightState,
    LightUpdate,
    LocationUpdate,
    MusicAutomationUpdate,
    RoomImageUpdate,
    SceneCreate,
    ScheduleCreate,
    TransitionCreate,
    WeatherAutomationUpdate,
)
from app.services.application import LumiaService
from app.core.config import AppConfig


async def answer(handler, request):
    """A route's answer: a plain handler runs on the event loop as it is, a coroutine handler is awaited."""
    result = handler(request)
    return await result if inspect.isawaitable(result) else result


# A route handler: a plain function, or a coroutine function when it awaits something.
Handler = Callable[[Request], Any]
NO_CONTENT = 204


class LumiaHTTPRoutes:
    """Translate HTTP requests into service calls and results into JSON."""

    def __init__(
        self, server: FastMCP, service: LumiaService, branding: ServerBranding, api_token: str
    ) -> None:
        self.server = server
        self.service = service
        self.branding = branding
        self.authenticator = APIAuthenticator(api_token)
        self._register()

    @classmethod
    def json_value(cls, value: Any) -> Any:
        if isinstance(value, BaseModel):
            return cls.json_value(value.model_dump())
        if isinstance(value, BaseException):
            return str(value)
        if isinstance(value, dict):
            return {key: cls.json_value(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [cls.json_value(item) for item in value]
        if isinstance(value, Decimal):
            return float(value)
        if hasattr(value, "isoformat"):
            return value.isoformat()
        return value

    @classmethod
    def response(cls, value: Any, status: int = 200) -> Response:
        if isinstance(value, Response):
            return value
        if status == NO_CONTENT:
            return Response(status_code=NO_CONTENT)
        return JSONResponse(cls.json_value(value), status_code=status)

    # What a duplicate means, by the unique constraint the database names.
    TAKEN = {
        "scenes_name_key": "You already have a scheme with that name. Pick another name, or edit the one you have.",
        "light_groups_name_key": "A room or group already has that name. Pick another name.",
        "transitions_name_key": "You already have a transition with that name. Pick another name.",
        "key_groups_name_key": "You already have shortcut keys with that name. Pick another name.",
        "hotkeys_combo_key": "That key combination is already a hotkey. Pick another combination, or edit that hotkey.",
        "lights_ip_address_key": "A light at that address is already added.",
        "lights_part_idx": "That light is already added.",
        "lights_mac_address_idx": "That light is already added.",
    }

    @classmethod
    def taken(cls, error: Exception) -> str | None:
        """A plain sentence for a duplicate name or light, instead of the database's own message."""
        if not isinstance(error, psycopg.errors.UniqueViolation):
            return None
        constraint = getattr(getattr(error, "diag", None), "constraint_name", None) or ""
        return cls.TAKEN.get(constraint, "That name is already taken. Pick another one.")

    @classmethod
    def error(cls, error: Exception) -> Response:
        if (taken := cls.taken(error)) is not None:
            return cls.response({"error": taken}, 409)
        if isinstance(error, PermissionError):
            return cls.response({"error": str(error)}, 403)
        if isinstance(error, ValidationError):
            return cls.response({"error": "Invalid request", "details": error.errors()}, 422)
        if isinstance(error, (NotFoundError, FileNotFoundError)):
            return cls.response({"error": str(error) or "Not found"}, 404)
        if isinstance(error, (ValueError, TypeError)):
            return cls.response({"error": str(error)}, 400)
        return cls.response({"error": str(error)}, 500)

    @staticmethod
    async def payload(request: Request, model: type[BaseModel]) -> Any:
        return model.model_validate(await request.json())

    @staticmethod
    def path_id(request: Request, name: str = "item_id") -> int:
        return int(request.path_params[name])

    def route(self, method: str, path: str, handler: Handler, status: int = 200) -> None:
        """Register ``handler`` with uniform error translation."""

        async def endpoint(request: Request) -> Response:
            if path.startswith("/api/"):
                rejection = self.authenticator.rejection(request)
                if rejection is not None:
                    return rejection
            try:
                return self.response(await answer(handler, request), status)
            except Exception as error:
                return self.error(error)

        self.server.custom_route(path, methods=[method])(endpoint)

    ICON_HEADERS = {
        "Cache-Control": "public, max-age=86400",
        "X-Content-Type-Options": "nosniff",
    }

    def _register_icons(self) -> None:
        """Favicon and PNG icons for MCP connector clients that fetch them by URL."""
        branding = self.branding

        def favicon(request: Request):
            return FileResponse(
                branding.favicon_path(), media_type="image/x-icon", headers=self.ICON_HEADERS
            )

        def icon(request: Request):
            return FileResponse(
                branding.icon_path(request.path_params["name"]),
                media_type="image/png",
                headers=self.ICON_HEADERS,
            )

        def home(request: Request):
            return HTMLResponse(branding.home_page(), headers=self.ICON_HEADERS)

        self.route("GET", "/", home)
        self.route("GET", "/favicon.ico", favicon)
        self.route("GET", "/icons/{name}", icon)

    def _register(self) -> None:
        self.route("GET", "/health", self.health)
        self._register_icons()
        self.route("GET", "/api/dashboard", self.dashboard)
        self.route("POST", "/api/discovery", self.discover)
        self.route("POST", "/api/discovery/pc", self.discover_pc)
        self.route("POST", "/api/discovery/pc/moved", self.find_moved_pc_lights)
        self._register_lights()
        self._register_collections("room")
        self._register_collections("group")
        self._register_scenes()
        self._register_schedules()
        self._register_shortcuts()
        self.route("PUT", "/api/room-image", self.update_room_image)
        self._register_drawings()
        self.route("POST", "/api/control/{target_type}", self.control)
        self.route("PUT", "/api/automations/weather", self.set_weather_automation)
        self.route("PUT", "/api/automations/music", self.set_music_automation)

    def health(self, request: Request) -> dict:
        return {"status": "ok", "service": "luna-lumia"}

    def dashboard(self, request: Request) -> dict:
        return self.service.dashboard()

    async def discover(self, request: Request) -> list[dict]:
        body = await request.json()
        return await self.service.lights.discover(body.get("broadcast_space", AppConfig.GLOBAL_BROADCAST))

    async def discover_pc(self, request: Request) -> dict:
        body = await request.json()
        return await self.service.lights.discover_pc(str(body.get("host", "")))

    async def find_moved_pc_lights(self, request: Request) -> dict:
        body = await request.json()
        return await self.service.lights.find_moved_pc_lights(body.get("subnet") or None)

    async def set_weather_automation(self, request: Request) -> Any:
        return self.service.weather.set_automation(await self.payload(request, WeatherAutomationUpdate))

    async def set_music_automation(self, request: Request) -> Any:
        return self.service.music.set_automation(await self.payload(request, MusicAutomationUpdate))

    async def update_room_image(self, request: Request) -> Any:
        entry = await self.payload(request, RoomImageUpdate)
        return self.service.images.update_room_image(entry.room_key, entry.image_url)

    async def control(self, request: Request) -> list[dict]:
        body = await request.json()
        state = LightState.model_validate(body.get("state", body))
        return await self.service.control.control(
            request.path_params["target_type"], body.get("target_id"), state
        )

    def _register_lights(self) -> None:
        lights, images = self.service.lights, self.service.images

        async def add(request: Request):
            return lights.add(await self.payload(request, LightCreate))

        async def rename(request: Request):
            entry = await self.payload(request, LightUpdate)
            return lights.rename(self.path_id(request), entry.name)

        def delete(request: Request):
            lights.delete(self.path_id(request))

        async def background(request: Request):
            entry = await self.payload(request, LightImageUpdate)
            return images.apply_light_image(self.path_id(request), entry.image_url)

        self.route("POST", "/api/lights", add, 201)
        self.route("PUT", "/api/lights/{item_id}", rename)
        self.route("DELETE", "/api/lights/{item_id}", delete, NO_CONTENT)
        self.route("PUT", "/api/lights/{item_id}/background", background)

        async def store_image(request: Request):
            body = await request.json()
            return await anyio.to_thread.run_sync(
                images.store_image, "light", self.path_id(request), (body or {}).get("content_base64")
            )

        # The page's "Add image": a picture stored in Luna Visia, then shown on the light.
        self.route("POST", "/api/lights/{item_id}/background-image", store_image)

        async def refresh(request: Request):
            return await self.service.refresh_lights()

        self.route("POST", "/api/lights/refresh", refresh)

        control = self.service.control

        async def leds(request: Request):
            return await control.light_leds(self.path_id(request))

        async def paint_leds(request: Request):
            entry = await self.payload(request, LedPaint)
            return await control.paint_leds(self.path_id(request), entry.keys or {}, entry.color, entry.brightness)

        # The PC tab: a keyboard's keys, or an OpenRGB light's LEDs, each painted its own color.
        self.route("GET", "/api/lights/{item_id}/leds", leds)
        self.route("PUT", "/api/lights/{item_id}/leds", paint_leds)

        async def preview(request: Request):
            return self.service.scenes.preview(self.path_id(request), await self.payload(request, SceneCreate))

        self.route("POST", "/api/lights/{item_id}/preview", preview)

    def _register_collections(self, kind: str) -> None:
        collections, images = self.service.collections, self.service.images
        base = f"/api/{kind}s"

        async def create(request: Request):
            return collections.create(await self.payload(request, GroupCreate), kind)

        async def rename(request: Request):
            entry = await self.payload(request, GroupUpdate)
            return collections.rename(self.path_id(request), kind, entry.name)

        def delete(request: Request):
            collections.delete(self.path_id(request), kind)

        async def add_lights(request: Request):
            entry = await self.payload(request, GroupMembersUpdate)
            return collections.add_members(self.path_id(request), kind, entry.light_ids)

        def remove_light(request: Request):
            collections.remove_member(
                self.path_id(request), kind, self.path_id(request, "light_id")
            )

        async def background(request: Request):
            entry = await self.payload(request, LightImageUpdate)
            return images.apply_collection_image(self.path_id(request), entry.image_url)

        self.route("POST", base, create, 201)
        self.route("PUT", f"{base}/{{item_id}}", rename)
        self.route("DELETE", f"{base}/{{item_id}}", delete, NO_CONTENT)
        self.route("POST", f"{base}/{{item_id}}/lights", add_lights)
        self.route("DELETE", f"{base}/{{item_id}}/lights/{{light_id}}", remove_light, NO_CONTENT)
        self.route("PUT", f"{base}/{{item_id}}/background", background)

        async def store_image(request: Request):
            body = await request.json()
            return await anyio.to_thread.run_sync(
                images.store_image, kind, self.path_id(request), (body or {}).get("content_base64")
            )

        self.route("POST", f"{base}/{{item_id}}/background-image", store_image)

    def _register_drawings(self) -> None:
        """Pictures of lights, rooms, and groups drawn by Luna Sentia's image model, in the background."""
        images = self.service.images

        async def availability(request: Request):
            return await anyio.to_thread.run_sync(images.drawing_availability)

        def drawer(kind: str):
            async def draw(request: Request):
                body = await request.json()
                details = str((body or {}).get("details") or "")
                return await anyio.to_thread.run_sync(images.draw_image, kind, self.path_id(request), details)

            return draw

        def drawing(request: Request):
            return images.drawing(request.path_params["drawing_id"])

        self.route("GET", "/api/drawings", availability)
        for kind in ("light", "room", "group"):
            self.route("POST", f"/api/{kind}s/{{item_id}}/drawing", drawer(kind), 202)
        self.route("GET", "/api/drawings/{drawing_id}", drawing)

    def _register_scenes(self) -> None:
        scenes = self.service.scenes

        async def create(request: Request):
            return scenes.add(await self.payload(request, SceneCreate))

        def delete(request: Request):
            scenes.delete(self.path_id(request))

        async def apply(request: Request):
            body = await request.json()
            return await scenes.apply(
                body.get("target_type", "all"), body.get("target_id"), self.path_id(request)
            )

        self.route("POST", "/api/scenes", create, 201)
        self.route("DELETE", "/api/scenes/{item_id}", delete, NO_CONTENT)
        self.route("POST", "/api/scenes/{item_id}/apply", apply)

        async def stop(request: Request):
            body = await request.json()
            return scenes.stop(body.get("target_type", "all"), body.get("target_id"))

        self.route("POST", "/api/scenes/stop", stop)

        async def update(request: Request):
            return scenes.update(self.path_id(request), await self.payload(request, SceneCreate))

        self.route("PUT", "/api/scenes/{item_id}", update)

        async def wallpaper(request: Request):
            entry = await self.payload(request, LightImageUpdate)
            return await anyio.to_thread.run_sync(scenes.set_wallpaper, self.path_id(request), entry.image_url)

        async def store_wallpaper(request: Request):
            body = await request.json()
            return await anyio.to_thread.run_sync(
                scenes.store_wallpaper, self.path_id(request), (body or {}).get("content_base64")
            )

        # A scheme's wallpaper: link a picture URL (null unlinks it), or store a picture from the page in Luna Visia.
        self.route("PUT", "/api/scenes/{item_id}/wallpaper", wallpaper)
        self.route("POST", "/api/scenes/{item_id}/wallpaper-image", store_wallpaper)

        async def desktop_wallpaper(request: Request):
            body = await request.json() or {}
            return await anyio.to_thread.run_sync(
                scenes.set_desktop_wallpaper, body.get("image_url"), body.get("host")
            )

        async def store_desktop_wallpaper(request: Request):
            body = await request.json() or {}
            return await anyio.to_thread.run_sync(
                scenes.store_desktop_wallpaper, body.get("content_base64"), body.get("host")
            )

        # The PC's desktop wallpaper itself, without a scheme: a picture by its URL, or one from the page.
        self.route("PUT", "/api/desktop-wallpaper", desktop_wallpaper)
        self.route("POST", "/api/desktop-wallpaper-image", store_desktop_wallpaper)

        transitions = self.service.transitions

        async def create_transition(request: Request):
            return transitions.add(await self.payload(request, TransitionCreate))

        def delete_transition(request: Request):
            transitions.delete(self.path_id(request))

        self.route("POST", "/api/transitions", create_transition, 201)
        self.route("DELETE", "/api/transitions/{item_id}", delete_transition, NO_CONTENT)

        async def update_transition(request: Request):
            return transitions.update(self.path_id(request), await self.payload(request, TransitionCreate))

        self.route("PUT", "/api/transitions/{item_id}", update_transition)

    def _register_schedules(self) -> None:
        schedules = self.service.schedules

        async def create(request: Request):
            return schedules.add(await self.payload(request, ScheduleCreate))

        async def update(request: Request):
            return schedules.update(self.path_id(request), await self.payload(request, ScheduleCreate))

        def delete(request: Request):
            schedules.delete(self.path_id(request))

        async def save_location(request: Request):
            schedules.location.save(await self.payload(request, LocationUpdate))
            return schedules.location.today()

        self.route("PUT", "/api/location", save_location)
        self.route("POST", "/api/schedules", create, 201)
        self.route("DELETE", "/api/schedules/{item_id}", delete, NO_CONTENT)
        self.route("PUT", "/api/schedules/{item_id}", update)

    def _register_shortcuts(self) -> None:
        """Shortcut keys (named sets of keys) and hotkeys (key combinations on the PC that play schemes)."""

        def shortcuts():
            return self.service.shortcuts

        def status(request: Request):
            return shortcuts().status()

        async def add_group(request: Request):
            return shortcuts().add_group(await self.payload(request, KeyGroupCreate))

        async def update_group(request: Request):
            return shortcuts().update_group(self.path_id(request), await self.payload(request, KeyGroupCreate))

        def delete_group(request: Request):
            shortcuts().delete_group(self.path_id(request))

        async def add_hotkey(request: Request):
            return shortcuts().add_hotkey(await self.payload(request, HotkeyCreate))

        async def update_hotkey(request: Request):
            return shortcuts().update_hotkey(self.path_id(request), await self.payload(request, HotkeyCreate))

        def delete_hotkey(request: Request):
            shortcuts().delete_hotkey(self.path_id(request))

        async def press(request: Request):
            return await shortcuts().press_id(self.path_id(request))

        async def fans(request: Request):
            return {"pcs": await asyncio.to_thread(shortcuts().fans)}

        async def restart_bridges(request: Request):
            return {"pcs": await asyncio.to_thread(shortcuts().restart_bridges)}

        async def restart_openrgb(request: Request):
            return {"pcs": await asyncio.to_thread(shortcuts().restart_openrgb)}

        async def set_fans(request: Request):
            body = await request.json()
            if not isinstance(body, dict):
                raise ValueError("Send {\"mode\": \"silent\" | \"standard\" | \"turbo\" | \"full speed\"}")
            speeds = body.get("speeds")
            if speeds is not None and not (isinstance(speeds, dict) and all(isinstance(value, (int, float)) for value in speeds.values())):
                raise ValueError("speeds maps fan ids to percents")
            pcs = await asyncio.to_thread(shortcuts().set_fan_mode, str(body.get("mode") or ""), body.get("host"), speeds)
            return {"pcs": pcs}

        self.route("GET", "/api/fans", fans)
        self.route("POST", "/api/bridges/restart", restart_bridges)
        self.route("POST", "/api/openrgb/restart", restart_openrgb)
        self.route("PUT", "/api/fans", set_fans)
        self.route("GET", "/api/shortcuts", status)
        self.route("POST", "/api/key-groups", add_group, 201)
        self.route("PUT", "/api/key-groups/{item_id}", update_group)
        self.route("DELETE", "/api/key-groups/{item_id}", delete_group, NO_CONTENT)
        self.route("POST", "/api/hotkeys", add_hotkey, 201)
        self.route("PUT", "/api/hotkeys/{item_id}", update_hotkey)
        self.route("DELETE", "/api/hotkeys/{item_id}", delete_hotkey, NO_CONTENT)
        self.route("POST", "/api/hotkeys/{item_id}/press", press)
