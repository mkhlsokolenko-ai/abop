# -*- coding: utf-8 -*-
"""Экран «LLM Proxy» 21.12 по слову владельца: фильтры выпадающими меню как в «Агентах»
во всех вкладках со списками — Каталог (Модели, Подключения), Профили (Профили, Назначения),
Доступы, Виртуальные ключи."""
from __future__ import annotations

import pathlib

КОРЕНЬ = pathlib.Path(__file__).resolve().parents[1]
КОМП = (КОРЕНЬ / "webapp" / "src" / "components" / "LlmProxy.dc.html").read_text(encoding="utf-8")

АРИА = (
    "Фильтр: провайдер модели", "Фильтр: контур модели", "Фильтр: статус модели",
    "Фильтр: контур подключения", "Фильтр: статус подключения",
    "Фильтр: контур профиля", "Фильтр: бюджет профиля", "Фильтр: статус профиля",
    "Фильтр: статус назначения", "Фильтр: тип доступа", "Фильтр: ограничение доступа",
    "Фильтр: чей ключ", "Фильтр: статус ключа", "Фильтр: профиль ключа",
)


def test_llmp_фильтры_выпадающими_меню():
    for aria in АРИА:
        assert f'aria-label="{aria}"' in КОМП, aria
    for hl in ("setMConF", "setMStF", "setPConF", "setPStF", "setPoolConF", "setPoolBF",
               "setPoolSF", "setAsgSF", "setAccKF", "setAccLF", "setKeyOF", "setKeySF", "setKeyPF"):
        assert f'onChange="{{{{ {hl} }}}}"' in КОМП, hl
    for opt in ("provOpts", "mConOpts", "mStOpts", "pConOpts", "pStOpts", "poolConOpts", "poolBOpts",
                "poolSOpts", "asgSOpts", "accKOpts", "accLOpts", "keyOwnOpts", "keySOpts", "keyPOpts"):
        assert f'list="{{{{ {opt} }}}}"' in КОМП, opt
    assert ("mConF: '', mStF: '', pConF: '', pStF: '', poolConF: '', poolBF: '', poolSF: '', "
            "asgSF: '', accKF: '', accLF: '', keyOF: 'all', keySF: '', keyPF: ''") in КОМП


def test_llmp_сброс_счётчики_и_пустые_состояния():
    for fn in ("resetMFilters", "resetProvFilters", "resetPoolFilters", "resetAsgFilters",
               "resetAccFilters", "resetKeyFilters"):
        assert fn in КОМП, fn
    for fl in ("mFiltersActive", "provFiltersActive", "poolFiltersActive", "asgFiltersActive",
               "accFiltersActive", "keyFiltersActive"):
        assert fl in КОМП, fl
    for n, t in (("mShown", "mTotal"), ("provShown", "provTotal"), ("poolShown", "poolTotal"),
                 ("asgShown", "asgTotal"), ("accShown", "accTotal"), ("keyShown", "keyTotal")):
        assert f"показано {{{{ {n} }}}} из {{{{ {t} }}}}" in КОМП, n
    for emp in ("provFilteredEmpty", "poolFilteredEmpty", "asgFilteredEmpty", "accFilteredEmpty",
                "keyFilteredEmpty"):
        assert emp in КОМП, emp
    assert "function fDynOpts(rows, key, labels, allLabel)" in КОМП
    assert "function fFixOpts(rows, key, labels, allLabel)" in КОМП
    assert "Нет ключей по заданному фильтру." in КОМП
    assert "Ключей нет — создайте первый." in КОМП
