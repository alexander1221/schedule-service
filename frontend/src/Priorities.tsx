import type { Optimization } from "./types";

interface Props {
  value: Optimization | null;
  update: (next: Optimization | null) => void;
  labels: Record<string, string>;
  criteria: string[];
  pending: boolean;
}

export function Priorities({ value, update, labels, criteria, pending }: Props) {
  const levels = value?.mode === "lex" ? value.lex_levels ?? [] : [];
  const available = criteria.filter(key => !levels.flat().includes(key));

  function change(next: string[][]) {
    const filled = next.filter(level => level.length);
    update(filled.length ? {mode: "lex", lex_levels: filled} : {mode: "lex"});
  }

  function move(index: number, offset: number) {
    const next = [...levels];
    const target = index + offset;
    [next[index], next[target]] = [next[target], next[index]];
    change(next);
  }

  function picker(index: number) {
    const title = index === levels.length ? "Добавить уровень" : "Добавить в уровень " + (index + 1);
    return available.length > 0 && <select aria-label={title} value="" onChange={event => {
      const next = [...levels];
      next[index] = [...(next[index] ?? []), event.target.value];
      change(next);
    }}>
      <option value="" disabled>{title}</option>
      {available.map(key => <option key={key} value={key}>{labels[key] ?? key}</option>)}
    </select>;
  }

  return <details className="priorities">
    <summary>Режим и приоритеты</summary>
    <label>Режим оптимизации <select value={value?.mode ?? "profile"} onChange={event => {
      const mode = event.target.value;
      update(mode === "lex" ? {mode} : mode === "weighted" ? {mode} : null);
    }}>
      <option value="profile">Из профиля</option>
      <option value="weighted">Взвешенная сумма</option>
      <option value="lex">Лексикографические уровни</option>
    </select></label>
    {value?.mode === "lex" && <>
      <p>Выше — важнее. Внутри уровня действуют веса. Остальные критерии войдут в последний уровень.
        Для отдельного первого приоритета создайте хотя бы два уровня. Аудитории назначаются отдельно.</p>
      {!criteria.length && <button value="preview" disabled={pending}>Загрузить критерии приоритета</button>}
      {!levels.length && <p>Порядок берётся из профиля. Добавьте уровень, чтобы задать свой порядок.</p>}
      {levels.map((level, i) => <fieldset key={i}>
        <legend>Уровень {i + 1}</legend>
        {level.map(key => <button key={key} type="button" aria-label={"Убрать " + (labels[key] ?? key)}
          onClick={() => change(levels.map((row, j) => i === j ? row.filter(k => k !== key) : row))}>
          {labels[key] ?? key} ×
        </button>)}
        {picker(i)}
        <button type="button" disabled={!i} aria-label={"Поднять уровень " + (i + 1)} onClick={() => move(i, -1)}>↑</button>
        <button type="button" disabled={i === levels.length - 1} aria-label={"Опустить уровень " + (i + 1)}
          onClick={() => move(i, 1)}>↓</button>
      </fieldset>)}
      {picker(levels.length)}
      {!!levels.length && <button type="button" onClick={() => change([])}>Вернуть уровни профиля</button>}
    </>}
  </details>;
}
