"""Гейты прав и тень — шаг 1 плана (docs/ACCESS_RIGHTS_IMPL_PLAN.md §4).

Все проверки идут через одну точку `gate(имя, …)`: по эффекту субъекта считается новый вердикт,
по режиму гейта наружу отдаётся тот или другой:
  off      → старый вердикт (legacy): ничего не считается и не пишется;
  shadow   → новый вердикт только считается; при расхождении — строка `rights_shadow`, наружу — старый;
  enforce  → новый вердикт; отказ — с причиной (код вердикта) и записью в аудит прав (`gate_deny`).
Режимы — ключ `rightsGates` в app_config ({имя: {mode, since, by}}), читается на вызов (кэш 5 с);
меняет только admin (`POST /api/rights/gates/{имя}`, аудит `gate_switch`). В `enforce` гейт уходит
только после N чистых дней тени (ABOP_RIGHTS_SHADOW_DAYS, по умолчанию 7), назад — всегда; по слову
владельца — `{mode: enforce, force: true}` сразу, с пометкой `forced` в записи и аудите. Гейт
систем (G6) до шага 4 — только тень: его проверяет исполнитель прогона, а не запрос.
Эффект субъекта считает `prepare(u)` в `deps.user` — один раз на запрос, из кэша стора; дальше гейты
синхронны, их вызовы по коду остаются на месте. Эффект привязан к задаче запроса: воркер, фон и CLI
его не видят — там живёт legacy.
"""
from __future__ import annotations

import asyncio
import os
import time
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from ..tenancy import текущий
from . import resolver, store

GATES = {"level": "G1 · уровень", "dept": "G2 · область по отделу", "system": "G6 · системы в прогоне",
         # шаг 4 «Агенты»: гейты вне запроса — эффект инициатора считают сами (`run_allowed`, `run_gate`)
         "run_start": "G4 · создание прогона", "run": "G5 · исполнение прогона",
         "schedule": "G7 · расписания", "mcp": "G8 · клиент MCP",
         # шаг 6: allowlist моделей шлюза LLM (`llm_policy.разрешённые`) и прогона (`run_models_filter`);
         # решение и чтение находки реестра —
         # отдел записи (`deps.can_decide_family`); рабочие копии — отдел копии, список без «manager+ видит всё»
         "models": "G3 · модели (R-04)", "registry": "G11 · решения по реестру", "workspace": "G10 · воркспейс",
         # шаг 6: ключ LLM и токен канала выдаются только со сроком (лестница ≤365) — `term_gate`
         "keys": "G9 · ключи и токены"}
SHADOW_ONLY = ("system",)   # enforce этих гейтов приезжает со шагом 4 («Агенты»)
MODES = ("off", "shadow", "enforce")
KEY = "rightsGates"
TTL = 5.0             # кэш режимов, секунды: рубильник действует без перезапуска
DEDUPE = 600.0        # одна строка тени на (гейт, субъект, ресурс, вердикты) за 10 минут
PRUNE_DAYS = 30
SHADOW_DAYS = max(1, int(os.getenv("ABOP_RIGHTS_SHADOW_DAYS", "7")))

_cache: dict = {"ts": None, "raw": {}, "modes": {}}   # ts None — ещё не читали (не 0.0: на свежей машине monotonic мал)
_recent: dict = {}    # ключ строки тени → monotonic последней записи
_tasks: set = set()
_BIND: ContextVar = ContextVar("rights_bind", default=None)   # (задача запроса, цикл запроса, эффект)


@dataclass
class Decision:
    allow: bool
    verdict: resolver.Verdict | None   # None — гейт off или эффекта нет: живёт legacy


class NotClean(Exception):
    """В enforce пока нельзя: тень идёт меньше N дней или были расхождения. `why` — строки причины."""

    def __init__(self, *why: str):
        super().__init__("; ".join(why))
        self.why = [w for w in why if w]


# ── режимы ────────────────────────────────────────────────────────────────────────────────────

