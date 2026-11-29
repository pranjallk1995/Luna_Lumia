import { AlertTriangle, Eraser, Fan, Feather, Gauge, Keyboard, Monitor, MousePointer2, PaintBucket, Paintbrush, Pencil, Play, Rainbow, RotateCcw, Sun, Trash2, Wind, Zap } from "lucide-react";
import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";

import { lumia, useAct, useFans, useLightLeds, useShortcuts, type Dashboard, type Effect, type FanMode, type Light, type Scheme, type Settings } from "../api";
import { messageOf, remember, remembered } from "../lib";
import {
  animatedScheme, isKeyboard, isPcLight, keyLabel, keyRects, keyUnit, paint, paintPayload, patternFromScheme, rainbow, shown, viewBox, effectsFromScheme,
  type Led, type Pattern,
} from "../pc";
import { ColorInput, Slider, Toggle } from "./controls";
import { MotionControls, SaveScene, ShortcutsSection, usePatternMotion } from "./Shortcuts";
import { useToast } from "./Toasts";
import { schemePayload } from "../dashboard";

const LED_SIZE = 0.9;
/** Bright colors that RGB keys show well, then white. */
const PALETTE: [string, string][] = [
  ["#FF0000", "Red"], ["#FF5A00", "Orange"], ["#FFB000", "Amber"], ["#FFE600", "Yellow"], ["#7CFF00", "Lime"], ["#00FF5A", "Green"],
  ["#00FFD5", "Aqua"], ["#00B4FF", "Sky"], ["#0040FF", "Blue"], ["#8A2BFF", "Violet"], ["#FF00D4", "Magenta"], ["#FFFFFF", "White"],
];
const GROUP_LABELS: Record<string, string> = {
  wasd: "WASD", arrows: "Arrows", letters: "Letters", numbers: "Numbers", function: "F-keys",
  numpad: "Numpad", modifiers: "Modifiers", navigation: "Navigation", media: "Media",
};

