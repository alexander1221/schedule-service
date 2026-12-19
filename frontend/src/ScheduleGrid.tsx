// Сетка «дни × пары» с переносом занятий: мышью (перетаскивание) или без неё
// (выбрать занятие щелчком / Enter, затем щёлкнуть клетку; Esc — отменить выбор).
import { useEffect, useRef, useState } from "react";
import { groupBlocks, plural, sameEntry, type ShownEntry } from "./moves";
import type { Grid, GridEntry } from "./types";

interface Picked {
  entry: GridEntry;
  day: number;
  pair: number;
}

export const PREF_LABEL: Record<number, string> = {
  [-3]: "только онлайн",
  [-2]: "нельзя",
  [-1]: "нежелательно",
  0: "всё равно",
  1: "удобно",
  2: "очень удобно",
};

interface Props {
  grid: Grid;
  days: number[];
  shown: ShownEntry[][][];
  readOnly?: boolean;
  /** клетки с нарушениями черновика: «день-пара» → тексты; и элементы, из-за которых нарушения */
  bad?: Map<string, string[]>;
  badItems?: Set<number>;
  /** режим пожеланий преподавателя: значения по клеткам и изменение */
  prefs?: Record<string, number> | null;
  overrides?: Record<string, number>;
  savingPrefs?: boolean;
  onPref?: (slots: string[], value: number | null) => void;
  onMove: (entry: GridEntry, day: number, pair: number, toDay: number, toPair: number) => void;
  onUndo: (entry: GridEntry, day: number, pair: number) => void;
}

