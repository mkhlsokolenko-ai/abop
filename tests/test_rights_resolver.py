"""Резолвер прав на фикстурах (шаг 0 плана прав): слои, narrow, deny, срок, без отдела, агент.
Чистые функции — без базы; строки словарями, как их отдаёт `rights.store`."""
import itertools
from datetime import date

from server.rights import resolver
from server.rights.resolver import Effect, check, effective, res_list

TODAY = date(2026, 12, 18)
_n = itertools.count(1)


def G(subject_kind="user", subject_id="iss|u1", resource_kind="system", resource_id="1c", action="allow",
      scope=None, dept_id=None, till=None, never=True, state="active", granted_at="2026-12-01T00:00:00+00:00", **kw):
    return {"id": f"grant-{next(_n):03d}", "tenant": "acme", "subject_kind": subject_kind, "subject_id": subject_id,
            "dept_id": dept_id, "resource_kind": resource_kind, "resource_id": resource_id, "action": action,
            "scope": scope or {}, "source": "migration", "granted_by": "admin", "granted_at": granted_at,
            "till": till, "never": never, "state": state, **kw}


USER = dict(kind="user", subject_id="iss|u1", tenant="acme", today=TODAY)


def eff(rows, **kw):
    return effective(rows, **{**USER, **kw})


def test_пустой_стор_ничего_не_даёт():
    e = eff([], dept_ids=["finance"], roles=["manager"])
    assert (e.level, e.roles, e.depts, e.res, e.admin) == ("manager", ["manager"], ["finance"], {}, False)
    assert check(e, "read", "system", "1c") == resolver.Verdict(False, "no_grant", [])
    assert check(e, "read", "dept", "finance").code == "ok"        # свой отдел — из токена
    assert check(e, "read", "dept", "audit").code == "no_dept"
    assert check(e, "allow", "role", "manager").code == "ok"
    assert check(e, "allow", "role", "admin").code == "no_grant"
    assert check(e, "read", "models", "", item="m").code == "no_grant"


def test_слои_наследуют_и_сужают():
    rows = [
        G("org", "", "system", "1c", "write"),
        G("dept", "finance", "system", "1c", "read"),
        G("role", "manager", "system", "1c", "allow", dept_id="finance"),
    ]
    e = eff(rows, dept_ids=["finance"], roles=["manager"])
    assert e.res[("system", "1c")]["action"] == "allow"      # роль задаёт действие в пределах потолка (read)
    assert [w["layer"] for w in e.res[("system", "1c")]["why"]] == ["org", "dept", "role"]
    assert check(e, "read", "system", "1c").code == "ok"
    assert check(e, "write", "system", "1c").code == "no_grant"
    # строка субъекта задаёт действие в пределах потолка (потолок отдела — read) и не выше
    e2 = eff(rows + [G(action="write", resource_id="1c")], dept_ids=["finance"], roles=["manager"])
    assert check(e2, "write", "system", "1c").code == "no_grant"
    assert [s["reason"] for s in e2.skipped] == ["exceeds_ceiling"]
    assert e2.res[("system", "1c")]["why"][-1] == {"grant_id": "grant-004", "layer": "user", "exceeds_ceiling": True}
    # ресурса нет в потолке — субъекту он не выдаётся, код ceiling
    e3 = eff(rows + [G(resource_id="sap")], dept_ids=["finance"], roles=["manager"])
    assert check(e3, "read", "system", "sap").code == "ceiling"
    assert [r["id"] for r in res_list(e3)] == ["1c"]
    # второй отдел без строки наследует org — потолки отделов объединяются
    e4 = eff(rows, dept_ids=["finance", "audit"], roles=["manager"])
    assert e4.res[("system", "1c")]["action"] == "allow"
    assert check(e4, "read", "dept", "audit").code == "ok"


