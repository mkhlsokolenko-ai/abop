"""Telegram-бот ABOP v4 (ops/onboarding_bot/bot.py): редизайн 19.12.2026.

Telegram и платформа подменяются (журнал вызовов). Проверяется: привязка по
одноразовому паролю (пароль удаляется из чата, токен в SQLite зашифрован),
онбординг, рабочий стол, находки и HITL, прогоны и отчёты файлом, права,
уведомления, админка пользователей и приглашений, карточки ошибок.
"""
from __future__ import annotations

import copy
import sys
from pathlib import Path
from urllib.parse import unquote

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ops" / "onboarding_bot"))

import bot as b

ПОЛЬЗОВАТЕЛЬ = {
    "sub": "sub-1", "username": "u1", "name": "Иван Петров", "display": "Иван Петров",
    "email": "ivan@firma.ru", "level": "manager", "department": "audit", "tenant": "abop",
}
SCOPES_МЕНЕДЖЕР = ["me", "inbox", "findings_decide", "hitl_approve", "rights_request",
                   "runs", "reports", "notify"]
SCOPES_АДМИН = SCOPES_МЕНЕДЖЕР + ["rights_decide", "admin_users", "admin_invites"]
SCOPES_АНАЛИТИК = ["me", "inbox", "rights_request", "runs", "reports", "notify"]
ТОКЕН = "abopbt_secret_token_1"
ПАРОЛЬ = "Пароль-Секрет-42"


def _глуб(x):
    return copy.deepcopy(x)


class ФейкПлатформа:
    """Платформа в миниатюре: секрет бота, токен человека, скачивание файлов."""

    def __init__(self) -> None:
        self.вызовы: list[dict] = []
        self.скачивания: list[tuple[str, str]] = []
        self.ошибка_вызова = None
        self.ошибка_скачивания: Exception | None = None
        self.begin_ответ: dict = {"ok": True, "email_mask": "iv***@firma.ru",
                                  "name": "Иван Петров", "expires_min": 15}
        self.verify_ответ: dict = {
            "ok": True, "token": ТОКЕН, "binding_id": "bind-1", "scopes": list(SCOPES_МЕНЕДЖЕР),
            "user": dict(ПОЛЬЗОВАТЕЛЬ),
            "prefs": {"mode": "all", "decisions": True, "runs": True, "rights": True,
                      "reports": True, "digest": True, "quiet_from": "", "quiet_to": ""},
            "onboarding": {"done": True, "steps": {"password": True, "totp": True, "notify": True}},
            "term": {"expires_at": 0, "till": "2027-03-20", "days_left": 90},
        }
        self.bot_user = dict(ПОЛЬЗОВАТЕЛЬ)
        self.bot_scopes = list(SCOPES_МЕНЕДЖЕР)
        self.bot_prefs = {"mode": "all", "decisions": True, "runs": True, "rights": True,
                          "reports": True, "digest": True, "quiet_from": "", "quiet_to": ""}
        self.bot_onboarding = {"done": True, "steps": {}}
        self.bot_term = {"expires_at": 0, "till": "2027-03-20", "days_left": 90}
        self.access = {"twofa": {"on": False, "enforced": False},
                       "account_url": "http://abop.local/account"}
        self.inbox = {"заявки": [], "находки": [], "поля": [], "всего": 0,
                      "сводка": {}, "первичка": {}}
        self.groups = {"группы": [], "всего": 0, "находок": 0}
        self.findings: dict[str, dict] = {}
        self.hitl_queue = {"queue": [], "всего": 0}
        self.hitl: dict[str, dict] = {}
        self.runs_list = {"runs": [], "running": []}
        self.jobs: dict[str, dict] = {}
        self.runs: dict[str, dict] = {}
        self.job_explain: dict[str, dict] = {}
        self.run_explain: dict[str, dict] = {}
        self.artifacts: list[dict] = []
        self.artifact_files: dict[str, tuple[bytes, str, str]] = {}
        self.report_bytes = b"%PDF-1.4 test report"
        self.verdict = "исправлено"
        self.rights_me = {"level": "manager", "roles": ["manager"], "depts": ["audit"],
                          "ceiling": "audit", "why_level": "роль manager",
                          "requests_open": 0, "can": {"read": True, "grant": False, "request": True}}
        self.catalog_forbidden = False
        self.catalog = {"items": [
            {"kind": "system", "id": "sys-1", "name": "Реестр договоров",
             "actions": ["read", "write"]},
            {"kind": "tool", "id": "tool-2", "name": "Реестр договоров — выгрузка"},
        ], "kinds": ["system", "tool"]}
        self.requests: list[dict] = []
        self._seq = 1
        self.users: list[dict] = []
        self.space_ответ: dict = {"exists": True, "configured": True, "owner": "p-petrov",
                                  "name": "manager", "template": "manager",
                                  "url": "http://5.129.192.63:7080/@p-petrov/manager",
                                  "login_url": "http://5.129.192.63:7081/?next=/@p-petrov/manager",
                                  "status": "running"}
        self.admin_space_ответ: dict = {"exists": True, "configured": True, "owner": "uid-1",
                                        "name": "manager", "template": "manager",
                                        "url": "http://5.129.192.63:7080/@uid-1/manager",
                                        "login_url": "http://5.129.192.63:7081/?next=/@uid-1/manager",
                                        "status": "starting"}
        self.invites = {"приглашения": [], "привязки": []}
        self.invite_ответ: dict | None = None
        self.invite_error: Exception | None = None

    def call(self, method, path, body=None, *, token=None, secret=False):
        self.вызовы.append({"method": method, "path": path, "body": _глуб(body),
                            "token": token, "secret": secret})
        if self.ошибка_вызова:
            ex = self.ошибка_вызова(method, path, token, secret)
            if ex:
                raise ex
        if secret:
            if path.endswith("/begin"):
                self._invite = path.split("/api/bot/invites/")[1].split("/")[0]
                return _глуб(self.begin_ответ)
            if path.endswith("/verify"):
                self.последний_verify = _глуб(body)
                return _глуб(self.verify_ответ)
        if path == "/api/families":
            return {"families": ["audit", "finance"]}
        if path in ("/api/bot/me", "/api/bot/me/term"):
            if method == "GET":
                return {"user": _глуб(self.bot_user), "prefs": _глуб(self.bot_prefs),
                        "onboarding": _глуб(self.bot_onboarding),
                        "bot": {"scopes": list(self.bot_scopes), "term": _глуб(self.bot_term)}}
            if method == "POST":
                дней = int(((body or {}).get("term") or {}).get("days") or 0)
                self.bot_term = {"expires_at": 0, "till": "2027-06-18", "days_left": дней}
                return {"ok": True, "days": дней, "term": _глуб(self.bot_term)}
            if method == "PATCH":
                if isinstance((body or {}).get("prefs"), dict):
                    self.bot_prefs = _глуб(body["prefs"])
                if isinstance((body or {}).get("onboarding"), dict):
                    self.bot_onboarding = _глуб(body["onboarding"])
                return {"ok": True, "prefs": _глуб(self.bot_prefs),
                        "onboarding": _глуб(self.bot_onboarding)}
        if path == "/api/bot/unbind":
            return {"ok": True}
        if path == "/api/inbox":
            return _глуб(self.inbox)
        if path.startswith("/api/hitl/queue"):
            return _глуб(self.hitl_queue)
        if path.startswith("/api/hitl/") and path.endswith("/approve"):
            hid = path.split("/api/hitl/")[1].split("/")[0]
            if hid in self.hitl:
                self.hitl[hid]["state"] = "approved" if body.get("decision") == "approve" else "rejected"
            return {"ok": True, "id": hid, "state": self.hitl.get(hid, {}).get("state")}
        if path.startswith("/api/hitl/"):
            hid = path.split("/api/hitl/")[1]
            return _глуб(self.hitl.get(hid, {}))
        if path == "/api/registry/groups":
            return _глуб(self.groups)
        if path.startswith("/api/registry/findings/decide-batch"):
            ids = (body or {}).get("ids") or []
            решено = 0
            for fid in ids:
                if fid in self.findings:
                    self.findings[fid]["состояние"] = body.get("состояние")
                    if body.get("почему"):
                        self.findings[fid]["решение"] = body["почему"]
                    self.findings[fid]["когда_решение"] = "2026-12-19T11:00:00+00:00"
                    решено += 1
            return {"ok": True, "решено": решено, "не_найдено": len(ids) - решено}
        if path.startswith("/api/registry/findings/") and path.endswith("/verify"):
            fid = path.split("/api/registry/findings/")[1].split("/")[0]
            return {"ok": True, "вердикт": self.verdict, "находок_сверки": 1,
                    "дальше": "Если вердикт неверный — откройте находку в ABOP."}
        if path.startswith("/api/registry/findings/") and path.endswith("/decide"):
            fid = path.split("/api/registry/findings/")[1].split("/")[0]
            н = self.findings.setdefault(fid, {"id": fid, "код": "F-01", "название": "Находка"})
            н["состояние"] = body.get("состояние")
            if body.get("почему"):
                н["решение"] = body["почему"]
            н["когда_решение"] = "2026-12-19T11:00:00+00:00"
            return {"ok": True, "finding": _глуб(н), "сводка": {}}
        if path.startswith("/api/registry/findings/"):
            fid = path.split("/api/registry/findings/")[1]
            return {"finding": _глуб(self.findings.get(fid))} if fid in self.findings else {}
        if path == "/api/runs/jobs" or path.startswith("/api/runs/jobs/"):
            return self._вызов_job(method, path, body)
        if path == "/api/runs" or path.startswith("/api/runs?"):
            return _глуб(self.runs_list)
        if path.startswith("/api/runs/") and "/report" in path:
            return {"ok": True}
        if path.startswith("/api/runs/") and path.endswith("/explain"):
            rid = path.split("/api/runs/")[1].split("/")[0]
            return _глуб(self.run_explain.get(rid, {}))
        if path.startswith("/api/runs/"):
            rid = path.split("/api/runs/")[1]
            return _глуб(self.runs.get(rid, {}))
        if path.startswith("/api/artifacts?") or path == "/api/artifacts":
            return {"артефакты": _глуб(self.artifacts)}
        if path == "/api/me/access":
            return _глуб(self.access)
        if path == "/api/rights/me":
            return _глуб(self.rights_me)
        if path.startswith("/api/rights/catalog"):
            if self.catalog_forbidden:
                raise RuntimeError("платформа 403: каталог доступен поддержке")
            q = ""
            if "q=" in path:
                q = unquote(path.split("q=", 1)[1]).lower()
            items = [x for x in self.catalog["items"]
                     if not q or q in str(x.get("name") or "").lower()
                     or q in str(x.get("id") or "").lower()]
            return {"items": _глуб(items), "kinds": list(self.catalog["kinds"])}
        if path.startswith("/api/rights/requests"):
            return self._вызов_прав(method, path, body)
        if path == "/api/admin/users":
            return {"users": _глуб(self.users)}
        if path.startswith("/api/admin/users/") and path.endswith("/logout"):
            return {"ok": True, "sessions_killed": 2}
        if path.startswith("/api/admin/users/") and method == "PATCH":
            uid = path.split("/api/admin/users/")[1]
            ю = next((x for x in self.users if str(x.get("id")) == uid), None)
            if ю is None:
                raise RuntimeError("платформа 404: пользователь не найден")
            if (body or {}).get("bot_unbind"):
                return {"ok": True, "id": uid, "username": ю.get("username"), "roles": [],
                        "totp": ю.get("totp"), "rights_changed": False,
                        "sessions_killed": 0, "bot_revoked": 2}
            for к in ("role", "department", "enabled", "totp"):
                if к in (body or {}):
                    if к == "role":
                        ю["level"] = body[к]
                    else:
                        ю[к] = body[к]
            return {"ok": True, "id": uid, "username": ю.get("username"),
                    "roles": [{"role": ю.get("level")}], "totp": ю.get("totp"),
                    "rights_changed": True, "sessions_killed": 0, "bot_revoked": 0}
        if path == "/api/me/space":
            return _глуб(self.space_ответ)
        if path == "/api/admin/spaces":
            return _глуб(self.admin_space_ответ)
        if path == "/api/bot/invites":
            if method == "POST":
                if self.invite_error:
                    raise self.invite_error
                if self.invite_ответ is not None:
                    return _глуб(self.invite_ответ)
                return {"ok": True, "id": "a" * 32, "sub": "sub-3", "username": "user3",
                        "name": "Сотрудник 3", "email": "user3@firma.ru", "level": "analyst",
                        "department": "finance", "mail_ok": True, "diag": ""}
            return _глуб(self.invites)
        if path.startswith("/api/bot/invites/") and path.endswith("/revoke"):
            return {"ok": True}
        raise AssertionError(f"фейк-платформа не знает {method} {path}")

    def _вызов_job(self, method, path, body):
        if path == "/api/runs/jobs":
            return {}
        часть = path.split("/api/runs/jobs/", 1)[1]
        if "/" in часть:
            job_id, действие = часть.split("/", 1)
        else:
            job_id, действие = часть, ""
        if действие == "cancel":
            if job_id in self.jobs:
                self.jobs[job_id]["cancel_requested"] = True
            return {"ok": True, "job_id": job_id, "cancel_requested": True}
        if действие == "retry-step":
            return {"job_id": job_id, "step": (body or {}).get("step"), "requeued": True}
        if действие == "explain":
            return _глуб(self.job_explain.get(job_id, {}))
        return _глуб(self.jobs.get(job_id, {}))

    def _вызов_прав(self, method, path, body):
        if path.startswith("/api/rights/requests?"):
            список = list(self.requests)
            if "mine=true" in path:
                список = [x for x in список if x.get("requested_by") == self.bot_user.get("sub")]
            if "state=open" in path:
                список = [x for x in список if x.get("state") == "open"]
            return _глуб(список)
        if path == "/api/rights/requests" and method == "POST":
            з = {"id": f"req-{self._seq:012x}", "subject_kind": body.get("subject_kind"),
                 "subject_id": body.get("subject_id"), "dept_id": "",
                 "resource_kind": body.get("res_kind"), "resource_id": body.get("res_id"),
                 "action": body.get("action"), "scope": "", "state": "open",
                 "requested_by": self.bot_user.get("sub"),
                 "requested_at": "2026-12-19T10:30:00+00:00",
                 "basis": body.get("basis"), "decided_by": None, "decided_at": None,
                 "deny_reason": None, "grant_id": None}
            self._seq += 1
            self.requests.append(з)
            return _глуб(з)
        if path.startswith("/api/rights/requests/") and path.endswith("/cancel"):
            rid = path.split("/api/rights/requests/")[1].split("/")[0]
            for з in self.requests:
                if з["id"] == rid:
                    з["state"] = "cancelled"
            return {"ok": True, "id": rid}
        if path.startswith("/api/rights/requests/") and path.endswith("/decide"):
            rid = path.split("/api/rights/requests/")[1].split("/")[0]
            for з in self.requests:
                if з["id"] == rid:
                    if isinstance((body or {}).get("grant"), dict):
                        з["state"] = "granted"
                        з["grant_id"] = "g-1"
                    if isinstance((body or {}).get("deny"), dict):
                        з["state"] = "denied"
                        з["deny_reason"] = body["deny"].get("reason")
                    з["decided_at"] = "2026-12-19T12:00:00+00:00"
            return {"ok": True, "id": rid}
        raise AssertionError(f"фейк-платформа не знает {method} {path}")

    def скачать(self, path, token):
        self.скачивания.append((path, token))
        if self.ошибка_скачивания:
            raise self.ошибка_скачивания
        if "/report" in path:
            return self.report_bytes, "application/pdf", "отчёт-1.pdf"
        if path.startswith("/api/artifacts/"):
            aid = path.split("/api/artifacts/")[1]
            return self.artifact_files[aid]
        raise AssertionError(f"фейк-платформа не скачивает {path}")


