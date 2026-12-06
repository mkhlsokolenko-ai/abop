# -*- coding: utf-8 -*-
"""git-worktree на подзадачу (P1-8): у каждой подзадачи своя рабочая копия репозитория.

Проблема: два агента одного отдела в одном репо затирают файлы друг друга — общая
папка не различает «кто пишет». Решение Orca `orca worktree`, переведённое на нашу
архитектуру: подзадача с предметом «репо» получает **worktree** — отдельный checkout
на собственной ветке `abop/<подзадача>`; конфликта файлов на этапе работы нет в принципе.

Раскладка на диске (env `ABOP_WORKTREES_DIR`, по умолчанию временный каталог):

    <корень>/<safe(репо)>/base        — общий клон (объекты общие, checkout на базе)
    <корень>/<safe(репо)>/wt/<sid>    — рабочая копия подзадачи (git worktree)

Слияние — ТОЛЬКО через HITL (приёмка P1-8): закрытие подзадачи с открытым worktree
создаёт заявку «слить ветку» с diff-статистикой; approve — merge в базу, конфликт —
честный отказ с перечнем файлов (заявка остаётся человеку). Ручной merge-запрос —
тоже заявка: «слить» не является действием, которое система делает молча.

Хранение: PG `worktrees`; без PG — память (тесты/локальный режим), как systems_store.
Гонки: in-process замок на репо (первый clone и слияния); на проде webapi один процесс.
"""
from __future__ import annotations

import asyncio
import json
import re
import subprocess
import threading

