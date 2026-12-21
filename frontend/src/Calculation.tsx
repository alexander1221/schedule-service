import { useEffect, useRef, useState } from "react";
import { SettingsPreview } from "./SettingsPreview";
import { Priorities } from "./Priorities";
import type { Optimization, RunPreview } from "./types";
import { api } from "./api";
import { TeacherLimits, RuleLookup, allowanceSummary, departureNames, isGapRule } from "./TeacherLimits";
import type { TeacherAllowance, Run, Scenario, ScenarioHistory } from "./types";

type Props = {
  semester: number;
  selected: number | null;
  run: Run | null;
  onRun: (r: Run) => void;
  fail: (e: unknown) => void;
};

export function Calculation({ semester, selected, run, onRun, fail }: Props) {
  const [teachers, setTeachers] = useState<{ id: number; name: string }[]>([]);
  const [limits, setLimits] = useState<TeacherAllowance[]>([]);
  const [allow, setAllow] = useState(false);
  const [pending, setPending] = useState(false);
  const [list, setList] = useState<Scenario[] | null>(null);
  const [current, setCurrent] = useState<ScenarioHistory | null>(null);
  const [dirty, setDirty] = useState(false);
  const [formVersion, setFormVersion] = useState(0);
  const settings = current?.options;
  const [preview, setPreview] = useState<RunPreview | null>(null);
  const [optimization, setOptimization] = useState<Optimization | null>(null);
  const [slotCriteria, setSlotCriteria] = useState<string[]>([]);
  const [weights, setWeights] = useState<Record<string, number>>({});
  const [groups, setGroups] = useState<NonNullable<RunPreview["scope"]>["groups"] | null>(null);
  const [criteria, setCriteria] = useState<Record<string, string>>({});
  const [baseWeights, setBaseWeights] = useState<Record<string, number>>({});
  const generation = useRef(0);

  function invalidatePreview() {
    generation.current++;
    setPreview(null);
  }

  function changed() {
    invalidatePreview();
    setDirty(true);
  }

  useEffect(() => {
    // При смене варианта флажок пересборки сбрасывается вместе с полем формы.
    if (!current) invalidatePreview();
  }, [selected, current]);

  async function manage(action: () => Promise<void>) {
    setPending(true);
    try {
      await action();
    } catch (error) {
      fail(error);
    } finally {
      setPending(false);
    }
  }

  async function openScenario(id: number) {
    const item = id ? await api.scenario(id) : null;
    if (item && item.semester_id !== semester) throw new Error("Сценарий другого семестра");
    if (item?.options.visit_allowance || item?.options.teacher_allowances?.length) setTeachers(await api.teachers(semester));
    restoreForm(item);
  }

  function restoreForm(item: ScenarioHistory | null) {
    invalidatePreview();
    // Заново создаём поля с defaultValue даже при той же редакции сценария.
    setFormVersion(version => version + 1);
    setLimits(item?.options.teacher_allowances ?? []);
    setAllow(Boolean(item?.options.visit_allowance));
    setBaseWeights({});
    setOptimization(item?.options.optimization ?? null);
    setWeights(item?.options.weight_overrides ?? {});
    setCurrent(item);
    setDirty(false);
  }

  const rule = run?.visit_allowance;

  async function submit(request: Promise<Run>) {
    setPending(true);
    try {
      const result = await request;
      if (result.semester_id !== semester) throw new Error("Выберите семестр этого расчёта");
      onRun(result);
    } catch (e) {
      fail(e);
    } finally {
      setPending(false);
    }
  }

  return (
    <details className="panel calculation">
      <summary>Расширенные настройки расчёта</summary>
      <RuleLookup key={semester} semester={semester} />
      <div className="scenario-actions">
        <button disabled={pending} onClick={() => void manage(async () => setList(await api.scenarios(semester)))}>
          Сценарии семестра
        </button>
        {list && <label>Открыть сценарий <select disabled={pending} value={current?.id ?? ""}
          onChange={e => void manage(() => openScenario(Number(e.target.value)))}>
          <option value="">Новые настройки</option>
          {list.map(item => <option key={item.id} value={item.id}>№{item.id} · {item.name}</option>)}
        </select></label>}
        {list?.length === 0 && <span>Сохранённых сценариев пока нет</span>}
      </div>
      {current && <section>
        <h3>{current.name} · №{current.id} · редакция {current.revision}</h3>
        {current.parent_id && <p>Копия сценария №{current.parent_id}</p>}
        {current.source_changed && <p role="status">Данные семестра изменились после создания сценария. Следующий запуск использует текущие данные.</p>}
        <button disabled={pending || dirty} onClick={() => void manage(async () => {
          onRun(await api.startScenario(current.id));
          await openScenario(current.id);
        })}>Запустить сохранённый сценарий</button>
        {dirty && <span> Сохраните изменения или создайте копию перед запуском.</span>}
        <details>
          <summary>История запусков ({current.runs.length})</summary>
          <button disabled={pending || dirty} onClick={() => void manage(() => openScenario(current.id))}>Обновить историю</button>
          {current.runs.map(r => <p key={r.id}>
            <button disabled={pending} onClick={() => void submit(api.run(r.id))}>Расчёт №{r.id}</button>
            {" "}· {r.diagnosis?.label || r.status_label} · редакция {r.scenario_revision} · {new Date(r.created_at!).toLocaleString("ru-RU")} · {r.solver_version}
            {current.changed_run_ids.includes(r.id) && " · данные семестра изменились"}
            {r.variant_ids.length > 0 && " · варианты " + r.variant_ids.join(", ")}
          </p>)}
        </details>
      </section>}
      <form key={"settings-" + formVersion} onChange={changed} onSubmit={(event) => {
        event.preventDefault();
        const data = new FormData(event.currentTarget);
        const options = Object.fromEntries(
          ["preset_id", "workers", "seed", "min_diff"].filter(key => data.get(key)).map(key => [key, Number(data.get(key))])
        );
        const action = (event.nativeEvent as SubmitEvent).submitter?.getAttribute("value");
        const values = {
          ...options,
          ...((optimization || settings?.optimization) && {optimization}),
          ...((Object.keys(weights).length || Object.keys(settings?.weight_overrides ?? {}).length)
            ? { weight_overrides: weights } : {}),
          ...((current || limits.length > 0) && {teacher_allowances: limits.map(a => ({...a, department:a.department?.trim() || null}))}),
          ...(data.get("name_prefix") && { name_prefix: data.get("name_prefix") }),
          reference_variant_id: current ? Number(data.get("ref")) || null : selected && data.has("reference") ? selected : null,
          ...(data.get("seconds") && { time_limit_s: Number(data.get("seconds")) }),
          ...(data.get("count") && { variants: Number(data.get("count")) }),
          ...(allow && { visit_allowance: {
            teacher_id: data.get("teacher"), from_week: Number(data.get("week")), minimum: 1,
          } }),
        };
        if (action === "preview") {
          invalidatePreview();
          const version = generation.current;
          void manage(async () => {
            const result = await api.preview(semester, values);
            if (version === generation.current) {
              if (result.scope) setGroups(result.scope.groups);
              setCriteria(result.labels);
              setSlotCriteria(result.slot_criteria);
              setBaseWeights(result.base_weights);
              setPreview(result);
            }
          });
        } else if (action === "save" || action === "copy") {
          const name = String(data.get("scenarioName")).trim();
          if (!name) return fail(new Error("Введите название сценария"));
          void manage(async () => {
            const body = { name, options: {
              ...(current && { visit_allowance: null, workers: null, preset_id: null }), ...values,
            }};
            const saved = current && action === "save"
              ? await api.editScenario(current.id, body)
              : await api.createScenario(semester, { ...body, parent_id: current?.id ?? null });
            setList(await api.scenarios(semester));
            await openScenario(saved.id);
          });
        } else if (!current) {
          void submit(api.calculate(semester, values));
        }
      }}>
        {current ? <label>Номер эталона (пусто для нового расчёта) <input type="number" min={1} name="ref" defaultValue={settings?.reference_variant_id ?? ""} /></label>
          : <label><input key={selected} type="checkbox" name="reference" disabled={!selected} /> Пересобрать от выбранного варианта {selected}</label>}
        <label>Секунд на вариант <input name="seconds" defaultValue={settings?.time_limit_s ?? ""} required={!!current} type="number" min={10} max={7200} placeholder="По умолчанию" /></label>
        <label>Число вариантов <input name="count" defaultValue={settings?.variants ?? ""} required={!!current} type="number" min={1} max={10} placeholder="По умолчанию" /></label>
        <details>
          <summary>Профиль и параметры поиска</summary>
          <label>Номер профиля <input type="number" name="preset_id" onChange={() => setBaseWeights({})} defaultValue={settings?.preset_id ?? ""} min={1} /></label>
          <label>Ядер <input type="number" name="workers" defaultValue={settings?.workers ?? ""} min={1} /></label>
          <label>Начальное число (seed) <input type="number" name="seed" defaultValue={settings?.seed ?? ""} required={!!current} /></label>
          <label>Минимум отличий <input type="number" name="min_diff" defaultValue={settings?.min_diff ?? ""} required={!!current} min={0} /></label>
          <label>Название <input name="name_prefix" defaultValue={settings?.name_prefix ?? ""} required={!!current} maxLength={80} /></label>
        </details>
        <Priorities value={optimization} labels={criteria} criteria={slotCriteria} pending={pending}
          update={next => { setOptimization(next); changed(); }} />
        <details className="manual-weights">
          <summary>Ручные веса ({Object.keys(weights).length})</summary>
          <p>Пустое поле берёт вес из профиля. Целое число от 0 до 10 000. При нуле критерий не влияет на сумму. При смене профиля ручные веса сохраняются.</p>
          <button value="preview" disabled={pending}>Загрузить критерии и проверить веса</button>
          <button type="button" disabled={!Object.keys(weights).length} onClick={() => {
            setWeights({});
            changed();
          }}>Сбросить все веса</button>
          <div className="weight-fields">
            {Object.keys({...criteria, ...weights}).map(key => (
              <label key={key}>{criteria[key] ?? key}
                <input type="number" min={0} max={10000} step={1} placeholder="Из профиля"
                  value={weights[key] ?? ""} onChange={event => {
                    const next = {...weights};
                    if (event.target.value === "") delete next[key];
                    else next[key] = Number(event.target.value);
                    setWeights(next);
                  }} />
                {baseWeights[key] !== undefined && <small>В профиле {baseWeights[key]}</small>}
              </label>
            ))}
          </div>
        </details>
        <label><input type="checkbox" disabled={limits.length > 0} checked={allow} onChange={(e) => {
          setAllow(e.target.checked);
          if (e.target.checked) api.teachers(semester).then(setTeachers).catch(fail);
        }} /> Разрешить одну пару на площадке вместо двух</label>
        {allow && <>
          <label>Кому <select aria-label="Кому" name="teacher" required defaultValue={settings?.visit_allowance?.teacher_id ?? ""}>
            <option value="">Выберите преподавателя</option>
            {teachers.map(t => <option key={t.id} value={t.id}>{t.name} · №{t.id}</option>)}
          </select></label>
          <label>С недели <input name="week" type="number" min={3} defaultValue={settings?.visit_allowance?.from_week ?? 13} required /></label>
          <small>Только для общего обязательного минимума. Личные правила и запреты сохраняются.</small>
        </>}
        {!allow && <TeacherLimits rules={limits} teachers={teachers} groups={groups}
          loadGroups={() => void manage(async () => {
            const {scope} = await api.preview(semester, {});
            if (!scope) throw new Error("Недостаточно прав для просмотра групп и курсов");
            setGroups(scope.groups);
          })}
          loadTeachers={() => api.teachers(semester).then(setTeachers).catch(fail)}
          update={items => { setLimits(items); changed(); }} />}
        {!current && !limits.some(a => isGapRule(a.rule)) && <button disabled={pending}>{allow || limits.length ? "Запустить с уступкой" : "Запустить строгий расчёт"}</button>}
        <label>Название сценария <input name="scenarioName" maxLength={100} defaultValue={current?.name} /></label>
        <button value="save" disabled={pending}>{current ? "Сохранить изменения" : "Сохранить сценарий"}</button>
        <button value="preview" disabled={pending}>Проверить настройки</button>
        {current && <button value="copy" disabled={pending}>Сохранить копию</button>}
        <button type="button" disabled={pending || !dirty} onClick={() => restoreForm(current)}>
          {current ? "Вернуть редакцию №" + current.revision : "Сбросить настройки"}
        </button>
      </form>
      {preview && <SettingsPreview data={preview} saved={settings} />}
      <form onSubmit={(event) => {
        event.preventDefault();
        void submit(api.run(Number(new FormData(event.currentTarget).get("id"))));
      }}>
        <label>Номер расчёта <input type="number" name="id" min={1} required /></label>
        <button disabled={pending}>Открыть расчёт</button>
      </form>
      {run && <div aria-live="polite">
        {run.scenario_id && <p>Сценарий №{run.scenario_id} · редакция {run.scenario_revision} · {run.solver_version}</p>}
        Расчёт №{run.id} · {run.status_label} · {run.variants_requested} × {run.time_limit_s} с
        <p>{run.reference_variant_id ? "От варианта №" + run.reference_variant_id : "Новый расчёт"} · {rule
          ? `Преподаватель №${rule.teacher_id}, с недели ${rule.from_week} разрешена 1 пара вместо 2`
          : run.teacher_allowances?.length ? "Индивидуальные отступления" : "Строгий режим"}</p>
        {run.teacher_allowances?.map((a,i) => <p key={i}>{allowanceSummary(a)}</p>)}
        <p>Профиль {run.preset_id ?? "стандартный"}, ядер {run.workers}, seed {run.seed},
          минимум отличий {run.min_diff}, название «{run.name_prefix}»</p>
        {run.diagnosis?.label && <h3>{run.diagnosis.label}</h3>}
        {run.message && <p style={{whiteSpace: "pre-line"}}>{run.message}</p>}
        {run.diagnosis?.proposals?.map((proposal, index) => (
          <section key={run.id + "-" + index}>
            <strong>{proposal.verification === "local" ? "Проверено для правила" : "Гипотеза"}</strong>
            <p>{proposal.text}</p>
            {(proposal.allowance || proposal.time_limit_s) && <form onSubmit={event => {
              event.preventDefault();
              const name = String(new FormData(event.currentTarget).get("name")).trim();
              if (!name || pending || dirty) return;
              void manage(async () => {
                const saved = await api.createScenario(semester, {name, proposal: {run_id: run.id, index}});
                setList(await api.scenarios(semester));
                await openScenario(saved.id);
              });
            }}>
              <label>Название копии <input required name="name" maxLength={100} pattern=".*\S.*"
                defaultValue={`Расчёт №${run.id} · предложение ${index + 1}`} /></label>
              <button disabled={pending || dirty}>Создать копию без запуска</button>
              {dirty && <small>Сначала сохраните или сбросьте изменения формы.</small>}
            </form>}
          </section>
        ))}
        {run.variant_ids.map(id => {
          const entries = run.departures?.[id];
          return (
            <p key={id}>
              Вариант №{id} · штраф {run.variant_scores?.[id] ?? "не рассчитан"}
              {entries && (entries.length ? entries.map((d,i) => (
                <span key={i}>
                  <br />{d.rule && `№${d.teacher_id} · ${departureNames[d.rule]} · `}Неделя {d.week}{d.day && `, день ${d.day}`}, слоты {d.slots.join(", ")} — {d.rule === "teacher_gap_draft" ? `окно ${d.actual} мин, требуется согласие` :
                    d.rule?.startsWith("teacher_gap_extension_") ? `${d.actual}, согласовано до ${d.baseline}. Требуется новое согласие.` :
                    `${d.actual} из ${d.baseline}`}
                </span>
              )) : " · Уступка не потребовалась")}
            </p>
          );
        })}
      </div>}
    </details>
  );
}
