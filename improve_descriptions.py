#!/usr/bin/env python3
"""Подробные описания «что получает покупатель» + «⚡ АВТОВЫДАЧА» в кратком описании."""
from __future__ import annotations

import csv
import json
import re
from pathlib import Path

BASE = Path(__file__).resolve().parent
CATALOGS = [BASE / "gufe_catalog.json", Path("/storage/emulated/0/GufeShop_catalog.json")]
SUFFIX = " | ⚡ АВТОВЫДАЧА"
QTY_RE = re.compile(r"(\d+)\s*(?:шт\.?|штук|модов|пресетов|иконок|шаблонов|карт|звуков|скинов|плащей|обоев|хуков|промптов|сэмплов|команд|конфигов|прицелов|вариантов|советов|способов|авто|аккаунтов)", re.I)


def make_title(raw: str) -> str:
    t = str(raw or "").strip()
    t = re.sub(r"\s*\|\s*⚡?\s*АВТОВЫДАЧА.*$", "", t, flags=re.I).strip()
    max_base = 100 - len(SUFFIX)
    if len(t) > max_base:
        cut = t[:max_base]
        if " " in cut:
            cut = cut.rsplit(" ", 1)[0]
        t = cut.rstrip(" —-–:,")
    return t + SUFFIX


def _fmt_list(items: list[str]) -> str:
    return "\n".join("• " + x for x in items)