def test_narrow_пересекает_списки():
    rows = [
        G("org", "", "models", "", "allow", scope={"list": ["a", "b", "c"]}),
        G("dept", "finance", "models", "", "narrow", scope={"list": ["b", "c", "d"]}),
        G("dept", "audit", "models", "", "narrow", scope={"list": ["a"]}),
        G(resource_kind="models", resource_id="", action="narrow", scope={"list": ["c", "x"]}),
    ]
    e = eff(rows, dept_ids=["finance"], roles=["analyst"])
    assert e.res[("models", "")]["scope"]["list"] == ["c"]
    assert check(e, "read", "models", "").code == "ok"
    assert check(e, "read", "models", "", item="c").code == "ok"
    assert check(e, "read", "models", "", item="b").code == "narrowed_out"
    # сужение до пустого = явный запрет, ниже не поднимается
    e2 = eff(rows[:2] + [G(resource_kind="models", resource_id="", action="narrow", scope={"list": ["x"]}),
                         G(resource_kind="models", resource_id="", scope={"list": ["a", "b", "c"]})],
             dept_ids=["finance"], roles=["analyst"])
    assert e2.res[("models", "")]["scope"]["list"] == []
    assert check(e2, "read", "models", "").code == "narrowed_out"
    assert "lift_denied" in [s["reason"] for s in e2.skipped]
    # два отдела — объединение потолков
    e3 = eff(rows[:3], dept_ids=["finance", "audit"], roles=["analyst"])
    assert sorted(e3.res[("models", "")]["scope"]["list"]) == ["a", "b", "c"]


def test_deny_ниже_не_поднимается():
    rows = [
        G("dept", "finance", "tool", "sql", "allow"),
        G("dept", "finance", "tool", "web", "allow"),
        G("dept", "finance", "tool", "sql", "deny", granted_at="2026-12-02T00:00:00+00:00"),
        G(action="allow", resource_kind="tool", resource_id="sql"),
        G("role", "manager", "tool", "sql", "allow", dept_id="finance"),
    ]
    e = eff(rows, dept_ids=["finance"], roles=["manager"])
    assert check(e, "read", "tool", "sql").code == "denied"
    assert sorted(s["reason"] for s in e.skipped) == ["lift_denied", "lift_denied"]
    assert check(e, "read", "tool", "web").code == "ok"
    # admin из Keycloak — суперпользователь, кроме явного deny
    a = eff(rows, dept_ids=["finance"], roles=["admin"])
    assert a.admin and a.level == "admin"
    assert check(a, "read", "tool", "sql").code == "denied"
    assert check(a, "read", "tool", "web").code == "ok"
    assert check(a, "read", "system", "anything").code == "ok"
    assert check(a, "read", "dept", "audit").code == "ok"
    assert check(a, "allow", "role", "auditor").code == "ok"


def test_срок_действующей_строки():
    def row(**kw):
        return G(resource_kind="system", resource_id="1c", **kw)
    base = [G("dept", "finance", "system", "1c", "confirm")]          # потолок отдела — confirm
    ok = eff(base + [row(action="write", till=TODAY, never=False)], dept_ids=["finance"])
    assert ok.res[("system", "1c")]["action"] == "write"              # till = сегодня — ещё действует
    assert ok.res[("system", "1c")]["why"][-1]["till"] == "2026-12-18"
    gone = eff(base + [row(action="write", till=date(2026, 12, 17), never=False)], dept_ids=["finance"])
    assert gone.res[("system", "1c")]["action"] == "confirm"
    text = eff(base + [row(action="write", till="2026-12-17", never=False)], dept_ids=["finance"])
    assert text.res[("system", "1c")]["action"] == "confirm"
    forever = eff(base + [row(action="write")], dept_ids=["finance"])
    assert forever.res[("system", "1c")]["action"] == "write"
    for state in ("expired", "revoked"):
        dead = eff(base + [row(action="write", state=state)], dept_ids=["finance"])
        assert dead.res[("system", "1c")]["action"] == "confirm"
    broken = eff(base + [row(action="write", never=False)], dept_ids=["finance"])  # ни срока, ни never
    assert broken.res[("system", "1c")]["action"] == "confirm"