from .config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS worktrees (
    id         TEXT PRIMARY KEY,
    subtask_id TEXT NOT NULL DEFAULT '',
    task_id    TEXT NOT NULL DEFAULT '',
    отдел      TEXT NOT NULL DEFAULT '',
    репо       TEXT NOT NULL DEFAULT '',
    ветка      TEXT NOT NULL DEFAULT '',
    база       TEXT NOT NULL DEFAULT 'main',
    путь       TEXT NOT NULL DEFAULT '',
    статус     TEXT NOT NULL DEFAULT 'открыта',
    создал     TEXT NOT NULL DEFAULT '',
    diff       TEXT NOT NULL DEFAULT '',
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""

_MEM: dict[str, dict] = {}
_КОЛОНКИ = ("id,subtask_id,task_id,отдел,репо,ветка,база,путь,статус,создал,diff,updated_at")
_ЗАМКИ: dict[str, threading.Lock] = {}
_ЗАМКИ_МУТЕКС = threading.Lock()

_КОРЕНЬ = settings.worktrees_dir


def _замок(ключ: str) -> threading.Lock:
    with _ЗАМКИ_МУТЕКС:
        if ключ not in _ЗАМКИ:
            _ЗАМКИ[ключ] = threading.Lock()
        return _ЗАМКИ[ключ]


def _safe(репо: str) -> str:
    """Имя репо → безопасный сегмент пути (буквы/цифры/тире) + короткий хэш от URL,
    чтобы два разных репо с похожими именами не сели в одну папку."""
    import hashlib
    н = re.sub(r"[^A-Za-z0-9]+", "-", str(репо or "").strip()).strip("-")[:48].lower() or "repo"
    х = hashlib.sha1(str(репо or "").encode("utf-8")).hexdigest()[:8]
    return f"{н}-{х}"


def _git(каталог: str, *арг: str, таймаут: int = 60) -> subprocess.CompletedProcess:
    """git -C <каталог> … — единая точка вызова. Ошибки git поднимаются RuntimeError:
    вызывающие превращают их в эскалацию/отказ заявки, а не в падение прогона."""
    пр = subprocess.run(["git", "-C", каталог, *арг], capture_output=True, timeout=таймаут)
    if пр.returncode != 0:
        хвост = (пр.stderr or b"").decode("utf-8", errors="replace").strip()[-300:]
        raise RuntimeError(f"git {' '.join(арг[:2])}: {хвост or 'код ' + str(пр.returncode)}")
    return пр


def _has_pg() -> bool:
    return bool(settings.pg_dsn)


def _row(r) -> dict:
    return {"id": r[0], "subtask_id": r[1], "task_id": r[2], "отдел": r[3], "репо": r[4],
            "ветка": r[5], "база": r[6], "путь": r[7], "статус": r[8], "создал": r[9],
            "diff": r[10], "updated_at": r[11].isoformat() if r[11] else None}


async def init() -> None:
    if _has_pg():
        from .db import _conn
        async with _conn() as conn:
            await conn.execute(SCHEMA)


async def get(wid: str) -> dict | None:
    if not _has_pg():
        return _MEM.get(str(wid or ""))
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute(f"SELECT {_КОЛОНКИ} FROM worktrees WHERE id=%s", (str(wid or ""),))
        r = await cur.fetchone()
    return _row(r) if r else None


async def для_подзадачи(subtask_id: str) -> dict | None:
    """Открытая копия подзадачи (одна — как и ветка). Закрытые/слитые в историю не попадают."""
    sid = str(subtask_id or "")
    if not _has_pg():
        return next((v for v in _MEM.values()
                     if v["subtask_id"] == sid and v["статус"] == "открыта"), None)
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute(
            f"SELECT {_КОЛОНКИ} FROM worktrees WHERE subtask_id=%s AND статус='открыта' "
            "ORDER BY updated_at DESC LIMIT 1", (sid,))
        r = await cur.fetchone()
    return _row(r) if r else None


async def список(отдел: str = "") -> list[dict]:
    """Копии по отделу; '*' — все. ABAC как у сессий/артефактов: чужой отдел не существует."""
    ряд = []
    if not _has_pg():
        ряд = list(_MEM.values())
    else:
        from .db import _conn
        async with _conn() as conn:
            cur = await conn.execute(f"SELECT {_КОЛОНКИ} FROM worktrees ORDER BY updated_at DESC")
            ряд = [_row(r) for r in await cur.fetchall()]
    к = str(отдел or "").strip()
    if к in ("*",):
        return ряд
    return [в for в in ряд if str(в.get("отдел") or "") in (к, "общий")]


async def _записать(вт: dict) -> dict:
    if not _has_pg():
        _MEM[вт["id"]] = dict(вт)
        return вт
    from .db import _conn
    async with _conn() as conn:
        await conn.execute(
            "INSERT INTO worktrees (id,subtask_id,task_id,отдел,репо,ветка,база,путь,статус,создал,diff,updated_at) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,now()) "
            "ON CONFLICT (id) DO UPDATE SET статус=EXCLUDED.статус, diff=EXCLUDED.diff, "
            "путь=EXCLUDED.путь, updated_at=now()",
            (вт["id"], вт["subtask_id"], вт["task_id"], вт["отдел"], вт["репо"], вт["ветка"],
             вт["база"], вт["путь"], вт["статус"], вт["создал"], вт["diff"]))
    return await get(вт["id"]) or вт


# ── ядро (синхронное: git локален и быстр; из async — через to_thread) ───────────────────


def _открыть_sync(отдел: str, репо: str, подзадача: str, база: str, карточка: dict) -> dict:
    import os
    корень_репо = os.path.join(_КОРЕНЬ, _safe(репо))
    base = os.path.join(корень_репо, "base")
    путь = os.path.join(корень_репо, "wt", подзадача)
    with _замок(_safe(репо)):
        if not os.path.isdir(os.path.join(base, ".git")):
            os.makedirs(корень_репо, exist_ok=True)
            _git(корень_репо, "clone", репо, base, таймаут=300)
            # base — место слияний: стоит на базовой ветке
            _git(base, "checkout", база)
        ветка = карточка["ветка"]
        try:
            _git(base, "worktree", "add", "-b", ветка, путь, база)
        except RuntimeError:
            # ветка уже есть (перезапуск без PG, ФС жива) — подключаем её копию
            _git(base, "worktree", "add", путь, ветка)
    карточка["путь"] = путь
    return карточка


async def открыть(*, отдел: str, репо: str, подзадача: str, задача: str = "",
                  база: str = "main", actor: str = "система") -> dict:
    """Рабочая копия подзадачи. Идемпотентно: открытая копия возвращается как есть."""
    import uuid
    репо = str(репо or "").strip()
    подзадача = str(подзадача or "").strip()
    if not репо or not подзадача:
        raise ValueError("worktree: нужны репо и подзадача")
    # подзадача уходит в путь (wt/<sid>) и имя ветки (abop/<sid>) — только безопасные
    # символы (аудит 06.12). Серверные id «sub-<hex>» проходят как есть.
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", подзадача):
        raise ValueError("подзадача: буквы/цифры/точка/дефис/подчёркивание, до 64 символов")
    уже = await для_подзадачи(подзадача)
    if уже:
        return уже
    вт = {"id": "wt-" + uuid.uuid4().hex[:10], "subtask_id": подзадача, "task_id": str(задача or ""),
          "отдел": str(отдел or "общий"), "репо": репо, "ветка": f"abop/{подзадача}",
          "база": str(база or "main").strip() or "main", "путь": "", "статус": "открыта",
          "создал": str(actor or ""), "diff": ""}
    вт = await asyncio.to_thread(_открыть_sync, вт["отдел"], репо, подзадача, вт["база"], вт)
    return await _записать(вт)


def _diff_sync(вт: dict) -> str:
    """Статистика изменений ветки против базы — текст для заявки слияния."""
    try:
        пр = _git(вт["путь"], "diff", "--stat", f"{вт['база']}...HEAD")
        текст = (пр.stdout or b"").decode("utf-8", errors="replace").strip()
        return текст[-600:] if текст else "изменений нет"
    except RuntimeError as ex:
        return f"diff недоступен: {str(ex)[:200]}"


async def diff(wid: str) -> str:
    вт = await get(wid)
    if not вт or вт.get("статус") != "открыта":
        return ""
    return await asyncio.to_thread(_diff_sync, вт)


def _слить_sync(вт: dict) -> dict:
    import os
    base = os.path.join(_КОРЕНЬ, _safe(вт["репо"]), "base")
    with _замок(_safe(вт["репо"])):
        # base — место слияния: вернуть на базовую ветку (мог отъехать прошлым merge-потоком)
        пр = subprocess.run(["git", "-C", base, "rev-parse", "--abbrev-ref", "HEAD"],
                            capture_output=True, timeout=30)
        if (пр.stdout or b"").decode().strip() != вт["база"]:
            _git(base, "checkout", вт["база"])
        мерж = subprocess.run(["git", "-C", base, "-c", "user.name=abop",
                               "-c", "user.email=abop@abop", "merge", "--no-ff", "-m",
                               f"merge {вт['ветка']} (ABOP {вт['subtask_id']})", вт["ветка"]],
                              capture_output=True, timeout=120)
    if мерж.returncode != 0:
        # конфликтные файлы читаем ДО abort — после их в индексе нет
        u = subprocess.run(["git", "-C", base, "diff", "--name-only", "--diff-filter=U"],
                           capture_output=True, timeout=30)
        файлы = [ф for ф in (u.stdout or b"").decode("utf-8", errors="replace").splitlines() if ф]
        subprocess.run(["git", "-C", base, "merge", "--abort"], capture_output=True, timeout=60)
        return {"ок": False, "файлы": файлы[:50],
                "почему": "конфликт слияния — правьте копию подзадачи и повторите заявку"}
    return {"ок": True}


async def слить(wid: str, actor: str = "оператор") -> dict:
    """Merge ветки подзадачи в базу. Конфликт НЕ поднимает исключение: это исход
    заявки, человек должен увидеть файлы, а не traceback."""
    вт = await get(wid)
    if not вт:
        raise ValueError("worktree не найден")
    if вт.get("статус") not in ("открыта", "конфликт"):
        # «конфликт» — рабочее состояние: человек правит копию и повторяет слияние
        raise ValueError(f"сливать можно только открытую копию, сейчас «{вт['статус']}»")
    итог = await asyncio.to_thread(_слить_sync, вт)
    вт["статус"] = "слита" if итог["ок"] else "конфликт"
    вт["diff"] = await asyncio.to_thread(_diff_sync, dict(вт, путь=вт["путь"])) if итог["ок"] else вт.get("diff") or ""
    await _записать(вт)
    итог["worktree"] = вт["id"]
    итог["ветка"] = вт["ветка"]
    итог["база"] = вт["база"]
    return итог


def _закрыть_sync(вт: dict) -> None:
    import os
    base = os.path.join(_КОРЕНЬ, _safe(вт["репо"]), "base")
    with _замок(_safe(вт["репо"])):
        subprocess.run(["git", "-C", base, "worktree", "remove", "--force", вт["путь"]],
                       capture_output=True, timeout=60)


async def закрыть(wid: str, *, причина: str = "", статус: str = "закрыта") -> dict:
    """Убрать рабочую копию (без слияния). Ветка остаётся в общем клоне — история не теряется.
    Статус выбирает вызывающий: «закрыта» (рука оператора) или «отклонена» (человек
    отказался от слияния заявкой)."""
    вт = await get(wid)
    if not вт:
        raise ValueError("worktree не найден")
    # «конфликт» закрывается тем же путём: человек отказался разбирать — копию убираем,
    # иначе (фикс аудита 06.12) она не закрывалась ни reject'ом заявки, ни DELETE-ручкой
    # (merge-заявку для конфликтной создать нельзя) и висела на диске навсегда.
    if вт.get("статус") in ("открыта", "конфликт"):
        await asyncio.to_thread(_закрыть_sync, вт)
        вт["статус"] = str(статус or "закрыта")
        if причина:
            вт["diff"] = str(причина)[:600]
        await _записать(вт)
    return вт


# ── агентская правка кода в копии (срез P1-1) ─────────────────────────────────────────────
# Инструменты навыка (worktree_files/read/edit/diff, диспетчеризация в skill_tools):
# модель адресует СВОЮ копию по id из блока «РАБОЧАЯ КОПИЯ» контекста задачи. Гейты — те
# же принципы, что у тулов и артефактов: копия чужого отдела неотличима от несуществующей;
# путь — только внутрь копии (realpath); правка — коммит в ветку подзадачи, слияние
# по-прежнему ТОЛЬКО заявкой HITL. Ошибки — ValueError с внятным текстом: вызывающий
# превращает их в наблюдение, а не в падение прогона.

_ПРЕДЕЛ_ЗАПИСИ = 200_000      # символов в «содержимое»/«новый»
_ПРЕДЕЛ_СТРОК = 800           # строк чтения за один вызов
_ПРЕДЕЛ_СПИСКА = 300          # файлов в ответе списка


async def _карточка_агента(копия: str, отдел: str) -> dict:
    """Копия для инструмента навыка: открытая, своего отдела, живая на диске."""
    import os
    вт = await get(str(копия or ""))
    if (not вт or вт.get("статус") != "открыта"
            or str(вт.get("отдел") or "") not in (str(отдел or ""), "общий")):
        # чужой = несуществующий: даже факт существования копии не раскрываем
        raise ValueError("рабочая копия не найдена: укажите id своей копии из блока "
                         "«РАБОЧАЯ КОПИЯ РЕПОЗИТОРИЯ» контекста задачи")
    if not os.path.isdir(str(вт.get("путь") or "")):
        raise ValueError("папка рабочей копии недоступна — сообщите в результате")
    return вт


def _путь_в_копии(вт: dict, путь: str) -> tuple[str, str]:
    """(абсолютный, относительный) путь файла внутри копии; выход за пределы — отказ."""
    import os
    отн = str(путь or "").strip().replace("\\", "/").lstrip("/")
    if not отн:
        raise ValueError("не указан путь файла внутри рабочей копии")
    полный = os.path.realpath(os.path.join(str(вт["путь"]), *отн.split("/")))
    корень = os.path.realpath(str(вт["путь"]))
    if not полный.startswith(корень + os.sep):
        raise ValueError("путь вне рабочей копии — работайте в своей папке")
    return полный, отн


async def инструменты_список(копия: str, отдел: str, фильтр: str = "") -> dict:
    вт = await _карточка_агента(копия, отдел)
    пр = _git(вт["путь"], "ls-files")
    ряд = [ф for ф in (пр.stdout or b"").decode("utf-8", errors="replace").splitlines() if ф]
    if str(фильтр or "").strip():
        к = str(фильтр).strip().lower()
        ряд = [ф for ф in ряд if к in ф.lower()]
    return {"копия": вт["id"], "ветка": вт["ветка"], "база": вт["база"],
            "файлов": len(ряд), "список": ряд[:_ПРЕДЕЛ_СПИСКА]}


async def инструменты_чтение(копия: str, отдел: str, путь: str,
                             смещение: int = 0, строк: int = 200) -> dict:
    import os
    вт = await _карточка_агента(копия, отдел)
    полный, отн = _путь_в_копии(вт, путь)
    if not os.path.isfile(полный):
        return {"error": f"файла «{отн}» нет в копии — список файлов: worktree_files"}
    try:
        with open(полный, encoding="utf-8", errors="replace") as ф:
            текст = ф.read()
    except OSError as ex:
        return {"error": f"файл не читается: {ex}"}
    строки = текст.splitlines()
    смещ = max(0, int(смещение or 0))
    лимит = min(max(1, int(строк or 200)), _ПРЕДЕЛ_СТРОК)
    срез = строки[смещ:смещ + лимит]
    return {"копия": вт["id"], "файл": отн, "строк_всего": len(строки),
            "смещение": смещ, "строк": len(срез), "текст": "\n".join(срез)}


async def инструменты_правка(копия: str, отдел: str, путь: str, *, старый: str = "",
                             новый: str = "", содержимое: str = "",
                             actor: str = "", навык: str = "") -> dict:
    """Правка файла копии: точная замена фрагмента (ровно одно вхождение) или запись
    файла целиком. Правка — коммит в ветку подзадачи; слияние — только заявкой HITL."""
    import os
    вт = await _карточка_агента(копия, отдел)
    полный, отн = _путь_в_копии(вт, путь)
    if len(содержимое) > _ПРЕДЕЛ_ЗАПИСИ or len(новый) > _ПРЕДЕЛ_ЗАПИСИ:
        return {"error": f"правка больше {_ПРЕДЕЛ_ЗАПИСИ} символов — режьте на части"}
    if содержимое:
        if os.path.dirname(полный):
            os.makedirs(os.path.dirname(полный), exist_ok=True)
        текст = содержимое
    else:
        if not старый or not новый:
            return {"error": 'args: {"копия":"wt-…","путь":"…","старый":"точный фрагмент",'
                             '"новый":"…"} или {"содержимое":"…"} для записи файла целиком'}
        if not os.path.isfile(полный):
            return {"error": f"файла «{отн}» нет — сначала прочитайте его (worktree_read)"}
        with open(полный, encoding="utf-8", errors="replace") as ф:
            текст = ф.read()
        n = текст.count(старый)
        if n != 1:
            return {"error": f"фрагмент встречается {n} раз — возьмите фрагмент, "
                             "который в файле один"}
        текст = текст.replace(старый, новый, 1)
    with open(полный, "w", encoding="utf-8") as ф:
        ф.write(текст)
    _git(вт["путь"], "add", "--", отн)
    _git(вт["путь"], "-c", "user.name=abop", "-c", "user.email=abop@worktree",
         "commit", "-m", f"abop: {отн} ({навык or 'навык'})")
    пр = _git(вт["путь"], "rev-parse", "--short", "HEAD")
    return {"ок": True, "копия": вт["id"], "файл": отн,
            "коммит": (пр.stdout or b"").decode("utf-8", errors="replace").strip(),
            "примечание": "правка в ветке подзадачи; слияние — заявкой через человека"}


async def инструменты_различие(копия: str, отдел: str) -> dict:
    """Diff ветки подзадачи против базы — то, что увидит человек в заявке на слияние."""
    вт = await _карточка_агента(копия, отдел)
    try:
        пр = _git(вт["путь"], "diff", f"{вт['база']}...HEAD")
    except RuntimeError as ex:
        return {"error": f"diff недоступен: {str(ex)[:200]}"}
    текст = (пр.stdout or b"").decode("utf-8", errors="replace").strip()
    return {"копия": вт["id"], "ветка": вт["ветка"], "база": вт["база"],
            "изменений": len(текст.splitlines()) if текст else 0,
            "diff": текст[-3800:] if текст else "изменений нет"}
