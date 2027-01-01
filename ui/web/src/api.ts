/** The backend routes the gateway forwards, and the hooks that keep the dashboard in step with them. */

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback } from "react";

import { useToast } from "./components/Toasts";
import { post, put, remove, request } from "./http";
import { messageOf } from "./lib";
import type { LightLeds } from "./pc";

export type Settings = {
  version: string;
  preset_colors: Record<string, string>;
  temperature_presets: string[];
  weekday_names: string[];
  min_color_temp: number;
  max_color_temp: number;
  default_color_temp: number;
  discovery_broadcast: string;
  name_max_chars: number;
  max_sequence_steps: number;
  picture_size: [number, number];
  picture_types: string[];
};

export type Light = {
  id: number;
  name: string;
  ip_address: string;
  mac_address?: string | null;
  protocol?: string;
  device?: string | null;
  /** Part of an OpenRGB device: a zone (header) number or name, and a range of its LEDs. */
  zone?: string | null;
  leds?: string | null;
  // Keys or LEDs last painted on a PC light, each its own color.
  keys?: Record<string, string> | null;
  is_on: boolean;
  brightness: number;
  color: string;
  color_temp?: number | null;
  reachable: boolean | null;
  last_seen?: string | null;
  effective_image_url?: string | null;
};

/** What a playing scheme is showing on a light right now. */
export type Frame = { brightness: number; color?: string; color_temp?: number };

export type Collection = {
  id: number;
  name: string;
  kind: "room" | "group";
  light_ids: number[];
  effective_image_url?: string | null;
};

export type Step = {
  color?: string | null;
  color_temp?: number | null;
  brightness: number;
  hold_ms?: number;
  transition_id?: number | null;
  /** Per-key schemes: keyboard keys (or groups such as "wasd") and their colors; color is every other key. */
  keys?: Record<string, string> | null;
  /** Motion while the step holds: blinking, breathing, a rainbow; see Effect. */
  effects?: Effect[] | null;
};

export type EffectType = "blink" | "strobe" | "breathe" | "glow" | "rainbow";

/** Keys (or the whole light, with no keys) blink, strobe, breathe, glow, or cycle hues once a period. */
export type Effect = {
  type: EffectType;
  keys?: string[] | null;
  color?: string | null;
  /** The other color of a blink, strobe, or breathe; none is black (off, or dim). */
  to?: string | null;
  period_ms?: number;
  /** Each listed key starts this much after the one before: a chase, or a wave. */
  stagger_ms?: number;
};

export type Scheme = {
  id: number;
  name: string;
  kind: "solid" | "sequence" | "keys";
  is_preset: boolean;
  brightness: number;
  color?: string | null;
  color_temp?: number | null;
  loops: boolean;
  steps: Step[];
  cycle_ms?: number;
  preview_colors?: string[];
  /** How many keys a per-key scheme colors across its steps. */
  keys_colored?: number;
  /** The kinds of effect its steps play. */
  effects?: EffectType[];
  weather_slots?: string[];
  music_moods?: string[];
  /** The wallpaper the scheme goes with, a Luna Visia picture. */
  wallpaper_url?: string | null;
};

export type Transition = { id: number; name: string; duration_ms: number; curve: string; is_preset: boolean };

export type Schedule = {
  id: number;
  name: string;
  kind: string;
  target_type: string;
  target_id?: number | null;
  action: string;
  scene_id?: number | null;
  time_mode?: "time" | "sunrise" | "sunset";
  run_time?: string | null;
  offset_minutes?: number;
  weekdays: number[];
  run_date?: string | null;
  last_run_date?: string | null;
  today_time?: string | null;
  enabled?: boolean;
};

export type Place = { name: string; latitude: number; longitude: number; sunrise?: string | null; sunset?: string | null };

/** Whether Lumia follows the weather or the music, and which lights it changes. */
export type Automation = { enabled: boolean; target_type: string; target_id?: number | null };

export type Dashboard = {
  lights: Light[];
  rooms: Collection[];
  groups: Collection[];
  scenes: Scheme[];
  schedules: Schedule[];
  transitions: Transition[];
  location?: Place | null;
  playing: Record<string, number>;
  live: Record<string, Frame>;
  /** The room-image catalog: the picture each kind of room borrows when it has none of its own. */
  room_images: { room_key: string; image_url: string }[];
  automations?: { weather: Automation; music: Automation };
};

