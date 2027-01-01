/** A page's views, one shown at a time, and the "more" menu that keeps an item's occasional actions out of sight. */

import { EllipsisVertical } from "lucide-react";
import { useEffect, useRef, useState, type ReactNode } from "react";

import { remember, remembered } from "../lib";

export type View<Id extends string> = { id: Id; label: string; count?: number };

/**
 * The chosen view, kept for the next visit; while it is not offered, the first one shows. ``known`` names every view
 * the page can have, for one that is offered only once its data has loaded.
 */
export function useView<Id extends string>(key: string, views: View<Id>[], known?: readonly Id[]): [Id, (id: Id) => void] {
  const ids = views.map((view) => view.id);
  const [view, setView] = useState<Id>(() => remembered(key, known ?? ids, ids[0]));
  const choose = (id: Id) => {
    setView(id);
    remember(key, id);
  };
  return [ids.includes(view) ? view : ids[0], choose];
}

/** The row of views under the page's tabs, with the page's main action at its end. */
export function Views<Id extends string>({ label, views, view, onChoose, children }: { label: string; views: View<Id>[]; view: Id; onChoose: (id: Id) => void; children?: ReactNode }) {
  return (
    <div className="ll-views">
      <div className="ll-views-list" role="group" aria-label={label}>
        {views.map(({ id, label: name, count }) => (
          <button className={view === id ? "ll-view ll-view-on" : "ll-view"} type="button" aria-pressed={view === id} key={id} onClick={() => onChoose(id)}>
            {name}
            {count !== undefined && <span className="ll-count">{count}</span>}
          </button>
        ))}
      </div>
      {children && <div className="ll-head-actions">{children}</div>}
    </div>
  );
}

/**
 * Actions behind one button. Closed, they stay mounted but hidden, so one that opens a dialog or a file
 * picker of its own keeps working after the menu has closed.
 */
export function Menu({ label, note, children }: { label: string; note?: string; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!open) return;
    const outside = (event: PointerEvent) => {
      if (!root.current?.contains(event.target as Node)) setOpen(false);
    };
    const escape = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      setOpen(false);
      button.current?.focus();
    };
    document.addEventListener("pointerdown", outside);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("keydown", escape);
    };
  }, [open]);

  return (
    <div className="ll-menu" ref={root}>
      <button className="lv-icon-button ll-menu-button" type="button" ref={button} aria-label={label} title="More" aria-expanded={open} onClick={() => setOpen(!open)}>
        <EllipsisVertical size={17} />
      </button>
      <div className="ll-menu-list" role="group" aria-label={label} hidden={!open} onClick={() => setOpen(false)}>
        {note && <span className="ll-menu-note">{note}</span>}
        {children}
      </div>
    </div>
  );
}
