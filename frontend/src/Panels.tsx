// Боковые панели: черновик переносов с проверкой, ход расчёта, сравнение вариантов.
import { api } from "./api";
import { useState } from "react";
import type { CheckResult, Diff, GapConsent, Move, Run, Variant, Violation } from "./types";

const DAYS = ["", "Пн", "Вт", "Ср", "Чт", "Пт", "Сб"];
const WEEKS: Record<string, string> = { both: "каждую неделю", odd: "нечётная", even: "чётная" };
const slot = (day: number, pair: number) => `${DAYS[day] ?? day} ${pair}`;
const short = (xs: string[], n = 12) => xs.slice(0, n).join(", ") + (xs.length > n ? ` и ещё ${xs.length - n}` : "");

export function MovesPanel(props: {
  moves: Move[];
  labels: Record<number, string>;
  check: CheckResult | null;
  checking: boolean;
  checkError: string;
  canRebuild: boolean;
  busy: boolean;
  onReset: () => void;
  onRebuild: (minutes: number, variants: number) => void;
  onShowViolation?: (v: Violation) => void;
}) {
  const { moves, labels, check, checking, checkError } = props;
  const [minutes, setMinutes] = useState(5);
  const [variants, setVariants] = useState(1);
  if (!moves.length) {
    return (
      <section className="panel" aria-label="Переносы">
        <h2>Переносы</h2>
        <p className="muted">
          Перетащите пару в другую клетку — сервис сразу проверит, что получится. Вариант при этом не меняется.
        </p>
      </section>
    );
  }
  return (
    <section className="panel" aria-label="Переносы">
      <h2>Переносы ({moves.length})</h2>
      <ul className="moves">
        {moves.map((m, i) => (
          <li key={i}>
            {labels[m.item_id] ?? `занятие ${m.item_id}`}: {slot(m.day, m.pair)} → {slot(m.to_day, m.to_pair)}
            <span className="muted"> ({WEEKS[m.week]})</span>
          </li>
        ))}
      </ul>
      <div className="check" aria-live="polite">
        {checking && <p className="muted">Проверяю…</p>}
        {checkError && <p className="bad">{checkError}</p>}
        {check && !checking && (
          <>
            <p className={check.ok ? "good" : "bad"}>
              {check.ok ? "Жёстких нарушений нет." : `Нельзя: нарушений ${check.hard.length}.`}
            </p>
            <p>
              Штраф: {check.base_total} → <b>{check.total}</b>{" "}
              <span className={check.delta > 0 ? "bad" : check.delta < 0 ? "good" : "muted"}>
                ({check.delta > 0 ? "+" : ""}
                {check.delta})
              </span>
            </p>
            {check.hard.some((v) => v.slot) && <p className="muted">Клетки с нарушениями выделены в сетке красным.</p>}
            {check.hard.length > 0 && (
              <ul className="violations">
                {check.hard.slice(0, 12).map((v, i) => (
                  <li key={i}>
                    {v.slot && v.week && props.onShowViolation ? (
                      <button type="button" className="link" onClick={() => props.onShowViolation!(v)} title="Показать в сетке">
                        {v.message}
                      </button>
                    ) : (
                      v.message
                    )}
                  </li>
                ))}
              </ul>
            )}
          </>
        )}
      </div>
      <div className="actions">
        <button type="button" onClick={props.onReset} disabled={props.busy}>
          Сбросить
        </button>
      </div>
      {props.canRebuild && (
        <fieldset className="rebuild">
          <legend>Закрепить переносы и пересобрать</legend>
          <p className="muted">
            Перенесённые пары закрепляются, остальное решатель подстроит, стараясь ничего лишнего не двигать. Новый
            вариант появится рядом; текущий не изменится.
          </p>
          <label>
            Минут на вариант{" "}
            <input type="number" min={1} max={60} value={minutes} onChange={(e) => setMinutes(Number(e.target.value))} />
          </label>
          <label>
            Вариантов{" "}
            <input type="number" min={1} max={5} value={variants} onChange={(e) => setVariants(Number(e.target.value))} />
          </label>
          <button type="button" className="primary" disabled={props.busy} onClick={() => props.onRebuild(minutes, variants)}>
            Закрепить и пересобрать
          </button>
        </fieldset>
      )}
    </section>
  );
}

