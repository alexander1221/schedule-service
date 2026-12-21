import gapContract from "./gap-consent-contract.json";
import teacherContract from "./teacher-contract.json";
import departureContract from "./departure-contract.json";
import rulesContract from "./rules-contract.json";
// Интерфейс целиком с подменённым API: загрузка, перенос мышью и без неё, проверка, пересборка, сравнение.
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { vi } from "vitest";
import App from "./App";
import contract from "./visit-contract.json";

type Call = { method: string; url: string; body: unknown };

const grid = {
  by: "group",
  key: "11",
  name: "1ИТ1",
  week: "odd",
  days: ["Пн", "Вт", "Ср", "Чт", "Пт"],
  rows: [1, 2].map((p) => ({
    pair: p,
    time: p === 1 ? "9:00–10:30" : "10:40–12:10",
    cells: [0, 1, 2, 3, 4].map((d) =>
      d === 0 && p === 1
        ? [
            {
              discipline: "Математика",
              teachers: "Иванова А.А.",
              groups: "1ИТ1",
              room: "101",
              marks: [],
              lessons: [{ item_id: 5, week: "both" }],
            },
          ]
        : [],
    ),
  })),
};

function mockApi(opts: { gapCheck?: boolean; me401?: boolean; draft?: boolean; rebuildConflict?: boolean; rejectAllowance?: boolean; denyRules?: boolean; firstRun?: boolean; canStop?: boolean } = {}) {
  const calls: Call[] = [];
  let runPolls = 0;
  let scenario = {
    id: 8, name: "Строгий", semester_id: 1, revision: 1, parent_id: null, source_changed: true,
    options: { variants: 1, time_limit_s: 10, workers: null, seed: 7, min_diff: 10, name_prefix: "Осень",
      preset_id: null, reference_variant_id: null, visit_allowance: null },
  };
  const variants = [
    { id: 7, semester_id: 1, name: "Осень", status: opts.draft ? "draft" : "approved", total: 100, changes: null, room_changes: null },
  ];
  const odd_prefs: Record<string, number> = {};
  const prefs: Record<string, number> = { "5-1": -2 };
  const json = (status: number, body: unknown) =>
    Promise.resolve(new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } }));
  const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method ?? "GET";
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ method, url, body });
    const p = url.replace("/api/v1", "");
    if (p === "/semesters/1/runs/preview") {
      const builtin = {name: "Базовый", mode: "weighted", weights: {teacher_gaps: 10}, pref_cost: {}, lex_levels: []};
      return json(200, {
        scope: {groups:[{id:"42", name:"Кино", course:2}], first_parity:"odd", final_week:17,
          pin_count:3, reference_name:body.reference_variant_id ? "Осень" : null, eligible_teacher_ids:[["16"]]},
        base_mode: "lex", base_levels: [["teacher_gaps"]], slot_criteria: ["teacher_gaps","group_pref"],
        effective_levels: body.optimization?.lex_levels ?? [["teacher_gaps"]],
        effective: {...scenario.options, teacher_allowances: body.teacher_allowances, optimization: body.optimization, weight_overrides: body.weight_overrides, workers: 2, preset_id: 3}, requested_workers: 8,
        base_weights: {teacher_gaps: 91}, supplied: ["workers"], builtin, profile: {...builtin, name: "Осенний", mode: body.optimization?.mode ?? "lex",
          weights: {teacher_gaps: body.weight_overrides?.teacher_gaps ?? 91}, lex_levels: [["teacher_gaps"]]},
        labels: {teacher_gaps: "Окна преподавателей",group_pref:"Предпочтения групп"}, preset_weights: ["teacher_gaps"],
        preset_levels: true, preset_costs: [],
      });
    }
    if (p === "/semesters/1/scenarios") {
      if (method === "GET") return json(200, [scenario]);
      if (opts.rejectAllowance) return json(400, { detail: "Личный минимум преподавателя нельзя изменить" });
      scenario = { ...scenario, ...body, id: 9 };
      return json(201, scenario);
    }
    if (p === "/scenarios/8" || p === "/scenarios/9") {
      if (method === "PATCH") scenario = { ...scenario, ...body, revision: 2 };
      return json(200, { ...scenario, runs: [], changed_run_ids: [] });
    }
    if (p === "/scenarios/9/runs")
      return json(201, { ...scenario.options, scenario_id: 9, scenario_revision: 2, id: 84, semester_id: 1,
        status: "done", status_label: "готово", variant_ids: [], progress: {} });
    if (p === "/me")
      return opts.me401
        ? json(401, { detail: "Unauthorized" })
        : json(200, {
            email: "d@c.ru",
            name: "Диспетчер",
            version: "0.11.0",
            permissions: [
              "timetable.add_pin",
              "timetable.change_pin",
              "timetable.delete_pin",
              "timetable.view_room", "timetable.view_workloaditem", "timetable.change_workloaditem",
              "timetable.add_solverun",
              ...(opts.canStop ? ["timetable.change_solverun"] : []),
              "timetable.change_schedulevariant",
              "timetable.change_teacheravailability",
            ],
          });
    if (p === "/semesters")
      return json(200, [
        { id: 1, name: "Осень 2026", start_date: "2026-09-01", end_date: null, status: "active", days: [1, 2, 3, 4, 5], pairs: [1, 2], active_run_id: null, approved_variant_id: 7 },
      ]);
    const roomItem = {id: 42, discipline: "Монтаж", groups: ["К1"], department: "", inherited_department: "ПиУП", required_room_id: null, pc_policy: "any"};
    if (p === "/semesters/1/room-rules") return json(200, {items:[roomItem], rooms:[{id:7, name:"301", active:true, has_pc:false}]});
    if (p === "/semesters/1/room-rules/42" && method === "PATCH") return json(200, {...roomItem,...body});
    if (p === "/semesters/1/teachers") return json(200, [{ id: 15, name: "Иванова" }]);
    if (p === "/semesters/1/teachers/15/rules")
      return opts.denyRules ? json(403, {detail: "Нет доступа к правилам"}) : json(200, rulesContract);
    if (p === "/semesters/1/runs") {
      if (opts.rejectAllowance) return json(400, { detail: "Личный минимум преподавателя нельзя изменить" });
      return json(201, { ...body, id: 41, semester_id: 1, status: "done", status_label: "готово", variant_ids: [], progress: {} });
    }
    if (p === "/semesters/1/variants") return json(200, opts.firstRun ? [] : variants);
    if (p === "/variants/7/entities?by=teacher") return json(200, [{ id: "15", name: "Иванова А.А." }]);
    if (p === "/variants/7/entities?by=room") return json(200, [{ id: "21", name: "101" }]);
    if (p.startsWith("/variants/7/entities")) return json(200, [{ id: "11", name: "1ИТ1" }]);
    if (p === "/variants/7/approve") {
      variants[0].status = "approved";
      return json(200, variants[0]);
    }
    if (p === "/semesters/1/teachers/15/prefs") {
      if (method === "PATCH") {
        const target = body.week === "odd" ? odd_prefs : prefs;
        Object.assign(target, body.set);
        for (const key of body.reset ?? []) delete target[key];
      }
      return json(200, { teacher: { id: 15, name: "Иванова А.А." }, semester_id: 1, prefs, odd_prefs, even_prefs: {} });
    }
    if (p.startsWith("/variants/") && p.includes("/grid")) {
      const query = new URLSearchParams(p.split("?")[1]);
      const by = query.get("by");
      const key = query.get("key");
      const expected = by === "teacher" ? "15" : by === "room" ? "21" : "11";
      if (key !== expected) return json(400, { detail: `Нет такого объекта: ${key}` });
      return json(200, { ...grid, by, key });
    }
    if (p === "/variants/7/check")
      return json(200, {
        departures: opts.gapCheck ? [] : [departureContract],
        gaps: [{ name: opts.gapCheck ? "Преподаватель" : "1ИТ1 · А",
          consent: opts.gapCheck ? gapContract : null, week_number: 3, parity: "odd", day: 2, after_pair: 2, before_pair: 4, minutes: 140, lunch_minutes: 40, day_count: opts.gapCheck ? 2 : 1, week_count: 2 }],
        ok: false,
        hard: opts.gapCheck ? [
          { code: "teacher_gap_minutes", message: "140 минут, предел 120", slot: "2-4", week: "odd", items: [5] },
        ] : [
          { code: "teacher_conflict", message: "Иванова А.А.: Вт 2 — занята", slot: "2-2", week: "odd", items: [5] },
          { code: "group_conflict", message: "Группа 1ИТ1: накладка в Ср 1 (чёт.)", slot: "3-1", week: "even", items: [9] },
        ],
        warnings: opts.gapCheck ? [
          { code: "teacher_gap_day", message: "Два окна, желательно одно", slot: "2-4", week: "odd", items: [5] },
        ] : [],
        total: 130,
        base_total: 100,
        delta: 30,
        breakdown: [],
      });
    if (p === "/variants/7/rebuild")
      return opts.rebuildConflict
        ? json(409, { detail: "Для этого семестра уже идёт расчёт", active_run_id: 31 })
        : json(201, { id: 31, semester_id: 1, status: "queued", status_label: "в очереди", progress: {}, message: "", variant_ids: [], reference_variant_id: 7, cancel_requested: false });
    if (p === "/runs/45") return json(200, {
      id:45, semester_id:1, status:"failed", status_label:"не построено", variant_ids:[], progress:{},
      diagnosis:{label:"Время поиска истекло", proposals:[{rule:"time_limit_s", verification:"hypothesis",
        time_limit_s:120, text:"Увеличить время на вариант до 120 с."}]},
    });
    if (p === "/runs/41") return json(200, {
      id: 41, semester_id: 1, status: "done", status_label: "готово", variant_ids: [7], progress: {},
      visit_allowance: contract.request.visit_allowance,
      departures: { "7": contract.departures }, variant_scores: { "7": contract.score },
    });
    if (p === "/runs/31/cancel" && method === "POST") return json(200, {
      id: 31, semester_id: 1, status: "running", status_label: "считается", progress: {},
      cancel_requested: true, message: "", variant_ids: [],
    });
    if (p === "/runs/31") {
      runPolls += 1;
      if (runPolls >= 2) variants.push({ id: 8, semester_id: 1, name: "Перенос 1", status: "draft", total: 95, changes: 3, room_changes: 0 } as never);
      return json(200, {
        id: 31,
        semester_id: 1,
        status: runPolls >= 2 ? "done" : "running",
        status_label: runPolls >= 2 ? "готово" : "считается",
        progress: { variant: 1, of: 1, objective: 120 },
        message: runPolls >= 2 ? "Сохранено вариантов: 1 из 1." : "",
        variant_ids: runPolls >= 2 ? [8] : [],
        reference_variant_id: 7,
        cancel_requested: false,
      });
    }
    if (p.startsWith("/variants/8/diff"))
      return json(200, {
        variant_id: 8,
        against_variant_id: 7,
        moved: 2,
        room_changed: 0,
        affected_groups: ["1ИТ1"],
        affected_teachers: ["Иванова А.А."],
        affected_rooms: [],
        changes: [{ item_id: "5", discipline: "Математика", groups: ["1ИТ1"], teachers: ["Иванова А.А."], kind: "перенос", before: [{ label: "Пн 1 пара (нечёт)" }], after: [{ label: "Вт 2 пара (нечёт)" }] }],
      });
    return json(404, { detail: "Не найдено" });
  });
  vi.stubGlobal("fetch", fetchMock);
  return calls;
}

