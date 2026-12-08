# -*- coding: utf-8 -*-
"""`skill://` — git-маркетплейс вертикалей (P2-6).

Вертикаль была единицей поставки, но поставлялась только из сборки образа.
Здесь появляется внешний контур: адрес `skill://вендор/имя[@версия]` резолвится
реестром источников (вендор → git-URL, настройка установки) и ставится ОДНОЙ
командой: git clone → сверка манифеста → пакет в каталог.

Публикация — только через ревью (анти-бэклог: «маркетплейс без ревью» отвергнут
22.10): внешний пакет кладётся со статусом `pending` (`.review.json` в пакете),
установка в систему отказывает, пока человек НЕ одобрил состав явно. Пакеты
вендора из сборки маркера не имеют — их ревью прошло в репозитории.

Переживание деплоя: копия внешнего пакета хранится в `~/.ape/verticals/` (том
`abop_ape`), при старте идемпотентно подсевается в каталог — пересоздание
контейнера не снимает поставленную вертикаль.
"""
from __future__ import annotations

import json
import pathlib
import re as _re
import shutil
import subprocess
import tempfile
import time

_re_адрес = _re.compile(r"^skill://([a-z0-9][a-z0-9-]{0,30})/([a-z0-9-]{1,31})(?:@([A-Za-z0-9._-]{1,40}))?$")

КЛЮЧ_ИСТОЧНИКОВ = "skillSources"      # admin_store: {вендор: git-URL}
СКЛАД = pathlib.Path.home() / ".ape" / "verticals"


def разобрать(адрес: str) -> dict:
    """`skill://вендор/имя[@версия]` → {вендор, имя, версия}. Мусор — ValueError."""
    м = _re_адрес.match(str(адрес or "").strip())
    if not м:
        raise ValueError(
            "адрес обязателен в виде skill://вендор/имя[@версия], например skill://abop/audit1c@1.0.1")
    return {"вендор": м[1], "имя": м[2], "версия": м[3] or ""}


async def источники() -> dict:
    """Реестр {вендор: git-URL} — настройка установки, правится без деплоя."""
    from . import admin_store
    конфиг = await admin_store.all() or {}
    с = конфиг.get(КЛЮЧ_ИСТОЧНИКОВ)
    return с if isinstance(с, dict) else {}


async def сохранить_источник(вендор: str, url: str, editor: str = "dev") -> None:
    в = str(вендор or "").strip().lower()
    у = str(url or "").strip()
    if not _re.match(r"^[a-z0-9][a-z0-9-]{0,30}$", в or ""):
        raise ValueError("вендор: латиница/цифры/дефис")
    if not (у.startswith("https://") or у.startswith("file://") or у.startswith("git@")):
        raise ValueError("источник — git-URL (https://…, git@…, file://… для локальных репо)")
    from . import admin_store
    текущие = await источники()
    текущие[в] = у
    await admin_store.save(КЛЮЧ_ИСТОЧНИКОВ, текущие, editor=editor)


async def удалить_источник(вендор: str) -> bool:
    from . import admin_store
    текущие = await источники()
    в = str(вендор or "").strip().lower()
    if в not in текущие:
        return False
    del текущие[в]
    await admin_store.save(КЛЮЧ_ИСТОЧНИКОВ, текущие)
    return True


def _git(арг: list[str], cwd: pathlib.Path | None = None, таймаут: int = 120) -> str:
    """git без вывода в консоль: результат — stdout, ошибка — RuntimeError с текстом."""
    try:
        r = subprocess.run(["git", *арг], cwd=str(cwd) if cwd else None,
                           capture_output=True, text=True, timeout=таймаут)
    except FileNotFoundError:
        raise RuntimeError("git недоступен в контейнере")
    if r.returncode != 0:
        raise RuntimeError((r.stderr or "git отказал").strip()[:300])
    return (r.stdout or "").strip()


def _найти_пакет(корень: pathlib.Path, имя: str) -> pathlib.Path:
    """Папка пакета в репо: `vertical.json` с id == имя. Корень или до двух уровней
    вложенности (`verticals/<имя>`, `packages/<имя>`) — маркет не блуждает по
    чужому репо целиком, а берёт заявленный пакет."""
    кандидаты = [корень]
    for уровень in (корень, *[п for п in sorted(корень.iterdir())
                              if п.is_dir() and not п.name.startswith(".")]):
        кандидаты += [п for п in sorted(уровень.iterdir())
                      if п.is_dir() and not п.name.startswith(".")]
    for к in кандидаты:
        файл = к / "vertical.json"
        if not файл.is_file():
            continue
        try:
            if str(json.loads(файл.read_text(encoding="utf-8")).get("id") or "") == имя:
                return к
        except Exception:  # noqa: BLE001 — чужие манифесты просматривает сверка
            continue
    raise ValueError(f"в источнике нет пакета vertical.json с id «{имя}»")


