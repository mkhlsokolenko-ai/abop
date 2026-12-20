"""Фасад кабинета, соединителей и прав для веб-версии десктопа — ручки с перекладкой контракта.

Кабинет в приложении собирал ответ из нескольких ручек платформы и гасил их отказы в данные
(«назначено: false», пустые списки): экран читает состояние, а не ошибку. Здесь то же — поверх
живых `/api/*`; таблица чистых форвардов и внутренний ход — в desktop_compat (ядро).
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from .desktop_compat import _деталь, _json, _json_ответ, _роли_без_служебных

router = APIRouter()

@router.get("/api/modules/cabinet/quota")
async def квота_веб(запрос: Request) -> Response:
    """Личные лимиты стоимости. Отказ платформы — не ошибка экрана: «назначено: false» и честная
    строка «квоту назначает администратор» (так гасит сайдкар)."""
    код, данные = await _json("GET", "/api/me/quota", запрос, параметры={})
    if код >= 400:
        return _json_ответ({"назначено": False, "лимиты": [], "error": _деталь(код, данные)})
    return _json_ответ(данные if isinstance(данные, dict) else {})
@router.get("/api/modules/cabinet/prefs")
async def личные_списки_веб(запрос: Request) -> Response:
    """Личные списки `{prefs: {ключ: значение}}`; пусто — не ошибка, клиент живёт на локальной копии."""
    код, данные = await _json("GET", "/api/me/prefs", запрос, параметры={})
    if код >= 400:
        return _json_ответ({"prefs": {}, "error": _деталь(код, данные)})
    return _json_ответ(данные if isinstance(данные, dict) else {"prefs": {}})
@router.get("/api/modules/cabinet/guides")
async def руководства_веб(запрос: Request) -> Response:
    """Руководства поставки. Сайдкар делал ссылки абсолютными для внешнего браузера; в вебе origin
    тот же — отдаём как есть. Нет руководств — не ошибка кабинета."""
    код, данные = await _json("GET", "/api/guides", запрос, параметры={})
    if код >= 400 or not isinstance(данные, dict):
        return _json_ответ({"guides": [], "error": _деталь(код, данные) if код >= 400 else ""})
    return _json_ответ({"guides": данные.get("guides") or []})
@router.get("/api/modules/cabinet/usage")
async def профиль_и_среда_веб(запрос: Request) -> dict:
    """Кто я (отдел/роли/уровень) и жив ли ABOP — одним ответом, как у сайдкара (два внутренних)."""
    # подряд, не gather: вложенные запросы друг рядом с другом вешают TestClient (дым в tests),
    # а выигрыш от параллельности здесь — миллисекунды
    _, я = await _json("GET", "/api/me", запрос, параметры={})
    код_зд, зд = await _json("GET", "/api/health", запрос, параметры={})
    usr = (я or {}).get("user", я) or {} if isinstance(я, dict) else {}
    return {"ok": True, "user": usr, "department": usr.get("department"),
            "roles": _роли_без_служебных(usr.get("roles") or []), "level": usr.get("level"),
            "runtime": {"llm": (зд or {}).get("llm") if isinstance(зд, dict) else None,
                        "status": (зд or {}).get("status") or (зд or {}).get("ok") if isinstance(зд, dict) else None,
                        "abop": bool(код_зд < 400 and isinstance(зд, dict) and зд.get("ok"))}}
@router.post("/api/modules/cabinet/telegram/code")
async def код_телеграм_веб(запрос: Request) -> Response:
    """Одноразовый код на привязку канала: токен канала выдаёт ABOP боту, а не клиенту."""
    код, данные = await _json("POST", "/api/channels/telegram/code", запрос, тело=b"{}", параметры={})
    if код >= 400:
        return _json_ответ({"ok": False, "error": _деталь(код, данные), "status": код})
    return _json_ответ(данные if isinstance(данные, dict) else {})
@router.get("/api/modules/cabinet/sources")
async def источники_веб(запрос: Request) -> Response:
    """Рабочие источники — чтение, не настройка: Data Plane платформы и RBAC/ABAC realm abop, как
    у сайдкара (cabinet/module.py::sources). Локальных файлов компьютера в браузере нет; новые
    источники подключают на веб-платформе — здесь честная строка об этом вместо двух заглушек."""
    return _json_ответ({
        "connectors": [{"id": "abop-data", "title": "ABOP Data Plane (коннекторы + рецепты)", "status": "ready"}],
        "локально": "файлов этого компьютера в вебе нет; новые источники подключают на веб-платформе ABOP",
        "rbac": {"status": "enforced",
                 "note": "роли/доступ к инструментам и источникам — RBAC/ABAC ABOP (realm abop)"}})
@router.get("/api/modules/connectors/list")
async def соединители_веб(запрос: Request) -> dict:
    """Витрина соединителей теми же полями, что у сайдкара (connectors/module.py::connectors):
    коннекторы и рецепты Data Plane платформы. Локальных источников (файлы этого компьютера) в
    вебе нет — список пуст, поле на месте: панель рисует по нему раздел."""
    код_к, коннекторы = await _json("GET", "/api/data/connectors", запрос, параметры={})
    код_р, рецепты = await _json("GET", "/api/data/recipes", запрос, параметры={})
    ошибка = None
    if код_к >= 400 or код_р >= 400:
        ошибка = _деталь(код_к if код_к >= 400 else код_р, коннекторы if код_к >= 400 else рецепты)
    список_коннекторов, список_рецептов = [], []
    for c in ((коннекторы or {}).get("connectors") or []) if код_к < 400 and isinstance(коннекторы, dict) else []:
        c = c if isinstance(c, dict) else {}
        система = c.get("system") or {}
        заметка = f"{система.get('kind', '')} · {система.get('egress', '')}".strip(" ·") if система else ""
        список_коннекторов.append({
            "id": c.get("id"), "title": c.get("title") or c.get("id"), "kind": "abop",
            "note": заметка or (c.get("adapter") or c.get("target") or ""),
            "status": "ready" if c.get("allowed", True) else "blocked",
            "allowed": c.get("allowed", True), "access_reason": c.get("access_reason")})
    for р in ((рецепты or {}).get("recipes") or []) if код_р < 400 and isinstance(рецепты, dict) else []:
        р = р if isinstance(р, dict) else {}
        список_рецептов.append({"id": р.get("name") or р.get("id"), "title": р.get("title") or р.get("name"),
                                "entity": р.get("entity") or р.get("target"),
                                "note": р.get("note") or р.get("source") or "", "status": "ready"})
    return {"connectors": список_коннекторов, "recipes": список_рецептов, "local": [], "abop_error": ошибка}
@router.get("/api/modules/security/me")
async def права_мои_веб(запрос: Request) -> dict:
    """Реальные права текущего пользователя из `/api/me` платформы (RBAC/ABAC по ролям и отделу
    Keycloak realm abop). `user` — логин строкой: экраны «Права и доступ», «Профиль» и «Личный
    кабинет» печатают его как имя (у сайдкара там словарь профиля — тот же экран показывал бы
    «[object Object]»); почта и имя человека — рядом, как в `/api/auth/me`."""
    код, данные = await _json("GET", "/api/me", запрос, параметры={})
    if код >= 400:
        return {"ok": False, "error": _деталь(код, данные), "status": код}
    usr = (данные or {}).get("user") or {} if isinstance(данные, dict) else {}
    return {"ok": True, "user": usr.get("name") or "", "name": usr.get("display") or usr.get("name") or "",
            "email": usr.get("email") or "", "department": usr.get("department") or "",
            "roles": _роли_без_служебных(usr.get("roles") or []), "level": usr.get("level")}
ПОЛИТИКА = {
    "roles": [
        {"role": "manager", "allowed": ["chat", "agents:run", "export"], "denied": ["admin", "connectors:write"]},
        {"role": "analyst", "allowed": ["chat", "agents:run", "data:read", "export"], "denied": ["admin"]},
        {"role": "lecturer", "allowed": ["*"], "denied": []},
    ],
    "perimeter": "Агент не может получить прав больше, чем у роли, которая его собрала. "
                 "Проверяется при сборке и деплое, вручную не редактируется.",
    "escalation": {"threshold": "высокая цена ошибки / выход наружу",
                   "note": "конфиг на сервере, изменение → аудит ИБ"},
    "reattest": {"period_days": 90, "note": "очередь ре-аттестации прав; просрочка → блок"},
    "audit_note": "Хэш-цепочка: каждая запись ссылается на предыдущую; правка задним числом видна сверкой.",
    "enforced": False,
}
@router.get("/api/modules/security/policy")
async def политика_веб() -> dict:
    return ПОЛИТИКА
@router.get("/api/modules/verticals/list")
async def вертикали_веб(запрос: Request) -> dict:
    """Каталог вертикалей + активная (выбор представления живёт в настройках установки)."""
    код_к, каталог = await _json("GET", "/api/verticals", запрос, параметры={})
    код_а, активная = await _json("GET", "/api/verticals/active", запрос, параметры={})
    if код_к >= 400 or код_а >= 400:
        raise HTTPException(код_к if код_к >= 400 else код_а,
                            _деталь(код_к if код_к >= 400 else код_а, каталог if код_к >= 400 else активная))
    вернуть = lambda x: x if isinstance(x, dict) else {}   # noqa: E731
    return {"вертикали": вернуть(каталог).get("вертикали") or [], "активная": вернуть(активная).get("активная") or {}}
РОЛИ_АГЕНТОВ = {
    "researcher": ("Ресёрчер", "Собери факты и контекст по задаче. Только проверяемое, помечай неуверенность."),
    "analyst": ("Аналитик", "На основе фактов найди закономерности и выводы. Структурируй."),
    "critic": ("Критик", "Проверь выводы на прочность: где натяжки, чего не хватает, что перепроверить."),
    "writer": ("Редактор", "Собери итог в чистый структурированный ответ для делового читателя."),
    "planner": ("Планировщик", "Разложи задачу на шаги с ответственными и сроками."),
    "finance": ("Финансист", "Посчитай экономику: затраты, эффект, риски. Числа только из данных."),
}
_РОЛИ_ПО_УМОЛЧАНИЮ = ("researcher", "analyst", "critic")
@router.get("/api/modules/chat/agent-roles")
async def роли_агентов_веб() -> list[dict]:
    return [{"id": k, "name": v[0], "brief": v[1], "default": k in _РОЛИ_ПО_УМОЛЧАНИЮ} for k, v in РОЛИ_АГЕНТОВ.items()]