export type Discovered = { ip_address: string; mac_address?: string | null; suggested_name: string; moved_from?: string };
export type PcDevice = { ip_address: string; device: string; led_count: number; protocol: string; port: number; suggested_name: string };
export type PcSource = { available: boolean; error: string | null };
export type MovedPcLights = { scanned: string[]; moved: { id: number; name: string; from: string; to: string }[]; blocked: string[]; unchanged: string[]; ambiguous: { name: string; hosts: string[] }[]; not_found: string[] };
export type PcDiscovery = { ip_address: string; devices: PcDevice[]; warnings: string[]; openrgb: PcSource; icue: PcSource };
export type LightState = Partial<Pick<Light, "brightness" | "color" | "color_temp">> & { on?: boolean };
export type Target = { type: string; id: number | null };

const KEY = ["dashboard"];

/** Whether Luna Sentia's image model can draw a picture now, and if not, why. */
export type DrawingAvailability = { available: boolean; reason: string };
/** A picture being drawn in the background: queued, reading, drawing, storing, done, or failed. */
export type Drawing = { id: string; subject: string; status: string; error: string; seconds: number };

export const useDrawingAvailability = (enabled: boolean) =>
  useQuery({ queryKey: ["drawing-availability"], queryFn: () => request<DrawingAvailability>("/api/drawings"), enabled, staleTime: 30_000 });

export function useDashboard() {
  // Lights also change from schedules and assistants, and a playing scheme changes them constantly.
  return useQuery({
    queryKey: KEY,
    queryFn: () => request<Dashboard>("/api/dashboard"),
    refetchInterval: (query) => (Object.keys(query.state.data?.live ?? {}).length ? 1_000 : 3_000),
  });
}

/** The PCs that took a desktop wallpaper, and why others did not. */
export type DesktopWallpaper = { image_url: string; set: string[]; failed: Record<string, string> };

