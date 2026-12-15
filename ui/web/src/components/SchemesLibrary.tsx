/** Schemes: the library, played on whatever Home has selected, with the weather and music automations beside it. */

import { CloudSun, ImagePlus, Music, Pencil, Play, Plus, Search, Square, Trash2 } from "lucide-react";
import { useState } from "react";

import { lumia, useAct, type Automation, type Dashboard, type Scheme, type Settings } from "../api";
import { parseTargetKey, placesOf, schemeDetails, schemePayload, schemeSegments, selectedLights, targetKey } from "../dashboard";
import { Toggle } from "./controls";
import { Dialog } from "./Dialog";
import type { Selection } from "./HomeTab";
import { WallpaperDialog } from "./SchemeWallpaper";
import { NewScheme, SchemeEditor, Transitions } from "./SchemesTab";
import { useToast } from "./Toasts";

type TabProps = { dashboard: Dashboard; settings: Settings };

type Filter = { id: string; label: string; test: (scheme: Scheme) => boolean };

const automated = (scheme: Scheme) => Boolean(scheme.weather_slots?.length || scheme.music_moods?.length);

const FILTERS: Filter[] = [
  { id: "all", label: "All", test: () => true },
  { id: "mine", label: "Yours", test: (scheme) => !scheme.is_preset },
  { id: "solid", label: "Solid", test: (scheme) => scheme.kind === "solid" && !automated(scheme) },
  { id: "sequence", label: "Sequence", test: (scheme) => scheme.kind === "sequence" && !scheme.effects?.length && !automated(scheme) },
  { id: "effects", label: "Effects", test: (scheme) => Boolean(scheme.effects?.length) },
  { id: "weather", label: "Weather", test: (scheme) => Boolean(scheme.weather_slots?.length) },
  { id: "music", label: "Music", test: (scheme) => Boolean(scheme.music_moods?.length) },
  { id: "keys", label: "Keys", test: (scheme) => scheme.kind === "keys" },
  { id: "wallpapers", label: "Wallpapers", test: (scheme) => Boolean(scheme.wallpaper_url) },
];

const words = (slot: string) => slot.replace(/_/g, " ").replace("/", ", ").replace(/^./, (first) => first.toUpperCase());

function Strip({ scheme, dashboard, className }: { scheme: Scheme; dashboard: Dashboard; className: string }) {
  return (
    <span className={className} aria-hidden="true">
      {schemeSegments(scheme, dashboard.transitions).map((segment, index) => (
        <i key={index} style={{ flexGrow: segment.weight, background: segment.color, opacity: segment.opacity }} />
      ))}
    </span>
  );
}

/** Where a scheme plays (see placesOf). */
const places = (dashboard: Dashboard, lightIds: number[]) => placesOf(dashboard, lightIds).join(", ");

