# -*- coding: utf-8 -*-
"""Срез 4 (ADR-102): секреты, egress-whitelist, учёт цпу-сек.

Контракт без docker: секреты — через локальный env-файл (значение не в argv),
egress — политика отказывает данными (периметр поднимает раннер), цпу-бюджет —
счётчик прогона. Живые squid/cgroup — на проде, с раннером.
"""
from __future__ import annotations

import sys
from pathlib import Path

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))


def test_раннер_срез_4_на_месте():
    """Сторож: у раннера есть секреты (--env-file, не argv), per-call squid в
    abop-egress, домены записи, честный учёт цпу (--cidfile + cpu.stat)."""
    код = (КОРЕНЬ / "ops" / "sandbox-runner" / "runner.py").read_text(encoding="utf-8")
    for фрагмент in ('"--env-file"', "СЕКРЕТЫ_КАТ", "abop-egress", "_поднять_egress",
                     "_squid_конфиг", '"--cidfile"', "cpu.stat", "usage_usec",
                     "SecretMissing", "NetworkPolicy", "цпу_сек"):
        assert фрагмент in код, f"у раннера нет «{фрагмент}»"
    # docker отдаёт default gw сети egress — наружу squid ходит через default bridge
    assert "NET_ADMIN" in код, "ip route replace в netns squid нужен NET_ADMIN"
    assert '"route", "replace"' in код, "default через bridge-gw, иначе DOCKER-USER режет squid"
    # fail-closed: сеть без доменов — отказ ДО запуска контейнера
    assert "сеть=true без доменов" in код