class ФейкTG:
    def __init__(self) -> None:
        self.вызовы: list[tuple[str, dict]] = []
        self._mid = 100

    def __call__(self, method, **kw):
        self.вызовы.append((method, dict(kw)))
        if method in ("sendMessage", "sendDocument"):
            self._mid += 1
            return {"ok": True, "result": {"message_id": self._mid}}
        return {"ok": True, "result": True}

    def очистить(self):
        self.вызовы.clear()

    def последний(self, method: str | None = None) -> dict:
        for м, kw in reversed(self.вызовы):
            if method is None or м == method:
                return {"method": м, **kw}
        return {}


class Окружение:
    def __init__(self, платформа: ФейкПлатформа, tg: ФейкTG, отправки: list):
        self.платформа = платформа
        self.tg = tg
        self.отправки = отправки

    def привязать(self, *, scopes=None, onboarding_done=True, user=None, token=ТОКЕН,
                  chat="1") -> None:
        п = self.платформа
        п.verify_ответ = {
            "ok": True, "token": token, "binding_id": "bind-1",
            "scopes": list(scopes if scopes is not None else SCOPES_МЕНЕДЖЕР),
            "user": dict(user or ПОЛЬЗОВАТЕЛЬ),
            "prefs": dict(п.bot_prefs),
            "onboarding": ({"done": True, "steps": {"password": True, "totp": True, "notify": True}}
                           if onboarding_done else {"done": False, "steps": {}}),
        }
        b.обработать(сообщение(f"/start inv-{chat}", чат=chat, mid=10))
        b.обработать(сообщение(ПАРОЛЬ, чат=chat, mid=11))
        self.tg.очистить()


@pytest.fixture
def среда(tmp_path, monkeypatch):
    monkeypatch.setattr(b, "DB", str(tmp_path / "bot.db"))
    monkeypatch.setattr(b, "DB_KEY", "test-key-for-cipher")
    monkeypatch.setattr(b, "_КЛЮЧ_ШИФРА", None)
    monkeypatch.setattr(b, "BOT_SECRET", "")
    monkeypatch.setattr(b, "BOT_PASS", "")
    b._сбросить_кэш_юзеров()
    платформа = ФейкПлатформа()
    tg = ФейкTG()
    отправки: list[dict] = []
    состояние = {"док_ок": True}

    def фейк_док(chat, имя, данные, подпись="", разметка=None):
        отправки.append({"chat": chat, "имя": имя, "данные": данные, "подпись": подпись,
                         "разметка": разметка})
        return bool(состояние["док_ок"])

    monkeypatch.setattr(b, "ПЛАТФОРМА", платформа)
    monkeypatch.setattr(b, "tg", tg)
    monkeypatch.setattr(b, "send_document", фейк_док)
    env = Окружение(платформа, tg, отправки)
    env.док_ок = состояние
    yield env
    for лок in b._локальные_бд.values():
        con = getattr(лок, "con", None)
        if con is not None:
            con.close()
    b._локальные_бд.clear()
    b._схемы_готовы.clear()


def сообщение(текст: str, *, чат="1", mid=1, username="u1", тип="private") -> dict:
    return {"message_id": mid, "chat": {"id": чат, "type": тип},
            "from": {"id": чат, "username": username, "is_bot": False}, "text": текст}


def нажатие(данные: str, *, чат="1", mid=50, username="u1", тип="private") -> dict:
    return {"id": f"cb-{данные}", "data": данные,
            "from": {"id": чат, "username": username, "is_bot": False},
            "message": {"message_id": mid, "chat": {"id": чат, "type": тип}}}


def кнопки_из(разметка) -> list[tuple[str, str]]:
    if not разметка:
        return []
    return [(к.get("text"), к.get("callback_data") or к.get("url"))
            for ряд in разметка.get("inline_keyboard", []) for к in ряд]


def кнопка_по_префиксу(разметка, префикс: str) -> str:
    for текст, данные in кнопки_из(разметка):
        if данные and данные.startswith(префикс):
            return данные
    raise AssertionError(f"нет кнопки с префиксом {префикс}: {кнопки_из(разметка)}")


def текст_последнего(tg: ФейкTG) -> str:
    for м, kw in reversed(tg.вызовы):
        if м in ("editMessageText", "sendMessage"):
            return str(kw.get("text") or "")
    return ""


def разметка_последнего(tg: ФейкTG):
    for м, kw in reversed(tg.вызовы):
        if м in ("editMessageText", "sendMessage"):
            return kw.get("reply_markup")
    return None


def вызовы_платформы(п: ФейкПлатформа, method: str, фрагмент: str) -> list[dict]:
    return [в for в in п.вызовы if в["method"] == method and фрагмент in в["path"]]