function SchemeCard({ scheme, dashboard, chosen, onPlay, onEdit, onWallpaper }: { scheme: Scheme; dashboard: Dashboard; chosen: number[]; onPlay: () => void; onEdit: () => void; onWallpaper: () => void }) {
  const act = useAct();
  const toast = useToast();
  const playingOn = Object.entries(dashboard.playing)
    .filter(([, id]) => id === scheme.id)
    .map(([lightId]) => Number(lightId));
  const playing = playingOn.length > 0;
  // The strip acts on what is selected: it stops the scheme only where it already plays on all of it, and
  // otherwise plays it there too, so a playing scheme can be added to another room, group, or light.
  const here = chosen.length > 0 && chosen.every((id) => playingOn.includes(id));
  const moving = scheme.effects?.length ? ` · ${scheme.effects.join(", ")}` : "";
  // The strip moves the way the scheme's first effect does: flashes, fades, or cycles hues.
  const fx = (["strobe", "blink", "breathe", "glow", "rainbow"] as const).find((type) => scheme.effects?.includes(type as never));
  const kind = scheme.effects?.length ? "Effect · " : { solid: "Solid · ", sequence: "Sequence · ", keys: "Per key · " }[scheme.kind];

  const stop = (lightIds: number[]) =>
    act(async () => {
      for (const id of lightIds) await lumia.stopSchemes({ type: "light", id });
    }, `Could not stop ${scheme.name}.`);
  const remove = async () => {
    const removed = await act(() => lumia.delete("scenes", scheme.id), `Could not delete ${scheme.name}.`);
    if (removed) toast(`${scheme.name} deleted`, { label: "Undo", run: () => act(() => lumia.create("scenes", schemePayload(scheme)), `Could not restore ${scheme.name}.`) });
  };

  return (
    <article className={`ll-scheme-card${playing ? " ll-scheme-card-on" : ""}${scheme.wallpaper_url ? " ll-scheme-card-wallpaper" : ""}`}>
      <button
        className={`ll-card-play${fx ? ` ll-fx ll-fx-${fx}` : ""}`}
        type="button"
        aria-label={here ? `Stop ${scheme.name} on the selection` : `Play ${scheme.name} on the selection`}
        title={here ? "Stop on the selection" : playing ? "Play on the selection too" : "Play on the selection"}
        onClick={here ? () => stop(chosen) : onPlay}
      >
        {scheme.wallpaper_url && <img className="ll-card-wallpaper" src={scheme.wallpaper_url} alt="" loading="lazy" />}
        <Strip scheme={scheme} dashboard={dashboard} className="ll-card-strip" />
        <span className="ll-card-play-icon" aria-hidden="true">
          {here ? <Square size={15} /> : <Play size={16} />}
        </span>
        {playing && <span className="ll-card-live">Playing · {places(dashboard, playingOn)}</span>}
      </button>
      <div className="ll-scheme-card-row">
        <div className="ll-scheme-card-name">
          <strong className="ll-truncate" title={scheme.name}>
            {scheme.name}
          </strong>
          <span className="ll-now-label ll-truncate" title={`${kind}${schemeDetails(scheme)}${moving}`}>
            {scheme.is_preset ? "Built-in · " : ""}
            {kind}
            {schemeDetails(scheme)}
            {moving}
          </span>
        </div>
        {(
          <span className="ll-scheme-card-actions">
            {playing && (
              <button className="lv-icon-button" type="button" aria-label={`Stop ${scheme.name} everywhere`} title={`Stop everywhere (${places(dashboard, playingOn)})`} onClick={() => stop(playingOn)}>
                <Square size={13} />
              </button>
            )}
            <button className="lv-icon-button" type="button" aria-label={`${scheme.wallpaper_url ? "Change" : "Add"} the wallpaper for ${scheme.name}`} title={scheme.wallpaper_url ? "Change wallpaper" : "Add a wallpaper"} onClick={onWallpaper}>
              <ImagePlus size={14} />
            </button>
            {!scheme.is_preset && (
              <>
            <button className="lv-icon-button" type="button" aria-label={`Edit ${scheme.name}`} title="Edit" onClick={onEdit}>
              <Pencil size={14} />
            </button>
            <button className="lv-icon-button" type="button" aria-label={`Delete ${scheme.name}`} title="Delete" onClick={remove}>
              <Trash2 size={14} />
            </button>
              </>
            )}
          </span>
        )}
      </div>
    </article>
  );
}

