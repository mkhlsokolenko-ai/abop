# -*- coding: utf-8 -*-
"""Срок выдачи (план прав §5): `term = {days: 7|30|90|180|365} | {date} | {never: true}` → `till`, ISO-дата
последнего дня действия. Плоские `days`/`till` из формы клиента MCP (G8) понимаются тоже. Отсутствие срока
ошибкой не считается — обязателен ли срок, решает гейт `keys` (`gates.term_gate`); ошибка в самом сроке
(не число, дата прошла, дольше года, «бессрочно» там, где нельзя) — 422 в любом режиме."""
from __future__ import annotations

from datetime import date, timedelta

МАКС_ДНЕЙ = 365
ЛЕСТНИЦА = (7, 30, 90, 180, 365)


class TermError(ValueError):
    def __init__(self, code: str, why: str):
        super().__init__(why)
        self.code, self.why = code, why


def _пусто(т) -> bool:
    return т is None or (isinstance(т, (str, dict)) and not (т.strip() if isinstance(т, str) else т))


def parse(body: dict | None, *, never: bool = False) -> tuple[str | None, bool]:
    """→ `(till, бессрочно)`: срока нет — `(None, False)`. `never=False` — бессрочный выбор не принимается."""
    т = (body or {}).get("term")
    if _пусто(т):
        т = (body or {}).get("till")
    if _пусто(т):
        т = (body or {}).get("days")
    if isinstance(т, bool):
        т = {"never": т} if т else None
    elif isinstance(т, str) and т.strip().lower() == "never":
        т = {"never": True}
    if isinstance(т, dict):
        т = "never" if т.get("never") else (т.get("days") or т.get("date"))
    if _пусто(т):
        return None, False
    сегодня = date.today()
    if isinstance(т, str) and т.strip().isdigit():
        т = int(т)
    if isinstance(т, (int, float)):
        дней = int(т)
        if дней < 1 or дней > МАКС_ДНЕЙ:
            raise TermError("term_too_long" if дней > МАКС_ДНЕЙ else "term_invalid",
                            f"срок: 1–{МАКС_ДНЕЙ} дней (лестница {'·'.join(str(d) for d in ЛЕСТНИЦА)} или своя дата)")
        return (сегодня + timedelta(days=дней)).isoformat(), False
    if т == "never":
        if not never:
            raise TermError("term_too_long",
                            f"бессрочно здесь нельзя: лестница {'·'.join(str(d) for d in ЛЕСТНИЦА)} или дата до года")
        return None, True
    try:
        до = date.fromisoformat(str(т).strip()[:10])
    except ValueError:
        raise TermError("term_invalid", "срок не понят: {term: {days: N}} или {term: {date: 'YYYY-MM-DD'}}")
    if до < сегодня:
        raise TermError("term_invalid", "дата срока уже прошла")
    if (до - сегодня).days > МАКС_ДНЕЙ:
        raise TermError("term_too_long", f"срок: не дольше {МАКС_ДНЕЙ} дней")
    return до.isoformat(), False