# ── привязка по одноразовому паролю ────────────────────────────────────────────
def test_привязка_пароль_удаляется_и_токен_шифруется(среда):
    п = среда.платформа
    п.verify_ответ["onboarding"] = {"done": False, "steps": {}}
    b.обработать(сообщение("/start inv-abc"))

    в = вызовы_платформы(п, "POST", "/api/bot/invites/inv-abc/begin")
    assert len(в) == 1 and в[0]["secret"] is True
    assert в[0]["body"] == {"tg_id": "1", "tg_username": "u1"}
    подсказка = текст_последнего(среда.tg)
    assert "Шаг 1 из 2" in подсказка and "Подтвердите личность" in подсказка
    assert "iv***@firma.ru" in подсказка

    среда.tg.очистить()
    b.обработать(сообщение(ПАРОЛЬ, mid=77))
    удал = [kw for м, kw in среда.tg.вызовы if м == "deleteMessage"]
    assert удал and удал[0]["message_id"] == 77

    ver = вызовы_платформы(п, "POST", "/api/bot/invites/inv-abc/verify")
    assert len(ver) == 1 and ver[0]["secret"] is True
    assert ver[0]["body"] == {"tg_id": "1", "password": ПАРОЛЬ}

    прив = b.привязка("1")
    assert прив and прив["токен"] == ТОКЕН and прив["name"] == "Иван Петров"
    assert "inbox" in b._области(прив)
    сырое = Path(b.DB).read_bytes()
    assert ПАРОЛЬ.encode("utf-8") not in сырое
    assert ТОКЕН.encode("utf-8") not in сырое          # в базе только шифртекст
    assert b._расшифровать("не-шифр") == ""
    assert any("ABOP · Настройка" in str(kw.get("text")) for м, kw in среда.tg.вызовы
               if м == "sendMessage")


def test_привязка_неверный_пароль_остаётся_в_ожидании(среда):
    п = среда.платформа
    п.verify_ответ = {"ok": False, "code": "wrong", "message": "неверный пароль",
                      "attempts_left": 2}
    b.обработать(сообщение("/start inv-1"))
    среда.tg.очистить()
    b.обработать(сообщение("неправильный", mid=12))
    assert "Неверный пароль" in текст_последнего(среда.tg)
    assert "Осталось попыток: 2" in текст_последнего(среда.tg)
    вид, сд = b.состояние("1")
    assert вид == "bind" and сд["invite"] == "inv-1"
    assert b.привязка("1") is None

    п.verify_ответ = {"ok": True, "token": ТОКЕН, "binding_id": "b", "scopes": list(SCOPES_МЕНЕДЖЕР),
                      "user": dict(ПОЛЬЗОВАТЕЛЬ), "prefs": {}, "onboarding": {"done": True}}
    b.обработать(сообщение(ПАРОЛЬ, mid=13))
    assert b.привязка("1") is not None and b.состояние("1")[0] == ""


def test_привязка_плохая_ссылка_и_отказ(среда):
    п = среда.платформа
    п.begin_ответ = {"ok": False, "code": "expired", "message": "срок истёк"}
    b.обработать(сообщение("/start inv-old"))
    assert "Ссылка больше не действует" in текст_последнего(среда.tg)
    assert b.состояние("1")[0] == ""

    п.begin_ответ = {"ok": True, "email_mask": "iv***@firma.ru", "name": "Иван",
                     "expires_min": 15}
    b.обработать(сообщение("/start inv-2"))
    среда.tg.очистить()
    b.обработать_callback(нажатие("bind:notme"))
    assert "Ничего вводить не нужно" in текст_последнего(среда.tg)
    assert b.состояние("1")[0] == ""


def test_привязка_слишком_часто_можно_повторить(среда):
    п = среда.платформа
    п.begin_ответ = {"ok": False, "code": "too_often", "message": "часто"}
    b.обработать(сообщение("/start inv-3"))
    assert "Слишком часто" in текст_последнего(среда.tg)
    вид, сд = b.состояние("1")
    assert вид == "bind" and сд["invite"] == "inv-3"
    assert any(cb == "bind:resend" for _, cb in кнопки_из(разметка_последнего(среда.tg)))


def test_команды_без_привязки_объясняют(среда):
    b.обработать(сообщение("привет"))
    assert "ABOP · Telegram-бот" in текст_последнего(среда.tg)
    среда.tg.очистить()
    b.обработать(сообщение("/menu"))
    assert "ABOP · Telegram-бот" in текст_последнего(среда.tg)


# ── онбординг и рабочий стол ───────────────────────────────────────────────────
def test_онбординг_шаги_и_завершение(среда):
    среда.привязать(onboarding_done=False)
    b.обработать_callback(нажатие("menu"))
    assert "ABOP · Настройка" in текст_последнего(среда.tg)

    среда.tg.очистить()
    b.обработать_callback(нажатие("ob:pwd"))
    assert "Пароль для входа" in текст_последнего(среда.tg)
    patch = вызовы_платформы(среда.платформа, "PATCH", "/api/bot/me")
    assert patch and patch[-1]["body"]["onboarding"]["steps"]["password"] is True

    среда.платформа.access["twofa"]["on"] = True
    b.обработать_callback(нажатие("ob:2fa"))
    assert "уже включена" in текст_последнего(среда.tg)
    assert вызовы_платформы(среда.платформа, "PATCH", "/api/bot/me")[-1][
        "body"]["onboarding"]["steps"]["totp"] is True

    b.обработать_callback(нажатие("ob:notify"))
    assert "Уведомления в Telegram" in текст_последнего(среда.tg)
    b.обработать_callback(нажатие("ob:m:decisions"))
    patch = вызовы_платформы(среда.платформа, "PATCH", "/api/bot/me")[-1]["body"]
    assert patch["prefs"]["mode"] == "decisions"
    assert patch["onboarding"]["steps"]["notify"] is True

    среда.tg.очистить()
    b.обработать_callback(нажатие("ob:done"))
    patch = вызовы_платформы(среда.платформа, "PATCH", "/api/bot/me")[-1]["body"]
    assert patch["onboarding"]["done"] is True
    assert "ABOP · Рабочий стол" in текст_последнего(среда.tg)


def test_рабочий_стол_счётчики_и_кнопки(среда):
    п = среда.платформа
    п.inbox = {"находки": [{"id": "f-1"}, {"id": "f-2"}], "заявки": [{"id": "old-1"}],
               "поля": [], "всего": 3, "сводка": {}, "первичка": {}}
    п.runs_list = {"runs": [], "running": [{"job_id": "j-1"}, {"job_id": "j-2"}]}
    п.rights_me["requests_open"] = 1
    среда.привязать()
    b.обработать_callback(нажатие("menu"))
    т = текст_последнего(среда.tg)
    assert "ABOP · Рабочий стол" in т
    assert "Ждёт вашего решения: 3" in т
    assert "Мои прогоны: 2 · Права: 1" in т
    кб = кнопки_из(разметка_последнего(среда.tg))
    assert ("Ждёт решения · 3", "in:home") in кб
    assert ("Прогоны · 2", "runs") in кб
    assert not any(cb and cb.startswith("l:") for _, cb in кб)

    среда.привязать(scopes=SCOPES_АДМИН, user={**ПОЛЬЗОВАТЕЛЬ, "level": "admin"})
    b.обработать_callback(нажатие("menu"))
    кб = кнопки_из(разметка_последнего(среда.tg))
    assert ("Пользователи", "l:0:0:0") in кб
    assert ("Пригласить", "iv:new") in кб and ("Приглашения", "inv") in кб


def test_моё_пространство(среда):
    п = среда.платформа
    среда.привязать()
    b.обработать_callback(нажатие("menu"))
    кб = кнопки_из(разметка_последнего(среда.tg))
    assert ("Пространство", "space") in кб
    клиент = ("Открыть тонкий клиент", b.ABOP_WEB + "/desktop-ui/")
    assert клиент in кб
    assert not any("workspace" in str(x) for x in вызовы_платформы(п, "GET", "/api/me/"))

    среда.tg.очистить()
    b.обработать_callback(нажатие("space"))
    т = текст_последнего(среда.tg)
    assert "Пространство" in т and "p-petrov/manager" in т and "запущено" in т
    assert "http://5.129.192.63:7081/?next=/@p-petrov/manager" in т
    assert вызовы_платформы(п, "GET", "/api/me/space")[-1]["token"] == ТОКЕН
    кб = кнопки_из(разметка_последнего(среда.tg))
    assert ("Открыть пространство", "http://5.129.192.63:7081/?next=/@p-petrov/manager") in кб
    assert клиент in кб and ("Обновить", "space") in кб

    среда.tg.очистить()
    b.обработать_callback(нажатие("profile"))
    assert ("Пространство", "space") in кнопки_из(разметка_последнего(среда.tg))

    п.space_ответ = {"exists": False, "configured": True,
                     "reason": "Пространство пока не готово: мост Coder недоступен"}
    среда.tg.очистить()
    b.обработать_callback(нажатие("space"))
    т = текст_последнего(среда.tg)
    assert "Пространство" in т and "не готово" in т and "мост Coder недоступен" in т
    assert клиент in кнопки_из(разметка_последнего(среда.tg))
    assert "Пароль" not in т
    assert ("Повторить", "space") in кнопки_из(разметка_последнего(среда.tg))

    # аналитику пространства не заводят — платформа объясняет почему, бот повторяет
    п.space_ответ = {"exists": False, "configured": True,
                     "reason": "Пространство положено уровням manager и выше — вашей роли его не заводят."}
    среда.tg.очистить()
    b.обработать_callback(нажатие("space"))
    assert "manager и выше" in текст_последнего(среда.tg)


def test_входящие_карточка(среда):
    п = среда.платформа
    п.inbox = {"находки": [{"id": "f-1"}], "заявки": [], "поля": [{"что": "акт.pdf"}],
               "всего": 2, "сводка": {}, "первичка": {}}
    п.hitl_queue = {"queue": [{"id": "h-1"}], "всего": 1}
    среда.привязать()
    b.обработать_callback(нажатие("in:home"))
    т = текст_последнего(среда.tg)
    assert "Находки: 1" in т and "Подтверждения: 1" in т and "Поля первички: 1" in т


