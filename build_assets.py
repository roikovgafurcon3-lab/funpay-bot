#!/usr/bin/env python3
"""Сборка бонус-пака GufeShop и недостающих цифровых товаров (ZIP).

Запуск: python3 build_assets.py
Результат: assets/gufe_bonus_pack.zip, assets/products/<offer_id>.zip, assets/gshop_links.json
"""
from __future__ import annotations

import hashlib
import io
import json
import random
import zipfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

BASE_DIR = Path(__file__).resolve().parent
ASSETS = BASE_DIR / "assets"
PRODUCTS = ASSETS / "products"
RAW_BASE = "https://raw.githubusercontent.com/roikovgafurcon3-lab/funpay-bot/main/assets"

random.seed(20261219)


def _font(size: int):
    for p in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/system/fonts/Roboto-Regular.ttf",
    ):
        if Path(p).exists():
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                pass
    return ImageFont.load_default()


def _gradient(w: int, h: int, c1, c2, mode="diag") -> Image.Image:
    img = Image.new("RGB", (w, h), c1)
    px = img.load()
    for y in range(h):
        for x in range(w):
            if mode == "diag":
                t = (x / w + y / h) / 2
            elif mode == "h":
                t = x / w
            else:
                t = y / h
            px[x, y] = (
                int(c1[0] + (c2[0] - c1[0]) * t),
                int(c1[1] + (c2[1] - c1[1]) * t),
                int(c1[2] + (c2[2] - c1[2]) * t),
            )
    return img


PALETTES = [
    ((255, 0, 128), (0, 200, 255)), ((20, 20, 40), (120, 80, 255)),
    ((0, 255, 170), (0, 60, 120)), ((255, 120, 0), (255, 0, 90)),
    ((40, 40, 40), (240, 240, 240)), ((0, 120, 255), (160, 0, 255)),
    ((255, 220, 0), (255, 60, 0)), ((0, 220, 120), (10, 40, 80)),
]