const lesson = async () => (await screen.findByText("Математика")).closest(".lesson") as HTMLElement;
const cell = (slot: string) => document.querySelector(`td[data-slot="${slot}"]`) as HTMLElement;
const checks = (calls: Call[]) => calls.filter((c) => c.url.endsWith("/check"));

afterEach(() => vi.unstubAllGlobals());

test("загружает семестр, утверждённый вариант и сетку", async () => {
  mockApi();
  render(<App />);
  expect((await lesson()).textContent).toContain("Иванова А.А.");
  const sel = screen.getByRole("combobox", { name: /Вариант/ }) as HTMLSelectElement;
  expect(sel.selectedOptions[0].textContent).toBe("Осень · штраф 100 · утверждён");
});

test("перетаскивание: мгновенная проверка, штраф и нарушения", async () => {
  const calls = mockApi();
  render(<App />);
  fireEvent.dragStart(await lesson());
  fireEvent.dragOver(cell("2-2"));
  fireEvent.drop(cell("2-2"));
  await screen.findByText(/Нельзя: нарушений 2/);
  expect(checks(calls).at(-1)!.body).toEqual({
    moves: [{ item_id: 5, week: "both", day: 1, pair: 1, to_day: 2, to_pair: 2 }],
  });
  screen.getByText("(+30)");
  screen.getByText("Иванова А.А.: Вт 2 — занята");
  fireEvent.click(screen.getByText("Отступления после переносов"));
  screen.getByText("Минимум очных пар · исходно 2, предел сценария 1, факт 1");
  screen.getByText("Разрешено сценарием");
  screen.getByText("Утверждение заблокировано");
  within(cell("2-2")).getByText("Математика"); // показано на новом месте
  expect(within(cell("1-1")).queryByText("Математика")).toBeNull();
});

