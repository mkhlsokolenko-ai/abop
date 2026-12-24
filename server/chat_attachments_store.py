# -*- coding: utf-8 -*-
"""Вложения чата веб-версии: текст прикреплённого файла — в контекст разговора.

В приложении вложения вёл сайдкар в своём SQLite (`attach_file` в desktop/sidecar/modules/chat/
module.py), а веб-версия на те же ручки отвечала 501 «только в приложении»: композер показывал
«Файл не прикрепился», агент уходил в прогон на одном тексте поручения и возвращал оценку прежней
заявки (жалоба владельца 20.12). Вложение — работа, а не настройка: в вебе оно работает.
Хранение — Postgres (`web_chat_attachment`), без базы (стенд, тесты) — память процесса.

Хранится извлечённый текст (pdf/docx/xlsx/xls/txt/md/csv/json) и ОРИГИНАЛ файла: байты лежат
в PG и на диске (`ABOP_UPLOADS_DIR`, по умолчанию `~/.ape/uploads` — том `abop_ape`), потому
что рецепты Data Plane читают сам файл (карточка счёта, ОСВ, справочник), а не пересказ текста.
Для внешнего `files/{id}/raw` оригинал по-прежнему отдаёт только приложение.
NUL вырезается до записи: контекст вложения уезжает в payload прогона, а PG \\x00 не хранит
(15.12 у Димы любой запуск агента падал 500 именно из-за этого).
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import os
import time

from .config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS web_chat_attachment (
    id          BIGSERIAL PRIMARY KEY,
    owner       TEXT NOT NULL,
    thread_id   BIGINT NOT NULL,
    name        TEXT NOT NULL,
    chars       INT NOT NULL DEFAULT 0,
    content     TEXT NOT NULL,
    path        TEXT NOT NULL DEFAULT '',
    size        BIGINT NOT NULL DEFAULT 0,
    raw         BYTEA,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS web_chat_attachment_thread ON web_chat_attachment (owner, thread_id, id);
ALTER TABLE web_chat_attachment ADD COLUMN IF NOT EXISTS path TEXT NOT NULL DEFAULT '';
ALTER TABLE web_chat_attachment ADD COLUMN IF NOT EXISTS size BIGINT NOT NULL DEFAULT 0;
ALTER TABLE web_chat_attachment ADD COLUMN IF NOT EXISTS raw BYTEA;
"""

TTL = 30 * 24 * 3600.0          # вложение живёт, пока жив разговор; старше месяца — убрать
MEM_MAX = 2048                  # без базы — столько вложений держим в памяти процесса
БЮДЖЕТ = 100000                 # символов вложений в контекст (в приложении — `_ATTACH_BUDGET`); было 24000 (слово владельца 22.12)
B64_МАКС = 16 * 1024 * 1024     # base64 из композера (≈12 МБ файла) — потолок приёма, не хранения

_MEM: dict[int, dict] = {}      # id → {id, owner, thread_id, name, chars, content, path, size, raw, created_at}
_СЧЁТ: list[int] = [0]


def _has_pg() -> bool:
    return bool(settings.pg_dsn)


async def init() -> None:
    if not _has_pg():
        return
    from .db import _conn
    async with _conn() as conn:
        await conn.execute(SCHEMA)


def чистый(т: str) -> str:
    return (т or "").replace("\x00", "")


def _каталог_оригиналов() -> str:
    """Куда кладём оригиналы для рецептов. По умолчанию `~/.ape/uploads` — тот же том, что
    `~/.ape/data` (в проде `abop_ape`), поэтому файл переживает пересоздание контейнера."""
    кат = os.environ.get("ABOP_UPLOADS_DIR") or os.path.join(os.path.expanduser("~"), ".ape", "uploads")
    os.makedirs(кат, exist_ok=True)
    return кат


def _безопасное_имя(имя: str) -> str:
    base = os.path.basename(str(имя or "").replace("\\", "/")) or "file"
    очищ = "".join(c if (c.isalnum() or c in "._- ") else "_" for c in base).strip(" .")
    return (очищ or "file")[:120]


