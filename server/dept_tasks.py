# -*- coding: utf-8 -*-
"""Задачи отдела и их подзадачи (шаг 5 «Отделов агентов», docs/OTDELY_AGENTOV.md §4).

Задача — то, что человек отдал отделу. Супервайзер раскладывает её на ПОДЗАДАЧИ, каждая из
которых объявляет РЕЗУЛЬТАТ («нужен такой-то артефакт»), а не шаги: у подзадачи есть вид
артефакта, критерии готовности (DoD), исполнитель и счётчик попыток. Подзадача — не прогон:
прогон — способ её выполнить, и исполнитель волен выбрать другой путь, если результат тот же.

Две попытки — обязательный предел из плана (§4.5): без него супервайзер и исполнитель гоняют
работу по кругу за деньги владельца. Не вышло за две — эскалация человеку, и это законный исход.
"""
from __future__ import annotations

import json

from .config import settings

from . import tenancy

SCHEMA = """
CREATE TABLE IF NOT EXISTS dept_tasks (
    id         TEXT PRIMARY KEY,
    отдел      TEXT NOT NULL,
    текст      TEXT NOT NULL,
    предмет    JSONB NOT NULL DEFAULT '{}'::jsonb,
    статус     TEXT NOT NULL DEFAULT 'в работе',
    создал     TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
ALTER TABLE dept_tasks ADD COLUMN IF NOT EXISTS tenant TEXT NOT NULL DEFAULT 'default';
CREATE INDEX IF NOT EXISTS idx_dept_tasks ON dept_tasks (отдел, created_at);
CREATE TABLE IF NOT EXISTS dept_subtasks (
    id        TEXT PRIMARY KEY,
    task_id   TEXT NOT NULL,
    вид       TEXT NOT NULL,
    критерии  JSONB NOT NULL DEFAULT '[]'::jsonb,
    навык     TEXT,
    агент     TEXT,
    прогон    TEXT,
    попытка   INT NOT NULL DEFAULT 0,
    статус    TEXT NOT NULL DEFAULT 'в очереди',
    причины   JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
ALTER TABLE dept_subtasks ADD COLUMN IF NOT EXISTS маршрут JSONB NOT NULL DEFAULT '{}'::jsonb;
CREATE INDEX IF NOT EXISTS idx_dept_subtasks ON dept_subtasks (task_id);
"""

_MEM_T: dict[str, list] = {}
_MEM_S: dict[str, list] = {}

ПОПЫТОК_МАКС = 2


def _has_pg() -> bool:
    return bool(settings.pg_dsn)


async def init() -> None:
    """Создать таблицы задач. Без вызова из стартовой цепочки web_api таблицы на проде
    не существуют — живой цикл поймал это первым же INSERT (UndefinedTable)."""
    if not _has_pg():
        return
    from .db import _conn
    async with _conn() as conn:
        await conn.execute(SCHEMA)


def _row(r, cols) -> dict:
    out = {}
    for i, c in enumerate(cols):
        v = r[i]
        if isinstance(v, str) and c in ("предмет", "критерии", "причины", "маршрут"):
            try:
                v = json.loads(v)
            except Exception:  # noqa: BLE001
                v = v
        out[c] = v
    return out


async def создать_задачу(отдел: str, текст: str, предмет: dict, создал: str) -> dict:
    import uuid
    tid = "task-" + uuid.uuid4().hex[:10]
    row = {"id": tid, "отдел": отдел, "текст": текст, "предмет": предмет or {},
           "статус": "в работе", "создал": создал, "подзадач": 0}
    if not _has_pg():
        _MEM_T.setdefault(tenancy.ключ_памяти("t"), []).append(dict(row))
        return row
    from .db import _conn
    async with _conn() as conn:
        await conn.execute(
            "INSERT INTO dept_tasks(id,отдел,текст,предмет,статус,создал,tenant) VALUES(%s,%s,%s,%s,%s,%s,%s)",
            (tid, отдел, текст, json.dumps(row["предмет"], ensure_ascii=False), row["статус"], создал, tenancy.текущий()))
    return row


