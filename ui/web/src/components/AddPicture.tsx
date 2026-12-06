import { useQueryClient } from "@tanstack/react-query";
import { ImagePlus, RotateCcw, Sparkles, Upload } from "lucide-react";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { createPortal } from "react-dom";

import { lumia, useAct, useDrawingAvailability, type Settings } from "../api";
import { DRAWING_POLL_MS, drawingFinished, drawingStage } from "../drawings";
import { focusOnMount } from "../focus";
import { messageOf } from "../lib";
import { Dialog } from "./Dialog";
import { useToast } from "./Toasts";

/** Fit a chosen picture to the cards' 3:2 shape, as a JPEG data URL. */
export async function fittedPicture(file: File, [width, height]: [number, number], quality = 0.88): Promise<string> {
  let bitmap: ImageBitmap;
  try {
    bitmap = await createImageBitmap(file);
  } catch {
    throw new Error("Choose a valid JPG, PNG, or WebP picture.");
  }
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  const scale = Math.max(width / bitmap.width, height / bitmap.height);
  const [drawnWidth, drawnHeight] = [bitmap.width * scale, bitmap.height * scale];
  canvas.getContext("2d")!.drawImage(bitmap, (width - drawnWidth) / 2, (height - drawnHeight) / 2, drawnWidth, drawnHeight);
  bitmap.close();
  return canvas.toDataURL("image/jpeg", quality);
}

type Props = { kind: "light" | "room" | "group"; id: number; name: string; settings: Settings; own: boolean; className: string };

const SUBJECT_HINT = { light: "a white smart LED bulb…", room: "with a grey sofa and big windows…", group: "a desk with a monitor and a lamp…" };

/**
 * "Add image" (or "Change image"): a picture from this device, or one Luna Sentia's image model draws on this
 * machine in Lumia's look. Either is stored in Luna Visia and shown on the card.
 */
export function AddPicture({ kind, id, name, settings, own, className }: Props) {
  const act = useAct();
  const toast = useToast();
  const client = useQueryClient();
  const input = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [choosing, setChoosing] = useState(false);
  const [drawing, setDrawing] = useState<{ id: string; status: string } | null>(null);
  const availability = useDrawingAvailability(choosing);
  // A check that failed (an older backend without drawings, or one that is restarting) says so, not "Checking" forever.
  const check = availability.isError
    ? { available: false, reason: "Luna could not check its image model; reload the page, or try again in a minute." }
    : availability.data;

  const store = async (file: File | undefined) => {
    if (!file) return;
    setBusy(true);
    toast(`Storing the picture of ${name} in Luna Visia…`);
    const stored = await act(
      async () => lumia.storePicture(kind, id, await fittedPicture(file, settings.picture_size)),
      `The picture of ${name} could not be stored in Luna Visia.`,
    );
    setBusy(false);
    if (stored) toast(`${name} shows your picture, saved in Luna Visia`);
  };

  const draw = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const details = String(new FormData(event.currentTarget).get("details") ?? "").trim();
    setChoosing(false);
    try {
      const started = await lumia.drawPicture(kind, id, details);
      setDrawing({ id: started.id, status: started.status });
      toast(`Luna's image model is drawing ${name}; it takes a few minutes and you can keep using Lumia`);
    } catch (failure) {
      toast(messageOf(failure, `${name} could not be drawn.`));
    }
  };

  // Follow the drawing until it is stored or fails; the card then shows the new picture.
  useEffect(() => {
    if (!drawing) return;
    const timer = window.setInterval(async () => {
      try {
        const state = await lumia.drawing(drawing.id);
        if (!drawingFinished(state.status)) {
          setDrawing({ id: drawing.id, status: state.status });
          return;
        }
        setDrawing(null);
        if (state.status === "done") {
          toast(`${name} shows the picture Luna drew, saved in Luna Visia`);
          void client.invalidateQueries({ queryKey: ["dashboard"] });
        } else {
          toast(state.error || `${name} could not be drawn.`);
        }
      } catch (failure) {
        setDrawing(null);
        toast(messageOf(failure, `Lost track of the picture of ${name}; it may still appear once drawn.`));
      }
    }, DRAWING_POLL_MS);
    return () => window.clearInterval(timer);
  }, [drawing?.id, name, client, toast]);

  const working = busy || drawing !== null;
  const label = drawing ? `Luna is ${drawingStage(drawing.status)} the picture of ${name}` : `${own ? "Change" : "Add"} the picture of ${name}`;

  return (
    <>
      <button className={className} type="button" disabled={working} aria-busy={working}
        aria-label={label} title={drawing ? label : "Your picture, or one Luna draws; stored in Luna Visia"} onClick={() => setChoosing(true)}>
        {drawing ? <Sparkles size={15} /> : <ImagePlus size={15} />}
        {drawing ? "Drawing…" : busy ? "Storing…" : own ? "Change image" : "Add image"}
      </button>
      <input ref={input} type="file" hidden accept={settings.picture_types.map((type) => `.${type}`).join(",")}
        onChange={(event) => { void store(event.target.files?.[0]); event.target.value = ""; }} />
      {choosing &&
        createPortal(
          // Clicks in the dialog stay out of the card it belongs to.
          <div role="presentation" onClick={(event) => event.stopPropagation()}>
            <Dialog title={`A picture of ${name}`} onClose={() => setChoosing(false)}>
              <div className="lv-form">
                <button className="lv-button" type="button" ref={focusOnMount}
                  onClick={() => { setChoosing(false); input.current?.click(); }}>
                  <Upload size={16} /> Upload a picture
                </button>
                <form className="lv-form ll-draw-form" onSubmit={draw}>
                  <p className="ll-draw-note">
                    Or let Luna's own image model draw it on this machine, in a few minutes, in the look of Lumia's other
                    pictures. It is saved in Luna Visia like an upload.
                  </p>
                  <label className="lv-field">
                    {kind === "light" ? "Describe the device (optional)" : "Describe the room (optional)"}
                    <input className="lv-input" name="details" maxLength={200} placeholder={SUBJECT_HINT[kind]} />
                  </label>
                  {check && !check.available && <p className="lv-alert lv-alert-error">{check.reason}</p>}
                  <button className="lv-button lv-button-primary" type="submit" disabled={!check?.available}>
                    <Sparkles size={16} /> {check ? "Draw it" : "Checking the image model…"}
                  </button>
                </form>
              </div>
            </Dialog>
          </div>,
          document.body,
        )}
    </>
  );
}

/** "Default image": drops the card's own picture, back to the one Lumia picks from its name. */
export function RestorePicture({ kind, id, name, className }: Pick<Props, "kind" | "id" | "name" | "className">) {
  const act = useAct();
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const restore = async () => {
    setBusy(true);
    const done = await act(() => lumia.restorePicture(kind, id), `The default picture of ${name} could not be restored.`);
    setBusy(false);
    if (done) toast(`${name} shows its default picture again`);
  };
  return (
    <button className={className} type="button" disabled={busy} aria-busy={busy}
      aria-label={`Restore the default picture of ${name}`} title="Back to the picture Lumia picks from its name" onClick={restore}>
      <RotateCcw size={15} />
      {busy ? "Restoring…" : "Default image"}
    </button>
  );
}

/** A card's picture buttons, over the top right of its picture: add or change it, and restore the default. */
export function PictureActions(props: Omit<Props, "className">) {
  return (
    <div className="ll-picture-actions">
      {props.own && <RestorePicture {...props} className="ll-picture-button" />}
      <AddPicture {...props} className="ll-picture-button" />
    </div>
  );
}
