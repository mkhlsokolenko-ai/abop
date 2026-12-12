# -*- coding: utf-8 -*-
"""Правки наборов правил (check_rules) — Postgres + фолбэк в память.

Шаг 3 плана «правила — данные». Набор правил приезжает с пакетом вертикали (`demo/*/rules/*.json`)
— это поставочная, неизменяемая часть. Методолог правит набор в интерфейсе, и правка ложится
ПОВЕРХ пакета отдельной записью. Отсюда три свойства, которых не было бы при правке файла:

* **«вернуть версию пакета» всегда возможно** — поставочный набор никуда не делся, снять правку
  значит удалить одну строку;
* **правка переживает перенакат** — файл в образе при деплое заменится, запись в Postgres нет;
* **видно, кто и когда** — набор, по которому считались находки, должен быть атрибутируем: аудитору
  отвечать «правило изменил такой-то такого числа», а не «правила изменились».

§5.14 фаза 3: у правки появился СЕМЕЙНЫЙ разрез — `family_id`. Ключ правки теперь
`(tenant, id, family_id)`: пустая семья = общий разрез. Каскад набора для прогона:
пакет ← общая правка ← правка семьи агента («общий → семья», слово владельца). Семейную
правку видят только агенты отдела — срез делает contextvar `_СЕМЬЯ`, который воркер прогона
ставит по department актора (web_api._handle_job). Замена .py-файла на отдел: данные,
версии и сухой прогон уже живут здесь, точки отказа в движке нет.

`check_rules{id, rules JSONB, version, editor, updated_at, family_id}`. Нет записи ⇒ набор
как в пакете (для семейного разреза — как в общем).
"""
from __future__ import annotations

import contextlib
import json
from contextvars import ContextVar

