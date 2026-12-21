import {useState} from "react";
import {api} from "./api";
import type {RoomCatalog} from "./types";

type Props = {semester: number; editable: boolean; fail: (error: unknown) => void};

export function RoomRules({semester, editable, fail}: Props) {
  const [catalog, setCatalog] = useState<RoomCatalog>();
  const [selected, setSelected] = useState("");
  const [pending, setPending] = useState(false);
  const [saved, setSaved] = useState(false);
  const item = catalog?.items.find(i => String(i.id) === selected);

  async function load() {
    setPending(true);
    try {
      setCatalog(await api.roomRules(semester));
    } catch (error) {
      fail(error);
    } finally {
      setPending(false);
    }
  }

  return <details className="panel calculation">
    <summary>Аудитории и оборудование занятий</summary>
    <p>Правила действуют при следующем расчёте. Сохранённые варианты используют свои снимки нагрузки.</p>
    {!catalog ? <button disabled={pending} onClick={load}>Загрузить занятия</button> :
      !catalog.items.length ? <p>В семестре нет занятий.</p> :
      <label>Занятие семестра <select value={selected} disabled={pending}
        onChange={event => {setSelected(event.target.value); setSaved(false);}}>
        <option value="">Выберите занятие</option>
        {catalog.items.map(i => <option key={i.id} value={i.id}>
          №{i.id} · {i.discipline} · {i.groups.join(", ")} · {i.department || i.inherited_department}
        </option>)}
      </select></label>}
    {catalog && item && <form key={item.id} onChange={() => setSaved(false)} onSubmit={async event => {
      event.preventDefault();
      if (!editable || pending) return;
      const data = new FormData(event.currentTarget);
      setPending(true);
      try {
        const updated = await api.setRoomRule(semester, item.id, {
          required_room_id: Number(data.get("room")) || null,
          pavilion: data.has("pavilion"),
          pc_policy: data.get("policy") as typeof item.pc_policy,
          department: String(data.get("department")).trim(),
        });
        setCatalog({...catalog, items: catalog.items.map(i => i.id === updated.id ? updated : i)});
        setSaved(true);
      } catch (error) {
        fail(error);
      } finally {
        setPending(false);
      }
    }}>
      <fieldset className="room-rules" disabled={!editable || pending}>
        <legend>Правила занятия №{item.id}</legend>
        <label>Обязательная аудитория <select name="room" defaultValue={item.required_room_id ?? ""}>
          <option value="">Любая подходящая</option>
          {catalog.rooms.map(r => <option key={r.id} value={r.id} disabled={!r.active && r.id !== item.required_room_id}>
            {r.name}{r.has_pc ? " · ПК" : ""}{r.active ? "" : " · неактивна"}
          </option>)}
        </select></label>
        <label>Аудитории с ПК <select name="policy" defaultValue={item.pc_policy}>
          <option value="any">Без дополнительных ограничений</option>
          <option value="forbid">Запретить</option>
          <option value="prefer_without">Предпочесть без ПК</option>
        </select></label>
        <label><input type="checkbox" name="pavilion" defaultChecked={item.pavilion} />
          Павильон по средам</label>
        <p>Только очно. В среду съёмки у каждой участвующей группы запрещены другие пары, включая онлайн.</p>
        <label>Кафедра занятия <input name="department" maxLength={100} defaultValue={item.department}
          placeholder={item.inherited_department || "Из дисциплины"} /></label>
        <p>Если кабинет занят, решатель подберёт другое время. При предпочтении без ПК лекцию можно поставить в компьютерный класс со штрафом.</p>
        {editable && <button>Сохранить правила аудитории</button>}
      </fieldset>
      {saved && <p role="status">Правила занятия сохранены.</p>}
    </form>}
  </details>;
}
