#!/usr/bin/env python3
"""Загрузка аккаунтов на склад.

Формат файла: одна строка = один аккаунт.
  login:password
  login:password:дополнительно
  login,password,дополнительно

Примеры:
  python3 import_stock.py accounts.txt                # основные аккаунты
  python3 import_stock.py bonus.txt --kind bonus      # бонусные (за отзыв)
  python3 import_stock.py --show                      # показать остатки
  python3 import_stock.py accounts.txt --check        # проверить, что будет загружено (без записи)
"""
from __future__ import annotations

import sys
from pathlib import Path

import config
import db


def parse_line(line: str) -> tuple[str, str, str] | None:
    line = line.strip()
    if not line or line.startswith("#"):
        return None
    if "|" in line:
        parts = [p.strip() for p in line.split("|", 2)]
    elif ":" in line:
        parts = [p.strip() for p in line.split(":", 2)]
    elif "," in line:
        parts = [p.strip() for p in line.split(",", 2)]
    else:
        parts = [line]
    if len(parts) < 2 or not parts[0] or not parts[1]:
        return None
    while len(parts) < 3:
        parts.append("")
    return parts[0], parts[1], parts[2]


def main() -> None:
    args = sys.argv[1:]
    if not args or args[0] in ("-h", "--help"):
        print(__doc__)
        return
    if args[0] == "--show":
        db.init_db()
        s = db.stats()
        print(f"Основные: свободно {s['main']['free']}, продано {s['main']['sold']}")
        print(f"Бонусные: свободно {s['bonus']['free']}, продано {s['bonus']['sold']}")
        print(f"Заказов в базе: {s['orders']}")
        return

    path = Path(args[0])
    kind = "main"
    if "--kind" in args:
        kind = args[args.index("--kind") + 1]
        if kind not in ("main", "bonus"):
            print("kind должен быть main или bonus")
            sys.exit(1)
    if not path.exists():
        print(f"Файл не найден: {path}")
        sys.exit(1)

    rows, skipped = [], 0
    for line in path.read_text(encoding="utf-8").splitlines():
        parsed = parse_line(line)
        if parsed is None:
            if line.strip() and not line.strip().startswith("#"):
                skipped += 1
            continue
        rows.append(parsed)

    db.init_db()
    report = db.check_accounts(rows, kind=kind)
    print(f"Файл: {path}")
    print(f"Строк в файле: {len(rows)}")
    print(f"  новых: {len(report['new'])}")
    print(f"  уже есть на складе: {len(report['existing'])}")
    print(f"  уже проданы раньше (не загружаем): {len(report['sold'])}")
    print(f"  дубликатов внутри файла: {len(report['duplicates'])}")
    if report["sold"]:
        sample = ", ".join(report["sold"][:5])
        print(f"  проданные, примеры: {sample}{' ...' if len(report['sold']) > 5 else ''}")
    if "--check" in args:
        print("Режим проверки: ничего не записано.")
        return
    before = db.free_count(kind)
    added = db.add_accounts(rows, kind=kind)
    after = db.free_count(kind)
    print(f"Добавлено новых: {added}, пропущено строк: {skipped}")
    print(f"Склад '{kind}': свободно было {before}, стало {after}")


if __name__ == "__main__":
    main()