# ── находки ────────────────────────────────────────────────────────────────────
def _данные_находок(п: ФейкПлатформа):
    п.inbox = {"находки": [
        {"id": "f-1", "что": "F-01", "название": "Двойная оплата №1", "серьёзность": "высокая"},
        {"id": "f-2", "что": "F-01", "название": "Двойная оплата №2", "серьёзность": "высокая"},
    ], "заявки": [], "поля": [], "всего": 2, "сводка": {}, "первичка": {}}
    п.groups = {"группы": [{
        "код": "F-01", "название": "Двойная оплата", "находок": 2,
        "организации": ["ООО Ромашка"], "подтверждено": 0, "отложено": 0,
        "сумма": 1500.0, "серьёзность": "высокая", "способ": "Сверить реестр",
        "как_устранить": "Вернуть ошибочный платёж", "почему_способ": "Правило №12",
        "стадия": "найдено",
    }], "всего": 1, "находок": 2}
    for fid, назв in (("f-1", "Двойная оплата №1"), ("f-2", "Двойная оплата №2")):
        п.findings[fid] = {
            "id": fid, "код": "F-01", "предмет": "Платёж №100", "название": назв,
            "серьёзность": "высокая", "основание": "Оплата прошла дважды",
            "доказательство": "ПП №100 от 01.12", "величина": "1 500 ₽",
            "состояние": "найдено", "организация": "ООО Ромашка", "проект": "Аудит",
            "процесс": "Оплаты", "способ": "Сверить реестр", "версия_политики": "v7",
            "впервые": "2026-12-19T09:00:00Z", "прогон": "run-1",
        }


def test_находки_группы_подтверждение_и_отклонение(среда):
    п = среда.платформа
    _данные_находок(п)
    среда.привязать()
    b.обработать_callback(нажатие("in:f"))
    assert "Находки по причинам" in текст_последнего(среда.tg)
    assert ("F-01 · Двойная оплата · 2", "in:g:0") in кнопки_из(разметка_последнего(среда.tg))

    b.обработать_callback(нажатие("in:g:0"))
    т = текст_последнего(среда.tg)
    assert "F-01 · Двойная оплата" in т and "Ждут решения: 2" in т
    кб = кнопки_из(разметка_последнего(среда.tg))
    assert ("Подтвердить все · 2", "in:gc:0") in кб and ("Отклонить все", "in:gn:0") in кб
    assert ("Показать находки", "in:gi:0:0") in кб

    b.обработать_callback(нажатие("in:gcy:0"))
    batch = вызовы_платформы(п, "POST", "decide-batch")
    assert len(batch) == 1 and batch[0]["body"]["ids"] == ["f-1", "f-2"]
    assert batch[0]["body"]["состояние"] == "подтверждено"
    assert "Находки подтверждены" in текст_последнего(среда.tg)
    assert "Решено: 2" in текст_последнего(среда.tg)

    b.обработать_callback(нажатие("in:gi:0:0"))
    assert "F-01 · находки" in текст_последнего(среда.tg)
    assert ("Двойная оплата №1 · высокая", "in:f:f-1") in кнопки_из(разметка_последнего(среда.tg))

    _данные_находок(п)
    b.обработать_callback(нажатие("in:g:0"))
    среда.tg.очистить()
    b.обработать_callback(нажатие("in:gn:0"))
    промпт = [kw for м, kw in среда.tg.вызовы if м == "sendMessage"][-1]
    assert "Отклонить группу находок" in промпт["text"]
    вид, сд = b.состояние("1")
    assert вид == "reason" and сд["kind"] == "batch" and сд["код"] == "F-01"

    среда.tg.очистить()
    b.обработать(сообщение("Не наша номенклатура", mid=90))
    batch = вызовы_платформы(п, "POST", "decide-batch")[-1]
    assert batch["body"]["состояние"] == "отклонено"
    assert batch["body"]["почему"] == "Не наша номенклатура"
    assert "Группа отклонена" in текст_последнего(среда.tg)
    assert b.состояние("1")[0] == ""


def test_находка_карточка_решения_и_проверка(среда):
    п = среда.платформа
    _данные_находок(п)
    среда.привязать()
    b.обработать_callback(нажатие("in:f:f-1"))
    т = текст_последнего(среда.tg)
    assert "Находка #F-01" in т and "Оплата прошла дважды" in т and "v7" in т
    кб = кнопки_из(разметка_последнего(среда.tg))
    assert ("Подтвердить", "in:ok:f-1") in кб and ("Отклонить", "in:no:f-1") in кб

    b.обработать_callback(нажатие("in:ok:f-1"))
    реш = вызовы_платформы(п, "POST", "/api/registry/findings/f-1/decide")[-1]
    assert реш["body"]["состояние"] == "подтверждено"
    assert "Находка подтверждена" in текст_последнего(среда.tg)
    assert ("Проверить исправление", "in:v:f-1") in кнопки_из(разметка_последнего(среда.tg))

    b.обработать_callback(нажатие("in:v:f-1"))
    пров = вызовы_платформы(п, "POST", "/api/registry/findings/f-1/verify")
    assert len(пров) == 1
    assert "Исправление подтверждено" in текст_последнего(среда.tg)
    п.verdict = "воспроизводится"
    среда.tg.очистить()
    b.обработать_callback(нажатие("in:v:f-1"))
    assert "всё ещё воспроизводится" in текст_последнего(среда.tg)

    среда.tg.очистить()
    b.обработать_callback(нажатие("in:no:f-2"))
    промпт = [kw for м, kw in среда.tg.вызовы if м == "sendMessage"][-1]
    assert "Отклонить находку" in промпт["text"]
    b.обработать(сообщение("Дубль в реестре", mid=91))
    откл = вызовы_платформы(п, "POST", "/api/registry/findings/f-2/decide")[-1]
    assert откл["body"] == {"состояние": "отклонено", "почему": "Дубль в реестре"}
    assert "Находка отклонена" in текст_последнего(среда.tg)
    assert "Дубль в реестре" in текст_последнего(среда.tg)


def test_находки_аналитик_только_смотрит(среда):
    п = среда.платформа
    _данные_находок(п)
    среда.привязать(scopes=SCOPES_АНАЛИТИК, user={**ПОЛЬЗОВАТЕЛЬ, "level": "analyst"})
    b.обработать_callback(нажатие("in:f:f-1"))
    кб = кнопки_из(разметка_последнего(среда.tg))
    assert not any(cb and (cb.startswith(("in:ok:", "in:no:"))) for _, cb in кб)
    assert "Только руководитель" in текст_последнего(среда.tg)
    среда.tg.очистить()
    b.обработать_callback(нажатие("in:ok:f-1"))
    ответы = [kw for м, kw in среда.tg.вызовы if м == "answerCallbackQuery"]
    assert ответы and "руководитель" in ответы[-1]["text"]
    assert not вызовы_платформы(п, "POST", "/decide")


def test_поля_первички(среда):
    п = среда.платформа
    п.inbox["поля"] = [{"что": "акт-1.pdf", "организация": "ООО Ромашка", "на_проверку": 2}]
    среда.привязать()
    b.обработать_callback(нажатие("in:p"))
    т = текст_последнего(среда.tg)
    assert "Поля первички" in т and "акт-1.pdf" in т and "вводят в ABOP" in т


# ── HITL ───────────────────────────────────────────────────────────────────────
def _данные_hitl(п: ФейкПлатформа):
    п.hitl_queue = {"queue": [{"id": "hitl-1", "title": "Отправить письмо клиенту",
                               "to": "client@x.ru", "created_at": "2026-12-19T10:00:00Z",
                               "run_id": "run-1"}], "всего": 1}
    п.hitl["hitl-1"] = {
        "id": "hitl-1", "title": "Отправить письмо клиенту",
        "subject": "Счёт на оплату", "to": "client@x.ru", "channel": "smtp",
        "format": "email", "body": "Уважаемый клиент, направляем счёт.",
        "html": "", "html_обрезан": "", "html_почему": "",
        "command_fields": [["login", "ivan"], ["password", "секрет-ХХХ"], ["сумма", "100"]],
        "state": "pending", "requested_by": "agent-1", "agent_name": "Бухгалтер",
        "created_at": "2026-12-19T10:00:00+00:00", "risk": "средний", "сумма": 100,
    }


def test_hitl_список_карточка_одобрение_и_отказ(среда):
    п = среда.платформа
    _данные_hitl(п)
    среда.привязать()
    b.обработать_callback(нажатие("in:h"))
    assert "Подтверждения · ждут вас" in текст_последнего(среда.tg)
    assert ("Отправить письмо клиенту · client@x.ru", "h:hitl-1") in кнопки_из(
        разметка_последнего(среда.tg))

    b.обработать_callback(нажатие("h:hitl-1"))
    т = текст_последнего(среда.tg)
    assert "Отправить письмо клиенту" in т and "client@x.ru" in т
    assert "secret" not in т and "секрет-ХХХ" not in т and "•••" in т
    кб = кнопки_из(разметка_последнего(среда.tg))
    assert ("Отправить", "h:ok:hitl-1") in кб and ("Не отправлять", "h:no:hitl-1") in кб
    assert ("Подробнее", "h:more:hitl-1") in кб

    b.обработать_callback(нажатие("h:more:hitl-1"))
    assert ("Кратко", "h:hitl-1") in кнопки_из(разметка_последнего(среда.tg))

    b.обработать_callback(нажатие("h:ok:hitl-1"))
    одоб = вызовы_платформы(п, "POST", "/api/hitl/hitl-1/approve")[-1]
    assert одоб["body"] == {"decision": "approve"}
    assert "Одобрено" in текст_последнего(среда.tg)

    п.hitl["hitl-1"]["state"] = "pending"
    среда.tg.очистить()
    b.обработать_callback(нажатие("h:no:hitl-1"))
    промпт = [kw for м, kw in среда.tg.вызовы if м == "sendMessage"][-1]
    assert "Не отправлять" in промпт["text"]
    b.обработать(сообщение("Не тот адресат", mid=92))
    откл = вызовы_платформы(п, "POST", "/api/hitl/hitl-1/approve")[-1]
    assert откл["body"] == {"decision": "reject", "reason": "Не тот адресат"}
    assert "Отправка отклонена" in текст_последнего(среда.tg)
    assert "Не тот адресат" in текст_последнего(среда.tg)


def test_hitl_аналитик_не_одобряет(среда):
    п = среда.платформа
    _данные_hitl(п)
    среда.привязать(scopes=SCOPES_АНАЛИТИК, user={**ПОЛЬЗОВАТЕЛЬ, "level": "analyst"})
    b.обработать_callback(нажатие("h:hitl-1"))
    кб = кнопки_из(разметка_последнего(среда.tg))
    assert not any(cb and (cb.startswith(("h:ok:", "h:no:"))) for _, cb in кб)
    assert "только руководитель" in текст_последнего(среда.tg)
    среда.tg.очистить()
    b.обработать_callback(нажатие("h:ok:hitl-1"))
    assert not вызовы_платформы(п, "POST", "/approve")


