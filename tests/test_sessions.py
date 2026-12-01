# -*- coding: utf-8 -*-
"""Срез 3 (ADR-101): сессии песочницы — /work между шагами.

Контракт без docker: жизненный цикл через локальный путь (fake-subprocess для шагов,
реальные папки для открытия/жатвы), квоты, ABAC, жнец с урожаем в артефакты,
слоты параллелизма, чистка имён файлов. Живые тома — на проде, с раннером.
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))


class _Пр:
    returncode = 0
    stdout = "шаг исполнен".encode("utf-8")
    stderr = b""


def _fake_docker_пишет_out(cmd, **kw):
    """docker run с монтированной папкой сессии: кладём файл в out/ — как живой контейнер."""
    import os
    mount = cmd[cmd.index("-v") + 1]
    папка = mount[: mount.rfind(":/work")]
    out = os.path.join(папка, "out")
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "итог.csv"), "wb") as f:
        f.write(b"a;b\n1;2")
    return _Пр()


def _включить(monkeypatch, tmp_path):
    """Локальный путь: песочница включена, раннера нет, сессии — во временном корне."""
    from server import sandbox, sessions
    monkeypatch.setattr(sandbox, "ENABLED", True)
    monkeypatch.setattr(sandbox, "RUNNER", "")
    monkeypatch.setattr(sessions, "_КОРЕНЬ", str(tmp_path / "сессии"))
    return sessions


def test_жизненный_цикл_открыть_шаг_закрыть(monkeypatch, tmp_path):
    """Открытая сессия переживает шаги; закрытие жнёт /work/out в артефакты и убирает папку."""
    import os
    import subprocess as _sp
    ses = _включить(monkeypatch, tmp_path)
    monkeypatch.setattr(_sp, "run", _fake_docker_пишет_out)

    от = ses.открыть(отдел="audit", владелец="skill:тест", прогон="прогон-1")
    assert "сессия" in от and от["сессия"].startswith("sbx-"), f"открытие не дало id: {от}"
    ид = от["сессия"]
    assert os.path.isdir(os.path.join(ses._КОРЕНЬ, ид)), "локальная сессия = папка, её нет"

    шаг = ses.исполнить(ид, код="print(1)", отдел_читателя="audit")
    assert шаг.get("exit_code") == 0, f"шаг не прошёл: {шаг}"

    закр = ses.закрыть(ид, отдел_читателя="audit")
    assert закр.get("статус") == "закрыта"
    assert [а["имя"] for а in закр["артефакты"]] == ["итог.csv"], "жатва не отдала файл"
    assert not os.path.isdir(os.path.join(ses._КОРЕНЬ, ид)), "папка закрытой сессии осталась"

    rec = ses._получить(ид)
    assert rec["статус"] == "закрытая" and rec["причина"] == "владельцем"


def test_шаг_монтирует_папку_и_кладёт_код_файлом(monkeypatch, tmp_path):
    """Контейнер шага монтирует папку сессии как /work; код — файлом main.py, не в argv."""
    import base64
    import json
    import os
    import subprocess as _sp
    ses = _включить(monkeypatch, tmp_path)
    увидели: dict = {}
    monkeypatch.setattr(_sp, "run", lambda cmd, **kw: (увидели.update(cmd=cmd, kw=kw) or _Пр()))

    ид = ses.открыть(отдел="audit", владелец="s")["сессия"]
    ses.исполнить(ид, код="print('ок')",
                  файлы={"вход.csv": base64.b64encode(b"x;y").decode()},
                  таймаут=42, отдел_читателя="audit")
    cmd = увидели["cmd"]
    mount = cmd[cmd.index("-v") + 1]
    папка = mount[: mount.rfind(":/work")]
    assert mount.endswith(":/work") and папка.startswith(ses._КОРЕНЬ)
    assert "print('ок')" in open(os.path.join(папка, "main.py"), encoding="utf-8").read()
    assert open(os.path.join(папка, "вход.csv"), "rb").read() == b"x;y"
    joined = " ".join(cmd)
    assert "--network none" in joined and "main.py" in joined and "-I" in joined
    assert увидели["kw"]["timeout"] == 42


def test_квота_отдела_отказывает_данными(monkeypatch, tmp_path):
    """Открытых сессий отдела не больше ДЕП_ЛИМИТ: третья — SessionQuota, не исключение."""
    ses = _включить(monkeypatch, tmp_path)
    monkeypatch.setattr(ses, "ДЕП_ЛИМИТ", 2)
    отдел = "квота-тест"   # сессии предыдущих тестов не должны попадать в чужую квоту
    assert ses.открыть(отдел=отдел, владелец="a")["сессия"]
    assert ses.открыть(отдел=отдел, владелец="a")["сессия"]
    от = ses.открыть(отдел=отдел, владелец="a")
    assert от["error_class"] == "SessionQuota" and "2" in от["traceback"]
    # соседний отдел своей квотой не связан
    assert ses.открыть(отдел="квота-сосед", владелец="a")["сессия"]


def test_чужой_отдел_не_существует(monkeypatch, tmp_path):
    """ABAC как у артефактов: сессия чужого отдела = SessionNotFound, а не «запрещено»."""
    ses = _включить(monkeypatch, tmp_path)
    ид = ses.открыть(отдел="audit", владелец="a")["сессия"]
    assert ses.исполнить(ид, код="print(1)", отдел_читателя="finance")["error_class"] == "SessionNotFound"
    assert ses.закрыть(ид, отдел_читателя="finance")["error_class"] == "SessionNotFound"


def test_закрытая_отказывает_шагам_и_закрывается_идемпотентно(monkeypatch, tmp_path):
    ses = _включить(monkeypatch, tmp_path)
    ид = ses.открыть(отдел="audit", владелец="a")["сессия"]
    ses.закрыть(ид, отдел_читателя="audit")
    assert ses.исполнить(ид, код="print(1)", отдел_читателя="audit")["error_class"] == "SessionClosed"
    снова = ses.закрыть(ид, отдел_читателя="audit")
    assert снова["статус"] == "уже закрыта" and снова["артефакты"] == []


def test_шаг_отодвигает_срок(monkeypatch, tmp_path):
    """TTL скользящий: активная сессия не протухает, умирает только забытая."""
    import subprocess as _sp
    ses = _включить(monkeypatch, tmp_path)
    monkeypatch.setattr(_sp, "run", _fake_docker_пишет_out)
    ид = ses.открыть(отдел="audit", владелец="a", ttl_sec=600)["сессия"]
    было = ses._получить(ид)["истекает_в"]
    ses.исполнить(ид, код="print(1)", отдел_читателя="audit")
    assert ses._получить(ид)["истекает_в"] > было
    assert ses._получить(ид)["шаги"] == 1


def test_жнец_закрывает_протухшую_и_урожай_в_артефакты(monkeypatch, tmp_path):
    """Забытая сессия закрывается жнецом: файлы — в `артефакт`, запись — причина «ttl»."""
    import os
    import subprocess as _sp
    ses = _включить(monkeypatch, tmp_path)
    monkeypatch.setattr(_sp, "run", _fake_docker_пишет_out)
    ид = ses.открыть(отдел="audit", владелец="a")["сессия"]
    ses.исполнить(ид, код="print(1)", отдел_читателя="audit")   # оставила out/итог.csv
    # срок в прошлом — как будто сессию бросили
    rec = dict(ses._получить(ид))
    rec["истекает_в"] = 0
    ses._записать(rec)

    assert ses.жнец_раз() == 1
    assert ses.жнец_раз() == 0, "закрытую жнец не должен закрывать повторно"
    закр_rec = ses._получить(ид)
    assert закр_rec["статус"] == "закрытая" and закр_rec["причина"] == "ttl"

    from server import artifacts as _арт
    найдено = [а for а in _арт.список("audit") if а["тул"] == "сессия"]
    assert найдено and найдено[0]["имя"] == "итог.csv", "урожай жнеца не доехал до артефактов"
    assert not os.path.isdir(os.path.join(ses._КОРЕНЬ, ид))


def test_раннер_потерял_сессию_закрытие_честно_помечает(monkeypatch, tmp_path):
    """Рестарт раннера без жатвы: закрытие помечает сессию закрытой, не врёт про артефакты."""
    from server import sandbox, sessions as ses
    monkeypatch.setattr(sandbox, "ENABLED", True)
    monkeypatch.setattr(sandbox, "RUNNER", "http://127.0.0.1:9")
    monkeypatch.setattr(ses, "_раннер",
                        lambda путь, данные: {"файлы": {}, "как": "нет_сессии"})
    ид = ses.открыть(отдел="audit", владелец="a")["сессия"]
    вых = ses.закрыть(ид, отдел_читателя="audit")
    assert вых["статус"] == "закрыта" and вых["как"] == "нет_сессии" and вых["артефакты"] == []


def test_раннер_жал_раньше_отдаёт_урожай_с_диска(monkeypatch, tmp_path):
    """Жнец раннера успел раньше владельца: урожай отдаётся при закрытии, не теряется."""
    from server import sandbox, sessions as ses
    monkeypatch.setattr(sandbox, "ENABLED", True)
    monkeypatch.setattr(sandbox, "RUNNER", "http://127.0.0.1:9")
    monkeypatch.setattr(ses, "_раннер",
                        lambda путь, данные: {"файлы": {"x.csv": "YWI="}, "как": "жнец_раньше"})
    ид = ses.открыть(отдел="audit", владелец="a")["сессия"]
    вых = ses.закрыть(ид, отдел_читателя="audit")
    assert [а["имя"] for а in вых["артефакты"]] == ["x.csv"]


def test_слоты_параллелизма_отказывают_данными(monkeypatch):
    """Все исполнения — на одном докер-хосте: заполненные слоты = SandboxQuota у песочницы,
    тулa и сессии; вызвать_эфемерно переводит квоту в понятный RuntimeError."""
    from server import department_tools, sandbox
    monkeypatch.setattr(sandbox, "ENABLED", True)
    monkeypatch.setattr(sandbox, "ПАРАЛЛЕЛЬ", 1)
    assert sandbox.занять_слот()
    try:
        assert asyncio.run(sandbox.исполнить("print(1)"))["error_class"] == "SandboxQuota"
        out = sandbox.тул_исполнить("img:1", ["python", "x.py"], {})
        assert out["error_class"] == "SandboxQuota"
        try:
            department_tools.вызвать_эфемерно({"образ": "img:1", "команда": [], "таймаут": 5}, {})
            raise AssertionError("квота должна была отказать")
        except RuntimeError as ex:
            assert "квота" in str(ex)
    finally:
        sandbox.освободить_слот()
    # слот освободился — исполнение снова проходит (дальше по контракту: раннер мёртвый порт)
    monkeypatch.setattr(sandbox, "RUNNER", "http://127.0.0.1:9")
    вых = asyncio.run(sandbox.исполнить("print(1)"))
    assert вых["error_class"] == "SandboxUnavailable", "слот не вернулся в строй"


def test_имя_файла_не_выходит_из_папки(monkeypatch):
    """Имена файлов от модели не пишутся за пределы /work: '..'-сегменты отклонены и честно
    перечислены; абсолютные нормализуются в относительные внутри рабочей папки."""
    import base64
    import subprocess as _sp
    from server import sandbox
    monkeypatch.setattr(sandbox, "ENABLED", True)
    monkeypatch.setattr(sandbox, "RUNNER", "")
    написано: list = []

    class _Прв:
        returncode = 0
        stdout = b""
        stderr = b""

    def _run(cmd, **kw):
        import os
        mount = cmd[cmd.index("-v") + 1]
        папка = mount[: mount.rfind(":/work")]
        написано.append({"cmd": cmd, "в_папке": sorted(os.listdir(папка)),
                         "рядом": sorted(os.listdir(os.path.dirname(папка)))})
        return _Прв()

    monkeypatch.setattr(_sp, "run", _run)
    з = "зло".encode("utf-8")
    out = sandbox.тул_исполнить("img:1", ["python", "x.py"], {},
                               файлы={"../побег.txt": base64.b64encode(з).decode(),
                                      "/abs.txt": base64.b64encode(з).decode(),
                                      "норм.csv": base64.b64encode("ок".encode("utf-8")).decode()})
    assert out["отклонены"] == ["../побег.txt"]
    в_папке = написано[0]["в_папке"]
    assert "норм.csv" in в_папке and "abs.txt" in в_папке, \
        "абсолютное имя нормализуется внутрь /work, '..' — мимо рабочей папки"
    assert "побег.txt" not in в_папке and "побег.txt" not in написано[0]["рядом"]
    assert sandbox.чистое_имя("a/../b") is None and sandbox.чистое_имя("data/в.csv") == "data/в.csv"


def test_раннер_сессионные_эндпоинты_и_жнец_на_месте():
    """Сторож: у раннера есть /session/{open,exec,close}, жнец томов и восстановление
    реестра из docker volume ls (тома переживают рестарт раннера)."""
    код = (КОРЕНЬ / "ops" / "sandbox-runner" / "runner.py").read_text(encoding="utf-8")
    for эп in ("/session/open", "/session/exec", "/session/close", "/session/list"):
        assert f'"{эп}"' in код, f"у раннера нет {эп}"
    assert "_жнец_проход" in код and "_восстановить_сессии" in код
    assert "abop-sbx-" in код, "тома сессий должны зваться с префиксом — жнец по нему ищет"


def test_тулы_сессий_описаны_и_за_guardrails():
    """Модель узнаёт о сессиях из DESCRIPTIONS, guardrails держат их как исполнение кода."""
    from server import guardrails, skill_tools
    for тул in ("sandbox_open", "sandbox_exec", "sandbox_close"):
        assert тул in skill_tools.DESCRIPTIONS
        правило = guardrails.TOOL_RULES.get(тул)
        assert правило and правило["min_trust"] == "user", f"{тул} без правила guardrails"


def test_run_tool_конверт_не_расширяется_сам():
    """Сессии навыку — только через конверт (tools: в frontmatter): без объявления тул
    «не разрешён», как у всякого инструмента ядра."""
    from server import skill_tools
    out = asyncio.run(skill_tools.run_tool("researcher", "sandbox_open", {}))
    assert "не разрешён" in out