async def создать_подзадачу(task_id: str, вид: str, критерии: list, навык: str = "",
                            агент: str = "", прогон: str = "", *, маршрут: dict | None = None,
                            статус: str = "в очереди") -> dict:
    import uuid
    sid = "sub-" + uuid.uuid4().hex[:10]
    row = {"id": sid, "task_id": task_id, "вид": вид, "критерии": критерии, "навык": навык,
           "агент": агент, "прогон": прогон, "попытка": 0, "статус": статус, "причины": [], "маршрут": маршрут or {}}
    if not _has_pg():
        _MEM_S.setdefault("s", []).append(dict(row))
        return row
    from .db import _conn
    async with _conn() as conn:
        await conn.execute(
            "INSERT INTO dept_subtasks(id,task_id,вид,критерии,навык,агент,прогон,попытка,статус,причины,маршрут) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (sid, task_id, вид, json.dumps(критерии, ensure_ascii=False), навык, агент, прогон,
             0, row["статус"], "[]", json.dumps(row["маршрут"])))
    return row


async def переход(под: dict, **поля) -> dict | None:
    """CAS для decision: запоздалое событие не меняет новую итерацию того же шага."""
    if not поля.keys() <= {'статус', 'причины', 'маршрут', 'навык', 'вид', 'агент', 'прогон', 'попытка'}:
        raise ValueError('неизвестное поле перехода')
    ключи = ('id', 'task_id', 'статус', 'прогон', 'попытка', 'маршрут')
    if под['маршрут'].get('tenant') != tenancy.текущий():
        return None
    if not _has_pg():
        if not await задача(под['task_id']):
            return None
        for row in _MEM_S.get('s', []):
            if all(row[k] == под[k] for k in ключи):
                row.update(поля)
                return dict(row)
        return None
    from .db import _conn
    set_sql = ', '.join(f'{k}=%s' for k in поля)
    where = ' AND '.join(f'{k}=%s' for k in ключи)
    args = [json.dumps(v) if isinstance(v, (list, dict)) else v
            for v in [*поля.values(), *(под[k] for k in ключи)]]
    async with _conn() as conn:
        cur = await conn.execute(f'UPDATE dept_subtasks SET {set_sql} WHERE {where} '
                                 'AND EXISTS (SELECT 1 FROM dept_tasks t WHERE t.id=dept_subtasks.task_id '
                                 'AND t.tenant=%s) RETURNING id', (*args, tenancy.текущий()))
        return dict(под, **поля) if await cur.fetchone() else None


async def обновить_подзадачу(sid: str, **поля) -> dict | None:
    если = ", ".join(f"{k}=%s" for k in поля)
    if not _has_pg():
        for x in _MEM_S.get("s", []):
            if x["id"] == sid:
                x.update(поля)
                return dict(x)
        return None
    from .db import _conn
    args = []
    for k, v in поля.items():
        args.append(json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v)
    args.append(sid)
    async with _conn() as conn:
        cur = await conn.execute(f"UPDATE dept_subtasks SET {если} WHERE id=%s RETURNING *", tuple(args))
        r = await cur.fetchone()
    if not r:
        return None
    return _row(r, ("id", "task_id", "вид", "критерии", "навык", "агент", "прогон", "попытка",
                    "статус", "причины", "created_at", "маршрут"))


async def задача(tid: str) -> dict | None:
    if not _has_pg():
        for x in _MEM_T.get(tenancy.ключ_памяти("t"), []):
            if x["id"] == tid:
                return dict(x)
        return None
    from .db import _conn
    cols = ("id", "отдел", "текст", "предмет", "статус", "создал", "created_at")
    async with _conn() as conn:
        cur = await conn.execute(
            "SELECT id,отдел,текст,предмет,статус,создал,created_at FROM dept_tasks WHERE id=%s AND tenant=%s", (tid, tenancy.текущий()))
        r = await cur.fetchone()
    return _row(r, cols) if r else None


