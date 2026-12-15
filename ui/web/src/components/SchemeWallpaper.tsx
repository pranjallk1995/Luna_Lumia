/** A scheme's wallpaper: the desktop picture the scheme was made for, stored in Luna Visia and shown with it. */

import { ImageOff, Link2, Upload } from "lucide-react";
import { useRef, useState, type FormEvent } from "react";

import { lumia, useAct, type Scheme, type Settings } from "../api";
import { focusOnMount } from "../focus";
import { Dialog } from "./Dialog";
import { useToast } from "./Toasts";

/** Wallpapers keep their own shape; only one larger than this is scaled down, as a JPEG data URL. */
export const WALLPAPER_MAX: [number, number] = [2560, 1440];

export async function scaledWallpaper(file: File, [maxWidth, maxHeight]: [number, number] = WALLPAPER_MAX, quality = 0.9): Promise<string> {
  let bitmap: ImageBitmap;
  try {
    bitmap = await createImageBitmap(file);
  } catch {
    throw new Error("Choose a valid JPG, PNG, or WebP picture.");
  }
  const scale = Math.min(1, maxWidth / bitmap.width, maxHeight / bitmap.height);
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(bitmap.width * scale);
  canvas.height = Math.round(bitmap.height * scale);
  canvas.getContext("2d")!.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
  bitmap.close();
  return canvas.toDataURL("image/jpeg", quality);
}

/** Upload a wallpaper for a scheme, link one by its URL, or unlink it. */
export function WallpaperDialog({ scheme, settings, onClose }: { scheme: Scheme; settings: Settings; onClose: () => void }) {
  const act = useAct();
  const toast = useToast();
  const input = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const current = scheme.wallpaper_url ?? null;

  const upload = async (file: File | undefined) => {
    if (!file) return;
    setBusy(true);
    toast(`Storing the wallpaper for ${scheme.name} in Luna Visia…`);
    const stored = await act(
      async () => lumia.storeSchemeWallpaper(scheme.id, await scaledWallpaper(file)),
      `The wallpaper for ${scheme.name} could not be stored in Luna Visia.`,
    );
    setBusy(false);
    if (stored) {
      toast(`${scheme.name} has its wallpaper, saved in Luna Visia`);
      onClose();
    }
  };

  const link = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const url = String(new FormData(event.currentTarget).get("url") ?? "").trim();
    if (!url) return;
    setBusy(true);
    const linked = await act(() => lumia.setSchemeWallpaper(scheme.id, url), `That wallpaper could not be linked to ${scheme.name}.`);
    setBusy(false);
    if (linked) {
      toast(`${scheme.name} has its wallpaper`);
      onClose();
    }
  };

  const unlink = async () => {
    setBusy(true);
    const done = await act(() => lumia.setSchemeWallpaper(scheme.id, null), `The wallpaper could not be removed from ${scheme.name}.`);
    setBusy(false);
    if (done) {
      toast(`${scheme.name} no longer has a wallpaper; the picture stays in Luna Visia`);
      onClose();
    }
  };

  return (
    <Dialog title={`Wallpaper for ${scheme.name}`} onClose={onClose}>
      <div className="lv-form">
        {current && <img className="ll-wallpaper-preview" src={current} alt={`The wallpaper for ${scheme.name}`} />}
        <p className="ll-draw-note">
          The desktop wallpaper this scheme goes with. It is stored in Luna Visia, and schemes with a wallpaper get their own
          section here.
        </p>
        <button className="lv-button lv-button-primary" type="button" ref={focusOnMount} disabled={busy} aria-busy={busy} onClick={() => input.current?.click()}>
          <Upload size={16} /> {busy ? "Storing…" : current ? "Upload another wallpaper" : "Upload a wallpaper"}
        </button>
        <input ref={input} type="file" hidden accept={settings.picture_types.map((type) => `.${type}`).join(",")}
          onChange={(event) => { void upload(event.target.files?.[0]); event.target.value = ""; }} />
        <form className="lv-form" onSubmit={link}>
          <label className="lv-field">
            Or link a picture already in Luna Visia
            <input className="lv-input" name="url" type="url" maxLength={2048} placeholder="https://…/api/public/images/…" />
          </label>
          <button className="lv-button" type="submit" disabled={busy}>
            <Link2 size={16} /> Link it
          </button>
        </form>
        {current && (
          <button className="lv-button" type="button" disabled={busy} onClick={unlink}>
            <ImageOff size={16} /> Remove the wallpaper
          </button>
        )}
      </div>
    </Dialog>
  );
}