# ── прогоны, отчёты, файлы ─────────────────────────────────────────────────────
def _данные_прогонов(п: ФейкПлатформа):
    п.runs_list = {
        "running": [{"job_id": "j-1", "agent_name": "Аудитор", "status": "running"}],
        "runs": [{"id": "r-1", "agent_name": "Аудитор", "created_at": "2026-12-19T09:00:00Z",
                  "verdict": {"ok": True}}],
    }
    п.jobs["j-1"] = {
        "job_id": "j-1", "kind": "run", "status": "running", "agent_id": "aud-1",
        "agent_name": "Аудитор", "run_id": "r-1", "attempts": 1,
        "progress": {"step": "send_email", "steps_total": 3, "steps_done": 1,
                     "awaiting_hitl": False}, "created_at": "2026-12-19T09:00:00Z",
    }
    п.jobs["j-2"] = {
        "job_id": "j-2", "kind": "run", "status": "failed", "agent_id": "aud-1",
        "agent_name": "Аудитор", "run_id": "r-2", "error": "таймаут коннектора",
        "progress": {"step": "fetch_docs", "steps_total": 3, "steps_done": 0},
        "attempts": 2,
    }
    п.job_explain["j-1"] = {"задание": "j-1", "агент": "Аудитор", "статус": "running",
                            "правило": {"источник": "policies", "класс": "audit",
                                        "почему_класс": "реестр"},
                            "попытка": 1, "trace_id": "tr-1", "кандидаты": ["a", "b"],
                            "ждёт_человека": "нет", "следующий_шаг": "отправить письмо"}
    п.runs["r-1"] = {
        "run_id": "r-1", "agent_id": "aud-1", "agent_name": "Аудитор",
        "verdict": {"ok": True}, "findings": [{"id": "f-1"}],
        "skill_outputs": {"a": 1, "b": 2}, "family": "audit",
        "created_at": "2026-12-19T09:00:00Z", "seconds": 42,
        "run_metrics": {"cost": {"rub": 1.5}, "timings": {"total_ms": 42000}},
    }
    п.run_explain["r-1"] = {"прогон": "r-1", "агент": "Аудитор",
                            "правило": {"источник": "policies", "класс": "audit"},
                            "кандидаты": ["a"], "стоимость": 1.5, "токены": 1200,
                            "ждёт_человека": "нет", "следующий_шаг": "готово"}


def test_прогоны_карточка_остановка_повтор_объяснение(среда):
    п = среда.платформа
    _данные_прогонов(п)
    среда.привязать()
    b.обработать_callback(нажатие("runs"))
    т = текст_последнего(среда.tg)
    assert "Прогоны" in т and "Идут сейчас: 1" in т and "Последние прогоны: 1" in т
    кб = кнопки_из(разметка_последнего(среда.tg))
    cb_job = next(cb for _, cb in кб if cb and cb.startswith("rj:"))
    cb_run = next(cb for _, cb in кб if cb and cb.startswith("rn:"))
    алиас_job = cb_job.split(":")[1]
    алиас_run = cb_run.split(":")[1]
    assert len(алиас_job) <= 16 and len(cb_run.encode()) <= 64
    # алиас стабилен между вызовами
    assert b.алиас("1", "job", "j-1") == алиас_job
    assert b.из_алиаса("1", алиас_job, "job") == "j-1"

    b.обработать_callback(нажатие(cb_job))
    т = текст_последнего(среда.tg)
    assert "Аудитор" in т and "идёт" in т and "шагов готово: 1 из 3" in т
    assert ("Остановить", f"rc:{алиас_job}") in кнопки_из(разметка_последнего(среда.tg))

    b.обработать_callback(нажатие(f"rc:{алиас_job}"))
    assert "Остановить прогон?" in текст_последнего(среда.tg)
    среда.tg.очистить()
    b.обработать_callback(нажатие(f"rcy:{алиас_job}"))
    assert вызовы_платформы(п, "POST", "/api/runs/jobs/j-1/cancel")
    assert "Отмена запрошена." in текст_последнего(среда.tg)

    b.обработать_callback(нажатие(f"jx:{алиас_job}"))
    т = текст_последнего(среда.tg)
    assert "Объяснение задания" in т and "policies" in т and "tr-1" in т

    алиас_fail = b.алиас("1", "job", "j-2")
    b.обработать_callback(нажатие(f"rj:{алиас_fail}"))
    т = текст_последнего(среда.tg)
    assert "упал" in т and "таймаут коннектора" in т and "Попытка: 2" in т
    кб = кнопки_из(разметка_последнего(среда.tg))
    assert ("Повторить шаг", f"rts:{алиас_fail}") in кб
    b.обработать_callback(нажатие(f"rts:{алиас_fail}"))
    повт = вызовы_платформы(п, "POST", "/api/runs/jobs/j-2/retry-step")[-1]
    assert повт["body"] == {"step": "fetch_docs"}
    assert "Шаг поставлен в очередь" in текст_последнего(среда.tg)

    b.обработать_callback(нажатие(cb_run))
    т = текст_последнего(среда.tg)
    assert "Прогон r-1" in т and "Аудитор" in т and "успешно" in т
    assert "Стоимость: 1,50 ₽" in т and "Находок: 1 · шагов: 2" in т
    b.обработать_callback(нажатие(f"rx:{алиас_run}"))
    assert "Объяснение прогона" in текст_последнего(среда.tg)


def test_отчёт_pdf_уходит_файлом_и_лимит_20мб(среда):
    п = среда.платформа
    _данные_прогонов(п)
    среда.привязать()
    алиас = b.алиас("1", "run", "r-1")
    b.обработать_callback(нажатие(f"rp:{алиас}"))
    assert п.скачивания and п.скачивания[-1][0] == "/api/runs/r-1/report?format=pdf"
    assert len(среда.отправки) == 1
    док = среда.отправки[0]
    assert док["имя"].endswith(".pdf") and док["данные"].startswith(b"%PDF")
    assert "Отчёт по прогону r-1" in док["подпись"]
    assert "внешний сервис" in док["подпись"]
    assert "Отчёт отправлен" in текст_последнего(среда.tg)

    п.report_bytes = b"x" * (20 * 1024 * 1024 + 1)
    среда.отправки.clear()
    среда.tg.очистить()
    b.обработать_callback(нажатие(f"rp:{алиас}"))
    assert not среда.отправки
    т = текст_последнего(среда.tg)
    assert "Отчёт больше 20 МБ" in т
    assert any(url == b.ABOP_WEB for _, url in кнопки_из(разметка_последнего(среда.tg)))


def test_файлы_артефактов_отправка_и_проверка_типа(среда):
    п = среда.платформа
    п.artifacts = [
        {"id": "art-1", "имя": "акт.pdf", "mime": "application/pdf", "размер": 5,
         "отдел": "audit", "тул": "pdf", "прогон": "r-1", "автор": "Аудитор"},
        {"id": "art-2", "имя": "скрин.png", "mime": "image/png", "размер": 10,
         "отдел": "audit", "тул": "img", "прогон": "r-1", "автор": "Аудитор"},
    ]
    п.artifact_files = {"art-1": (b"%PDF-1.4 file", "application/pdf", "акт.pdf"),
                        "art-2": (b"\x89PNG\r\n", "image/png", "скрин.png")}
    среда.привязать()
    b.обработать_callback(нажатие("reports"))
    т = текст_последнего(среда.tg)
    assert "Отчёты и файлы" in т and "Файлы: 2" in т
    кб = кнопки_из(разметка_последнего(среда.tg))
    assert any(cb == "arcs:0" for _, cb in кб)
    assert any(тек and "акт.pdf" in тек and cb and cb.startswith("ar:") for тек, cb in кб)
    алиас_pdf = b.алиас("1", "art", "art-1")
    алиас_png = b.алиас("1", "art", "art-2")

    b.обработать_callback(нажатие("arcs:0"))
    assert "Файлы · 2" in текст_последнего(среда.tg)

    b.обработать_callback(нажатие(f"ar:{алиас_pdf}"))
    assert "акт.pdf" in текст_последнего(среда.tg)
    среда.tg.очистить()
    b.обработать_callback(нажатие(f"af:{алиас_pdf}"))
    assert len(среда.отправки) == 1 and среда.отправки[0]["имя"] == "акт.pdf"
    assert "внешний сервис" in среда.отправки[0]["подпись"]
    assert "Файл отправлен" in текст_последнего(среда.tg)

    среда.отправки.clear()
    среда.tg.очистить()
    b.обработать_callback(нажатие(f"af:{алиас_png}"))
    assert not среда.отправки
    assert "Файл нельзя отправить в чат" in текст_последнего(среда.tg)

    среда.док_ок["док_ок"] = False
    b.обработать_callback(нажатие(f"af:{алиас_pdf}"))
    assert "Не удалось отправить файл" in текст_последнего(среда.tg)
    assert ("Повторить", f"af:{алиас_pdf}") in кнопки_из(разметка_последнего(среда.tg))


# ── права доступа ──────────────────────────────────────────────────────────────
def _заявка(rid: str, *, state="open", sub="sub-1", basis="нужно для сверки"):
    return {"id": rid, "subject_kind": "user", "subject_id": sub, "dept_id": "",
            "resource_kind": "system", "resource_id": "sys-1", "action": "read",
            "scope": "", "state": state, "requested_by": "sub-1",
            "requested_at": "2026-12-19T10:30:00+00:00", "basis": basis,
            "decided_by": None, "decided_at": None, "deny_reason": None, "grant_id": None}