/** Weather or music: the switch, and which scheme each slot or mood plays. */
function AutomationCard({ kind, dashboard }: { kind: "weather" | "music"; dashboard: Dashboard }) {
  const act = useAct();
  const setting: Automation | undefined = dashboard.automations?.[kind];
  const on = Boolean(setting?.enabled);
  const weather = kind === "weather";
  const slots = dashboard.scenes
    .flatMap((scheme) => (weather ? (scheme.weather_slots ?? []) : (scheme.music_moods ?? [])).map((slot) => ({ slot, scheme })))
    .sort((a, b) => a.slot.localeCompare(b.slot));
  const where =
    !setting || setting.target_type === "on"
      ? "Lights that are on"
      : setting.target_type === "all"
        ? "All lights"
        : ([...dashboard.rooms, ...dashboard.groups, ...dashboard.lights].find((item) => item.id === setting.target_id)?.name ?? "A deleted target");
  const toggle = (enabled: boolean) =>
    act(
      () => lumia.setAutomation(kind, { enabled, target_type: setting?.target_type ?? "on", target_id: setting?.target_id ?? null }),
      `Could not turn ${kind} automation ${enabled ? "on" : "off"}.`,
    );
  const Icon = weather ? CloudSun : Music;

  return (
    <section className={`ll-auto-card ll-auto-card-${kind}${on ? " ll-auto-card-on" : ""}`} aria-label={weather ? "Weather" : "Music"}>
      <div className="ll-auto-card-head">
        <Icon size={18} aria-hidden="true" />
        <span className="ll-now-text">
          <strong>{weather ? "Follow the weather" : "Follow the music"}</strong>
          <span className="ll-now-label">{weather ? `The sky outside · ${where}` : `What Luna Vibia plays · ${where}`}</span>
        </span>
        <Toggle label={weather ? "Follow the weather" : "Follow the music"} hideLabel checked={on} disabled={!setting} onChange={toggle} />
      </div>
      {slots.length ? (
        <ul className="ll-slots">
          {slots.map(({ slot, scheme }) => (
            <li key={`${slot}-${scheme.id}`}>
              <span className="ll-slot-when">{words(slot)}</span>
              <Strip scheme={scheme} dashboard={dashboard} className="ll-slot-strip" />
              <span className="ll-truncate">{scheme.name}</span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="lv-caption">No schemes are set for {weather ? "the weather" : "music moods"} yet.</p>
      )}
      <p className="lv-caption">Your assistant changes which scheme each {weather ? "kind of weather" : "mood"} plays.</p>
    </section>
  );
}

export function SchemesLibrary({ dashboard, settings, selection, onSelection }: TabProps & Selection) {
  const act = useAct();
  const toast = useToast();
  const [filter, setFilter] = useState("all");
  const [search, setSearch] = useState("");
  const [editing, setEditing] = useState<Scheme | null>(null);
  const [creating, setCreating] = useState(false);
  const [picking, setPicking] = useState(false);
  const [papering, setPapering] = useState<Scheme | null>(null);

  const roomChips = dashboard.rooms.map((room) => ({ key: targetKey("group", room.id), name: room.name }));
  const groupChips = dashboard.groups.map((group) => ({ key: targetKey("group", group.id), name: group.name }));
  const lightChips = dashboard.lights.map((light) => ({ key: targetKey("light", light.id), name: light.name }));
  const chips = [...roomChips, ...groupChips, ...lightChips];
  const known = new Set(chips.map((chip) => chip.key));
  const current = selection.filter((key) => known.has(key));
  const toggle = (key: string) => onSelection(current.includes(key) ? current.filter((other) => other !== key) : [...current, key]);
  const targets = current.length ? current.map(parseTargetKey) : [{ type: "on", id: null }];
  const chosen = (current.length ? selectedLights(dashboard, current) : dashboard.lights.filter((light) => light.is_on && light.reachable !== false)).map((light) => light.id);
  const count = chosen.length;

  const test = FILTERS.find((item) => item.id === filter)?.test ?? (() => true);
  const query = search.trim().toLowerCase();
  const shown = dashboard.scenes
    .filter((scheme) => test(scheme) && (!query || scheme.name.toLowerCase().includes(query)))
    .sort((a, b) => Number(a.is_preset) - Number(b.is_preset) || a.name.localeCompare(b.name));
  // Schemes made for a wallpaper get their own section, over their pictures; the rest follow.
  const papered = shown.filter((scheme) => scheme.wallpaper_url);
  const plain = shown.filter((scheme) => !scheme.wallpaper_url);
  const cards = (list: Scheme[], className: string) => (
    <div className={className}>
      {list.map((scheme) => (
        <SchemeCard scheme={scheme} dashboard={dashboard} chosen={chosen} onPlay={() => play(scheme)} onEdit={() => setEditing(scheme)} onWallpaper={() => setPapering(scheme)} key={scheme.id} />
      ))}
    </div>
  );

  const play = (scheme: Scheme) =>
    act(async () => {
      let lights = 0;
      for (const target of targets) lights += (await lumia.applyScheme(scheme.id, target))?.light_ids?.length ?? 0;
      toast(`${scheme.name} on ${lights} light${lights === 1 ? "" : "s"}`);
    }, `Could not play ${scheme.name}.`);

  return (
    <>
      <section className="ll-plays-on" aria-label="Plays on">
        <div className="ll-plays-head">
          <span className="ll-now-text">
            <span className="ll-now-label">Plays on · the same selection as Home</span>
            <strong className="ll-truncate" title={current.length ? current.map((key) => chips.find((chip) => chip.key === key)?.name).join(", ") : undefined}>
              {current.length ? current.map((key) => chips.find((chip) => chip.key === key)?.name).join(", ") : "Every light that is on"}
            </strong>
          </span>
          <span className="ll-now-label ll-plays-count">
            {count} light{count === 1 ? "" : "s"}
          </span>
          {current.length > 0 && (
            <button className="lv-button ll-small-button" type="button" onClick={() => onSelection([])}>
              Clear
            </button>
          )}
          <button className="lv-button ll-small-button" type="button" aria-expanded={picking} onClick={() => setPicking(!picking)}>
            {picking ? "Done" : "Change"}
          </button>
        </div>
        {picking && (
          <div className="ll-plays-picker">
            {(
              [
                ["Rooms", roomChips],
                ["Groups", groupChips],
                ["Lights", lightChips],
              ] as const
            ).map(
              ([label, list]) =>
                list.length > 0 && (
                  <div className="ll-plays-row" role="group" aria-label={label} key={label}>
                    <span className="ll-now-label">{label}</span>
                    <span className="ll-chips">
                      {list.map((chip) => (
                        <button className={current.includes(chip.key) ? "ll-choice ll-choice-active" : "ll-choice"} type="button" aria-pressed={current.includes(chip.key)} key={chip.key} onClick={() => toggle(chip.key)}>
                          {chip.name}
                        </button>
                      ))}
                    </span>
                  </div>
                ),
            )}
          </div>
        )}
      </section>

      <div className="ll-split">
        <section className="ll-split-main" aria-labelledby="schemes-title">
          <div className="ll-section-head">
            <h2 id="schemes-title">
              Schemes <span className="ll-count">{dashboard.scenes.length}</span>
            </h2>
            <button className="lv-button lv-button-primary" type="button" onClick={() => setCreating(true)}>
              <Plus size={17} />
              New scheme
            </button>
          </div>
          <div className="ll-filters">
            <div className="ll-chips" role="group" aria-label="Show">
              {FILTERS.map((item) => {
                const total = dashboard.scenes.filter(item.test).length;
                return (
                  (total > 0 || item.id === "all") && (
                    <button className={filter === item.id ? "ll-choice ll-choice-active" : "ll-choice"} type="button" aria-pressed={filter === item.id} key={item.id} onClick={() => setFilter(item.id)}>
                      {item.label} <span className="ll-count">{total}</span>
                    </button>
                  )
                );
              })}
            </div>
            <label className="ll-search">
              <Search size={15} />
              <input className="lv-input" type="search" placeholder="Search schemes" aria-label="Search schemes" value={search} onChange={(event) => setSearch(event.target.value)} />
            </label>
          </div>
          {papered.length > 0 && (
            <section className="ll-scheme-group" aria-labelledby="wallpaper-schemes-title">
              <h3 id="wallpaper-schemes-title" className="ll-scheme-group-title">
                With wallpapers <span className="ll-count">{papered.length}</span>
              </h3>
              {cards(papered, "ll-scheme-cards ll-wallpaper-cards")}
            </section>
          )}
          {plain.length > 0 && (
            <section className="ll-scheme-group" aria-labelledby={papered.length ? "plain-schemes-title" : undefined} aria-label={papered.length ? undefined : "Schemes"}>
              {papered.length > 0 && (
                <h3 id="plain-schemes-title" className="ll-scheme-group-title">
                  Other schemes <span className="ll-count">{plain.length}</span>
                </h3>
              )}
              {cards(plain, "ll-scheme-cards")}
            </section>
          )}
          {shown.length === 0 && (
            <p className="lv-alert">No schemes match.</p>
          )}
        </section>
        <aside className="ll-split-side" aria-label="Automations">
          <AutomationCard kind="weather" dashboard={dashboard} />
          <AutomationCard kind="music" dashboard={dashboard} />
        </aside>
      </div>

      <Transitions dashboard={dashboard} />

      {creating && <NewScheme dashboard={dashboard} settings={settings} onClose={() => setCreating(false)} />}
      {papering && <WallpaperDialog scheme={dashboard.scenes.find((scheme) => scheme.id === papering.id) ?? papering} settings={settings} onClose={() => setPapering(null)} />}
      {editing && (
        <Dialog title={`Edit ${editing.name}`} size="large" onClose={() => setEditing(null)}>
          <SchemeEditor scheme={editing} dashboard={dashboard} settings={settings} onDone={() => setEditing(null)} />
        </Dialog>
      )}
    </>
  );
}