def _сохранить_оригинал(raw: bytes, имя: str) -> tuple[str, int]:
    """Оригинал на диске: имя = sha256 + безопасное имя. Повторная загрузка тех же байтов
    переиспользует файл. Возвращает (путь, размер)."""
    кат = _каталог_оригиналов()
    путь = os.path.join(кат, hashlib.sha256(raw).hexdigest()[:24] + "_" + _безопасное_имя(имя))
    if not os.path.exists(путь) or os.path.getsize(путь) != len(raw):
        tmp = f"{путь}.{time.time_ns()}.tmp"
        with open(tmp, "wb") as f:
            f.write(raw)
        os.replace(tmp, путь)
    return путь, len(raw)


def _файл_карточка(з: dict) -> dict:
    имя = str(з.get("name") or "")
    return {"id": з["id"], "name": имя,
            "ext": имя.rsplit(".", 1)[-1].lower() if "." in имя else "",
            "path": з.get("path") or "", "size": int(з.get("size") or len(з.get("raw") or b"") or 0),
            "chars": int(з.get("chars") or 0), "thread_id": int(з.get("thread_id") or 0),
            "owner": з.get("owner") or "", "created_at": float(з.get("created_at") or 0)}


# ── извлечение текста ─────────────────────────────────────────────────────────────────────────────

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def текст_docx(raw: bytes) -> str:
    """Текст .docx стандартной библиотекой: python-docx в образе webapi нет, а документ — это zip
    с word/document.xml. Абзацы — по порядку тела, таблицы — строками через « | »."""
    import io
    import xml.etree.ElementTree as ET
    import zipfile
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        корень = ET.fromstring(z.read("word/document.xml"))

    def абзац(p) -> str:
        return "".join(т.text or "" for т in p.iter(_W + "t"))

    строки: list[str] = []
    тело = корень.find(_W + "body")
    for уз in (тело if тело is not None else корень):
        if уз.tag == _W + "p":
            т = абзац(уз)
            if т.strip():
                строки.append(т)
        elif уз.tag == _W + "tbl":
            for строка in уз.iter(_W + "tr"):
                ячейки = [" ".join(абзац(p) for p in яч.findall(_W + "p")).strip()
                          for яч in строка.findall(_W + "tc")]
                if any(ячейки):
                    строки.append(" | ".join(ячейки))
    return "\n".join(строки).strip()


def извлечь_текст(имя: str, raw: bytes) -> str:
    """Текст файла по расширению — как `_extract_text` сайдкара: pdf (pypdf), docx, xlsx (openpyxl),
    xls (xlrd, старый BIFF — выгрузки 1С), остальное — как текст. Бинарник без текстового слоя
    отвергается, а не тащится мусором."""
    import io
    ext = (имя.rsplit(".", 1)[-1] if "." in имя else "").lower()
    if ext == "pdf":
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(raw))
        return чистый("\n".join((p.extract_text() or "") for p in reader.pages).strip())
    if ext == "docx":
        return чистый(текст_docx(raw))
    if ext == "xlsx":
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
        out = []
        for ws in wb.worksheets:
            out.append(f"[Лист: {ws.title}]")
            for row in ws.iter_rows(values_only=True):
                ячейки = [str(c) for c in row if c is not None]
                if ячейки:
                    out.append(" | ".join(ячейки))
        wb.close()
        return чистый("\n".join(out).strip())
    if ext == "xls":
        # Старый .xls (BIFF, Excel 97–2003): выгрузки 1С и «сохранить как книгу Excel 97» — не zip,
        # openpyxl его не читает, а ветка «как текст» видела NUL и отвергала файл (жалоба 22.12).
        import xlrd
        wb = xlrd.open_workbook(file_contents=raw)
        out = []
        for ws in wb.sheets():
            out.append(f"[Лист: {ws.name}]")
            for r in range(ws.nrows):
                ячейки = []
                for я in ws.row(r):
                    if я.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK, xlrd.XL_CELL_ERROR):
                        continue
                    v = я.value
                    if я.ctype == xlrd.XL_CELL_NUMBER and float(v).is_integer():
                        v = int(v)                       # 10.0 → «10», как в xlsx-ветке
                    elif я.ctype == xlrd.XL_CELL_DATE:
                        try:
                            v = xlrd.xldate_as_datetime(v, wb.datemode).strftime("%Y-%m-%d")
                        except Exception:  # noqa: BLE001 — дата не распозналась: оставить как есть
                            pass
                    ячейки.append(str(v))
                if ячейки:
                    out.append(" | ".join(ячейки))
        return чистый("\n".join(out).strip())
    # Текстовые форматы. UTF-16 с BOM (выгрузки 1С, «текст Юникод» из Excel) раньше падал в
    # utf-8-replace: мусор с NUL уезжал в контекст и ронял запись прогона. Не-UTF-8 (cp1251 —
    # выгрузки 1С и «сохранить как CSV» в русской Windows) читаем как cp1251, а не кракозябрами.
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return чистый(raw.decode("utf-16", "replace").strip())
    if b"\x00" in raw[:4096]:
        raise ValueError("файл похож на бинарный без текстового слоя — конвертируйте в pdf/docx/xlsx или txt")
    try:
        т = raw.decode("utf-8")
    except UnicodeDecodeError:
        т = raw.decode("cp1251", "replace")
    return чистый(т.strip())