def test_права_мастер_заявки_и_отмена(среда):
    п = среда.платформа
    среда.привязать()
    b.обработать_callback(нажатие("rights"))
    т = текст_последнего(среда.tg)
    assert "Права доступа" in т and "Иван Петров" in т
    кб = кнопки_из(разметка_последнего(среда.tg))
    assert ("Запросить доступ", "rq:new") in кб and ("Мои заявки", "rq:list") in кб
    assert not any(cb == "rq:adm" for _, cb in кб)

    b.обработать_callback(нажатие("rq:new"))
    assert "Напишите название ресурса" in текст_последнего(среда.tg)
    b.обработать(сообщение("договор", mid=93))
    т = текст_последнего(среда.tg)
    assert "Найдено · 2" in т
    assert ("Система: Реестр договоров", "rq:p:0") in кнопки_из(разметка_последнего(среда.tg))

    b.обработать_callback(нажатие("rq:p:0"))
    т = текст_последнего(среда.tg)
    assert "Реестр договоров" in т and "Что нужно делать с ресурсом?" in т
    кб = кнопки_из(разметка_последнего(среда.tg))
    assert ("Читать", "rq:o:read") in кб and ("Изменить", "rq:o:write") in кб
    b.обработать_callback(нажатие("rq:o:read"))
    assert "На какой срок нужен доступ?" in текст_последнего(среда.tg)
    b.обработать_callback(нажатие("rq:t:30"))
    assert "зачем нужен доступ" in текст_последнего(среда.tg)
    b.обработать(сообщение("Нужно для сверки договоров", mid=94))
    т = текст_последнего(среда.tg)
    assert "Проверьте заявку" in т and "30 дней" in т and "Нужно для сверки договоров" in т
    assert ("Отправить заявку", "rq:send") in кнопки_из(разметка_последнего(среда.tg))

    среда.tg.очистить()
    b.обработать_callback(нажатие("rq:send"))
    пост = вызовы_платформы(п, "POST", "/api/rights/requests")
    assert len(пост) == 1
    тело = пост[0]["body"]
    assert тело == {"subject_kind": "user", "subject_id": "sub-1", "res_kind": "system",
                    "res_id": "sys-1", "action": "read",
                    "basis": "Нужно для сверки договоров"}
    assert "заявка не хранит срок" not in тело
    assert len(п.requests) == 1
    assert b.желаемый_срок(п.requests[0]["id"]) == 30
    assert "Заявка отправлена" in текст_последнего(среда.tg)
    assert b.состояние("1")[0] == ""

    b.обработать_callback(нажатие("rq:list"))
    т = текст_последнего(среда.tg)
    assert "Мои заявки" in т and "sys-1" in т and "открыта" in т
    rid = п.requests[0]["id"]
    assert ("Отменить · Система: sys-1", f"rq:x:{rid}") in кнопки_из(
        разметка_последнего(среда.tg))
    b.обработать_callback(нажатие(f"rq:x:{rid}"))
    assert "Отменить заявку?" in текст_последнего(среда.tg)
    b.обработать_callback(нажатие(f"rq:xy:{rid}"))
    assert вызовы_платформы(п, "POST", f"/api/rights/requests/{rid}/cancel")
    assert "Заявка отменена" in текст_последнего(среда.tg)
    assert п.requests[0]["state"] == "cancelled"


def test_права_каталог_недоступен_ручной_ввод(среда):
    п = среда.платформа
    п.catalog_forbidden = True
    среда.привязать()
    b.обработать_callback(нажатие("rq:new"))
    т = текст_последнего(среда.tg)
    assert "что нужно?" in т
    кб = кнопки_из(разметка_последнего(среда.tg))
    assert ("Система", "rq:k:system") in кб
    b.обработать_callback(нажатие("rq:k:system"))
    assert "Напишите id или название ресурса" in текст_последнего(среда.tg)
    b.обработать(сообщение("sys-9", mid=95))
    assert "Что нужно делать с ресурсом?" in текст_последнего(среда.tg)
    b.обработать_callback(нажатие("rq:o:allow"))
    b.обработать_callback(нажатие("rq:t:90"))
    b.обработать(сообщение("Нужен доступ к системе", mid=96))
    assert "Ресурс: Система: sys-9" in текст_последнего(среда.tg)


def test_права_заявка_ошибка_отправки_можно_повторить(среда):
    п = среда.платформа
    среда.привязать()
    b.обработать_callback(нажатие("rq:new"))
    b.обработать(сообщение("реестр", mid=1))
    b.обработать_callback(нажатие("rq:p:0"))
    b.обработать_callback(нажатие("rq:o:read"))
    b.обработать_callback(нажатие("rq:t:30"))
    b.обработать(сообщение("Нужно для работы", mid=2))
    п.ошибка_вызова = lambda m, p, t, s: (
        RuntimeError("платформа 503: недоступно") if m == "POST" and p == "/api/rights/requests" else None)
    среда.tg.очистить()
    b.обработать_callback(нажатие("rq:send"))
    т = текст_последнего(среда.tg)
    assert "Не получилось: Отправка заявки" in т
    assert ("Повторить", "rq:send") in кнопки_из(разметка_последнего(среда.tg))
    assert b.состояние("1")[0] == "rq_confirm"
    п.ошибка_вызова = None
    среда.tg.очистить()
    b.обработать_callback(нажатие("rq:send"))
    assert "Заявка отправлена" in текст_последнего(среда.tg)


def test_права_админ_выдача_и_отказ(среда):
    п = среда.платформа
    п.requests = [_заявка("req-aaaaaaaaaaaa"), _заявка("req-bbbbbbbbbbbb", basis="доступ аудиту")]
    среда.привязать(scopes=SCOPES_АДМИН, user={**ПОЛЬЗОВАТЕЛЬ, "level": "admin"})
    b.запомнить_срок("req-aaaaaaaaaaaa", 30)
    b.обработать_callback(нажатие("rights"))
    кб = кнопки_из(разметка_последнего(среда.tg))
    assert ("Заявки на права", "rq:adm") in кб
    b.обработать_callback(нажатие("rq:adm"))
    т = текст_последнего(среда.tg)
    assert "Заявки на права" in т and "sys-1" in т
    кб = кнопки_из(разметка_последнего(среда.tg))
    assert ("Заявка · Система: sys-1", "rd:req-aaaaaaaaaaaa") in кб

    b.обработать_callback(нажатие("rd:req-aaaaaaaaaaaa"))
    т = текст_последнего(среда.tg)
    assert "Срок в заявке: 30" in т and "нужно для сверки" in т
    кб = кнопки_из(разметка_последнего(среда.tg))
    assert ("Выдать 30 дн", "rd:a:req-aaaaaaaaaaaa:30") in кб
    assert ("Выдать 90 дн", "rd:a:req-aaaaaaaaaaaa:90") in кб
    assert ("Отклонить", "rd:n:req-aaaaaaaaaaaa") in кб

    b.обработать_callback(нажатие("rd:a:req-aaaaaaaaaaaa:90"))
    реш = вызовы_платформы(п, "POST", "/api/rights/requests/req-aaaaaaaaaaaa/decide")[-1]
    assert реш["body"]["grant"]["term"] == {"days": 90}
    assert реш["body"]["grant"]["basis"] == "нужно для сверки"
    assert "Доступ выдан" in текст_последнего(среда.tg)
    assert п.requests[0]["state"] == "granted"

    среда.tg.очистить()
    b.обработать_callback(нажатие("rd:n:req-bbbbbbbbbbbb"))
    промпт = [kw for м, kw in среда.tg.вызовы if м == "sendMessage"][-1]
    assert "Отклонить заявку" in промпт["text"]
    b.обработать(сообщение("Нет оснований", mid=97))
    отк = вызовы_платформы(п, "POST", "/api/rights/requests/req-bbbbbbbbbbbb/decide")[-1]
    assert отк["body"] == {"deny": {"reason": "Нет оснований"}}
    assert "Заявка отклонена" in текст_последнего(среда.tg)
    assert п.requests[1]["state"] == "denied"
    assert b.состояние("1")[0] == ""


# ── уведомления ────────────────────────────────────────────────────────────────
def test_уведомления_режим_категории_и_тихие_часы(среда):
    п = среда.платформа
    среда.привязать()
    b.обработать_callback(нажатие("notify"))
    т = текст_последнего(среда.tg)
    assert "Уведомления" in т and "Режим: всё важное" in т and "Тихие часы: выключены" in т
    кб = кнопки_из(разметка_последнего(среда.tg))
    assert ("Всё важное", "nt:mode:all") in кб and ("Выключить", "nt:mode:off") in кб
    assert any(тек and "Прогоны" in тек and cb == "nt:t:runs" for тек, cb in кб)

    b.обработать_callback(нажатие("nt:mode:dec"))
    patch = вызовы_платформы(п, "PATCH", "/api/bot/me")[-1]["body"]
    assert patch["prefs"]["mode"] == "decisions"
    assert "Режим: только решения" in текст_последнего(среда.tg)

    b.обработать_callback(нажатие("nt:mode:all"))
    assert "Режим: всё важное" in текст_последнего(среда.tg)
    b.обработать_callback(нажатие("nt:t:runs"))
    patch = вызовы_платформы(п, "PATCH", "/api/bot/me")[-1]["body"]
    assert patch["prefs"]["runs"] is False
    кб = кнопки_из(разметка_последнего(среда.tg))
    assert ("○ Прогоны", "nt:t:runs") in кб

    b.обработать_callback(нажатие("nt:q:20:9"))
    patch = вызовы_платформы(п, "PATCH", "/api/bot/me")[-1]["body"]
    assert patch["prefs"]["quiet_from"] == "20:00" and patch["prefs"]["quiet_to"] == "09:00"
    assert "Тихие часы: с 20:00 до 09:00" in текст_последнего(среда.tg)

    b.обработать_callback(нажатие("nt:q:off"))
    patch = вызовы_платформы(п, "PATCH", "/api/bot/me")[-1]["body"]
    assert patch["prefs"]["quiet_from"] == "" and patch["prefs"]["quiet_to"] == ""
    assert "Тихие часы: выключены" in текст_последнего(среда.tg)


# ── админка: пользователи ──────────────────────────────────────────────────────
def _юзеры():
    return [
        {"id": f"uid-{i}", "username": f"user{i}", "email": f"user{i}@firma.ru",
         "name": f"Сотрудник {i}", "enabled": True, "totp": i == 7,
         "level": уровень, "department": отдел}
        for i, (уровень, отдел) in enumerate([
            ("analyst", "audit"), ("analyst", "finance"), ("analyst", ""),
            ("analyst", "audit"), ("manager", "finance"), ("manager", ""),
            ("admin", "audit"),
        ], start=1)
    ]


