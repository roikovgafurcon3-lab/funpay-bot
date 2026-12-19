#!/usr/bin/env python3
"""Публикация гайдов GufeShop на telegra.ph и привязка ссылок к лотам.

Запуск: python3 publish_telegraph.py [--only OFFER_ID] [--limit N]
"""
from __future__ import annotations

import argparse
import html
import json
import logging
import time
import urllib.parse
import urllib.request
from pathlib import Path

import config
import gshop
from funpay_client import FunPayClient

BASE = Path(__file__).resolve().parent
TOKEN_FILE = BASE / "telegraph_token.json"
PAGES_FILE = BASE / "telegraph_pages.json"


def _api(method: str, payload: dict | None = None, timeout: int = 30) -> dict:
    data = urllib.parse.urlencode(
        {k: (json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v) for k, v in (payload or {}).items()}
    ).encode("utf-8")
    req = urllib.request.Request(f"https://api.telegra.ph/{method}", data=data,
                                 headers={"Content-Type": "application/x-www-form-urlencoded"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def get_token() -> str:
    if TOKEN_FILE.exists():
        try:
            tok = json.loads(TOKEN_FILE.read_text(encoding="utf-8")).get("access_token")
            if tok:
                return tok
        except Exception:
            pass
    res = _api("createAccount", {"short_name": "GufeShop", "author_name": "GufeShop",
                                  "author_url": "https://funpay.com/users/21110311/"})
    if not res.get("ok"):
        raise RuntimeError(f"createAccount: {res}")
    tok = res["result"]["access_token"]
    TOKEN_FILE.write_text(json.dumps({"access_token": tok}, ensure_ascii=False), encoding="utf-8")
    return tok


def n(tag: str, children=None, **attrs):
    node = {"tag": tag}
    if children is not None:
        node["children"] = children if isinstance(children, list) else [children]
    if attrs:
        node.update(attrs)
    return node


def p(*texts):
    out = []
    for t in texts:
        if isinstance(t, dict):
            out.append(t)
        else:
            out.append(str(t))
    return n("p", out)


def h(t):
    return n("h3", [t])


def b(*items):
    return n("ul", [n("li", [x if isinstance(x, dict) else str(x)]) for x in items])


def code(text):
    return n("pre", [text])


def link(text, url):
    return n("a", [text], href=url)


def _cs2_radar_content() -> list:
    return [
        p("Гайд по настройке радара и HUD в CS2. Это только штатные настройки игры (консольные команды и меню настроек), без читов, сторонних программ и обхода античита — полностью безопасно для VAC."),
        h("1. Настройки радара (консоль)"),
        code("cl_radar_scale 0.35\ncl_radar_always_centered 0\ncl_radar_rotate 1\ncl_radar_square_with_scoreboard 1\ncl_hud_radar_scale 1.15\ncl_teammate_colors_show 1"),
        b("cl_radar_scale — размер радара: 0.25–0.35 (маленький, видно больше карты), 0.4–0.5 — средний.",
          "cl_radar_always_centered 0 — игрок не в центре радара, видно больше пространства впереди.",
          "cl_radar_rotate 1 — радар вращается вместе с камерой (привычнее для большинства).",
          "cl_radar_square_with_scoreboard 1 — квадратный радар при открытой таблице.",
          "cl_hud_radar_scale 1.1–1.2 — увеличивает именно радар, не трогая остальной HUD.",
          "cl_teammate_colors_show 1 — цвета тиммейтов, чтобы быстро различать их на радаре."),
        h("2. Информативный HUD"),
        code("hud_scaling 0.95\ncl_hud_color 3\ncl_hud_healthammo_style 1\ncl_showloadout 1\ncl_hud_playercount_pos 0\ncl_hud_playercount_showcount 1\ncl_hud_telemetry_frametime_show 0\ncl_hud_telemetry_ping_show 0\ncl_hud_telemetry_net_misdelivery_show 0"),
        b("hud_scaling 0.95 — интерфейс чуть компактнее, меньше перекрывает обзор.",
          "cl_hud_color — цвет HUD: 0 белый, 1 светло-синий, 2 зелёный, 3 жёлтый, 4 оранжевый, 5 фиолетовый, 6 красный.",
          "cl_hud_healthammo_style 1 — компактное отображение здоровья и патронов.",
          "cl_showloadout 1 — всегда показывает текущее оружие и снаряжение."),
        h("3. Прицел и обзор"),
        code("cl_crosshairstyle 4\ncl_crosshairsize 2.5\ncl_crosshairthickness 1\ncl_crosshairgap -1\ncl_crosshair_drawoutline 1\ncl_crosshair_outlinethickness 1\ncl_crosshaircolor 5\ncl_crosshaircolor_r 0\ncl_crosshaircolor_g 255\ncl_crosshaircolor_b 170\ncl_crosshairdot 0\nviewmodel_fov 68\nviewmodel_offset_x 1\nviewmodel_offset_y 1\nviewmodel_offset_z -1"),
        h("4. Куда вставить команды"),
        b("Создайте в папке игры файл autoexec.cfg: Steam → ПКМ по CS2 → Управление → Показать файлы игры → game/csgo/cfg/autoexec.cfg.",
          "Вставьте команды выше и сохраните файл.",
          "В Steam → Свойства CS2 → Параметры запуска добавьте: +exec autoexec.cfg",
          "Либо вводите команды по одной в консоли игры (включите консоль в настройках: Настройки → Игра → Консоль разработчика → Да)."),
        p("Если после обновления игры команда перестала работать — проверьте её название в консоли через поиск, Valve иногда меняет синтаксис."),
        p("Источники: официальный блог Counter-Strike (настройки HUD и радара), сообщество Steam Guides. Гайд подготовлен GufeShop."),
    ]


def content_for(item: dict) -> list:
    title = item.get("title") or ""
    low = title.lower()
    section = (item.get("section") or "").lower()
    if "cs2 radar/hud" in low or ("cs2" in low and "radar" in low):
        return _cs2_radar_content()

    blocks: list = [p(f"Подробное практическое руководство: {title}. Материал подготовлен магазином GufeShop — только легальные настройки и полезные файлы, без читов и обходов античита.")]
    if "fps" in low or "оптимизац" in low or "windows" in low or "реестр" in low or "debloat" in low or "пинг" in low or "латентность" in low:
        game = title.split("—")[0].strip()
        blocks += [
            h("Шаг 1. Подготовка"),
            b("Создайте точку восстановления системы (Win+R → rstrui → «Создать точку восстановления»).",
              "Закройте лишние программы и обновите драйвер видеокарты (NVIDIA/AMD с сайта производителя).",
              "Запишите текущий FPS в игре (Steam: параметры запуска -console, команда net_graph 1 или встроенный счётчик)."),
            h("Шаг 2. Питание и Game Mode"),
            code("powercfg -setactive 8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c\npowercfg -h off"),
            p("Схема «Высокая производительность» не даёт Windows усыплять процессор. Включите «Игровой режим»: Параметры → Игры → Игровой режим → Вкл. Отключите запись Game DVR: Параметры → Игры → Записи → выкл."),
            h("Шаг 3. Автозагрузка и службы"),
            b("Диспетчер задач → Автозагрузка: отключите всё, кроме антивируса и драйверов.",
              "Win+R → msconfig → Службы → скрыть службы Майкрософт и отключить лишние (Xbox, Print Spooler, Remote Registry, SysMain при HDD).",
              "Отключите телеметрию: Параметры → Конфиденциальность → Общие → выкл. «Отправлять данные»."),
            h("Шаг 4. Сеть и пинг"),
            b("DNS: 1.1.1.1 и 1.0.0.1 в настройках адаптера.",
              "Отключите автотюнинг TCP: netsh int tcp set global autotuninglevel=normal",
              "Проверьте загрузку канала: speedtest.net; для Wi-Fi используйте 5 ГГц или кабель.",
              "Закройте торренты, облачные синхронизации и браузерные вкладки перед игрой."),
            h("Шаг 5. Проверка результата"),
            p("Запустите игру и замерьте FPS до/после. Прирост зависит от железа: на слабых ПК и ноутбуках он заметнее. Все изменения обратимы — при необходимости верните точку восстановления."),
        ]
    elif any(g in low for g in ("config pack", "settings pack", "crosshair pack", "launch options", "autoexec", "viewmodel", "keybind", "sensitivity pack", "hud pack", "config")):
        game = title.split("—")[0].split("Config")[0].split("Pack")[0].strip()
        blocks += [
            h("Что это"),
            p(f"Набор настроек для {game}: готовые консольные команды, параметры запуска и рекомендации по прицелу/управлению. Все значения — стандартные настройки игры."),
            h("Как применить"),
            b("Найдите папку конфигов игры через Steam → ПКМ по игре → Управление → Показать файлы игры.",
              "Создайте или откройте autoexec.cfg и вставьте команды из архива/сообщения.",
              "В параметрах запуска Steam добавьте: +exec autoexec.cfg",
              "Если команда устарела после патча — проверьте её в консоли и замените на актуальную."),
            h("Рекомендуемые параметры запуска"),
            code("-novid -high -nojoy +fps_max 0 +cl_forcepreload 1"),
            h("Советы"),
            b("Не ставьте fps_max 999 на слабом ПК — ограничьте по герцовке монитора (например, 144 или 165).",
              "Настройте разрешение и соотношение сторон под свой монитор.",
              "Не используйте читы, макросы с обходом античита и сторонние инжекторы — это риск блокировки."),
        ]
    elif "minecraft" in low or low.startswith("mc "):
        blocks += [
            h("Что понадобится"),
            b("Установленный Minecraft Java Edition нужной версии.",
              "Forge или Fabric (для модов) и OptiFine/Sodium (для оптимизации).",
              "Java 17+ для версий 1.18+ (скачать с oracle.com/java/technologies/downloads)."),
            h("Установка"),
            b("Запустите установщик Forge/Fabric и выберите папку .minecraft.",
              "Скопируйте файлы из архива в .minecraft/mods (моды) или .minecraft/resourcepacks (ресурс-паки).",
              "В лаунчере выберите профиль Forge/Fabric и запустите игру.",
              "В настройках игры подключите ресурс-пак и выставьте графику."),
            h("Популярные моды для FPS"),
            b("Sodium + Lithium + Starlight (Fabric) — стабильный прирост FPS.",
              "OptiFine — шейдеры и тонкая настройка графики.",
              "FerriteCore и ImmediatelyFast — меньше потребление памяти и быстрее интерфейс."),
        ]
    elif "ahk" in low or "скрипт" in low or "python" in low or "бот" in low or "парсер" in low:
        blocks += [
            h("Что внутри"),
            p("Готовый скрипт и инструкция по запуску. Скрипты AHK предназначены для удобства управления (переназначение клавиш, быстрые действия) и не являются читами."),
            h("Запуск AHK"),
            b("Скачайте AutoHotkey v2 с autohotkey.com и установите.",
              "Сохраните файл .ahk из архива в любую папку.",
              "Дважды кликните по файлу — скрипт запустится; в трее появится значок AHK.",
              "Для остановки: ПКМ по значку → Exit."),
            h("Пример безопасного скрипта"),
            code("#Requires AutoHotkey v2.0\n#SingleInstance Force\nF1::Send \"{Enter}\"\nEsc::ExitApp"),
            h("Python"),
            b("Установите Python 3.11+ с python.org (галочка Add Python to PATH).",
              "Выполните: pip install -r requirements.txt",
              "Запустите: python main.py (или файл из архива)."),
        ]
    elif "figma" in low or "capcut" in low or "alight" in low or "adobe" in section or "ae " in low:
        blocks += [
            h("Что внутри"),
            p("Готовые шаблоны/пресеты для монтажа и дизайна. Подходит для CapCut, Alight Motion, Figma, After Effects."),
            h("Как использовать"),
            b("CapCut: Новый проект → импорт своих клипов → повторите переходы/эффекты по таймингам из шаблона.",
              "Alight Motion: Project → Presets → Import → выберите XML-файл пресета.",
              "Figma: создайте файл → импортируйте SVG/HTML или соберите макет по структуре из архива.",
              "After Effects: File → Import → замените текст/футажи на свои."),
            h("Советы"),
            b("Используйте музыку без авторских прав (YouTube Audio Library, Pixabay Music).",
              "Экспортируйте в 1080p 30/60 fps для соцсетей.",
              "Не используйте чужие видео без разрешения автора."),
        ]
    elif "tiktok" in low or "youtube" in low or "reels" in low or "vk " in low or "twitch" in low or "хук" in low:
        blocks += [
            h("Как пользоваться"),
            p("Готовый контент-пак: идеи, хуки, сценарии и шаблоны для коротких видео и постов."),
            b("Выберите 5–10 идей из списка и адаптируйте под свою тему.",
              "Снимите короткое видео 15–30 секунд: хук в первые 2 секунды, суть, призыв подписаться.",
              "Добавьте субтитры и обложку — это повышает досмотры.",
              "Публикуйте регулярно 3–5 раз в неделю и анализируйте статистику."),
            h("Примеры хуков"),
            b("Ты делаешь это неправильно — и вот почему", "5 секунд, которые изменят твой результат",
              "Сохрани, чтобы не потерять", "Этот лайфхак скрывают"),
        ]
    elif "theme" in low or "тема" in low or "обои" in low or "аватар" in low or "икон" in low or "превью" in low or "баннер" in low:
        blocks += [
            h("Что внутри"),
            p("Набор графических материалов и тем оформления. Подходит для ПК и телефона."),
            h("Как установить"),
            b("Темы для Discord/Telegram/Steam: откройте файл темы через приложение (для BetterDiscord: Settings → Themes → Open Theme Folder).",
              "Обои: сохраните изображение и установите как фон рабочего стола/телефона.",
              "Аватарки: выберите понравившуюся и загрузите в профиль.",
              "Иконки: замените ярлыки через свойства ярлыка → Сменить значок."),
        ]
    elif "excel" in low or "таблиц" in low or "резюме" in low or "промпт" in low:
        blocks += [
            h("Что внутри"),
            p("Готовые шаблоны и подборки для работы и учёбы."),
            h("Как использовать"),
            b("Excel: откройте файл в Excel, Google Таблицах или LibreOffice — формулы уже настроены.",
              "Резюме: откройте DOCX в Word/Google Документах, замените текст в [скобках], сохраните в PDF.",
              "Промпты: скопируйте текст, замените данные в [скобках] и отправьте нейросети."),
        ]
    else:
        blocks += [
            h("Что внутри"),
            p("Готовый цифровой материал по теме с пошаговой инструкцией."),
            h("Как использовать"),
            b("Ознакомьтесь с описанием и следуйте шагам из инструкции.",
              "Перед изменением системных файлов сделайте резервную копию.",
              "Если что-то не работает — напишите в чат сделки."),
        ]
    blocks.append(p("🏷 GufeShop — цифровые товары с автовыдачей 24/7. Приходите ещё!"))
    return blocks


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()
    logging.disable(logging.CRITICAL)
    token = get_token()
    pages = json.loads(PAGES_FILE.read_text(encoding="utf-8")) if PAGES_FILE.exists() else {}
    links = gshop.load_links()
    client = FunPayClient(); client.connect()
    lots = [l for l in client.get_my_lots() if str(l["id"]) != str(config.LOT_ID)]
    cat = gshop.load_catalog()
    by_title = {x["title"]: x for x in cat}
    targets = []
    for l in lots:
        oid = str(l["id"])
        if args.only and oid != str(args.only):
            continue
        item = by_title.get(l["title"]) or gshop.find_item_by_title(l["title"]) or {}
        # пропускаем лоты, у которых уже есть telegra.ph ссылка
        if oid in pages and str(pages[oid].get("url", "")).startswith("https://telegra.ph/"):
            continue
        targets.append((oid, l["title"], item))
    if args.limit:
        targets = targets[: args.limit]
    print("К публикации:", len(targets), flush=True)
    ok = 0
    errors = 0
    for i, (oid, title, item) in enumerate(targets, 1):
        try:
            content = content_for({"title": title, **item})
            res = _api("createPage", {
                "access_token": token,
                "title": title[:250],
                "author_name": "GufeShop",
                "content": content,
            })
            if not res.get("ok"):
                err = str(res.get("error") or res)
                print(f"[{i}] {oid} ERR: {err[:150]}", flush=True)
                errors += 1
                if "FLOOD_WAIT" in err:
                    PAGES_FILE.write_text(json.dumps(pages, ensure_ascii=False, indent=1), encoding="utf-8")
                    gshop.LINKS_FILE.write_text(json.dumps(links, ensure_ascii=False, indent=1), encoding="utf-8")
                    print("FLOOD_WAIT — сохранил прогресс и остановился (повторю позже)", flush=True)
                    return
                time.sleep(2)
                continue
            page = res["result"]
            url = page["url"]
            pages[oid] = {"path": page["path"], "url": url, "title": title}
            links[oid] = url
            ok += 1
            if i % 10 == 0 or i <= 3:
                print(f"[{i}/{len(targets)}] {oid} → {url}", flush=True)
            time.sleep(0.35)
        except Exception as exc:
            errors += 1
            print(f"[{i}] {oid} EXC: {str(exc)[:150]}", flush=True)
            if "FLOOD_WAIT" in str(exc):
                PAGES_FILE.write_text(json.dumps(pages, ensure_ascii=False, indent=1), encoding="utf-8")
                gshop.LINKS_FILE.write_text(json.dumps(links, ensure_ascii=False, indent=1), encoding="utf-8")
                return
            time.sleep(2)
        if i % 25 == 0:
            PAGES_FILE.write_text(json.dumps(pages, ensure_ascii=False, indent=1), encoding="utf-8")
            gshop.LINKS_FILE.write_text(json.dumps(links, ensure_ascii=False, indent=1), encoding="utf-8")
    PAGES_FILE.write_text(json.dumps(pages, ensure_ascii=False, indent=1), encoding="utf-8")
    gshop.LINKS_FILE.write_text(json.dumps(links, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"ГОТОВО: опубликовано {ok}, ошибок {errors}, всего страниц {len(pages)}", flush=True)


if __name__ == "__main__":
    main()


def publish_pending(limit: int = 10) -> tuple[int, int]:
    """Публикует до limit недостающих страниц из каталога (для фонового потока бота).
    Возвращает (опубликовано, flood_wait_sec)."""
    try:
        token = get_token()
    except Exception as exc:
        print(f"telegraph token error: {exc}", flush=True)
        return 0, 3600
    pages = json.loads(PAGES_FILE.read_text(encoding="utf-8")) if PAGES_FILE.exists() else {}
    links = gshop.load_links()
    cat = gshop.load_catalog()
    targets = [x for x in cat if x.get("funpay_offer_id") and str(x["funpay_offer_id"]) not in pages]
    done = 0
    for item in targets[:limit]:
        oid = str(item["funpay_offer_id"])
        try:
            content = content_for(item)
            res = _api("createPage", {"access_token": token, "title": (item.get("title") or "")[:250],
                                      "author_name": "GufeShop", "content": content})
            if not res.get("ok"):
                err = str(res.get("error") or res)
                if "FLOOD_WAIT" in err:
                    try:
                        wait = int(err.split("FLOOD_WAIT_")[1].split("'")[0].split('"')[0])
                    except Exception:
                        wait = 3600
                    PAGES_FILE.write_text(json.dumps(pages, ensure_ascii=False, indent=1), encoding="utf-8")
                    gshop.LINKS_FILE.write_text(json.dumps(links, ensure_ascii=False, indent=1), encoding="utf-8")
                    return done, wait
                continue
            page = res["result"]
            pages[oid] = {"path": page["path"], "url": page["url"], "title": item.get("title") or ""}
            links[oid] = page["url"]
            done += 1
            time.sleep(1.0)
        except Exception as exc:
            if "FLOOD_WAIT" in str(exc):
                return done, 3600
            continue
    if done:
        PAGES_FILE.write_text(json.dumps(pages, ensure_ascii=False, indent=1), encoding="utf-8")
        gshop.LINKS_FILE.write_text(json.dumps(links, ensure_ascii=False, indent=1), encoding="utf-8")
    return done, 0