test("перенос без мыши: выбрать занятие и щёлкнуть клетку; «вернуть» отменяет", async () => {
  const calls = mockApi();
  render(<App />);
  const l = await lesson();
  fireEvent.keyDown(l, { key: "Enter" });
  expect(screen.getByRole("status").textContent).toContain("Выбрано «Математика»");
  fireEvent.click(cell("3-1"));
  await waitFor(() => expect(checks(calls).at(-1)!.body).toMatchObject({ moves: [{ to_day: 3, to_pair: 1 }] }));
  fireEvent.click(within(cell("3-1")).getByRole("button", { name: "вернуть" }));
  await within(cell("1-1")).findByText("Математика");
  screen.getByText(/Перетащите пару в другую клетку/);
});

test("закрепить и пересобрать → ход расчёта → что изменилось", async () => {
  const calls = mockApi();
  render(<App pollMs={10} />);
  fireEvent.dragStart(await lesson());
  fireEvent.drop(cell("2-2"));
  fireEvent.click(await screen.findByRole("button", { name: "Закрепить и пересобрать" }));
  await screen.findByText("Расчёт №31");
  expect(calls.find((c) => c.url.endsWith("/rebuild"))!.body).toEqual({
    moves: [{ item_id: 5, week: "both", day: 1, pair: 1, to_day: 2, to_pair: 2 }],
    time_limit_s: 300,
    variants: 1,
  });
  expect(calls.some((c) => c.url.endsWith("/pins") || (c.url.endsWith("/runs") && c.method === "POST"))).toBe(false);
  fireEvent.click(await screen.findByRole("button", { name: "что изменилось" }));
  expect((await screen.findByText(/Перенесено занятий/)).textContent).toContain("Перенесено занятий: 2");
  screen.getByText(/стало: Вт 2 пара/);
  expect(calls.some((c) => c.url.includes("/variants/8/diff?against=7"))).toBe(true);
});

test("конфликт пересборки сохраняет черновик переносов для повторной попытки", async () => {
  mockApi({ rebuildConflict: true });
  render(<App />);
  fireEvent.dragStart(await lesson());
  fireEvent.drop(cell("2-2"));
  fireEvent.click(await screen.findByRole("button", { name: "Закрепить и пересобрать" }));
  await screen.findByText(/Для этого семестра уже идёт расчёт/);
  expect(within(cell("2-2")).getByText("Математика")).toBeTruthy();
  expect(within(cell("2-2")).getByRole("button", { name: "вернуть" })).toBeTruthy();
});

test("без входа — ссылка на вход в админку", async () => {
  mockApi({ me401: true });
  render(<App />);
  const link = await screen.findByRole("link", { name: "Войдите в админку" });
  expect(link.getAttribute("href")).toContain("/admin/login/?next=%2Fapp%2F");
});


test("нарушения подсвечены в сетке; щелчок по нарушению другой недели переключает неделю", async () => {
  mockApi();
  render(<App />);
  fireEvent.dragStart(await lesson());
  fireEvent.drop(cell("2-2"));
  await screen.findByText(/Нельзя: нарушений 2/);
  expect(cell("2-2").className).toContain("bad");
  expect(cell("2-2").getAttribute("title")).toContain("Вт 2 — занята");
  expect((cell("2-2").querySelector(".lesson") as HTMLElement).className).toContain("bad");
  expect(cell("3-1").className).not.toContain("bad"); // нарушение чётной недели, а смотрим нечётную
  fireEvent.click(screen.getByRole("button", { name: "Группа 1ИТ1: накладка в Ср 1 (чёт.)" }));
  await waitFor(() => expect(cell("3-1").className).toContain("bad"));
  expect(screen.getByRole("button", { name: "чётная" }).getAttribute("aria-pressed")).toBe("true");
});

test("утверждение варианта с подтверждением", async () => {
  const calls = mockApi({ draft: true });
  vi.stubGlobal("confirm", vi.fn(() => true));
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: "Утвердить" }));
  await screen.findByText(/Вариант «Осень» утверждён/);
  expect(calls.some((c) => c.method === "POST" && c.url.endsWith("/variants/7/approve"))).toBe(true);
  expect(screen.queryByRole("button", { name: "Утвердить" })).toBeNull();
  expect(screen.getByText("✓ утверждён")).toBeTruthy();
});

