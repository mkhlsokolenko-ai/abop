# -*- coding: utf-8 -*-
"""Тир 2 в обоих клиентах (тонкий клиент boot113/wire113 и сайдкар десктопа).

13 внешних инструментов (wiki geo domain speller macro moex sci crypto github rss qr ip_info
weather) приходят ТЕМ ЖЕ каталогом /abop-tools, что и тир 1 — клиент имён не хардкодит:
новая карточка из каталога появляется в шторке и чипах без правки клиента. Поверх контракта
тура 1 каталог добавляет два поля, и правки клиентов только про них:

- example (dict аргументов) — форма запуска предзаполнена рабочим примером из каталога;
- external (bool) — параметры уходят сервису за пределы ABOP: ручной запуск спрашивает явное
  согласие (перечень полей), POST /abop-tools/run несёт external_confirmed: true ТОЛЬКО после
  «Передать внешнему API»; в чате согласие — человек сам подключил инструмент чипом;
- qr отдаёт png_base64 (в ответе /run — результат.png_base64, в чате — поле события tool_done
  вне текста): показ картинкой, base64 валидируется, в JSON-вывод не вываливается.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

КОРЕНЬ = Path(__file__).resolve().parents[1]
WIRE = КОРЕНЬ / "desktop" / "ui" / "core" / "wire113.js"
CSS = КОРЕНЬ / "desktop" / "ui" / "core" / "v113.css"
DESKTOP = КОРЕНЬ / "desktop"
sys.path.insert(0, str(DESKTOP))   # сайдкар-тесты импортируют sidecar.* как пакет (домашний стиль)


def _wire() -> str:
    return WIRE.read_text(encoding="utf-8")


# ── каталог: example и external доезжают до обоих клиентов ─────────────────────────────────────

def test_каталог_тащит_пример_и_флаг_внешнего():
    """Карточка тира 2 несёт example/external — шторка и чипы их видят: предзаполнение формы
    и метка «внешний API» работают без правки клиента под каждый инструмент."""
    js = _wire()
    # шторка «Инструменты» (loadTools13)
    assert 'typeof т["example"] === "object"' in js and 'т["external"] === true' in js, \
        "loadTools13 теряет example/external каталога"
    # чипы чата (loadChatTools13)
    assert "внешний: т.external === true" in js, "чипы чата не знают про внешний API"
    # метка в списках: шторка и подбор чипов
    assert js.count(" · внешний API") >= 2, "метка внешнего API не показывается в списках"


def test_форма_предзаполнена_примером():
    """Форма запуска из example каталога: текст/число — value, choice — selected, json/code —
    тело textarea; тул без схемы получает запасное JSON-поле уже с примером, а не пустое {}."""
    блок = _wire().split("function toolFields13")[1].split("\nfunction ")[0]
    assert "const зн = пример[k]" in блок, "поле не читает значение примера"
    assert " selected" in блок, "choice не выбирает вариант из примера"
    assert 'esc(вл)' in блок and "value='" in блок, "скалярные поля не предзаполнены"
    assert "JSON.stringify(пример, null, 1)" in блок, "запасное JSON-поле не заполняется примером"


def test_карточка_тула_предупреждает_о_внешнем():
    """Карточка внешнего тула говорит, что параметры уйдут за пределы ABOP и спросит согласие;
    карточка с примером подписывает, что форма уже заполнена каталогом."""
    js = _wire()
    assert "Инструмент обращается к внешнему API" in js
    assert "Форма заполнена примером из каталога" in js


# ── согласие на внешний вызов и проброс external_confirmed ────────────────────────────────────

def test_внешний_тул_спрашивает_согласие_до_запуска():
    """Ручной запуск внешнего тула: сначала экран с перечнем полей и файлов («что уйдёт
    сервису»), external_confirmed в теле POST появляется только после «Передать»."""
    js = _wire()
    assert "function liveToolConfirm13" in js and 'primary("toolExtGo13", "Передать внешнему API")' in js
    assert 'т.внешний ? { external_confirmed: true } : {}' in js, \
        "external_confirmed должен ехать в POST только для внешнего тула после согласия"
    assert "liveToolExt13 = null" in js, "согласие обязано быть одноразовым — следующий запуск спросит снова"
    # отмена/закрытие согласия не пускает POST: кнопки только «Передать» и «Отмена»
    подтверждение = js.split("function liveToolConfirm13")[1].split("display8(")[1].split(");")[0]
    assert "toolExtGo13" in подтверждение and "toolGo13" not in подтверждение


def test_чат_подключение_это_согласие():
    """В чате отдельного экрана согласия нет: человек сам подключает инструмент чипом —
    подсказка подбора обязана говорить, что «внешний API» передаёт параметры вопроса сервису."""
    js = _wire()
    assert "подключая его, вы согласны" in js


def test_сайдкар_пробрасывает_согласие_платформе(monkeypatch):
    """Сайдкар — вторая половина пути ручного запуска: ToolRunIn.external_confirmed доезжает
    до abop_client.tool_run без потерь (гейт external_confirmed решает сервер)."""
    pytest.importorskip("sidecar.app", reason="сайдкар десктопа недоступен")
    from sidecar.modules.chat import module as chat
    поймали = {}

    def _run(tool_id, вход, файлы=None, external_confirmed=False, timeout=300):
        поймали.update(тул=tool_id, вход=вход, согласие=external_confirmed)
        return {"ok": True, "результат": {"текст": "готово"}, "артефакты": []}

    monkeypatch.setattr(chat.abop, "tool_run", _run)
    chat.abop_tool_run(chat.ToolRunIn(тул="wiki", вход={"запрос": "АБ"}, external_confirmed=True))
    assert поймали["согласие"] is True, "согласие потерялось в сайдкаре"
    assert поймали["вход"] == {"запрос": "АБ"}
    chat.abop_tool_run(chat.ToolRunIn(тул="wiki", вход={}))
    assert поймали["согласие"] is False, "без согласия поле должно ехать ложью, а не теряться"


def test_клиент_abop_кладёт_поле_только_после_согласия(monkeypatch):
    """abop_client.tool_run: external_confirmed появляется в теле POST только при True —
    внутренние тулы поля не несут, сервер отличает «не согласился» от «не внешний»."""
    pytest.importorskip("sidecar.app", reason="сайдкар десктопа недоступен")
    from sidecar import abop_client
    поймали = {}

    def _req(method, path, body=None, timeout=120, **_):
        поймали.update(метод=method, путь=path, тело=body)
        return {"ok": True, "результат": {}, "артефакты": []}

    monkeypatch.setattr(abop_client, "_req", _req)
    abop_client.tool_run("qr", {"текст": "привет"}, external_confirmed=True)
    assert поймали["тело"]["external_confirmed"] is True and поймали["путь"] == "/api/tools/qr/run"
    abop_client.tool_run("calc", {"выражение": "2+2"})
    assert "external_confirmed" not in поймали["тело"], "внутренний тул понёс чужое согласие"


# ── QR: png_base64 картинкой, base64 не вываливается в текст ──────────────────────────────────

def test_qr_картинкой_в_результате_и_чате():
    """png_base64 рисуется <img> (карточка результата и журнал tool_done), из JSON-вывода
    поле изымается — человек читает ответ, а не простыню base64."""
    js = _wire()
    assert "function qrImg13" in js
    assert 'qrImg13(з.png_base64)' in js, "журнал tool_done не рисует картинку события"
    assert 'delete показ["png_base64"]' in js, "base64 вываливается в JSON-вывод результата"
    assert "'<div class=\"tlImg13\">' + png" in js
    css = CSS.read_text(encoding="utf-8")
    assert ".qrImg13" in css and ".extRow13" in css, "нет стилей картинки и строк согласия"


def test_qrImg13_валидирует_base64():
    """Безопасный вывод: в src попадает только валидный base64 (алфавит, длина), пробелы
    стираются, кавычки/скобки и мусор картинкой не становятся. Проверяем саму функцию node-ом."""
    js = _wire()
    м = re.search(r"function qrImg13\(.*?\n\}", js, re.S)
    assert м, "qrImg13 не найдена в wire113"
    сценарий = м.group(0) + """
