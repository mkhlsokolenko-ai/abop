"""Exercise the actual FastAPI router and RAG closure with in-memory stores and stub sLAVA."""
import ast
import sys
import types
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import FastAPI, HTTPException

ROOT = Path(__file__).resolve().parents[1] / "server"
INDEX = "slava_audit1c_norms"


class Grants(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        pkg = types.ModuleType("test_grant_abop")
        pkg.__path__ = [str(ROOT)]
        scope = patch.dict(sys.modules, {pkg.__name__: pkg})
        scope.start()
        self.addCleanup(scope.stop)
        sys.modules["cli"] = types.SimpleNamespace(ape=types.SimpleNamespace(AGENT_FAMILIES={}))
        sys.modules["test_grant_abop.config"] = types.SimpleNamespace(
            settings=types.SimpleNamespace(pg_dsn=""))
        self.level = "admin"

        def identity():
            return {"sub": "u", "department": "finance", "level": self.level}

        def require(user, level):
            if user["level"] != level:
                raise HTTPException(403)

        sys.modules["test_grant_abop.deps"] = types.SimpleNamespace(
            user=identity, require_level=require, уровень_не_ниже=lambda u, l: u["level"] == l,
            _uid_of=None, can_see_family=None, сквозной=None)
        pkg.access = types.SimpleNamespace(scope_key=lambda **k: "finance",
            audit_denial=AsyncMock(), can_reach_family=lambda a, b: a == b)
        pkg.ika = types.SimpleNamespace()
        pkg.audit_store = types.SimpleNamespace(record=AsyncMock())
        self.agent = {"family": "finance", "id": "a.v1", "status": "deployed", "version": 1}
        pkg.agent_store = types.SimpleNamespace(
            get=AsyncMock(side_effect=lambda k: self.agent if k == "a.v1" else None),
            list_for=AsyncMock(return_value=[self.agent]))
        families = {k: {"id": k, "status": "active"} for k in ("finance", "audit", "management")}
        pkg.families_store = types.SimpleNamespace(
            get=AsyncMock(side_effect=families.get), all=AsyncMock(return_value=list(families.values())))
        from test_grant_abop import slava, kb_grants
        from test_grant_abop.routes import families as routes
        self.kb, self.slava = kb_grants, slava
        self.slava.collections = AsyncMock(return_value={"collections": [
            {"name": INDEX, "points": 50}, {"name": "slava_spravka", "storage": "postgresql"},
            {"name": "outline", "backend": "obsidian"}, {"name": "slava_fam_finance"},
            {"name": "slava_fam_audit"}, {"name": "slava_user_x"}, {"name": "ape_stu_x"}]})
        self.slava.query = AsyncMock(return_value={"sources": [{"text": "test"}]})
        tree = ast.parse((ROOT / "run_exec.py").read_text(encoding="utf-8"))
        tree.body = [f for f in tree.body if getattr(f, "name", "") == "_agent_knowledge_fn"]
        env = dict(slava=slava, access=pkg.access, kb_grants=kb_grants)
        exec(compile(tree, "run_exec.py", "exec"), env)
        self.rag = env["_agent_knowledge_fn"]
        app = FastAPI()
        app.include_router(routes.router)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                       base_url="http://test.invalid/api/family/")
        self.addAsyncCleanup(self.client.aclose)

    async def grant(self, **kw):
        payload = dict(collection=INDEX, family="finance", read=True, agent_id="a.v1",
                       target="agent", minutes=60)
        return await self.client.put("collections/grants", json={**payload, **kw})

    async def test_roles_and_ownership(self):
        self.level = "manager"
        self.assertEqual((await self.grant()).status_code, 403)
        cols = (await self.client.get("collections")).json()
        self.assertEqual([r["name"] for r in cols["collections"]["collections"]], ["slava_fam_finance"])
        self.assertFalse(cols["agents"])
        self.level = "admin"
        cols = (await self.client.get("collections")).json()["collections"]["collections"]
        self.assertEqual({r["storage"] for r in cols}, {"Qdrant", "PostgreSQL", "Obsidian"})
        for bad in [dict(family="audit"), dict(agent_id="absent"), dict(target="family"),
                    dict(agent_id=""), dict(collection="slava_user_x"),
                    dict(collection="slava_fam_audit"), dict(collection="ape_stu_x"),
                    dict(minutes=None), dict(minutes=True), dict(minutes=0), dict(minutes=43201)]:
            self.assertEqual((await self.grant(**bad)).status_code, 422)
        self.assertFalse(await self.kb.active())

    async def test_agent_scope_and_expiry(self):
        fn = self.rag(self.agent, "user")
        r = await self.grant()
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["expires_at"])
        self.assertIn(INDEX, str(await fn("skill", [])))
        self.assertFalse(await self.kb.extra("finance", "a.v2"))
        self.assertFalse(await self.kb.extra("finance"))
        r = await self.client.post("query", json=dict(family="finance", collection=INDEX, query="x"))
        self.assertEqual(r.status_code, 403)
        with patch.object(self.kb, "now", return_value=self.kb.now() + timedelta(hours=2)):
            self.assertNotIn(INDEX, str(await fn("skill", [])))
        self.agent["status"] = "retired"
        self.assertFalse(await self.kb.extra("finance", "a.v1"))

    async def test_family_and_revoke_during_outage(self):
        self.assertEqual((await self.grant(target="family", agent_id="", minutes=None)).status_code, 200)
        self.assertIn(INDEX, await self.kb.extra("finance", "other"))
        self.assertFalse(await self.kb.extra("audit"))
        self.slava.collections.side_effect = TimeoutError()
        cols = (await self.client.get("collections")).json()["collections"]["collections"]
        self.assertTrue(cols[0]["missing"])
        self.assertEqual((await self.grant(target="family", agent_id="", read=False)).status_code, 200)
        self.assertFalse(await self.kb.extra("finance"))
        self.assertEqual((await self.grant()).status_code, 503)

    async def test_inflight_revocation_and_tenant(self):
        await self.grant()
        with self.kb.tenancy.с_арендатором("other"):
            self.assertFalse(await self.kb.extra("finance", "a.v1"))
            self.assertEqual((await self.grant()).status_code, 403)

        async def revoke(name, *args, **kwargs):
            if name == INDEX:
                await self.grant(read=False)
            return {"sources": [{"text": name}]}
        self.slava.query.side_effect = revoke
        used = set()
        self.assertNotIn(INDEX, str(await self.rag(self.agent, "u", used)("s", [])))
        self.assertIn(INDEX, used)

    async def test_full_base_does_not_hide_granted_source(self):
        await self.grant()
        self.slava.query.return_value = {"sources": [{"text": str(i)} for i in range(4)]}
        fn = self.rag(self.agent, "u")
        chunks = await fn("s", [])
        self.assertIn(INDEX, str(chunks[:4]))
        self.assertIn("slava_fam_finance", chunks[0])
        self.assertEqual(len(chunks), 8)
        await self.grant(read=False)
        self.assertNotIn(INDEX, str(await fn("s", [])))

    async def test_revocation_while_other_collection_pending(self):
        await self.grant()
        self.agent["graph"] = {"nodes": [
            {"kind": "doc", "corpus": {"collection": name}}
            for name in (INDEX, "slava_fam_finance")]}

        async def query(name, *args, **kwargs):
            if name == "slava_fam_finance":
                await self.grant(read=False)
            return {"sources": [{"text": name}]}

        self.slava.query.side_effect = query
        chunks = await self.rag(self.agent, "u")("s", [])
        self.assertEqual(self.slava.query.await_count, 2)
        self.assertIn("slava_fam_finance", str(chunks))
        self.assertNotIn(INDEX, str(chunks))

    async def test_alias_collision(self):
        self.kb.families_store.all.return_value = [{"id": "test-a"}, {"id": "test_a"}]
        for name in ("test-a", "test_a"):
            self.assertFalse(await self.kb.own_allowed(name))
            self.assertFalse(await self.rag({"family": name}, "u")("skill", []))
        self.slava.query.assert_not_called()

    async def test_explicit_graph_cannot_bypass(self):
        self.agent["graph"] = {"nodes": [
            {"kind": "doc", "corpus": {"collection": name, "family": "finance"}}
            for name in (INDEX, "slava_user_x", "slava_fam_audit")]}
        self.assertEqual(await self.rag(self.agent, "u")("s", []), [])
        self.slava.query.assert_not_called()
        fn = self.rag({"family": "management", "graph": {"nodes": [
            {"kind": "doc", "corpus": {"collection": "slava_pm_body"}}]}}, "u")
        self.assertIn("slava_pm_body", str(await fn("s", [])))


if __name__ == "__main__":
    unittest.main()

