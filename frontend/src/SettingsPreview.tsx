import type { RunPreview, Scenario } from "./types";
import { allowanceSummary } from "./TeacherLimits";

type Options = Scenario["options"];
// API возвращает плоские правила с необязательным списком исключений.
function ruleKey(rule: NonNullable<Options["teacher_allowances"]>[number]) {
  const { exclude_teacher_ids = [], ...fields } = rule;
  return JSON.stringify([Object.entries(fields).sort(([a], [b]) => a.localeCompare(b)), [...exclude_teacher_ids].sort()]);
}

const modeName = { weighted: "Взвешенная сумма", lex: "Лексикографические уровни" };

export function SettingsPreview({ data, saved }: { data: RunPreview; saved?: Options }) {
  const { effective: values, profile, builtin, requested_workers: requested, labels } = data;
  const source = (key: keyof Options) => {
    if (!data.supplied.includes(key)) return key === "workers" ? "Лимит сервера" : "По умолчанию";
    const input = key === "workers" ? requested : values[key];
    return saved && saved[key] === input ? "Из сценария" : "Введено вручную";
  };
  const rows: [keyof Options, string, string | number][] = [
    ["time_limit_s", "Секунд на вариант", values.time_limit_s],
    ["variants", "Число вариантов", values.variants],
    ["workers", "Потоки", values.workers],
    ["seed", "Начальное число", values.seed],
    ["min_diff", "Минимум отличий", values.min_diff],
    ["name_prefix", "Название", values.name_prefix],
    ["reference_variant_id", "Пересборка", values.reference_variant_id ? "От варианта №" + values.reference_variant_id : "Новый расчёт"],
  ];
  const profileSource = values.preset_id === null ? "Встроенный" :
    data.supplied.includes("preset_id") ? source("preset_id") : "Профиль по умолчанию";
  const customLevels = values.optimization?.mode === "lex" && values.optimization.lex_levels;
  const rule = values.visit_allowance;
  const weights = Object.entries(profile.weights);
  const differences = weights.filter(([key, value]) => value !== data.base_weights[key]).length;
  const changes = weights.filter(([key, value]) => value !== builtin.weights[key]).length;
  const savedRules = new Set(saved?.teacher_allowances?.map(ruleKey));
  const savedMode = saved?.optimization?.mode === values.optimization?.mode;
  const savedLevels = saved?.optimization?.mode === "lex" &&
    JSON.stringify(saved.optimization.lex_levels) === JSON.stringify(customLevels);
  const savedVisit = rule && saved?.visit_allowance?.teacher_id === rule.teacher_id &&
    saved.visit_allowance.from_week === rule.from_week;
  const criteria = (level: string[]) => level.map(key => labels[key] ?? key).join(", ");
  return <section className="settings-preview" aria-label="Предпросмотр настроек">
    <h3>Параметры перед запуском</h3>
    <p role="status">Расчёт не запущен. При запуске сервер проверит настройки заново.</p>
    <table>
      <thead><tr><th>Параметр</th><th>Значение</th><th>Источник</th></tr></thead>
      <tbody>{rows.map(([key, label, value]) => <tr key={key}>
        <th scope="row">{label}</th><td>{value}</td>
        <td>{key === "workers" && requested !== null && requested !== values.workers
          ? "Лимит сервера, запрошено " + requested : source(key)}</td>
      </tr>)}</tbody>
    </table>
    {rule && <p>Преподаватель №{rule.teacher_id} · с недели {rule.from_week} разрешена одна пара · {savedVisit ? "Из сценария" : "Вручную"}</p>}
    {data.scope && <p>Первая неделя {data.scope.first_parity === "odd" ? "нечётная" : "чётная"} ·
      последняя неделя {data.scope.final_week ?? "не задана"} · закреплений {data.scope.pin_count}
      {data.scope.reference_name && <> · эталон «{data.scope.reference_name}»</>}</p>}
    {values.teacher_allowances?.map((a, i) => {
      const ids = data.scope?.eligible_teacher_ids[i];
      return <div key={i}>
        <p>{allowanceSummary(a)} · {savedRules.has(ruleKey(a)) ? "Из сценария" : "Вручную"}</p>
        {ids && <details><summary>Подходящих преподавателей — {ids.length}</summary>№{ids.join(", №")}</details>}
      </div>;
    })}
    {!rule && !values.teacher_allowances?.length && <p>Без индивидуальных отступлений</p>}
    <h3>{profile.name}{values.preset_id && " · №" + values.preset_id}</h3>
    <p>{profileSource} · {modeName[profile.mode]} · {values.optimization ? savedMode ? "режим из сценария" : "режим задан вручную" : "режим из профиля"}</p>
    {values.optimization && <p>Режим профиля — {modeName[data.base_mode]}</p>}
    {profile.mode === "lex" && <>
      <strong>Порядок уровней · {customLevels ? savedLevels ? "из сценария" : "вручную" : data.preset_levels ? "из профиля" : "встроенный"}</strong>
      <ol>{data.effective_levels.map((level, i) => <li key={i}>{criteria(level)}</li>)}</ol>
    </>}
    {data.base_mode === "lex" && (customLevels || profile.mode === "weighted") && <details>
      <summary>Уровни выбранного профиля</summary>
      <ol>{data.base_levels.map((level, i) => <li key={i}>{criteria(level)}</li>)}</ol>
    </details>}
    <details>
      <summary>Веса критериев · отличий от выбранного профиля — {differences} · отличий от встроенного профиля — {changes}</summary>
      <table>
        <thead><tr><th>Критерий</th><th>Итог</th><th>В профиле</th><th>Встроенный вес</th><th>Источник</th></tr></thead>
        <tbody>{weights.map(([key, value]) => <tr key={key}>
          <th scope="row">{labels[key] ?? key}</th>
          <td>{value !== data.base_weights[key] ? <strong>{value}</strong> : value}</td>
          <td>{data.base_weights[key]}</td>
          <td>{builtin.weights[key]}</td><td>{values.weight_overrides?.[key] !== undefined ?
            saved?.weight_overrides?.[key] === value ? "Из сценария" : "Вручную" :
            data.preset_weights.includes(key) ? "Профиль" : "Встроенный"}</td>
        </tr>)}</tbody>
      </table>
    </details>
    <details>
      <summary>Стоимость предпочтений</summary>
      <table>
        <thead><tr><th>Оценка</th><th>Стоимость</th><th>Встроенная</th><th>Источник</th></tr></thead>
        <tbody>{Object.entries(profile.pref_cost).sort(([a],[b]) => Number(a)-Number(b)).map(([key, value]) =>
          <tr key={key}><th scope="row">{key}</th><td>{value}</td><td>{builtin.pref_cost[key] ?? "—"}</td>
            <td>{data.preset_costs.includes(key) ? "Профиль" : "Встроенная"}</td></tr>)}</tbody>
      </table>
    </details>
  </section>;
}