from . import tenancy
from .config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS check_rules (
    id         TEXT PRIMARY KEY,
    rules      JSONB NOT NULL DEFAULT '{}'::jsonb,   -- полный набор правил как данные
    version    INTEGER NOT NULL DEFAULT 1,           -- номер правки, растёт с каждым сохранением
    editor     TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""
# Арендатор + семейный разрез в ПЕРВИЧНОМ ключе: (tenant, family_id, id). Один блок вместо
# tenancy.миграция_ключа + fam-дополнения: tenantry-миграция по второму кругу видела
# «tenant_pkey нет» (мы его дропнули при переходе на fam_pkey) и добавляла его обратно
# поверх — рестарт контейнера падал «multiple primary keys» (прод 11.12, второй деплой).
# Теперь любое состояние сходится к fam_pkey: свежая таблица / старый tenant_pkey / готовый
# fam_pkey — и ни одна ветка не срабатывает дважды. Уникальность не сужается: старый ключ
# (tenant, id) строже нового.
SCHEMA += (
    f"ALTER TABLE check_rules ADD COLUMN IF NOT EXISTS tenant TEXT NOT NULL DEFAULT '{tenancy.ПО_УМОЛЧАНИЮ}';\n"
    "ALTER TABLE check_rules ADD COLUMN IF NOT EXISTS family_id TEXT NOT NULL DEFAULT '';\n"
    "DO $$ BEGIN\n"
    "  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'check_rules_fam_pkey') THEN\n"
    "    ALTER TABLE check_rules DROP CONSTRAINT IF EXISTS check_rules_tenant_pkey;\n"
    "    ALTER TABLE check_rules DROP CONSTRAINT IF EXISTS check_rules_pkey;\n"
    "    ALTER TABLE check_rules ADD CONSTRAINT check_rules_fam_pkey "
    "PRIMARY KEY (tenant, family_id, id);\n"
    "  END IF;\n"
    "END $$;\n")

_MEM: dict[str, dict] = {}
_COLS = "id,rules,version,editor,updated_at,COALESCE(family_id,'')"

# Семья текущего контекста (прогон агента отдела). Лекало — tenancy._ТЕКУЩИЙ: воркер ставит
# по актору, HTTP-ручки — по выбранному разрезу. Пустая строка = общий разрез.
_СЕМЬЯ: ContextVar[str] = ContextVar("abop_rules_family", default="")


def семья() -> str:
    """Семейный разрез текущего контекста (прогон/ручка). '' = общий."""
    return _СЕМЬЯ.get() or ""


def установить_семью(fam: str):
    return _СЕМЬЯ.set(str(fam or "").strip())


def вернуть_семью(токен) -> None:
    with contextlib.suppress(Exception):
        _СЕМЬЯ.reset(токен)


@contextlib.contextmanager
def с_семьёй(fam: str):
    """Исполнить блок в семейном разрезе правил — для воркеров прогонов и тестов.

    Прогон запускает воркер, а не запрос, и отдел приезжает в акторе задачи. Забыть контекст
    значит посчитать прогон отдела по чужим семейным правкам — или по общим вместо своих.
    """
    токен = установить_семью(fam)
    try:
        yield семья()
    finally:
        вернуть_семью(токен)


def _has_pg() -> bool:
    return bool(settings.pg_dsn)


def _ключ(rid: str, family: str = "") -> str:
    """Ключ памяти: (семья, id). Лекало tenancy.ключ_памяти."""
    return tenancy.ключ_памяти(str(family or "") + "|" + rid)


def _row(r) -> dict:
    return {"id": r[0], "набор": r[1] or {}, "версия": int(r[2] or 1), "кто": r[3],
            "когда": r[4].isoformat() if r[4] else None, "семья": str(r[5] or "")}


async def init() -> None:
    if not _has_pg():
        return
    from .db import _conn
    async with _conn() as conn:
        await conn.execute(SCHEMA)


async def all() -> list[dict]:
    """Все правки всех разрезов (с полем «семья»). Поставочные наборы сюда НЕ попадают:
    их источник — пакет вертикали. Срез по текущей семье делает ЭФФЕКТИВНЫЕ, не этот список."""
    if not _has_pg():
        return sorted((v for k, v in _MEM.items() if k.startswith(tenancy.ключ_памяти(""))),
                      key=lambda x: (x.get("семья") or "", x["id"]))
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute(f"SELECT {_COLS} FROM check_rules WHERE tenant=%s "
                                 "ORDER BY COALESCE(family_id,''), id", (tenancy.текущий(),))
        return [_row(r) for r in await cur.fetchall()]


async def get(rid: str, family: str = "") -> dict | None:
    fam = str(family or "").strip()
    if not rid:
        return None
    if not _has_pg():
        return _MEM.get(_ключ(rid, fam))
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute(f"SELECT {_COLS} FROM check_rules "
                                 "WHERE id=%s AND COALESCE(family_id,'')=%s AND tenant=%s",
                                 (rid, fam, tenancy.текущий()))
        r = await cur.fetchone()
    return _row(r) if r else None


async def save(rid: str, набор: dict, editor: str = "dev", family: str = "") -> dict:
    """Сохранить правку разреза. Версия растёт — по ней в журнале прогона видно, чем считали."""
    fam = str(family or "").strip()
    было = await get(rid, fam)
    версия = int((было or {}).get("версия") or 0) + 1
    if not _has_pg():
        import datetime as _dt
        _MEM[_ключ(rid, fam)] = {
            "id": rid, "набор": набор, "версия": версия, "кто": editor, "семья": fam,
            "когда": _dt.datetime.now(_dt.timezone.utc).isoformat()}
        return _MEM[_ключ(rid, fam)]
    from .db import _conn
    async with _conn() as conn:
        await conn.execute(
            "INSERT INTO check_rules (id,rules,version,editor,updated_at,tenant,family_id) "
            "VALUES (%s,%s,%s,%s,now(),%s,%s) "
            "ON CONFLICT (tenant, family_id, id) DO UPDATE SET rules=EXCLUDED.rules, "
            "version=EXCLUDED.version, editor=EXCLUDED.editor, updated_at=now()",
            (rid, json.dumps(набор, ensure_ascii=False), версия, editor, tenancy.текущий(), fam))
    return await get(rid, fam)


async def revert(rid: str, family: str = "") -> bool:
    """Снять правку разреза: набор снова такой, каким его задаёт следующий слой каскада
    (общий — пакет; семейный — общий разрез/пакет)."""
    fam = str(family or "").strip()
    if not _has_pg():
        return _MEM.pop(_ключ(rid, fam), None) is not None
    from .db import _conn
    async with _conn() as conn:
        cur = await conn.execute(
            "DELETE FROM check_rules WHERE id=%s AND COALESCE(family_id,'')=%s AND tenant=%s",
            (rid, fam, tenancy.текущий()))
        return bool(getattr(cur, "rowcount", 0))


class Эффективные:
    """То, по чему реально считается прогон: каскад пакет ← общая правка ← правка семьи.

    Ядру (`ape.набор_правил`) нужен синхронный `get` — он зовётся внутри прогона в потоке. Поэтому
    правки держим снимком в памяти процесса и обновляем его при каждом сохранении и откате.
    Семейный срез — по contextvar `семья()`: снимок общий на процесс, разрез выбирается в
    момент чтения, чужие семейные правки прогону не видны.
    """

    def __init__(self) -> None:
        self._общие: dict[str, dict] = {}
        self._семейные: dict[tuple[str, str], dict] = {}

    def обновить(self, правки: list[dict]) -> None:
        общие: dict[str, dict] = {}
        семейные: dict[tuple[str, str], dict] = {}
        for r in (правки or []):
            if not (r or {}).get("набор"):
                continue
            fam = str(r.get("семья") or "")
            # Храним ЗАПИСЬ целиком, не только тело набора: версия/кто/когда — это то, чем прогон
            # подписывает свой конверт правил (идея №1 доказуемости). Отбрасывая мета здесь,
            # ядро лишилось бы их навсегда: тела в сторе перезаписываются, истории нет.
            if fam:
                семейные[(fam, str(r["id"]))] = r
            else:
                общие[str(r["id"])] = r
        self._общие = общие
        self._семейные = семейные

    def _запись(self, имя: str) -> dict | None:
        fam = семья()
        if fam:
            семейная = self._семейные.get((fam, имя))
            if семейная:
                return семейная
        return self._общие.get(имя)

    def get(self, имя: str) -> dict:
        from cli import ape
        return (self._запись(имя) or {}).get("набор") or ape.набор_из_пакета(имя) or {}

    def правка(self, имя: str) -> dict | None:
        return (self._запись(имя) or {}).get("набор")

    def мета(self, имя: str) -> dict:
        """Версия/кто/когда действующей правки набора. Пусто — значит применён пакет, не правка."""
        r = self._запись(имя) or {}
        return {"версия": int(r.get("версия") or 0), "кем": str(r.get("кто") or ""),
                "когда": str(r.get("когда") or ""), "семья": str(r.get("семья") or "")}

    def все(self) -> dict[str, dict]:
        """Реестр для наборы_прогона: общие правки + правки ТЕКУЩЕЙ семьи (их каскад уже свёрнут)."""
        fam = семья()
        итог = {имя: (r or {}).get("набор") or {} for имя, r in self._общие.items()}
        if fam:
            for (f, имя), запись in self._семейные.items():
                if f == fam:
                    итог[имя] = (запись or {}).get("набор") or {}
        return итог


ЭФФЕКТИВНЫЕ = Эффективные()


async def refresh() -> None:
    """Перечитать правки в снимок, по которому считает ядро."""
    ЭФФЕКТИВНЫЕ.обновить(await all())
