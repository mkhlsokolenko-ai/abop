"""Сторож полноты совместимого слоя `/api/modules/*` — контракт тонкого клиента по идеологии
«работа / настройка» (слово владельца 20.12 13:40: десктоп и тонкий клиент — область работы,
веб-платформа — область настройки и управления).

У каждой ручки сайдкара (desktop/sidecar/modules/<модуль>/module.py) ровно одна судьба на
платформе: таблица `_КАРТА`, фасад `routes/desktop_*.py`, нативная ручка под тем же префиксом
(`routes/runs.py`), справочник настроек `НА_ВЕБ_ПЛАТФОРМЕ` (честный 501 «на веб-платформе») или
`ТОЛЬКО_В_ПРИЛОЖЕНИИ` (честный 501 «только в приложении»). Инвентаризация — чистым AST, без импорта
сайдкара: тот поднимает SQLite и ходит в сеть. Красным будет и ручка без судьбы (в вебе она молча
получила бы 501 «ещё не переехала»), и запись без ручки, и две судьбы сразу, и ловушка не последней.
"""
from __future__ import annotations

import ast
import os
import re
from pathlib import Path

from fastapi.testclient import TestClient

os.environ["ABOP_DEV_AUTH"] = "1"
os.environ["ABOP_RUN_WORKERS"] = "0"

from server.routes import desktop_cabinet, desktop_compat  # noqa: E402
from server.web_api import app  # noqa: E402

КОРЕНЬ = Path(__file__).resolve().parents[1]
МЕТОДЫ = {"get", "post", "put", "patch", "delete"}
HTTP = {"GET", "POST", "PUT", "PATCH", "DELETE"}

# Ручки платформы под префиксом без пары у сайдкара — каждая с причиной. Появится пара или уйдёт
# ручка — строка устареет, и тест скажет убрать её отсюда.
ТОЛЬКО_НАШИ = {
    ("GET", "/api/modules/{}/{}"): "ловушка таблицы: судьбы раскладывает этот сторож",
    ("POST", "/api/modules/auth/login"): "вход веб-версии в Keycloak приложения",
    ("POST", "/api/modules/auth/refresh"): "продление сессии веб-версии",
    ("GET", "/api/modules/report-file/{}"): "одноразовая ссылка на PDF (в приложении файл писал себя сам)",
}
ЛОВУШКА = "/api/modules/{mod}/{rest:path}"


def _норм(путь: str) -> str:
    return re.sub(r"\{[^}]+\}", "{}", путь)


def _декораторы(fn, префикс: str) -> list[tuple[str, str]]:
    out = []
    for d in fn.decorator_list:
        if not (isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute)):
            continue
        им = d.func.attr
        арг = [a for a in d.args if isinstance(a, ast.Constant) and isinstance(a.value, str)]
        if им in МЕТОДЫ and арг:
            out.append((им.upper(), префикс + арг[0].value))
        elif им == "api_route" and арг:
            методы = []
            for k in d.keywords:
                if k.arg == "methods":
                    try:
                        методы = [str(m).upper() for m in ast.literal_eval(k.value)]
                    except ValueError:   # methods=<имя>, как у ловушки: считаем GET, для полноты хватает
                        методы = []
            for м in методы or ["GET"]:
                out.append((м, префикс + арг[0].value))
    return out


def сайдкар() -> dict[tuple[str, str], str]:
    """(метод, нормализованный путь) → `модуль/ручка` по всем module.py сайдкара."""
    ручки = {}
    for пакет in sorted((КОРЕНЬ / "desktop" / "sidecar" / "modules").iterdir()):
        ф = пакет / "module.py"
        if ф.is_file():
            for уз in ast.walk(ast.parse(ф.read_text(encoding="utf-8"))):
                if isinstance(уз, (ast.AsyncFunctionDef, ast.FunctionDef)):
                    for м, п in _декораторы(уз, f"/api/modules/{пакет.name}"):
                        ручки[(м, _норм(п))] = f"{пакет.name}/{уз.name}"
    return ручки