export function ScheduleGrid({ grid, days, shown, readOnly, bad, badItems, prefs, overrides, savingPrefs, onPref, onMove, onUndo }: Props) {
  const parsePref = (value: string) => value === "inherit" ? null : Number(value);
  const options = [2, 1, 0, -1, -2, -3].map((v) => (
    <option key={v} value={v}>
      {v === -3 ? PREF_LABEL[v] : `${v > 0 ? "+" : ""}${v} ${PREF_LABEL[v]}`}
    </option>
  ));
  const bulk = (caption: string, label: string, slots: string[]) =>
    prefs && onPref && (
      <select
        className="pref-select pref-bulk"
        aria-label={label}
        disabled={savingPrefs}
        title={label}
        value=""
        onChange={(e) => onPref(slots, parsePref(e.target.value))}
      >
        <option value="" disabled>{caption}</option>
        {overrides && <option value="inherit">Общая</option>}
        {options}
      </select>
    );
  const dragging = useRef<Picked | null>(null);
  const [picked, setPicked] = useState<Picked | null>(null);
  const [over, setOver] = useState<string | null>(null);

  useEffect(() => {
    const esc = (e: KeyboardEvent) => e.key === "Escape" && setPicked(null);
    window.addEventListener("keydown", esc);
    return () => window.removeEventListener("keydown", esc);
  }, []);

  const drop = (toDay: number, toPair: number, src: Picked | null) => {
    if (src) onMove(src.entry, src.day, src.pair, toDay, toPair);
    dragging.current = null;
    setPicked(null);
    setOver(null);
  };

  return (
    <div className="grid-wrap">
      <table className="grid" aria-label={`Расписание: ${grid.name}`}>
        <thead>
          <tr>
            <th className="pair-head">Пара</th>
            {grid.days.map((d, di) => (
              <th key={d} scope="col">
                {d}
                {bulk("Весь день", `${d} — все пары`, grid.rows.map((r) => `${days[di]}-${r.pair}`))}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {grid.rows.map((row, ri) => (
            <tr key={row.pair}>
              <th className="pair-head">
                <span className="pref-pair">
                  {row.pair}
                  {bulk("Все дни", `${row.pair}-я пара — все дни`, days.map((d) => `${d}-${row.pair}`))}
                </span>
                <span className="time">{row.time}</span>
              </th>
              {days.map((day, di) => {
                const id = `${day}-${row.pair}`;
                const items = shown[ri]?.[di] ?? [];
                const problems = bad?.get(id);
                const pref = prefs ? (overrides?.[id] ?? prefs[id] ?? 0) : null;
                return (
                  <td
                    key={id}
                    data-slot={id}
                    aria-label={`${grid.days[di]}, ${row.pair}-я пара${problems ? ", нарушение" : ""}`}
                    title={problems?.join("\n")}
                    className={`cell${over === id ? " over" : ""}${picked ? " target" : ""}${problems ? " bad" : ""}${
                      pref !== null ? ` pref pref${pref}` : ""
                    }`}
                    onDragOver={(e) => {
                      if (readOnly || !dragging.current) return;
                      e.preventDefault();
                      setOver(id);
                    }}
                    onDragLeave={() => setOver((o) => (o === id ? null : o))}
                    onDrop={(e) => {
                      e.preventDefault();
                      drop(day, row.pair, dragging.current);
                    }}
                    onClick={() => picked && drop(day, row.pair, picked)}
                  >
                    {pref !== null && (
                      <select
                        className="pref-select"
                        aria-label={`Пожелание: ${grid.days[di]}, ${row.pair}-я пара`}
                        value={overrides ? overrides[id] ?? "inherit" : pref}
                        disabled={!onPref || savingPrefs}
                        onClick={(e) => e.stopPropagation()}
                        onChange={(e) => onPref?.([id], parsePref(e.target.value))}
                      >
                        {overrides && <option value="inherit">Общая · {PREF_LABEL[prefs?.[id] ?? 0]}</option>}
                        {options}
                      </select>
                    )}
                    {groupBlocks(items).map((s, k) => {
                      const canMove = !readOnly && s.entry.lessons.length > 0;
                      const isBad = !!problems && s.entry.lessons.some((l) => badItems?.has(l.item_id));
                      const isPicked = !!picked && sameEntry(picked.entry, s.entry);
                      return (
                        <div
                          key={k}
                          className={`lesson${s.parts ? " block" : ""}${s.moved ? " moved" : ""}${isPicked ? " picked" : ""}${
                            isBad ? " bad" : ""
                          }`}
                          draggable={canMove}
                          role={canMove ? "button" : undefined}
                          tabIndex={canMove ? 0 : undefined}
                          aria-pressed={canMove ? isPicked : undefined}
                          title={
                            s.moved && s.from
                              ? `Перенесено с: ${grid.days[days.indexOf(s.from.day)]}, ${s.from.pair}-я пара`
                              : canMove
                                ? "Перетащите в другую клетку (или выберите и щёлкните клетку)"
                                : undefined
                          }
                          onDragStart={(e) => {
                            dragging.current = { entry: s.entry, day, pair: row.pair };
                            e.dataTransfer?.setData("text/plain", s.entry.discipline);
                          }}
                          onDragEnd={() => {
                            dragging.current = null;
                            setOver(null);
                          }}
                          onClick={(e) => {
                            if (!canMove) return;
                            e.stopPropagation();
                            setPicked(isPicked ? null : { entry: s.entry, day, pair: row.pair });
                          }}
                          onKeyDown={(e) => {
                            if (canMove && (e.key === "Enter" || e.key === " ")) {
                              e.preventDefault();
                              setPicked(isPicked ? null : { entry: s.entry, day, pair: row.pair });
                            }
                          }}
                        >
                          <div className="disc">{s.entry.discipline}</div>
                          {s.parts ? (
                            <details
                              className="parts"
                              onClick={(e) => e.stopPropagation()}
                              onKeyDown={(e) => e.stopPropagation()}
                            >
                              <summary title={s.entry.block}>
                                блок · {s.parts.length} {plural(s.parts.length, "подгруппа", "подгруппы", "подгрупп")}
                              </summary>
                              <ul>
                                {s.parts.map((p, i) => (
                                  <li key={i}>
                                    {p.marks.length > 0 && <span className="marks">{p.marks.join(" · ")}: </span>}
                                    {grid.by === "group" ? p.teachers : p.groups}
                                    {p.room && <span className="room"> · {p.room}</span>}
                                  </li>
                                ))}
                              </ul>
                            </details>
                          ) : (
                            <>
                              <div className="who">
                                {grid.by === "group" ? s.entry.teachers : s.entry.groups}
                                {s.entry.room && <span className="room"> · {s.entry.room}</span>}
                              </div>
                              {s.entry.marks.length > 0 && <div className="marks">{s.entry.marks.join(" · ")}</div>}
                            </>
                          )}
                          {s.moved && (
                            <button
                              type="button"
                              className="undo"
                              onClick={(e) => {
                                e.stopPropagation();
                                onUndo(s.entry, day, row.pair);
                              }}
                            >
                              вернуть
                            </button>
                          )}
                        </div>
                      );
                    })}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
      {picked && (
        <p className="hint" role="status">
          Выбрано «{picked.entry.discipline}». Щёлкните клетку, куда перенести, или нажмите Esc.
        </p>
      )}
    </div>
  );
}
