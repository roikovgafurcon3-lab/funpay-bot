#!/usr/bin/env python3
"""Генератор чистых названий и подробных описаний для каталога GufeShop.

Правила:
  * в заголовке НЕТ «GufeShop» и НЕТ номеров вида #123 / №123;
  * «GufeShop» — только в описании;
  * описание подробное (700–1500+ симв.), уникальное для каждого товара.

Запуск:
  python3 generate_descriptions.py [путь_к_GufeShop_catalog.json]
"""
from __future__ import annotations

import csv
import json
import re
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_CATALOG = Path("/storage/emulated/0/GufeShop_catalog.json")
REPO_CATALOG = BASE_DIR / "gufe_catalog.json"

BRAND_RE = re.compile(r"GufeShop", re.I)
NUM_RE = re.compile(r"(?:^|\s)(?:#|№)\s*\d+\b")
PIPE_TAIL_RE = re.compile(r"\s*\|.*$")


def clean_title(raw: str) -> str:
    t = str(raw or "").strip()
    t = PIPE_TAIL_RE.sub("", t)
    t = t.replace("`", "")
    t = BRAND_RE.sub("", t)
    t = t.replace("⚡", " ")
    t = NUM_RE.sub(" ", t)
    t = re.sub(r"^\s*[—\-–:•|]+\s*", "", t)
    t = re.sub(r"GufeShop\s*Brand", "фирменный стиль", t, flags=re.I)
    t = re.sub(r"\s{2,}", " ", t).strip(" —-–:•|")
    # FunPay: название лота не длиннее 100 символов
    if len(t) > 95:
        cut = t[:95]
        if " " in cut:
            cut = cut.rsplit(" ", 1)[0]
        t = cut.rstrip(" —-–:,")
    return t


def _subject(section: str, title: str) -> tuple[str, str, str]:
    """Возвращает (кому подойдёт, что это, как использовать)."""
    s = (section or "").lower()
    t = title.lower()
    if "оптимизац" in s or "fps" in t or "windows" in t or "реестр" in t or "debloat" in t:
        return (
            "геймерам и пользователям ПК, которые хотят больше FPS и меньше лагов",
            "набор настроек и инструкций для оптимизации Windows и игр",
            "сделайте точку восстановления, примените файлы из архива по инструкции и сравните FPS до/после",
        )
    if "minecraft" in s or "minecraft" in t or t.startswith("mc "):
        return (
            "игрокам Minecraft (Java/моды/ресурс-паки) и владельцам серверов",
            "готовый набор файлов и настроек для Minecraft",
            "распакуйте архив в папку игры (resourcepacks / mods / configs) и подключите набор в меню игры",
        )
    if "capcut" in t or "alight" in t or "figma" in t or "adobe" in s or "фотошоп" in s or "design" in t:
        return (
            "монтажёрам, дизайнерам, SMM-специалистам и авторам контента",
            "готовый набор шаблонов/пресетов/исходников для творчества и монтажа",
            "импортируйте файлы в CapCut / Alight Motion / Figma / Photoshop и замените контент на свой",
        )
    if "tiktok" in t or "reels" in t or "youtube" in t or "vk" in t or "instagram" in t or "контент" in s:
        return (
            "блогерам, SMM-менеджерам и тем, кто ведёт соцсети",
            "готовый контент-пак: идеи, тексты, шаблоны и инструкции для соцсетей",
            "откройте файлы из архива, выберите подходящие шаблоны и адаптируйте под свой проект",
        )
    if "theme" in t or "тема" in t or "обои" in t or "аватар" in t or "икон" in t or "превью" in t or "баннер" in t:
        return (
            "оформляющим профили, каналы, магазины и рабочий стол",
            "набор готовых графических материалов и тем оформления",
            "установите тему по инструкции или выберите готовые изображения из архива",
        )
    if "гайд" in s or "pdf" in t or "инструкц" in t or "курс" in t or "книг" in t:
        return (
            "новичкам и практикам, которым нужен понятный пошаговый материал",
            "подробное практическое руководство в цифровом формате",
            "прочитайте guide/PDF, выполните шаги из чек-листа и закрепите результат",
        )
    if "бот" in t or "скрипт" in t or "python" in t or "софт" in t or "парсер" in t or "чекер" in t:
        return (
            "разработчикам, администраторам и тем, кто автоматизирует задачи",
            "готовый цифровой продукт с исходниками/скриптами и инструкцией",
            "распакуйте архив, установите зависимости по README и запустите по инструкции",
        )
    return (
        "всем, кому нужен готовый цифровой материал по теме",
        "готовый цифровой продукт с файлами и понятной инструкцией",
        "скачайте архив, распакуйте и следуйте инструкции из guide.md/README",
    )


