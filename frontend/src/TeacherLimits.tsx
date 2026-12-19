import type { TeacherAllowance } from "./types";

export const ruleNames = {
  teacher_min_day: "Минимум пар на площадке",
  teacher_max_day: "Максимум пар за день",
  teacher_max_consec: "Максимум пар подряд",
  teacher_min_visits: "Минимум дней приезда",
  teacher_max_visits: "Максимум дней приезда",
};

const parityNames = { both: "Обе", odd: "Нечётная", even: "Чётная" };
const days = ["Любой", "Пн", "Вт", "Ср", "Чт", "Пт", "Сб"];
const weekly = (rule: string) => rule.endsWith("_visits");
const minimum = (rule: string) => rule.includes("_min_");

export function allowanceSummary(a: TeacherAllowance) {
  const who = [a.teacher_id && "№" + a.teacher_id, a.department].filter(Boolean).join(" · ");
  const day = a.day ? " · " + days[a.day] : "";
  return `${who} · ${ruleNames[a.rule]} ${minimum(a.rule) ? "−" : "+"}${a.deviation} · недели ${a.from_week}–${a.to_week ?? "конец"} · ${parityNames[a.parity]}${day}`;
}

type Props = {
  rules: TeacherAllowance[];
  teachers: { id: number; name: string }[];
  update: (rules: TeacherAllowance[]) => void;
  loadTeachers: () => void;
};

export function TeacherLimits({rules, teachers, update, loadTeachers}: Props) {
  function change(index: number, patch: Partial<TeacherAllowance>) {
    update(rules.map((a, i) => i === index ? {...a, ...patch} : a));
  }
  return <section className="teacher-limits">
    {rules.map((a, i) => <fieldset key={i}>
      <legend>Отступление {i + 1}</legend>
      <label>Преподаватель
        <select value={a.teacher_id ?? ""} required={!a.department?.trim()} onChange={e => change(i, {teacher_id: e.target.value || null})}>
          <option value="">По кафедре</option>
          {teachers.map(t => <option key={t.id} value={t.id}>{t.name} · №{t.id}</option>)}
          {a.teacher_id && !teachers.some(t => String(t.id) === a.teacher_id) && <option value={a.teacher_id}>№{a.teacher_id}</option>}
        </select>
      </label>
      <label>Кафедра <input placeholder="Точное название" maxLength={150} value={a.department ?? ""} onChange={e => change(i,{department:e.target.value || null})} /></label>
      <label>Правило <select value={a.rule} onChange={e => {
        const rule = e.target.value as TeacherAllowance["rule"];
        change(i,{rule, day: weekly(rule) ? null : a.day, deviation: minimum(rule) ? 1 : a.deviation});
      }}>{Object.entries(ruleNames).map(([id,name]) => <option key={id} value={id}>{name}</option>)}</select></label>
      <label>{minimum(a.rule) ? "Уменьшить на" : "Увеличить на"} <select value={a.deviation} onChange={e => change(i,{deviation:Number(e.target.value)})}>
        <option value={1}>1</option>{!minimum(a.rule) && <option value={2}>2</option>}
      </select></label>
      {!weekly(a.rule) && <label>День недели <select value={a.day ?? 0} onChange={e => change(i,{day:Number(e.target.value)||null})}>
        {days.map((day,n) => <option key={day} value={n}>{day}</option>)}
      </select></label>}
      <label>Чётность <select value={a.parity} onChange={e => change(i,{parity:e.target.value as TeacherAllowance["parity"]})}>
        {Object.entries(parityNames).map(([id,name]) => <option key={id} value={id}>{name}</option>)}
      </select></label>
      <label>Первая неделя <input type="number" min={1} required value={a.from_week || ""} onChange={e => change(i,{from_week:Number(e.target.value)})} /></label>
      <label>Последняя неделя <input type="number" min={a.from_week} value={a.to_week ?? ""} placeholder="До конца" onChange={e => change(i,{to_week:e.target.value ? Number(e.target.value) : null})} /></label>
      <button type="button" onClick={() => update(rules.filter((_, n) => n !== i))}>Удалить отступление</button>
    </fieldset>)}
    {rules.length > 0 && <p>Выберите преподавателя или укажите кафедру по нагрузке семестра. Два поля вместе уточняют выбор. Личный запрет сохраняется.</p>}
    <button type="button" disabled={rules.length >= 100} onClick={() => {
      if (!teachers.length) loadTeachers();
      update([...rules, {rule:"teacher_min_day", teacher_id:null, department:null, day:null, parity:"both", from_week:1, to_week:null, deviation:1}]);
    }}>Добавить отступление</button>
  </section>;
}
