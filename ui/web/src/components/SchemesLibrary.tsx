/** Schemes: the library, played on whatever Home has selected; the weather and music automations and the transitions have views of their own. */

import { CloudSun, ImagePlus, Music, Pencil, Play, Plus, Search, Square, Trash2 } from "lucide-react";
import { useState, type ReactNode } from "react";

import { lumia, useAct, type Automation, type Dashboard, type Scheme, type Settings } from "../api";
import { parseTargetKey, placesOf, schemeDetails, schemePayload, schemeSegments, selectedLights, targetKey } from "../dashboard";
import { Toggle } from "./controls";
import { Dialog } from "./Dialog";
import type { Selection } from "./HomeTab";
import { WallpaperDialog } from "./SchemeWallpaper";
import { NewScheme, SchemeEditor, Transitions } from "./SchemesTab";
import { useToast } from "./Toasts";
import { Menu, useView, Views } from "./Views";

type TabProps = { dashboard: Dashboard; settings: Settings };

type Filter = { id: string; label: string; test: (scheme: Scheme) => boolean };

const automated = (scheme: Scheme) => Boolean(scheme.weather_slots?.length || scheme.music_moods?.length);

// Weather and music schemes are played by their automations, so they wait under their own choice.
const FILTERS: Filter[] = [
  { id: "all", label: "All schemes", test: (scheme) => !automated(scheme) },
  { id: "mine", label: "Yours", test: (scheme) => !scheme.is_preset && !automated(scheme) },
  { id: "wallpapers", label: "With a wallpaper", test: (scheme) => Boolean(scheme.wallpaper_url) },
  { id: "solid", label: "Solid", test: (scheme) => scheme.kind === "solid" && !automated(scheme) },
  { id: "sequence", label: "Sequence", test: (scheme) => scheme.kind === "sequence" && !scheme.effects?.length && !automated(scheme) },
  { id: "effects", label: "Effects", test: (scheme) => Boolean(scheme.effects?.length) },
  { id: "keys", label: "Per key", test: (scheme) => scheme.kind === "keys" },
  { id: "weather", label: "Weather", test: (scheme) => Boolean(scheme.weather_slots?.length) },
  { id: "music", label: "Music", test: (scheme) => Boolean(scheme.music_moods?.length) },
];

/** How many cards a section shows before "Show all". */
const SHORT = 8;