def test_без_отдела_только_org():
    rows = [
        G("org", "", "models", "", "allow", scope={"list": ["a"]}),
        G("dept", "finance", "system", "1c", "allow"),
        G("dept", "finance", "role", "support", "allow"),
        G("role", "manager", "system", "1c", "allow", dept_id=None),
    ]
    e = eff(rows, dept_ids=[], roles=["manager"])
    assert e.depts == []
    assert [r["id"] for r in res_list(e)] == [""]
    assert check(e, "read", "dept", "finance").code == "no_dept"
    assert check(e, "read", "system", "1c").code == "no_dept"         # данные отдела без отдела смотреть не на что
    assert check(e, "read", "models", "").code == "ok"
    assert e.level == "manager"  # потолка нет — уровень токена не тронут
    # «другой отдел» — строка вида dept на субъекте: отдел входит, его потолок и роли — с ним
    e2 = eff(rows + [G(resource_kind="dept", resource_id="finance", action="read")], dept_ids=[], roles=["manager"])
    assert e2.depts == ["finance"]
    assert check(e2, "read", "dept", "finance").code == "ok"
    assert e2.res[("dept", "finance")]["action"] == "read"
    assert check(e2, "read", "system", "1c").code == "ok"
    assert e2.res[("dept", "finance")]["why"][0]["layer"] == "user"
    # старая идентичность с отделом «*» — это «без отдела»
    assert eff(rows, dept_ids=["*"]).depts == []


def test_агент_цепочка_через_владельца():
    rows = [
        G("org", "", "models", "", "allow", scope={"list": ["a", "b", "c"]}),
        G("dept", "finance", "models", "", "narrow", scope={"list": ["a", "b"]}),
        G("dept", "finance", "system", "1c", "allow"),
        G("role", "manager", "models", "", "narrow", scope={"list": ["b"]}, dept_id="finance"),
        G("agent", "agent-1", "models", "", "narrow", scope={"list": ["a", "b"]}),
        G("agent", "agent-1", "system", "sap", "allow"),
        G("agent", "agent-1", "system", "1c", "allow", scope={"ops": ["read"]}),
    ]
    owner = eff(rows[:4], dept_ids=["finance"], roles=["manager"])
    a = effective(rows, kind="agent", subject_id="agent-1", dept_ids=["finance"], tenant="acme", today=TODAY,
                  owner=owner)
    assert a.res[("models", "")]["scope"]["list"] == ["b"]          # потолок ∩ владелец ∩ строки агента
    assert check(a, "read", "models", "", item="a").code == "narrowed_out"
    assert check(a, "read", "models", "", item="b").code == "ok"
    assert check(a, "read", "system", "sap").code == "ceiling"       # чего нет у отдела — нет и у агента
    assert check(a, "read", "system", "1c").code == "ok"
    assert a.res[("system", "1c")]["why"][-1]["layer"] == "agent"
    assert a.level == "analyst"
    # владельца лишили — у агента ничего не остаётся, что было только через него
    owner2 = eff(rows[:2], dept_ids=["finance"], roles=["manager"])
    a2 = effective(rows, kind="agent", subject_id="agent-1", dept_ids=["finance"], today=TODAY, owner=owner2)
    assert ("system", "1c") not in a2.res
    # без владельца цепочка короче: org → отдел → строки агента
    a3 = effective(rows, kind="agent", subject_id="agent-1", dept_ids=["finance"], today=TODAY)
    assert a3.res[("models", "")]["scope"]["list"] == ["a", "b"]


def test_admin_строками_не_выдаётся():
    rows = [
        G("dept", "finance", "role", "admin", "allow"),      # потолок отдела — admin, это законно
        G("role", "manager", "role", "admin", "allow", dept_id="finance"),
        G(resource_kind="role", resource_id="support"),
    ]
    e = eff(rows, dept_ids=["finance"], roles=["manager"])
    assert e.level == "support" and e.admin is False and e.ceiling == "admin"
    assert [s["reason"] for s in e.skipped] == ["admin_by_row"]
    a = eff(rows, dept_ids=["finance"], roles=["admin"])
    assert a.admin and a.level == "admin"
    assert check(a, "read", "system", "x").code == "ok"


def test_строка_выше_потолка_не_действует():
    rows = [
        G("dept", "finance", "role", "analyst", "allow"),
        G("dept", "finance", "system", "1c", "allow"),
        G(resource_kind="role", resource_id="manager"),
        G(resource_kind="role", resource_id="support"),
        G(resource_id="sap"),
    ]
    e = eff(rows, dept_ids=["finance"], roles=["analyst"])
    assert e.level == "analyst" and e.ceiling == "analyst"
    assert [s["reason"] for s in e.skipped if s["resource_kind"] == "role"] == ["exceeds_ceiling", "exceeds_ceiling"]
    assert "manager" not in e.roles and "support" not in e.roles
    assert check(e, "read", "system", "sap").code == "ceiling"
    assert check(e, "read", "system", "1c").code == "ok"
    # уровень токена выше потолка — обрезан, причина в why_level
    t = eff(rows, dept_ids=["finance"], roles=["support"])
    assert t.level == "analyst"
    assert t.why_level[0] == {"source": "token", "level": "support", "clipped": True}


