"""Клиент расчётов REST API. python -m mcp_server.service_cli --help."""

import argparse
import json
import os
import sys
from typing import Any
from urllib.parse import urlsplit

from .calculations import (
    departure_text,
    describe,
    gap_report_text,
    scenario_text,
    start_run,
    stop_summary,
    teacher_rules_text,
)
from .client import ApiClient, ApiError


def _options(args: argparse.Namespace) -> dict[str, Any]:
    rules = None
    if args.teacher_allowances is not None:
        rules = json.loads(args.teacher_allowances)
        if not isinstance(rules, list) or getattr(args, "strict", False):
            raise ApiError("Укажите список отступлений без --strict")
    weights = json.loads(args.weights) if args.weights is not None else None
    if args.weights is not None and not isinstance(weights, dict):
        raise ApiError("Укажите веса объектом JSON")
    optimization = None
    if args.mode in ("weighted", "lex"):
        optimization = {"mode": args.mode}
    if args.levels is not None:
        if args.mode != "lex":
            raise ApiError("--levels требует --mode lex")
        optimization = {"mode": "lex", "lex_levels": json.loads(args.levels)}
    return dict(
        optimization=optimization,
        weight_overrides=weights,
        teacher_allowances=rules,
        reference_variant_id=args.reference,
        time_limit_s=args.seconds,
        variants=args.variants,
        workers=args.workers,
        seed=args.seed,
        min_diff=args.min_diff,
        preset_id=args.preset_id,
        name_prefix=args.name_prefix,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server", required=True)
    parser.add_argument("--json", action="store_true")
    commands = parser.add_subparsers(dest="action", required=True)
    rooms = commands.add_parser("room-rules", help="Аудитории и правила занятий")
    rooms.add_argument("semester", type=int)
    change = commands.add_parser("set-room-rule", help="Заменить правила аудитории занятия")
    change.add_argument("semester", type=int)
    change.add_argument("item", type=int)
    change.add_argument(
        "rule", help="JSON с required_room_id, pc_policy, department и необязательным pavilion (true/false)"
    )
    rules = commands.add_parser("teacher-rules", help="Правила преподавателя и пределы отступлений")
    rules.add_argument("semester", type=int)
    rules.add_argument("teacher", type=int)
    review = commands.add_parser("departures", help="Отступления и препятствия утверждению")
    review.add_argument("id", type=int)
    review.add_argument("--moves", default="[]", help="Предварительные переносы в JSON")
    gaps = commands.add_parser("gaps")
    gaps.add_argument("id", type=int)
    gaps.add_argument("--full", action="store_true", help="С --json вернуть полный результат проверки")
    preview = commands.add_parser("preview", help="Проверить настройки без запуска")
    preview.add_argument("semester", type=int)
    start = commands.add_parser("start")
    start.add_argument("semester", type=int)
    commands.add_parser("scenarios").add_argument("semester", type=int)
    create = commands.add_parser("scenario-create")
    create.add_argument("semester", type=int)
    create.add_argument("--name", required=True)
    create.add_argument("--parent", type=int)
    create.add_argument(
        "--proposal",
        type=int,
        nargs=2,
        metavar=("RUN_ID", "INDEX"),
        help="Сохранить предложение из расчёта без запуска, индекс начинается с нуля",
    )
    edit = commands.add_parser("scenario-edit")
    edit.add_argument("id", type=int)
    edit.add_argument("--name")
    for action in ("scenario-show", "scenario-run"):
        commands.add_parser(action).add_argument("id", type=int)
    for command in (start, create, edit, preview):
        command.add_argument("--mode", choices=["profile", "weighted", "lex"], help="profile сбрасывает ручной режим")
        command.add_argument("--levels", help="Уровни для --mode lex, JSON-массив списков критериев")
        command.add_argument("--weights", help="Ручные веса в JSON, {} для сброса")
        command.add_argument(
            "--teacher-allowances",
            help="Правила в JSON (teacher_id, department, group_id, course, all_teachers, exclude_teacher_ids)",
        )
        for flag in (
            "teacher",
            "from-week",
            "reference",
            "seconds",
            "variants",
            "workers",
            "seed",
            "min-diff",
            "preset-id",
        ):
            command.add_argument("--" + flag, type=int)
        command.add_argument("--name-prefix")
        if command is not start:
            command.add_argument("--strict", action="store_true")
            command.add_argument("--new", action="store_true", help="Сбросить эталон")
            command.add_argument("--default-preset", action="store_true")
            command.add_argument("--default-workers", action="store_true")
    commands.add_parser("status").add_argument("id", type=int)
    commands.add_parser("stop", help="Снять с очереди или запросить остановку расчёта").add_argument("id", type=int)
    args = parser.parse_args(argv)
    try:
        url = urlsplit(args.server)
        if (
            not url.hostname
            or url.username is not None
            or url.query
            or url.fragment
            or not (
                url.scheme == "https" or (url.scheme == "http" and url.hostname in ("localhost", "127.0.0.1", "::1"))
            )
        ):
            raise ApiError("Укажите HTTPS-сервер или локальный HTTP-сервер")
        token = os.getenv("RASPISANIE_TOKEN", "").strip()
        if not token:
            raise ApiError("Задайте RASPISANIE_TOKEN")
        api = ApiClient(args.server, token)
        if args.action == "stop":
            run = api.post(f"/runs/{args.id}/cancel")
            print(json.dumps(run, ensure_ascii=False) if args.json else stop_summary(run))
            return 0
        if args.action in ("room-rules", "set-room-rule"):
            path = f"/semesters/{args.semester}/room-rules"
            if args.action == "room-rules":
                result = api.get(path)
            else:
                rule = json.loads(args.rule)
                if not isinstance(rule, dict):
                    raise ApiError("Укажите правило объектом JSON")
                result = api.patch(f"{path}/{args.item}", rule)
            print(json.dumps(result, ensure_ascii=False, indent=None if args.json else 2))
            return 0
        if args.action == "teacher-rules":
            data = api.get(f"/semesters/{args.semester}/teachers/{args.teacher}/rules")
            print(json.dumps(data, ensure_ascii=False) if args.json else teacher_rules_text(data))
            return 0
        if args.action == "departures":
            moves = json.loads(args.moves)
            if not isinstance(moves, list):
                raise ApiError("Укажите список переносов")
            report = api.post(f"/variants/{args.id}/check", {"moves": moves})
            print(json.dumps(report, ensure_ascii=False) if args.json else departure_text(report))
            return 0
        if args.action == "gaps":
            if args.full and not args.json:
                raise ApiError("--full требует --json")
            report = api.post(f"/variants/{args.id}/check", {"moves": []})
            data = report if args.full else report["gaps"]
            print(json.dumps(data, ensure_ascii=False) if args.json else gap_report_text(report))
            return 0
        if args.action == "scenarios":
            items = api.get(f"/semesters/{args.semester}/scenarios")
            print(
                json.dumps(items, ensure_ascii=False)
                if args.json
                else "\n\n".join(map(scenario_text, items)) or "Нет сценариев"
            )
            return 0
        if args.action in ("scenario-create", "scenario-edit", "scenario-show", "preview"):
            if args.action == "scenario-show":
                item = api.get(f"/scenarios/{args.id}")
            else:
                options = {k: v for k, v in _options(args).items() if v is not None}
                for reset, key in (
                    (args.mode == "profile", "optimization"),
                    (args.new, "reference_variant_id"),
                    (args.default_preset, "preset_id"),
                    (args.default_workers, "workers"),
                ):
                    if reset:
                        if key in options:
                            raise ApiError(f"Нельзя одновременно задать и сбросить {key}")
                        options[key] = None
                if args.teacher is not None or args.from_week is not None:
                    if args.teacher_allowances is not None:
                        raise ApiError("Нельзя совместить --teacher-allowances с --teacher или --from-week")
                    if args.strict or args.teacher is None or args.from_week is None:
                        raise ApiError("Укажите преподавателя и неделю вместе или выберите --strict")
                    options["visit_allowance"] = {"teacher_id": str(args.teacher), "from_week": args.from_week}
                    options["teacher_allowances"] = []
                elif options.get("teacher_allowances"):
                    options["visit_allowance"] = None
                elif args.strict:
                    options["visit_allowance"] = None
                    options["teacher_allowances"] = []
                if args.action == "preview":
                    result = api.post(f"/semesters/{args.semester}/runs/preview", options)
                    print(json.dumps(result, ensure_ascii=False, indent=None if args.json else 2))
                    return 0
                body = {"name": args.name, "options": options}
                if args.action == "scenario-create":
                    if args.proposal:
                        body["proposal"] = {"run_id": args.proposal[0], "index": args.proposal[1]}
                    item = api.post(f"/semesters/{args.semester}/scenarios", {**body, "parent_id": args.parent})
                else:
                    item = api.patch(f"/scenarios/{args.id}", body)
            print(json.dumps(item, ensure_ascii=False) if args.json else scenario_text(item))
            return 0
        if args.action == "scenario-run":
            run = api.post(f"/scenarios/{args.id}/runs")
        elif args.action == "start":
            run = start_run(api, args.semester, args.teacher, args.from_week, **_options(args))
        else:
            run = api.get(f"/runs/{args.id}")
        print(json.dumps(run, ensure_ascii=False) if args.json else describe(run))
        return 3 if run["status"] in ("failed", "cancelled") else 0
    except (ApiError, ValueError, KeyError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False) if args.json else str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
