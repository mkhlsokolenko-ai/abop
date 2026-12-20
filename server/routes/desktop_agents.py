"""Фасад каталога агентов, отдела и прогонов для веб-версии десктопа — ручки с перекладкой контракта.

Тонкий клиент ходит теми же `/api/modules/<модуль>/<ручка>`, что и приложение, а сайдкар
между UI и платформой менял конверт: вынимал список из `{ключ: [...]}`, резал контекст до
20 000 знаков, агента из тела нёс сегментом пути. Здесь те же перекладки поверх живых `/api/*`;
таблица чистых форвардов, внутренний ход и конверт отказа — в desktop_compat (ядро).
"""
from __future__ import annotations

import json
import secrets
import time
import urllib.parse

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response

from ..deps import user
from .desktop_compat import (_внутрь, _json, _json_ответ, _отказ, _параметр_в_пути,
                             _решение_hitl, _список, _тело_как_json)

router = APIRouter()

@router.get("/api/modules/agents/skills")
async def навыки_каталога_веб(запрос: Request) -> Response:
    """Каталог навыков целиком (mode/egress/cite/output) — списком, как сайдкар."""
    try:
        return _json_ответ(await _список(запрос, "/api/skills", "skills"))
    except HTTPException as e:
        return _отказ(e.status_code, {"detail": e.detail})
@router.get("/api/modules/agents/catalog")
async def каталог_агентов_веб(запрос: Request) -> Response:
    """Каталог агентов списком (сайдкар вынимает `agents` из конверта); `?archived=1` — архив (Лимб)."""
    код, данные = await _json("GET", "/api/agents", запрос)
    if код >= 400:
        return _отказ(код, данные)
    return _json_ответ((данные.get("agents") or []) if isinstance(данные, dict) else (данные or []))
@router.get("/api/modules/agents/families")
async def семьи_веб(запрос: Request) -> list:
    """Палитра конструктора «семья → роль → навык» (ABAC) — списком."""
    return await _список(запрос, "/api/families", "families", параметры={})
@router.get("/api/modules/agents/families/ika")
async def ика_семьи_веб(запрос: Request) -> Response:
    """ИКА отдела: `?family=` сайдкара едет сегментом пути платформы, `дней` (по умолчанию 30) — как есть."""
    return await _параметр_в_пути(запрос, "/api/families/{}/ika",
                                  остальные={"дней": str(запрос.query_params.get("дней") or "30")})
@router.get("/api/modules/agents/ncr")
async def нкр_отдела_веб(запрос: Request) -> Response:
    """Открытые NCR отдела: полоса здоровья показывает их число, клик — список карточек."""
    return await _параметр_в_пути(запрос, "/api/audit/{}/ncr", остальные={})
@router.get("/api/modules/agents/memorandum")
async def меморандум_отдела_веб(запрос: Request) -> Response:
    """Меморандум секретаря отдела: вердикты наблюдателей одним документом (чип на пульте)."""
    return await _параметр_в_пути(запрос, "/api/departments/{}/memorandum", остальные={})
@router.get("/api/modules/agents/schedules")
async def расписания_веб(запрос: Request) -> list:
    """Мои расписания (агент/cron/вкл/доставка/последний прогон) — списком."""
    return await _список(запрос, "/api/triggers/mine", "schedules", параметры={})
@router.get("/api/modules/agents/recipes")
async def рецепты_веб(запрос: Request) -> list:
    return await _список(запрос, "/api/data/recipes", "recipes", параметры={})
@router.get("/api/modules/agents/runs")
async def прогоны_агента_веб(запрос: Request) -> list:
    """Прогоны (`?agent_id=`) — списком, как у сайдкара (`abop_client.runs`)."""
    return await _список(запрос, "/api/runs", "runs")
@router.get("/api/modules/agents/hitl")
async def хитл_очередь_веб(запрос: Request) -> list:
    """Очередь решений списком (сайдкар режет конверт до `queue`)."""
    return await _список(запрос, "/api/hitl/queue", "queue")
@router.get("/api/modules/agents/approvals")
async def заявки_веб(запрос: Request) -> dict:
    """Открытые заявки со сроком — ⏳-бейдж чата; сервер без ручки = пустой список, не ошибка."""
    try:
        return {"заявки": await _список(запрос, "/api/approvals", "заявки", параметры={})}
    except HTTPException:
        return {"заявки": []}