const VIEWS = [
  { id: "library" as const, label: "Library" },
  { id: "automations" as const, label: "Automations" },
  { id: "transitions" as const, label: "Transitions" },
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
  const kind = scheme.effects?.length ? "Effect" : { solid: "Solid", sequence: "Sequence", keys: "Per key" }[scheme.kind];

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
          <span className="ll-now-label ll-truncate" title={`${kind} · ${schemeDetails(scheme)}${moving}`}>
            {kind}
            {moving}
          </span>
        </div>
        {playing && (
          <button className="lv-icon-button" type="button" aria-label={`Stop ${scheme.name} everywhere`} title={`Stop everywhere (${places(dashboard, playingOn)})`} onClick={() => stop(playingOn)}>
            <Square size={13} />
          </button>
        )}
        <Menu label={`More for ${scheme.name}`} note={schemeDetails(scheme)}>
          {!scheme.is_preset && (
            <button type="button" onClick={onEdit}>
              <Pencil size={15} /> Edit
            </button>
          )}
          <button type="button" onClick={onWallpaper}>
            <ImagePlus size={15} /> {scheme.wallpaper_url ? "Change wallpaper" : "Add a wallpaper"}
          </button>
          {!scheme.is_preset && (
            <button className="ll-menu-danger" type="button" onClick={remove}>
              <Trash2 size={15} /> Delete
            </button>
          )}
        </Menu>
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

/** Some of the library under a heading: the first few cards, and the rest on request. */
function SchemeSection({ title, schemes, wide, whole, card }: { title: string; schemes: Scheme[]; wide?: boolean; whole: boolean; card: (scheme: Scheme) => ReactNode }) {
  const [all, setAll] = useState(false);
  if (!schemes.length) return null;
  const shown = all || whole ? schemes : schemes.slice(0, SHORT);
  return (
    <section className="ll-scheme-group" aria-label={title}>
      <div className="ll-scheme-group-title">
        <h3>
          {title} <span className="ll-count">{schemes.length}</span>
        </h3>
        {!whole && schemes.length > SHORT && (
          <button className="ll-link-button" type="button" aria-expanded={all} onClick={() => setAll(!all)}>
            {all ? "Show fewer" : `Show all ${schemes.length}`}
          </button>
        )}
      </div>
      <div className={wide ? "ll-scheme-cards ll-wallpaper-cards" : "ll-scheme-cards"}>{shown.map(card)}</div>
    </section>
  );
}

export function SchemesLibrary({ dashboard, settings, selection, onSelection }: TabProps & Selection) {
  const act = useAct();
  const toast = useToast();
  const [view, setView] = useView("ll-schemes-view", VIEWS);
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
  // A search looks through every scheme, unless a kind is chosen too.
  const isPlaying = (scheme: Scheme) => Object.values(dashboard.playing).includes(scheme.id);
  const shown = dashboard.scenes
    .filter((scheme) => ((query && filter === "all") || test(scheme)) && (!query || scheme.name.toLowerCase().includes(query)))
    .sort((a, b) => Number(isPlaying(b)) - Number(isPlaying(a)) || a.name.localeCompare(b.name));
  const plain = shown.filter((scheme) => !scheme.wallpaper_url);
  const whole = Boolean(query) || filter !== "all";
  const card = (scheme: Scheme) => (
    <SchemeCard scheme={scheme} dashboard={dashboard} chosen={chosen} onPlay={() => play(scheme)} onEdit={() => setEditing(scheme)} onWallpaper={() => setPapering(scheme)} key={scheme.id} />
  );

  const play = (scheme: Scheme) =>
    act(async () => {
      let lights = 0;
      for (const target of targets) lights += (await lumia.applyScheme(scheme.id, target))?.light_ids?.length ?? 0;
      toast(`${scheme.name} on ${lights} light${lights === 1 ? "" : "s"}`);
    }, `Could not play ${scheme.name}.`);

  return (
    <>
      <Views label="Show" views={VIEWS} view={view} onChoose={setView}>
        {view === "library" && (
          <button className="lv-button lv-button-primary" type="button" onClick={() => setCreating(true)}>
            <Plus size={17} />
            New scheme
          </button>
        )}
      </Views>

      {view === "library" && (
        <>
          <section className="ll-plays-on" aria-label="Plays on">
            <div className="ll-plays-head">
              <span className="ll-now-text">
                <span className="ll-now-label">Play on</span>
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

          <div className="ll-library-tools">
            <label className="ll-search">
              <Search size={15} />
              <input className="lv-input" type="search" placeholder="Search schemes" aria-label="Search schemes" value={search} onChange={(event) => setSearch(event.target.value)} />
            </label>
            <select className="lv-select" aria-label="Kind of scheme" value={filter} onChange={(event) => setFilter(event.target.value)}>
              {FILTERS.map((item) => {
                const total = dashboard.scenes.filter(item.test).length;
                return (
                  (total > 0 || item.id === "all") && (
                    <option value={item.id} key={item.id}>
                      {item.label} ({total})
                    </option>
                  )
                );
              })}
            </select>
          </div>
          <SchemeSection title="With wallpapers" schemes={shown.filter((scheme) => scheme.wallpaper_url)} wide whole={whole} card={card} />
          <SchemeSection title="Yours" schemes={plain.filter((scheme) => !scheme.is_preset)} whole={whole} card={card} />
          <SchemeSection title="Built-in" schemes={plain.filter((scheme) => scheme.is_preset)} whole={whole} card={card} />
          {shown.length === 0 && <p className="lv-alert">No schemes match.</p>}
        </>
      )}
      {view === "automations" && (
        <div className="ll-automations">
          <AutomationCard kind="weather" dashboard={dashboard} />
          <AutomationCard kind="music" dashboard={dashboard} />
        </div>
      )}
      {view === "transitions" && <Transitions dashboard={dashboard} />}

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