def test_админ_список_фильтры_и_кэш(среда):
    п = среда.платформа
    п.users = _юзеры()
    среда.привязать(scopes=SCOPES_АДМИН, user={**ПОЛЬЗОВАТЕЛЬ, "level": "admin"})
    # список + карточка берут пользователей из 12-секундного кэша
    b.обработать_callback(нажатие("l:0:0:0"))
    т = текст_последнего(среда.tg)
    assert "Пользователи" in т and "Всего: 7" in т and "Роль: все · отдел: все" in т
    кб = кнопки_из(разметка_последнего(среда.tg))
    assert len([1 for _, cb in кб if cb and cb.startswith("u:")]) == 6
    assert len(вызовы_платформы(п, "GET", "/api/admin/users")) == 1

    b.обработать_callback(нажатие("u:uid-1"))
    assert len(вызовы_платформы(п, "GET", "/api/admin/users")) == 1   # из кэша
    т = текст_последнего(среда.tg)
    assert "Сотрудник 1" in т and "Роль: аналитик" in т and "Отдел: audit" in т

    # второй фильтр по роли: индекс 1 = analyst
    b.обработать_callback(нажатие("l:0:1:0"))
    assert "Роль: аналитик" in текст_последнего(среда.tg)
    # старый формат фильтра l:0:-:- тоже открывает список
    b.обработать_callback(нажатие("l:0:-:-"))
    assert "Роль: все · отдел: все" in текст_последнего(среда.tg)


def test_админ_карточка_действия(среда):
    п = среда.платформа
    п.users = _юзеры()
    среда.привязать(scopes=SCOPES_АДМИН, user={**ПОЛЬЗОВАТЕЛЬ, "level": "admin"})
    b.обработать_callback(нажатие("u:uid-1"))
    кб = кнопки_из(разметка_последнего(среда.tg))
    assert ("✓ аналитик", "ur:uid-1:analyst") in кб and ("руководитель", "ur:uid-1:manager") in кб

    b.обработать_callback(нажатие("ur:uid-1:manager"))
    патч = вызовы_платформы(п, "PATCH", "/api/admin/users/uid-1")[-1]
    assert патч["body"] == {"role": "manager"}
    assert "Роль: руководитель" in текст_последнего(среда.tg)
    assert п.users[0]["level"] == "manager"

    b.обработать_callback(нажатие("ud:uid-1:1"))
    патч = вызовы_платформы(п, "PATCH", "/api/admin/users/uid-1")[-1]
    assert патч["body"] == {"department": "finance"}
    assert "Отдел: finance" in текст_последнего(среда.tg)

    b.обработать_callback(нажатие("ue:uid-1:0"))
    assert вызовы_платформы(п, "PATCH", "/api/admin/users/uid-1")[-1]["body"] == {"enabled": False}
    assert "Статус: отключён" in текст_последнего(среда.tg)

    b.обработать_callback(нажатие("ut:uid-1:1"))
    assert вызовы_платформы(п, "PATCH", "/api/admin/users/uid-1")[-1]["body"] == {"totp": True}
    assert "2FA: требуется" in текст_последнего(среда.tg)

    среда.tg.очистить()
    b.обработать_callback(нажатие("up:uid-1"))
    т = текст_последнего(среда.tg)
    assert "Сброс пароля" in т and "не показывается в чате" in т
    assert not any("ПАРОЛЬ" in str(kw.get("text")) for _, kw in среда.tg.вызовы)

    среда.tg.очистить()
    b.обработать_callback(нажатие("ul:uid-1"))
    assert вызовы_платформы(п, "POST", "/api/admin/users/uid-1/logout")
    assert "Сессии погашены" in текст_последнего(среда.tg)

    среда.tg.очистить()
    b.обработать_callback(нажатие("us:uid-1"))
    assert вызовы_платформы(п, "POST", "/api/admin/spaces")[-1]["body"] == {"sub": "uid-1"}
    т = текст_последнего(среда.tg)
    assert "Пространство" in т and "uid-1/manager" in т and "собирается" in т
    assert "http://5.129.192.63:7081/?next=/@uid-1/manager" in т
    assert ("◀ Карточка", "u:uid-1") in кнопки_из(разметка_последнего(среда.tg))

    среда.tg.очистить()
    b.обработать_callback(нажатие("uk:uid-1"))
    патч = вызовы_платформы(п, "PATCH", "/api/admin/users/uid-1")[-1]
    assert патч["body"] == {"bot_unbind": True}
    т = текст_последнего(среда.tg)
    assert "Telegram отвязан" in т and "2" in т


def test_админ_поиск_сводка_и_права_доступа(среда):
    п = среда.платформа
    п.users = _юзеры()
    п.invites = {"приглашения": [{"id": "i1"}], "привязки": [{"id": "b1"}, {"id": "b2"}]}
    среда.привязать(scopes=SCOPES_АДМИН, user={**ПОЛЬЗОВАТЕЛЬ, "level": "admin"})
    b.обработать(сообщение("/find user3"))
    т = текст_последнего(среда.tg)
    assert "Поиск: «user3»" in т and "Нашлось: 1" in т
    assert ("Сотрудник 3 · аналитик · user3", "u:uid-3") in кнопки_из(разметка_последнего(среда.tg))

    b.обработать(сообщение("/stats"))
    т = текст_последнего(среда.tg)
    assert "Пользователи: 7" in т and "Приглашения: 1 · привязки: 2" in т

    среда.tg.очистить()
    b.обработать_callback(нажатие("l:0:0:0"))
    assert "Пользователи" in текст_последнего(среда.tg)

    # без admin_users действие отклоняется
    среда.привязать()
    b.обработать(сообщение("/users"))
    assert "Недоступно" in текст_последнего(среда.tg)
    среда.tg.очистить()
    b.обработать_callback(нажатие("l:0:0:0"))
    assert "Недоступно" in текст_последнего(среда.tg)
    assert not вызовы_платформы(п, "GET", "/api/admin/users")[1:]


# ── админка: приглашения ───────────────────────────────────────────────────────
def test_приглашения_создание_список_карточка_отзыв_повтор(среда):
    п = среда.платформа
    п.invites = {
        "приглашения": [{
            "id": "a" * 32, "sub": "sub-3", "username": "user3", "имя": "Сотрудник 3",
            "email": "user3@firma.ru", "уровень": "analyst", "отдел": "finance",
            "статус": "ждёт открытия", "создано": "2026-12-19T10:00:00Z",
            "истекает": "2026-12-22T10:00:00Z", "открыто": None, "used_at": None,
            "tg_id": None, "tg_username": None, "binding_id": None, "кем": "admin-1",
        }],
        "привязки": [{
            "id": "b-1", "sub": "sub-1", "username": "u1", "имя": "Иван Петров",
            "email": "ivan@firma.ru", "tg_id": "1", "tg_username": "u1", "уровень": "manager",
            "отдел": "audit", "создано": "2026-12-19T09:00:00Z",
            "последнее": "2026-12-19T10:00:00Z", "истекает": "2027-01-18T09:00:00Z",
        }],
    }
    среда.привязать(scopes=SCOPES_АДМИН, user={**ПОЛЬЗОВАТЕЛЬ, "level": "admin"})

    b.обработать(сообщение("/invite user3"))
    пост = вызовы_платформы(п, "POST", "/api/bot/invites")[-1]
    assert пост["body"] == {"username": "user3"}
    т = текст_последнего(среда.tg)
    assert "Приглашение отправлено" in т and "Сотрудник 3" in т

    b.обработать(сообщение("/invite ivan@firma.ru"))
    assert вызовы_платформы(п, "POST", "/api/bot/invites")[-1]["body"] == {
        "email": "ivan@firma.ru"}

    # письмо не ушло — показываем персональную ссылку и предупреждение
    п.invite_ответ = {"ok": True, "id": "b" * 32, "sub": "sub-4", "username": "user4",
                      "name": "Сотрудник 4", "email": "user4@firma.ru", "level": "analyst",
                      "department": "audit", "mail_ok": False, "diag": "SMTP 550",
                      "link": "https://t.me/abop_onboarding_bot?start=TOKEN123"}
    среда.tg.очистить()
    b.обработать(сообщение("/invite user4"))
    т = текст_последнего(среда.tg)
    assert "письмо не ушло" in т and "TOKEN123" in т and "SMTP 550" in т
    п.invite_ответ = None

    # без аргумента — ожидание логина/почты
    b.обработать(сообщение("/invite"))
    assert "Кому?" in текст_последнего(среда.tg)
    assert b.состояние("1")[0] == "invite_target"
    b.обработать(сообщение("user5", mid=98))
    assert вызовы_платформы(п, "POST", "/api/bot/invites")[-1]["body"] == {"username": "user5"}

    b.обработать_callback(нажатие("inv"))
    т = текст_последнего(среда.tg)
    assert "Приглашения" in т and "Сотрудник 3" in т and "Всего: 1 · привязано: 1" in т
    кб = кнопки_из(разметка_последнего(среда.tg))
    assert ("Сотрудник 3 · ждёт открытия", f"iv:c:{'a' * 32}") in кб
    assert ("Пригласить", "iv:new") in кб and ("Привязанные · 1", "iv:b") in кб

    b.обработать_callback(нажатие(f"iv:c:{'a' * 32}"))
    т = текст_последнего(среда.tg)
    assert "Приглашение · Сотрудник 3" in т and "ждёт открытия" in т
    кб = кнопки_из(разметка_последнего(среда.tg))
    assert any(cb and cb.startswith("iv:re:") for _, cb in кб)
    assert ("Отозвать", f"iv:rv:{'a' * 32}") in кб

    cb_повтор = кнопка_по_префиксу(разметка_последнего(среда.tg), "iv:re:")
    среда.tg.очистить()
    b.обработать_callback(нажатие(cb_повтор))
    assert вызовы_платформы(п, "POST", "/api/bot/invites")[-1]["body"] == {"username": "user3"}
    assert "Приглашение отправлено" in текст_последнего(среда.tg)

    среда.tg.очистить()
    b.обработать_callback(нажатие(f"iv:rv:{'a' * 32}"))
    assert вызовы_платформы(п, "POST", f"/api/bot/invites/{'a' * 32}/revoke")
    assert "Приглашение отозвано" in текст_последнего(среда.tg)

    b.обработать_callback(нажатие("iv:b"))
    т = текст_последнего(среда.tg)
    assert "Привязанные · 1" in т and "Иван Петров" in т and "@u1" in т

    # не-админ не приглашает
    среда.привязать()
    среда.tg.очистить()
    b.обработать(сообщение("/invite user6"))
    assert "Недоступно" in текст_последнего(среда.tg)
    assert "user6" not in str([в["body"] for в in п.вызовы if в["path"] == "/api/bot/invites"])