@router.get("/api/modules/agents/llm-fallback")
async def каскад_модели_веб(запрос: Request) -> dict:
    """Чип шапки: активная модель (админская ручка — не админ видит пусто) и счётчик откатов в облако."""
    код, данные = await _json("GET", "/api/admin/llm", запрос, параметры={})
    модель = (данные.get("llm") or {}) if код < 400 and isinstance(данные, dict) else {}
    всего = 0
    метрика = await _внутрь("GET", "/metrics", запрос, параметры={})
    for линия in метрика.body.decode("utf-8", "replace").splitlines():
        if линия.startswith("abop_llm_fallback_total"):
            try:
                всего = int(float(линия.rsplit(" ", 1)[-1]))
            except ValueError:
                pass
            break
    return {"model": модель.get("model") or "", "base_url": модель.get("base_url") or "", "total": всего}
@router.post("/api/modules/agents/trigger")
async def триггер_веб(тело: dict, запрос: Request) -> Response:
    """«Сделать регулярной»: агент — из тела (у сайдкара ручка одна на всех агентов), платформе он
    нужен сегментом пути. Ответ — конверт сайдкара `{ok, result}`."""
    агент = str((тело or {}).get("agent_id") or "").strip()
    if not агент:
        raise HTTPException(422, "нужен agent_id")
    тело_платформы = {к: v for к, v in (тело or {}).items() if к != "agent_id"}
    код, данные = await _json("POST", f"/api/agents/{urllib.parse.quote(агент)}/triggers", запрос,
                              тело=_тело_как_json(тело_платформы), параметры={})
    return _json_ответ({"ok": True, "result": данные}) if код < 400 else _отказ(код, данные)
@router.post("/api/modules/agents/pipelines/{pid}/run")
async def цепочку_в_очередь_веб(pid: str, тело: dict, запрос: Request) -> Response:
    """Цепочку в очередь (`?async=1` у сайдкара): UI поллит /jobs/{job_id}; ответ платформы как есть."""
    код, данные = await _json("POST", f"/api/pipelines/{urllib.parse.quote(pid)}/run", запрос,
                              тело=_тело_как_json({"context": (тело or {}).get("context") or "",
                                                   "async": True}),
                              параметры={"async": "1"})
    return _json_ответ(данные) if код < 400 else _отказ(код, данные)
@router.post("/api/modules/agents/hitl/{item_id}/approve")
async def подтвердить_hitl_веб(item_id: str, тело: dict, запрос: Request) -> Response:
    """Подтвердить/отклонить HITL-заявку → реальная доставка. Право решать считает платформа."""
    return await _решение_hitl(запрос, item_id, тело)
@router.post("/api/modules/agents/run")
async def прогон_агента_веб(тело: dict, запрос: Request) -> Response:
    """Запуск агента: платформе — агент (или сценарий через demo/prepare), контекст ≤ 20 000 знаков
    и флаг мимо кэша, как режет сайдкар; ответ — `{ok, run}`."""
    тело = тело or {}
    агент = str(тело.get("agent_id") or "")
    if not агент and тело.get("scenario"):
        _, подготовка = await _json("POST", "/api/demo/prepare", запрос,
                                    тело=_тело_как_json({"scenario": тело["scenario"]}), параметры={})
        агент = str((подготовка or {}).get("agent_id") or "") if isinstance(подготовка, dict) else ""
    тело_платформы: dict = {"agent_id": агент}
    if тело.get("context"):
        тело_платформы["context"] = str(тело["context"])[:20000]
    if тело.get("no_cache"):
        тело_платформы["no_cache"] = True
    код, данные = await _json("POST", "/api/runs", запрос, тело=_тело_как_json(тело_платформы), параметры={})
    return _json_ответ({"ok": True, "run": данные}) if код < 400 else _отказ(код, данные)
@router.post("/api/modules/agents/departments/{fid}/tasks")
async def задачу_отделу_веб(fid: str, тело: dict, запрос: Request) -> Response:
    """Отдать задачу отделу: супервайзер разложит на подзадачи; `предмет` пуст, если UI не прислал."""
    тело_платформы = dict(тело or {})
    тело_платформы.setdefault("предмет", {})
    код, данные = await _json("POST", f"/api/departments/{urllib.parse.quote(fid)}/tasks", запрос,
                              тело=_тело_как_json(тело_платформы), параметры={})
    return _json_ответ(данные) if код < 400 else _отказ(код, данные)