def судьбы() -> dict[str, dict[tuple[str, str], str]]:
    """Пять ведёр классификации платформы (чистый AST, без импорта сайдкара)."""
    карта, фасады, нативные, локально, навеб = {}, {}, {}, {}, {}
    for ф in sorted((КОРЕНЬ / "server" / "routes").glob("*.py")):
        дер = ast.parse(ф.read_text(encoding="utf-8"))
        свой = ф.name.startswith("desktop_")
        for уз in ast.walk(дер):
            if isinstance(уз, (ast.AsyncFunctionDef, ast.FunctionDef)):
                for м, п in _декораторы(уз, ""):
                    if п.startswith("/api/modules/"):
                        (фасады if свой else нативные)[(м, _норм(п))] = f"{ф.name}:{уз.name}"
            if not свой:
                continue
            цели = уз.targets if isinstance(уз, ast.Assign) else ([уз.target] if isinstance(уз, ast.AnnAssign) else [])
            if len(цели) == 1 and isinstance(цели[0], ast.Name) and уз.value is not None:
                им = цели[0].id
                if им == "_КАРТА" and isinstance(уз.value, ast.List):
                    for э in уз.value.elts:
                        if isinstance(э, ast.Tuple) and len(э.elts) >= 2:
                            try:
                                карта[(ast.literal_eval(э.elts[0]), _норм(ast.literal_eval(э.elts[1])))] = f"{ф.name}:_КАРТА"
                            except ValueError:
                                pass
                if им in ("ТОЛЬКО_В_ПРИЛОЖЕНИИ", "НА_ВЕБ_ПЛАТФОРМЕ") and isinstance(уз.value, ast.Dict):
                    for к in уз.value.keys:
                        try:
                            м, хвост = ast.literal_eval(к).split(" ", 1)
                            (локально if им == "ТОЛЬКО_В_ПРИЛОЖЕНИИ" else навеб)[(м, _норм("/api/modules/" + хвост))] = f"{ф.name}:{им}"
                        except ValueError:
                            pass
    return {"карта": карта, "фасады": фасады, "нативные": нативные, "локально": локально, "на веб-платформе": навеб}


def test_каждая_ручка_сайдкара_имеет_судьбу():
    """Ручка без судьбы в вебе получает 501 «ещё не переехала» — это долг, а не контракт."""
    покрыто = set().union(*судьбы().values())
    без_судьбы = sorted(set(сайдкар()) - покрыто)
    assert not без_судьбы, f"ручки сайдкара без судьбы в вебе (поймает ловушка «ещё не переехала»): {без_судьбы}"


def test_записей_без_сайдкара_нет():
    """Запись без ручки сайдкара — мёртвый маппинг; исключения — только из белого списка с причиной."""
    покрыто = set().union(*судьбы().values())
    лишние = sorted(покрыто - set(сайдкар()))
    неожиданные = [к for к in лишние if к not in ТОЛЬКО_НАШИ]
    assert not неожиданные, f"записи без ручки сайдкара: {неожиданные}"
    устаревшие = sorted(set(ТОЛЬКО_НАШИ) - set(лишние))
    assert not устаревшие, f"в белом списке записи без пары (ручка ушла или появилась в сайдкаре): {устаревшие}"


def test_у_ручки_одна_судьба():
    """Две судьбы — это ambiguity: настройка не может одновременно форвардиться таблицей или фасадом."""
    видели, дубли = {}, []
    for ведро, записи in судьбы().items():
        for к in записи:
            if к in видели:
                дубли.append((к, видели[к], ведро))
            видели.setdefault(к, ведро)
    assert not дубли, f"ручки с двумя судьбами: {дубли}"


def test_ловушка_последняя_среди_modules():
    """Ловушка `/api/modules/{mod}/{rest:path}` срабатывает по порядку маршрутов: встань она раньше
    фасада — фасад стал бы недостижимым, и веб молча отвечал бы 501 вместо работы."""
    порядок: list[str] = []

    def обойти(маршруты, префикс: str = "") -> None:
        for м in маршруты:
            исходный = getattr(м, "original_router", None)
            вложенные = (getattr(исходный, "routes", None)
                         or getattr(getattr(м, "router", None), "routes", None))
            if вложенные:
                контекст = getattr(м, "include_context", None)
                обойти(вложенные, префикс + str(getattr(контекст, "prefix", "") or getattr(м, "prefix", "") or ""))
                continue
            путь = префикс + str(getattr(м, "path", "") or "")
            if путь.startswith("/api/modules/"):
                порядок.append(путь)

    обойти(app.routes)
    assert порядок and порядок[-1] == ЛОВУШКА, f"ловушка не последняя среди /api/modules/*: {порядок[-3:]}"


