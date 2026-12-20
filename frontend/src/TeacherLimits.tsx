import type { TeacherAllowance } from "./types";

export const ruleNames = {
  teacher_min_day: "Минимум пар на площадке",
  teacher_max_day: "Максимум пар за день",
  teacher_max_consec: "Максимум пар подряд",
  teacher_min_visits: "Минимум дней приезда",
  teacher_gap_extension: "Превышение согласованных пределов · только черновик",
  teacher_gap_draft: "Окна без согласия · только черновик",
  teacher_max_visits: "Максимум дней приезда",
};

export const isGapRule = (rule: string) => rule === "teacher_gap_draft" || rule === "teacher_gap_extension";
export const departureNames = {
  ...ruleNames,
  teacher_gap_extension_minutes: "Длительность окна, мин",
  teacher_gap_extension_day: "Окон за день",
  teacher_gap_extension_week: "Окон за неделю",
};

const parityNames = { both: "Обе", odd: "Нечётная", even: "Чётная" };
const days = ["Любой", "Пн", "Вт", "Ср", "Чт", "Пт", "Сб"];
const weekly = (rule: string) => rule.endsWith("_visits");
const minimum = (rule: string) => rule.includes("_min_");

export function allowanceSummary(a: TeacherAllowance) {
  const who = [a.teacher_id && "№" + a.teacher_id, a.department].filter(Boolean).join(" · ");
  const day = a.day ? " · " + days[a.day] : "";
  const limit = isGapRule(a.rule)
    ? `${a.minutes} мин · ${a.per_day} за день · ${a.per_week} за неделю`
    : `${minimum(a.rule) ? "−" : "+"}${a.deviation}`;
  return `${who} · ${ruleNames[a.rule]} ${limit} · недели ${a.from_week}–${a.to_week ?? "конец"} · ${parityNames[a.parity]}${day}`;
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
          <option value="">{isGapRule(a.rule) ? "Выберите преподавателя" : "По кафедре"}</option>
          {teachers.map(t => <option key={t.id} value={t.id}>{t.name} · №{t.id}</option>)}
          {a.teacher_id && !teachers.some(t => String(t.id) === a.teacher_id) && <option value={a.teacher_id}>№{a.teacher_id}</option>}
        </select>
      </label>
      {!isGapRule(a.rule) && <label>Кафедра <input placeholder="Точное название" maxLength={150} value={a.department ?? ""} onChange={e => change(i,{department:e.target.value || null})} /></label>}
      <label>Правило <select value={a.rule} onChange={e => {
        const rule = e.target.value as TeacherAllowance["rule"];
        if (isGapRule(rule)) {
          change(i, {rule, day:null, department:null, deviation:1, minutes:undefined, per_day:undefined, per_week:undefined});
        } else {
          change(i, {rule, day:weekly(rule) ? null : a.day, deviation:minimum(rule) ? 1 : a.deviation,
            minutes:undefined, per_day:undefined, per_week:undefined});
        }
      }}>{Object.entries(ruleNames).map(([id,name]) => <option key={id} value={id}>{name}</option>)}</select></label>
      {isGapRule(a.rule) ? <>
        <label>Минут на окно с обедом <input type="number" min={1} max={1440} required value={a.minutes || ""}
          onChange={e => change(i,{minutes:Number(e.target.value)})} /></label>
        <label>Окон за день <input type="number" min={1} max={12} required value={a.per_day || ""}
          onChange={e => change(i,{per_day:Number(e.target.value)})} /></label>
        <label>Окон за неделю <input type="number" min={1} max={72} required value={a.per_week || ""}
          onChange={e => change(i,{per_week:Number(e.target.value)})} /></label>
        <small>{a.rule === "teacher_gap_extension"
          ? "Укажите полные пределы черновика. Для утверждения превышения потребуется новое согласие."
          : "Сохраните сценарий и запустите его. Для утверждения варианта с окнами потребуется согласие."}</small>
      </> : <label>{minimum(a.rule) ? "Уменьшить на" : "Увеличить на"} <select value={a.deviation} onChange={e => change(i,{deviation:Number(e.target.value)})}>
        <option value={1}>1</option>{!minimum(a.rule) && <option value={2}>2</option>}
      </select></label>}
      {!isGapRule(a.rule) && !weekly(a.rule) && <label>День недели <select value={a.day ?? 0} onChange={e => change(i,{day:Number(e.target.value)||null})}>
        {days.map((day,n) => <option key={day} value={n}>{day}</option>)}
      </select></label>}
      <label>Чётность <select value={a.parity} onChange={e => change(i,{parity:e.target.value as TeacherAllowance["parity"]})}>
        {Object.entries(parityNames).map(([id,name]) => <option key={id} value={id}>{name}</option>)}
      </select></label>
      <label>Первая неделя <input type="number" min={1} required value={a.from_week || ""} onChange={e => change(i,{from_week:Number(e.target.value)})} /></label>
      <label>Последняя неделя <input type="number" min={a.from_week} value={a.to_week ?? ""} placeholder="До конца" onChange={e => change(i,{to_week:e.target.value ? Number(e.target.value) : null})} /></label>
      <button type="button" onClick={() => update(rules.filter((_, n) => n !== i))}>Удалить отступление</button>
    </fieldset>)}
    {rules.some(a => !isGapRule(a.rule)) && <p>Выберите преподавателя или укажите кафедру по нагрузке семестра. Два поля вместе уточняют выбор. Личный запрет сохраняется.</p>}
    <button type="button" disabled={rules.length >= 100} onClick={() => {
      if (!teachers.length) loadTeachers();
      update([...rules, {rule:"teacher_min_day", teacher_id:null, department:null, day:null, parity:"both", from_week:1, to_week:null, deviation:1}]);
    }}>Добавить отступление</button>
  </section>;
}