@router.post("/api/modules/agents/departments/{fid}/run-text")
async def текст_задачей_отделу_веб(fid: str, тело: dict, запрос: Request) -> Response:
    """«Запустить» с пульта: агент отдела (задан → он; иначе первый запущенный старшей версии)
    получает текст задачей; прогон встаёт в очередь (202 job), результат — в «Прогонах»."""
    текст = str((тело or {}).get("текст") or "")
    агент = str((тело or {}).get("agent_id") or "")
    if not агент:
        кандидаты = [а for а in await _список(запрос, "/api/agents", "agents", параметры={})
                     if а.get("family") == fid and str(а.get("status") or "") == "deployed"]
        if not кандидаты:
            return _json_ответ({"error": "в отделе нет запущенных агентов — соберите и запустите агента "
                                         "в разделе «Пульт отдела»", "status": 422}, 422)
        кандидат = max(кандидаты, key=lambda а: а.get("version") or 0)
        агент = str(кандидат.get("id") or "")
    код, данные = await _json("POST", "/api/runs", запрос,
                              тело=_тело_как_json({"agent_id": агент, "async": True,
                                                   "context": текст[:20000]}), параметры={"async": "1"})
    return _json_ответ(данные) if код < 400 else _отказ(код, данные)
def _отказ_платформы(ответ: Response) -> Response:
    """Ответ внутреннего хода с ошибкой — отказом в конверте сайдкара тем же статусом."""
    try:
        данные = json.loads(ответ.body)
    except ValueError:
        данные = None
    return _отказ(ответ.status_code, данные)


# Готовые PDF под одноразовой ссылкой. `api()` UI разбирает JSON — байты из POST-ответа ему не
# достать; сайдкар клал файл в «Загрузки» и отдавал путь. Здесь PDF собирается сразу, тем же
# Authorization, и ложится под случайный токен: ссылка живёт 10 минут, срабатывает один раз и
# только для того, кто её получил. Память процесса — как карта ждущих заданий чата.
_ССЫЛКИ_НА_PDF: dict[str, tuple[float, bytes, str, str]] = {}      # токен → (момент, байты, имя, владелец)
_PDF_ССЫЛКА_ЖИВЁТ = 600.0
_PDF_ССЫЛОК_МАКС = 256


def _владелец(u: dict) -> str:
    return str((u or {}).get("sub") or (u or {}).get("name") or "")


def _ссылка_на_pdf(байты: bytes, имя: str, владелец: str) -> str:
    сейчас = time.time()
    for токен, запись in list(_ССЫЛКИ_НА_PDF.items()):
        if сейчас - запись[0] > _PDF_ССЫЛКА_ЖИВЁТ:
            _ССЫЛКИ_НА_PDF.pop(токен, None)
    if len(_ССЫЛКИ_НА_PDF) >= _PDF_ССЫЛОК_МАКС:
        _ССЫЛКИ_НА_PDF.clear()
    токен = secrets.token_urlsafe(32)
    _ССЫЛКИ_НА_PDF[токен] = (сейчас, байты, имя, владелец)
    return "/api/modules/report-file/" + токен


@router.post("/api/modules/agents/report/{run_id}")
@router.post("/api/modules/runs/report/{run_id}")
async def отчёт_pdf_веб(run_id: str, тело: dict, запрос: Request, u: dict = Depends(user)) -> Response:
    """PDF-отчёт прогона по шаблону (`{template}` в теле) — собран и ждёт под одноразовой ссылкой
    (`{ok, url, имя, bytes}`); ручка UI — POST, платформы — GET с `format=pdf`. Прежде байты летели
    прямо в ответ POST, а `api()` UI разбирает JSON и получал `null` — «Не вышло» на каждом отчёте."""
    шаблон = str((тело or {}).get("template") or запрос.query_params.get("template") or "")
    параметры: dict = {"format": "pdf"}
    if шаблон:
        параметры["template"] = шаблон
    ответ = await _внутрь("GET", f"/api/runs/{urllib.parse.quote(run_id)}/report", запрос, параметры=параметры)
    if not (200 <= ответ.status_code < 300):
        return _отказ_платформы(ответ)
    имя = f"abop_{run_id}.pdf"
    return _json_ответ({"ok": True, "url": _ссылка_на_pdf(ответ.body, имя, _владелец(u)),
                        "имя": имя, "bytes": len(ответ.body)})