def _norm(raw) -> dict[str, str]:
    out = {}
    for name in GATES:
        v = raw.get(name) if isinstance(raw, dict) else None
        mode_ = v.get("mode") if isinstance(v, dict) else v
        out[name] = mode_ if mode_ in MODES else "off"
    return out


def reset_cache() -> None:
    _cache.update(ts=None, raw={}, modes={})
    _recent.clear()


async def raw_modes() -> dict:
    """Значение ключа из app_config (свежее) + прогретый кэш режимов."""
    now = time.monotonic()
    if _cache["ts"] is not None and now - _cache["ts"] < TTL:
        return _cache["raw"]
    from .. import admin_store
    raw = (await admin_store.all()).get(KEY) or {}
    raw = dict(raw) if isinstance(raw, dict) else {}
    _cache.update(ts=now, raw=raw, modes=_norm(raw))
    return raw


async def modes() -> dict[str, str]:
    return _norm(await raw_modes())


def mode(name: str) -> str:
    """Режим по последнему прочитанному состоянию — синхронно, для гейтов в горячем пути."""
    return _cache["modes"].get(name, "off")


async def set_mode(name: str, new: str, *, by: str, force: bool = False) -> dict:
    """Сменить режим гейта: в shadow и обратно — всегда; в enforce — только после N чистых дней
    тени (иначе NotClean). `force` — в enforce сразу, без чистых дней: только по слову владельца,
    в записи режима и аудите — `forced`. Гейт из SHADOW_ONLY силой не включается. Пишет app_config
    и аудит `gate_switch`, сбрасывает кэш режимов."""
    if name not in GATES:
        raise LookupError(f"гейт {name!r} не из {sorted(GATES)}")
    if new not in MODES:
        raise ValueError(f"режим {new!r} не из {MODES}")
    raw = dict(await raw_modes())
    old = raw.get(name) if isinstance(raw.get(name), dict) else {}
    was = old.get("mode") if old.get("mode") in MODES else "off"
    if was == new:                        # тот же режим — не событие: ни записи, ни аудита
        return {"mode": new, "was": was, "by": by, "since": old.get("since")}
    forced = False
    if new == "enforce":
        st = await clean_status(name, raw)
        if not st["ok"]:
            if not (force and name not in SHADOW_ONLY):
                raise NotClean(*st["why"])
            forced = True
    rec = {"mode": new, "by": by, "was": was}
    if forced:
        rec["forced"] = True
    if new != "off":
        # shadow → enforce держит начало тени: отчёт показывает ту же чистую полосу
        rec["since"] = old.get("since") if (new == "enforce" and was == "shadow" and old.get("since")) \
            else _now().isoformat()
    raw[name] = rec
    from .. import admin_store
    await admin_store.save(KEY, raw, editor=by)
    reset_cache()
    await store.audit(actor_sub=by, action="gate_switch", resource_kind="gate", resource_id=name,
                      before={"mode": was}, after={"mode": new, "forced": True} if forced else {"mode": new},
                      reason="сразу, без чистых дней тени — по слову владельца" if forced else None, gate=name)
    return rec


async def clean_status(name: str, raw: dict | None = None) -> dict:
    """Можно ли гейту в enforce: тень идёт ≥ N дней и с её начала нет расхождений."""
    raw = dict(raw) if raw is not None else await raw_modes()
    rec = raw.get(name) if isinstance(raw.get(name), dict) else {}
    why = ["только тень до шага 4 «Агенты»: системы в прогоне проверяет исполнитель прогона"] \
        if name in SHADOW_ONLY else []
    since = None
    if rec.get("since"):
        try:
            since = datetime.fromisoformat(str(rec["since"]))
        except ValueError:
            since = None
    if since is not None and since.tzinfo is None:
        since = since.replace(tzinfo=timezone.utc)
    days = (_now() - since).total_seconds() / 86400 if since else 0.0
    rows = await store.shadow_rows(gate=name, since=since) if since else []
    if since is None:
        why.append("гейт ещё не был в тени: сначала shadow")
    elif days < SHADOW_DAYS:
        why.append(f"тень идёт {days:.1f} дн. из {SHADOW_DAYS}")
    if rows:
        why.append(f"расхождений с начала тени: {len(rows)} (последнее — {rows[0]['code'] or '—'})")
    return {"ok": not why, "since": since, "days_in_shadow": round(days, 1), "diverged": len(rows), "why": why}