async def положить_файл(владелец: str, thread_id: int, имя: str, data_b64: str) -> tuple[dict | None, str | None]:
    """Файл из композера (base64) → извлечённый текст в стор: `(карточка, None)` либо `(None, причина)`.
    Извлечение — в потоке: pdf на сотни страниц разбирается не мгновенно, цикл не ждёт."""
    b64 = str(data_b64 or "")
    if len(b64) > B64_МАКС:
        return None, f"файл больше {B64_МАКС * 3 // 4 // (1024 * 1024)} МБ — приложите меньший или фрагмент"
    try:
        raw = base64.b64decode(b64, validate=False)
    except (ValueError, TypeError) as e:
        return None, f"не удалось прочитать файл: {type(e).__name__}: {e}"
    if not raw:
        return None, "файл пуст"
    try:
        текст = await asyncio.to_thread(извлечь_текст, имя, raw)
    except Exception as e:  # noqa: BLE001 — понятная ошибка, не 500
        return None, f"не удалось извлечь текст: {type(e).__name__}: {e}"
    if not текст:
        return None, "в файле не найден текстовый слой (возможно скан — нужен OCR)"
    # Полный текст, без среза: «Карточка счета 51» — 2.4 млн знаков, и обрезать документ при
    # приёме незачем (сайдкар тоже хранит целиком); в контекст всё равно идёт голова (БЮДЖЕТ).
    карточка = await _записать(владелец, thread_id, имя, текст, raw)
    signals = None
    if имя.lower().endswith((".xls", ".xlsx")):
        header = " ".join(текст[:4096].lower().replace("ё", "е").replace("_", " ").split())
        signals = [kind for kind, terms in (
            ("card", ("период", "документ", "аналитика дт", "аналитика кт")),
            ("balance", ("дебет | кредит | дебет | кредит | дебет | кредит",)),
        ) if all(term in header for term in terms)]
        if "вид движения" in header and ("наименование" in header or "статья ддс" in header):
            signals.append("articles")
        if ("дата" in header and ("вид операции" in header or "тип операции" in header)
                and any(k in header for k in ("банковский счет", "расчетный счет", "счет организации"))):
            signals.append("bank")
    if signals is not None:
        карточка = dict(карточка, signals=signals)
    return карточка, None


# ── стор ──────────────────────────────────────────────────────────────────────────────────────────

async def положить(владелец: str, thread_id: int, имя: str, текст: str,
                   raw: bytes | None = None) -> dict:
    """Записать вложение; вернёт карточку `{id, name, chars, created_at}`. Заодно убирает сгоревшие.
    `raw` — исходные байты файла; без него сохраняется UTF-8 текст (вложение пришло текстом)."""
    return await _записать(владелец, thread_id, имя, текст, raw)