def make_avatar(i: int, size: int = 512) -> Image.Image:
    c1, c2 = PALETTES[i % len(PALETTES)]
    img = _gradient(size, size, c1, c2, "diag")
    d = ImageDraw.Draw(img, "RGBA")
    # геометрия
    for _ in range(5):
        x = random.randint(0, size)
        y = random.randint(0, size)
        r = random.randint(40, 180)
        col = (255, 255, 255, random.randint(18, 50))
        d.ellipse((x - r, y - r, x + r, y + r), fill=col)
    style = i % 4
    if style == 0:
        d.polygon([(size // 2, 60), (size - 70, size - 80), (70, size - 80)], outline=(255, 255, 255, 220), width=8)
    elif style == 1:
        d.ellipse((90, 90, size - 90, size - 90), outline=(255, 255, 255, 220), width=10)
        d.ellipse((170, 170, size - 170, size - 170), outline=(255, 255, 255, 140), width=6)
    elif style == 2:
        for k in range(6):
            d.line((0, 80 + k * 70, size, 20 + k * 70), fill=(255, 255, 255, 90), width=6)
    else:
        d.rounded_rectangle((70, 70, size - 70, size - 70), radius=60, outline=(255, 255, 255, 220), width=10)
    f = _font(150)
    txt = "GS"
    box = d.textbbox((0, 0), txt, font=f)
    d.text(((size - (box[2] - box[0])) / 2, (size - (box[3] - box[1])) / 2 - 20), txt, font=f,
           fill=(255, 255, 255, 235))
    return img


def make_wallpaper(i: int, w: int = 720, h: int = 1280) -> Image.Image:
    c1, c2 = PALETTES[(i * 3) % len(PALETTES)]
    img = _gradient(w, h, c1, c2, "v" if i % 2 else "h")
    d = ImageDraw.Draw(img, "RGBA")
    for k in range(12):
        y = int(h * k / 12)
        d.line((0, y, w, y + random.randint(-80, 80)), fill=(255, 255, 255, 30), width=2)
    for _ in range(14):
        x, y = random.randint(0, w), random.randint(0, h)
        r = random.randint(30, 160)
        d.ellipse((x - r, y - r, x + r, y + r), fill=(255, 255, 255, random.randint(8, 28)))
    return img


def build_bonus_pack() -> Path:
    ASSETS.mkdir(parents=True, exist_ok=True)
    out = ASSETS / "gufe_bonus_pack.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        # 50 аватарок
        for i in range(50):
            buf = io.BytesIO()
            make_avatar(i).save(buf, "PNG", optimize=True)
            z.writestr(f"bonus/avatars/avatar_{i+1:02d}.png", buf.getvalue())
        # 20 обоев
        for i in range(20):
            buf = io.BytesIO()
            make_wallpaper(i).save(buf, "JPEG", quality=86)
            z.writestr(f"bonus/wallpapers/wallpaper_{i+1:02d}.jpg", buf.getvalue())
        # 10 тем (CSS-переменные + JSON для Telegram/Discord-стиля)
        names = ["Dark Neon", "Cyberpunk", "Minimal White", "Anime Pastel", "Gaming RGB",
                 "Ocean", "Sunset", "Matrix", "Gold Black", "Purple Haze"]
        for i, name in enumerate(names):
            c1, c2 = PALETTES[i % len(PALETTES)]
            css = (
                f"/* GufeShop Theme: {name} */\n:root {{\n"
                f"  --bg: #{c1[0]:02x}{c1[1]:02x}{c1[2]:02x};\n"
                f"  --accent: #{c2[0]:02x}{c2[1]:02x}{c2[2]:02x};\n"
                f"  --text: #ffffff;\n  --radius: 14px;\n}}\n"
                "body { background: linear-gradient(135deg, var(--bg), var(--accent)); color: var(--text); }\n"
                ".card { background: rgba(0,0,0,.35); border-radius: var(--radius); padding: 16px; }\n"
            )
            z.writestr(f"bonus/themes/{i+1:02d}_{name.lower().replace(' ', '_')}.css", css)
            z.writestr(f"bonus/themes/{i+1:02d}_{name.lower().replace(' ', '_')}.json", json.dumps(
                {"name": name, "bg": "#%02x%02x%02x" % c1, "accent": "#%02x%02x%02x" % c2,
                 "text": "#ffffff"}, ensure_ascii=False, indent=1))
        # 5 чек-листов/промптов
        z.writestr("bonus/checklists/01_быстрый_старт.md",
                   "# Чек-лист быстрого старта\n- [ ] Скачал архив\n- [ ] Распаковал\n- [ ] Прочитал guide.md\n"
                   "- [ ] Применил инструкцию\n- [ ] Оставил отзыв и получил бонус\n")
        z.writestr("bonus/checklists/02_ускорение_ПК.md",
                   "# Ускорение ПК\n- [ ] Точка восстановления\n- [ ] Автозагрузка\n- [ ] Питание: высокая производительность\n"
                   "- [ ] Драйверы обновлены\n- [ ] Замер FPS до/после\n")
        z.writestr("bonus/checklists/03_оформление_профиля.md",
                   "# Оформление профиля\n- [ ] Аватарка из пака\n- [ ] Обои из пака\n- [ ] Тема из пака\n- [ ] Проверка читаемости\n")
        z.writestr("bonus/checklists/04_промпты_для_нейросетей.md",
                   "# 10 универсальных промптов\n1. Объясни простыми словами и приведи 3 примера.\n"
                   "2. Составь пошаговый план на 7 дней.\n3. Найди ошибки и предложи исправления.\n"
                   "4. Сделай краткое резюме и список действий.\n5. Придумай 10 идей под задачу.\n"
                   "6. Перепиши текст в деловом/дружеском стиле.\n7. Сравни два варианта в таблице.\n"
                   "8. Придумай чек-лист из 10 пунктов.\n9. Объясни как для новичка, без терминов.\n"
                   "10. Дай шаблон, который можно заполнить.\n")
        z.writestr("bonus/checklists/05_идеи_для_контента.md",
                   "# 20 идей для контента\n1. Топ-5 ошибок новичков\n2. До/после\n3. Мини-гайд\n"
                   "4. Подборка инструментов\n5. Ответ на частый вопрос\n6. Челлендж на 7 дней\n"
                   "7. Секрет, о котором не говорят\n8. Сравнение вариантов\n9. Разбор кейса\n10. Мем по теме\n"
                   "11. Опрос подписчиков\n12. Закулисье\n13. Тренд недели\n14. Короткий лайфхак\n"
                   "15. Миф и правда\n16. Чек-лист\n17. Подборка идей\n18. История из практики\n"
                   "19. Быстрый обзор\n20. Полезные ссылки\n")
        z.writestr("bonus/README.md",
                   "# GufeShop Bonus Pack\n\nСпасибо за отзыв! Внутри: 50 аватарок (PNG), 20 обоев (JPG), "
                   "10 тем (CSS+JSON) и 5 чек-листов/шпаргалок (MD).\n\n"
                   "Устанавливайте по желанию, всё безопасно и не требует программ.\n"
                   "🏷 GufeShop — цифровые товары с автовыдачей 24/7.\n"
                   "💻 Коплю на компьютер — буду рад каждой копейке! 💵 Спасибо, что помогаете!\n"
                   "Приходите ещё!\n")
    return out


HOOKS = [
    "Ты делаешь это неправильно — и вот почему", "5 секунд, которые изменят твой результат",
    "Я потратил 100 часов, чтобы ты не повторял моих ошибок", "Этот лайфхак скрывают",
    "Стоп! Посмотри это до того, как начнёшь", "Так делают только 1% людей",
    "Твой результат вырастет в 2 раза после этого", "Не покупай это, пока не посмотришь",
    "Ошибка, которая стоит тебе денег", "Проверь это за 10 секунд",
    "Самое простое, что можно сделать сегодня", "Почему у тебя не получается",
    "Секрет, который работает всегда", "Три шага до результата",
    "Ты не поверишь, что было дальше", "Это изменило всё",
    "Готов поспорить, ты этого не знал", "Лучший совет, который я получал",
    "Сохрани, чтобы не потерять", "Попробуй это прямо сейчас",
]


def _write_product_zip(offer_id: str, title: str, section: str) -> bytes:
    buf = io.BytesIO()
    low = title.lower()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("README.md",
                   f"# {title}\n\nЦифровой продукт GufeShop. Автовыдача 24/7.\n\n"
                   "1. Распакуйте архив.\n2. Откройте нужные файлы.\n3. Следуйте инструкции.\n\n"
                   "Если что-то не открылось — напишите в чат сделки.\n"
                   "🏷 GufeShop — спасибо за покупку! Приходите ещё!\n")
        z.writestr("guide.md",
                   f"# Инструкция: {title}\n\n"
                   "## Что внутри\n- Файлы продукта согласно названию\n- Готовые шаблоны/материалы\n- Этот гид\n\n"
                   "## Как использовать\n1. Распакуйте архив.\n2. Откройте файл из списка ниже.\n"
                   "3. Примените/импортируйте по подсказкам в файлах.\n4. Сохраните резервную копию перед изменениями.\n\n"
                   "## Поддержка\nВопросы — в чат сделки. 🎁 Бонус за отзыв: GufeShop Bonus Pack.\n")
        if "hook" in low or "хук" in low:
            hooks = [f"{i+1}. {h}" for i in range(100) for h in [HOOKS[i % len(HOOKS)] if i < len(HOOKS) else f"{HOOKS[i % len(HOOKS)]} #{i//len(HOOKS)+1}"]]
            z.writestr("hooks.txt", "\n".join(hooks) + "\n")
            z.writestr("hooks.md", "# 100 хуков для TikTok/Reels/YouTube\n\n" + "\n".join(f"- {h}" for h in hooks) + "\n")
            z.writestr("hooks.json", json.dumps(hooks, ensure_ascii=False, indent=1))
        elif "сценар" in low or "scenario" in low:
            rows = []
            for i in range(50):
                rows.append(f"## Сценарий {i+1}\n- Хук: {HOOKS[i % len(HOOKS)]}\n- Проблема: ...\n"
                            f"- Решение: 3 шага\n- Призыв: подпишись и сохрани\n")
            z.writestr("scenarios.md", "# 50 сценариев\n\n" + "\n".join(rows))
            z.writestr("scenarios.json", json.dumps(rows, ensure_ascii=False, indent=1))
        elif "назван" in low or "заголов" in low or "идеи названий" in low:
            names = [f"{i+1}. {h} — вариант {i+1}" for i, h in enumerate((HOOKS * 5)[:100])]
            z.writestr("titles.txt", "\n".join(names) + "\n")
            z.writestr("titles.json", json.dumps(names, ensure_ascii=False, indent=1))
        elif "тег" in low or "seo" in low:
            tags = ["гайд", "туториал", "лайфхаки", "обзор", "топ", "2026", "для новичков", "секреты",
                    "ошибки", "советы", "подборка", "инструкция"]
            data = {"title_examples": HOOKS[:10], "description_template":
                    "В этом видео: {тема}. Подробная инструкция, примеры и советы.\n\nТаймкоды:\n0:00 Вступление",
                    "tags": [f"#{tags[i % len(tags)]}{i//len(tags)+1}" for i in range(50)]}
            z.writestr("seo_pack.json", json.dumps(data, ensure_ascii=False, indent=1))
            z.writestr("seo_pack.md", "# SEO-пак\n\n" + json.dumps(data, ensure_ascii=False, indent=1))
        elif "описан" in low:
            z.writestr("descriptions.md", "\n\n---\n\n".join(
                f"## Шаблон {i+1}\nКороткое описание видео #{i+1}: что внутри, для кого и зачем смотреть.\n"
                f"Таймкоды: 0:00 — вступление; 0:30 — суть; 2:00 — итог." for i in range(10)))
        elif "контент-план" in low or "продвижен" in low:
            z.writestr("content_plan.md", "# Контент-план на 30 дней\n\n" + "\n".join(
                f"День {d}: {HOOKS[d % len(HOOKS)]}" for d in range(1, 31)))
        elif "пост" in low or "клип" in low or "обложк" in low:
            if "обложк" in low:
                for i in range(10):
                    c1, c2 = PALETTES[i % len(PALETTES)]
                    z.writestr(f"covers/cover_{i+1}.svg",
                               f'<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="720">'
                               f'<defs><linearGradient id="g"><stop stop-color="rgb{c1}"/><stop offset="1" stop-color="rgb{c2}"/></linearGradient></defs>'
                               f'<rect width="1280" height="720" fill="url(#g)"/>'
                               f'<text x="640" y="380" font-size="72" text-anchor="middle" fill="white" font-family="Arial">{title[:20]} {i+1}</text></svg>')
            else:
                z.writestr("posts.md", "# Шаблоны постов (20 шт.)\n\n" + "\n\n---\n\n".join(
                    f"## Пост {i+1}\nЗаголовок: {HOOKS[i % len(HOOKS)]}\n\nТекст: полезный пост по теме.\n\nCTA: подпишись!" for i in range(20)))
        elif "figma" in low or "икон" in low or "ui" in low or "лендинг" in low or "портфолио" in low or "дашборд" in low or "вайрфрейм" in low:
            z.writestr("figma_guide.md", "# Как открыть и использовать\n\n1. Создайте новый файл в Figma.\n"
                       "2. File → Import → выберите SVG/HTML из архива или повторите структуру по макету.\n"
                       "3. Меняйте цвета и текст под себя.\n")
            # SVG-иконки
            n_icons = 60 if "икон" in low else 12
            for i in range(n_icons):
                c1, c2 = PALETTES[i % len(PALETTES)]
                z.writestr(f"icons/icon_{i+1:03d}.svg",
                           f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" width="64" height="64">'
                           f'<rect x="4" y="4" width="56" height="56" rx="12" fill="rgb{c1}"/>'
                           f'<circle cx="32" cy="32" r="{10 + (i % 4) * 4}" fill="none" stroke="rgb{c2}" stroke-width="4"/>'
                           f'<line x1="32" y1="16" x2="32" y2="48" stroke="white" stroke-width="3" transform="rotate({i*15} 32 32)"/></svg>')
            z.writestr("layout.html",
                       f"<!doctype html><html lang='ru'><head><meta charset='utf-8'><title>{title}</title>"
                       "<style>body{margin:0;font-family:Arial;background:linear-gradient(135deg,#101020,#2a1a5e);color:#fff}"
                       ".wrap{max-width:960px;margin:auto;padding:40px}.card{background:rgba(255,255,255,.08);border-radius:16px;padding:24px;margin:12px 0}</style>"
                       f"</head><body><div class='wrap'><h1>{title}</h1><div class='card'>Секция 1</div>"
                       "<div class='card'>Секция 2</div><div class='card'>Секция 3</div></div></body></html>")
        elif "alight" in low or "xml" in low or "пресет" in low:
            kind = "shake" if "shake" in low else ("3d" if "3d" in low else ("velocity" if "velocity" in low else ("текст" if "текст" in low else "цветокор")))
            n = 30 if "30" in low else 20
            for i in range(n):
                z.writestr(f"presets/{kind}_{i+1:02d}.xml",
                           f'<?xml version="1.0" encoding="utf-8"?>\n<preset name="{kind}_{i+1}" type="{kind}">\n'
                           f'  <param name="duration" value="{0.2 + i*0.05:.2f}"/>\n'
                           f'  <param name="intensity" value="{0.5 + (i%5)*0.1:.2f}"/>\n'
                           f'  <param name="easing" value="easeInOut"/>\n</preset>\n')
            z.writestr("README_presets.txt",
                       f"Пресеты {kind}: {n} шт. Импортируйте XML в Alight Motion (Project → Presets → Import) "
                       "или используйте как основу для своих настроек.\n")
        elif "capcut" in low or "reels" in low or "эдит" in low or "переход" in low or "lyric" in low:
            n = 20
            for i in range(n):
                z.writestr(f"templates/edit_{i+1:02d}.json", json.dumps({
                    "name": f"{title} #{i+1}", "duration_sec": 15 + i % 10,
                    "scenes": [{"time": 0, "effect": "hook"}, {"time": 2, "effect": "zoom"},
                               {"time": 5, "effect": "shake"}, {"time": 9, "effect": "flash"},
                               {"time": 12, "effect": "outro"}],
                    "music_bpm": 90 + (i % 6) * 10,
                    "text": ["Хук", "Суть", "Финал"]
                }, ensure_ascii=False, indent=1))
            z.writestr("how_to_import.md", "# Как использовать\n\n1. Откройте CapCut → Новый проект.\n"
                       "2. Добавьте свои клипы и музыку.\n3. Повторите тайминги/эффекты из JSON-шаблонов.\n"
                       "4. Экспортируйте в 1080p.\n")
        elif "mc " in low or "minecraft" in low:
            z.writestr("modlist.md", "# Список модов/паков\n\n" + "\n".join(
                f"{i+1}. {title} — компонент {i+1}" for i in range(10)))
            z.writestr("install.md", "# Установка\n\n1. Установите Forge/Fabric под нужную версию Minecraft.\n"
                       "2. Скопируйте файлы из архива в папку `.minecraft/mods` или `resourcepacks`.\n"
                       "3. Запустите игру и выберите пак в настройках.\n")
            z.writestr("config/example.cfg", "# конфигурация\nfpsLimit=260\nvsync=false\nrenderDistance=12\n")
        elif "theme" in low or "тема" in low:
            c1, c2 = PALETTES[(hash(title) % len(PALETTES))]
            z.writestr("theme.css",
                       f":root{{--bg:#{c1[0]:02x}{c1[1]:02x}{c1[2]:02x};--accent:#{c2[0]:02x}{c2[1]:02x}{c2[2]:02x}}}"
                       "body{background:linear-gradient(135deg,var(--bg),var(--accent));color:#fff}\n")
            z.writestr("theme.json", json.dumps({"name": title, "bg": "#%02x%02x%02x" % c1,
                                                 "accent": "#%02x%02x%02x" % c2}, ensure_ascii=False))
        elif "обои" in low or "wallpaper" in low or "фон" in low:
            for i in range(10):
                buf2 = io.BytesIO()
                make_wallpaper(i, 720, 1280).save(buf2, "JPEG", quality=85)
                z.writestr(f"wallpapers/wallpaper_{i+1}.jpg", buf2.getvalue())
        else:
            # универсальный набор: чек-лист, шаблон, шпаргалка
            z.writestr("checklist.md", f"# Чек-лист: {title}\n- [ ] Изучил материал\n- [ ] Применил шаги\n- [ ] Проверил результат\n")
            z.writestr("template.md", f"# Шаблон: {title}\n\nПункт 1: ...\nПункт 2: ...\nПункт 3: ...\n")
            z.writestr("cheatsheet.txt", f"{title}\n\nКороткая шпаргалка: ключевые шаги и советы.\n")
    return buf.getvalue()


def build_missing_products() -> dict:
    PRODUCTS.mkdir(parents=True, exist_ok=True)
    fields = json.loads((BASE_DIR / "lots_fields.json").read_text(encoding="utf-8"))
    cat = {str(x["id"]): x for x in json.loads((BASE_DIR / "gufe_catalog.json").read_text(encoding="utf-8"))}
    links: dict[str, str] = {}
    existing = json.loads((BASE_DIR / "gshop_links.json").read_text(encoding="utf-8")) if (BASE_DIR / "gshop_links.json").exists() else {}
    for row in fields:
        oid = str(row["id"])
        if row.get("secrets_n"):
            if row.get("link"):
                existing[oid] = row["link"]
            continue
        item = cat.get(str(row.get("catalog_id")))
        title = item["title"] if item else row["title"]
        section = item["section"] if item else ""
        data = _write_product_zip(oid, title, section)
        path = PRODUCTS / f"{oid}.zip"
        path.write_bytes(data)
        existing[oid] = f"{RAW_BASE}/products/{oid}.zip"
    (BASE_DIR / "gshop_links.json").write_text(json.dumps(existing, ensure_ascii=False, indent=1), encoding="utf-8")
    return existing


if __name__ == "__main__":
    bonus = build_bonus_pack()
    print("Bonus pack:", bonus, bonus.stat().st_size, "bytes")
    links = build_missing_products()
    print("Links total:", len(links), "| missing generated:",
          sum(1 for v in links.values() if "/products/" in v))