async def report() -> dict:
    """`GET /api/rights/gates`: по гейту — режим, расхождения за 7 и 30 дней, можно ли в enforce;
    плюс последние 20 расхождений с причинами. Здесь же уборка строк старше 30 дней (часовой
    sweeper — шаг 5)."""
    raw = dict(await raw_modes())
    now = _now()
    month = await store.shadow_rows(since=now - timedelta(days=30), limit=5000)
    out = []
    for name, title in GATES.items():
        rec = raw.get(name) if isinstance(raw.get(name), dict) else {}
        mine = [r for r in month if r["gate"] == name]
        st = await clean_status(name, raw)
        out.append({"name": name, "title": title, "mode": mode(name), "since": rec.get("since"),
                    "by": rec.get("by"),
                    "diverged_7": len([r for r in mine if r["ts"] >= now - timedelta(days=7)]),
                    "diverged_30": len(mine), "shadow_days": SHADOW_DAYS,
                    "days_in_shadow": st["days_in_shadow"], "can_enforce": st["ok"], "why": st["why"],
                    "forced": bool(rec.get("forced"))})
    pruned = await store.shadow_prune(days=PRUNE_DAYS)
    return {"gates": out, "recent": await store.shadow_rows(limit=20), "pruned": pruned}


# ── эффект запроса и точка гейта ─────────────────────────────────────────────────────────────

async def prepare(u: dict) -> dict:
    """Врезка `deps.user`: прочитать режимы и, если тень или enforce включены хоть где-то, — эффект
    субъекта этого запроса. `u` не меняет: Effect не сериализуется, а `/api/me` отдаёт его целиком."""
    if not u:
        return u
    eff = None
    try:
        if any(x != "off" for x in (await modes()).values()):
            dept = u.get("department")
            eff = await store.effective(kind="user", subject_id=str(u.get("sub") or u.get("name") or "dev"),
                                        dept_ids=[dept] if dept and dept != "*" else [],
                                        roles=u.get("roles") or [], base_level=u.get("level"))
    except Exception:  # noqa: BLE001 — тень не роняет запрос: без эффекта гейты живут legacy
        eff = None
    _BIND.set((asyncio.current_task(), asyncio.get_running_loop(), eff))
    return u


def effect():
    """Эффект субъекта текущего запроса или None. Контекст копируется и в дочерние задачи, и в потоки
    пула, поэтому эффект привязан к задаче, где его посчитали: воркер, фон и CLI его не видят — там
    живёт legacy. Синхронная ручка идёт в пуле потоков без текущей задачи — её контекст считаем своим."""
    b = _BIND.get()
    if b is None:
        return None
    try:
        if b[0] is not None and asyncio.current_task() is not b[0]:
            return None
    except RuntimeError:
        pass
    return b[2]


def gate(name: str, action: str, kind: str, res_id, legacy: bool, *, item=None) -> Decision:
    """Точка гейта: вердикт, которым живёт запрос. `legacy` — что сказал старый код."""
    if mode(name) == "off":
        return Decision(legacy, None)
    eff = effect()
    if eff is None:
        return Decision(legacy, None)
    v = resolver.check(eff, action, kind, res_id, item=item)
    return _decide(name, eff, legacy, v, action, kind, res_id)


