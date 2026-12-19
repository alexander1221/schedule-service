"""Клиент расчётов REST API. python -m mcp_server.service_cli --help."""

import argparse
import json
import os
import sys
from urllib.parse import urlsplit

from .calculations import describe, start_run
from .client import ApiClient, ApiError


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server", required=True)
    parser.add_argument("--json", action="store_true")
    commands = parser.add_subparsers(dest="action", required=True)
    start = commands.add_parser("start")
    start.add_argument("semester", type=int)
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
        start.add_argument("--" + flag, type=int)
    start.add_argument("--name-prefix")
    commands.add_parser("status").add_argument("id", type=int)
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
        run = (
            start_run(
                api,
                args.semester,
                args.teacher,
                args.from_week,
                reference_variant_id=args.reference,
                time_limit_s=args.seconds,
                variants=args.variants,
                workers=args.workers,
                seed=args.seed,
                min_diff=args.min_diff,
                preset_id=args.preset_id,
                name_prefix=args.name_prefix,
            )
            if args.action == "start"
            else api.get(f"/runs/{args.id}")
        )
        print(json.dumps(run, ensure_ascii=False) if args.json else describe(run))
        return 3 if run["status"] in ("failed", "cancelled") else 0
    except (ApiError, ValueError, KeyError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False) if args.json else str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
