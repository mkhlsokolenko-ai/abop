# -*- coding: utf-8 -*-
"""Снимок прав — шаг 2 плана (docs/ACCESS_RIGHTS_IMPL_PLAN.md §6.2): что действует в старом мире,
строками нового стора.

Старый мир: ABAC по атрибуту `department`, реестр систем, реестр MCP и шлюзы, слои llm_policy,
надбавки accessGrants. Снимок читает их и печатает предполагаемые строки + разведку; ничего не
пишет, пока не сказано `--apply`, а его даёт только согласование списков с владельцем (план §6.3).
Запускать внутри контейнера прода — нужны Postgres и админ-API Keycloak:

    docker exec -i abop-webapi python - --out /tmp/rights_snapshot.json < cli/rights_snapshot.py
    docker cp abop-webapi:/tmp/rights_snapshot.json .

Потолок отдела = объединение того, что действует у его членов сегодня:
  role     — высший уровень членов (admin не считается: он суперпользователь, строками не выдаётся);
  system   — системы реестра с отделом в scope; пустой scope — строка org (всем);
  tool     — утверждённые MCP-серверы, видимые отделу по scope реестра; без scope — строка org;
             шлюз отдела в режиме «только выбранные» витрину шлюза сужает, внутренним агентам отдела
             сервер виден целиком — потолок не сужаем, шлюз показываем в разведке;
  models   — слои llm_policy: default → org, roles → роль, departments → отдел; слоя нет — org без
             сужения (как сегодня: политики нет = разрешено всё).
«Все» (`*`) не переносится: support и люди без отдела получают явный список отделов строками dept с
пометкой scope.was_wildcard. Сквозной support действует в каждом отделе на своём уровне — пока он
в списке отдела, потолок отдела не ниже support (иначе enforce гейта уровня режет ему то, что
вчера работало). accessGrants → строка role на человеке с тем же сроком. Агенты — без строк
(наследуют за владельцем). Разведка — отдельными списками: люди без отдела и с отделом не из
реестра, семьи без кадрового ключа и без руководителя, агенты без семьи, headless-клиенты и их роли,
ключи LLM (у реестра нет поля срока — все бессрочны).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import date
from pathlib import Path


def _root() -> Path:
    """Корень репозитория: по пути файла; при `python -` (stdin внутри контейнера) — /app или cwd."""
    here = Path(globals().get("__file__") or "")
    if here.is_file():
        return here.resolve().parents[1]
    for cand in (Path("/app"), Path.cwd()):
        if (cand / "server" / "rights" / "store.py").is_file():
            return cand
    return Path.cwd()


ROOT = _root()
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from server import access_grants, admin_store, kc_admin, llm_keys, llm_policy, mcp_registry, systems_store  # noqa: E402
from server.config import settings  # noqa: E402
from server.deps import _LEVELS, _role_level  # noqa: E402
from server.rights import store, subjects  # noqa: E402
from server.tenancy import текущий  # noqa: E402


def _name(p: dict | None) -> str:
    if not p:
        return "—"
    return f"{p.get('name') or p.get('username') or p.get('id')} ({p.get('username') or p.get('id')})"


def _lv(name: str) -> int:
    return _LEVELS.index(name) if name in _LEVELS else 0


async def clients() -> tuple[list[dict], str]:
    """Клиенты realm с сервис-аккаунтами (headless) и роли их токена — роли создателя, которые Keycloak
    кладёт в токен клиента: ([{client_id, enabled, roles, level, description}], пометка). Пометка
    отличает «клиентов нет» от «не прочиталось»: список «клиенты с чужими ролями» не имеет права
    молчать из-за дышащего IdP."""
    if not kc_admin.configured():
        return [], "Keycloak не настроен: клиенты не опрошены"
    realm = kc_admin.realm()
    try:
        r = await kc_admin.call("GET", f"/admin/realms/{realm}/clients", params={"max": 200})
    except Exception:  # noqa: BLE001 — IdP дышит
        return [], "Keycloak не ответил: клиенты не прочитались"
    if r.status != 200 or not isinstance(r.body, list):
        return [], f"Keycloak: список клиентов не прочитался (HTTP {r.status})"
    out = []
    for c in r.body:
        cid = str(c.get("clientId") or "")
        if not c.get("serviceAccountsEnabled"):
            continue
        roles: list = []
        try:
            u = await kc_admin.call("GET", f"/admin/realms/{realm}/clients/{c['id']}/service-account-user")
            if u.status == 200 and isinstance(u.body, dict) and u.body.get("id"):
                m = await kc_admin.call("GET", f"/admin/realms/{realm}/users/{u.body['id']}/role-mappings/realm")
                roles = sorted(str(x.get("name")) for x in (m.body if m.status == 200 and isinstance(m.body, list) else [])
                               if isinstance(x, dict) and x.get("name") and not str(x["name"]).startswith("default-roles-"))
        except Exception:  # noqa: BLE001
            roles = []
        out.append({"client_id": cid, "enabled": bool(c.get("enabled", True)), "roles": roles,
                    "level": _role_level(roles), "description": str(c.get("description") or "")[:120]})
    return out, f"клиентов в realm {len(r.body)}, с сервис-аккаунтом {len(out)}"


async def build(*, today: date | None = None) -> dict:
    """Прочитать живые сторы и собрать снимок {rows, recon, depts, counts}. Ничего не пишет."""
    today = today or date.today()
    basis = f"снимок {today.isoformat()}"
    people = await subjects.users()
    agents = await subjects.agents()
    fams = await subjects.departments()
    active = [d for d in fams if (d.get("status") or "active") == "active"]
    act = [d["id"] for d in active]
    known = {d["id"]: d for d in fams}
    by_hr = {str(d["hr_key"]): d["id"] for d in fams if d.get("hr_key")}
    systems = await systems_store.all()
    mcp_all = await mcp_registry.all()
    servers = [s for s in mcp_all if s.get("status") == "approved"]
    policy = await llm_policy.политика()
    cfg = await admin_store.all()
    gateways = [g for g in (cfg.get("mcpGateways") or []) if isinstance(g, dict)]
    old = [g for g in (cfg.get("accessGrants") or []) if isinstance(g, dict)]
    keys = await llm_keys._все()
    have = await store.list_grants(state="active")
    who = {str(p.get("id")): p for p in people}

    rows: list[dict] = []
    seen: set = set()
    present = {(g["subject_kind"], g["subject_id"], g["resource_kind"], g["resource_id"]) for g in have}

    def add(sk: str, sid: str, rk: str, rid: str, action: str = "read", scope: dict | None = None,
            till: str | None = None, why: str = basis, note: str = "") -> dict | None:
        key = (sk, sid, rk, rid)
        if key in seen:
            return None
        seen.add(key)
        row = {"subject_kind": sk, "subject_id": sid, "resource_kind": rk, "resource_id": rid, "action": action,
               "scope": scope or {}, "till": till, "never": till is None, "basis": why, "note": note,
               "already": key in present}
        rows.append(row)
        return row

    # ── org: общее для всех ─────────────────────────────────────────────────────────────────────
    for s in systems:
        if not (s.get("scope") or []):
            add("org", "", "system", s["id"], note="система без scope — всем")
    for s in servers:
        if not (s.get("scope") or []):
            add("org", "", "tool", s["id"], note="MCP-сервер без scope — всем")
    add("org", "", "models", "", "allow", {"list": policy["default"]} if policy["default"] else {},
        note="слой default llm_policy" if policy["default"] else "политики моделей нет — разрешено всё")
    for lv, lst in sorted(policy["roles"].items()):
        add("role", lv, "models", "", "allow", {"list": lst}, note="слой roles llm_policy")

    # ── люди: надбавки уровня, члены отделов, «все» ────────────────────────────────────────────
    boost: dict[str, str] = {}
    recon = {"people_no_dept": [], "people_unknown_dept": [], "people_disabled": [], "grants_expired": [],
             "families_no_hr": [], "families_no_head": [], "agents": [], "clients": [], "keys": [],
             "gateways_selected": []}
    for g in old:
        sub, lv = str(g.get("sub") or ""), str(g.get("level") or "")
        if access_grants._истекла(g) or lv == "admin" or lv not in _LEVELS:
            recon["grants_expired"].append({"sub": sub, "name": _name(who.get(sub)), "level": lv,
                                            "until": str(g.get("until") or ""), "by": str(g.get("by") or ""),
                                            "why": "истекла" if access_grants._истекла(g) else "строками не выдаётся"})
            continue
        if _lv(lv) > _lv(boost.get(sub, "analyst")):
            boost[sub] = lv

    def level(p: dict) -> str:   # на чём человек действует сегодня: уровень токена и живая надбавка
        return max((str(p.get("level") or "analyst"), boost.get(str(p.get("id")), "analyst")), key=_lv)

    members: dict[str, list] = {}
    wildcard: list[dict] = []
    alive = [p for p in people if p.get("enabled", True)]
    recon["people_disabled"] = [{"name": _name(p), "level": p.get("level")} for p in people if not p.get("enabled", True)]

    def listed(sub: str) -> int:   # строк явного списка отделов, уже лежащих в сторе для субъекта
        return sum(1 for g in have if g["subject_kind"] == "user" and g["subject_id"] == sub
                   and g["source"] == "migration" and g["resource_kind"] == "dept")

    for p in alive:
        sub, d, lv = str(p.get("id")), str(p.get("dept_id") or ""), str(p.get("level") or "analyst")
        if lv == "admin":
            continue                                   # суперпользователь: строки не нужны
        if lv == "support" or d in ("", "*"):          # admin/support в токене всегда с областью `*` (deps._identity)
            wildcard.append(p)
            recon["people_no_dept"].append({"sub": sub, "name": _name(p), "level": lv, "dept": d, "list": listed(sub),
                                            "kind": "support" if lv == "support" else "no_dept"})
            continue
        if d in act:
            members.setdefault(d, []).append(p)
        else:
            hint = "отдел в архиве" if d in known else \
                (f"кадровый ключ отдела «{known[by_hr[d]]['title']}»" if d in by_hr else "отдела нет в реестре")
            recon["people_unknown_dept"].append({"sub": sub, "name": _name(p), "level": lv, "dept": d, "hint": hint})

    # ── потолки отделов ────────────────────────────────────────────────────────────────────────
    roaming = [p for p in wildcard if p.get("level") == "support"]
    depts: dict[str, dict] = {}
    for d in active:
        did = d["id"]
        mine = members.get(did, [])
        member_top = max((level(m) for m in mine if level(m) != "admin"), key=_lv, default="")
        top = max([member_top] + ["support"] * len(roaming), key=_lv) if (member_top or roaming) else ""
        via_roaming = bool(roaming and _lv(top) > _lv(member_top))
        depts[did] = {"title": d["title"], "role": top, "members_role": member_top, "members": len(mine), "via_roaming": via_roaming}
        if top:
            add("dept", did, "role", top, "allow", note=f"высший уровень членов: {len(mine)} чел." +
                ("; сквозные support в списке отдела" if via_roaming else ""))
        for s in systems:
            if did in (s.get("scope") or []):
                add("dept", did, "system", s["id"], note="scope реестра систем")
        for s in servers:
            if did in (s.get("scope") or []):
                add("dept", did, "tool", s["id"], note="видимость по scope реестра MCP")
        if policy["departments"].get(did):
            add("dept", did, "models", "", "allow", {"list": policy["departments"][did]}, note="слой departments llm_policy")
        rec = {"id": did, "title": d["title"], "members": len(mine)}
        if not d.get("hr_key"):
            recon["families_no_hr"].append(rec)
        if not d.get("head_sub"):
            recon["families_no_head"].append(rec)

    # «все» → явный список отделов; у кого строки миграции уже есть — список владельца не переписываем
    for p in wildcard:
        if listed(str(p.get("id"))):
            continue
        for did in act:
            add("user", str(p.get("id")), "dept", did, "allow", {"was_wildcard": True}, note="было «*» — явный список отделов")

    for g in old:   # надбавки уровня — строкой role на человеке с тем же сроком
        sub, lv = str(g.get("sub") or ""), str(g.get("level") or "")
        if boost.get(sub) == lv:
            add("user", sub, "role", lv, "allow", till=str(g.get("until") or "") or None,
                why=f"перенос accessGrants (выдал {g.get('by') or '—'})", note="надбавка уровня")

    # ── разведка ───────────────────────────────────────────────────────────────────────────────
    for a in agents:
        f = str(a.get("family") or "")
        if f not in act:
            recon["agents"].append({"id": a.get("id"), "name": a.get("name"), "family": f or "—",
                                    "hint": "семья в архиве" if f in known else ("без семьи" if not f else "семьи нет в реестре")})
    cl, note = await clients()
    recon["clients_note"] = note
    for c in cl:
        subj = {g["subject_id"] for g in have if f"service-account-{c['client_id']}" in str(g["subject_id"])}
        recon["clients"].append({**c, "subject": sorted(subj)[0] if subj else "",
                                 "list": sum(1 for g in have if g["subject_id"] in subj and g["resource_kind"] == "dept"),
                                 "flag": "admin у headless-клиента: суперпользователь, без срока" if c["level"] == "admin" else ""})
    recon["mcp"] = {"approved": len(servers), "total": len(mcp_all)}
    for k in keys:
        recon["keys"].append({"id": k.get("id"), "name": k.get("name"), "owner": k.get("owner_name"),
                              "department": k.get("department"), "active": bool(k.get("active")),
                              "limit_rub_day": k.get("limit_rub_day"), "last_used_at": str(k.get("last_used_at") or "")[:10],
                              "models": k.get("allowed_models") or []})
    for g in gateways:
        if g.get("tools_mode") == "selected":
            recon["gateways_selected"].append({"id": g.get("id"), "department": g.get("department") or "все",
                                               "tools": len(g.get("tools") or [])})

    new = [r for r in rows if not r["already"]]
    counts = {"rows": len(rows), "new": len(new), "already": len(rows) - len(new),
              "org": sum(1 for r in new if r["subject_kind"] == "org"),
              "dept": sum(1 for r in new if r["subject_kind"] == "dept"),
              "role": sum(1 for r in new if r["subject_kind"] == "role"),
              "user": sum(1 for r in new if r["subject_kind"] == "user"),
              "wildcard_users": sum(1 for p in wildcard if not listed(str(p.get("id"))))}
    return {"date": today.isoformat(), "tenant": текущий(), "basis": basis, "rows": rows, "recon": recon,
            "depts": depts, "counts": counts}


async def apply(report: dict, *, allow_memory: bool = False) -> dict:
    """Записать строки снимка: source=migration, аудит от `migration`, срок только у надбавок.
    Уже существующие (любого источника) не трогает — повторный запуск ничего не дублирует."""
    if not settings.pg_dsn and not allow_memory:
        raise SystemExit("--apply только с Postgres: память строк не хранит")
    await store.init()
    written = 0
    for r in report["rows"]:
        if r.get("already"):
            continue
        await store.add_grant(subject_kind=r["subject_kind"], subject_id=r["subject_id"],
                              resource_kind=r["resource_kind"], resource_id=r["resource_id"], action=r["action"],
                              source="migration", granted_by="migration", scope=r.get("scope") or None,
                              basis=r["basis"], till=r.get("till") or None, never=not r.get("till"),
                              actor_sub="migration")
        written += 1
    return {"written": written}


def markdown(rep: dict) -> str:
    """Отчёт для чтения владельцем: сводка, потолки отделов, «все», надбавки, разведка."""
    c, rows, recon = rep["counts"], rep["rows"], rep["recon"]
    out = [f"# Снимок прав — {rep['date']} (арендатор `{rep['tenant']}`; "
           f"{'ЗАПИСАНО: ' + str(rep['applied']['written']) if rep.get('applied') else 'dry-run, ничего не записано'})", "",
           f"Строк {c['rows']}: новых {c['new']}, уже есть {c['already']} · org {c['org']} · потолки отделов {c['dept']} · "
           f"роль (модели) {c['role']} · люди {c['user']} (из них явные списки «все» — {c['wildcard_users']} чел.). "
           f"MCP-серверов утверждено {recon['mcp']['approved']} из {recon['mcp']['total']}.", ""]

    def ids(sk: str, sid: str, rk: str) -> str:
        return ", ".join(r["resource_id"] for r in rows if (r["subject_kind"], r["subject_id"], r["resource_kind"]) == (sk, sid, rk)) or "—"

    out += ["## Потолки отделов", "", "| отдел | потолок | чел. | системы | инструменты | модели |", "|---|---|---|---|---|---|"]
    for did, d in rep["depts"].items():
        m = next((r for r in rows if (r["subject_kind"], r["subject_id"], r["resource_kind"]) == ("dept", did, "models")), None)
        via = f" (сквозные support; члены: {d['members_role'] or 'нет'})" if d["via_roaming"] else ""
        out.append(f"| {d['title']} `{did}` | {d['role'] or '—'}{via} | {d['members']} | "
                   f"{ids('dept', did, 'system')} | {ids('dept', did, 'tool')} | "
                   f"{', '.join(m['scope']['list']) if m else '—'} |")
    org = [r for r in rows if r["subject_kind"] == "org"]
    out += ["", f"## Общее (org) — {len(org)} строк", ""]
    out += [f"- `{r['resource_kind']}:{r['resource_id'] or '—'}` {r['action']}"
            + (f" = {', '.join(r['scope']['list'])}" if r["scope"].get("list") else "") + f" — {r['note']}" for r in org]
    out += [f"- `role:{r['subject_id']} → models` = {', '.join(r['scope']['list'])} — {r['note']}"
            for r in rows if r["subject_kind"] == "role"]

    out += ["", "## «Все» (`*`) → явный список отделов (у кого список уже в сторе — не переписывается)", ""]
    out += [f"- {'support, сквозной' if x['kind'] == 'support' else 'без отдела'}: {x['name']} — уровень {x['level']}; "
            + (f"явный список уже в сторе: {x['list']} строк" if x["list"] else f"новых строк dept: {len(rep['depts'])}")
            for x in recon["people_no_dept"]] or ["- пусто"]

    out += ["", "## Надбавки accessGrants", ""]
    moved = [r for r in rows if r["subject_kind"] == "user" and r["resource_kind"] == "role"]
    out += [f"- {r['subject_id']} → {r['resource_id']} до {r['till']} — {r['basis']}" for r in moved] or ["- переносить нечего"]
    out += ["- истёкшие / строками не выдаются:"] + [f"  - {x['name']} → {x['level']} до {x['until'] or '—'} ({x['why']})" for x in recon["grants_expired"]]

    out += ["", "## Разведка — на решение владельца", ""]
    out += ["### Люди с отделом не из реестра"] + \
           ([f"- {x['name']} — уровень {x['level']}, атрибут `{x['dept']}`: {x['hint']}" for x in recon["people_unknown_dept"]] or ["- пусто"])
    out += ["", "### Семьи без кадрового ключа / без руководителя"] + \
           [f"- {x['title']} `{x['id']}` ({x['members']} чел.) — без hr_key" for x in recon["families_no_hr"]] + \
           [f"- {x['title']} `{x['id']}` — без руководителя" for x in recon["families_no_head"]] + \
           ([] if recon["families_no_hr"] or recon["families_no_head"] else ["- пусто"])
    out += ["", "### Агенты без семьи (в новом мире — только общее org)"] + \
           ([f"- {x['name']} `{x['id']}` — {x['hint']}" for x in recon["agents"]] or ["- пусто"])
    out += ["", f"### Headless-клиенты (сервис-аккаунты) и роли их токена — {recon['clients_note']}"] + \
           [f"- {x['client_id']} ({'включён' if x['enabled'] else 'отключён'}): роли {', '.join(x['roles']) or '—'} → уровень {x['level']}"
            + (f"; явный список в сторе: {x['list']} строк" if x["list"] else "; строк нет — в новом мире только общее org")
            + (f" — **{x['flag']}**" if x["flag"] else "") for x in recon["clients"]] + ([] if recon["clients"] else ["- пусто"])
    out += ["", f"### Ключи LLM — {len(recon['keys'])}, у всех срока нет (в реестре нет поля срока)"] + \
           [f"- {x['name']} `{x['id']}` — {x['owner'] or '—'}, {x['department'] or '—'}, "
            f"{'активен' if x['active'] else 'выключен'}, лимит {x['limit_rub_day'] or '—'} ₽/день, расход {x['last_used_at'] or '—'}"
            for x in recon["keys"]] + ([] if recon["keys"] else ["- пусто"])
    if recon["gateways_selected"]:
        out += ["", "### Шлюзы в режиме «только выбранные» (потолок отдела не сужают)"] + \
               [f"- `{x['id']}` ({x['department']}): инструментов {x['tools']}" for x in recon["gateways_selected"]]
    if recon["people_disabled"]:
        out += ["", f"Выключенных людей пропущено: {len(recon['people_disabled'])}."]
    return "\n".join(out)


async def run(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Снимок прав: dry-run по умолчанию; --apply — только после согласования списков")
    ap.add_argument("--apply", action="store_true", help="записать строки (source=migration, аудит от migration)")
    ap.add_argument("--out", default="", help="положить JSON снимка в этот файл")
    ap.add_argument("--json", action="store_true", help="в stdout — JSON вместо отчёта")
    a = ap.parse_args(argv)
    if not settings.pg_dsn:
        print("Postgres не настроен (POSTGRES_DSN пуст): снимок читал бы пустые сторы — запускать внутри контейнера", file=sys.stderr)
        return 2
    rep = await build()
    if a.apply:
        rep["applied"] = await apply(rep)
    if a.out:
        Path(a.out).write_text(json.dumps(rep, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(json.dumps(rep, ensure_ascii=False, default=str) if a.json else markdown(rep))
    from server import db
    await db.close_pool()
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")   # в контейнере stdout бывает ASCII — отчёт на кириллице
    raise SystemExit(asyncio.run(run()))