def level_gate(minimum: str, legacy: bool, *, point: bool = False) -> Decision:
    """G1: уровень эффекта ≥ minimum (admin из Keycloak — высшая ступень лестницы)."""
    if mode("level") == "off":
        return Decision(legacy, None)
    eff = effect()
    if eff is None:
        return Decision(legacy, None)
    ok = resolver.LEVELS.index(eff.level) >= resolver.LEVELS.index(minimum)
    return _decide("level", eff, legacy, resolver.Verdict(ok, "ok" if ok else "no_grant", eff.why_level),
                   "allow", "role", minimum, point=point)


# ── G3 «модели» (шаг 6, R-04): allowlist вместо да/нет ───────────────────────────────────────────

MODELS_KEY = ("models", "")


def models_allow(eff) -> list[str] | None:
    """Allowlist моделей эффекта: None — без ограничений (admin, строка без списка), [] — ничего
    (нет строки, запрет — старое «пустой список = политики нет» сюда не переносится, §4), список —
    сужение (`scope.list`)."""
    if eff is None:
        return None
    e = eff.res.get(MODELS_KEY)
    if e is not None and e["action"] == "deny":
        return []
    if eff.admin:
        return None
    if e is None:
        return []
    lst = resolver._items(e.get("scope") or {})
    return list(lst) if lst is not None else None


def models_diff(legacy: list[str] | None, new: list[str] | None) -> list[tuple[str, bool, bool]]:
    """Расхождения allowlist: `(ресурс строки, старый вердикт, новый)` — по модели, когда сравниваемы
    два списка; «всё» (None) с одной стороны — одна строка «-» (какие модели старая политика не знает)."""
    if legacy is None and new is None:
        return []
    if legacy is None:
        return [("-", True, False)]
    if new is None:
        return [("-", False, True)]
    ушло = [(m, True, False) for m in sorted(set(legacy) - set(new))]
    return ушло + [(m, False, True) for m in sorted(set(new) - set(legacy))]


def models_gate(legacy: list[str] | None, *, eff=None) -> list[str] | None:
    """G3: allowlist моделей, которым живёт вызов. `legacy` — старая политика (`llm_policy`, глобал ∩
    роль ∩ отдел ∩ ключ); off или эффекта нет (воркер, CLI, внешний ключ без владельца) — она же;
    тень — строка на каждое расхождение и наружу старая; enforce — новый список, отказ (модель была
    разрешена, теперь нет) — в аудит `gate_deny` по модели."""
    if mode("models") == "off" or eff is None:
        return legacy
    new = models_allow(eff)
    for res_id, was, now in models_diff(legacy, new):
        # по модели вердикт и код берёт резолвер (narrowed_out, denied, no_grant); строка «-» —
        # сужение против «всё» (старая политика не знала моделей по именам)
        v = resolver.check(eff, "allow", *MODELS_KEY, item=None if res_id == "-" else res_id)
        if v.allow != now:
            v = resolver.Verdict(now, "narrowed_out" if not now else "ok", v.why)
        _decide("models", eff, was, v, "allow", "models", res_id)
    return new if mode("models") == "enforce" else legacy


async def run_models_filter(started_by_sub: str) -> Callable[[list[str]], list[str]] | None:
    """G3 в воркере прогонов: фильтр каскада на один прогон (`run_exec.execute_agent_run` заводит, clients
    применяет к готовой цепи каждого вызова — навыки, арбитр, семантический выбор). У прогона прежде
    модельной политики не было — legacy «все модели»: тень пишет строку на модель вне allowlist и цепь не
    трогает, enforce убирает её из цепи; строка и аудит `gate_deny` — по разу на модель за прогон, вымершая
    цепь — отказ вызова в clients. Гейт off, инициатора нет или ограничений нет (admin, строка без списка) —
    None: вызовы как прежде."""
    if (await modes()).get("models", "off") == "off":
        return None
    eff = await subject_effect(started_by_sub)
    if eff is None:
        return None
    new = models_allow(eff)
    if new is None:
        return None
    дозволены = set(new)
    виденные: set[str] = set()

    def фильтр(цепь: list[str]) -> list[str]:
        итог = []
        for m in цепь:
            if m in дозволены:
                итог.append(m)
                continue
            if m not in виденные:
                виденные.add(m)
                v = resolver.check(eff, "allow", *MODELS_KEY, item=m)
                if v.allow:                          # вердикт и код берёт резолвер (narrowed_out, denied, no_grant)
                    v = resolver.Verdict(False, "narrowed_out", v.why)
                _decide("models", eff, True, v, "allow", "models", m)
            if mode("models") != "enforce":
                итог.append(m)
        return итог

    return фильтр