/** How bright a color reads, 0 to 1; dark keys read as off and get light labels. */
function luminance(hex: string): number {
  const value = parseInt(hex.replace("#", "").padEnd(6, "0").slice(0, 6), 16);
  const [r, g, b] = [value >> 16, (value >> 8) & 255, value & 255].map((part) => part / 255);
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

/**
 * Keys or LEDs drawn where they sit, as keycaps on a deck that glow in their color; press and drag
 * to paint, as with a brush. All the glows sit in one blurred layer under the caps, so effects stay smooth.
 */
function Surface({ leds, keyboard, pattern, onPaint }: { leds: Led[]; keyboard: boolean; pattern: Pattern; onPaint: (keys: string[]) => void }) {
  const painting = useRef(false);
  const glowId = `ll-glow-${useId().replace(/:/g, "")}`;
  useEffect(() => {
    const stop = () => (painting.current = false);
    window.addEventListener("pointerup", stop);
    return () => window.removeEventListener("pointerup", stop);
  }, []);
  const rects = useMemo(() => (keyboard ? keyRects(leds) : leds.map((led) => ({ ...led, w: LED_SIZE, h: LED_SIZE }))), [leds, keyboard]);
  const unit = useMemo(() => (keyboard ? keyUnit(leds) : 1), [leds, keyboard]);
  const box = viewBox(leds, keyboard);
  const [bx, by, bw, bh] = box.split(" ").map(Number);
  const keys = rects.map((led) => {
    const color = shown(pattern, led.key);
    const lit = luminance(color) > 0.03;
    return { ...led, color, lit, ink: luminance(color) > 0.55 ? "#111111" : "#f5f5f5" };
  });
  const inset = unit * 0.07;
  return (
    <svg className={keyboard ? "ll-pc-surface ll-pc-keyboard" : "ll-pc-surface ll-pc-strip"} viewBox={box}
      role="group" aria-label={keyboard ? "Keyboard keys" : "LEDs"} onPointerLeave={() => (painting.current = false)}>
      <defs>
        {/* The blur is sized to the whole drawing, not to the lit keys, so no glow is cut square. */}
        <filter id={glowId} filterUnits="userSpaceOnUse" x={bx - bw * 0.5} y={by - bh * 2} width={bw * 2} height={bh * 5}>
          <feGaussianBlur stdDeviation={keyboard ? unit * 0.22 : 0.35} />
        </filter>
      </defs>
      {keyboard && <rect className="ll-pc-deck" x={bx + unit * 0.04} y={by + unit * 0.04} width={bw - unit * 0.08} height={bh - unit * 0.08} rx={unit * 0.3} />}
      <g filter={`url(#${glowId})`} aria-hidden="true">
        {keys.filter((key) => key.lit).map((key) =>
          keyboard ? (
            <rect key={key.key} x={key.x - key.w / 2} y={key.y - key.h / 2} width={key.w} height={key.h} rx={unit * 0.14} fill={key.color} opacity={0.75} />
          ) : (
            <circle key={key.key} cx={key.x} cy={key.y} r={key.w * 0.75} fill={key.color} opacity={0.8} />
          ),
        )}
      </g>
      {keys.map((key) => (
        <g key={key.key} className={key.lit ? "ll-pc-led ll-pc-led-lit" : "ll-pc-led"}
          onPointerDown={(event) => { event.preventDefault(); painting.current = true; onPaint([key.key]); }}
          onPointerEnter={() => painting.current && onPaint([key.key])}>
          <title>{key.key}</title>
          {keyboard ? (
            <>
              <rect className="ll-pc-cap-base" x={key.x - key.w / 2} y={key.y - key.h / 2} width={key.w} height={key.h} rx={unit * 0.14} />
              <rect className="ll-pc-cap" x={key.x - key.w / 2 + inset} y={key.y - key.h / 2 + inset * 0.6} width={key.w - inset * 2} height={key.h - inset * 2.2}
                rx={unit * 0.1} fill={key.lit ? key.color : "#1f1f1f"} />
              <text x={key.x} y={key.y - inset * 0.4} dy="0.35em" textAnchor="middle" fontSize={unit * 0.27} fill={key.lit ? key.ink : "#a3a3a3"} className="ll-pc-label">
                {keyLabel(key.key)}
              </text>
            </>
          ) : (
            <circle cx={key.x} cy={key.y} r={key.w / 2} fill={key.lit ? key.color : "#1f1f1f"} />
          )}
        </g>
      ))}
    </svg>
  );
}

/** One PC light: its keys or LEDs on the left; the brush, its effect, and saving on the right. */
function LedEditor({ light, dashboard, settings }: { light: Light; dashboard: Dashboard; settings: Settings }) {
  const act = useAct();
  const layout = useLightLeds(light.id);
  const mine = useShortcuts().data?.key_groups ?? [];
  const leds = layout.data?.keys ?? [];
  const keyboard = isKeyboard(leds);
  const [brush, setBrush] = useState("#FF0000");
  const [erasing, setErasing] = useState(false);
  const [pattern, setPattern] = useState<Pattern>({ background: "#000000", brightness: 100, keys: {} });
  const [live, setLive] = useState(true);
  const groups = useMemo(() => layout.data?.groups ?? {}, [layout.data]);
  // What moves on the pattern, drawn here as it plays; while live the device plays it too.
  const motion = usePatternMotion(leds, pattern, groups);
  // Loading what plays already must not send it back to the device as a preview.
  const quiet = useRef(false);

  /** A scheme's colors by this device's own key names: groups ("wasd") spread to their keys, names in any case. */
  const expand = useCallback((saved: Pattern): Pattern => {
    const real = new Map(leds.map((led) => [led.key.toLowerCase(), led.key]));
    const keys: Record<string, string> = {};
    for (const [name, color] of Object.entries(saved.keys)) (groups[name] ?? groups[name.toLowerCase()])?.forEach((key) => (keys[key] = color));
    for (const [name, color] of Object.entries(saved.keys)) {
      const key = real.get(name.toLowerCase());
      if (key) keys[key] = color;
    }
    return { ...saved, keys };
  }, [leds, groups]);
  /** Show a saved scheme's first step, and its effects, on the drawing. */
  const show = useCallback((scheme: Scheme) => {
    const saved = patternFromScheme(scheme);
    if (!saved) return false;
    quiet.current = true;
    setPattern(expand(saved));
    motion.load(effectsFromScheme(scheme));
    return true;
  }, [expand, motion]);

  // The drawing opens on what the device shows now: the per-key scheme playing on it, else its color.
  const opened = useRef(false);
  useEffect(() => {
    if (opened.current || !layout.data) return;
    opened.current = true;
    const playing = dashboard.scenes.find((scheme) => scheme.id === dashboard.playing[light.id]);
    if (playing && show(playing)) return;
    if (light.is_on && light.color) setPattern(expand({ background: light.color, brightness: light.brightness ?? 100, keys: light.keys ?? {} }));
    // Only once, when the device's keys have loaded.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [layout.data]);
  const timer = useRef<number | undefined>(undefined);

  // A still pattern is painted; one with an effect plays through the scheme engine, unsaved, so the keys move.
  const send = useCallback(
    (next: Pattern, effects: Effect[]) =>
      effects.length
        ? act(() => lumia.previewScheme(light.id, animatedScheme(`${light.name} live`, next, effects)), `Could not play the effect on ${light.name}.`)
        : act(() => lumia.paintLeds(light.id, paintPayload(next)), `Could not color ${light.name}.`),
    [act, light.id, light.name],
  );
  // While live, every change reaches the device a moment after the last stroke or effect change.
  const later = (next: Pattern, effects: Effect[]) => {
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => send(next, effects), 250);
  };
  const change = (next: Pattern) => {
    setPattern(next);
    if (live) later(next, motion.effects);
  };
  const moving = JSON.stringify(motion.effects);
  const sentMotion = useRef(moving);
  useEffect(() => {
    if (sentMotion.current === moving) return;
    sentMotion.current = moving;
    if (quiet.current) {
      quiet.current = false;
      return;
    }
    if (live) later(pattern, motion.effects);
    // Only a change of effect sends here; strokes send through change.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [moving]);
  useEffect(() => () => window.clearTimeout(timer.current), []);

  const schemes = useMemo(() => dashboard.scenes.filter((scheme) => scheme.kind === "keys"), [dashboard.scenes]);
  const toast = useToast();
  const remove = async (scheme: Scheme) => {
    const removed = await act(() => lumia.delete("scenes", scheme.id), `Could not delete ${scheme.name}.`);
    if (removed) toast(`${scheme.name} deleted`, { label: "Undo", run: () => act(() => lumia.create("scenes", schemePayload(scheme)), `Could not restore ${scheme.name}.`) });
  };
  const brushOn = (keys: string[]) => change(paint(pattern, keys, erasing ? pattern.background : brush));
  const pickBrush = (color: string) => { setBrush(color.toUpperCase()); setErasing(false); };
  const yours = new Map(mine.map((group) => [group.name.toLowerCase(), group]));
  const brushName = PALETTE.find(([hex]) => hex === brush)?.[1] ?? settings.preset_colors[brush] ?? settings.preset_colors[brush.toLowerCase()] ?? brush;

  if (layout.error) return <p className="lv-alert lv-alert-error">{messageOf(layout.error, `${light.name}'s keys could not be read.`)}</p>;
  if (!layout.data) return <p className="lv-caption">Reading {light.name}'s {light.protocol === "icue" ? "keys" : "LEDs"}…</p>;

  const painted = Object.keys(pattern.keys).length;
  const what = keyboard ? "keys" : "LEDs";
  return (
    <div className="ll-pc-layout">
      <div className="ll-pc-main">
        <div className="ll-pc-title">
          <div>
            <h2>{light.name}</h2>
            <span className="ll-meta">
              {painted ? `${painted} of ${leds.length} ${what} painted` : `${leds.length} ${what}`} · press and drag to paint
            </span>
          </div>
          <div className="ll-pc-live">
            <span className="ll-effect-label">Live<small>{live ? "follows as you paint" : "paint, then show"}</small></span>
            <Toggle label="Live" hideLabel checked={live} onChange={(on) => { setLive(on); if (on) later(pattern, motion.effects); }} />
            {!live && (
              <button className="lv-button ll-small-button" type="button" onClick={() => send(pattern, motion.effects)}>
                <Play size={14} /> Show
              </button>
            )}
          </div>
        </div>
        <Surface leds={leds} keyboard={keyboard} pattern={motion.shown} onPaint={brushOn} />
        {leds.length > 0 && (
          <div className="ll-pc-row-chips" role="group" aria-label="Paint a group">
            <span className="ll-meta" title={keyboard ? "Dashed chips are your shortcut keys" : undefined}>Paint</span>
            <button className="ll-pc-chip" type="button" title={`Every ${keyboard ? "key" : "LED"} with the ${erasing ? "eraser" : "brush"}`}
              onClick={() => brushOn(leds.map((led) => led.key))}>
              All {what}
            </button>
            {Object.entries(groups).map(([group, keys]) => {
              const own = yours.get(group);
              return (
                <button className={own ? "ll-pc-chip ll-pc-chip-mine" : "ll-pc-chip"} type="button" key={group} onClick={() => brushOn(keys)}
                  title={own ? `Your shortcut keys: ${keys.join(", ")}` : `${keys.length} ${what}`}>
                  {own && <span className="ll-shortcut-dot" style={{ background: own.color ?? "var(--lv-muted)" }} aria-hidden="true" />}
                  {own?.name ?? GROUP_LABELS[group] ?? group}
                </button>
              );
            })}
          </div>
        )}
        {schemes.length > 0 && (
          <div className="ll-pc-saved" role="group" aria-label="Saved patterns">
            <span className="ll-meta">Saved</span>
            <div className="ll-pc-saved-grid">
              {schemes.map((scheme) => {
                const saved = patternFromScheme(scheme);
                const colors = saved ? [...new Set([saved.background, ...Object.values(saved.keys)])].slice(0, 6) : [];
                const playing = dashboard.playing[light.id] === scheme.id;
                return (
                  <div className={playing ? "ll-pc-saved-tile is-playing" : "ll-pc-saved-tile"} key={scheme.id}>
                    <button className="ll-pc-saved-play" type="button" title={`Play ${scheme.name} on ${light.name}`}
                      onClick={async () => { if (await act(() => lumia.applyScheme(scheme.id, { type: "light", id: light.id }), `Could not play ${scheme.name}.`)) show(scheme); }}>
                      <Play size={12} aria-hidden="true" />
                      <span className="ll-pc-saved-name">{scheme.name}</span>
                      {colors.length > 0 && (
                        <span className="ll-pc-saved-colors" aria-hidden="true">
                          {colors.map((color) => <i key={color} style={{ background: color }} />)}
                        </span>
                      )}
                    </button>
                    {saved && (
                      <button className="lv-icon-button" type="button" aria-label={`Edit ${scheme.name}`} title="Edit on the keyboard"
                        onClick={() => { setPattern(expand(saved)); motion.load(effectsFromScheme(scheme)); }}>
                        <Pencil size={13} />
                      </button>
                    )}
                    <button className="lv-icon-button ll-pc-saved-delete" type="button" aria-label={`Delete ${scheme.name}`} title="Delete" onClick={() => remove(scheme)}>
                      <Trash2 size={13} />
                    </button>
                  </div>
                );
              })}
            </div>
          </div>
        )}
        <details className="ll-pc-more">
          <summary>Shortcut keys and hotkeys</summary>
          <ShortcutsSection dashboard={dashboard} painted={Object.keys(pattern.keys)} />
        </details>
      </div>

      <aside className="ll-panel ll-pc-panel" aria-label="Brush">
        <div className="ll-pc-brush-head">
          {/* The swatch is the color picker: click it for any color. */}
          <span className="ll-pc-brush-pick" title="Pick any color">
            <ColorInput label="Brush color" value={erasing ? pattern.background : brush} onCommit={pickBrush} />
          </span>
          <div>
            <span className="ll-meta">{erasing ? "Eraser" : "Brush"}</span>
            <strong>{erasing ? "Unpainted color" : brushName}</strong>
            {!erasing && brushName !== brush && <span className="ll-meta">{brush}</span>}
          </div>
          <div className="ll-segments" role="group" aria-label="Tool">
            <button className={!erasing ? "ll-segment ll-segment-active" : "ll-segment"} type="button" aria-pressed={!erasing} aria-label="Brush" title="Brush" onClick={() => setErasing(false)}>
              <Paintbrush size={15} />
            </button>
            <button className={erasing ? "ll-segment ll-segment-active" : "ll-segment"} type="button" aria-pressed={erasing} aria-label="Eraser" title="Eraser: paints keys back to the unpainted color" onClick={() => setErasing(true)}>
              <Eraser size={15} />
            </button>
          </div>
        </div>
        <div className="ll-pc-swatches" role="group" aria-label="Brush colors">
          {PALETTE.map(([hex, label]) => (
            <button type="button" key={hex} aria-label={label} title={label} style={{ background: hex, color: hex }}
              className={!erasing && hex === brush ? "ll-pc-swatch ll-pc-swatch-on" : "ll-pc-swatch"} onClick={() => pickBrush(hex)} />
          ))}
        </div>

        <div className="ll-pc-section">
          <span className="ll-pc-section-title">Whole {keyboard ? "keyboard" : "device"}</span>
          <label className="ll-pc-field ll-pc-wide">
            <span>Unpainted {what}</span>
            <ColorInput label="Unpainted color" value={pattern.background} onCommit={(color) => change({ ...pattern, background: color })} />
          </label>
          <Slider label="Brightness" icon={Sun} min={1} max={100} unit="%" value={pattern.brightness} onCommit={(brightness) => change({ ...pattern, brightness })} />
          <div className="ll-pc-actions">
            <button className="lv-button" type="button" title="Paint every key with the brush color" onClick={() => change({ ...pattern, keys: Object.fromEntries(leds.map((led) => [led.key, brush])) })}>
              <PaintBucket size={15} /> Fill
            </button>
            <button className="lv-button" type="button" title="Every hue across the keys" onClick={() => change(rainbow(pattern, leds))}>
              <Rainbow size={15} /> Rainbow
            </button>
            <button className="lv-button" type="button" title="Back to the unpainted color" onClick={() => change({ ...pattern, keys: {} })}>
              <RotateCcw size={15} /> Clear
            </button>
          </div>
        </div>

        <details className="ll-pc-fold" open={Boolean(motion.effect)}>
          <summary>Effect<span className="ll-meta">{motion.effect ? motion.effect.type : "none"}</span></summary>
          <MotionControls pattern={pattern} groups={groups} motion={motion} keyboard={keyboard} />
        </details>
        <details className="ll-pc-fold">
          <summary>Save as a scheme</summary>
          <SaveScene light={light} pattern={pattern} motion={motion} />
        </details>
      </aside>
    </div>
  );
}

const PC_DEVICE = "ll-pc-device";

const FAN_MODES: { mode: FanMode; label: string; Icon: typeof Fan }[] = [
  { mode: "silent", label: "Silent", Icon: Feather },
  { mode: "standard", label: "Standard", Icon: Wind },
  { mode: "turbo", label: "Turbo", Icon: Gauge },
  { mode: "full speed", label: "Full speed", Icon: Zap },
];

/** The PC's fan mode, switched through FanControl; hidden until a PC's bridge has fan control. */
function FanModes() {
  const fans = useFans();
  const act = useAct();
  const [busy, setBusy] = useState<FanMode | null>(null);
  const pcs = fans.data?.pcs ?? [];
  const pc = pcs.find((item) => !item.error) ?? pcs[0];
  if (!pc || (pc.error && /no fan modes/i.test(pc.error))) return null;
  const problem = pc.error ?? (!pc.running ? "The fan helper on the PC is not running: sign out and in again, or run install_fans.ps1 as admin." : null);
  const choose = async (mode: FanMode, label: string) => {
    setBusy(mode);
    await act(() => lumia.setFans(mode), `Could not switch the fans to ${label}.`);
    await fans.refetch();
    setBusy(null);
  };
  return (
    <div className="ll-pc-fans" role="group" aria-label="Fan mode">
      <span className="ll-pc-fans-label"><Fan size={15} aria-hidden="true" /> Fans</span>
      {FAN_MODES.map(({ mode, label, Icon }) => {
        const ready = pc.ready.includes(mode);
        const on = pc.mode === mode;
        return (
          <button className={on ? "ll-pc-fan ll-pc-fan-on" : "ll-pc-fan"} type="button" key={mode} aria-pressed={on} disabled={!ready || busy !== null}
            title={ready ? `Fans to ${label}` : `Save a "Lumia ${label}" configuration in FanControl first`} onClick={() => choose(mode, label)}>
            <Icon size={14} className={busy === mode ? "ll-spin" : undefined} aria-hidden="true" />
            {label}
          </button>
        );
      })}
      {problem && <span className="ll-pc-fans-problem" title={problem} role="note" aria-label={problem}><AlertTriangle size={14} aria-hidden="true" /></span>}
    </div>
  );
}

/** Keyboards, mice, and case parts, one at a time, painted key by key or LED by LED; then shortcut keys and hotkeys. */
export function PcTab({ dashboard, settings }: { dashboard: Dashboard; settings: Settings }) {
  const pcLights = dashboard.lights.filter(isPcLight).sort((a, b) => Number(b.protocol === "icue") - Number(a.protocol === "icue") || a.name.localeCompare(b.name));
  const ids = pcLights.map((light) => String(light.id));
  const [chosen, setChosen] = useState(() => remembered(PC_DEVICE, ids, ids[0] ?? ""));
  const light = pcLights.find((item) => String(item.id) === chosen) ?? pcLights[0];
  const choose = (id: number) => {
    setChosen(String(id));
    remember(PC_DEVICE, String(id));
  };

  return (
    <section className="ll-pc" aria-label="PC">
      {pcLights.length ? (
        <>
          <div className="ll-pc-top">
          <div className="ll-pc-devices" role="group" aria-label="PC devices">
            {pcLights.map((item) => {
              const Icon = item.protocol === "icue" ? (/mouse/i.test(`${item.name} ${item.device}`) ? MousePointer2 : Keyboard) : Monitor;
              const part = [item.zone && `zone ${item.zone}`, item.leds && `LEDs ${item.leds}`].filter(Boolean).join(" · ");
              const on = item.id === light.id;
              return (
                <button className={on ? "ll-pc-device ll-pc-device-on" : "ll-pc-device"} type="button" key={item.id} aria-pressed={on} onClick={() => choose(item.id)}
                  title={[item.protocol === "icue" ? "iCUE" : "OpenRGB", item.device, part].filter(Boolean).join(" · ")}>
                  <Icon size={16} aria-hidden="true" />
                  <span className="ll-truncate">{item.name}</span>
                  <span className="ll-pc-device-dot" style={{ background: item.is_on ? item.color : "transparent" }} aria-hidden="true" />
                </button>
              );
            })}
          </div>
          <FanModes />
          </div>
          <LedEditor light={light} dashboard={dashboard} settings={settings} key={light.id} />
        </>
      ) : (
        <>
          <p className="lv-alert">No PC lights yet. Add your keyboard, mouse, or motherboard under Devices, with Find PC devices.</p>
          <ShortcutsSection dashboard={dashboard} painted={[]} />
        </>
      )}
    </section>
  );
}