async def _записать(владелец: str, thread_id: int, имя: str, текст: str,
                    raw: bytes | None = None) -> dict:
    сейчас = time.time()
    текст = чистый(текст)
    if raw is None:
        raw = текст.encode("utf-8")
    try:
        путь, размер = await asyncio.to_thread(_сохранить_оригинал, raw, имя)
    except OSError:
        путь, размер = "", len(raw)
    if not _has_pg():
        _убрать_старые_памяти(сейчас)
        _СЧЁТ[0] += 1
        з = {"id": _СЧЁТ[0], "owner": владелец, "thread_id": int(thread_id), "name": имя[:255],
             "chars": len(текст), "content": текст, "path": путь, "size": размер, "raw": raw,
             "created_at": сейчас}
        _MEM[з["id"]] = з
        if len(_MEM) > MEM_MAX:
            for к in sorted(_MEM, key=lambda x: _MEM[x]["created_at"])[: len(_MEM) - MEM_MAX]:
                _MEM.pop(к, None)
        return карточка(з)
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute(
            "INSERT INTO web_chat_attachment (owner, thread_id, name, chars, content, path, size, raw, created_at) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,to_timestamp(%s)) RETURNING id",
            (владелец, int(thread_id), имя[:255], len(текст), текст, путь, размер, raw, сейчас))
        ид = (await cur.fetchone())[0]
        await conn.execute("DELETE FROM web_chat_attachment WHERE created_at < to_timestamp(%s)", (сейчас - TTL,))
    return {"id": ид, "name": имя[:255], "chars": len(текст), "created_at": сейчас}


async def список(владелец: str, thread_id: int) -> list[dict]:
    """Вложения треда по порядку прикрепления — `{id, name, chars, chunks, created_at}` (как сайдкар)."""
    if not _has_pg():
        return [карточка(з) for з in sorted(_MEM.values(), key=lambda x: x["id"])
                if з["owner"] == владелец and з["thread_id"] == int(thread_id)]
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute(
            "SELECT id, name, chars, extract(epoch from created_at) FROM web_chat_attachment "
            "WHERE owner=%s AND thread_id=%s ORDER BY id", (владелец, int(thread_id)))
        строки = await cur.fetchall()
    return [{"id": s[0], "name": s[1], "chars": s[2], "chunks": 0, "created_at": float(s[3])} for s in строки]


async def файлы(владелец: str, ids: list[int] | None = None, thread_id: int | None = None) -> list[dict]:
    """Внутренние карточки вложений с путём к ОРИГИНАЛУ на диске — для загрузки в рецепты Data Plane.
    Только свои вложения (`владелец`); `ids` сужает набор, `thread_id` — вложения треда. Если файла
    на диске уже нет (пересоздание контейнера, другой воркер), он восстанавливается из байтов в PG."""
    ид_набор = {int(x) for x in (ids or [])}
    if ids is not None and not ид_набор:
        return []
    if not _has_pg():
        _убрать_старые_памяти(time.time())
        найдено = [з for з in sorted(_MEM.values(), key=lambda x: x["id"])
                   if з["owner"] == владелец
                   and (thread_id is None or з["thread_id"] == int(thread_id))
                   and (ids is None or з["id"] in ид_набор)]
        out = []
        for з in найдено:
            if not з.get("path") or not os.path.exists(з["path"]):
                raw = з.get("raw") or (з.get("content") or "").encode("utf-8")
                try:
                    з["path"], з["size"] = await asyncio.to_thread(_сохранить_оригинал, raw, з["name"])
                    з["raw"] = raw
                except OSError:
                    continue
            out.append(_файл_карточка(з))
        return out
    from .db import _conn
    условия, аргументы = ["owner=%s"], [владелец]
    if thread_id is not None:
        условия.append("thread_id=%s")
        аргументы.append(int(thread_id))
    if ids is not None:
        условия.append("id = ANY(%s)")
        аргументы.append(sorted(ид_набор))
    async with _conn() as conn:
        cur = await conn.execute(
            "SELECT id, owner, thread_id, name, chars, content, path, size, raw, "
            "extract(epoch from created_at) FROM web_chat_attachment WHERE "
            + " AND ".join(условия) + " ORDER BY id", tuple(аргументы))
        строки = await cur.fetchall()
        out = []
        for s in строки:
            имя, путь = str(s[3] or ""), str(s[6] or "")
            raw = s[8]
            if isinstance(raw, memoryview):
                raw = bytes(raw)
            if not raw:
                raw = str(s[5] or "").encode("utf-8")
            if not путь or not os.path.exists(путь):
                try:
                    путь, размер = await asyncio.to_thread(_сохранить_оригинал, raw, имя)
                except OSError:
                    continue
                await conn.execute("UPDATE web_chat_attachment SET path=%s, size=%s WHERE id=%s",
                                   (путь, размер, s[0]))
            out.append(_файл_карточка({
                "id": s[0], "owner": s[1], "thread_id": s[2], "name": имя, "chars": s[4],
                "path": путь, "size": s[7] or len(raw), "created_at": float(s[9] or 0)}))
    return out


