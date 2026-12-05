# -*- coding: utf-8 -*-
"""P0-4 (05.12): секреты из внешнего менеджера.

Проверяем три свойства: ссылка `vault:<имя>` не раскрывается в API, значение читается
из менеджера, а недоступный менеджер — отказ (fail-closed), не тихий откат на копию.
"""
from __future__ import annotations

import sys
from pathlib import Path

import httpx

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))
sys.path.insert(0, str(КОРЕНЬ / "cli"))


class _ФейкКлиент:
    """Минимальный httpx.Client: KV v2 GET/POST без сети."""
    записано: list = []

    def __init__(self, *a, **kw):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def get(self, url, headers=None):
        return httpx.Response(200, json={"data": {"data": {"value": "sk-из-vault"}}},
                              request=httpx.Request("GET", url))

    def post(self, url, headers=None, json=None):
        _ФейкКлиент.записано.append(json)
        return httpx.Response(204, request=httpx.Request("POST", url))


def _vault(monkeypatch, addr="http://vault.test:8200"):
    from server import secrets
    monkeypatch.setattr(secrets, "BACKEND", "vault")
    monkeypatch.setattr(secrets, "VAULT_ADDR", addr)
    monkeypatch.setattr(secrets, "VAULT_TOKEN", "t")
    return secrets


def test_обычное_значение_не_трогаем():
    from server import secrets
    assert secrets.разрешить("sk-123") == "sk-123"
    assert not secrets.это_ссылка("sk-123") and secrets.это_ссылка("vault:providers/x")


def test_ссылка_читается_из_менеджера(monkeypatch):
    secrets = _vault(monkeypatch)
    monkeypatch.setattr(secrets.httpx, "Client", _ФейкКлиент)
    assert secrets.разрешить("vault:providers/pid-1") == "sk-из-vault"


def test_запись_кладёт_значение_и_возвращает_ссылку(monkeypatch):
    secrets = _vault(monkeypatch)
    monkeypatch.setattr(secrets.httpx, "Client", _ФейкКлиент)
    _ФейкКлиент.записано.clear()
    ссылка = secrets.записать("providers/pid-2", "sk-новый")
    assert ссылка == "vault:providers/pid-2"
    assert _ФейкКлиент.записано == [{"data": {"value": "sk-новый"}}]


def test_недоступный_менеджер_отказ_а_не_пустой_ключ(monkeypatch):
    secrets = _vault(monkeypatch)

    class _Мертво:
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def get(self, *a, **kw):
            raise httpx.ConnectError("нет связи")

    monkeypatch.setattr(secrets.httpx, "Client", _Мертво)
    try:
        secrets.разрешить("vault:providers/pid-3")
        assert False, "недоступный Vault вернул пустой ключ вместо отказа"
    except secrets.SecretStoreError as ex:
        assert "Vault" in str(ex)


def test_путь_с_точками_отклоняется(monkeypatch):
    secrets = _vault(monkeypatch)
    try:
        secrets.прочитать("providers/../../etc/passwd")
        assert False, "имя секрета вышло за путь mount"
    except secrets.SecretStoreError:
        pass


def test_провайдер_не_раскрывает_ссылку_в_api():
    исходник = (КОРЕНЬ / "server" / "providers_store.py").read_text(encoding="utf-8")
    assert '"ключ": "***" if _sec.это_ссылка' in исходник, "API может показать начало ключа из ссылки"
    assert '"секрет_в": "vault"' in исходник
    коннектор = (КОРЕНЬ / "connector" / "worker.py").read_text(encoding="utf-8")
    assert "_подтянуть_секреты()" in коннектор and "setdefault" in коннектор
