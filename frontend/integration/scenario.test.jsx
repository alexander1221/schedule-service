// Запускается вместе с временным сервером из tests_web/scenario_handoff.py.
import {fireEvent, render, screen, within, waitFor} from "@testing-library/react";
import {vi} from "vitest";
import {RoomRules} from "../src/RoomRules";
import {Calculation} from "../src/Calculation";

const endpoint = process.env.SCENARIO_TEST_URL;

test.runIf(endpoint)("открыть сценарий агента, изменить, сохранить и запустить копию", async () => {
  const request = globalThis.fetch;
  const onRun = vi.fn();
  const fail = vi.fn();
  vi.stubGlobal("fetch", (path, init) => {
    if (!path.startsWith("/api/v1/")) throw new Error("Неожиданный адрес");
    return request(endpoint + path, {
      ...init,
      headers: {...init.headers, Authorization: "Bearer " + process.env.SCENARIO_TEST_TOKEN},
    });
  });
  try {
    const semester = Number(process.env.TEST_SEM);
    const click = name => fireEvent.click(screen.getByText(name));
    const change = (field, value) => fireEvent.change(field, {target: {value}});
    const editor = render(<RoomRules semester={semester} editable={true} fail={fail} />);
    click("Аудитории и оборудование занятий");
    click("Загрузить занятия");
    change(await screen.findByLabelText("Занятие семестра"), process.env.TEST_ITEM);
    expect(screen.getByLabelText("Павильон по средам").checked).toBe(true);
    expect(screen.getByLabelText("Кафедра занятия").value).toBe("Кино");
    expect(screen.getByLabelText("Аудитории с ПК").value).toBe("forbid");
    const room = screen.getByLabelText("Обязательная аудитория");
    change(room, process.env.TEST_PC);
    click("Сохранить правила аудитории");
    await waitFor(() => expect(fail).toHaveBeenCalledWith(expect.objectContaining({status:400})));
    fail.mockClear();
    change(room, process.env.TEST_PLAIN);
    fireEvent.click(screen.getByLabelText("Павильон по средам"));
    click("Сохранить правила аудитории");
    await screen.findByText("Правила занятия сохранены.");
    editor.unmount();

    render(<Calculation semester={semester} selected={null} run={null} onRun={onRun} fail={fail} />);
    click("Расширенные настройки расчёта");
    click("Сценарии семестра");
    change(await screen.findByLabelText(/Открыть сценарий/), process.env.TEST_SID);
    await screen.findByText(/Агент · №/);
    click("Добавить отступление");
    click("Загрузить группы и курсы");
    change(await screen.findByLabelText("Группа или курс"), "course:1");
    const exclude = await screen.findByLabelText("Исключить преподавателя");
    await waitFor(() => expect(exclude.options.length).toBeGreaterThan(2));
    change(exclude, process.env.TEST_EXCLUDE);
    const remaining = exclude.options[1].value;
    change(exclude, remaining);
    click("Проверить настройки");
    await waitFor(() => expect(fail).toHaveBeenCalledWith(expect.objectContaining({
      status: 400, message: expect.stringContaining("нет подходящего обязательного правила"),
    })));
    expect(onRun).not.toHaveBeenCalled();
    fail.mockClear();
    fireEvent.click(within(exclude.closest("fieldset")).getByText(text => text.endsWith("№" + remaining) && text.startsWith("Вернуть ")));
    change(screen.getByLabelText("Первая неделя"), "13");
    change(screen.getByLabelText(/Название сценария/), "Копия");
    click("Проверить настройки");
    await screen.findByText(/Подходящих преподавателей — 1/);
    expect(screen.getByText(/режим из сценария/)).toBeTruthy();
    const row = screen.getAllByText("Предпочтения преподавателей").find(el => el.tagName === "TH").closest("tr");
    expect(within(row).getByText("Из сценария")).toBeTruthy();
    expect(screen.getByText("Запустить сохранённый сценарий").disabled).toBe(true);
    click("Сохранить копию");
    await screen.findByText(/Копия сценария №/);
    click("Проверить настройки");
    await screen.findByText(/Подходящих преподавателей — 1/);
    expect(screen.getByText(/· Из сценария/)).toBeTruthy();
    click("Запустить сохранённый сценарий");
    await screen.findByText("История запусков (1)");
    expect(onRun).toHaveBeenCalledTimes(1);
    expect(fail).not.toHaveBeenCalled();
  } finally {
    vi.unstubAllGlobals();
  }
}, 15000);