def _contents(title: str) -> list[str]:
    """Разбирает название на конкретные пункты состава."""
    parts = [p.strip(" .") for p in re.split(r"\s+[—–-]\s+|\s+\+\s+", title) if p.strip(" .")]
    main = parts[0] if parts else title
    tail = ", ".join(parts[1:]) if len(parts) > 1 else ""

    nums = re.findall(r"(\d+)\s*(?:шт\.?|штук|модов|пресетов|иконок|шаблонов|карт|звуков|скинов|плащей|обоев|хуков|промптов)", title, re.I)
    qty = f" ({nums[0]} шт.)" if nums else ""

    fmts = []
    low = title.lower()
    for tag, label in (
        ("pdf", "PDF-документ"), ("psd", "PSD-исходники"), ("png", "PNG-изображения"),
        ("svg", "SVG-вектор"), ("xml", "XML-пресеты"), ("json", "JSON-файлы"),
        ("cfg", "CFG-конфиги"), (".bat", "BAT-скрипт"), (".reg", "REG-файлы реестра"),
        ("zip", "ZIP-архив"), ("excel", "Excel-таблицы"), ("word", "Word-шаблоны"),
        ("html", "HTML-шаблоны"), ("css", "CSS-стили"), ("txt", "текстовые файлы"),
    ):
        if tag in low and label not in fmts:
            fmts.append(label)
    if not fmts:
        fmts = ["файлы в универсальных форматах (открываются на ПК и телефоне)"]

    bullets = [f"• Основной материал: {main}{qty} — всё готово к использованию, ничего не нужно собирать вручную."]
    if tail:
        bullets.append(f"• Дополнительно в комплекте: {tail}.")
    bullets.append(f"• Форматы файлов: {', '.join(fmts)}.")
    bullets.append("• Пошаговая инструкция (guide/README) и чек-лист быстрого старта.")
    return bullets


def build_description(raw_title: str, section: str, item_id: str = "") -> str:
    title = clean_title(raw_title)
    who, what, how = _subject(section, title)
    bullets = "\n".join(_contents(title))
    extra = ""
    if "theme" in title.lower() or "тема" in title.lower():
        extra = "\n• В архиве есть файл предпросмотра, чтобы оценить оформление до установки."
    elif "minecraft" in (section + title).lower():
        extra = "\n• В комплекте список совместимых версий и порядок подключения без конфликтов."
    elif "fps" in title.lower() or "оптимизац" in title.lower():
        extra = "\n• Все правки обратимы: перед применением создаётся резервная копия/точка восстановления."

    desc = (
        "⚡⚡⚡ АВТОВЫДАЧА 24/7 — товар приходит сразу после оплаты! ⚡⚡⚡\n\n"
        f"⚡ {title}\n\n"
        f"Кому подойдёт: {who}.\n"
        f"Что это: {what} — без воды, всё разложено по шагам.\n\n"
        f"📦 Что вы получаете (архив ZIP, ссылка приходит в чат сразу после оплаты):\n"
        f"{bullets}{extra}\n\n"
        f"⚙️ Как пользоваться:\n"
        f"• {how.capitalize()}.\n"
        f"• Занимает 5–15 минут, специальные навыки не нужны.\n\n"
        f"🚀 Выдача и поддержка:\n"
        f"• Автовыдача 24/7 — ссылка на архив приходит в чат сделки автоматически сразу после оплаты.\n"
        f"• Если ссылка не пришла или файл не открывается — напишите в чат сделки, поможем.\n"
        f"• Товар цифровой: после получения ссылки возврат по причине «передумал» не предусмотрен — задайте вопросы до оплаты.\n\n"
        f"🎁 Бонус за отзыв: GufeShop Bonus Pack (реальные аватарки) — придёт автоматически после отзыва.\n\n"
        f"🏷 GufeShop — цифровые товары с автовыдачей 24/7. Приходите ещё!\n"
        f"💻 Коплю на компьютер — буду рад каждой копейке! 💵 Спасибо, что помогаете!"
    )
    return desc


def process(catalog_path: Path) -> list[dict]:
    data = json.loads(catalog_path.read_text(encoding="utf-8"))
    out = []
    for i, item in enumerate(data):
        raw_title = str(item.get("title") or "")
        title = clean_title(raw_title)
        section = str(item.get("section") or "")
        item["title_raw"] = raw_title
        item["title"] = title
        item["description"] = build_description(title, section, str(item.get("id") or i))
        out.append(item)

    catalog_path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    # CSV
    csv_path = catalog_path.with_suffix(".csv")
    if csv_path.exists():
        fields = list(out[0].keys())
        with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
            w.writeheader()
            w.writerows(out)
    # Копия для репозитория/бота
    REPO_CATALOG.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")

    # Markdown-версия
    md = ["# 📦 GufeShop — каталог с описаниями", ""]
    for item in out:
        md.append(f"## {item['title']}")
        md.append("")
        md.append(item["description"])
        md.append("")
    (BASE_DIR / "GufeShop_Описания.md").write_text("\n".join(md), encoding="utf-8")
    return out


if __name__ == "__main__":
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_CATALOG
    if not path.exists():
        path = REPO_CATALOG
    items = process(path)
    bad = [x for x in items if BRAND_RE.search(x["title"]) or NUM_RE.search(x["title"])]
    short = [x for x in items if len(x["description"]) < 700]
    uniq = len({x["description"] for x in items})
    print(f"Обработано: {len(items)} | уникальных описаний: {uniq}")
    print(f"Плохих заголовков: {len(bad)} | коротких описаний: {len(short)}")
    if bad:
        print("BAD:", [(x['id'], x['title']) for x in bad[:10]])
    if short:
        print("SHORT:", [(x['id'], len(x['description'])) for x in short[:10]])