async def установить(адрес: str, кем: str = "dev") -> dict:
    """Скачать пакет по `skill://` и положить на ревью (статус pending).

    Копия — в склад (том, переживает деплой) И в каталог рантайма. Вендорский
    пакет с тем же id в сборке — отказ: два пакета одного имени в одном каталоге
    это не выбор, а почва для тихой подмены.
    """
    from .routes.verticals import КАТАЛОГ, _сверить
    ч = разобрать(адрес)
    ре = await источники()
    url = ре.get(ч["вендор"])
    if not url:
        raise ValueError(f"вендор «{ч['вендор']}» не зарегистрирован — сначала источник")
    СКЛАД.mkdir(parents=True, exist_ok=True)
    if (КАТАЛОГ / ч["имя"]).is_dir() and not (КАТАЛОГ / ч["имя"] / ".review.json").is_file():
        raise ValueError(f"«{ч['имя']}» уже в сборке образа — внешний с тем же id не ставится")
    with tempfile.TemporaryDirectory(prefix="skill-") as tmp:
        репо = pathlib.Path(tmp) / "repo"
        арг = ["clone", "--depth", "1"]
        if ч["версия"]:
            арг += ["--branch", ч["версия"]]
        арг += [url, str(репо)]
        _git(арг)
        sha = _git(["rev-parse", "HEAD"], cwd=репо)
        пакет = _найти_пакет(репо, ч["имя"])
        манифест = json.loads((пакет / "vertical.json").read_text(encoding="utf-8"))
        ошибки = _сверить(пакет, манифест)
        if ошибки:
            raise ValueError("пакет не прошёл сверку: " + "; ".join(ошибки[:6]))
        отметка = {"статус": "pending", "источник": str(адрес).strip(), "git": url,
                   "commit": sha, "кем": кем, "когда": time.time()}
        (пакет / ".review.json").write_text(
            json.dumps(отметка, ensure_ascii=False, indent=1), encoding="utf-8")
        for цель in (СКЛАД / ч["имя"], КАТАЛОГ / ч["имя"]):
            if цель.exists():
                shutil.rmtree(цель)
            цель.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(пакет, цель)
    return {"id": ч["имя"], "версия": манифест.get("версия") or "",
            "источник": url, "commit": sha, "статус": "pending"}


def ревью(vid: str) -> dict | None:
    """Данные ревью пакета: кто принёс, откуда, каким commit'ом, статус."""
    from .routes.verticals import КАТАЛОГ
    файл = КАТАЛОГ / str(vid) / ".review.json"
    if not файл.is_file():
        return None
    try:
        return json.loads(файл.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 — битый маркер читается как «на ревью»
        return {"статус": "pending", "источник": "?", "git": "", "commit": "",
                "кем": "", "когда": 0}


async def одобрить(vid: str, кем: str = "dev") -> dict:
    """pending → approved: после этого пакет ставится обычным install-контуром.
    Отметка пишется в обе копии (склад и каталог), одобрение переживает деплой."""
    from .routes.verticals import КАТАЛОГ
    д = ревью(vid)
    if д is None:
        raise ValueError(f"«{vid}» — вендорский пакет сборки: ревью не требуется")
    д = {**д, "статус": "approved", "одобрил": кем, "одобрено": time.time()}
    for цель in (КАТАЛОГ / str(vid), СКЛАД / str(vid)):
        файл = цель / ".review.json"
        if файл.parent.is_dir():
            файл.write_text(json.dumps(д, ensure_ascii=False, indent=1), encoding="utf-8")
    return д


async def init() -> None:
    """Подсев внешних пакетов из склада (том) в каталог: пересоздание контейнера
    не снимает поставленные вертикали. Идемпотентно; правки каталога не затирает
    (внешние пакеты обновляются только явной установкой)."""
    from .routes.verticals import КАТАЛОГ
    if not СКЛАД.is_dir():
        return
    подсеяно = []
    for п in СКЛАД.iterdir():
        if not п.is_dir() or not (п / "vertical.json").is_file():
            continue
        цель = КАТАЛОГ / п.name
        if цель.is_dir():
            continue
        shutil.copytree(п, цель)
        подсеяно.append(п.name)
    if подсеяно:
        from . import observability as _obs
        _obs.log_event("info", "skill_market.reseed", пакеты=",".join(подсеяно))
