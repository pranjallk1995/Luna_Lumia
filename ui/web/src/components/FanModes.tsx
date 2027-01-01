import { AlertTriangle, Fan, Feather, Gauge, RotateCw, Wind, Zap } from "lucide-react";
import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { lumia, useAct, useFans, type FanMode } from "../api";
import { Slider } from "./controls";

const FAN_MODES: { mode: FanMode; label: string; Icon: typeof Fan }[] = [
  { mode: "silent", label: "Silent", Icon: Feather },
  { mode: "standard", label: "Standard", Icon: Wind },
  { mode: "turbo", label: "Turbo", Icon: Gauge },
  { mode: "full speed", label: "Full", Icon: Zap },
];

/** The PC whose fans Lumia switches, what is wrong with them if anything, and the switch itself; null until a PC's bridge has fan control. */
function useFanMode() {
  const fans = useFans();
  const act = useAct();
  const [busy, setBusy] = useState<FanMode | null>(null);
  const pcs = fans.data?.pcs ?? [];
  const pc = pcs.find((item) => !item.error) ?? pcs[0];
  if (!pc || (pc.error && /no fan modes/i.test(pc.error))) return null;
  const problem = pc.error ?? (!pc.running ? "The fan helper on the PC is not running: sign out and in again, or run install_fans.ps1 as admin." : null);
  const choose = async (mode: FanMode) => {
    setBusy(mode);
    await act(() => lumia.setFans(mode), `Could not switch the fans to ${FAN_MODES.find((item) => item.mode === mode)?.label}.`);
    await fans.refetch();
    setBusy(null);
  };
  return { pc, problem, busy, choose };
}

/** Whether a PC has fan modes to show at all. */
export function useHasFans(): boolean {
  return (useFans().data?.pcs ?? []).some((pc) => !pc.error || !/no fan modes/i.test(pc.error));
}

function FanProblem({ problem }: { problem: string | null }) {
  if (!problem) return null;
  return (
    <>
      <span className="ll-pc-fans-problem" title={problem} role="note" aria-label={problem}><AlertTriangle size={14} aria-hidden="true" /></span>
      {bridgeTrouble(problem) && <RestartBridge compact />}
    </>
  );
}

/** The PC's fan mode, switched through FanControl. */
export function FanModes() {
  const fans = useFanMode();
  if (!fans) return null;
  const { pc, problem, busy, choose } = fans;
  return (
    <div className="ll-pc-fans" role="group" aria-label="PC fan mode">
      {FAN_MODES.map(({ mode, label, Icon }) => {
        const ready = pc.ready.includes(mode);
        const on = pc.mode === mode;
        return (
          <button className={on ? "ll-pc-fan ll-pc-fan-on" : "ll-pc-fan"} type="button" key={mode} aria-pressed={on} disabled={!ready || busy !== null}
            title={ready ? `Fans to ${label}` : `Save a "Lumia ${label}" configuration in FanControl first`} onClick={() => choose(mode)}>
            <Icon size={14} className={busy === mode ? "ll-spin" : undefined} aria-hidden="true" />
            {label}
          </button>
        );
      })}
      <FanProblem problem={problem} />
    </div>
  );
}

/** The same switch as one small menu, for Home's Now strip. */
export function FanSelect() {
  const fans = useFanMode();
  if (!fans) return null;
  const { pc, problem, busy, choose } = fans;
  const known = FAN_MODES.some(({ mode }) => mode === pc.mode);
  return (
    <span className="ll-fan-select">
      <Fan size={15} className={busy ? "ll-spin" : undefined} aria-hidden="true" />
      <select aria-label="PC fan mode" title="PC fans" value={busy ?? (known ? pc.mode ?? "" : "")} disabled={busy !== null} onChange={(event) => choose(event.target.value as FanMode)}>
        {!known && <option value="" disabled>Fans</option>}
        {FAN_MODES.map(({ mode, label }) => (
          <option value={mode} key={mode} disabled={!pc.ready.includes(mode)}>
            {label}
          </option>
        ))}
      </select>
      <FanProblem problem={problem} />
    </span>
  );
}

/** Whether an error means the PC's iCUE bridge is not answering (rather than, say, no fan control). */
export const bridgeTrouble = (error: string) => /iCUE bridge|iCUE is not answering|timed out/i.test(error);

type Restartable = { label: string; busyLabel: string; title: string; failed: string; restart: () => Promise<unknown> };

const RESTARTS: Record<"bridge" | "openrgb", Restartable> = {
  bridge: {
    label: "Restart bridge", busyLabel: "Restarting the bridge…", restart: () => lumia.restartBridges(),
    title: "Restart the iCUE bridge on the PC; lights, hotkeys and fans pause for about half a minute",
    failed: "Could not reach the bridge to restart it. Restart the PC's Lumia keeper, or sign out and in.",
  },
  openrgb: {
    label: "Restart OpenRGB", busyLabel: "Restarting OpenRGB…", restart: () => lumia.restartOpenRgb(),
    title: "Restart OpenRGB on the PC; its lights pause for about half a minute",
    failed: "Could not restart OpenRGB: the PC's iCUE bridge did not answer.",
  },
};