async def убрать(владелец: str, thread_id: int, ид: int) -> bool:
    """Убрать вложение из контекста разговора; чужое не трогает. True — было и убрано."""
    if not _has_pg():
        з = _MEM.get(int(ид))
        if not з or з["owner"] != владелец or з["thread_id"] != int(thread_id):
            return False
        _MEM.pop(int(ид), None)
        return True
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute(
            "DELETE FROM web_chat_attachment WHERE id=%s AND owner=%s AND thread_id=%s",
            (int(ид), владелец, int(thread_id)))
        return bool(cur.rowcount)


async def контекст(владелец: str, thread_id: int, бюджет: int = БЮДЖЕТ) -> str:
    """Блок вложений для промпта: `ПРИЛОЖЕННЫЕ ДОКУМЕНТЫ …` — пусто, если вложений нет или бюджет ≤ 0."""
    if бюджет <= 0:
        return ""
    if not _has_pg():
        строки = [(з["name"], з["content"]) for з in sorted(_MEM.values(), key=lambda x: x["id"])
                  if з["owner"] == владелец and з["thread_id"] == int(thread_id)]
    else:
        from .db import _conn
        async with _conn() as conn:
            cur = await conn.execute(
                "SELECT name, content FROM web_chat_attachment WHERE owner=%s AND thread_id=%s ORDER BY id",
                (владелец, int(thread_id)))
            строки = [(s[0], s[1]) for s in await cur.fetchall()]
    return блок(строки, бюджет)


def блок(вложения: list[tuple[str, str]], бюджет: int = БЮДЖЕТ) -> str:
    """Влезает — файлы идут ЦЕЛИКОМ; не влезает — голова каждого, и это сказано в самом тексте
    («фрагмент»): семантического поиска по вложению нет, и обещать его в комментарии хуже, чем молчать.
    Бюджет соблюдается строго: в прогоне контекст режет платформа (20 000), и вопрос поручения,
    который идёт после блока, не должен выпадать из-за вложения."""
    вложения = [(имя, чистый(текст)) for имя, текст in вложения if текст]
    шапка = "ПРИЛОЖЕННЫЕ ДОКУМЕНТЫ (используй их при ответе):\n"
    if not вложения or бюджет < len(шапка) + 4:
        return ""
    на_тело = бюджет - len(шапка) - 2            # шапка и хвостовые \n\n — тоже в бюджете
    всего = sum(len(т) for _, т in вложения)
    if всего <= на_тело:
        части = [f"=== ФАЙЛ: {имя} ===\n{т}" for имя, т in вложения]
    else:
        на = на_тело // len(вложения)
        части = [f"=== ФАЙЛ: {имя} (фрагмент) ===\n{т[:на]}" for имя, т in вложения]
    return шапка + "\n\n".join(части)[:на_тело] + "\n\n"


def карточка(з: dict) -> dict:
    return {"id": з["id"], "name": з["name"], "chars": з["chars"], "chunks": 0,
            "created_at": float(з.get("created_at") or 0)}


def _убрать_старые_памяти(сейчас: float) -> None:
    for к, з in list(_MEM.items()):
        if сейчас - з["created_at"] > TTL:
            _MEM.pop(к, None)