def build_description(base_title: str, section: str) -> str:
    title = base_title
    low = title.lower()
    sec = (section or "").lower()
    qty = QTY_RE.search(title)
    qty_txt = f" ({qty.group(1)} шт.)" if qty else ""
    game = title.split("—")[0].split("—")[0].strip()
    bullets: list[str] = []
    in_guide: list[str] = []

    if "cs2 radar/hud" in low or ("cs2" in low and "radar" in low):
        bullets = [
            "Настройки радара CS2: cl_radar_scale (масштаб), cl_radar_always_centered, cl_radar_rotate, cl_radar_square_with_scoreboard, cl_hud_radar_scale.",
            "Настройки HUD: hud_scaling, cl_hud_color, cl_hud_healthammo_style, cl_showloadout, cl_hud_playercount_pos/showcount.",
            "Настройки прицела: cl_crosshairstyle, cl_crosshairsize, thickness, gap, outline, цвет и точка.",
            "Настройки обзора и модели рук: viewmodel_fov, viewmodel_offset_x/y/z.",
            "Готовые параметры запуска Steam и готовый файл autoexec.cfg.",
        ]
        in_guide = [
            "пошаговая инструкция: куда положить autoexec.cfg и как включить консоль;",
            "разбор каждой команды — что она меняет и какое значение выбрать;",
            "рекомендации для маленького/среднего радара и читаемого HUD;",
            "важно: только штатные настройки игры, без читов и обходов античита (безопасно для VAC).",
        ]
    elif "fps" in low or "оптимизац" in low or "windows" in low or "реестр" in low or "debloat" in low or "пинг" in low or "латентность" in low or "ssd" in low or "озу" in low or "ddu" in low or "timer resolution" in low or "электропитания" in low or "game mode" in low or "xbox" in low or "телеметри" in low or "подкачк" in low or "служб" in low or "автозагруз" in low or "steam" in low or "discord" in low or "браузер" in low or "кэш" in low or "чистка" in low:
        bullets = [
            f"Пошаговый гайд «{title}»: что и в каком порядке менять в Windows 10/11.",
            "Конкретные твики: схема питания, игровой режим, отключение Game DVR/Game Bar, телеметрии, лишних служб и автозагрузки.",
            "Настройки сети и пинга: DNS, TCP-параметры, приоритет игр, параметры адаптера и роутера.",
            "Готовые файлы .bat / .reg / .cfg (где применимо к названию) и команды для запуска от администратора.",
        ]
        in_guide = [
            "объяснение, зачем нужен каждый твик и на что он влияет;",
            "как сделать точку восстановления и откатить изменения;",
            "как замерить FPS до/после и проверить результат;",
            "частые ошибки и безопасные значения настроек.",
        ]
    elif any(x in low for x in ("config pack", "settings pack", "crosshair pack", "launch options", "autoexec", "viewmodel", "keybind", "sensitivity", "hud pack", "config", "настройки", "пресет", "сборка настроек")):
        bullets = [
            f"Готовые настройки для {game}: консольные команды и параметры запуска Steam.",
            "Разделы: графика и FPS (fps_max, quality), сеть (rate, interp), прицел/чувствительность, управление и клавиши.",
            "Готовый файл autoexec.cfg / список команд, которые можно вставить в консоль или конфиг игры.",
            "Рекомендации по разрешению, соотношению сторон и герцовке монитора.",
        ]
        in_guide = [
            "куда положить конфиг и как подключить его через параметры запуска;",
            "что делает каждая команда и как её подстроить под себя;",
            "как проверить настройки в игре и не сломать управление;",
            "предупреждение: только штатные настройки игры, без читов и запрещённых скриптов.",
        ]
    elif "minecraft" in low or low.startswith("mc "):
        bullets = [
            f"Материалы для Minecraft: {title}{qty_txt}.",
            "Готовые файлы (моды/ресурс-пак/конфиги/карты/скины — по названию) для установки в .minecraft.",
            "Список совместимых версий и требования (Forge / Fabric / OptiFine при необходимости).",
            "Популярные оптимизационные моды: Sodium, Lithium, Starlight, FerriteCore, ImmediatelyFast (где подходит).",
        ]
        in_guide = [
            "пошаговая установка Forge/Fabric и нужной версии Minecraft;",
            "куда копировать файлы: mods, resourcepacks, config, saves;",
            "как подключить пак в настройках игры и избежать конфликтов;",
            "как убрать лаги и повысить FPS без читов.",
        ]
    elif "ahk" in low or "макрос" in low or "скрипт" in low or "python" in low or "бот" in low or "парсер" in low or "чекер" in low or "трекер" in low or "генератор" in low:
        bullets = [
            f"Готовый исходник/скрипт: {title}{qty_txt}.",
            "Файлы скрипта (.ahk / .py / .js), конфиг и файл с примером запуска.",
            "Пошаговая инструкция по установке зависимостей и запуску на Windows/ПК.",
            "Комментарии в коде: какие строки за что отвечают и как поменять под себя.",
        ]
        in_guide = [
            "как установить AutoHotkey v2 или Python 3.11+ и нужные библиотеки;",
            "как запустить, остановить и добавить скрипт в автозагрузку;",
            "безопасные примеры использования без обхода античита;",
            "частые ошибки запуска и как их исправить.",
        ]
    elif "figma" in low or "capcut" in low or "alight" in low or "adobe" in sec or "ae " in low or "photoshop" in low or "lut" in low:
        bullets = [
            f"Готовый набор для монтажа/дизайна: {title}{qty_txt}.",
            "Шаблоны, пресеты или исходники в форматах CapCut / Alight Motion XML / Figma / After Effects / Photoshop.",
            "Файлы предпросмотра, чтобы оценить результат до применения.",
            "Рекомендации по шрифтам, цветам, длительности и экспорту.",
        ]
        in_guide = [
            "как импортировать шаблон/пресет в программу;",
            "как заменить контент на свой (клипы, текст, цвета);",
            "какие эффекты и переходы за что отвечают;",
            "как экспортировать в 1080p для TikTok/Reels/YouTube.",
        ]
    elif any(x in low for x in ("tiktok", "youtube", "reels", "vk ", "twitch", "хук", "контент-план", "сценарии", "пост", "обложк", "названий")):
        bullets = [
            f"Готовый контент-пак: {title}{qty_txt}.",
            "Готовые хуки, сценарии, идеи названий, шаблоны описаний и постов — можно брать и адаптировать.",
            "Структура коротких видео: хук в первые 2 секунды, суть, призыв подписаться.",
            "Примеры и рекомендации по регулярности публикаций (3–5 раз в неделю).",
        ]
        in_guide = [
            "как выбрать идею под свою нишу и снять видео 15–30 секунд;",
            "как оформить обложку, субтитры и описание;",
            "какие темы и хуки дают больше досмотров;",
            "как вести контент-план и анализировать статистику.",
        ]
    elif any(x in low for x in ("theme", "тема", "обои", "аватар", "икон", "превью", "баннер")):
        bullets = [
            f"Готовый набор графики: {title}{qty_txt}.",
            "Файлы в форматах PNG/JPG/SVG/CSS/JSON (по названию) — открываются на ПК и телефоне.",
            "Превью/примеры, чтобы выбрать подходящий вариант.",
            "Инструкция по установке темы или замене изображений.",
        ]
        in_guide = [
            "как поставить тему в Discord/Telegram/Steam/браузер;",
            "как установить обои на телефон и ПК;",
            "как загрузить аватарку или заменить иконки;",
            "как адаптировать цвета под свой профиль.",
        ]
    elif any(x in low for x in ("excel", "таблиц", "резюме", "промпт", "word", "pdf", "гайд", "инструкц", "курс", "книг", "шпаргал")):
        bullets = [
            f"Готовый цифровой материал: {title}{qty_txt}.",
            "Файлы в форматах PDF/TXT/DOCX/XLSX (по названию) с готовым содержимым.",
            "Примеры заполнения и шаблоны, которые можно использовать сразу.",
            "Чек-лист быстрого старта и советы по применению.",
        ]
        in_guide = [
            "как открыть файлы на ПК и телефоне (Word, Excel, Google Документы, PDF-читалка);",
            "как заменить примеры на свои данные;",
            "как использовать материал по шагам;",
            "частые ошибки новичков.",
        ]
    else:
        bullets = [
            f"Готовый цифровой продукт: {title}{qty_txt}.",
            "Файлы и материалы, перечисленные в названии, в удобных форматах (открываются на ПК и телефоне).",
            "Подробная инструкция по применению и чек-лист быстрого старта.",
            "Примеры и шаблоны, которые можно использовать сразу.",
        ]
        in_guide = [
            "что входит в комплект и как это применять;",
            "пошаговые действия с нуля;",
            "советы, как получить лучший результат;",
            "что делать, если что-то не работает.",
        ]

    desc = (
        f"⚡ {title}\n\n"
        f"📦 Что вы получаете за оплату:\n{_fmt_list(bullets)}\n\n"
        f"📖 Что внутри гайда/инструкции:\n{_fmt_list(in_guide)}\n\n"
        f"👤 Кому подойдёт: новичкам и тем, кто хочет готовое решение без лишней воды.\n"
        f"⚡ Выдача: автоматически сразу после оплаты, 24/7.\n"
        f"💬 Если что-то не работает — напишите в чат сделки, поможем.\n\n"
        f"🎁 Бонус за отзыв: GufeShop Bonus Pack (реальные аватарки) — придёт автоматически после отзыва.\n\n"
        f"🏷 GufeShop — цифровые товары с автовыдачей 24/7. Приходите ещё!\n"
        f"💻 Коплю на компьютер — буду рад каждой копейке! 💵 Спасибо, что помогаете!"
    )
    return desc