def test_уровень_надбавкой_в_пределах_потолка():
    rows = [
        G("dept", "finance", "role", "support", "allow"),
        G("role", "auditor", "role", "manager", "allow", dept_id="finance"),
    ]
    e = eff(rows, dept_ids=["finance"], roles=["analyst"])
    assert e.level == "analyst"                                  # auditor нет в токене
    e2 = eff(rows, dept_ids=["finance"], roles=["analyst", "auditor"])
    assert e2.level == "manager" and e2.why_level[1]["layer"] == "role"
    e3 = eff(rows + [G(resource_kind="role", resource_id="support")], dept_ids=["finance"],
             roles=["analyst", "auditor"])
    assert e3.level == "support" and sorted(e3.roles) == ["analyst", "auditor", "manager", "support"]
    assert e3.why_level[-1]["layer"] == "user"


def test_доп_роль_открывает_слой_роль_отдел():
    rows = [
        G("dept", "finance", "system", "1c", "write"),
        G("dept", "audit", "system", "1s", "write"),
        G("dept", "audit", "role", "manager", "allow"),
        G("role", "analyst", "system", "1c", "read", dept_id="finance"),
        G("role", "analyst", "system", "1s", "read", dept_id="audit"),
        G("role", "auditor", "system", "1c", "write", dept_id="finance"),
        G("role", "auditor", "system", "1s", "write", dept_id="audit"),
    ]
    base = eff(rows, dept_ids=["finance"], roles=["analyst"])
    assert check(base, "read", "system", "1c").code == "ok"          # analyst в отделе — только чтение
    assert check(base, "write", "system", "1c").code == "no_grant"
    assert check(base, "read", "system", "1s").code == "no_grant"      # другой отдел не его
    # доп. роль в своём отделе — открывает строки роль@отдел этой роли
    e = eff(rows + [G(resource_kind="role", resource_id="auditor")], dept_ids=["finance"], roles=["analyst"])
    assert "auditor" in e.roles and check(e, "write", "system", "1c").code == "ok"
    assert check(e, "read", "system", "1s").code == "no_grant"
    # доп. роль в другом отделе — отдел входит, данные этого отдела — по роли
    e2 = eff(rows + [G(resource_kind="role", resource_id="auditor", dept_id="audit")], dept_ids=["finance"],
             roles=["analyst"])
    assert e2.depts == ["finance", "audit"]
    assert check(e2, "read", "dept", "audit").code == "ok"
    assert check(e2, "read", "system", "1s").code == "ok"


def test_потолок_уровня_объединяет_отделы_и_org():
    rows = [
        G("org", "", "role", "analyst", "allow"),
        G("dept", "finance", "role", "manager", "allow"),
        G(resource_kind="role", resource_id="support"),
    ]
    e = eff(rows, dept_ids=["finance"], roles=["analyst"])
    assert e.ceiling == "manager" and e.level == "analyst"
    e2 = eff(rows, dept_ids=[], roles=["analyst"])
    assert e2.ceiling == "analyst"
    t = eff(rows, dept_ids=["finance"], roles=["support"])
    assert t.level == "manager"


def test_not_ready_и_прочее():
    dead = Effect(tenant="acme", kind="user", subject_id="x", level="analyst", roles=[], depts=[], res={}, revision=None)
    assert check(dead, "read", "system", "1c").code == "not_ready"
    assert check(None, "read", "system", "1c").code == "not_ready"
    assert check(eff([], dept_ids=["finance"]), "read", "system", "1c").code == "no_grant"
    assert check(eff([]), "read", "system", "1c").code == "no_dept"
    # чужой арендатор — строка не действует
    assert eff([G("org", "", "system", "1c", "allow", tenant="other")]).res == {}
    (entry,) = res_list(eff([G("org", "", "system", "1c", "allow")]))
    assert (entry["kind"], entry["id"], entry["action"], entry["scope"]) == ("system", "1c", "allow", {})
    assert [(w["layer"], w["source"], w["till"]) for w in entry["why"]] == [("org", "migration", None)]
