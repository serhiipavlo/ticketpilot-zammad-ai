"""CLI: python -m datagen generate|report|sample"""

import argparse
import os
import sys

from .config import load_config
from .pipeline import generate_all
from .report import run_report, sample_tickets
from .writers import write_jsonl, write_manifest


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    p = argparse.ArgumentParser(prog="datagen",
                                description="Генератор синтетичних даних TicketPilot")
    sub = p.add_subparsers(dest="cmd", required=True)

    g = sub.add_parser("generate", help="згенерувати всі датасети")
    g.add_argument("--out", default="data", help="каталог виводу (default: data)")
    g.add_argument("--config", help="JSON-файл з перевизначенням параметрів GenConfig")
    g.add_argument("--seed", type=int)
    g.add_argument("--tickets-per-month", type=int, dest="tickets_per_month")
    g.add_argument("--customers", type=int)
    g.add_argument("--baseline-months", type=int, dest="baseline_months")
    g.add_argument("--pilot-weeks", type=int, dest="pilot_weeks")

    r = sub.add_parser("report", help="валідаційний звіт по згенерованих даних")
    r.add_argument("--data", default="data")

    s = sub.add_parser("sample", help="показати приклади тікетів з розміткою")
    s.add_argument("--data", default="data")
    s.add_argument("-n", type=int, default=3)
    s.add_argument("--phase", default="pilot", choices=["baseline", "pilot"])

    v = sub.add_parser("serve", help="локальний демо-фронтенд поверх згенерованих даних")
    v.add_argument("--data", default="data")
    v.add_argument("--port", type=int, default=8765)

    args = p.parse_args(argv)

    if args.cmd == "generate":
        cfg = load_config(args.config, {
            "seed": args.seed,
            "tickets_per_month": args.tickets_per_month,
            "customers": args.customers,
            "baseline_months": args.baseline_months,
            "pilot_weeks": args.pilot_weeks,
        })
        datasets = generate_all(cfg)
        files = []
        for rel, rows in datasets.items():
            write_jsonl(os.path.join(args.out, rel), rows)
            files.append((rel, len(rows)))
        write_manifest(args.out, cfg, files)
        print(f"Згенеровано в {args.out}\\ (seed={cfg.seed}):")
        for rel, count in files:
            print(f"  {rel:<38} {count:>7} рядків")
    elif args.cmd == "report":
        run_report(args.data)
    elif args.cmd == "serve":
        from .server import serve
        serve(args.data, args.port)
    else:
        sample_tickets(args.data, args.n, args.phase)


if __name__ == "__main__":
    main()
