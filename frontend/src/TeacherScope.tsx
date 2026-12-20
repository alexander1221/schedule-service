import type { RunPreview, TeacherAllowance } from "./types";

type Props = {
  rule: TeacherAllowance;
  teachers: { id: number; name: string }[];
  groups: NonNullable<RunPreview["scope"]>["groups"] | null;
  loadGroups: () => void;
  change: (patch: Partial<TeacherAllowance>) => void;
};

export function TeacherScope({rule, teachers, groups, loadGroups, change}: Props) {
  const excluded = rule.exclude_teacher_ids ?? [];
  const courses = [...new Set(groups?.map(g => g.course))].sort((a,b) => a-b);
  const scope = rule.group_id ? "group:" + rule.group_id : rule.course ? "course:" + rule.course : "";
  const missing = rule.group_id ? !groups?.some(g => g.id === rule.group_id) :
    rule.course && !courses.includes(rule.course);
  return <>
    <label><input type="checkbox" checked={!!rule.all_teachers} onChange={event => change({
      all_teachers: event.target.checked || undefined, group_id: undefined, course: undefined,
      department: null, teacher_id: null,
    })} /> Все преподаватели семестра</label>
    {!rule.all_teachers && <>
      <label>Кафедра <input placeholder="Точное название" maxLength={150} value={rule.department ?? ""}
        onChange={event => change({department:event.target.value || null})} /></label>
      {!groups && <button type="button" onClick={loadGroups}>Загрузить группы и курсы</button>}
      {(groups || scope) && <label>Группа или курс
        <select value={scope} onChange={event => {
          const [kind, id] = event.target.value.split(":");
          change({group_id:kind === "group" ? id : undefined, course:kind === "course" ? Number(id) : undefined});
        }}>
          <option value="">Без фильтра по группам</option>
          {missing && <option value={scope}>{rule.group_id ? "Группа №" + rule.group_id : "Курс " + rule.course}</option>}
          {courses.map(n => <option key={n} value={"course:" + n}>Курс {n}</option>)}
          {groups?.map(g => <option key={g.id} value={"group:" + g.id}>{g.name} · №{g.id} · курс {g.course}</option>)}
        </select>
      </label>}
    </>}
    {!rule.teacher_id && (rule.all_teachers || rule.department || scope || excluded.length > 0) && <>
      <label>Исключить преподавателя
        <select value="" onChange={event => change({exclude_teacher_ids:[...excluded, event.target.value]})}>
          <option value="" disabled>Выберите исключение</option>
          {teachers.filter(t => !excluded.includes(String(t.id))).map(t =>
            <option key={t.id} value={t.id}>{t.name} · №{t.id}</option>)}
        </select>
      </label>
      {excluded.map(id => <button key={id} type="button" onClick={() => {
        const rest = excluded.filter(key => key !== id);
        change({exclude_teacher_ids: rest.length ? rest : undefined});
      }}>Вернуть {teachers.find(t => String(t.id) === id)?.name} №{id}</button>)}
    </>}
  </>;
}
