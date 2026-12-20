"""Резолвер прав — чистые функции над строками `rights_grants`, без I/O (план прав, §3.3).

Слои сверху вниз: org → dept (потолок отдела) → role@отдел → субъект; «нет строки = наследует
верхний слой». Строки двух верхних слоёв только сужают заданное выше (строка `dept` + вид `role` —
высший уровень, который отдел вправе дать). Строки двух нижних задают действие в пределах потолка:
`allow`/`read`/`write`/`confirm` задаёт действие, `narrow` = `scope.list ∩` родительский список
(пустой список = явный запрет), `deny` = ∅ и ниже не поднимается. Строка субъекта выше потолка
отдела не действует и помечается `exceeds_ceiling` — в `why` записи и в списке `skipped` эффекта.

Действующая строка: `state = active` и (`never` или `till ≥ сегодня`) — резолвер не ждёт уборщика.
`admin` из Keycloak — суперпользователь: все проверки разрешены, кроме явного `deny`; строками
`admin` не выдаётся. Суперпользователь — только admin: сквозной доступ support — строками org
(миграция, шаг 2). Отдел `*` из старой идентичности считается «без отдела».

Строка на входе — словарь с ключами колонок `rights_grants` (как отдаёт стор). Эффект считается
неизменяемым: гейты и `deps.user()` получают готовый через `store.effective()`.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, datetime

from ..deps import _role_level

LEVELS = ("analyst", "manager", "support", "admin")  # по возрастанию, как deps._LEVELS
GRANT_ACTIONS = ("allow", "read", "write", "confirm")
CODES = ("ok", "no_grant", "denied", "narrowed_out", "ceiling", "no_dept", "not_ready")
_RANK = {"allow": 1, "read": 1, "write": 2, "confirm": 3}

ORG, DEPT, ROLE, AGENT = "org", "dept", "role", "agent"
SERVICE = "service"   # headless-клиент MCP: сервис-аккаунт, звено цепочки — создатель (шаг 4 прав, G8)
DEPT_SCOPED = ("dept", "system", "tool")  # виды, живущие в отделе: без отдела проверка даёт no_dept


@dataclass
class Verdict:
    allow: bool
    code: str  # из CODES
    why: list = field(default_factory=list)


@dataclass
class Effect:
    tenant: str | None
    kind: str
    subject_id: str
    level: str
    roles: list
    depts: list
    res: dict                                   # (вид, id) → {action, scope, why}
    revision: int | None                        # None = стор не готов, check даёт not_ready
    admin: bool = False                         # admin из Keycloak — суперпользователь
    ceiling: str | None = None                  # потолок уровня субъекта (нет строк — None)
    why_level: list = field(default_factory=list)
    skipped: list = field(default_factory=list)  # строки, которые не действуют: reason ∈ why
    key: tuple | None = None                    # ключ кэша, заполняет стор


@dataclass
class _E:
    rank: int
    action: str
    scope: dict            # списки (list, ops): [] = явный запрет сужением
    why: list
    deny: bool = False

    def copy(self) -> _E:
        return _E(self.rank, self.action, {k: (list(v) if isinstance(v, list) else v) for k, v in self.scope.items()},
                  list(self.why), self.deny)


def _till(r: dict) -> str | None:
    v = r.get("till")
    return v.isoformat() if hasattr(v, "isoformat") else (str(v)[:10] if v else None)


def _active(r: dict, today: date) -> bool:
    if r.get("state") not in (None, "active"):
        return False
    if r.get("never"):
        return True
    v = r.get("till")
    if v is None:
        return False
    if not hasattr(v, "isoformat"):
        try:
            v = date.fromisoformat(str(v)[:10])
        except ValueError:
            return False
    return (v.date() if isinstance(v, datetime) else v) >= today


def _scope(r: dict) -> dict:
    sc = r.get("scope")
    if isinstance(sc, str):
        try:
            sc = json.loads(sc or "{}")
        except ValueError:
            sc = None
    return dict(sc) if isinstance(sc, dict) else {}


def _items(scope: dict, name: str = "list") -> list | None:
    v = scope.get(name)
    return list(v) if isinstance(v, (list, tuple)) else None


def _lv(name) -> int | None:
    return LEVELS.index(name) if name in LEVELS else None


def _is_level_row(r: dict) -> bool:
    return r.get("resource_kind") == ROLE and r.get("action") in GRANT_ACTIONS and _lv(r.get("resource_id")) is not None


def _order(r: dict) -> tuple:
    return (str(r.get("granted_at") or ""), str(r.get("id") or ""))


def _why(r: dict, layer: str, **flags) -> dict:
    return {"grant_id": r.get("id"), "layer": layer, "source": r.get("source"),
            "till": None if r.get("never") else _till(r), **flags}


def _skip(r: dict, layer: str, reason: str) -> dict:
    return {**_why(r, layer), "reason": reason, "subject_kind": r.get("subject_kind"),
            "resource_kind": r.get("resource_kind"), "resource_id": r.get("resource_id")}


def _restrict_scope(parent: dict | None, child: dict) -> dict:
    """Scope строки, суженной сверху: списки — пересечение, числа — минимум, прочее — из строки."""
    if not parent:
        return dict(child)
    out = dict(child)
    for k, v in parent.items():
        if k not in out:
            out[k] = list(v) if isinstance(v, list) else v
        elif isinstance(v, list) and isinstance(out[k], list):
            out[k] = [x for x in out[k] if x in v]
        elif isinstance(v, (int, float)) and not isinstance(v, bool) \
                and isinstance(out[k], (int, float)) and not isinstance(out[k], bool):
            out[k] = min(out[k], v)
    return out


def _union_scope(a: dict, b: dict) -> dict:
    """Объединение по отделам субъекта: списки — объединение, числа — максимум."""
    out = dict(a)
    for k, v in b.items():
        if k not in out:
            out[k] = list(v) if isinstance(v, list) else v
        elif isinstance(v, list) and isinstance(out[k], list):
            out[k] = out[k] + [x for x in v if x not in out[k]]
        elif isinstance(v, (int, float)) and not isinstance(v, bool) \
                and isinstance(out[k], (int, float)) and not isinstance(out[k], bool):
            out[k] = max(out[k], v)
    return out


def _merge_why(a: list, b: list) -> list:
    seen = {(w.get("grant_id"), w.get("layer")) for w in a}
    return a + [w for w in b if (w.get("grant_id"), w.get("layer")) not in seen]


def _narrow_scope(parent: dict, sc: dict) -> dict:
    """`narrow`: каждый список строки — пересечение со списком выше; в строке нет ни одного списка —
    это сужение до пустого (явный запрет)."""
    if not any(isinstance(v, list) for v in sc.values()):
        sc = {"list": []}
    out = dict(parent)
    for k, v in sc.items():
        pv = parent.get(k)
        out[k] = [x for x in v if not isinstance(pv, list) or x in pv] if isinstance(v, list) else v
    return out


def _empty(scope: dict) -> bool:
    """Сужение до пустого списка — явный запрет, ниже не поднимается."""
    return any(isinstance(v, list) and not v for v in scope.values())


def _ceiling(m: dict, r: dict, layer: str, skipped: list) -> None:
    """Строка слоя потолка (org, dept): сужает заданное выше, выше не поднимается."""
    key = (r.get("resource_kind"), r.get("resource_id"))
    e = m.get(key)
    if r.get("action") == "deny":
        m[key] = _E(0, "deny", {}, (e.why if e else []) + [_why(r, layer)], deny=True)
        return
    if e is not None and e.deny:
        skipped.append(_skip(r, layer, "lift_denied"))
        return
    sc = _scope(r)
    if r.get("action") == "narrow":
        if e is None:
            skipped.append(_skip(r, layer, "no_parent"))
            return
        e.scope = _narrow_scope(e.scope, sc)
    else:
        if e is None:
            m[key] = _E(_RANK[r["action"]], r["action"], sc, [_why(r, layer)])
            return
        if _RANK[r["action"]] < e.rank:
            e.rank, e.action = _RANK[r["action"]], r["action"]
        e.scope = _restrict_scope(e.scope, sc)
    e.why.append(_why(r, layer))


def _grant(cur: dict, ceiling: dict, r: dict, layer: str, skipped: list) -> None:
    """Строка надбавки (role@отдел, субъект, агент): задаёт действие в пределах потолка."""
    key = (r.get("resource_kind"), r.get("resource_id"))
    e = cur.get(key)
    c = ceiling.get(key)
    if r.get("action") == "deny":
        base = e or c
        cur[key] = _E(0, "deny", {}, list(base.why) if base else [], deny=True)
        cur[key].why.append(_why(r, layer))
        return
    if e is not None and (e.deny or _empty(e.scope)):
        skipped.append(_skip(r, layer, "lift_denied"))  # deny или сужение до пустого — ниже не поднимается
        return
    if c is None or c.deny:
        skipped.append(_skip(r, layer, "lift_denied" if c is not None else "exceeds_ceiling"))
        return
    if r.get("action") == "narrow":
        base = e or c
        cur[key] = _E(base.rank, base.action, _narrow_scope(base.scope, _scope(r)), base.why + [_why(r, layer)])
        return
    if _RANK[r["action"]] > c.rank:
        skipped.append(_skip(r, layer, "exceeds_ceiling"))
        return
    cur[key] = _E(_RANK[r["action"]], r["action"], _restrict_scope(c.scope, _scope(r)), c.why + [_why(r, layer)])


def _union(a: dict, b: dict) -> None:
    """Объединить карту отдела b в a (субъект с несколькими отделами)."""
    for k, e in b.items():
        x = a.get(k)
        if x is None:
            a[k] = e.copy()
            continue
        if x.deny or e.deny:  # отказ одного отдела не перебивается разрешением другого
            x.deny, x.rank, x.action = True, 0, "deny"
        else:
            if e.rank > x.rank:
                x.rank, x.action = e.rank, e.action
            x.scope = _union_scope(x.scope, e.scope)
        x.why = _merge_why(x.why, e.why)


def effective(grants, *, kind: str, subject_id: str, dept_ids=(), roles=(), base_level=None,
              owner: Effect | None = None, tenant: str | None = None, today: date | None = None,
              revision: int | None = 0) -> Effect:
    """Эффект субъекта по действующим строкам: {level, roles, depts, res, revision}.

    `kind` — user | agent | service; `dept_ids`/`roles` — из токена (у агента — отдел и роли
    владельца из версии агента; у сервисного аккаунта — атрибуты пользователя в realm);
    `base_level` — уровень токена (нет — по `roles`); `owner` — эффект владельца агента или
    создателя сервисного аккаунта (звено цепочки: у агента и у клиента не бывает того, чего нет
    у владельца).
    """
    today = today or date.today()
    own = [d for d in dict.fromkeys(str(d) for d in (dept_ids or ())) if d and d != "*"]
    token_roles = sorted({str(x) for x in (roles or ()) if x})
    base = base_level or _role_level(token_roles)
    admin = base == "admin"
    rows = [r for r in (grants or ()) if _active(r, today)
            and (tenant is None or r.get("tenant") in (None, tenant))]
    org = sorted((r for r in rows if r.get("subject_kind") == ORG), key=_order)
    subj = sorted((r for r in rows if r.get("subject_kind") == kind and r.get("subject_id") == subject_id), key=_order)
    dept_rows: dict = {}
    for r in rows:
        if r.get("subject_kind") == DEPT:
            dept_rows.setdefault(r.get("subject_id"), []).append(r)
    for v in dept_rows.values():
        v.sort(key=_order)
    skipped: list = []

    # 1. Отделы: свои — из токена (кадры, строкой не отбираются); «другой отдел» — строка вида dept
    #    на субъекте. Отказ снимает только добавленный строкой отдел.
    depts = list(own)
    dept_grants: dict = {}
    for r in subj:
        if r.get("resource_kind") != DEPT:
            continue
        d = r.get("resource_id")
        if r.get("action") == "deny":
            if d in dept_grants:
                depts.remove(d)
                dept_grants.pop(d)
            continue
        if r.get("action") == "narrow" or not d:
            continue
        if d not in depts:
            depts.append(d)
        dept_grants[d] = r

    def _ceiling_now() -> int | None:
        lv = [_lv(r["resource_id"]) for r in org if _is_level_row(r)]
        for d in depts:
            lv += [_lv(r["resource_id"]) for r in dept_rows.get(d, ()) if _is_level_row(r)]
        return max(lv) if lv else None

    # 2. Доп. роли и уровень: строки вида role на субъекте, затем роль@отдел. Уровневая строка
    #    действует в пределах потолка, admin строками не выдаётся; роль с dept_id в другом
    #    отделе даёт доступ к данным этого отдела по этой роли (отдел добавляется только
    #    действующей строкой — иначе строка сама себе поднимала бы потолок).
    eff_roles = set(token_roles)
    why_level: list = []
    cur_lv = _lv(base)
    role_rows = [r for r in subj if r.get("resource_kind") == ROLE and r.get("action") in GRANT_ACTIONS]
    for r in role_rows:  # роль вне лестницы в другом отделе — просто доп. роль, отдел входит
        d = r.get("dept_id")
        if d and _lv(r.get("resource_id")) is None and d not in depts:
            depts.append(d)

    def _role_layer() -> list:
        return sorted((r for r in rows if r.get("subject_kind") == ROLE and r.get("subject_id") in eff_roles
                       and (not r.get("dept_id") or r["dept_id"] in depts)), key=_order)

    for layer, sel in ((kind, role_rows), (ROLE, None)):
        if sel is None:  # роль@отдел — с учётом ролей, добавленных строками субъекта
            sel = [r for r in _role_layer() if r.get("resource_kind") == ROLE and r.get("action") in GRANT_ACTIONS]
        for r in sel:
            name, l = r.get("resource_id"), _lv(r.get("resource_id"))
            if l is None:  # роль вне лестницы (auditor, …) — просто доп. роль
                eff_roles.add(name)
                continue
            if l == len(LEVELS) - 1:
                skipped.append(_skip(r, layer, "admin_by_row"))
                continue
            c = _ceiling_now()
            if c is not None and l > c:
                skipped.append(_skip(r, layer, "exceeds_ceiling"))
                continue
            eff_roles.add(name)
            why_level.append(_why(r, layer))
            cur_lv = max(cur_lv, l)
            d = r.get("dept_id")
            if d and d not in depts:
                depts.append(d)
    role_layer = _role_layer()
    why_level.sort(key=lambda w: 0 if w.get("layer") == ROLE else 1)  # сверху вниз: роль@отдел, затем субъект
    ceiling = _ceiling_now()
    if admin:
        level, why_level = "admin", [{"source": "token", "level": base}]
    else:
        clipped = min(cur_lv, ceiling) if ceiling is not None else cur_lv
        why_level = [{"source": "token", "level": base, "clipped": clipped < _lv(base)}] + why_level
        level = LEVELS[clipped]

    # 3. Потолок ресурсов: org → каждый отдел наследует org и сужает; отделы объединяются.
    org_map: dict = {}
    for r in org:
        if r.get("resource_kind") != ROLE:
            _ceiling(org_map, r, ORG, skipped)
    ceil_map: dict = {}
    if not depts:  # без отдела — только org
        ceil_map = {k: e.copy() for k, e in org_map.items()}
    for d in depts:  # отдел без строк наследует org целиком
        m = {k: e.copy() for k, e in org_map.items()}
        for r in dept_rows.get(d, ()):
            if r.get("resource_kind") != ROLE:
                _ceiling(m, r, DEPT, skipped)
        _union(ceil_map, m)

    # 4. Надбавки в пределах потолка: роль@отдел, затем субъект. У агента и у сервисного аккаунта
    #    между потолком и своими строками стоит владелец (создатель): не бывает того, чего нет у него.
    #    Владелец-admin не сужает: у него есть всё, хотя его карта `res` держит только строки org
    #    (область «*» — без отдела).
    cur = {k: e.copy() for k, e in ceil_map.items()}
    for r in role_layer:
        if r.get("resource_kind") not in (ROLE, DEPT):
            _grant(cur, ceil_map, r, ROLE, skipped)
    own_ceiling = ceil_map
    if kind in (AGENT, SERVICE) and owner is not None and not owner.admin:
        for k in list(cur):
            o = owner.res.get(k)
            if o is None or o.get("action") == "deny":
                cur.pop(k)
                continue
            e = cur[k]
            if _RANK.get(o.get("action"), 1) < e.rank:
                e.rank, e.action = _RANK.get(o.get("action"), 1), o["action"]
            e.scope = _restrict_scope(o.get("scope") or {}, e.scope)
            e.why.append({"layer": "owner", "grant_id": None, "source": "owner"})
        own_ceiling = {k: e.copy() for k, e in cur.items()}
    for r in subj:
        rk = r.get("resource_kind")
        if rk == ROLE:
            continue
        if rk == DEPT:
            d = r.get("resource_id")
            if r.get("action") == "deny":
                cur.pop((DEPT, d), None)
            elif r is dept_grants.get(d):
                cur[(DEPT, d)] = _E(_RANK[r["action"]], r["action"], _scope(r), [_why(r, kind)])
            continue
        _grant(cur, own_ceiling, r, kind, skipped)

    # 5. Строка выше потолка — пометить в why самой записи (панель «Почему есть доступ»).
    unique, seen = [], set()
    for s in skipped:
        mark = (s.get("grant_id"), s.get("reason"))
        if mark in seen:
            continue
        seen.add(mark)
        unique.append(s)
        k = (s.get("resource_kind"), s.get("resource_id"))
        if s.get("reason") == "exceeds_ceiling" and k in cur:
            cur[k].why.append({"grant_id": s.get("grant_id"), "layer": s.get("layer"), "exceeds_ceiling": True})
    skipped = unique
    res = {k: {"action": e.action, "scope": dict(e.scope), "why": e.why} for k, e in sorted(cur.items())}
    return Effect(tenant=tenant, kind=kind, subject_id=subject_id, level=level, roles=sorted(eff_roles),
                  depts=depts, res=res, revision=revision, admin=admin,
                  ceiling=LEVELS[ceiling] if ceiling is not None else None,
                  why_level=why_level, skipped=skipped)


def check(eff: Effect | None, action: str, kind: str, res_id, item=None, field_name: str = "list") -> Verdict:
    """Вердикт по эффекту: allow, код (`ok | no_grant | denied | narrowed_out | ceiling | no_dept |
    not_ready`) и `why`. `item` — элемент списка сужения (модель, операция инструмента) в ключе
    scope `field_name`.
    """
    if eff is None or eff.revision is None:
        return Verdict(False, "not_ready")
    token = [{"source": "token", "level": eff.level}]
    if kind == DEPT:
        if res_id in eff.depts:
            e = eff.res.get((DEPT, res_id))
            if e is not None and e["action"] == "deny":
                return Verdict(False, "denied", e["why"])
            return Verdict(True, "ok", e["why"] if e else token)
        return Verdict(eff.admin, "ok" if eff.admin else "no_dept", token if eff.admin else [])
    if kind == ROLE:
        return Verdict(res_id in eff.roles or eff.admin, "ok" if (res_id in eff.roles or eff.admin) else "no_grant",
                       [{"source": "token", "role": res_id}] if res_id in eff.roles else token)
    e = eff.res.get((kind, res_id))
    if e is not None and e["action"] == "deny":
        return Verdict(False, "denied", e["why"])
    if eff.admin:
        return Verdict(True, "ok", token)
    if e is None:
        over = [s for s in eff.skipped if s.get("reason") == "exceeds_ceiling"
                and (s.get("resource_kind"), s.get("resource_id")) == (kind, res_id)]
        if kind in DEPT_SCOPED and not eff.depts:
            return Verdict(False, "no_dept", over)  # данные отдела без отдела смотреть не на что
        return Verdict(False, "ceiling" if over else "no_grant", over)
    if _RANK.get(action, 0) > _RANK.get(e["action"], 0):
        return Verdict(False, "no_grant", e["why"])
    scope = e.get("scope") or {}
    lst = _items(scope, field_name)
    if _empty(scope) or (lst is not None and item is not None and item not in lst):
        return Verdict(False, "narrowed_out", e["why"])
    return Verdict(True, "ok", e["why"])


def res_list(eff: Effect) -> list[dict]:
    """Ресурсы эффекта списком (для JSON API): [{kind, id, action, scope, why}]."""
    return [{"kind": k[0], "id": k[1], **v} for k, v in eff.res.items()]
