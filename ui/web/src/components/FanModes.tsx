import { AlertTriangle, Fan, Feather, Gauge, Wind, Zap } from "lucide-react";
import { useState } from "react";

import { lumia, useAct, useFans, type FanMode } from "../api";

const FAN_MODES: { mode: FanMode; label: string; Icon: typeof Fan }[] = [
  { mode: "silent", label: "Silent", Icon: Feather },
  { mode: "standard", label: "Standard", Icon: Wind },
  { mode: "turbo", label: "Turbo", Icon: Gauge },
  { mode: "full speed", label: "Full speed", Icon: Zap },
];

/** The PC's fan mode, switched through FanControl; hidden until a PC's bridge has fan control. */
export function FanModes({ compact = false }: { compact?: boolean }) {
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
    <div className={compact ? "ll-pc-fans ll-pc-fans-compact" : "ll-pc-fans"} role="group" aria-label="PC fan mode">
      {!compact && <span className="ll-pc-fans-label"><Fan size={15} aria-hidden="true" /> Fans</span>}
      {FAN_MODES.map(({ mode, label, Icon }) => {
        const ready = pc.ready.includes(mode);
        const on = pc.mode === mode;
        return (
          <button className={on ? "ll-pc-fan ll-pc-fan-on" : "ll-pc-fan"} type="button" key={mode} aria-pressed={on} disabled={!ready || busy !== null}
            title={ready ? `Fans to ${label}` : `Save a "Lumia ${label}" configuration in FanControl first`} onClick={() => choose(mode, label)}>
            <Icon size={14} className={busy === mode ? "ll-spin" : undefined} aria-hidden="true" />
            {compact ? <span className="ll-pc-fan-name">{label}</span> : label}
          </button>
        );
      })}
      {problem && <span className="ll-pc-fans-problem" title={problem} role="note" aria-label={problem}><AlertTriangle size={14} aria-hidden="true" /></span>}
    </div>
  );
}
