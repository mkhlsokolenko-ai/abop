"""Тонкий клиент ABOP Web API — сайдкар проксирует запросы к ABOP /api/* под JWT пользователя.

ABOP — единственный источник истины по агентам/прогонам/HITL/данным; сайдкар лишь пробрасывает
Bearer-токен пользователя (auth.token()) и адаптирует ответы под локальный API. RBAC/ABAC решает
ABOP на сервере. См. docs/ADR_DESKTOP_ABOP_SMYCHKA.md (Фаза 1 — тонкий прокси).
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request

from . import auth, config


# ── Организационный вход: логин/пароль через платформу (realm abop), не через браузер ───────────
# Keycloak организации не публичный, браузерный PKCE остался на курсовом realm — второй веткой.

def org_login(username: str, password: str) -> dict:
    """Обмен логина и пароля на токены (POST /api/auth/login). Пароль дальше этой функции не идёт."""
    return _req("POST", "/api/auth/login", {"username": username, "password": password}, timeout=30,
                с_авторизацией=False)


def org_refresh(refresh_token: str) -> dict:
    """Продление сессии по refresh-токену (POST /api/auth/refresh)."""
    # Без Bearer: этот вызов идёт ИЗ refresh() под замком обновления. `_заголовки` → auth.token()
    # на истёкшем токене звал бы refresh() повторно и вешал поток на нерекурсивном замке — дедлок
    # всего сайдкара после истечения access-токена (19.12, жалоба «десктоп не загружается»).
    return _req("POST", "/api/auth/refresh", {"refresh_token": refresh_token}, timeout=30,
                с_авторизацией=False)


def org_logout(refresh_token: str) -> dict:
    """Отзыв refresh-токена на сервере (POST /api/auth/logout) — выход, а не «забыл локально»."""
    return _req("POST", "/api/auth/logout", {"refresh_token": refresh_token}, timeout=30,
                с_авторизацией=False)


# ── Вендорский переход на данные клиента ───────────────────────────────────────────────────────
# Поддержка вендора (admin/support) вправе посмотреть установку клиента. Решает это СЕРВЕР: он
# пустит переход только вендору и запишет его в журнал. Здесь лежит только просьба — и живёт она в
# памяти процесса, не на диске: «смотрю у клиента» не должно переживать перезапуск молча.
_ПРОСИМ_АРЕНДАТОРА: str = ""


def просим_арендатора() -> str:
    """Какой арендатор запрошен в этом сеансе. Пусто — работаем в своём."""
    return _ПРОСИМ_АРЕНДАТОРА


def смотреть_у(арендатор: str | None) -> str:
    """Запросить чужого арендатора (или вернуться к своему, передав пусто).

    Что ДЕЙСТВУЕТ, здесь не решается и не возвращается: ответ даёт сервер в `/api/me`. Иначе
    десктоп показывал бы просьбу как факт — а сервер вправе переход не пустить.
    """
    global _ПРОСИМ_АРЕНДАТОРА
    _ПРОСИМ_АРЕНДАТОРА = str(арендатор or "").strip().lower()
    return _ПРОСИМ_АРЕНДАТОРА


def _заголовки(с_авторизацией: bool = True) -> dict:
    """Общие заголовки всех вызовов: тип, Bearer пользователя и просьба о переходе.
    `с_авторизацией=False` — для ручек входа/продления/выхода: токен там не только не нужен,
    звать auth.token() из продления смерти подобно (см. org_refresh)."""
    h = {"Content-Type": "application/json"}
    tok = auth.token() if с_авторизацией else None
    if tok:
        h["Authorization"] = "Bearer " + tok
    if _ПРОСИМ_АРЕНДАТОРА:
        h["X-ABOP-Tenant"] = _ПРОСИМ_АРЕНДАТОРА
    return h


class AbopError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(f"ABOP {status}: {detail}")
        self.status = status
        self.detail = detail


def _req(method: str, path: str, body: dict | None = None, timeout: int = 120,
         с_авторизацией: bool = True) -> dict | list:
    """Вызов ABOP /api/* с JWT пользователя. Пробрасывает статус/ошибку наверх (не глушим молча).

    Адрес экранируем ЗДЕСЬ, один раз на все вызовы. Идентификаторы у нас кириллические — агент
    «Анализ идеи» получает id `authored-…-анализ-идеи.v1`, а прогон наследует его, — и urllib на
    такой путь падает `UnicodeEncodeError: 'ascii' codec can't encode characters`. До 06.10 каждый
    вызов экранировал путь сам, и там, где об этом забывали (вынос прогона на доску), кнопка
    отвечала «ABOP недоступен — проверьте сеть», хотя сеть была ни при чём. `safe` сохраняет уже
    экранированные куски (`%D0%90`) и разделители запроса, поэтому двойного экранирования нет.
    """
    url = config.ABOP.rstrip("/") + urllib.parse.quote(path, safe="/%?&=+:,@!$'()*;~")
    headers = _заголовки(с_авторизацией)
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with config.открыть(req, timeout) as r:
            raw = r.read().decode("utf-8", "replace")
        return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")
        try:
            detail = json.loads(detail).get("detail", detail)
        except Exception:  # noqa: BLE001
            pass
        raise AbopError(e.code, str(detail)[:400]) from None
    except Exception as e:  # noqa: BLE001 — сеть/таймаут → понятная ошибка наверх
        raise AbopError(0, f"{type(e).__name__}: {e}") from None


def chat_stream(prompt: str, system: str = "", profile: str = "standard", deep: bool = False,
                skills: list | None = None, tools: list | None = None,
                auto_question: str = ""):
    """Проксирует SSE-стрим ABOP /api/chat/stream: генератор yield-ит события как есть (`data: {...}`).
    Настоящий стрим токенов (не псевдо-нарезка). Bearer из auth.token(). Длину ответа решает сервер
    (ABOP_CHAT_MAX_TOKENS): прежде здесь запрашивали 1500 токенов, и длинный ответ обрывался.
    deep: «усиленный» режим из композера — сервер поднимает лимит ответа и рассуждения втрое.
    skills/tools — чипы композера: тела навыков и цикл инструментов ведёт платформа
    (server/chat_tools.py), сайдкар только отдаёт выбор человека и события назад."""
    url = config.ABOP.rstrip("/") + "/api/chat/stream"
    headers = _заголовки()
    payload = {"prompt": prompt, "profile": profile, "deep": bool(deep)}
    if system:
        payload["system"] = system
    if skills:
        payload["skills"] = list(skills)
    if tools:
        payload["tools"] = [str(t) for t in tools]
    elif auto_question:
        payload.update(auto_tools=True, auto_question=auto_question)
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
    try:
        r = config.открыть(req, 300)
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")
        raise AbopError(e.code, str(detail)[:400]) from None
    except Exception as e:  # noqa: BLE001
        raise AbopError(0, f"{type(e).__name__}: {e}") from None
    for raw in r:
        line = raw.decode("utf-8", "replace").strip()
        if line.startswith("data:"):
            chunk = line[5:].strip()
            try:
                yield json.loads(chunk)
            except Exception:  # noqa: BLE001
                continue


# ── операции, которые нужны desktop-модулю agents ──
def chat(prompt: str, system: str = "", context: str = "", profile: str = "standard",
         max_tokens: int = 1200) -> dict:
    """Свободный LLM-ответ ABOP (тот же self-host каскад, что и у агентов) под JWT пользователя.
    Единый рантайм-канал для desktop-чата/цепочек графа/распознавания вместо курсового шлюза."""
    body = {"prompt": prompt, "profile": profile, "max_tokens": max_tokens}
    if system:
        body["system"] = system
    if context:
        body["context"] = context
    return _req("POST", "/api/chat", body, timeout=120)


def me() -> dict:
    return _req("GET", "/api/me", timeout=20)


# ── внешние каналы (бот в мессенджере) ──
def channel_code(channel: str = "telegram") -> dict:
    """Одноразовый код на привязку канала. Токен канала выдаёт ABOP боту, а не десктопу: десктоп
    только показывает код человеку, чтобы тот отправил его в переписку."""
    return _req("POST", "/api/channels/" + urllib.request.quote(channel) + "/code", {}, timeout=20)


def channels() -> dict:
    return _req("GET", "/api/channels", timeout=20)


def channel_revoke(binding: str) -> dict:
    return _req("DELETE", "/api/channels/" + urllib.request.quote(binding), timeout=20)


def agents(contract: str = "", archived: bool = False) -> list:
    части = []
    if contract:
        части.append("contract=" + urllib.request.quote(contract))
    if archived:
        части.append("archived=1")
    q = ("?" + "&".join(части)) if части else ""
    r = _req("GET", "/api/agents" + q, timeout=30)
    return (r or {}).get("agents", []) if isinstance(r, dict) else (r or [])


# ── Тулы отдела (ADR-101, срез 2) ────────────────────────────────────────────────────────────
# Каталог и запуск — данные реестра `тул`, исполнение в песочнице сервера. Сайдкар только
# передаёт ввод: гейт отдела (чужой тул не существует) и лимиты решает ABOP по JWT.

def tools(чат: bool = False, навыки: list[str] | None = None) -> list:
    """Каталог тулов, видимых отделу пользователя: общие + своего отдела.
    `чат` — подмножество для чипов чата (чтение и расчёты; ядро — по навыкам нити)."""
    q = "?чат=1" + ("&навыки=" + urllib.parse.quote(",".join(навыки)) if навыки else "") if чат else ""
    r = _req("GET", "/api/tools" + q, timeout=30)
    return (r or {}).get("tools", []) if isinstance(r, dict) else []


def tool_run(tool_id: str, вход: dict, файлы: dict | None = None, timeout: int = 300,
             external_confirmed: bool = False) -> dict:
    """Запустить тул: вход — параметры JSON, файлы — {имя: base64}.

    Ответ — наблюдение без байтов + карточки артефактов; сами файлы — artifact_file,
    отдельно: артефакт бывает мегабайтным, и в JSON наблюдения ему не место.
    external_confirmed (тир 2): согласие человека на передачу полей внешнему API — сервер
    без него внешний вызов не делает; ставится только после явного «Передать» в клиенте.
    """
    тело = {"вход": вход or {}}
    if файлы:
        тело["файлы"] = файлы
    if external_confirmed:
        тело["external_confirmed"] = True
    return _req("POST", "/api/tools/" + urllib.request.quote(tool_id) + "/run", тело, timeout=timeout)


def artifact_file(арт_id: str) -> dict:
    """Байты артефакта: {имя, mime, байты}. Имя — из Content-Disposition сервера."""
    url = config.ABOP.rstrip("/") + urllib.parse.quote("/api/artifacts/" + арт_id, safe="/")
    req = urllib.request.Request(url, headers=_заголовки())
    try:
        with config.открыть(req, timeout=120) as r:
            disp = r.headers.get("Content-Disposition") or ""
            имя = арт_id
            if "filename*=UTF-8''" in disp:
                имя = urllib.parse.unquote(disp.split("filename*=UTF-8''")[-1].strip('"; '))
            return {"имя": имя, "mime": r.headers.get("Content-Type") or "", "байты": r.read()}
    except urllib.error.HTTPError as e:
        raise AbopError(e.code, e.read().decode("utf-8", "replace")[:200]) from None
    except Exception as e:  # noqa: BLE001 — сеть/таймаут → понятная ошибка наверх
        raise AbopError(0, f"{type(e).__name__}: {e}") from None


# ── Реестр обслуживаемых клиентов ────────────────────────────────────────────────────────────
# У аутсорсера в одной установке сотни обслуживаемых компаний, и подключение каждой должно быть
# записью в реестре, а не работой с сервером. Считает и решает платформа: десктоп показывает и
# передаёт ввод. Пароль служебного пользователя OData здесь только ПРОЕЗЖАЕТ — сайдкар его не
# хранит и не логирует, а платформа кладёт в файл-секрет своей установки и наружу не отдаёт.

def clients(все: bool = False) -> dict:
    """Реестр клиентов и варианты схем учёта. Схемы приходят с сервера: они объявлены наборами
    правил, и список в клиенте разошёлся бы с тем, что реально применяется."""
    return _req("GET", "/api/clients" + ("?все=1" if все else ""), timeout=30)


def client_probe(адрес: str, пароль: str, логин: str = "") -> dict:
    """Проверка доступа к базе 1С ДО сохранения карточки: только чтение.

    Возвращает организации самой базы — из них человек ВЫБИРАЕТ. Набранное руками имя разойдётся
    с данными на один символ, и расчёт даст ноль документов молча.
    """
    тело = {"адрес": адрес, "пароль": пароль}
    if логин:
        тело["логин"] = логин
    return _req("POST", "/api/clients/probe", тело, timeout=120)


def client_save(карточка: dict) -> dict:
    """Завести клиента или поправить карточку. Платформа проверяет связь всегда и отказывается
    сохранять непроверенное — поэтому таймаут здесь больше обычного."""
    return _req("POST", "/api/clients", карточка, timeout=180)


def client_refresh(ид: str, начисто: bool = False) -> dict:
    """Перечитать данные ОДНОГО клиента его же рецептами (ADR-069). На живой базе это минута."""
    return _req("POST", "/api/clients/" + urllib.request.quote(ид) + "/refresh",
                {"reset": True} if начисто else {}, timeout=600)


def client_state(ид: str, состояние: str) -> dict:
    """Включить или выключить клиента. Удаления нет: прогоны и находки — его история."""
    return _req("POST", "/api/clients/" + urllib.request.quote(ид) + "/state",
                {"состояние": состояние}, timeout=60)


def agent(agent_id: str) -> dict:
    return _req("GET", "/api/agents/" + urllib.request.quote(agent_id), timeout=30)


def agent_passport(agent_id: str) -> dict:
    """Паспорт агента: навыки из его графа, зависимости по данным, привязки и оценка.

    Считает сервер — десктоп только показывает. Второй расчёт на клиенте разошёлся бы с первым,
    и человек не знал бы, какому верить (ADR_DESKTOP_ABOP_SMYCHKA, Фаза 1).
    """
    return _req("GET", "/api/agents/" + urllib.request.quote(agent_id) + "/passport", timeout=30)


def skills() -> list:
    r = _req("GET", "/api/skills", timeout=30)
    return (r or {}).get("skills", []) if isinstance(r, dict) else (r or [])


def families() -> list:
    """Ростер Семья→Роль→Навык — палитра для конструктора цепочки агентов."""
    r = _req("GET", "/api/families", timeout=30)
    return (r or {}).get("families", []) if isinstance(r, dict) else (r or [])


def family_ika(fid: str, дней: int = 30) -> dict:
    """ИКА отдела (шаг 2 «Отделов агентов»): индекс качества агентов из машинных фактов."""
    return _req("GET", "/api/families/" + urllib.request.quote(str(fid)) + f"/ika?дней={int(дней)}",
                timeout=30) or {}


def assignment_audit() -> dict:
    """Аудит назначения (ADR-079): какие агенты не делают того, чем назван. Только расхождения."""
    return _req("GET", "/api/agents/assignment-audit", timeout=30) or {}


def ncr_open(fid: str) -> dict:
    """Открытые NCR отдела (аудитор качества, шаг 7): несоответствия с цитатой-источником."""
    return _req("GET", "/api/audit/" + urllib.request.quote(str(fid)) + "/ncr", timeout=30) or {}


def department_autonomy(fid: str) -> dict:
    """Уровень автономии отдела (ADR-085): подпись под ИКА на пульте («суженная автономия»)."""
    return _req("GET", "/api/departments/" + urllib.request.quote(str(fid)) + "/autonomy",
                timeout=30) or {}


def memorandum(fid: str) -> dict:
    """Меморандум секретаря: вердикты наблюдателей отдела — за/против/конфликт → решать вам."""
    return _req("GET", "/api/departments/" + urllib.request.quote(str(fid)) + "/memorandum",
                timeout=30) or {}


def ncr_close(ncr_id: str, причина: str = "") -> dict:
    """Закрыть NCR: решение человека и его причина попадают в журнал аудита."""
    return _req("POST", "/api/audit/ncr/" + urllib.request.quote(str(ncr_id)) + "/close",
                body={"причина": причина}, timeout=30) or {}


def dept_task_create(fid: str, текст: str, предмет: dict | None = None) -> dict:
    """Отдать задачу отделу: супервайзер декомпозирует и поставит подзадачи в очередь."""
    return _req("POST", "/api/departments/" + urllib.request.quote(str(fid)) + "/tasks",
                body={"текст": текст, "предмет": предмет or {}}, timeout=120) or {}


def dept_tasks(fid: str) -> dict:
    """Задачи отдела: последняя сверху, с числом подзадач по статусам."""
    return _req("GET", "/api/departments/" + urllib.request.quote(str(fid)) + "/tasks",
                timeout=30) or {}


def dept_task(fid: str, tid: str) -> dict:
    """Карточка задачи с подзадачами; чтение лениво проверяет DoD по прогонам."""
    return _req("GET", "/api/departments/" + urllib.request.quote(str(fid)) + "/tasks/"
                + urllib.request.quote(str(tid)), timeout=60) or {}


def dept_subtask_retry(fid: str, tid: str, sid: str) -> dict:
    """Возврат/эскалацию подзадачи — заново в очередь, если попытки остались."""
    return _req("POST", "/api/departments/" + urllib.request.quote(str(fid)) + "/tasks/"
                + urllib.request.quote(str(tid)) + "/subtasks/" + urllib.request.quote(str(sid))
                + "/retry", body={}, timeout=60) or {}


def post_document(client_id: str, finding_id: str, uuid: str) -> dict:
    """Провести документ в 1С клиента — HITL: решение человека уже в находке, транспорт пробрасывает."""
    return _req("POST", "/api/1c/" + urllib.request.quote(str(client_id)) + "/post-document",
                body={"finding_id": finding_id, "uuid": uuid}, timeout=180) or {}


def findings_verify(finding_id: str) -> dict:
    """Точечная проверка исправления: вычитка клиента → сверка → воспроизводимость находки."""
    return _req("POST", "/api/registry/findings/" + urllib.request.quote(str(finding_id))
                + "/verify", body={}, timeout=240) or {}


def recipes() -> list:
    """Рецепты Data Plane (источник→entity) — какие данные доступны агенту."""
    r = _req("GET", "/api/data/recipes", timeout=30)
    return (r or {}).get("recipes", []) if isinstance(r, dict) else (r or [])


def connectors() -> list:
    """Коннекторы Data Plane ABOP (источники + резолв эндпоинта из реестра систем, флаг allowed по ABAC)."""
    r = _req("GET", "/api/data/connectors", timeout=30)
    return (r or {}).get("connectors", []) if isinstance(r, dict) else (r or [])


def author(family: str, skills: list, name: str = "", member: str = "", output: str = "") -> dict:
    """Создать агента-цепочку БЕЗ контракта из выбранных навыков (простые менеджерские агенты).
    Конверт/автономия — консервативно из навыков. manager+. output — тумблер режима вывода."""
    body = {"family": family, "skills": skills}
    if name:
        body["name"] = name
    if member:
        body["member"] = member
    if output:
        body["output"] = output
    return _req("POST", "/api/agents/author", body, timeout=60)


def prepare(scenario: str) -> dict:
    return _req("POST", "/api/demo/prepare", {"scenario": scenario}, timeout=60)


def _scope(scope: dict | None) -> dict:
    """Предмет работы для тела запроса: плоский {имя_слота: id записи}.

    Отдельной функцией, потому что это ГРАНИЦА РАСЧЁТА, а не подсказка. Прежде выбранная в
    десктопе запись уезжала прозой в `context` — её читала только языковая модель, а код по ней
    не фильтровал: человек выбирал клиента, видел карточку «понял так», и прогон шёл по всем
    данным установки. Пустые значения выбрасываем: пустой слот должен выглядеть как
    отсутствующий, иначе платформа примет его за названный предмет.
    """
    return {str(k): str(v) for k, v in (scope or {}).items() if str(v or "").strip()}


def upload_attachment(name: str, raw: bytes) -> dict:
    """Оригинал локального вложения — на платформу, чтобы прогон мог загрузить его рецептом.
    Возвращает `{ok, id, ...}`; старый сервер без ручки даст AbopError — вызывающий код отступит."""
    import base64 as _b64
    return _req("POST", "/api/attachments", {
        "name": name, "data_b64": _b64.b64encode(raw).decode("ascii")}, timeout=60)


def _attachments_body(body: dict, attachments: list[int] | None) -> None:
    ids = []
    for x in (attachments or []):
        try:
            ids.append(int(x))
        except (TypeError, ValueError):
            continue
    if ids:
        body["attachments"] = ids


def run(agent_id: str = "", scenario: str = "", context: str = "", no_cache: bool = False,
        deliver: str = "", scope: dict | None = None, attachments: list[int] | None = None) -> dict:
    """Запуск прогона. Если задан scenario — сначала demo/prepare (идемпотентно). context (выделенный
    текст/файл из host-системы) прокидывается в тело как подсказка. deliver (дерево решений чата):
    '' — все каналы; 'chat' — только в чат; имя канала — только он. scope — предмет работы
    структурой ({слот: id}): по нему платформа делит данные, и прозе это не доверяется."""
    aid = agent_id
    if not aid and scenario:
        prep = prepare(scenario)
        aid = prep.get("agent_id", "")
    body: dict = {"agent_id": aid}
    if context:
        body["context"] = context[:20000]
    if no_cache:
        body["no_cache"] = True
    if deliver:
        body["deliver"] = deliver
    пр = _scope(scope)
    if пр:
        body["scope"] = пр
    _attachments_body(body, attachments)
    return _req("POST", "/api/runs", body, timeout=300)


def run_async(agent_id: str, context: str = "", no_cache: bool = False, deliver: str = "",
              scope: dict | None = None, attachments: list[int] | None = None,
              column_choices: dict | None = None) -> dict:
    """Поставить прогон в очередь ABOP (202): {job_id, status, position}. Старый ABOP без очереди
    отвечает 201 с готовым результатом — возвращаем его как {done:true, run:{…}}.
    scope — предмет работы структурой, см. `_scope`."""
    body: dict = {"agent_id": agent_id, "async": True}
    if context:
        body["context"] = context[:20000]
    if no_cache:
        body["no_cache"] = True
    if deliver:
        body["deliver"] = deliver
    пр = _scope(scope)
    if пр:
        body["scope"] = пр
    _attachments_body(body, attachments)
    if column_choices is not None:
        body.update(column_quiz=True, column_choices=column_choices)
    r = _req("POST", "/api/runs?async=1", body, timeout=60)
    if isinstance(r, dict) and r.get("run_id") and not r.get("job_id"):
        return {"done": True, "run": r}
    return r


def run_job(job_id: str) -> dict:
    """Статус задания очереди (queued/running/done/failed/cancelled); при done — полный run."""
    return _req("GET", "/api/runs/jobs/" + urllib.request.quote(job_id), timeout=30)


def cancel_job(job_id: str) -> dict:
    return _req("POST", "/api/runs/jobs/" + urllib.request.quote(job_id) + "/cancel", {}, timeout=30)


def runs(agent_id: str = "") -> list:
    q = ("?agent_id=" + urllib.request.quote(agent_id)) if agent_id else ""
    r = _req("GET", "/api/runs" + q, timeout=30)
    return (r or {}).get("runs", []) if isinstance(r, dict) else (r or [])


def runs_full(agent_id: str = "") -> dict:
    """Сводка прогонов целиком: записи журнала + бегущие задания (`running`, статусы очереди)."""
    q = ("?agent_id=" + urllib.request.quote(agent_id)) if agent_id else ""
    r = _req("GET", "/api/runs" + q, timeout=30)
    return r if isinstance(r, dict) else {"runs": r or [], "running": []}


def add_trigger(agent_id: str, cron: str, title: str = "", deliver: str = "chat",
                enabled: bool = True, hitl: bool = False) -> dict:
    """Сделать задачу агента регулярной: добавить триггер-расписание (новая версия агента)."""
    body = {"cron": cron, "deliver": deliver, "enabled": enabled, "hitl": hitl}
    if title:
        body["title"] = title
    return _req("POST", "/api/agents/" + urllib.request.quote(agent_id) + "/triggers", body, timeout=60)


def match_agents(q: str) -> list:
    """Подбор агента под задачу (лексика+семантика). Топ-агенты со score/каналами."""
    r = _req("POST", "/api/agents/match", {"q": q}, timeout=30)
    return (r or {}).get("matches", []) if isinstance(r, dict) else (r or [])


def match_full(q: str) -> dict:
    """Подбор целиком, вместе с ответом «описания не хватает» и вопросами к человеку."""
    r = _req("POST", "/api/agents/match", {"q": q}, timeout=30)
    return r if isinstance(r, dict) else {"matches": r or []}


def orchestrate(task: str, slots: dict | None = None, max_steps: int = 4) -> dict:
    """Одно решение по задаче: кого звать, что собрать, какие границы — и трасса, почему так.

    Прежде чат сам сшивал последовательность: подбор агента → план из навыков → карточка. Решение
    принималось в момент ПОКАЗА карточки и к моменту нажатия успевало устареть — на этом владелец и
    запустил план, собранный до правки подбора.
    """
    r = _req("POST", "/api/orchestrate", {"task": task, "slots": slots or {}, "max_steps": max_steps},
             timeout=60)
    return r if isinstance(r, dict) else {}


def plan_auto(task: str, slots: dict | None = None, max_steps: int = 4) -> dict:
    """План под задачу ИЗ НАВЫКОВ: что выполнимо по контрактам, чего не хватает и в каком порядке.

    Нужен, когда готового агента под задачу нет. Прежде чат в этом случае просто отвечал текстом, а
    собрать исполнителя предлагал только из существующих агентов — хотя каталог навыков и
    планировщик уже умеют построить цепочку с нуля.
    """
    r = _req("POST", "/api/plan/auto", {"task": task, "slots": slots or {}, "max_steps": max_steps}, timeout=60)
    return r if isinstance(r, dict) else {}


def plan_feedback(task: str, offered: list, taken: list, outcome: str) -> dict:
    """Исход предложения: отказался, принял, поправил. Без этого подбор не учится на отказах —
    а отказ самый ценный сигнал: его делают осознанно."""
    r = _req("POST", "/api/plan/feedback",
             {"task": task, "offered": list(offered or []), "taken": list(taken or []),
              "outcome": outcome}, timeout=30)
    return r if isinstance(r, dict) else {}


def plan_build(steps: list, name: str = "", *, task: str = "", offered: list | None = None,
               manual: bool = False) -> dict:
    """Собрать исполнителя по плану. Вместе с планом отдаём, что было предложено и правил ли человек
    цепочку: на этом учится подбор."""
    r = _req("POST", "/api/plan/auto/build",
             {"steps": steps, "name": name or "Цепочка по задаче", "task": task,
              "offered": list(offered or []), "manual": bool(manual)}, timeout=180)
    return r if isinstance(r, dict) else {}


# ── переписка пользователя: живёт в Postgres ABOP, владение по `sub` из JWT ──
# Локальная база сайдкара не переживает ни чистку, ни вторую машину, а в чате принимаются решения и
# запускаются агенты: это рабочий журнал, а не кэш.
def chat_threads() -> list:
    r = _req("GET", "/api/chat/threads", timeout=30)
    return list((r or {}).get("threads") or []) if isinstance(r, dict) else []


def chat_thread_create(title: str, profile: str, skills: list) -> dict:
    r = _req("POST", "/api/chat/threads", {"title": title, "profile": profile, "skills": list(skills or [])},
             timeout=30)
    return r if isinstance(r, dict) else {}


def chat_thread_patch(thread_id: int, fields: dict) -> dict:
    r = _req("PATCH", f"/api/chat/threads/{int(thread_id)}", dict(fields or {}), timeout=30)
    return r if isinstance(r, dict) else {}


def chat_thread_delete(thread_id: int) -> dict:
    r = _req("DELETE", f"/api/chat/threads/{int(thread_id)}", timeout=30)
    return r if isinstance(r, dict) else {}


def chat_messages(thread_id: int) -> list:
    r = _req("GET", f"/api/chat/threads/{int(thread_id)}/messages", timeout=60)
    return list((r or {}).get("messages") or []) if isinstance(r, dict) else []


def chat_message_add(thread_id: int, role: str, content: str, meta: dict | None = None) -> dict:
    r = _req("POST", f"/api/chat/threads/{int(thread_id)}/messages",
             {"role": role, "content": content, "meta": dict(meta or {})}, timeout=60)
    return r if isinstance(r, dict) else {}


def chat_message_meta(thread_id: int, message_id: int, meta: dict) -> dict:
    r = _req("PATCH", f"/api/chat/threads/{int(thread_id)}/messages/{int(message_id)}",
             {"meta": dict(meta or {})}, timeout=30)
    return r if isinstance(r, dict) else {}


def board_read(kind: str = "user", family: str = "") -> dict:
    """Факты общей доски: личной или отдела. Просроченные сервер не отдаёт."""
    q = f"/api/board?kind={kind}" + (f"&family={family}" if family else "")
    r = _req("GET", q, timeout=30)
    return r if isinstance(r, dict) else {"facts": []}


def board_from_run(run_id: str, kind: str = "user", family: str = "", note: str = "") -> dict:
    """Вынести итоги прогона на доску: по одному факту на навык, со ссылкой на прогон."""
    body = {"kind": kind, "note": note}
    if family:
        body["family"] = family
    r = _req("POST", f"/api/runs/{run_id}/to-board", body, timeout=60)
    return r if isinstance(r, dict) else {}


def board_drop(key: str, kind: str = "user", family: str = "", author: str = "") -> dict:
    q = f"/api/board/facts/{key}?kind={kind}" + (f"&family={family}" if family else "") + (f"&author={author}" if author else "")
    r = _req("DELETE", q, timeout=30)
    return r if isinstance(r, dict) else {}


def my_schedules() -> list:
    """Расписания текущего пользователя (агент/cron/вкл/доставка/последний прогон)."""
    r = _req("GET", "/api/triggers/mine", timeout=30)
    return (r or {}).get("schedules", []) if isinstance(r, dict) else (r or [])


def del_trigger(agent_id: str, trigger_id: str) -> dict:
    return _req("DELETE", "/api/agents/" + urllib.request.quote(agent_id) + "/triggers/"
                + urllib.request.quote(trigger_id), timeout=60)


def approvals() -> list:
    """Открытые заявки со сроком (FR-3, ADR-087): чип ⏳ и строки дедлайна.
    Старый сервер ручки не знает — пустой список, не ошибка."""
    try:
        р = _req("GET", "/api/approvals", timeout=15)
        return (р or {}).get("заявки") or []
    except Exception:  # noqa: BLE001
        return []


def hitl_queue() -> list:
    r = _req("GET", "/api/hitl/queue", timeout=20)
    return (r or {}).get("queue", []) if isinstance(r, dict) else (r or [])


def control_feed(days: int = 7) -> dict:
    """Лента контроля руководителя (manager+). Отказ по правам прилетит как есть — 403 со словами."""
    return _req("GET", f"/api/control/feed?days={int(days)}", timeout=30) or {}


def backlog_review(days: int = 30) -> dict:
    """Разбор бэклога (manager+). Трекер может быть не подключён — тогда прилетит отказ сервера."""
    return _req("GET", f"/api/backlog/review?days={int(days)}", timeout=60) or {}


def control_revoke(binding: str) -> dict:
    """Снять постоянное разрешение (привязку канала) человека своего отдела."""
    return _req("DELETE", "/api/control/permissions/" + urllib.request.quote(binding),
                timeout=30) or {}


# Чтение платформы для панелей вертикалей: только GET и только разрешённые префиксы. Панель
# привозится пакетом и не имеет своего Python — значит данные ей нужно давать через платформу.
# Белый список путей не формальность: панель из пакета заказчика не должна уметь дёргать
# админские ручки, и ограничение стоит здесь, а не в самой панели.
ПАНЕЛЯМ_РАЗРЕШЕНО = (
    "/api/data/query/", "/api/data/entities", "/api/data/schema/",
    "/api/registry/findings", "/api/inbox", "/api/health/links",
    "/api/verticals/active", "/api/runs", "/api/agents",
    "/api/pervichka/fields", "/api/pervichka/quality",
    "/api/periods",
)

# Что панель вертикали может не только читать, но и ДЕЛАТЬ. Список отдельный и намеренно короткий:
# чтение чужой ручки — неприятность, вызов чужой ручки под правами открывшего — происшествие.
# Сюда попадает только работа расчётчика над своим периодом (решение владельца 28.10.2026).
ПАНЕЛЯМ_ДЕЙСТВИЯ = (
    "/api/periods/",
)


def panel_read(path: str) -> dict:
    """GET к платформе от имени человека — для панели вертикали.

    Путь проверяется по белому списку: иначе панель из чужого пакета получила бы доступ к любой
    ручке установки под правами того, кто её открыл.
    """
    путь = "/" + str(path or "").lstrip("/")
    if not any(путь.startswith(п) for п in ПАНЕЛЯМ_РАЗРЕШЕНО):
        raise AbopError(403, "панелям вертикалей этот путь не разрешён: " + путь)
    r = _req("GET", путь, timeout=60)
    return r if isinstance(r, (dict, list)) else {}


def panel_action(path: str, тело: dict = None) -> dict:
    """POST к платформе от имени человека — для панели вертикали.

    Отдельный белый список (`ПАНЕЛЯМ_ДЕЙСТВИЯ`), а не общий с чтением: читать чужую ручку —
    неприятность, вызвать её под правами открывшего — происшествие. Таймаут больше, чем у чтения:
    «посчитать организацию» — это настоящий прогон рецептов, а не выборка.
    """
    путь = "/" + str(path or "").lstrip("/")
    if not any(путь.startswith(п) for п in ПАНЕЛЯМ_ДЕЙСТВИЯ):
        raise AbopError(403, "панелям вертикалей это действие не разрешено: " + путь)
    r = _req("POST", путь, тело or {}, timeout=300)
    return r if isinstance(r, (dict, list)) else {}


def vertical_list() -> dict:
    """Каталог поставки и состояние системы: годен ли пакет, чего не хватает, установлен ли."""
    r = _req("GET", "/api/verticals", timeout=30)
    return r if isinstance(r, dict) else {"вертикали": []}


def vertical_install(vid: str) -> dict:
    """Поставить вертикаль: контракт, агент, рецепты, наборы правил. Идемпотентно."""
    return _req("POST", "/api/verticals/" + urllib.parse.quote(str(vid)) + "/install",
                {}, timeout=120) or {}


def vertical_zero_scan(vid: str) -> dict:
    """Нулевой прогон: прочитать источники вертикали и зафиксировать точку отсчёта."""
    return _req("POST", "/api/verticals/" + urllib.parse.quote(str(vid)) + "/zero-scan",
                {}, timeout=300) or {}


def vertical_baseline(vid: str) -> dict:
    """Базовая линия вертикали: с ней сравнивают через месяц."""
    r = _req("GET", "/api/verticals/" + urllib.parse.quote(str(vid)) + "/baseline", timeout=30)
    return r if isinstance(r, dict) else {}


def vertical_active() -> dict:
    """Профиль активной вертикали: что показывать человеку и какими словами.

    Одно ядро — много представлений. Выбор представления живёт в настройках установки на сервере,
    а не в сборке приложения: переключение не должно требовать новой версии.
    """
    r = _req("GET", "/api/verticals/active", timeout=20)
    return r if isinstance(r, dict) else {}


def vertical_activate(vid: str) -> dict:
    """Переключить представление. Пустой идентификатор снимает выбор — оболочка снова полная."""
    имя = urllib.parse.quote(str(vid or "-"))
    return _req("POST", "/api/verticals/" + имя + "/activate", {}, timeout=30) or {}


def findings_open(project: str = "", process: str = "", organisation: str = "",
                  отдел: str = "", состояние: str = "найдено") -> dict:
    """Находки реестра без решения: что нашёл расчёт и ждёт слова человека.

    Отдельно от очереди подтверждений: заявка требует «отправить или нет», находка — «это
    проблема или норма». Сводка пользы (найдено → подтверждено → исправлено) приходит тем же
    ответом, чтобы раздел не считал её сам.

    `отдел` — принадлежность (шаг 3 «Отделов»): бухгалтер видит очередь СВОЕГО отдела, чужие
    находки уходят из его экрана по принадлежности, а не удалением данных.
    """
    запрос = []
    if str(project or "").strip():
        запрос.append("project=" + urllib.parse.quote(str(project)))
    if str(process or "").strip():
        запрос.append("process=" + urllib.parse.quote(str(process)))
    if str(organisation or "").strip():
        запрос.append("organisation=" + urllib.parse.quote(str(organisation)))
    if str(отдел or "").strip():
        запрос.append("отдел=" + urllib.parse.quote(str(отдел)))
    # Спрашиваем нерешённые: подтверждённые и отложенные находки — уже работа, а не вопрос к
    # человеку. Группы по причине приходят тем же ответом и считаются по ВСЕМ открытым.
    запрос.append("state=" + urllib.parse.quote(str(состояние) or "найдено"))
    r = _req("GET", "/api/registry/findings?" + "&".join(запрос), timeout=25)
    return r if isinstance(r, dict) else {"findings": r or [], "сводка": {}}


def finding_decide(finding_id: str, состояние: str, почему: str = "", до: str = "") -> dict:
    """Решение человека по находке. Отказ и отсрочка — такие же законные исходы, как согласие.

    `до` — дата возврата для состояния «отложено»: отсрочка без срока это не решение, а способ
    не решать, и сервер её не примет.
    """
    тело = {"состояние": состояние, "почему": почему}
    if str(до or "").strip():
        тело["до"] = str(до).strip()
    return _req("POST", "/api/registry/findings/" + urllib.parse.quote(str(finding_id)) + "/decide",
                тело, timeout=30) or {}


def finding_history(finding_id: str) -> dict:
    """Запись реестра по одной находке: последнее решение, факт исправления, прежние исправления."""
    return _req("GET", "/api/registry/findings/" + urllib.parse.quote(str(finding_id)), timeout=25) or {}


def findings_decide_batch(ids: list, состояние: str, почему: str = "", до: str = "") -> dict:
    """Решение по группе находок сразу: один вопрос руководителя — одно нажатие.

    Сервер пишет в журнал КАЖДУЮ находку, поэтому ответ честно говорит, сколько решено и
    сколько пропущено: пакет не должен выглядеть успешным, если часть находок не нашлась.
    """
    тело = {"ids": [str(x) for x in (ids or [])], "состояние": состояние, "почему": почему}
    if str(до or "").strip():
        тело["до"] = str(до).strip()
    return _req("POST", "/api/registry/findings/decide-batch", тело, timeout=60) or {}


def canon_list() -> dict:
    """Нормы канона (§5.14): ключ, версия, ревизии — витрина норм десктопа. Manager+ решает сервер."""
    return _req("GET", "/api/data/canon", timeout=30) or {}


def canon_get(key: str) -> dict:
    """Норма целиком: текст-срез, ревизии и дифф двух последних (404 — честно, ключом мимо реестра)."""
    return _req("GET", "/api/data/canon/" + urllib.request.quote(str(key)), timeout=30) or {}


def pervichka_fields(organisation: str = "", limit: int = 200) -> dict:
    """Очередь человека в первичке: поля ниже порога и документы, которые без него не поедут."""
    запрос = ["limit=" + str(int(limit or 200))]
    if str(organisation or "").strip():
        запрос.append("organisation=" + urllib.parse.quote(str(organisation)))
    r = _req("GET", "/api/pervichka/fields?" + "&".join(запрос), timeout=30)
    return r if isinstance(r, dict) else {"документы": [], "контроль": {}}


def pervichka_confirm(document: str, поля: dict, почему: str = "") -> dict:
    """Правка человека по полям документа: значения, эталон и пересчёт состояния."""
    return _req("POST", "/api/pervichka/documents/%s/confirm"
                % urllib.parse.quote(str(document)),
                {"поля": поля or {}, "почему": почему}, timeout=30) or {}


def pervichka_quality(organisation: str = "") -> dict:
    """Качество на корпусе заказчика: по его же правкам, а не из брошюры поставщика."""
    путь = "/api/pervichka/quality"
    if str(organisation or "").strip():
        путь += "?organisation=" + urllib.parse.quote(str(organisation))
    r = _req("GET", путь, timeout=30)
    return r if isinstance(r, dict) else {}


def health_links() -> dict:
    """Здоровье связей: системы, свежесть данных по происхождению записей и где заглушка."""
    r = _req("GET", "/api/health/links", timeout=30)
    return r if isinstance(r, dict) else {}


def hitl_queue_mine(mine: str = "1") -> dict:
    """Очередь решений с ответом целиком: разделу «Решения» нужно и `всего`, и порядок.

    Отдельно от `hitl_queue`, потому что тот отдаёт только список и урезает ответ: счётчик в рейле
    считал бы по длине массива, а адресованность в нём не видна.
    """
    хвост = "?mine=1" if str(mine or "").lower() in ("1", "true", "yes") else ""
    r = _req("GET", "/api/hitl/queue" + хвост, timeout=20)
    if isinstance(r, dict):
        return r
    спис = r or []
    return {"queue": спис, "всего": len(спис)}


def billing() -> dict:
    """Расход/квота: реальные токены из RunMetrics + остаток (токен-квота). cost≈0 на self-host,
    но токены списываются с квоты — пользователь видит, сколько ещё может отработать."""
    r = _req("GET", "/api/billing", timeout=30)
    return r if isinstance(r, dict) else {}


# ── Личная база знаний (/api/me/kb): карточки без текста, добавление, поиск, удаление ──
def kb_list() -> dict:
    return _req("GET", "/api/me/kb", timeout=30)


def kb_add(name: str, text: str, kind: str = "note", source: str = "desktop") -> dict:
    return _req("POST", "/api/me/kb", {"name": name, "text": text, "kind": kind, "source": source},
                timeout=60)


def kb_search(q: str, top_k: int = 4) -> dict:
    return _req("POST", "/api/me/kb/search", {"q": q, "top_k": top_k}, timeout=60)


def kb_remove(doc_id: str) -> dict:
    return _req("DELETE", f"/api/me/kb/{doc_id}", timeout=30)


# ── Цепочки агентов (pipelines): линейный конвейер выход→контекст ──
def pipelines() -> list:
    r = _req("GET", "/api/pipelines", timeout=30)
    return (r or {}).get("pipelines", []) if isinstance(r, dict) else (r or [])


def save_pipeline(name: str, steps: list, pid: str = "") -> dict:
    return _req("POST", "/api/pipelines", {"name": name, "steps": steps, "id": pid})


def del_pipeline(pid: str) -> dict:
    return _req("DELETE", "/api/pipelines/" + urllib.request.quote(pid), timeout=30)


def del_agent(agent_id: str) -> dict:
    """Идемпотентное удаление «моего» агента (все версии) — сервер убирает его целиком."""
    return _req("DELETE", "/api/agents/" + urllib.request.quote(agent_id), timeout=30)


def run_pipeline(pid: str, context: str = "") -> dict:
    """Цепочка через очередь ABOP: 202 {job_id,…}; старый ABOP отвечает 201 с шагами сразу → {done:true, steps}."""
    r = _req("POST", "/api/pipelines/" + urllib.request.quote(pid) + "/run?async=1",
             {"context": context, "async": True}, timeout=60)
    if isinstance(r, dict) and r.get("steps") is not None and not r.get("job_id"):
        return {"done": True, "steps": r.get("steps") or [], "name": r.get("name")}
    return r


def suggest_pipeline(q: str) -> dict:
    """Авто-сборка цепочки под задачу (семантика + LLM): {steps, name, deliver, reason}."""
    return _req("POST", "/api/pipelines/suggest", {"q": q}, timeout=90)


def runs_search(q: str = "", agent_id: str = "", verdict: str = "", days: int = 0, limit: int = 50) -> dict:
    """Поиск по содержимому прогонов (находки, навыки, доставка) — считает Postgres на сервере."""
    p = {"q": q, "agent_id": agent_id, "verdict": verdict, "days": days, "limit": limit}
    qs = "&".join(f"{k}={urllib.request.quote(str(v))}" for k, v in p.items() if v not in ("", 0, None))
    return _req("GET", "/api/runs/search" + ("?" + qs if qs else ""), timeout=60)


def agent_slots(agent_id: str) -> dict:
    """Слоты агента: какой предмет работы нужно уточнить до запуска."""
    return _req("GET", "/api/agents/" + urllib.request.quote(agent_id) + "/slots", timeout=30)


def resolve_entity(entity: str, q: str = "", limit: int = 8) -> dict:
    """Кандидаты предмета работы по данным пользователя (проект, контрагент, договор)."""
    qs = "?q=" + urllib.request.quote(q or "") + "&limit=" + str(int(limit or 8))
    return _req("GET", "/api/resolve/" + urllib.request.quote(entity) + qs, timeout=45)


def agent_retire(agent_id: str) -> dict:
    """Агент в архив (обратимо): расписания останавливаются, история остаётся."""
    return _req("POST", "/api/agents/" + urllib.request.quote(agent_id) + "/retire", {}, timeout=30)


def agent_restore(agent_id: str) -> dict:
    """Вернуть агента из архива в работу."""
    return _req("POST", "/api/agents/" + urllib.request.quote(agent_id) + "/restore", {}, timeout=30)


def agent_rollback_preview(agent_id: str) -> dict:
    """Что изменится при откате: предыдущая версия и разница по узлам графа."""
    return _req("GET", "/api/agents/" + urllib.request.quote(agent_id) + "/rollback", timeout=30)


def agent_rollback(agent_id: str) -> dict:
    """Откат: предыдущая версия снова в работе, текущая уходит в архив (обратимо)."""
    return _req("POST", "/api/agents/" + urllib.request.quote(agent_id) + "/rollback", {}, timeout=30)


def run_full(run_id: str) -> dict:
    """Полная запись прогона: находки целиком, доска, вердикт, метрики."""
    return _req("GET", "/api/runs/" + urllib.request.quote(run_id), timeout=60)


def findings_journal(limit: int = 120, runs: int = 12, agent_id: str = "") -> dict:
    """Журнал находок пилота 1С: карточки расхождений по последним прогонам + метрики пилота."""
    qs = f"?limit={int(limit)}&runs={int(runs)}"
    if agent_id:
        qs += "&agent_id=" + urllib.request.quote(agent_id)
    return _req("GET", "/api/findings" + qs, timeout=90)


def run_board(run_id: str) -> dict:
    """Доска прогона: выводы навыков с авторством, расхождения и решения арбитра."""
    return _req("GET", "/api/runs/" + urllib.request.quote(run_id) + "/board", timeout=30)


def run_diff(run_id: str) -> dict:
    """Сравнение с предыдущим прогоном агента: появилось / ушло / изменилось."""
    return _req("GET", "/api/runs/" + urllib.request.quote(run_id) + "/diff", timeout=60)


def run_thread(run_id: str) -> dict:
    """Нить чата прогона и исходная задача: «К диалогу»/«Пересчитать» в карточке журнала."""
    r = _req("GET", "/api/runs/" + urllib.request.quote(run_id) + "/thread", timeout=30)
    return r if isinstance(r, dict) else {"найдено": False}


def run_metrics(run_id: str) -> dict:
    """Время, токены и стоимость по навыкам прогона."""
    return _req("GET", "/api/runs/" + urllib.request.quote(run_id) + "/metrics", timeout=30)


def report_templates() -> list:
    """Шаблоны отчётов ABOP (вид отчёта выбирает пользователь)."""
    r = _req("GET", "/api/report-templates", timeout=30)
    return (r or {}).get("templates", []) if isinstance(r, dict) else (r or [])


def run_report_html(run_id: str, template: str = "") -> str:
    """Отчёт прогона как HTML — показать в приложении без сборки PDF."""
    q = "?format=html" + ("&template=" + urllib.request.quote(template) if template else "")
    url = config.ABOP.rstrip("/") + "/api/runs/" + urllib.request.quote(run_id) + "/report" + q
    headers = {}
    tok = auth.token()
    if tok:
        headers["Authorization"] = "Bearer " + tok
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with config.открыть(req, 120) as r:
            return r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        # FastAPI отвечает JSON {"detail": …}: как и в PDF-ветке, достаём человекочитаемый текст,
        # иначе toast показывает сырой JSON вместо «нет шаблона отчёта».
        detail = e.read().decode("utf-8", "replace")
        try:
            detail = json.loads(detail).get("detail", detail)
        except Exception:  # noqa: BLE001
            pass
        raise AbopError(e.code, str(detail)[:300]) from None
    except Exception as e:  # noqa: BLE001
        raise AbopError(0, f"{type(e).__name__}: {e}") from None


def run_report_pdf(run_id: str, template: str = "") -> bytes:
    """PDF-отчёт прогона по шаблону (ABOP рендерит) — байты файла."""
    q = "?format=pdf" + ("&template=" + urllib.request.quote(template) if template else "")
    url = config.ABOP.rstrip("/") + "/api/runs/" + urllib.request.quote(run_id) + "/report" + q
    headers = {}
    tok = auth.token()
    if tok:
        headers["Authorization"] = "Bearer " + tok
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with config.открыть(req, 180) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")
        try:
            detail = json.loads(detail).get("detail", detail)
        except Exception:  # noqa: BLE001
            pass
        raise AbopError(e.code, str(detail)[:400]) from None
    except Exception as e:  # noqa: BLE001
        raise AbopError(0, f"{type(e).__name__}: {e}") from None


def hitl_item(item_id: str) -> dict:
    """Превью HITL-заявки: канал/адресат/тема/html письма — показать человеку ДО approve."""
    return _req("GET", "/api/hitl/" + urllib.request.quote(item_id), timeout=20)


def hitl_approve(item_id: str, decision: str = "approve", reason: str = "") -> dict:
    return _req("POST", "/api/hitl/" + urllib.request.quote(item_id) + "/approve",
                {"decision": decision, "reason": reason}, timeout=60)


def health() -> dict:
    return _req("GET", "/api/health", timeout=10)


def department_budget(fid: str) -> dict:
    """Бюджет отдела на сутки: прогонов, рублей, лимит, «наружу за сутки», вычитка/сверка."""
    return _req("GET", "/api/departments/" + urllib.request.quote(str(fid)) + "/budget",
                timeout=30) or {}


def department_budget_set(fid: str, лимит_руб: float) -> dict:
    """Задать суточный лимит расходов отдела (manager+; на сервере ABAC)."""
    return _req("PUT", "/api/departments/" + urllib.request.quote(str(fid)) + "/budget",
                body={"лимит_руб": лимит_руб}, timeout=30) or {}


def run_text(fid: str, текст: str, agent_id: str = "") -> dict:
    """«Запустить» с пульта: агент отдела (задан → он; иначе первый deployed старшей версии)
    получает текст задачей; прогон ставится в очередь ABOP (202 job), результат — в «Прогонах»."""
    if agent_id:
        return run_async(agent_id, текст)
    кат = _req("GET", "/api/agents", timeout=30)
    агенты = [a for a in (кат.get("agents") if isinstance(кат, dict) else кат) or []
              if a.get("family") == fid and str(a.get("status") or "") == "deployed"]
    if not агенты:
        raise ValueError("в отделе нет запущенных агентов — соберите и запустите агента в разделе «Пульт отдела»")
    агенты.sort(key=lambda a: (a.get("version") or 0), reverse=True)
    return run_async(агенты[0]["id"], текст)


def methodology_patrol() -> dict:
    """Заявки методолога по всей установке: детерминированный патруль (сверка отделов, дыры
    способов, NCR, аудит назначения). Пересчёт по двойному клику на чипе пульта. Право решает
    сервер (manager+); патруль обходит все отделы — даём ему время."""
    return _req("GET", "/api/methodology/patrol", timeout=180) or {}


def methodology_apply(fid: str, расхождение: dict) -> dict:
    """Применить применимое расхождение сверки — только «роль_в_отделе» из ростера кода.
    Правило_активно машиной не включается: отказ называет ручной шаг (ADR-084)."""
    return _req("POST", "/api/methodology/" + urllib.request.quote(str(fid)) + "/apply",
                body={"расхождение": расхождение or {}}, timeout=120) or {}


def department_budget_reset(fid: str) -> dict:
    """Сбросить суточный лимит отдела: строка уходит на сервере, пульт снова пишет «не задан»."""
    return _req("PUT", "/api/departments/" + urllib.request.quote(str(fid)) + "/budget",
                body={"лимит_руб": None}, timeout=30) or {}