async def подзадачи(task_id: str) -> list[dict]:
    if not _has_pg():
        return [dict(x) for x in _MEM_S.get("s", []) if x["task_id"] == task_id]
    from .db import _conn
    cols = ("id", "task_id", "вид", "критерии", "навык", "агент", "прогон", "попытка", "статус",
            "причины", "created_at", "маршрут")
    async with _conn() as conn:
        cur = await conn.execute(
            "SELECT id,task_id,вид,критерии,навык,агент,прогон,попытка,статус,причины,created_at,маршрут "
            "FROM dept_subtasks WHERE task_id=%s ORDER BY id", (task_id,))
        rows = await cur.fetchall()
    return [_row(r, cols) for r in rows]


async def подзадачи_по_прогону(job_id: str) -> list[dict]:
    """Подзадачи, исполнение которых сидит в этом задании очереди. Нужно событийной
    DoD-проверке (FR-2): завершение джоба должно найти свою подзадачу без опроса журналов."""
    if not _has_pg():
        return [dict(x) for x in _MEM_S.get("s", []) if x.get("прогон") == job_id]
    from .db import _conn
    cols = ("id", "task_id", "вид", "критерии", "навык", "агент", "прогон", "попытка", "статус",
            "причины", "created_at", "маршрут")
    async with _conn() as conn:
        cur = await conn.execute(
            "SELECT id,task_id,вид,критерии,навык,агент,прогон,попытка,статус,причины,created_at,маршрут "
            "FROM dept_subtasks WHERE прогон=%s ORDER BY id", (job_id,))
        rows = await cur.fetchall()
    return [_row(r, cols) for r in rows]


async def висячие() -> list[dict]:
    """Подзадачи в работе: их статусы может двигать только факт — завершение задания,
    эскалация или срок. Читает подметальщик FR-2 (страховка пропущенных событий)."""
    if not _has_pg():
        return [dict(x) for x in _MEM_S.get("s", [])
                if x.get("статус") in ("в очереди", "возврат") and x.get("прогон")]
    from .db import _conn
    cols = ("id", "task_id", "прогон", "статус")
    async with _conn() as conn:
        cur = await conn.execute(
            "SELECT id,task_id,прогон,статус FROM dept_subtasks "
            "WHERE статус IN ('в очереди','возврат') AND прогон IS NOT NULL AND прогон<>''")
        rows = await cur.fetchall()
    return [_row(r, cols) for r in rows]


async def задачи_отдела(отдел: str, limit: int = 50) -> list[dict]:
    if not _has_pg():
        return [dict(x) for x in reversed(_MEM_T.get(tenancy.ключ_памяти("t"), [])) if x["отдел"] == отдел][:limit]
    from .db import _conn
    cols = ("id", "отдел", "текст", "предмет", "статус", "создал", "created_at")
    async with _conn() as conn:
        cur = await conn.execute(
            "SELECT id,отдел,текст,предмет,статус,создал,created_at FROM dept_tasks "
            "WHERE отдел=%s AND tenant=%s ORDER BY created_at DESC LIMIT %s", (отдел, tenancy.текущий(), int(limit)))
        rows = await cur.fetchall()
    return [_row(r, cols) for r in rows]


async def захватить(sid: str, статус: str, попытка: int) -> bool:
    """Событие, подметальщик и карточка могут одновременно увидеть один результат."""
    if not _has_pg():
        for row in _MEM_S.get("s", []):
            if row["id"] == sid and row["статус"] == статус and row["попытка"] == попытка:
                row["статус"] = "запуск"
                return True
        return False
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute("UPDATE dept_subtasks SET статус='запуск' "
                                 "WHERE id=%s AND статус=%s AND попытка=%s RETURNING id",
                                 (sid, статус, попытка))
        return bool(await cur.fetchone())
