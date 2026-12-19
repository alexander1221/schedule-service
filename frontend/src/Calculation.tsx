import { useState } from "react";
import { api } from "./api";
import type { Run } from "./types";

type Props = {
  semester: number;
  selected: number | null;
  run: Run | null;
  onRun: (r: Run) => void;
  fail: (e: unknown) => void;
};

export function Calculation({ semester, selected, run, onRun, fail }: Props) {
  const [teachers, setTeachers] = useState<{ id: number; name: string }[]>([]);
  const [allow, setAllow] = useState(false);
  const [pending, setPending] = useState(false);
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
      <form onSubmit={(event) => {
        event.preventDefault();
        const data = new FormData(event.currentTarget);
        const options = Object.fromEntries(
          ["preset_id", "workers", "seed", "min_diff"].filter(key => data.get(key)).map(key => [key, Number(data.get(key))])
        );
        void submit(api.calculate(semester, {
          ...options,
          ...(data.get("name_prefix") && { name_prefix: data.get("name_prefix") }),
          reference_variant_id: selected && data.has("reference") ? selected : null,
          ...(data.get("seconds") && { time_limit_s: Number(data.get("seconds")) }),
          ...(data.get("count") && { variants: Number(data.get("count")) }),
          ...(allow && { visit_allowance: {
            teacher_id: data.get("teacher"), from_week: Number(data.get("week")), minimum: 1,
          } }),
        }));
      }}>
        <label><input key={selected} type="checkbox" name="reference" disabled={!selected} /> Пересобрать от выбранного варианта {selected}</label>
        <label>Секунд на вариант <input name="seconds" type="number" min={10} max={7200} placeholder="По умолчанию" /></label>
        <label>Число вариантов <input name="count" type="number" min={1} max={10} placeholder="По умолчанию" /></label>
        <details>
          <summary>Профиль и параметры поиска</summary>
          <label>Номер профиля <input type="number" name="preset_id" min={1} /></label>
          <label>Ядер <input type="number" name="workers" min={1} /></label>
          <label>Начальное число (seed) <input type="number" name="seed" /></label>
          <label>Минимум отличий <input type="number" name="min_diff" min={0} /></label>
          <label>Название <input name="name_prefix" maxLength={80} /></label>
        </details>
        <label><input type="checkbox" checked={allow} onChange={(e) => {
          setAllow(e.target.checked);
          if (e.target.checked) api.teachers(semester).then(setTeachers).catch(fail);
        }} /> Разрешить одну пару на площадке вместо двух</label>
        {allow && <>
          <label>Кому <select aria-label="Кому" name="teacher" required defaultValue="">
            <option value="">Выберите преподавателя</option>
            {teachers.map(t => <option key={t.id} value={t.id}>{t.name} · №{t.id}</option>)}
          </select></label>
          <label>С недели <input name="week" type="number" min={3} defaultValue={13} required /></label>
          <small>Только для общего обязательного минимума. Личные правила и запреты сохраняются.</small>
        </>}
        <button disabled={pending}>{allow ? "Запустить с уступкой" : "Запустить строгий расчёт"}</button>
      </form>
      <form onSubmit={(event) => {
        event.preventDefault();
        void submit(api.run(Number(new FormData(event.currentTarget).get("id"))));
      }}>
        <label>Номер расчёта <input type="number" name="id" min={1} required /></label>
        <button disabled={pending}>Открыть расчёт</button>
      </form>
      {run && <div aria-live="polite">
        Расчёт №{run.id} · {run.status_label} · {run.variants_requested} × {run.time_limit_s} с
        <p>{run.reference_variant_id ? "От варианта №" + run.reference_variant_id : "Новый расчёт"} · {rule
          ? `Преподаватель №${rule.teacher_id}, с недели ${rule.from_week} разрешена 1 пара вместо 2`
          : "Строгий режим"}</p>
        <p>Профиль {run.preset_id ?? "стандартный"}, ядер {run.workers}, seed {run.seed},
          минимум отличий {run.min_diff}, название «{run.name_prefix}»</p>
        {run.message}
        {run.variant_ids.map(id => {
          const entries = run.departures?.[id];
          return (
            <p key={id}>
              Вариант №{id} · штраф {run.variant_scores?.[id] ?? "не рассчитан"}
              {entries && (entries.length ? entries.map(d => (
                <span key={d.week + "-" + d.day}>
                  <br />Неделя {d.week}, день {d.day}, слоты {d.slots.join(", ")} — {d.actual} из {d.baseline}
                </span>
              )) : " · Уступка не потребовалась")}
            </p>
          );
        })}
      </div>}
    </details>
  );
}
