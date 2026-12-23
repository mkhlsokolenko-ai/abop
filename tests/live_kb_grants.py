"""Opt-in live test. Run only on an empty, disposable local PostgreSQL database.
Needs POSTGRES_DSN, SLAVA_API_BASE_URL, ABOP_DEV_AUTH=1 and PYTHONPATH=.:cli.
Does not ingest or remove any sLAVA documents and does not send anything to an LLM.
"""
import asyncio
import hashlib
import json
import os
import time

import httpx
from psycopg.conninfo import conninfo_to_dict

INDEX = "slava_audit1c_norms"
QUERY = "ФСБУ 5/2019 Запасы себестоимость"
SKILL = "live-kb-check"


async def main():
    if not __debug__:
        raise RuntimeError("Run without -O so assertions are enabled")
    if not os.getenv("SLAVA_API_BASE_URL") or os.getenv("ABOP_DEV_AUTH") != "1":
        raise RuntimeError("Need explicit test settings")
    dsn = conninfo_to_dict(os.environ["POSTGRES_DSN"])
    if dsn.get("host") != "127.0.0.1":
        raise RuntimeError("Use a disposable local PostgreSQL only")
    from server import (admin_store, agent_store, audit_store, db, families_store,
                        kb_grants, run_exec, runner, slava)
    from server.web_api import app

    async def sql(stmt, params=()):
        async with db._conn() as conn:
            return await (await conn.execute(stmt, params)).fetchone()

    if db.settings.pg_dsn != os.environ["POSTGRES_DSN"]:
        raise RuntimeError("Unexpected database configuration")
    query = slava.query
    try:
        if (await sql("SELECT count(*) FROM pg_catalog.pg_tables WHERE schemaname='public'"))[0]:
            raise RuntimeError("Test requires a fresh PostgreSQL database")
        print("PostgreSQL", (await sql("SHOW server_version"))[0])
        for store in (admin_store, agent_store, audit_store, families_store):
            await store.init()
        await families_store.init()
        await families_store.save("finance", {"title": "Finance"})
        agents = []
        for n in (1, 2):
            row = await agent_store.save(
                name="KB test", audit_id="kb-scope", version=n, family="finance",
                graph={"nodes": [{"kind": "skill", "skill": SKILL, "id": "n1"}], "edges": []},
                autonomy_max="A1")
            await agent_store.set_status(row["id"], "tested")
            agents.append(await agent_store.get(row["id"]))
        agent, sibling = agents
        calls = []
        hold = False

        async def observed(collection, *args, **kwargs):
            calls.append(collection)
            result = await query(collection, *args, **kwargs)
            if collection == INDEX:
                sources = result.get("sources") or []
                assert sources and not result.get("fallback"), "sLAVA returned no evidence"
                for src in sources:
                    assert src["collection"] == INDEX and src["tenant"] == "abop"
                print("sLAVA", collection, "doc", sources[0]["doc_id"],
                      "trace", result.get("trace_id"))
                fragments.append(sources[0]["text"][:150])
                if hold:
                    # Reproduce an in-flight reply crossing the actual SQL deadline.
                    expiry, clock, active = await sql(statement, params)
                    assert active
                    delay = (expiry - clock).total_seconds() + 1
                    print("hold response for", round(delay, 1), "seconds")
                    await asyncio.sleep(delay)
                    assert not (await sql(statement, params))[2]
                    delayed.append(True)
            return result

        delayed = []
        fragments = []
        slava.query = observed  # pass-through observation of real HTTP calls
        used = set()
        # Keep the SAME callback alive throughout the grant and expiry.
        fn = run_exec._agent_knowledge_fn(agent, "dev", used)
        other = run_exec._agent_knowledge_fn(sibling, "dev")

        async def check(label, subject, callback, allowed):
            calls.clear()
            used.clear()
            fragments.clear()
            prompts = []

            async def capture(messages, **kwargs):
                prompts.append(messages[-1]["content"])
                return {"text": json.dumps({"итог": "ok", "находки": []}),
                        "model": "local/capture", "input_tokens": 0, "output_tokens": 0}

            await runner.run_live(
                subject, {"audit_id": "kb-scope", "autonomy_level": "A1",
                          "criticality": "T3", "metrics": {}},
                lambda sid: {"mode": "read", "egress": "internal", "cite": True},
                data_query=lambda *a, **k: [], skill_sources=lambda sid: [],
                load_body=lambda sid: QUERY, chat_fn=capture, knowledge_fn=callback,
                user_context="Проверь применимость нормы к учёту запасов",
                skill_schemas={SKILL: {"instruction": QUERY, "template_id": SKILL}})
            assert prompts, "Runner did not reach inference boundary"
            inside = INDEX in prompts[0]
            print(label, subject["id"], "calls", calls, "in_prompt", inside)
            assert calls.count("slava_fam_finance") == 1
            assert calls.count(INDEX) == int(allowed or hold)
            assert inside is allowed
            if allowed:
                assert fragments and fragments[0] and fragments[0] in prompts[0]
                assert INDEX in used
                print("Matched content", hashlib.sha256(fragments[0].encode()).hexdigest()[:16])
            elif hold:
                assert delayed == [True] and fragments and INDEX in used
                assert fragments[0] not in prompts[0]
            else:
                assert not fragments and not used

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://testserver") as client:
            async def grants():
                r = await client.get("/api/family/collections")
                assert r.status_code == 200, r.status_code
                body = r.json()
                assert body["manage"]
                row = next(c for c in body["collections"]["collections"] if c["name"] == INDEX)
                assert row["editable"] and row["points"] > 0
                return row["grants"]

            assert not await grants()
            await check("before", agent, fn, False)
            payload = dict(target="agent", agent_id=agent["id"], family="finance",
                           read=True, minutes=1, collection=INDEX)
            result = await client.put("/api/family/collections/grants", json=payload)
            assert result.status_code == 200 and result.json()["ok"], result.status_code
            start = time.monotonic()
            print("issued", result.json()["expires_at"])
            statement = """SELECT expires_at, now(), expires_at > now() FROM kb_collection_grants
                           WHERE collection=%s AND agent_id=%s"""
            params = (INDEX, agent["id"])
            expiry, clock, active = await sql(statement, params)
            assert active and 55 < (expiry-clock).total_seconds() <= 61
            await db.close_pool()
            assert len(await grants()) == 1
            assert not await kb_grants.extra("finance")
            await check("during", agent, fn, True)
            await check("sibling", sibling, other, False)
            assert (await sql(statement, params))[2], "Sibling must be checked before expiry"
            hold = True
            await check("in-flight", agent, fn, False)
            hold = False
            expiry, clock, active = await sql(statement, params)
            assert not active and clock > expiry
            assert not await kb_grants.extra("finance", agent["id"])
            print("expired after", round(time.monotonic()-start, 1), "seconds", clock.isoformat())
            assert not await grants()
            await check("expired", agent, fn, False)
            counts = await sql("""SELECT count(*) FILTER (WHERE action='knowledge.grant'),
                                 count(*) FILTER (WHERE action='knowledge.revoke') FROM audit_log""")
            assert counts == (1, 0), counts
            print("PASS grant persisted, no manual revoke, expired row retained, no further target query")
    finally:
        slava.query = query
        await db.close_pool()


if __name__ == "__main__":
    asyncio.run(main())

