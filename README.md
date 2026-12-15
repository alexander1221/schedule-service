# Сервис расписания колледжа

[Дорожная карта версии 1.0](ROADMAP.md) · [Ход работ](https://github.com/alexander1221/schedule-service/issues/9)

Сервис составляет семестровое расписание по учебной нагрузке, доступности преподавателей и аудиторий. Диспетчер загружает данные из Excel, проверяет ограничения, рассчитывает варианты и выбирает расписание для утверждения.

- **Подготовка данных.** Нагрузка поддерживает потоки, подгруппы, синхронные блоки английского и занятия через неделю. Преподаватель может отметить пары, когда он доступен только онлайн.
- **Предпроверка.** Сервис сопоставляет занятия преподавателя или группы с подходящими слотами первых двух недель. Даже если для каждой дисциплины по отдельности есть время, проверка может обнаружить общий дефицит. После предпроверки варианты строит решатель OR-Tools CP-SAT.
- **Короткие курсы.** Для дисциплины или блока можно задать первые N недель семестра, а для преподавателя — день или пару, которые должны освободиться с выбранной недели. Остальные занятия продолжаются по утверждённому варианту.
- **Работа с вариантом.** В интерфейсе диспетчера `/app/` доступны сетки групп, преподавателей и аудиторий, проверка переносов, сравнение и утверждение вариантов. Для выбранной учебной недели можно посмотреть свободные аудитории и часы к табелю. Расписание выгружается в Excel и календарь ICS.

[Руководство диспетчера](docs/USER_GUIDE.md) · [Формат книг XLSX](docs/XLSX_FORMAT.md) · [API](docs/API.md) · [MCP для агента](docs/MCP.md)

Версия пакета — `0.14.0`. Изменения ветки `main` после этой версии перечислены в [журнале изменений](CHANGELOG.md). Для установки и сопровождения см. [руководство по развёртыванию](docs/deployment/deployment-guide.md) и [порядок проверок и выпуска](docs/deployment/CI_CD.md).

## Быстрый старт

Linux / macOS / WSL2:
```bash
bash setup.sh                       # 6 шагов: Python → .venv → зависимости → (dev) → БД и пример данных → проверка
source .venv/bin/activate

# веб-админка (SQLite в data/dev.sqlite3, синтетический семестр уже загружен)
python manage.py createsuperuser    # вход по почте
python manage.py runserver          # http://127.0.0.1:8000/admin/
python manage.py solve_worker       # во втором окне: обработчик кнопки «Построить расписание»
# интерфейс диспетчера http://127.0.0.1:8000/app/ — собрать один раз (Node.js 22.12+):
#   cd frontend && npm ci && npm run build
python manage.py solve_semester 1 --time 120 --variants 3   # или расчёт прямо в окне, без очереди

# или ядро напрямую, без БД
python schedule_cli.py solve data/problem.json -o output/schedule.json --time 120 --variants 3
python schedule_cli.py validate data/problem.json output/schedule_v1.json --issues
```

PostgreSQL, переменные окружения, команды `manage.py` и возможности админки — [docs/WEB.md](docs/WEB.md).
Форматы xlsx — [docs/XLSX_FORMAT.md](docs/XLSX_FORMAT.md).

Windows — двойной щелчок по `windows_first_run.bat` или см. [README_WINDOWS.md](README_WINDOWS.md).

Разработчику: `bash setup.sh --dev`, затем `pytest` (быстрые тесты ядра и веба, ~2 мин) и
`pytest --slow` (плюс решатель на полной синтетике). Веб-тесты на PostgreSQL:
`DB_ENGINE=postgres DB_HOST=... pytest tests_web`.

## Команды ядра (`schedule_cli.py`)

| Команда | Что делает |
|---|---|
| `generate -o data/problem.json --planted data/planted.json --tightness 0.5` | синтетическая задача масштаба колледжа (25 групп, 45 преподавателей, 25 аудиторий, 2 языковых блока, потоки, подгруппы, онлайн, мигающие пары, объединения, закрепления) + посаженное допустимое расписание |
| `precheck data/problem.json` | мгновенные проверки разрешимости с понятными сообщениями |
| `solve data/problem.json -o out.json --time 120 --variants 3 --min-diff 10 --preset default` | построить варианты; `--reference old.json` — пересборка с минимальными изменениями; пресеты: `default`, `teachers_first`, `students_first`, `lex` |
| `validate data/problem.json out.json --issues --json report.json` | независимая проверка любого расписания (в т.ч. исправленного вручную) и сводка проблем |
| `show data/problem.json out.json ИС-11 --week even` | сетка группы / преподавателя / аудитории на неделю (`*` — мигающая пара) |
| `bench --seeds 3 --tightness 0.3 0.7 1.0 --time 60` | время до первого решения и качество на синтетике |

Коды выхода: 0 — успех; 1 — ошибка ввода/окружения; 2 — расписание не построено; 3 — есть жёсткие нарушения.

## Системные требования

| | Минимум | Рекомендовано (сервер) |
|---|---|---|
| ОС | Linux x86_64/aarch64, macOS 11+, Windows 10/11 x64 | Linux x86_64 |
| Python | 3.12 | 3.13 |
| CPU | 2 ядра | 8 ядер (CP-SAT использует все) |
| RAM | 4 ГБ | 16 ГБ |
| Диск | 450 МБ (окружение) | 1 ГБ (+ офлайн-колёса) |
| СУБД | SQLite 3.37+ (встроена в Python) | PostgreSQL 15+ |
| GPU | не нужен | — |

Python 3.12 — минимум Django 6.1.2; 3.14 — последний с колёсами ortools 9.15.6755.
PostgreSQL 15+ — минимум Django 6.1.

## Что на что похоже на синтетике

`bench --seeds 2 --tightness 0.5 1.0 --time 120` в контейнере разработки: 2 ядра, параллельно шли
другие задачи — то есть заметно хуже целевого сервера.

| seed | Теснота | Первое допустимое | Штраф за 120 с | Посаженное случайное | Жёстких нарушений |
|---|---|---|---|---|---|
| 1 | 0.5 | 2,2 с | 5 096 | 28 372 | 0 |
| 1 | 1.0 | 1,9 с | 13 902 | 55 013 | 0 |
| 2 | 0.5 | 2,3 с | 1 000 | 35 130 | 0 |
| 2 | 1.0 | 1,9 с | 13 138 | 27 447 | 0 |

Ориентир ТЗ «первое решение за секунды» выполнен. «Хорошее за 1–5 минут» и «5 вариантов за
10–20 минут» нужно подтвердить `bench` на сервере организации (8 ядер): решатель не доказывает
оптимальность за это время, качество продолжает расти с ростом времени и числа ядер.

## Структура проекта

```
schedule_service/
├── README.md                   # этот файл
├── README_WINDOWS.md           # установка и особенности Windows
├── REPRODUCIBILITY.md          # как восстановить окружение через 5–10 лет
├── CHANGELOG.md                # версии, обоснования решений, проверенные факты
├── pyproject.toml              # метаданные, ruff/mypy/pytest
├── uv.lock                     # lock для uv (все платформы)
├── requirements.txt            # верхнеуровневые pin'ы с комментариями
├── requirements-dev.txt        # + pytest, pytest-django, ruff, mypy
├── requirements-lock.txt       # полный lock с SHA256 (pip --require-hashes)
├── requirements-dev-lock.txt   # полный lock для разработки с SHA256
├── environment.yml             # Conda-альтернатива (не основной путь)
├── setup.sh                    # установка Linux/macOS, 6 шагов
├── setup.ps1                   # то же для Windows (чистый ASCII)
├── windows_first_run.bat       # запуск setup.ps1 двойным щелчком
├── verify_install.py           # проверка окружения + smoke-test решателя
├── schedule_cli.py             # ГЛАВНЫЙ CLI ядра (заголовок I–VII — описание ядра)
├── manage.py                   # точка входа Django
├── scheduler/
│   ├── domain.py               # доменная модель (Problem, WorkloadItem, SyncBlock, Schedule…)
│   ├── criteria.py             # мягкие критерии, веса, пресеты, режимы
│   ├── defaults.py             # значения [уточнить]: сетки смен, лимиты курсов
│   ├── precheck.py             # быстрые проверки разрешимости
│   ├── validator.py            # независимый валидатор (не импортирует решатель)
│   ├── compare.py              # сравнение двух расписаний: переносы, смены аудиторий, кого затронуло
│   ├── generator.py            # синтетика с посаженным решением
│   ├── matching.py             # паросочетание «занятия → аудитории», нарушение условия Холла
│   ├── reports.py              # часы к табелю
│   ├── serialization.py        # JSON-формат задачи и расписания (снимок JSONB)
│   ├── cli.py                  # реализация команд
│   └── solver/
│       ├── base.py             # протокол Solver, параметры, прогресс, результат
│       ├── cpsat.py            # CP-SAT: слоты, варианты, пересборка, диагностика
│       └── rooms.py            # этап 2: аудитории (задача о назначениях)
├── webapp/                     # Django-проект: settings (из переменных окружения), urls, wsgi/asgi
├── frontend/                   # интерфейс диспетчера: React + TypeScript (Vite), docs/FRONTEND.md
├── mcp_server/                 # MCP-сервер агента диспетчера (python -m mcp_server), mcp 1.x и 2.x
├── api/                        # API /api/v1/ (django-ninja): routes.py, schemas.py, auth.py (токен или сессия)
├── accounts/                   # пользователь с входом по почте, белый список адресов, токены API
├── timetable/                  # Django-приложение расписания
│   ├── models.py               # семестр, справочники, нагрузка, блоки, закрепления, варианты
│   ├── admin.py                # админка диспетчера: фильтры, массовые операции, импорт/экспорт
│   ├── widgets.py              # сетка предпочтений «дни × пары» −2…+2
│   ├── services/problem.py     # БД → задача ядра и обратно
│   ├── services/variants.py    # запуск решателя, сохранение и чтение вариантов
│   ├── xlsx/                   # импорт/экспорт нагрузки и справочников
│   ├── importers/              # черновик из текущего расписания учебного отдела
│   ├── services/views.py       # сетки группы/преподавателя/аудитории, поиск свободных аудиторий
│   ├── services/runs.py        # фоновые расчёты: очередь в БД, прогресс, остановка
│   ├── management/commands/    # create_semester, seed_synthetic, init_roles, export_problem, solve_semester, solve_worker, draft_from_schedule
│   └── templates/admin/        # страницы проверки, импорта, массового создания
├── tests/                      # тесты ядра: правила валидатора, решатель, синтетика
├── tests_web/                  # тесты веб-части (pytest-django): модели, сервисы, xlsx, админка
├── docs/
│   ├── ARCHITECTURE.md         # устройство и обоснования
│   ├── WEB.md                  # Django: переменные, команды, админка, модель данных
│   ├── XLSX_FORMAT.md          # шаблоны импорта/экспорта
│   ├── OPEN_QUESTIONS.md       # [уточнить]: что заложено по умолчанию
│   └── TROUBLESHOOTING.md      # типовые проблемы
├── .github/workflows/ci.yml    # CI: ruff, mypy, pytest (SQLite и PostgreSQL)
├── data/                       # gitignored: задачи (problem.json), dev.sqlite3
└── output/                     # gitignored: расписания, отчёты, бенчмарки
```

Внешних моделей и данных у проекта нет — скриптов `download_*` нет, шаг 5 установки применяет
миграции и генерирует пример данных локально.

## Дальше

* Полное руководство для студентов: установка, Docker-проверки, копии, восстановление и передача — [docs/deployment/README.md](docs/deployment/README.md).
* Ответы учебного отдела и что ещё открыто — [docs/OPEN_QUESTIONS.md](docs/OPEN_QUESTIONS.md).
* Устройство решателя — [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).
* Воспроизводимость и офлайн-установка — [REPRODUCIBILITY.md](REPRODUCIBILITY.md).
* Веб-часть — [docs/WEB.md](docs/WEB.md).
* Интерфейс диспетчера и его сборка — [docs/FRONTEND.md](docs/FRONTEND.md).