test("при переключении сетки запрашивает только ID из списка нового типа", async () => {
  const calls = mockApi();
  render(<App />);
  await lesson();

  fireEvent.click(screen.getByRole("button", { name: "Преподаватель" }));
  await waitFor(() => {
    expect(calls.filter((c) => c.url.includes("/grid?by=teacher")).map((c) => c.url))
      .toEqual(["/api/v1/variants/7/grid?by=teacher&key=15&week=odd"]);
  });

  fireEvent.click(screen.getByRole("button", { name: "Аудитория" }));
  await waitFor(() => {
    expect(calls.filter((c) => c.url.includes("/grid?by=room")).map((c) => c.url))
      .toEqual(["/api/v1/variants/7/grid?by=room&key=21&week=odd"]);
  });
  expect(screen.queryByRole("alert")).toBeNull();
});

test("пожелания на день и на номер пары сохраняются одним запросом на каждое действие", async () => {
  const calls = mockApi();
  render(<App />);
  await lesson();
  fireEvent.click(screen.getByRole("button", { name: "Преподаватель" }));
  fireEvent.click(await screen.findByRole("button", { name: "Пожелания" }));
  const day = await screen.findByRole("combobox", { name: "Вт — все пары" });
  fireEvent.change(day, { target: { value: "-3" } });
  await waitFor(() => expect(cell("2-2").className).toContain("pref-3"));
  const pair = screen.getByRole("combobox", { name: "2-я пара — все дни" });
  fireEvent.change(pair, { target: { value: "-2" } });
  await waitFor(() => expect(cell("2-2").className).toContain("pref-2"));
  expect(cell("2-1").className).toContain("pref-3");
  expect(calls.filter((c) => c.method === "PATCH").map((c) => c.body)).toEqual([
    { set: { "2-1": -3, "2-2": -3 } },
    { set: { "1-2": -2, "2-2": -2, "3-2": -2, "4-2": -2, "5-2": -2 } },
  ]);
});

test("пожелания преподавателя в его сетке: показать и изменить", async () => {
  const calls = mockApi();
  render(<App />);
  await lesson();
  fireEvent.click(screen.getByRole("button", { name: "Преподаватель" }));
  fireEvent.click(await screen.findByRole("button", { name: "Пожелания" }));
  const sel = (await screen.findByRole("combobox", { name: "Пожелание: Пт, 1-я пара" })) as HTMLSelectElement;
  await waitFor(() => expect(sel.value).toBe("-2"));
  expect(cell("5-1").className).toContain("pref-2");
  fireEvent.change(sel, { target: { value: "2" } });
  await screen.findByText(/Пожелание сохранено/);
  expect(calls.find((c) => c.method === "PATCH")!.body).toEqual({ set: { "5-1": 2 } });
  expect(cell("5-1").className).toContain("pref2");
  expect((await lesson()).getAttribute("draggable")).toBe("false"); // в режиме пожеланий не перетаскиваем
});

test("исключение на нечётной неделе отличает ноль от наследования", async () => {
  const calls = mockApi();
  render(<App />);
  await lesson();
  fireEvent.click(screen.getByRole("button", { name: "Преподаватель" }));
  fireEvent.click(await screen.findByRole("button", { name: "Пожелания" }));
  const sel = await screen.findByRole("combobox", { name: "Пожелание: Пт, 1-я пара" }) as HTMLSelectElement;
  fireEvent.click(screen.getByRole("checkbox", { name: "Только нечётная неделя" }));
  expect(sel.value).toBe("inherit");
  fireEvent.change(sel, { target: { value: "0" } });
  await waitFor(() => expect(sel.value).toBe("0"));
  fireEvent.change(sel, { target: { value: "inherit" } });
  await waitFor(() => expect(sel.value).toBe("inherit"));
  expect(cell("5-1").className).toContain("pref-2");
  expect(calls.filter((c) => c.method === "PATCH").map((c) => c.body)).toEqual([
    { week: "odd", set: { "5-1": 0 } },
    { week: "odd", reset: ["5-1"] },
  ]);
});

test("разовая уступка отправляется только для выбранного преподавателя", async () => {
  const calls = mockApi();
  render(<App />);
  await lesson();
  fireEvent.click(screen.getByText("Расширенные настройки расчёта"));
  fireEvent.click(screen.getByLabelText(/Разрешить одну пару/));
  await screen.findByText("Иванова · №15");
  fireEvent.change(screen.getByLabelText(/Кому/), { target: { value: "15" } });
  fireEvent.change(screen.getByLabelText("Секунд на вариант"), { target: { value: "10" } });
  fireEvent.change(screen.getByLabelText("Число вариантов"), { target: { value: "1" } });
  fireEvent.click(screen.getByText("Запустить с уступкой"));
  await screen.findByText(/Преподаватель №15/);
  expect(calls.find(c => c.url.endsWith("/runs"))?.body).toEqual(contract.request);
});

test("первый расчёт можно остановить по номеру до появления вариантов", async () => {
  const calls = mockApi({firstRun: true, canStop: true});
  render(<App pollMs={60000} />);
  fireEvent.click(await screen.findByText("Расширенные настройки расчёта"));
  fireEvent.change(screen.getByLabelText("Номер расчёта"), {target: {value: "31"}});
  fireEvent.click(screen.getByText("Открыть расчёт"));
  const stop = await screen.findByRole("button", {name: "Остановить и сохранить найденное"});
  fireEvent.click(stop);
  await screen.findByText(/остановка запрошена/);
  expect((stop as HTMLButtonElement).disabled).toBe(true);
  expect(calls.filter(c => c.method === "POST").map(c => c.url)).toEqual(["/api/v1/runs/31/cancel"]);
});

test("без права изменения запуска остановка недоступна", async () => {
  mockApi();
  render(<App pollMs={60000} />);
  await lesson();
  fireEvent.click(screen.getByText("Расширенные настройки расчёта"));
  fireEvent.change(screen.getByLabelText("Номер расчёта"), {target: {value: "31"}});
  fireEvent.click(screen.getByText("Открыть расчёт"));
  await screen.findByRole("heading", {name: "Расчёт №31"});
  expect(screen.queryByRole("button", {name: "Остановить и сохранить найденное"})).toBeNull();
});