# ── G9 «ключи» (шаг 6): срок выдачи обязателен ───────────────────────────────────────────────────

def term_gate(kind: str, res_id: str = "", *, eff=None) -> bool:
    """Выдача без срока (ключ LLM, токен канала): True — отказать, 422 `term_required`. Срока прежде не было
    вовсе — legacy всегда «выдать», тень пишет каждую выдачу без срока (`term_required`), enforce — отказ
    и строка аудита `gate_deny`. Эффекта нет (стор не готов) — в enforce всё равно отказ: срок обязателен
    всем, эффект нужен лишь для строки. Сам срок разбирает `terms.parse`: его ошибки — 422 в любом режиме."""
    m = mode("keys")
    if m == "off":
        return False
    eff = eff if eff is not None else effect()      # обмен кода зовёт бот: эффект — владельца кода
    if eff is not None:
        _decide("keys", eff, True, resolver.Verdict(False, "term_required", "срок обязателен"),
                "issue", kind, res_id)
    return m == "enforce"


def observe(name: str, action: str, kind: str, res_id, legacy: bool) -> None:
    """Тень без enforce: вердикт наружу никогда не меняется (G6 до шага 4 — исполнителя прогона
    меняет он, пока только считаем расхождения)."""
    if mode(name) != "shadow":
        return
    eff = effect()
    if eff is None:
        return
    v = resolver.check(eff, action, kind, res_id)
    if v.allow != legacy:
        _shadow(name, eff, legacy, v, action, kind, res_id)


# ── гейты вне запроса (шаг 4 «Агенты»): воркер, расписание, headless-клиент ─────────────────────

def _no_one() -> resolver.Effect:
    """Субъект «никто»: у прогона нет инициатора (пустой sub). Эффект пустой — чтобы отказ лёг в тень
    и аудит с теми же полями, что у прочих строк."""
    return resolver.Effect(tenant=текущий(), kind="user", subject_id="", level="analyst", roles=[],
                           depts=[], res={}, revision=None)


async def subject_effect(sub: str):
    """Эффект инициатора прогона вне запроса: человек по sub — роли и отдел из Keycloak, тот же
    расчёт, что `prepare` в `deps.user`. Выключен в realm, исчез или sub пуст — None: живёт legacy
    (в enforce гейты шага 4 это отказ — прогон без sub невозможен)."""
    sb = str(sub or "").strip()
    if not sb:
        return None
    from . import subjects
    try:
        rec = await subjects.user(sb)
    except Exception:  # noqa: BLE001 — тень и воркер не падают от дышащего IdP: эффекта нет
        return None
    if not rec or not rec.get("enabled", True):
        return None
    dept = rec.get("dept_id") or ""
    return await store.effective(kind="user", subject_id=rec["id"], dept_ids=[dept] if dept and dept != "*" else [],
                                 roles=rec.get("roles") or [], base_level=rec.get("level"))


