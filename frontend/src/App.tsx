import {RoomRules} from "./RoomRules";
import { Calculation } from "./Calculation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ApiError, api } from "./api";
import { addMove, applyMoves, undoMove } from "./moves";
import { GapPanel, DiffPanel, MovesPanel, RunPanel } from "./Panels";
import { ScheduleGrid } from "./ScheduleGrid";
import type {
  CheckResult,
  Diff,
  Entity,
  Grid,
  GridEntry,
  Me,
  Move,
  Prefs,
  Run,
  Semester,
  Variant,
  Violation,
  Week,
  Who,
} from "./types";

type EntitySelection = { variantId: number; by: Who; options: Entity[]; key: string };

const WHO: Record<Who, string> = { group: "Группа", teacher: "Преподаватель", room: "Аудитория" };

const msg = (e: unknown) => (e instanceof Error ? e.message : String(e));

export default function App({ pollMs = 3000 }: { pollMs?: number }) {
  const initial = useMemo(() => new URLSearchParams(window.location.search), []);
  const [me, setMe] = useState<Me | null>(null);
  const [needLogin, setNeedLogin] = useState(false);
  const [error, setError] = useState("");

  const [semesters, setSemesters] = useState<Semester[]>([]);
  const [semId, setSemId] = useState<number | null>(Number(initial.get("semester")) || null);
  const [variants, setVariants] = useState<Variant[]>([]);
  const [variantId, setVariantId] = useState<number | null>(Number(initial.get("variant")) || null);
  const [by, setBy] = useState<Who>("group");
  const [entitySelection, setEntitySelection] = useState<EntitySelection | null>(null);
  const selection = entitySelection?.variantId === variantId && entitySelection.by === by ? entitySelection : null;
  const key = selection?.key ?? "";
  const [weekNumber, setWeekNumber] = useState("");
  const [week, setWeek] = useState<Week>("odd");
  const [grid, setGrid] = useState<Grid | null>(null);

  const [moves, setMoves] = useState<Move[]>([]);
  const [labels, setLabels] = useState<Record<number, string>>({});
  const [check, setCheck] = useState<CheckResult | null>(null);
  const [checking, setChecking] = useState(false);
  const [checkError, setCheckError] = useState("");
  const [busy, setBusy] = useState(false);

  const [wishes, setWishes] = useState(false);
  const prefVersion = useRef(0);
  const [savingPrefs, setSavingPrefs] = useState(false);
  const [prefs, setPrefs] = useState<Prefs | null>(null);
  const [byParity, setByParity] = useState(false);
  const prefWeek = byParity && grid ? grid.week : "both";
  const [notice, setNotice] = useState("");

  const [run, setRun] = useState<Run | null>(null);
  const [stopping, setStopping] = useState<number | null>(null);
  const [diff, setDiff] = useState<Diff | null>(null);
  const [diffError, setDiffError] = useState("");

  const sem = semesters.find((s) => s.id === semId) ?? null;
  const can = (p: string) => !!me?.permissions.includes(`timetable.${p}`);

  const fail = useCallback((e: unknown) => {
    if (e instanceof ApiError && e.status === 401) setNeedLogin(true);
    else setError(msg(e));
  }, []);

  // начало: кто я и семестры
  useEffect(() => {
    Promise.all([api.me(), api.semesters()])
      .then(([m, ss]) => {
        setMe(m);
        setSemesters(ss);
        setSemId((cur) => (cur && ss.some((s) => s.id === cur) ? cur : (ss[0]?.id ?? null)));
      })
      .catch(fail);
  }, [fail]);

  const loadVariants = useCallback(
    (id: number, pick?: number) =>
      api.variants(id).then((vs) => {
        setVariants(vs);
        setVariantId((cur) => {
          const want = pick ?? cur;
          if (want && vs.some((v) => v.id === want)) return want;
          return (vs.find((v) => v.status === "approved") ?? vs[0])?.id ?? null;
        });
      }),
    [],
  );

  useEffect(() => {
    if (semId) loadVariants(semId).catch(fail);
  }, [semId, loadVariants, fail]);

  // новый вариант или сетка — черновик переносов к нему не относится
  useEffect(() => {
    setMoves([]);
    setCheck(null);
  }, [variantId]);

  useEffect(() => {
    if (!variantId) return;
    let current = true;
    api
      .entities(variantId, by)
      .then((options) => {
        if (!current) return;
        setEntitySelection((previous) => ({
          variantId,
          by,
          options,
          key: previous?.by === by && options.some((entity) => entity.id === previous.key)
            ? previous.key
            : (options[0]?.id ?? ""),
        }));
      })
      .catch((error) => { if (current) fail(error); });
    return () => { current = false; };
  }, [variantId, by, fail]);

  useEffect(() => {
    if (!variantId || !key) return setGrid(null);
    let current = true;
    setGrid(null);
    api.grid(variantId, by, key, week, Number(weekNumber) || undefined)
      .then((result) => { if (current) setGrid(result); })
      .catch((error) => { if (current) fail(error); });
    return () => { current = false; };
  }, [variantId, by, key, week, weekNumber, fail]);

  // пожелания преподавателя (режим «Пожелания» в сетке преподавателя)
  const showWishes = wishes && by === "teacher" && !!key;
  useEffect(() => {
    prefVersion.current++;
    setSavingPrefs(false);
    setPrefs(null);
    if (!showWishes || !semId) return;
    let current = true;
    api
      .prefs(semId, Number(key))
      .then((p) => { if (current) setPrefs(p); })
      .catch((error) => { if (current) fail(error); });
    return () => { current = false; };
  }, [showWishes, semId, key, fail]);

  const setPref = async (slots: string[], value: number | null) => {
    if (!semId || savingPrefs) return;
    const version = prefVersion.current;
    setSavingPrefs(true);
    try {
      const changes = value === null ? { reset: slots } : { set: Object.fromEntries(slots.map((s) => [s, value])) };
      const result = await api.setPrefs(semId, Number(key), prefWeek === "both" ? changes : { ...changes, week: prefWeek });
      if (version !== prefVersion.current) return;
      setPrefs(result);
      setNotice("Пожелание сохранено — оно учтётся при следующем расчёте.");
    } catch (error) {
      if (version === prefVersion.current) fail(error);
    } finally {
      if (version === prefVersion.current) setSavingPrefs(false);
    }
  };

  const approve = async () => {
    const v = variants.find((x) => x.id === variantId);
    if (!v || !semId) return;
    if (!window.confirm(`Утвердить «${v.name}»? Преподаватели увидят это расписание, прежний утверждённый станет черновиком.`))
      return;
    try {
      await api.approve(v.id);
      await loadVariants(semId, v.id);
      setNotice(`Вариант «${v.name}» утверждён.`);
    } catch (e) {
      fail(e);
    }
  };

  // мгновенная проверка черновика независимым валидатором
  const checkSeq = useRef(0);
  useEffect(() => {
    if (!variantId || !moves.length) {
      setCheck(null);
      setCheckError("");
      return;
    }
    const seq = ++checkSeq.current;
    setChecking(true);
    api
      .check(variantId, moves)
      .then((r) => seq === checkSeq.current && (setCheck(r), setCheckError("")))
      .catch((e) => seq === checkSeq.current && setCheckError(msg(e)))
      .finally(() => seq === checkSeq.current && setChecking(false));
  }, [variantId, moves]);

  // ход расчёта
  useEffect(() => {
    if (!run || run.semester_id !== semId || stopping === run.id || !["queued", "running"].includes(run.status)) return;
    let current = true;
    const t = setTimeout(() => {
      api
        .run(run.id)
        .then((r) => {
          if (!current) return;
          setRun(r);
          if (!["queued", "running"].includes(r.status)) loadVariants(r.semester_id).catch(fail);
        })
        .catch(e => { if (current) fail(e); });
    }, pollMs);
    return () => { current = false; clearTimeout(t); };
  }, [run, pollMs, semId, loadVariants, fail, stopping]);

  async function stopRun(target: Run) {
    setStopping(target.id);
    try {
      const updated = await api.cancelRun(target.id);
      setRun(previous => previous?.id === target.id ? updated : previous);
    } catch (e) {
      fail(e);
    } finally {
      setStopping(null);
    }
  }

  const onMove = (entry: GridEntry, day: number, pair: number, toDay: number, toPair: number) => {
    setLabels((l) => ({ ...l, ...Object.fromEntries(entry.lessons.map((x) => [x.item_id, entry.discipline])) }));
    setMoves((ms) => addMove(ms, entry, day, pair, toDay, toPair));
  };

  const rebuild = async (minutes: number, nvariants: number) => {
    if (!semId || !variantId) return;
    setBusy(true);
    setError("");
    try {
      const r = await api.rebuild(variantId, {
        moves,
        time_limit_s: Math.round(minutes * 60),
        variants: nvariants,
      });
      setRun(r);
      setMoves([]);
    } catch (e) {
      if (e instanceof ApiError && e.status === 409 && e.body.active_run_id) {
        setError(`${e.message} (расчёт №${e.body.active_run_id})`);
        api.run(Number(e.body.active_run_id)).then(setRun).catch(fail);
      } else fail(e);
    } finally {
      setBusy(false);
    }
  };

  const compare = (vid: number, against: number) => {
    setDiffError("");
    setVariantId(vid);
    api
      .diff(vid, against)
      .then(setDiff)
      .catch((e) => setDiffError(msg(e)));
  };

  if (needLogin) {
    return (
      <main className="app narrow">
        <h1>Нужно войти</h1>
        <p>
          <a href={`/admin/login/?next=${encodeURIComponent("/app/" + window.location.search)}`}>Войдите в админку</a>{" "}
          под учётной записью диспетчера и вернитесь сюда.
        </p>
      </main>
    );
  }

  const variant = variants.find((v) => v.id === variantId) ?? null;
  const runPanel = run && run.semester_id === semId && (
    <RunPanel
      run={run}
      onStop={can("change_solverun") ? () => void stopRun(run) : undefined}
      stopping={stopping === run.id}
      onOpen={setVariantId}
      onCompare={compare}
    />
  );
  const shown = grid && sem ? applyMoves(grid, sem.days, weekNumber ? [] : moves) : [];
  // нарушения черновика, видимые на этой неделе: клетка → тексты; элементы, из-за которых нарушения
  const visible = (weekNumber ? [] : check?.hard ?? []).filter((v) => v.slot && (!v.week || v.week === week));
  const bad = new Map<string, string[]>();
  for (const v of visible) bad.set(v.slot!, [...(bad.get(v.slot!) ?? []), v.message]);
  const badItems = new Set(visible.flatMap((v) => v.items));
  const showViolation = (v: Violation) => v.week && v.week !== week && setWeek(v.week);

  return (
    <div className="app">
      <header className="top">
        <h1>Расписание</h1>
        <label>
          Семестр{" "}
          <select value={semId ?? ""} onChange={(e) => setSemId(Number(e.target.value))}>
            {semesters.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}
              </option>
            ))}
          </select>
        </label>
        <label>
          Вариант{" "}
          <select value={variantId ?? ""} onChange={(e) => setVariantId(Number(e.target.value))}>
            {variants.map((v) => (
              <option key={v.id} value={v.id}>
                {v.name} · штраф {v.total ?? "—"}
                {v.status === "approved" ? " · утверждён" : ""}
              </option>
            ))}
          </select>
        </label>
        {variant?.status === "approved" && <span className="approved">✓ утверждён</span>}
        {variant?.status === "draft" && can("change_schedulevariant") && (
          <button type="button" onClick={approve} disabled={moves.length > 0} title={moves.length ? "Сначала разберитесь с переносами" : undefined}>
            Утвердить
          </button>
        )}
        <span className="me">
          {me ? `${me.name} · версия ${me.version}` : ""} · <a href="/admin/">админка</a>
        </span>
      </header>

      {error && (
        <p className="error" role="alert">
          {error}{" "}
          <button type="button" onClick={() => setError("")}>
            ×
          </button>
        </p>
      )}
      {notice && (
        <p className="notice" role="status">
          {notice}{" "}
          <button type="button" onClick={() => setNotice("")} aria-label="Закрыть">
            ×
          </button>
        </p>
      )}
      {semesters.length === 0 && me && <p>Семестров пока нет — заведите их в админке.</p>}
      {sem && can("view_workloaditem") && can("view_room") && <RoomRules key={"rooms-" + sem.id} semester={sem.id}
        editable={can("change_workloaditem") && sem.status !== "archived"} fail={fail} />}
      {sem && can("add_solverun") && (
        <Calculation key={sem.id} semester={sem.id} selected={variant?.semester_id === sem.id ? variant.id : null}
          run={run?.semester_id === sem.id ? run : null} onRun={setRun} fail={fail} />
      )}
      {sem && variants.length === 0 && (
        <p>
          У семестра ещё нет вариантов расписания. Первый расчёт можно запустить в расширенных настройках или в админке.
        </p>
      )}

      {!variant && runPanel}
      {variant && (
        <div className="layout">
          <main>
            <div className="toolbar">
              <div role="group" aria-label="Чьё расписание" className="seg">
                {(Object.keys(WHO) as Who[]).map((w) => (
                  <button key={w} type="button" aria-pressed={by === w} onClick={() => setBy(w)}>
                    {WHO[w]}
                  </button>
                ))}
              </div>
              <select
                aria-label={WHO[by]}
                value={key}
                disabled={!selection?.options.length}
                onChange={(e) => selection && setEntitySelection({ ...selection, key: e.target.value })}
              >
                {selection?.options.map((e) => (
                  <option key={e.id} value={e.id}>
                    {e.name}
                  </option>
                ))}
              </select>
              {by === "teacher" && (
                <button
                  type="button"
                  aria-pressed={wishes}
                  onClick={() => setWishes((w) => !w)}
                  title="Показать пожелания преподавателя по клеткам и изменить их"
                >
                  Пожелания
                </button>
              )}
              {showWishes && grid && (
                <label>
                  <input type="checkbox" checked={byParity} onChange={(e) => setByParity(e.target.checked)} />
                  Только {grid.week === "odd" ? "нечётная" : "чётная"} неделя
                </label>
              )}
              <label>
                Учебная неделя
                <input
                  type="number"
                  min="1"
                  max="32767"
                  placeholder="№ от начала"
                  value={weekNumber}
                  onChange={(e) => setWeekNumber(e.target.validity.valid ? e.target.value : "")}
                />
              </label>
              <div role="group" aria-label="Неделя" className="seg">
                <button type="button" disabled={!!weekNumber} aria-pressed={(weekNumber ? grid?.week : week) === "odd"} onClick={() => setWeek("odd")}>
                  нечётная
                </button>
                <button type="button" disabled={!!weekNumber} aria-pressed={(weekNumber ? grid?.week : week) === "even"} onClick={() => setWeek("even")}>
                  чётная
                </button>
              </div>
            </div>
            {grid && sem && key && grid.by === by && grid.key === key && (
              <ScheduleGrid
                grid={grid}
                days={sem.days}
                shown={shown}
                readOnly={busy || showWishes || !!weekNumber}
                bad={bad}
                badItems={badItems}
                prefs={showWishes && prefs ? prefs.prefs : null}
                overrides={prefWeek === "both" ? undefined : (prefWeek === "odd" ? prefs?.odd_prefs : prefs?.even_prefs) ?? {}}
                onPref={can("change_teacheravailability") ? setPref : undefined}
                savingPrefs={savingPrefs}
                onMove={onMove}
                onUndo={(entry, day, pair) => setMoves((ms) => undoMove(ms, entry, day, pair))}
              />
            )}
          </main>
          <aside>
            <GapPanel key={variant.id} variantId={variant.id} draft={moves.length > 0} check={checking || checkError ? null : check} />
            <MovesPanel
              moves={moves}
              labels={labels}
              check={check}
              checking={checking}
              checkError={checkError}
              canRebuild={can("add_pin") && can("change_pin") && can("delete_pin") && can("add_solverun")}
              busy={busy}
              onReset={() => setMoves([])}
              onRebuild={rebuild}
              onShowViolation={showViolation}
            />
            {runPanel}
            <DiffPanel variants={variants} variantId={variant.id} diff={diff} error={diffError} onCompare={compare} />
          </aside>
        </div>
      )}
    </div>
  );
}