test("открывает расчёт по номеру и показывает фактическую уступку без нового запуска", async () => {
  const calls = mockApi();
  render(<App />);
  await lesson();
  fireEvent.click(screen.getByText("Расширенные настройки расчёта"));
  fireEvent.change(screen.getByLabelText("Номер расчёта"), { target: { value: "41" } });
  fireEvent.click(screen.getByText("Открыть расчёт"));
  await screen.findByText(/Неделя 13, день 1, слоты 1-1 — 1 из 2/);
  expect(screen.getByText(/Вариант №7 · штраф 56/)).toBeTruthy();
  expect(calls.some(c => c.method === "POST")).toBe(false);
});

test("не отправляет недопустимую неделю и показывает отказ сервера при личном минимуме", async () => {
  const calls = mockApi({ rejectAllowance: true });
  render(<App />);
  await lesson();
  fireEvent.click(screen.getByText("Расширенные настройки расчёта"));
  fireEvent.click(screen.getByLabelText(/Разрешить одну пару/));
  await screen.findByText("Иванова · №15");
  fireEvent.change(screen.getByLabelText("Кому"), { target: { value: "15" } });
  const week = screen.getByLabelText("С недели");
  fireEvent.change(week, { target: { value: String(contract.invalidWeek) } });
  fireEvent.click(screen.getByText("Запустить с уступкой"));
  expect(calls.filter(c => c.method === "POST")).toHaveLength(0);
  fireEvent.change(week, { target: { value: "13" } });
  fireEvent.click(screen.getByText("Запустить с уступкой"));
  await screen.findByText(/Личный минимум преподавателя нельзя изменить/);
  expect(calls.filter(c => c.method === "POST")).toHaveLength(1);
  expect(screen.queryByText(/Расчёт №/)).toBeNull();
  fireEvent.change(screen.getByLabelText("Название сценария"), { target: { value: "Проверка" } });
  fireEvent.click(screen.getByText("Сохранить сценарий"));
  await waitFor(() => expect(calls.some(c => c.url.endsWith("/scenarios"))).toBe(true));
  await screen.findByText(/Личный минимум преподавателя нельзя изменить/);
  expect(screen.queryByText("Запустить сохранённый сценарий")).toBeNull();
});

test("предпросмотр показывает лимит и веса, не запускает расчёт и скрывается при правках", async () => {
  const calls = mockApi();
  render(<App />);
  await lesson();
  fireEvent.click(screen.getByText("Расширенные настройки расчёта"));
  fireEvent.click(screen.getByText("Профиль и параметры поиска"));
  fireEvent.change(screen.getByLabelText("Ядер"), {target: {value: "8"}});
  fireEvent.click(screen.getByText("Проверить настройки"));
  const panel = within(await screen.findByRole("region", {name: "Предпросмотр настроек"}));
  expect(panel.getByText("Лимит сервера, запрошено 8")).toBeTruthy();
  expect(panel.getByText(/Лексикографические уровни/)).toBeTruthy();
  fireEvent.click(panel.getByText(/отличий от встроенного профиля — 1/));
  expect(panel.getAllByText("91")).toHaveLength(2);
  const posts = calls.filter(c => c.method === "POST");
  expect(posts).toHaveLength(1);
  expect(posts[0].url.endsWith("/runs/preview")).toBe(true);
  expect(posts[0].body).toMatchObject({workers: 8});
  fireEvent.change(screen.getByLabelText("Ядер"), {target: {value: "1"}});
  expect(screen.queryByRole("region", {name: "Предпросмотр настроек"})).toBeNull();
});

test("возврат к открытой редакции восстанавливает параметры без записи на сервер", async () => {
  const calls = mockApi();
  render(<App />);
  await lesson();
  fireEvent.click(screen.getByText("Расширенные настройки расчёта"));
  fireEvent.click(screen.getByText("Сценарии семестра"));
  fireEvent.change(await screen.findByLabelText(/Открыть сценарий/), { target: { value: "8" } });
  await screen.findByText(/Данные семестра изменились/);
  fireEvent.change(screen.getByLabelText(/Начальное число/), { target: { value: "0" } });
  fireEvent.change(screen.getByLabelText("Название сценария"), { target: { value: "Опыт" } });
  fireEvent.click(screen.getByLabelText(/Разрешить одну пару/));
  await screen.findByText("Иванова · №15");
  const start = screen.getByText("Запустить сохранённый сценарий") as HTMLButtonElement;
  expect(start.disabled).toBe(true);
  const count = calls.length;
  fireEvent.click(screen.getByText("Вернуть редакцию №1"));
  expect((screen.getByLabelText(/Начальное число/) as HTMLInputElement).value).toBe("7");
  expect((screen.getByLabelText("Название сценария") as HTMLInputElement).value).toBe("Строгий");
  expect(screen.queryByLabelText("Кому")).toBeNull();
  expect(start.disabled).toBe(false);
  expect(calls).toHaveLength(count);
});

test("сброс новой формы удаляет отступления и недопустимые значения", async () => {
  const calls = mockApi();
  render(<App />);
  await lesson();
  fireEvent.click(screen.getByText("Расширенные настройки расчёта"));
  fireEvent.change(screen.getByLabelText("Секунд на вариант"), { target: { value: "1" } });
  fireEvent.click(screen.getByText("Добавить отступление"));
  await screen.findByText("Иванова · №15");
  fireEvent.click(screen.getByText("Сбросить настройки"));
  expect((screen.getByLabelText("Секунд на вариант") as HTMLInputElement).value).toBe("");
  expect(screen.queryByText("Удалить отступление")).toBeNull();
  expect(calls.some(c => c.method === "POST")).toBe(false);
});