async def run_allowed(name: str, started_by_sub: str, agent: dict) -> Decision:
    """G4 (ручка запуска) и G5 (воркер): инициатор вправе запустить агента — он в отделе агента
    или admin; личный агент (без семьи) — только его владелец. Эффект считается здесь, на момент
    вызова: решению очереди воркер не доверяет. Сегодня проверки нет — legacy всегда allow;
    в тени расхождение пишется строкой, в enforce — отказ с причиной."""
    if (await modes()).get(name, "off") == "off":
        return Decision(True, None)
    fam = str(agent.get("family") or "").strip()
    res_id = fam if fam and fam != "*" else "-"
    eff = await subject_effect(started_by_sub)
    if eff is None:
        eff = _no_one()
        v = resolver.Verdict(False, "no_grant", [{"source": "none", "why": "у прогона нет инициатора (sub)"}])
    elif res_id == "-":
        own = str(agent.get("created_by_sub") or "")
        ok = eff.admin or (own != "" and own == eff.subject_id)
        v = resolver.Verdict(ok, "ok" if ok else "no_grant",
                            [{"source": "owner", "owner": own}] if ok else [{"source": "none", "why": "не владелец"}])
    else:
        v = resolver.check(eff, "run", resolver.DEPT, res_id)
    return _decide(name, eff, True, v, "run", "dept", res_id)


async def run_gate(name: str, started_by_sub: str, legacy: bool, action: str, kind: str, res_id,
                   *, item=None) -> Decision:
    """Гейт вне запроса по готовому правилу резолвера — та же лестница режимов, что у `gate`:
    shadow — строка при расхождении и прежний ответ, enforce — вердикт."""
    if (await modes()).get(name, "off") == "off":
        return Decision(legacy, None)
    eff = await subject_effect(started_by_sub)
    if eff is None:
        eff = _no_one()
        v = resolver.Verdict(False, "no_grant", [{"source": "none", "why": "у прогона нет инициатора (sub)"}])
    else:
        v = resolver.check(eff, action, kind, res_id, item=item)
    return _decide(name, eff, legacy, v, action, kind, res_id)


async def service_effect(rec: dict | None):
    """Эффект headless-клиента MCP (G8) по его записи в realm (`subjects.services`): отдел и уровень —
    атрибуты сервис-аккаунта, строки — как у всех, а звеном — создатель: у клиента не бывает того,
    чего нет у создателя, и уровень не выше его. Клиент не бывает суперпользователем: роль admin
    (клиенты до 19.12 получали роли создателя целиком) читается как support. Нет записи, выключен,
    срок прошёл, нет отдела или создателя — None: в enforce это отказ (клиент без владельца ничего
    не может), в тени — строка расхождения."""
    if not rec or not rec.get("enabled", True):
        return None
    until = str(rec.get("until") or "")
    if until and until < date.today().isoformat():      # та же дата, которой считался срок при заведении
        return None
    dept = str(rec.get("dept_id") or "")
    if not dept or dept == "*":
        return None
    owner = await subject_effect(str(rec.get("created_by_sub") or "")) if rec.get("created_by_sub") else None
    if owner is None:
        return None
    lv = rec.get("level") if rec.get("level") in resolver.LEVELS else "analyst"
    lv = resolver.LEVELS[min(resolver.LEVELS.index(lv), len(resolver.LEVELS) - 2)]
    eff = await store.effective(kind=resolver.SERVICE, subject_id=str(rec.get("id") or ""),
                                dept_ids=[dept], roles=[lv], base_level=lv, owner=owner)
    if not owner.admin and resolver.LEVELS.index(eff.level) > resolver.LEVELS.index(owner.level):
        eff.level = owner.level          # строки клиента не поднимают его выше создателя
    return eff


async def caller_effect(u: dict):
    """Эффект того, кто зовёт MCP-шлюз вне HTTP-зависимостей (G8; `mcp_server` разбирает токен сам,
    `deps.user` не проходит): клиент — по записи в realm (`service_effect`), человек — тот же расчёт,
    что `prepare`. Считается на каждый вызов, не на сессию: отзыв виден открытой сессией сразу."""
    from . import subjects
    if (u or {}).get("service"):
        return await service_effect(await subjects.service(str(u.get("sub") or "")))
    dept = (u or {}).get("department")
    try:
        return await store.effective(kind="user", subject_id=str(u.get("sub") or u.get("name") or "dev"),
                                     dept_ids=[dept] if dept and dept != "*" else [],
                                     roles=u.get("roles") or [], base_level=u.get("level"))
    except Exception:  # noqa: BLE001 — без эффекта enforce отвечает отказом, тень живёт legacy
        return None