export function RunPanel(props: {
  run: Run;
  onStop?: () => void;
  stopping: boolean;
  onOpen: (variantId: number) => void;
  onCompare: (variantId: number, against: number) => void;
}) {
  const { run } = props;
  const active = run.status === "queued" || run.status === "running";
  const p = run.progress || {};
  return (
    <section className="panel" aria-label="Расчёт">
      <h2>Расчёт №{run.id}</h2>
      <p aria-live="polite">
        <b>{run.status_label}</b>
        {run.status === "running" && p.variant ? ` — вариант ${p.variant} из ${p.of}` : ""}
        {run.status === "running" && p.objective != null ? `, штраф ≈ ${Math.round(p.objective)}` : ""}
        {run.cancel_requested && active ? " (остановка запрошена)" : ""}
      </p>
      {run.status === "queued" && <p className="muted">Ждёт обработчик расчётов на сервере.</p>}
      {run.message && <p className={run.status === "failed" ? "bad" : "muted"}>{run.message}</p>}
      {active && props.onStop && (
        <button type="button" onClick={props.onStop} disabled={props.stopping || run.cancel_requested}>
          Остановить и сохранить найденное
        </button>
      )}
      {run.variant_ids.length > 0 && (
        <ul className="moves">
          {run.variant_ids.map((id) => (
            <li key={id}>
              Вариант {id}{" "}
              <button type="button" onClick={() => props.onOpen(id)}>
                открыть
              </button>{" "}
              {run.reference_variant_id && (
                <button type="button" onClick={() => props.onCompare(id, run.reference_variant_id!)}>
                  что изменилось
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

export function DiffPanel(props: {
  variants: Variant[];
  variantId: number;
  diff: Diff | null;
  error: string;
  onCompare: (variantId: number, against: number) => void;
}) {
  const { diff, variants, variantId } = props;
  const others = variants.filter((v) => v.id !== variantId);
  const [against, setAgainst] = useState<number | "">("");
  return (
    <section className="panel" aria-label="Сравнение">
      <h2>Сравнение</h2>
      <label>
        С вариантом{" "}
        <select value={against} onChange={(e) => setAgainst(e.target.value ? Number(e.target.value) : "")}>
          <option value="">— выберите —</option>
          {others.map((v) => (
            <option key={v.id} value={v.id}>
              {v.name}
              {v.status === "approved" ? " (утверждён)" : ""}
            </option>
          ))}
        </select>
      </label>{" "}
      <button type="button" disabled={against === ""} onClick={() => against !== "" && props.onCompare(variantId, against)}>
        Сравнить
      </button>
      {props.error && <p className="bad">{props.error}</p>}
      {diff && diff.variant_id === variantId && (
        <div className="diff">
          {diff.changes.length === 0 ? (
            <p>Варианты совпадают.</p>
          ) : (
            <>
              <p>
                Перенесено занятий: <b>{diff.moved}</b>, сменили аудиторию: <b>{diff.room_changed}</b>
                <span className="muted"> (по неделям)</span>
              </p>
              <p>
                Группы ({diff.affected_groups.length}): {short(diff.affected_groups)}
              </p>
              <p>
                Преподаватели ({diff.affected_teachers.length}): {short(diff.affected_teachers)}
              </p>
              <ul className="changes" aria-label="Изменения">
                {diff.changes.slice(0, 40).map((c) => (
                  <li key={c.item_id}>
                    <b>{c.discipline}</b> ({c.groups.join(", ")}) — {c.kind}
                    <div className="muted">было: {c.before.map((x) => x.label).join("; ") || "—"}</div>
                    <div>стало: {c.after.map((x) => x.label).join("; ") || "—"}</div>
                  </li>
                ))}
              </ul>
              {diff.changes.length > 40 && <p className="muted">… и ещё {diff.changes.length - 40}</p>}
            </>
          )}
        </div>
      )}
    </section>
  );
}

function ConsentDetails({ consent }: { consent: GapConsent }) {
  if (consent.status !== "granted") {
    return <div className="bad">{consent.status === "revoked" ? "Согласие отозвано" : "Нет согласия"} · утверждение заблокировано</div>;
  }
  const limits = [["Минут", consent.minutes], ["Окон за день", consent.day], ["Окон за неделю", consent.week]] as const;
  return <div>Согласие действует
    {limits.map(([label, bound]) => <div key={label} className={bound.excess ? "bad" : "muted"}>
      {label} до {bound.maximum}
      {bound.target !== bound.maximum && ` (цель ${bound.target})`}
      {bound.excess > 0 && `, превышение на ${bound.excess}`}
    </div>)}
  </div>;
}

export function GapPanel({ variantId, draft, check }: { variantId: number; draft: boolean; check: CheckResult | null }) {
  const [base, setBase] = useState<CheckResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [query, setQuery] = useState("");
  const result = draft ? check : loading ? null : base;
  const rows = result?.gaps;
  const blockers = result?.hard.filter(v => v.code.startsWith("teacher_gap_")) ?? [];
  const preferences = result?.warnings.filter(v => v.code.startsWith("teacher_gap_")) ?? [];
  const filtered = rows?.filter(g => g.name.toLowerCase().includes(query.trim().toLowerCase()));
  async function load() {
    setLoading(true);
    setError("");
    try {
      setBase(await api.check(variantId, []));
    } catch (e) {
      setBase(null);
      setError(String(e));
    } finally {
      setLoading(false);
    }
  }
  return (
    <section className="panel" aria-label="Окна и отступления">
      <details>
        <summary>Отступления{draft ? " после переносов" : ""}</summary>
        {!draft && <button type="button" disabled={loading} onClick={load}>
          {base ? "Обновить отступления" : "Проверить отступления"}
        </button>}
        {!draft && error && <p role="alert">{error}</p>}
        {result && <>
          <p><strong className={result.ok ? "" : "bad"}>
            {result.ok ? "Жёстких нарушений нет" : "Утверждение заблокировано"}
          </strong></p>
          {!result.ok && <ul>{result.hard.map((v, i) => <li key={i}>Причина — {v.message}</li>)}</ul>}
          {result.departures.length === 0 && <p>Использованных отступлений нет.</p>}
          <ol style={{ maxHeight: "24rem", overflowY: "auto" }}>
            {result.departures.map((d, i) => <li key={i}>
              <strong>{d.name}</strong> · неделя {d.week}{d.day !== null && `, ${DAYS[d.day]}`}
              <div>{d.slots.map(s => {
                const [day, pair] = s.split("-").map(Number);
                return `${DAYS[day]}, ${pair}-я пара`;
              }).join(", ") || "Нет пар"}</div>
              <div>{d.label} · исходно {d.baseline}, предел сценария {d.limit}, факт {d.actual}</div>
              <div className={["blocked", "missing", "revoked"].includes(d.status) ? "bad" : "muted"}>{d.reason}</div>
            </li>)}
          </ol>
        </>}
      </details>
      <details>
        <summary>Окна{draft ? " после переносов" : ""}</summary>
        {!draft && <button type="button" disabled={loading} onClick={load}>{base ? "Обновить проверку" : "Показать окна"}</button>}
        {blockers.length > 0 && <div className="bad">
          <strong>Окна препятствуют утверждению</strong>
          <ul>{blockers.map((v, i) => <li key={i}>{v.message}</li>)}</ul>
        </div>}
        {preferences.length > 0 && <details>
          <summary>Превышены пожелания в пределах согласия ({preferences.length})</summary>
          <ul>{preferences.map((v, i) => <li key={i}>{v.message}</li>)}</ul>
        </details>}
        {!draft && error && <p role="alert">{error}</p>}
        {filtered && <>
          <p className="muted">По одной неделе каждой чётности за период. Обед входит во время ожидания.</p>
          <label>Группа или преподаватель <input value={query} onChange={e => setQuery(e.target.value)} /></label>
          <p>Найдено окон в срезах — {filtered.length}</p>
          <ol style={{ maxHeight: "22rem", overflowY: "auto" }}>
            {filtered.map((g, i) => <li key={i}>
              <strong>{g.name}</strong> · неделя {g.week_number} ({WEEKS[g.parity]}), {DAYS[g.day]},
              между парами {g.after_pair} и {g.before_pair} — {g.minutes} мин
              {g.lunch_minutes > 0 && ` (включая обед ${g.lunch_minutes} мин)`}
              <div className="muted">За день — {g.day_count}, за неделю — {g.week_count}</div>
              {g.consent && <ConsentDetails consent={g.consent} />}
            </li>)}
          </ol>
        </>}
      </details>
    </section>
  );
}