export const lumia = {
  discover: (broadcast: string) => post<Discovered[]>("/api/discovery", { broadcast_space: broadcast }),
  discoverPc: (host: string) => post<PcDiscovery>("/api/discovery/pc", { host }),
  findMovedPcLights: () => post<MovedPcLights>("/api/discovery/pc/moved", {}),
  refreshLights: () => post("/api/lights/refresh"),
  create: (resource: string, payload: unknown) => post(`/api/${resource}`, payload),
  update: (resource: string, id: number, payload: unknown) => put(`/api/${resource}/${id}`, payload),
  delete: (resource: string, id: number) => remove(`/api/${resource}/${id}`),
  control: ({ type, id }: Target, state: LightState) => post(`/api/control/${type}`, { target_id: id, state }),
  applyScheme: (schemeId: number, { type, id }: Target) =>
    post<{ scene?: string; light_ids?: number[] }>(`/api/scenes/${schemeId}/apply`, { target_type: type, target_id: id }),
  stopSchemes: ({ type, id }: Target) => post("/api/scenes/stop", { target_type: type, target_id: id }),
  /** Link a wallpaper to a scheme by its URL, or unlink it with null. */
  setSchemeWallpaper: (schemeId: number, imageUrl: string | null) => put(`/api/scenes/${schemeId}/wallpaper`, { image_url: imageUrl }),
  /** Store a wallpaper from this device in Luna Visia and link it to the scheme. */
  storeSchemeWallpaper: (schemeId: number, dataUrl: string) =>
    post(`/api/scenes/${schemeId}/wallpaper-image`, { content_base64: dataUrl.slice(dataUrl.indexOf(",") + 1) }),
  /** Make a picture the PC's desktop wallpaper now (every PC's without a host), leaving the lights alone. */
  setDesktopWallpaper: (imageUrl: string, host?: string) => put<DesktopWallpaper>("/api/desktop-wallpaper", { image_url: imageUrl, host }),
  /** Store a picture from this device in Luna Visia and make it the PC's desktop wallpaper. */
  storeDesktopWallpaper: (dataUrl: string, host?: string) =>
    post<DesktopWallpaper>("/api/desktop-wallpaper-image", { content_base64: dataUrl.slice(dataUrl.indexOf(",") + 1), host }),
  setAutomation: (kind: "weather" | "music", setting: Automation) => put(`/api/automations/${kind}`, setting),
  saveLocation: (place: Pick<Place, "name" | "latitude" | "longitude">) => put("/api/location", place),
  /** Rename a light, then re-infer its background from the new name, unless it has a picture of its own. */
  renameLight: async (id: number, name: string, keepPicture = false) => {
    await put(`/api/lights/${id}`, { name });
    if (!keepPicture) await put(`/api/lights/${id}/background`, { image_url: null });
  },
  /** Drop a light's, room's, or group's own picture: it goes back to the one Lumia picks from its name. */
  restorePicture: (kind: "light" | "room" | "group", id: number) => put(`/api/${kind}s/${id}/background`, { image_url: null }),
  /** Store a picture in Luna Visia and show it on a light, room, or group. */
  storePicture: (kind: "light" | "room" | "group", id: number, dataUrl: string) =>
    post(`/api/${kind}s/${id}/background-image`, { content_base64: dataUrl.slice(dataUrl.indexOf(",") + 1) }),
  /** Have Luna Sentia's image model draw a light's, room's, or group's picture; it is stored and shown once drawn. */
  drawPicture: (kind: "light" | "room" | "group", id: number, details: string) => post<Drawing>(`/api/${kind}s/${id}/drawing`, { details }),
  drawing: (id: string) => request<Drawing>(`/api/drawings/${id}`),
  addLights: (kind: string, id: number, lightIds: number[]) => post(`/api/${kind}s/${id}/lights`, { light_ids: lightIds }),
  removeLight: (kind: string, id: number, lightId: number) => remove(`/api/${kind}s/${id}/lights/${lightId}`),
  /** Show a pattern on a PC light now: each named key or LED its own color, the rest the background. */
  /** Play an unsaved scheme on one PC light, effects and all; painting, stopping, or another scheme replaces it. */
  previewScheme: (lightId: number, scheme: unknown) => post(`/api/lights/${lightId}/preview`, scheme),
  paintLeds: (lightId: number, payload: { color: string; brightness: number; keys: Record<string, string> }) =>
    put(`/api/lights/${lightId}/leds`, payload),
  /** Restart the PC's iCUE bridge, for when iCUE stops answering it; it is back within half a minute. */
  restartBridges: () => post(`/api/bridges/restart`, {}),
  /** Restart OpenRGB on the PC (through its iCUE bridge), for when it stops answering; back within half a minute. */
  restartOpenRgb: () => post(`/api/openrgb/restart`, {}),
  /** Switch the PC's fans to a FanControl mode: silent, standard, turbo, or full speed. */
  setFans: (mode: FanMode, speeds?: Record<string, number>) => put(`/api/fans`, speeds ? { mode, speeds } : { mode }),
};

export type FanMode = "silent" | "standard" | "turbo" | "full speed";

/** A PC's fan mode, from FanControl through its iCUE bridge; "ready" are the modes with a configuration. */
export type FanPc = {
  host: string;
  port: number;
  mode: string | null;
  modes: FanMode[];
  ready: FanMode[];
  /** The motherboard's fans, as FanControl found them. */
  fans?: { id: string; name: string }[];
  /** Each mode's speed in percent per fan id. */
  presets?: Partial<Record<FanMode, Record<string, number>>>;
  /** The lowest speed any fan is given, so none stops. */
  floor?: number;
  running: boolean;
  fan_control?: boolean;
  error?: string | null;
};

export const useFans = () =>
  useQuery({ queryKey: ["fans"], queryFn: () => request<{ pcs: FanPc[] }>("/api/fans"), refetchInterval: 30_000, retry: 1 });

/** A PC light's keys (keyboards) or LEDs (case parts) with their places, for the PC tab. */
export const useLightLeds = (lightId: number) =>
  useQuery({ queryKey: ["leds", lightId], queryFn: () => request<LightLeds>(`/api/lights/${lightId}/leds`), retry: 1, staleTime: 5 * 60_000 });