test("сценарий открывается по номеру, копируется с уступкой и запускается после изменения", async () => {
  const calls = mockApi();
  render(<App />);
  await lesson();
  fireEvent.click(screen.getByText("Расширенные настройки расчёта"));
  fireEvent.click(screen.getByText("Сценарии семестра"));
  fireEvent.change(await screen.findByLabelText(/Открыть сценарий/), { target: { value: "8" } });
  await screen.findByText(/Данные семестра изменились/);
  fireEvent.change(screen.getByLabelText("Название сценария"), { target: { value: "Опыт" } });
  fireEvent.click(screen.getByLabelText(/Разрешить одну пару/));
  await screen.findByText("Иванова · №15");
  fireEvent.change(screen.getByLabelText(/Кому/), { target: { value: "15" } });
  fireEvent.change(screen.getByLabelText("С недели"), { target: { value: "9" } });
  fireEvent.click(screen.getByText("Сохранить копию"));
  await screen.findByText("Копия сценария №8");
  expect(calls.find(c => c.method === "POST")?.body).toMatchObject({
    name: "Опыт", parent_id: 8, options: { seed: 7, visit_allowance: { teacher_id: "15", from_week: 9 } },
  });
  fireEvent.change(screen.getByLabelText(/Начальное число/), { target: { value: "17" } });
  fireEvent.click(screen.getByText("Сохранить изменения"));
  await screen.findByText("Опыт · №9 · редакция 2");
  expect(calls.find(c => c.method === "PATCH")?.body).toMatchObject({ options: { seed: 17 } });
  fireEvent.click(screen.getByText("Запустить сохранённый сценарий"));
  await screen.findByText(/Расчёт №84/, { selector: "[aria-live=polite]" });
  expect(calls.some(c => c.method === "POST" && c.url.endsWith("/scenarios/9/runs"))).toBe(true);
});

test("просмотр пределов преподавателя не меняет сценарий", async () => {
  const calls = mockApi();
  render(<App />);
  await lesson();
  fireEvent.click(screen.getByText("Расширенные настройки расчёта"));
  fireEvent.click(screen.getByText("Правила преподавателя"));
  fireEvent.click(screen.getByRole("button", {name: "Загрузить преподавателей"}));
  const teacher = await screen.findByLabelText("Преподаватель для проверки");
  fireEvent.change(teacher, {target: {value: "15"}});
  fireEvent.click(screen.getByRole("button", {name: "Проверить пределы"}));
  await screen.findByText("Исходно 2, предел 1, отклонение до 1");
  screen.getByText("Действующего согласия на окна нет.");
  fireEvent.change(teacher, {target: {value: ""}});
  expect(screen.queryByText("Действующего согласия на окна нет.")).toBeNull();
  expect(calls.every(c => c.method === "GET")).toBe(true);
});

test("при отказе в доступе к правилам видна причина", async () => {
  mockApi({denyRules: true});
  render(<App />);
  await lesson();
  fireEvent.click(screen.getByText("Расширенные настройки расчёта"));
  fireEvent.click(screen.getByText("Правила преподавателя"));
  fireEvent.click(screen.getByRole("button", {name: "Загрузить преподавателей"}));
  fireEvent.change(await screen.findByLabelText("Преподаватель для проверки"), {target: {value: "15"}});
  fireEvent.click(screen.getByRole("button", {name: "Проверить пределы"}));
  await screen.findByText(/Нет доступа к правилам/);
  expect(screen.queryByText("Исходно 2, предел 1, отклонение до 1")).toBeNull();
});

test("индивидуальное правило сохраняет день, недели и кафедру и не допускает обратный период", async () => {
  const calls = mockApi();
  render(<App />);
  await lesson();
  fireEvent.click(screen.getByText("Расширенные настройки расчёта"));
  fireEvent.click(screen.getByText("Добавить отступление"));
  await screen.findByText("Иванова · №15");
  const controls = within(screen.getByRole("group", { name: "Отступление 1" }));
  const change = (label: string, value: string) => fireEvent.change(controls.getByLabelText(label), { target: { value } });
  change("Преподаватель", "15");
  change("Кафедра", "Кино");
  change("День недели", "1");
  change("Первая неделя", "13");
  change("Последняя неделя", "12");
  fireEvent.click(screen.getByText("Запустить с уступкой"));
  expect(calls.some(c => c.method === "POST")).toBe(false);
  change("Последняя неделя", "");
  fireEvent.click(screen.getByText("Запустить с уступкой"));
  await screen.findByText(/Индивидуальные отступления/);
  expect(calls.find(c => c.method === "POST")?.body).toMatchObject({teacher_allowances: [teacherContract]});
  fireEvent.click(screen.getByText("Удалить отступление"));
  expect(screen.getByText("Запустить строгий расчёт")).toBeTruthy();
});

test("проверка отступлений без переноса показывает данные выбранного варианта", async () => {
  const calls = mockApi();
  render(<App />);
  await lesson();
  fireEvent.click(screen.getByText("Отступления"));
  fireEvent.click(screen.getByRole("button", { name: "Проверить отступления" }));
  await screen.findByText("Разрешено сценарием");
  expect(checks(calls).at(-1)?.body).toEqual({ moves: [] });
  screen.getByText("Пн, 2-я пара");
  screen.getByText(/неделя 13, Пн/);
});

test("окно подгруппы включает обед", async () => {
  mockApi();
  render(<App />);
  await lesson();
  fireEvent.click(screen.getByText("Окна"));
  fireEvent.click(screen.getByRole("button", { name: "Показать окна" }));
  await screen.findByText(/140 мин \(включая обед 40 мин\)/);
  fireEvent.change(screen.getByLabelText("Группа или преподаватель"), { target: { value: "Петров" } });
  expect(screen.queryByText(/140 мин/)).toBeNull();
});