def main():
    for path in CATALOGS:
        if not path.exists():
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        for item in data:
            raw = item.get("title_raw") or item.get("title") or ""
            base = re.sub(r"^GufeShop\s*⚡?\s*", "", raw, flags=re.I)
            base = re.sub(r"^#\s*\d+\s*", "", base).strip()
            base = base.replace("`", "")
            base = re.sub(r"\s*\|\s*Автовыдача.*$", "", base, flags=re.I).strip()
            base = re.sub(r"GufeShop\s*Brand", "фирменный стиль", base, flags=re.I)
            base = re.sub(r"GufeShop\s*стиль", "фирменный стиль", base, flags=re.I)
            base = re.sub(r"Стиль\s*GufeShop", "фирменный стиль", base, flags=re.I)
            base = re.sub(r"GufeShop", "", base, flags=re.I).strip(" —-–:")
            new_title = make_title(base)
            item["title"] = new_title
            item["description"] = build_description(base, item.get("section") or "")
        path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        print(path.name, "updated", len(data))
    # csv
    data = json.loads(Path("/storage/emulated/0/GufeShop_catalog.json").read_text(encoding="utf-8"))
    with open("/storage/emulated/0/GufeShop_catalog.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(data[0].keys()), extrasaction="ignore")
        w.writeheader(); w.writerows(data)
    d = data[0]["description"]
    print("sample title:", data[0]["title"])
    print("sample desc len:", len(d), "| min/max:", min(len(x["description"]) for x in data), max(len(x["description"]) for x in data))
    print("sample:\n", d[:700])


if __name__ == "__main__":
    main()