/** Run a change, then refresh the dashboard; a refusal becomes a toast, and the result says which. */
export function useAct() {
  const client = useQueryClient();
  const toast = useToast();
  return useCallback(
    async (action: () => Promise<unknown>, fallback = "That did not work. Please try again.") => {
      try {
        await action();
        return true;
      } catch (failure) {
        toast(messageOf(failure, fallback));
        return false;
      } finally {
        void client.invalidateQueries({ queryKey: KEY });
      }
    },
    [client, toast],
  );
}

const asLightFields = ({ on, ...rest }: LightState): Partial<Light> => (on === undefined ? rest : { ...rest, is_on: on });

/** Change lights: shown on screen at once, undone if the backend or a bulb refuses. */
export function useControl() {
  const client = useQueryClient();
  const act = useAct();
  return useCallback(
    (target: Target, state: LightState, affected: (light: Light) => boolean, fallback?: string) => {
      const previous = client.getQueryData<Dashboard>(KEY);
      if (previous) {
        client.setQueryData<Dashboard>(KEY, {
          ...previous,
          lights: previous.lights.map((light) => (affected(light) ? { ...light, ...asLightFields(state) } : light)),
        });
      }
      return act(async () => {
        await client.cancelQueries({ queryKey: KEY });
        try {
          await lumia.control(target, state);
        } catch (failure) {
          if (previous) client.setQueryData(KEY, previous);
          throw failure;
        }
      }, fallback);
    },
    [act, client],
  );
}

/** Your own named set of keys ("Copy" = LeftCtrl, C), used like the built-in groups. */
export type KeyGroup = { id: number; name: string; keys: string[]; color?: string | null };

/** A key combination on the PC that opens an app there, plays a scheme, stops schemes, or turns lights off. */
export type Hotkey = {
  id: number;
  combo: string;
  action: "open" | "scene" | "stop" | "off";
  /** The app it opens, by the name the PC's bridge lists it under. */
  app?: string | null;
  app_label?: string | null;
  scene_id?: number | null;
  scene_name?: string | null;
  target_type: string;
  target_id?: number | null;
  enabled: boolean;
  last_pressed?: string | null;
  /** Why the PC could not take it: another program holds that combination. */
  problem?: string | null;
};

export type HotkeyPayload = Omit<Hotkey, "id" | "scene_name" | "app_label" | "last_pressed" | "problem">;

/** An app a hotkey can open on the PC. */
export type PcApp = { app: string; label: string };

/** Whether a PC's iCUE bridge is listening for the hotkeys. */
export type HotkeyBridge = { host: string; port: number; listening: boolean; error?: string | null };

export type Shortcuts = { key_groups: KeyGroup[]; hotkeys: Hotkey[]; bridges: HotkeyBridge[]; apps: PcApp[]; built_in_groups: Record<string, string[]> };

const SHORTCUTS = ["shortcuts"];

export const useShortcuts = () =>
  useQuery({ queryKey: SHORTCUTS, queryFn: () => request<Shortcuts>("/api/shortcuts"), refetchInterval: 15_000 });

export const shortcuts = {
  saveKeys: (group: Omit<KeyGroup, "id">, id?: number) => (id ? put(`/api/key-groups/${id}`, group) : post("/api/key-groups", group)),
  deleteKeys: (id: number) => remove(`/api/key-groups/${id}`),
  saveHotkey: (hotkey: HotkeyPayload, id?: number) => (id ? put(`/api/hotkeys/${id}`, hotkey) : post("/api/hotkeys", hotkey)),
  deleteHotkey: (id: number) => remove(`/api/hotkeys/${id}`),
  press: (id: number) => post(`/api/hotkeys/${id}/press`),
};

/** Like useAct, also refreshing the shortcuts (and each PC's key list, which shows your shortcut keys). */
export function useShortcutAct() {
  const client = useQueryClient();
  const act = useAct();
  return useCallback(
    async (action: () => Promise<unknown>, fallback?: string) => {
      const done = await act(action, fallback);
      await Promise.all([
        client.invalidateQueries({ queryKey: SHORTCUTS }),
        client.invalidateQueries({ queryKey: ["leds"] }),
      ]);
      return done;
    },
    [act, client],
  );
}