@router.get("/api/modules/report-file/{token}")
async def файл_отчёта_веб(token: str, u: dict = Depends(user)) -> Response:
    """Отчёт по одноразовой ссылке — тем же входом, что её получил (UI зовёт с Bearer, как всегда):
    токен без него не работает, ссылка сгорает после первого скачивания или через 10 минут."""
    запись = _ССЫЛКИ_НА_PDF.pop(token, None)
    if not запись or time.time() - запись[0] > _PDF_ССЫЛКА_ЖИВЁТ or запись[3] != _владелец(u):
        raise HTTPException(404, "ссылка на отчёт устарела — соберите отчёт заново")
    return Response(запись[1], media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{запись[2]}"'})


@router.get("/api/modules/runs/report-html/{run_id}")
async def отчёт_html_веб(run_id: str, запрос: Request) -> Response:
    """Тот же отчёт HTML-ом — показать без сборки PDF; конверт сайдкара `{html}` (он без `ok`)."""
    параметры = {к: v for к, v in запрос.query_params.items()}
    параметры["format"] = "html"
    ответ = await _внутрь("GET", f"/api/runs/{urllib.parse.quote(run_id)}/report", запрос, параметры=параметры)
    if not (200 <= ответ.status_code < 300):
        return _отказ_платформы(ответ)
    return _json_ответ({"html": ответ.body.decode("utf-8", "replace")})


@router.post("/api/modules/agents/author")
async def собрать_агента_веб(тело: dict, запрос: Request) -> Response:
    """Собрать агента-цепочку из навыков (семья → навыки → имя) — конверт сайдкара `{ok, agent}`;
    право собирать и свой отдел проверяет платформа. Отказ — её словом и статусом."""
    тело_платформы = {к: v for к, v in (тело or {}).items()
                      if к in ("family", "skills", "name", "member", "output", "graph") and v}
    код, данные = await _json("POST", "/api/agents/author", запрос, тело=_тело_как_json(тело_платформы), параметры={})
    if код >= 400:
        return _отказ(код, данные)
    return _json_ответ({"ok": True, "agent": данные if isinstance(данные, dict) else {}})

@router.get("/api/modules/runs/templates")
async def шаблоны_отчётов_веб(запрос: Request) -> list:
    return await _список(запрос, "/api/report-templates", "templates", параметры={})
@router.get("/api/modules/runs/summary/{run_id}")
async def сводка_прогона_веб(run_id: str, запрос: Request) -> Response:
    """Числа и происхождение прогона одной плиткой (`итог` карточки). Плитку «вы у экрана» добавляло
    только приложение (мерило на этом компьютере) — в вебе её нет, и происхождение не врёт."""
    код, данные = await _json("GET", f"/api/runs/{urllib.parse.quote(run_id)}", запрос, параметры={})
    if код >= 400:
        return _отказ(код, данные)
    итог = dict((данные or {}).get("итог") or {}) if isinstance(данные, dict) else {}
    return _json_ответ(итог)
@router.get("/api/modules/runs/live")
async def живая_работа_веб(запрос: Request) -> dict:
    """Что сейчас идёт у ЭТОГО человека — строка живой работы: мои задания очереди в статусах
    «в очереди / идёт / ждёт решения». В приложении это местная таблица догона — в вебе её роль
    выполняет очередь платформы (`/api/runs/jobs` отдаёт только свои, admin/support — все)."""
    код, данные = await _json("GET", "/api/runs/jobs", запрос, параметры={"limit": "30"})
    строки = []
    for j in ((данные or {}).get("jobs") or []) if код < 400 and isinstance(данные, dict) else []:
        статус = str(j.get("status") or "")
        if статус not in ("queued", "running", "awaiting_hitl"):
            continue
        прог = j.get("progress") or {}
        шаг = f"шаг {int(прог.get('step') or 0) + 1} из {прог['steps_total']}" if прог.get("steps_total") else ""
        строки.append({"job_id": j.get("job_id"), "agent_id": j.get("agent_id") or "", "status": статус,
                       "что": {"queued": "в очереди", "running": "идёт",
                               "awaiting_hitl": "ждёт решения"}.get(статус, статус),
                       "шаг": шаг, "run_id": j.get("run_id") or "",
                       "начато": j.get("started_at") or j.get("created_at") or "",
                       "место": int(j.get("position") or 0), "объяснение": ""})
    return {"живое": строки[:5]}