const png = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABf9" + "SjeW7AAAADUlEQVR42mNkqAkVAADTAQMB".repeat(2) + "==";
const ok = qrImg13(png);
if (!ok.startsWith('<img class="qrImg13"') || !ok.includes('src="data:image/png;base64,iVBOR')) throw new Error("валидный base64 не стал картинкой");
if (qrImg13(png.replace(/(.{40})/, "$1\\n")) !== ok) throw new Error("переводы строк не стираются");
if (qrImg13('"><img src=x onerror=alert(1)>') !== "") throw new Error("HTML в base64 прошёл в src");
if (qrImg13("iVBOR") !== "") throw new Error("короткий обрывок прошёл");
if (qrImg13(undefined) !== "" || qrImg13(null) !== "" || qrImg13(42) !== "") throw new Error("не-строка прошла");
if (qrImg13("A".repeat(3e6)) !== "") throw new Error("мегабайты прошли без потолка");
console.log("qr13 ok");
"""
    if not shutil.which("node"):
        pytest.skip("node недоступен — функцию qrImg13 не прогнать")
    p = subprocess.run([shutil.which("node"), "-"], input=сценарий.encode("utf-8"),
                       capture_output=True, timeout=60)
    assert p.returncode == 0, (p.stderr or p.stdout).decode("utf-8", "replace")[:400]
    assert "qr13 ok" in p.stdout.decode("utf-8", "replace")


# ── 13 инструментов: имена не хардкодятся, каталог — единственный источник ─────────────────────

ТИР2 = ("wiki", "geo", "domain", "speller", "macro", "moex", "sci", "crypto",
        "github", "rss", "qr", "ip_info", "weather")


def test_имена_тура_2_не_хардкодятся_в_клиентах():
    """Клиент знает только контракт каталога: ни одного из 13 имён в desktop/ нет — новая
    карточка (example/external) доезжает в шторку, чипы и запуск без правки клиента.
    Исключения — не туры: «github» в карте логотипов коннекторов (wire113 LOGOS13) и имя
    IdP входа (auth.py login) существовали до тира 2 и к инструментам отношения не имеют."""
    легально = {("github", "wire113.js"), ("github", "auth.py")}
    for корень in (DESKTOP / "ui", DESKTOP / "sidecar"):
        for ф in корень.rglob("*"):
            if ф.suffix not in (".js", ".py", ".html", ".css") or not ф.is_file():
                continue
            текст = ф.read_text(encoding="utf-8", errors="replace")
            for имя in ТИР2:
                if (имя, ф.name) in легально:
                    continue
                assert not re.search(r'["\']' + имя + r'["\']', текст), \
                    f"{ф.name}: имя тира 2 «{имя}» захардкожено — источник каталог, не клиент"


def test_двойной_клиент_один_код():
    """Оба клиента (веб-релей и сайдкар) ходят в один и тот же wire113: ручка запуска одна —
    external_confirmed уйдёт обоими путями без дублирования логики."""
    js = _wire()
    assert js.count('api(M + "/abop-tools/run"') == 1, "путь запуска тулов должен быть один"