# ── профиль, отвязка, ошибки, чаты ─────────────────────────────────────────────
def test_профиль_и_отвязка(среда):
    п = среда.платформа
    среда.привязать()
    b.обработать_callback(нажатие("profile"))
    т = текст_последнего(среда.tg)
    assert "Профиль" in т and "Иван Петров" in т and "ivan@firma.ru" in т
    assert "действует до 20.03.2027 (осталось 90 дн.)" in т
    b.обработать_callback(нажатие("unbind"))
    assert "Отвязать Telegram?" in текст_последнего(среда.tg)
    b.обработать_callback(нажатие("ub:y"))
    assert вызовы_платформы(п, "POST", "/api/bot/unbind")
    assert b.привязка("1") is None
    assert "Telegram отвязан" in текст_последнего(среда.tg)
    среда.tg.очистить()
    b.обработать_callback(нажатие("menu"))
    assert "ABOP · Telegram-бот" in текст_последнего(среда.tg)

    # 401 на unbind тоже считается отвязкой (токен уже недействителен)
    среда.привязать()
    п.ошибка_вызова = lambda m, p, t, s: (
        RuntimeError("платформа 401: привязка отозвана")
        if p == "/api/bot/unbind" else None)
    b.обработать_callback(нажатие("ub:y"))
    assert b.привязка("1") is None
    assert "Telegram отвязан" in текст_последнего(среда.tg)


def test_карточки_ошибок_и_401_снимает_привязку(среда):
    п = среда.платформа
    среда.привязать()
    п.ошибка_вызова = lambda m, p, t, s: (
        RuntimeError("платформа 500: сбой реестра") if p == "/api/inbox" else None)
    b.обработать_callback(нажатие("in:home"))
    т = текст_последнего(среда.tg)
    assert "Не получилось: Загрузка входящих" in т and "сбой реестра" in т
    кб = кнопки_из(разметка_последнего(среда.tg))
    assert ("Повторить", "in:home") in кб and ("Рабочий стол", "menu") in кб

    п.ошибка_вызова = lambda m, p, t, s: (
        RuntimeError("платформа 404: нет такой записи") if p == "/api/inbox" else None)
    среда.tg.очистить()
    b.обработать_callback(нажатие("in:home"))
    т = текст_последнего(среда.tg)
    assert "Не найдено" in т
    assert not any(cb == "in:home" for _, cb in кнопки_из(разметка_последнего(среда.tg)))

    п.ошибка_вызова = lambda m, p, t, s: (
        RuntimeError("таймаут: платформа не ответила вовремя") if p == "/api/inbox" else None)
    среда.tg.очистить()
    b.обработать_callback(нажатие("in:home"))
    assert "не ответила вовремя" in текст_последнего(среда.tg)

    п.ошибка_вызова = lambda m, p, t, s: (
        RuntimeError("платформа 401: токен отозван") if p == "/api/inbox" else None)
    среда.tg.очистить()
    b.обработать_callback(нажатие("in:home"))
    т = текст_последнего(среда.tg)
    assert "Доступ к боту больше не действует" in т
    assert b.привязка("1") is None


def test_сообщение_об_ошибке_при_отправке_решения_можно_повторить(среда):
    п = среда.платформа
    _данные_находок(п)
    среда.привязать()
    b.обработать_callback(нажатие("in:no:f-1"))
    п.ошибка_вызова = lambda m, p, t, s: (
        RuntimeError("платформа 503: перегрузка")
        if p.startswith("/api/registry/findings/f-1/decide") else None)
    среда.tg.очистить()
    b.обработать(сообщение("Причина отказа", mid=99))
    т = текст_последнего(среда.tg)
    assert "Не получилось: Отправка решения" in т
    assert ("Повторить", "rs:retry") in кнопки_из(разметка_последнего(среда.tg))
    вид, сд = b.состояние("1")
    assert вид == "reason" and сд["почему"] == "Причина отказа"

    п.ошибка_вызова = None
    среда.tg.очистить()
    b.обработать_callback(нажатие("rs:retry"))
    реш = вызовы_платформы(п, "POST", "/api/registry/findings/f-1/decide")[-1]
    assert реш["body"] == {"состояние": "отклонено", "почему": "Причина отказа"}
    assert "Находка отклонена" in текст_последнего(среда.tg)
    assert b.состояние("1")[0] == ""


def test_только_личный_чат_и_отмена(среда):
    b.обработать(сообщение("/start inv-x", чат="1", тип="group"))
    assert not среда.tg.вызовы
    b.обработать_callback(нажатие("menu", тип="group"))
    ответы = [kw for м, kw in среда.tg.вызовы if м == "answerCallbackQuery"]
    assert ответы and "личном чате" in ответы[-1]["text"]
    assert not any(м == "editMessageText" for м, _ in среда.tg.вызовы)

    среда.tg.очистить()
    b.обработать({**сообщение("привет"), "from": {"id": 1, "is_bot": True}})
    assert not среда.tg.вызовы

    среда.привязать()
    b.обработать_callback(нажатие("in:no:f-1")) if False else None
    _данные_находок(среда.платформа)
    b.обработать_callback(нажатие("in:no:f-1"))
    assert b.состояние("1")[0] == "reason"
    среда.tg.очистить()
    b.обработать(сообщение("/cancel"))
    assert "Действие отменено" in текст_последнего(среда.tg)
    assert b.состояние("1")[0] == ""


def test_неизвестное_и_устаревшая_кнопка(среда):
    среда.привязать()
    b.обработать(сообщение("просто текст"))
    assert "Не понял сообщение" in текст_последнего(среда.tg)
    среда.tg.очистить()
    b.обработать(сообщение("/unknowncmd"))
    assert "Не знаю такой команды" in текст_последнего(среда.tg)
    среда.tg.очистить()
    b.обработать_callback(нажатие("zzz:что-то"))
    т = текст_последнего(среда.tg)
    assert "Кнопка устарела" in т


def test_напоминание_о_онбординге_через_24_часа_один_раз(среда):
    среда.привязать(onboarding_done=False)
    b.обработать_callback(нажатие("ob:pwd"))          # один шаг пройден
    среда.tg.очистить()
    import time as _time
    сейчас = _time.time()
    assert b.напомнить_о_онбординге(сейчас + 23 * 3600) == 0
    assert not среда.tg.вызовы

    assert b.напомнить_о_онбординге(сейчас + 25 * 3600) == 1
    отпр = [kw for м, kw in среда.tg.вызовы if м == "sendMessage"]
    assert len(отпр) == 1 and отпр[0]["chat_id"] == "1"
    текст = отпр[0]["text"]
    assert "Настройка не закончена" in текст
    assert "Пароль" not in текст and "○ 2FA" in текст and "○ Уведомления" in текст
    кнопки = кнопки_из(отпр[0]["reply_markup"])
    assert ("Продолжить настройку", "ob:back") in кнопки
    assert ("Пропустить", "ob:skip") in кнопки
    patch = вызовы_платформы(среда.платформа, "PATCH", "/api/bot/me")[-1]
    assert patch["body"]["onboarding"]["reminded"] is True
    assert b.привязка("1")["onboarding"]["reminded"] is True

    среда.tg.очистить()
    assert b.напомнить_о_онбординге(сейчас + 48 * 3600) == 0
    assert not среда.tg.вызовы          # второе напоминание не уходит

    # завершённая настройка тоже не получает напоминания
    среда.платформа.bot_onboarding = {"done": True, "steps": {}}
    b.обновить_привязку("1", onboarding={"done": True, "steps": {}})
    assert b.напомнить_о_онбординге(сейчас + 72 * 3600) == 0


def test_напоминание_при_сбое_отправки_повторяется(среда, monkeypatch):
    среда.привязать(onboarding_done=False)
    среда.tg.очистить()
    import time as _time
    сейчас = _time.time() + 25 * 3600
    настоящий = среда.tg

    def tg_сбой(method, **kw):
        if method == "sendMessage":
            return {}
        return настоящий(method, **kw)

    monkeypatch.setattr(b, "tg", tg_сбой)
    assert b.напомнить_о_онбординге(сейчас) == 0
    assert b.привязка("1")["onboarding"].get("reminded") is not True

    monkeypatch.setattr(b, "tg", настоящий)
    среда.tg.очистить()
    assert b.напомнить_о_онбординге(сейчас) == 1
    assert len([м for м, _ in среда.tg.вызовы if м == "sendMessage"]) == 1


def test_срок_привязки_лестница_продление_и_истёкший_срок(среда):
    """Срок называет человек (G9): лестница после привязки, продление пока жива, истёк — новое приглашение."""
    п = среда.платформа
    среда.привязать()
    среда.tg.очистить()
    b.обработать_callback(нажатие("term"))
    т = текст_последнего(среда.tg)
    assert "Срок привязки" in т and "до 20.03.2027 (осталось 90 дн.)" in т
    assert [д for _, д in кнопки_из(разметка_последнего(среда.tg)) if д.startswith("term:")] == [
        "term:30", "term:90", "term:180", "term:365"]
    b.обработать_callback(нажатие("term:180"))
    пост = вызовы_платформы(п, "POST", "/api/bot/me/term")[-1]
    assert пост["body"] == {"term": {"days": 180}} and пост["token"] == ТОКЕН
    assert "Срок привязки: 180 дней" in текст_последнего(среда.tg)
    assert "до 18.06.2027 (осталось 180 дн.)" in текст_последнего(среда.tg)

    # срок уже вышел: 409 — привязка мертва и себя не оживит, человеком — новое приглашение
    п.ошибка_вызова = lambda m, p, t, s: (
        RuntimeError("платформа 409: срок привязки истёк") if p == "/api/bot/me/term" else None)
    b.обработать_callback(нажатие("term:90"))
    assert b.привязка("1") is None
    assert "Срок привязки истёк" in текст_последнего(среда.tg)

    # /срок — та же карточка; после свежей привязки бот сам спрашивает срок
    п.ошибка_вызова = None
    среда.привязать()
    среда.tg.очистить()
    b.обработать(сообщение("/срок"))
    assert "Срок привязки" in текст_последнего(среда.tg)
    среда.tg.очистить()
    b.обработать(сообщение(f"/start {п._invite}" if getattr(п, "_invite", None) else "/start inv-abc"))
    b.обработать(сообщение(ПАРОЛЬ))
    вопросы = [kw["text"] for м, kw in среда.tg.вызовы
               if м == "sendMessage" and "На какой срок привязать" in str(kw.get("text"))]
    assert len(вопросы) == 1