def effect_gate(name: str, eff, action: str, kind: str, res_id, legacy: bool, *, item=None,
                audit: bool = True) -> Decision:
    """Гейт по готовому эффекту вне запроса (`caller_effect`): та же лестница режимов, что у `gate`.
    Эффекта нет (субъект без владельца, стор не готов) — в enforce отказ `no_grant` с причиной.
    `audit=False` — перечисление (витрина шлюза): отказ строкой не пишется, только вердикт."""
    if mode(name) == "off":
        return Decision(legacy, None)
    if eff is None:
        eff = _no_one()
        v = resolver.Verdict(False, "no_grant", [{"source": "none", "why": "у вызывающего нет эффекта прав"}])
    else:
        v = resolver.check(eff, action, kind, res_id, item=item)
    return _decide(name, eff, legacy, v, action, kind, res_id, audit=audit)


def _decide(name: str, eff, legacy: bool, v: resolver.Verdict, action: str, kind: str, res_id,
            *, point: bool = False, audit: bool = True) -> Decision:
    """Вердикт по режиму. `point` — точка принуждения (`require_level`): в enforce отказ пишется
    в аудит всегда; предикаты и фильтры — только если новый вердикт изменил ответ. В тени наружу
    уходит ровно прежний ответ — без кода гейта в тексте отказа."""
    m = mode(name)
    if m == "shadow":
        if v.allow != legacy:
            _shadow(name, eff, legacy, v, action, kind, res_id)
        return Decision(legacy, None)
    if audit and not v.allow and (point or legacy):
        _spawn(store.audit(eff.tenant, actor_sub=eff.subject_id, action="gate_deny", subject_kind=eff.kind,
                           subject_id=eff.subject_id, resource_kind=kind, resource_id=str(res_id),
                           before={"legacy": legacy}, after={"allow": False, "code": v.code},
                           reason=v.code, gate=name))
    return Decision(v.allow, v)


def _shadow(name, eff, legacy: bool, v: resolver.Verdict, action: str, kind: str, res_id) -> None:
    key = (eff.tenant, name, eff.subject_id, kind, str(res_id), legacy, v.allow, v.code)
    now = time.monotonic()
    # небывший ключ — не дубль: сравнение с 0 гасило всю тень на машине, живущей меньше 10 минут (CI)
    last = _recent.get(key)
    if last is not None and now - last < DEDUPE:
        return
    _recent[key] = now
    if len(_recent) > 20000:
        for k in [k for k, ts in _recent.items() if now - ts >= DEDUPE]:
            _recent.pop(k, None)
    _spawn(store.shadow_add(eff.tenant, gate=name, subject_kind=eff.kind, subject_id=eff.subject_id,
                            dept_id=(eff.depts[0] if eff.depts else None), resource_kind=kind,
                            resource_id=str(res_id), action=action, legacy=legacy, verdict=v.allow,
                            code=v.code, revision=eff.revision))


def _spawn(coro) -> None:
    """Записать не дожидаясь: гейт не должен ждать базы. Задачу создаём в цикле запроса — синхронная
    ручка идёт в пуле потоков, своего цикла там нет. Ссылку держим: задачу без ссылки сборщик
    может убрать до выполнения. Вне запроса (воркер, расписание — шаг 4) привязки нет: берём
    текущий цикл."""
    bind = _BIND.get()
    loop = bind[1] if bind else None
    if loop is None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None

    def start():
        t = loop.create_task(coro)
        _tasks.add(t)
        t.add_done_callback(_tasks.discard)

    try:
        here = asyncio.get_running_loop()
    except RuntimeError:
        here = None                        # синхронная ручка в пуле потоков
    if loop is here:
        start()
    elif not loop.is_closed():
        loop.call_soon_threadsafe(start)
    else:
        coro.close()


def _now() -> datetime:
    return datetime.now(timezone.utc)
