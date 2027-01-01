import { describe, expect, it } from "vitest";

import { isKeyboard, keyLabel, keyRects, keyUnit, paint, paintPayload, patternFromScheme, pcSilent, rainbow, schemeFromPattern, shown, viewBox, wallpaperChoices, wallpaperHosts, wallpaperResult, type Pattern } from "./pc";
import type { Light, Scheme } from "./api";

const blank: Pattern = { background: "#000000", brightness: 80, keys: {} };
const keys = [{ key: "Escape", x: 41.5, y: 37.9 }, { key: "W", x: 66.3, y: 58.6 }, { key: "Space", x: 104.6, y: 88.1 }];
const strip = Array.from({ length: 8 }, (_, n) => ({ key: `LED ${n + 1}`, x: n + 1, y: 0 }));

describe("PC tab", () => {
  it("labels keys as they are printed", () => {
    expect([keyLabel("Escape"), keyLabel("Keypad7"), keyLabel("UpArrow"), keyLabel("W"), keyLabel("LED 12")]).toEqual(["Esc", "7", "↑", "W", "12"]);
  });

  it("calls a PC silent only when nothing on it answered", () => {
    const down = (error: string) => ({ available: false, error });
    const up = { available: true, error: null };
    const refused = down("[Errno 111] Connection refused");
    const unreachable = down("iCUE bridge on 192.168.1.12 is unreachable: <urlopen error>");
    expect(pcSilent({ icue: unreachable, openrgb: refused })).toBe(true);
    expect(pcSilent({ icue: unreachable, openrgb: up })).toBe(false);
    expect(pcSilent({ icue: down("iCUE bridge on 192.168.1.12: iCUE is not answering"), openrgb: refused })).toBe(false);
    expect(pcSilent(undefined)).toBe(false);
  });

  it("tells a keyboard from a strip and frames them", () => {
    expect(isKeyboard(strip)).toBe(false);
    expect(isKeyboard(Array.from({ length: 30 }, (_, n) => ({ key: `K${n}`, x: n * 10, y: (n % 3) * 10 })))).toBe(true);
    expect(viewBox(strip, false)).toBe("0 -1 9 2");
  });

  it("paints keys, and painting the background takes them out", () => {
    const red = paint(blank, ["W", "Space"], "#ff0000");
    expect(red.keys).toEqual({ W: "#FF0000", Space: "#FF0000" });
    expect(shown(red, "Escape")).toBe("#000000");
    expect(paint(red, ["W"], "#000000").keys).toEqual({ Space: "#FF0000" });
    expect(paintPayload(red)).toEqual({ color: "#000000", brightness: 80, keys: { W: "#FF0000", Space: "#FF0000" } });
  });

  it("saves a pattern as a still per-key scheme and opens it again", () => {
    const saved = schemeFromPattern("Gaming", paint(blank, ["W"], "#ff0000"));
    expect(saved).toMatchObject({ name: "Gaming", kind: "keys", steps: [{ color: "#000000", brightness: 80, keys: { W: "#FF0000" } }] });
    expect(patternFromScheme({ ...saved, id: 1, is_preset: false, brightness: 0 } as unknown as Scheme)).toEqual(paint(blank, ["W"], "#ff0000"));
    expect(patternFromScheme({ id: 2, kind: "solid", steps: [] } as unknown as Scheme)).toBeNull();
  });

  it("spreads a rainbow along the keys from red", () => {
    const colors = rainbow(blank, keys).keys;
    expect(colors.Escape).toBe("#FF0000");
    expect(new Set(Object.values(colors)).size).toBe(3);
  });
});

describe("keyboard layout", () => {
  // Letters 10 apart; Space between two unnamed LEDs 20 from it; a logo's two LEDs almost on top of each other.
  const row = ["Q", "W", "E"].map((key, n) => ({ key, x: n * 10, y: 0 }));
  const bottom = [
    { key: "Keyboard 1", x: -20, y: 20 },
    { key: "Space", x: 0, y: 20 },
    { key: "Keyboard 2", x: 20, y: 20 },
    { key: "LeftShift", x: -16.5, y: 10 },
    { key: "Z", x: 0, y: 10 },
  ];
  const logo = [
    { key: "Keyboard 7", x: 50, y: -10 },
    { key: "Keyboard 8", x: 52, y: -10 },
  ];
  const rects = keyRects([...row, ...bottom, ...logo]);
  const at = (key: string) => rects.find((rect) => rect.key === key)!;

  it("measures a key unit from the letter keys", () => {
    expect(keyUnit(row)).toBe(10);
  });

  it("leaves out unnamed LEDs drawn on top of each other, with no label on the others", () => {
    expect(rects.map((rect) => rect.key)).not.toContain("Keyboard 7");
    expect(rects.map((rect) => rect.key)).not.toContain("Keyboard 8");
    expect(keyLabel("Keyboard 1")).toBe("");
  });

  it("draws wide keys wide, giving way to their neighbors before a letter key shrinks", () => {
    expect(at("Q").w).toBeCloseTo(9);
    expect(at("Keyboard 1").w).toBeCloseTo(9);
    expect(at("Space").w).toBeGreaterThan(20);
    expect(at("Space").x + at("Space").w / 2).toBeLessThanOrEqual(at("Keyboard 2").x - at("Keyboard 2").w / 2);
    expect(at("LeftShift").w).toBeGreaterThan(at("Z").w);
    expect(at("LeftShift").x + at("LeftShift").w / 2).toBeLessThanOrEqual(at("Z").x - at("Z").w / 2);
  });
});

describe("Paint chips", () => {
  it("are selected when all their keys are painted, and clear when clicked again with the same color", async () => {
    const { covers, toggleKeys } = await import("./pc");
    const start = { background: "#000000", brightness: 100, keys: { W: "#FF0000" } };
    expect(covers(start, ["W", "A"])).toBe(false);
    const painted = toggleKeys(start, ["W", "A"], "#ff0000");
    expect(covers(painted, ["W", "A"])).toBe(true);
    expect(toggleKeys(painted, ["W", "A"], "#FF0000").keys).toEqual({});
    expect(toggleKeys(painted, ["W", "A"], "#00FF00").keys).toEqual({ W: "#00FF00", A: "#00FF00" });
  });
});

describe("desktop wallpaper", () => {
  it("offers each PC once, and no bulbs", () => {
    const light = (protocol: string, ip_address: string) => ({ protocol, ip_address }) as Light;
    expect(wallpaperHosts([light("openrgb", "192.168.1.20"), light("icue", "192.168.1.11"), light("openrgb", "192.168.1.11"), light("wiz", "192.168.1.50")]))
      .toEqual(["192.168.1.11", "192.168.1.20"]);
  });

  it("offers each scheme's wallpaper once", () => {
    const schemes = [{ name: "A", wallpaper_url: "u1" }, { name: "B", wallpaper_url: null }, { name: "C", wallpaper_url: "u1" }, { name: "D", wallpaper_url: "u2" }];
    expect(wallpaperChoices(schemes)).toEqual([{ url: "u1", name: "A" }, { url: "u2", name: "D" }]);
  });

  it("names the PCs that did not take it", () => {
    expect(wallpaperResult({ failed: {} })).toBe("The desktop has its new wallpaper");
    expect(wallpaperResult({ failed: { "192.168.1.20": "unreachable" } })).toContain("PC 192.168.1.20: unreachable");
  });
});