def test_справочники_написаны_по_шаблону():
    """Ключ справочника — «METHOD модуль/хвост» с HTTP-методом и причиной: иначе `_причина` молчит."""
    for имя, справочник in (("ТОЛЬКО_В_ПРИЛОЖЕНИИ", desktop_compat.ТОЛЬКО_В_ПРИЛОЖЕНИИ),
                            ("НА_ВЕБ_ПЛАТФОРМЕ", desktop_compat.НА_ВЕБ_ПЛАТФОРМЕ)):
        for ключ, причина in справочник.items():
            м, _, хвост = ключ.partition(" ")
            assert м in HTTP and "/" in хвост and причина.strip(), f"{им}: ключ «{ключ}» не по шаблону"


def test_статические_копии_равны_сайдкару():
    """Справочные данные фасадов — копии сайдкара: роли, каналы, политика. Разошлись — веб и
    приложение показывают разное."""
    чат = (КОРЕНЬ / "desktop" / "sidecar" / "modules" / "chat" / "module.py").read_text(encoding="utf-8")
    пресеты = eval(re.search(r"^ROLE_PRESETS = (\{[^}]*\})", чат, re.M).group(1))  # noqa: S307 — литерал исходника
    assert {к: list(в) for к, в in desktop_cabinet.РОЛИ_АГЕНТОВ.items()} == {к: list(в) for к, в in пресеты.items()}
    assert desktop_compat._КАНАЛ_RU == eval(re.search(r"^_CH_RU = (\{[^}]*\})", чат, re.M | re.S).group(1))  # noqa: S307
    безоп = (КОРЕНЬ / "desktop" / "sidecar" / "modules" / "security" / "module.py").read_text(encoding="utf-8")
    политика = eval(re.search(r"def policy\(\).*?return (\{.*?\n    \})", безоп, re.S).group(1))  # noqa: S307 — литерал
    assert desktop_cabinet.ПОЛИТИКА == политика, "ПОЛИТИКА разошлась с сайдкаром"


def test_ловушка_отказывает_по_идеологии():
    """Настройка — 501 «на веб-платформе» с адресом; локальное — 501 «только в приложении»; всё
    прочее — 501 «ещё не переехала». Ни одна ветка не подделывает успех."""
    with TestClient(app) as c:
        ответы = {
            "бюджет": c.put("/api/modules/agents/departments/f1/budget", json={"лимит": 1}),
            "отзыв": c.delete("/api/modules/control/permissions/b1"),
            "установка": c.post("/api/modules/verticals/v1/install"),
            "нулевой": c.post("/api/modules/verticals/v1/zero-scan"),
            "активная": c.post("/api/modules/verticals/v1/activate"),
            "граф": c.get("/api/modules/graphlens/job/j1"),
            "сохранить": c.post("/api/modules/chat/abop-artifact/a1/save"),
            "неизвестная": c.get("/api/modules/chat/zzz-нет-такой-ручки"),
        }
    for имя in ("бюджет", "отзыв", "установка", "нулевой", "активная"):
        ответ = ответы[имя]
        текст = ответ.json()["detail"]
        assert ответ.status_code == 501 and "веб-платформе" in текст and "приложении" not in текст, (имя, текст)
    assert "бюджет только читается" in ответы["бюджет"].json()["detail"]
    assert "Права доступа" in ответы["отзыв"].json()["detail"]
    assert "Настройки" in ответы["установка"].json()["detail"]
    # кнопки появились на платформе 20.12 (слово владельца «2 — принял») — прямые вызовы из тонкого клиента ведут туда
    assert "Нулевой прогон" in ответы["нулевой"].json()["detail"]
    assert "Сделать активной" in ответы["активная"].json()["detail"]
    for имя in ("граф", "сохранить"):
        ответ = ответы[имя]
        assert ответ.status_code == 501 and "приложении" in ответ.json()["detail"], (имя, ответ.text)
    неизвестная = ответы["неизвестная"]
    assert неизвестная.status_code == 501 and "ещё не переехала" in неизвестная.json()["detail"]


def test_запись_в_сторе_живым_маршрутом():
    """Маппинг «записать сообщение» и «правка meta» ушёл из таблицы в фасад: живой маршрут платформы
    остался, через /api/modules он больше не идёт — только фасад с конвертом сайдкара."""
    with TestClient(app) as c:
        тред = c.post("/api/modules/chat/threads", json={"title": "сторож судьбы", "skills": []})
        tid = тред.json()["id"]
        ответ = c.post(f"/api/modules/chat/threads/{tid}/messages", json={"role": "user", "content": "вопрос"})
    assert ответ.status_code == 501 and "ещё не переехала" in ответ.json()["detail"]