test("окна без согласия доступны только в сохранённом сценарии с тремя пределами", async () => {
  const calls = mockApi();
  render(<App />);
  await lesson();
  fireEvent.click(screen.getByText("Расширенные настройки расчёта"));
  fireEvent.click(screen.getByText("Добавить отступление"));
  await screen.findByText("Иванова · №15");
  const controls = within(screen.getByRole("group", { name: "Отступление 1" }));
  const change = (label: string, value: string) => fireEvent.change(controls.getByLabelText(label), { target: { value } });
  change("Правило", "teacher_gap_draft");
  change("Преподаватель", "15");
  expect(screen.queryByText("Запустить с уступкой")).toBeNull();
  expect(controls.queryByLabelText("Кафедра")).toBeNull();
  fireEvent.change(screen.getByLabelText("Название сценария"), { target: { value: "Проверка окон" } });
  change("Минут на окно с обедом", "140");
  change("Окон за день", "1");
  fireEvent.click(screen.getByText("Сохранить сценарий"));
  expect(calls.some(c => c.method === "POST")).toBe(false);
  change("Окон за неделю", "2");
  fireEvent.click(screen.getByText("Сохранить сценарий"));
  await waitFor(() => expect(calls.find(c => c.method === "POST" && c.url.endsWith("/scenarios"))?.body)
    .toMatchObject({options:{teacher_allowances:[
      {rule:"teacher_gap_draft", teacher_id:"15", minutes:140, per_day:1, per_week:2},
    ]}}));
});

test("проверка окон отделяет блокировку от пожеланий и позволяет обновить согласия", async () => {
  const calls = mockApi({gapCheck:true});
  render(<App />);
  await lesson();
  fireEvent.click(screen.getByText("Окна"));
  fireEvent.click(screen.getByRole("button", {name:"Показать окна"}));
  await screen.findByText("Окна препятствуют утверждению");
  fireEvent.click(screen.getByText("Отступления"));
  screen.getByText("Использованных отступлений нет.");
  expect(screen.getByText("140 минут, предел 120")).toBeTruthy();
  expect(screen.getByText("Минут до 120 (цель 110), превышение на 20")).toBeTruthy();
  fireEvent.click(screen.getByText(/Превышены пожелания/));
  expect(screen.getByText("Два окна, желательно одно")).toBeTruthy();
  const checks = () => calls.filter(c => c.url.endsWith("/check")).length;
  const before = checks();
  fireEvent.click(screen.getByRole("button", {name:"Обновить проверку"}));
  await waitFor(() => expect(checks()).toBe(before + 1));
});

test("нулевой вес сохраняется в копии, сброс возвращает профиль", async () => {
  const calls = mockApi();
  render(<App />);
  await lesson();
  fireEvent.click(screen.getByText("Расширенные настройки расчёта"));
  fireEvent.click(screen.getByText("Сценарии семестра"));
  fireEvent.change(await screen.findByLabelText(/Открыть сценарий/), {target: {value: "8"}});
  await screen.findByText(/Данные семестра изменились/);
  fireEvent.click(screen.getByText(/Ручные веса/));
  fireEvent.click(screen.getByText("Загрузить критерии и проверить веса"));
  fireEvent.change(await screen.findByLabelText(/Окна преподавателей/), {target: {value: "0"}});
  fireEvent.click(screen.getByText("Проверить настройки"));
  expect(await screen.findByText(/отличий от выбранного профиля — 1/)).toBeTruthy();
  expect(screen.getByText("Вручную")).toBeTruthy();
  fireEvent.click(screen.getByText("Сохранить копию"));
  await waitFor(() => expect(calls.find(c => c.method === "POST" && c.url.endsWith("/scenarios"))?.body)
    .toMatchObject({parent_id: 8, options: {weight_overrides: {teacher_gaps: 0}}}));
  await waitFor(() => expect(calls.some(c => c.url.endsWith("/scenarios/9"))).toBe(true));
  await screen.findByText(/Копия сценария №8/);
  fireEvent.click(screen.getByText("Проверить настройки"));
  const preview = within(await screen.findByRole("region", {name: "Предпросмотр настроек"}));
  expect(preview.getByText("Из сценария")).toBeTruthy();
  fireEvent.change(screen.getByLabelText(/Окна преподавателей/), {target: {value: "10"}});
  fireEvent.click(screen.getByText("Проверить настройки"));
  await screen.findByText(/отличий от встроенного профиля — 0/);
  expect(screen.getByText("Вручную")).toBeTruthy();
  fireEvent.click(screen.getByText("Сбросить все веса"));
  fireEvent.click(screen.getByText("Проверить настройки"));
  await waitFor(() => expect(calls.at(-1)?.body).toMatchObject({weight_overrides: {}}));
  expect(calls.some(c => c.url.endsWith("/runs"))).toBe(false);
});

test("порядок уровней сохраняется в копии, сброс режима снимает ручные уровни", async () => {
  const calls = mockApi();
  render(<App />);
  await lesson();
  fireEvent.click(screen.getByText("Расширенные настройки расчёта"));
  fireEvent.click(screen.getByText("Сценарии семестра"));
  fireEvent.change(await screen.findByLabelText(/Открыть сценарий/), {target: {value: "8"}});
  await screen.findByText(/Данные семестра изменились/);
  fireEvent.click(screen.getByText("Режим и приоритеты"));
  const mode = () => screen.getByLabelText(/Режим оптимизации/);
  fireEvent.change(mode(), {target: {value: "lex"}});
  fireEvent.click(screen.getByText("Загрузить критерии приоритета"));
  fireEvent.change(await screen.findByLabelText("Добавить уровень"), {target: {value: "teacher_gaps"}});
  fireEvent.change(screen.getByLabelText("Добавить уровень"), {target: {value: "group_pref"}});
  expect(screen.queryByLabelText("Добавить уровень")).toBeNull();
  fireEvent.click(screen.getByLabelText("Поднять уровень 2"));
  fireEvent.click(screen.getByText("Проверить настройки"));
  expect(await screen.findByText(/Порядок уровней · вручную/)).toBeTruthy();
  fireEvent.click(screen.getByText("Сохранить копию"));
  await screen.findByText(/Копия сценария №8/);
  expect(calls.find(c => c.method === "POST" && c.url.endsWith("/scenarios"))?.body)
    .toMatchObject({parent_id: 8, options: {optimization: {mode: "lex", lex_levels: [["group_pref"], ["teacher_gaps"]]}}});
  fireEvent.click(screen.getByText("Режим и приоритеты"));
  fireEvent.click(screen.getByText("Проверить настройки"));
  await screen.findByText(/Порядок уровней · из сценария/);
  expect(screen.getByText(/режим из сценария/)).toBeTruthy();
  fireEvent.click(screen.getByLabelText("Убрать Окна преподавателей"));
  fireEvent.change(screen.getByLabelText("Добавить в уровень 1"), {target: {value: "teacher_gaps"}});
  fireEvent.click(screen.getByText("Вернуть уровни профиля"));
  fireEvent.change(mode(), {target: {value: "weighted"}});
  fireEvent.click(screen.getByText("Проверить настройки"));
  await screen.findByText(/режим задан вручную/);
  expect(calls.at(-1)?.body).toMatchObject({optimization: {mode: "weighted"}});
  fireEvent.change(mode(), {target: {value: "profile"}});
  fireEvent.click(screen.getByText("Сохранить изменения"));
  await waitFor(() => expect(calls.find(c => c.method === "PATCH")?.body).toMatchObject({options: {optimization: null}}));
  expect(calls.some(c => c.url.endsWith("/runs"))).toBe(false);
});

