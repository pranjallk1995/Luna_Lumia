/** What each PC runs for Lumia: iCUE (through the bridge), OpenRGB, and FanControl, detected or not, with where to get them. */

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Radar } from "lucide-react";
import { useState, type ReactNode } from "react";

import { lumia, useFans, type Dashboard, type FanPc, type PcSource } from "../api";
import { pcFoundSummary } from "../dashboard";
import { messageOf } from "../lib";
import { isPcLight, pcSilent } from "../pc";
import { RestartButton } from "./FanModes";
import { useToast } from "./Toasts";

const DOWNLOADS = {
  icue: "https://www.corsair.com/us/en/s/downloads",
  openrgb: "https://openrgb.org/releases.html",
  fancontrol: "https://getfancontrol.com",
} as const;

const SETUP = "https://github.com/pranjallk1995/Luna_Lumia/wiki/PC-RGB-Lights#software-to-install";

type State = "ok" | "missing" | "checking";

function Program({ name, state, detail, download, action }: { name: string; state: State; detail: string; download: string; action?: ReactNode }) {
  const word = state === "ok" ? "Detected" : state === "checking" ? "Checking…" : "Not found";
  return (
    <div className={`ll-software ll-software-${state}`}>
      <span className="ll-software-dot" aria-hidden="true" />
      <span className="ll-now-text">
        <strong>{name}</strong>
        <span className="ll-now-label ll-truncate" title={detail}>
          {word}
          {detail ? ` · ${detail}` : ""}
        </span>
      </span>
      {action}
      {state === "missing" && (
        <a className="ll-link-button" href={download} target="_blank" rel="noreferrer">
          Download
        </a>
      )}
    </div>
  );
}

/** A source's answer in a few words: how many devices it offers, or why it did not answer. */
function sourceDetail(source: PcSource | undefined, devices: number, unit: string) {
  if (!source) return "";
  if (source.available) return `${devices} ${unit}${devices === 1 ? "" : "s"}`;
  return source.error ?? "";
}

function fanDetail(pc: FanPc | undefined): [State, string] {
  if (!pc) return ["missing", "fan helper not set up (install.ps1 -Fans)"];
  if (pc.error) return ["missing", pc.error];
  if (!pc.fan_control) return ["missing", "FanControl is not running"];
  if (!pc.running) return ["missing", "Lumia's fan helper is not running"];
  return ["ok", `${pc.fans?.length ?? 0} fans${pc.mode ? ` · ${pc.mode}` : ""}`];
}

/** Looks for the PC on the network by the devices it offers, and moves its lights to its new address. */
function FindPc() {
  const client = useQueryClient();
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const find = async () => {
    setBusy(true);
    try {
      toast(pcFoundSummary(await lumia.findMovedPcLights()));
    } catch (failure) {
      toast(`Looking for the PC failed: ${messageOf(failure, "please try again.")}`);
    }
    // The lights, fans, keys and this panel all read the PC's address.
    await client.invalidateQueries();
    setBusy(false);
  };
  return (
    <button className="lv-button ll-small-button ll-find-pc" type="button" disabled={busy} onClick={find}
      title="Look for the PC at a new address on your network">
      <Radar size={14} className={busy ? "ll-spin" : undefined} aria-hidden="true" />
      {busy ? "Looking…" : "Find PC"}
    </button>
  );
}

/** One PC's programs, or one card when nothing on it answers; ``hasBridge`` (a PC light or fan mode goes through its iCUE bridge) offers Restart bridge and Restart OpenRGB, which goes through the bridge. */
function PcRow({ host, fans, fansLoading, hasBridge, troubleOnly }: { host: string; fans?: FanPc; fansLoading: boolean; hasBridge: boolean; troubleOnly?: boolean }) {
  // The same check as Add lights: OpenRGB's server and the iCUE bridge, each with the devices it offers.
  const scan = useQuery({ queryKey: ["pc-software", host], queryFn: () => lumia.discoverPc(host), staleTime: 60_000, retry: 0,
    // While the PC is silent, keep checking, so turning it on is noticed.
    refetchInterval: (query) => (pcSilent(query.state.data) ? 15_000 : false) });
  const devices = scan.data?.devices ?? [];
  const count = (protocol: string) => devices.filter((device) => device.protocol === protocol).length;
  const state = (source?: PcSource): State => (scan.isLoading ? "checking" : source?.available ? "ok" : "missing");
  const [fanState, fanText] = fansLoading ? (["checking", ""] as [State, string]) : fanDetail(fans);
  const failed = scan.error ? "the PC did not answer" : "";

  if (pcSilent(scan.data)) {
    const why = [scan.data?.icue.error, scan.data?.openrgb.error].filter(Boolean).join("\n");
    return (
      <div className="ll-software-row">
        <span className="ll-now-label ll-software-host">PC {host}</span>
        <div className="ll-software ll-software-missing ll-software-silent" role="status">
          <span className="ll-software-dot" aria-hidden="true" />
          <span className="ll-now-text" title={why}>
            <strong>PC moved or is off</strong>
            <span className="ll-now-label">iCUE, OpenRGB and FanControl do not answer at {host}</span>
          </span>
          <FindPc />
        </div>
      </div>
    );
  }

  if (troubleOnly) return null;
  return (
    <div className="ll-software-row">
      <span className="ll-now-label ll-software-host">PC {host}</span>
      <Program name="iCUE" state={state(scan.data?.icue)} detail={failed || sourceDetail(scan.data?.icue, count("icue"), "device")} download={DOWNLOADS.icue}
        action={hasBridge ? <RestartButton program="bridge" /> : undefined} />
      <Program name="OpenRGB" state={state(scan.data?.openrgb)} detail={failed || sourceDetail(scan.data?.openrgb, count("openrgb"), "device")} download={DOWNLOADS.openrgb}
        action={hasBridge ? <RestartButton program="openrgb" /> : undefined} />
      <Program name="FanControl" state={fanState} detail={fanText} download={DOWNLOADS.fancontrol} />
    </div>
  );
}

/** The PC tab's Software view; ``troubleOnly`` shows just a PC that does not answer, above its lights. */
export function PcSoftware({ dashboard, troubleOnly }: { dashboard: Dashboard; troubleOnly?: boolean }) {
  const fans = useFans();
  const hosts = [...new Set([...dashboard.lights.filter(isPcLight).map((light) => light.ip_address), ...(fans.data?.pcs ?? []).map((pc) => pc.host)])];
  if (!hosts.length) return null;
  // The PCs whose lights or fans go through an iCUE bridge, the ones Restart bridge reaches.
  const bridgeHosts = new Set([...dashboard.lights.filter((light) => light.protocol === "icue").map((light) => light.ip_address), ...(fans.data?.pcs ?? []).map((pc) => pc.host)]);
  const rows = hosts.map((host) => (
    <PcRow host={host} fans={fans.data?.pcs.find((pc) => pc.host === host)} fansLoading={fans.isLoading} key={host}
      hasBridge={bridgeHosts.has(host)} troubleOnly={troubleOnly} />
  ));
  if (troubleOnly) return <div className="ll-pc-trouble">{rows}</div>;
  return (
    <section className="ll-software-panel" aria-label="Software on the PC">
      <div className="ll-software-head">
        <span className="ll-now-label">Software Lumia uses on the PC</span>
        <a className="ll-link-button" href={SETUP} target="_blank" rel="noreferrer">
          Setup guide
        </a>
      </div>
      {rows}
    </section>
  );
}
