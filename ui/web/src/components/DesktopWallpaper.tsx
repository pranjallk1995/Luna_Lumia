/** The PC tab's desktop wallpaper: upload a picture, or pick a scheme's wallpaper, without changing the lights. */

import { ImageUp } from "lucide-react";
import { useRef, useState } from "react";

import { lumia, type Dashboard, type DesktopWallpaper, type Settings } from "../api";
import { messageOf } from "../lib";
import { wallpaperChoices, wallpaperHosts, wallpaperResult } from "../pc";
import { scaledWallpaper } from "./SchemeWallpaper";
import { useToast } from "./Toasts";

export function DesktopWallpaperPanel({ dashboard, settings }: { dashboard: Dashboard; settings: Settings }) {
  const toast = useToast();
  const input = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [host, setHost] = useState("");
  const hosts = wallpaperHosts(dashboard.lights);
  if (!hosts.length) return null;
  const pc = hosts.includes(host) ? host : undefined;

  const change = async (set: () => Promise<DesktopWallpaper>) => {
    setBusy(true);
    try {
      toast(wallpaperResult(await set()));
    } catch (failure) {
      toast(messageOf(failure, "The desktop wallpaper could not be set. Please try again."));
    } finally {
      setBusy(false);
    }
  };

  const upload = (file: File | undefined) => {
    if (!file) return;
    toast("Storing the wallpaper in Luna Visia…");
    void change(async () => lumia.storeDesktopWallpaper(await scaledWallpaper(file), pc));
  };

  return (
    <section className="ll-software-panel" aria-labelledby="desktop-wallpaper-title">
      <div className="ll-desktop-head">
        <h3 id="desktop-wallpaper-title" className="ll-now-label">Desktop wallpaper</h3>
        {hosts.length > 1 && (
          <select className="lv-input ll-desktop-pc" aria-label="PC to change" value={pc ?? ""} onChange={(event) => setHost(event.target.value)}>
            <option value="">All PCs</option>
            {hosts.map((item) => <option key={item} value={item}>PC {item}</option>)}
          </select>
        )}
        <button className="lv-button ll-small-button" type="button" disabled={busy} aria-busy={busy} onClick={() => input.current?.click()}>
          <ImageUp size={14} aria-hidden="true" /> {busy ? "Setting…" : "Upload a picture"}
        </button>
        <input ref={input} type="file" hidden aria-label="Desktop wallpaper picture" accept={settings.picture_types.map((type) => `.${type}`).join(",")}
          onChange={(event) => { upload(event.target.files?.[0]); event.target.value = ""; }} />
      </div>
      <ul className="ll-desktop-choices" aria-label="Your schemes' wallpapers">
        {wallpaperChoices(dashboard.scenes).map(({ url, name }) => (
          <li key={url}>
            <button type="button" disabled={busy} aria-label={`Set the wallpaper of ${name} on the desktop`} title={name}
              onClick={() => void change(() => lumia.setDesktopWallpaper(url, pc))}>
              <img src={url} alt="" loading="lazy" />
              <span className="ll-truncate">{name}</span>
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}