test("массовое отступление с исключением, смена группы и проверка области", async () => {
  const calls = mockApi();
  render(<App />);
  await lesson();
  fireEvent.click(screen.getByText("Расширенные настройки расчёта"));
  fireEvent.click(screen.getByText("Добавить отступление"));
  await screen.findByText("Иванова · №15");
  const controls = within(screen.getByRole("group", {name: "Отступление 1"}));
  const change = (label: string, value: string) => fireEvent.change(controls.getByLabelText(label), {target:{value}});
  fireEvent.click(controls.getByText("Загрузить группы и курсы"));
  await controls.findByLabelText("Группа или курс");
  change("Группа или курс", "group:42");
  change("Исключить преподавателя", "15");
  fireEvent.click(controls.getByText("Вернуть Иванова №15"));
  change("Группа или курс", "course:2");
  change("Исключить преподавателя", "15");
  change("Первая неделя", "13");
  fireEvent.click(screen.getByText("Проверить настройки"));
  expect(await screen.findByText("Подходящих преподавателей — 1")).toBeTruthy();
  expect(screen.getByText(/закреплений 3/)).toBeTruthy();
  expect(screen.getByText(/Курс 2 · Кроме №15/)).toBeTruthy();
  expect(calls.at(-1)?.body).toMatchObject({teacher_allowances:[{course:2,exclude_teacher_ids:["15"],from_week:13}]});
  fireEvent.click(controls.getByLabelText("Все преподаватели семестра"));
  expect(controls.queryByLabelText("Группа или курс")).toBeNull();
  expect(screen.queryByText("Подходящих преподавателей — 1")).toBeNull();
  fireEvent.click(screen.getByText("Проверить настройки"));
  await screen.findByText(/Все преподаватели · Кроме №15/);
  const last = calls.at(-1)?.body as {teacher_allowances: object[]};
  expect(last.teacher_allowances[0]).toMatchObject({all_teachers:true,exclude_teacher_ids:["15"]});
  expect(last.teacher_allowances[0]).not.toHaveProperty("course");
  change("Правило","teacher_gap_draft");
  expect(controls.queryByLabelText("Все преподаватели семестра")).toBeNull();
  expect(controls.getByLabelText("Преподаватель")).toBeTruthy();
  expect(calls.every(c => c.method !== "POST" || c.url.endsWith("/preview"))).toBe(true);
});

test("правила аудитории сохраняются для выбранного занятия и сбрасываются явно", async () => {
  const calls = mockApi();
  render(<App />);
  await lesson();
  fireEvent.click(screen.getByText("Аудитории и оборудование занятий"));
  fireEvent.click(screen.getByText("Загрузить занятия"));
  fireEvent.change(await screen.findByLabelText("Занятие семестра"), {target:{value:"42"}});
  for (const [room, policy, department] of [["7", "forbid", "Кино"], ["", "any", ""]]) {
    fireEvent.change(screen.getByLabelText("Обязательная аудитория"), {target:{value:room}});
    fireEvent.change(screen.getByLabelText("Аудитории с ПК"), {target:{value:policy}});
    fireEvent.click(screen.getByLabelText("Павильон по средам"));
    fireEvent.change(screen.getByLabelText("Кафедра занятия"), {target:{value:department}});
    fireEvent.click(screen.getByText("Сохранить правила аудитории"));
    await screen.findByText("Правила занятия сохранены.");
    expect(calls.at(-1)).toMatchObject({method:"PATCH",url:"/api/v1/semesters/1/room-rules/42",
      body:{required_room_id:Number(room) || null,pc_policy:policy,department,pavilion:Boolean(room)}});
  }
});

test("гипотеза сохраняется в копию только по выбору диспетчера", async () => {
  const calls = mockApi();
  render(<App />);
  await lesson();
  fireEvent.click(screen.getByText("Расширенные настройки расчёта"));
  fireEvent.change(screen.getByLabelText("Номер расчёта"), {target: {value: "45"}});
  fireEvent.click(screen.getByText("Открыть расчёт"));
  await screen.findByText("Время поиска истекло");
  expect(screen.getByText("Гипотеза")).toBeTruthy();
  expect(calls.filter(c => c.method === "POST")).toHaveLength(0);
  fireEvent.change(screen.getByLabelText("Название копии"), {target:{value:"Проверка"}});
  fireEvent.click(screen.getByText("Создать копию без запуска"));
  await screen.findByText(/Проверка · №9/);
  expect(calls.filter(c => c.method === "POST")).toEqual([{
    method:"POST",url:"/api/v1/semesters/1/scenarios",body:{name:"Проверка",proposal:{run_id:45,index:0}},
  }]);
});
