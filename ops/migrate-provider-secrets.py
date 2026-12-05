# -*- coding: utf-8 -*-
"""Перенос ключей провайдеров из PG в OpenBao (P0-4, 05.12).

Запуск внутри контейнера API (там есть httpx, psycopg и env):
    docker exec -i abop-webapi python - < ops/migrate-provider-secrets.py

Для каждого непустого api_key: значение пишется в secret/data/abop/providers/<id>,
в llm_providers остаётся ссылка vault:providers/<id>. Повторный запуск безопасен:
ссылки пропускаются, значения перезаписываются теми же.
"""
import json
import os

import httpx
import psycopg

addr = os.environ["VAULT_ADDR"].rstrip("/")
token = os.environ["VAULT_TOKEN"]
dsn = os.environ["POSTGRES_DSN"]

перенесено = 0
пропущено = 0
with psycopg.connect(dsn) as conn:
    rows = conn.execute(
        "SELECT id, api_key FROM llm_providers WHERE COALESCE(api_key,'') <> ''").fetchall()
    for pid, key in rows:
        key = str(key)
        if key.startswith("vault:"):
            пропущено += 1
            continue
        r = httpx.post(
            f"{addr}/v1/secret/data/abop/providers/{pid}",
            headers={"X-Vault-Token": token},
            json={"data": {"value": key}},
            timeout=15)
        if r.status_code not in (200, 204):
            raise SystemExit(f"OpenBao отказал для {pid}: {r.status_code} {r.text[:160]}")
        conn.execute("UPDATE llm_providers SET api_key=%s WHERE id=%s",
                     (f"vault:providers/{pid}", pid))
        перенесено += 1
    conn.commit()

print(json.dumps({"перенесено": перенесено, "уже_ссылки": пропущено}, ensure_ascii=False))