/** Restarts a program on the PC (the iCUE bridge, or OpenRGB through it); the keeper starts it again within half a minute. */
export function RestartButton({ program = "bridge", compact = false }: { program?: keyof typeof RESTARTS; compact?: boolean }) {
  const act = useAct();
  const client = useQueryClient();
  const [busy, setBusy] = useState(false);
  const { label, busyLabel, title, failed, restart } = RESTARTS[program];
  const run = async () => {
    setBusy(true);
    if (await act(restart, failed)) {
      await new Promise((done) => setTimeout(done, 35_000));
      await client.invalidateQueries();
    }
    setBusy(false);
  };
  const text = busy ? busyLabel : label;
  return (
    <button className="lv-button ll-small-button ll-restart-bridge" type="button" disabled={busy} onClick={run}
      title={title} aria-label={compact ? text : undefined}>
      <RotateCw size={14} className={busy ? "ll-spin" : undefined} aria-hidden="true" />
      {!compact && text}
    </button>
  );
}

/** The iCUE bridge's Restart button. */
export const RestartBridge = ({ compact = false }: { compact?: boolean }) => <RestartButton program="bridge" compact={compact} />;

/** Each motherboard fan's speed in the current mode, and all of them at once; a change becomes that mode's preset. */
export function FanSpeeds() {
  const fans = useFans();
  const act = useAct();
  const pc = (fans.data?.pcs ?? []).find((item) => !item.error && item.fans?.length);
  if (!pc?.fans?.length) return null;
  const current = FAN_MODES.find((item) => item.mode === pc.mode) ?? FAN_MODES[1];
  const preset = pc.presets?.[current.mode] ?? {};
  const floor = pc.floor ?? 25;
  const speeds = pc.fans.map((fan) => preset[fan.id] ?? floor);
  const all = Math.round(speeds.reduce((sum, value) => sum + value, 0) / speeds.length);
  const same = speeds.every((value) => value === speeds[0]);
  const apply = async (changed: Record<string, number>) => {
    await act(() => lumia.setFans(current.mode, changed), "Could not set the fan speed.");
    await fans.refetch();
  };
  const everyFan = (value: number) => apply(Object.fromEntries(pc.fans!.map((fan) => [fan.id, value])));
  return (
    <section className="ll-fan-speeds" aria-label={`Fan speeds in ${current.label}`}>
      <div className="ll-fan-all">
        <div className="ll-fan-all-head">
          <strong>All fans</strong>
          <span className="ll-meta">{same ? `${all}%` : `${Math.min(...speeds)}–${Math.max(...speeds)}%`}</span>
        </div>
        <Slider label="All fans" value={all} min={floor} max={100} step={5} unit="%" onCommit={everyFan} />
        <div className="ll-fan-steps" role="group" aria-label="Set every fan">
          {[floor, 50, 75, 100].map((value) => (
            <button className={same && all === value ? "ll-fan-step ll-fan-step-on" : "ll-fan-step"} type="button" key={value} onClick={() => everyFan(value)}>
              {value}%
            </button>
          ))}
        </div>
      </div>
      <div className="ll-fan-tiles">
        {pc.fans.map((fan, index) => (
          <FanTile key={fan.id} name={fan.name} value={speeds[index]} floor={floor} onCommit={(value) => apply({ [fan.id]: value })} />
        ))}
      </div>
      <p className="lv-caption ll-fan-note">
        Changes are kept as {current.label}'s speeds. No fan goes below {floor}%, so none stops; the graphics card's fans stay with its driver.
      </p>
    </section>
  );
}

function FanTile({ name, value, floor, onCommit }: { name: string; value: number; floor: number; onCommit: (value: number) => void }) {
  // The icon turns faster as the fan does: one turn in 3 s at the floor, in 0.6 s at full speed.
  const seconds = 3 - ((value - floor) / Math.max(1, 100 - floor)) * 2.4;
  return (
    <div className="ll-fan-tile">
      <div className="ll-fan-tile-head">
        <Fan size={22} className="ll-fan-spin" style={{ animationDuration: `${seconds.toFixed(2)}s` }} aria-hidden="true" />
        <span className="ll-fan-tile-name">{name}</span>
        <strong className="ll-fan-tile-value">{value}<small>%</small></strong>
      </div>
      <Slider label={`${name} speed`} value={value} min={floor} max={100} step={5} unit="%" onCommit={onCommit} />
    </div>
  );
}