def test_squid_acl_не_файл():
    """Кавычки у dstdomain squid читает как ПУТЬ к файлу-списку → пустой ACL → 403
    всем (живая грабля прода 01.12). Значения уже валидированы РЕ_ДОМЕН — без кавычек."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "runner_srez4", КОРЕНЬ / "ops" / "sandbox-runner" / "runner.py")
    мод = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(мод)
    конф = мод._squid_конфиг(["*.site.ru", "api.nalog.ru"])
    assert "acl egress dstdomain .site.ru api.nalog.ru" in конф, конф
    assert '"' not in конф, "кавычки = файл-список, ACL пустеет"
    assert "http_access allow egress" in конф and "http_access deny all" in конф


def test_деплой_egress_периметр_на_месте():
    """Сторож: без DOCKER-USER whitelist враньё — у docker-bridge NAT на весь мир."""
    скрипт = (КОРЕНЬ / "ops" / "deploy-egress.sh").read_text(encoding="utf-8")
    assert "DOCKER-USER" in скрипт and "abop-egress" in скрипт
    assert "--dport 3128" in скрипт, "из egress-сети можно только к squid:3128"
    докер = (КОРЕНЬ / "ops" / "sandbox-runner" / "Dockerfile.egress").read_text(encoding="utf-8")
    assert "squid" in докер and "3128" in докер
    деплой = (КОРЕНЬ / "ops" / "deploy-sandbox-runner.sh").read_text(encoding="utf-8")
    assert "/sys/fs/cgroup:/sys/fs/cgroup:ro" in деплой, "учёту цпу нужен cgroup хоста"
    assert "/opt/abop-runner-secrets:/secrets:ro" in деплой, "секреты читает раннер, не API"
    assert "deploy-egress.sh" in деплой, "деплой раннера ставит периметр сам"


def test_тул_контракт_срез_4_уходит_раннеру(monkeypatch):
    """Payload /run несёт сеть (bool|строка), домены и ИМЕНА секретов — значения
    API не знает и не должен."""
    import types
    from server import sandbox
    monkeypatch.setattr(sandbox, "ENABLED", True)
    monkeypatch.setattr(sandbox, "RUNNER", "http://127.0.0.1:9")
    захвачено: dict = {}

    class _Ответ:
        status_code = 200
        text = ""
        def json(self): return {"exit_code": 0, "stdout": "", "файлы": {}, "цпу_сек": 0.4}

    class _Клиент:
        def __init__(self, **kw): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def post(self, url, headers=None, json=None):
            захвачено.update(json or {}); return _Ответ()

    фейк = types.ModuleType("httpx"); фейк.Client = _Клиент
    monkeypatch.setitem(sys.modules, "httpx", фейк)

    out = sandbox.тул_исполнить("img:1", ["python", "x.py"], {},
                               сеть=True, домены=["api.nalog.ru"], секреты=["ключ"])
    assert out["exit_code"] == 0 and out["цпу_сек"] == 0.4
    assert захвачено["сеть"] is True and захвачено["домены"] == ["api.nalog.ru"]
    assert захвачено["секреты"] == ["ключ"], "раннеру уходят имена, не значения"
    out = sandbox.тул_исполнить("img:1", ["python", "x.py"], {}, сеть="bridge")
    assert захвачено["сеть"] == "bridge", "осознанное исключение записи проходит как есть"


def test_сеть_без_доменов_отказывает_данными(monkeypatch):
    """`сеть:true` без доменов — fail-closed: «всё наружу» это сеть:"bridge",
    молчаливый полный доступ egress не даёт."""
    from server import sandbox
    monkeypatch.setattr(sandbox, "ENABLED", True)
    monkeypatch.setattr(sandbox, "RUNNER", "http://127.0.0.1:9")
    out = sandbox.тул_исполнить("img:1", ["python", "x.py"], {}, сеть=True)
    assert out["error_class"] == "NetworkPolicy" and "домены" in out["traceback"]


def test_локально_egress_отказывает_а_не_обходится(monkeypatch):
    """Локальный путь — dev без периметра: честный отказ с подсказкой, а не
    «выполню без whitelist»."""
    from server import sandbox
    monkeypatch.setattr(sandbox, "ENABLED", True)
    monkeypatch.setattr(sandbox, "RUNNER", "")
    out = sandbox.тул_исполнить("img:1", ["python", "x.py"], {}, сеть=True, домены=["a.ru"])
    assert out["error_class"] == "NetworkPolicy" and "раннер" in out["traceback"]


def test_секреты_локально_env_файлом_мимо_argv(monkeypatch, tmp_path):
    """Секрет доезжает в контейнер env-файлом: значения нет в argv (ps) и нет в
    ответе; env-файл удаляется после вызова; чужого секрета нет — отказ fail-closed."""
    import os
    import subprocess as _sp
    from server import sandbox
    monkeypatch.setattr(sandbox, "ENABLED", True)
    monkeypatch.setattr(sandbox, "RUNNER", "")
    monkeypatch.setattr(sandbox, "СЕКРЕТЫ_КАТ", str(tmp_path))
    (tmp_path / "ключ").write_text("# владелец кладёт руками\nТОКЕН=секрет\n", encoding="utf-8")
    увидели: dict = {}

    class _Пр:
        returncode = 0
        stdout = b"{}"
        stderr = b""

    def _run(cmd, **kw):
        инд = cmd.index("--env-file") if "--env-file" in cmd else -1
        if инд > 0:
            увидели["env"] = open(cmd[инд + 1], encoding="utf-8").read()
            увидели["в_argv"] = "секрет" in " ".join(cmd)
        return _Пр()

    monkeypatch.setattr(_sp, "run", _run)
    out = sandbox.тул_исполнить("img:1", ["python", "x.py"], {}, секреты=["ключ"])
    assert out["exit_code"] == 0, f"вызов не прошёл: {out}"
    assert "ТОКЕН=секрет" in увидели["env"]
    assert not увидели["в_argv"], "значение секрета не должно попадать в argv (видно в ps)"
    assert "секрет" not in str(out), "значение секрета не должно возвращаться тулу наверх"
    остатки = [f for f in os.listdir(tmp_path) if f.endswith(".env")]
    assert not остатки, f"env-файл не удалён: {остатки}"
    # плохое имя и отсутствующий файл — отказ данными, тул не поднимается
    за_плохое = sandbox.тул_исполнить("img:1", ["python", "x.py"], {}, секреты=["../побег"])
    assert за_плохое["error_class"] == "SecretMissing"
    за_чужой = sandbox.тул_исполнить("img:1", ["python", "x.py"], {}, секреты=["чужой"])
    assert за_чужой["error_class"] == "SecretMissing" and "чужой" in за_чужой["traceback"]


def test_вызвать_эфемерно_несёт_срез_4_и_переводит_отказы(monkeypatch):
    """Запись тулa несёт сеть/домены/секреты; SecretMissing и NetworkPolicy —
    понятные RuntimeError (чинит владелец/методолог, не агент)."""
    from server import department_tools, sandbox
    захвачено: dict = {}

    def _твор(образ, команда, вход, **kw):
        захвачено.update(kw)
        return {"exit_code": 0, "stdout": "{}", "файлы": {}, "цпу_сек": 0.7}

    monkeypatch.setattr(sandbox, "тул_исполнить", _твор)
    тул = {"id": "веб-чек", "образ": "img:1", "команда": ["python", "x.py"],
           "сеть": True, "домены": ["a.ru"], "секреты": ["ключ"]}
    out = department_tools.вызвать_эфемерно(dict(тул), {})
    assert захвачено["сеть"] is True and захвачено["домены"] == ["a.ru"]
    assert захвачено["секреты"] == ["ключ"]
    assert out["цпу_сек"] == 0.7, "расход цпу тулa виден бюджету прогона и модели"
    for класс, слово in (("SecretMissing", "секрет"), ("NetworkPolicy", "сетевая политика")):
        monkeypatch.setattr(sandbox, "тул_исполнить",
                            lambda *a, **k: {"error_class": класс, "traceback": "текст"})
        try:
            department_tools.вызвать_эфемерно(dict(тул), {})
            raise AssertionError(f"{класс} должен был отказать RuntimeError-ом")
        except RuntimeError as ex:
            assert слово in str(ex)
    monkeypatch.setattr(sandbox, "тул_исполнить", _твор)
    тул_bridge = {"id": "x", "образ": "img:1", "команда": []}
    department_tools.вызвать_эфемерно(тул_bridge, {})
    assert not захвачено["сеть"], "без поля сеть в записи тул остаётся офлайн"


def test_цпу_бюджет_списывает_и_отказывает(monkeypatch):
    """Бюджет — сумма цпу_сек прогона: списывается после каждого вызова, отказ
    данными до СЛЕДУЮЩЕГО запуска (работающий не прерываем); 0 = выключен."""
    from server import skill_tools
    monkeypatch.setattr(skill_tools, "CPU_БЮДЖЕТ", 2.0)
    monkeypatch.setattr(skill_tools, "_цпу_прогонов", {})
    прогон = "прогон-срез4"
    assert skill_tools._цпу_есть(прогон)
    skill_tools._цпу_списать(прогон, {"цпу_сек": 1.5})
    assert skill_tools._цпу_есть(прогон), "1.5 < 2.0 — ещё лезет"
    skill_tools._цпу_списать(прогон, {"цпу_сек": 1.5})
    assert not skill_tools._цпу_есть(прогон), "3.0 > 2.0 — следующего запуска нет"
    assert skill_tools._цпу_прогонов[прогон] == 3.0
    skill_tools._цпу_списать(прогон, {})          # поле отсутствует (локальный путь) — нечего списывать
    assert skill_tools._цпу_прогонов[прогон] == 3.0
    assert skill_tools._цпу_есть("другой-прогон"), "бюджет у каждого прогона свой"
    # 0 = выключен: даже потраченный до предела прогон лезет
    monkeypatch.setattr(skill_tools, "CPU_БЮДЖЕТ", 0.0)
    assert skill_tools._цпу_есть("другой-прогон")
    # run_tool сверяется с бюджетом во всех трёх песочных ветках
    код = (КОРЕНЬ / "server" / "skill_tools.py").read_text(encoding="utf-8")
    assert код.count("_цпу_есть(trace_id)") == 3 and код.count("_цпу_списать(trace_id, out)") == 3
