import asyncio
import shutil
import subprocess
from pathlib import Path

import pytest

from server import chat_attachments_store as files, chat_store, chat_tools


def test_delete_owned_thread_and_attachments(monkeypatch):
    for module in (files, chat_store):
        monkeypatch.setattr(module, '_has_pg', lambda: False)

    async def check():
        tid = (await chat_store.create('owner'))['id']
        await files.положить('owner', tid, 'data.csv', 'x,1')
        assert not await chat_store.delete('other', tid)
        assert await files.список('owner', tid)
        assert await chat_store.delete('owner', tid)
        assert not await files.список('owner', tid)
        assert not await chat_store.owns('owner', tid)

    asyncio.run(check())


@pytest.mark.parametrize('out,expected', [
    ('{"ошибка":"нет CSV"}', 'error'), ('{"ok":false}', 'error'),
    ('{"id":1,"error":"missing"}', 'error'), ('{"превью":[1]}', 'ok'),
])
def test_tool_result(out, expected):
    assert chat_tools._исход(out) == expected


@pytest.mark.skipif(not shutil.which('node'), reason='Node.js')
def test_upload_retry_and_job_poll():
    wire = (Path(__file__).parents[1] / 'desktop/ui/core/wire113.js').read_text(encoding='utf-8')
    functions = []
    for name in ('flushFiles13', 'livePollRuns13', 'loadRuns', 'livePickRun13'):
        start = wire.index('async function ' + name + '(')
        functions.append(wire[start:wire.index('\n}', start) + 2])
    functions.append(next(line for line in wire.splitlines() if line.startswith('function summaryFile13(')))
    subprocess.run(['node'], input=('\n'.join(functions) + '''
const assert = require('node:assert/strict');
const M = '', c = {}, summaryOriginals13 = new WeakMap(), view = '', notify12 = () => {}, b64_13 = async x => x;
const liveIds = new Map([[c, 7]]), pendFiles13 = new Map(), watchJobs13 = new Map();
const items = [1, 2].map(file => ({file, name:'same.csv'}));
pendFiles13.set(c, items);
const calls = [], notices = [], известить13 = (...args) => notices.push(args);
let pollingJobs13 = false, liveRuns, liveRunsRunning = [{job_id:'j1'}];
let api = async (_, opts) => {
  const id = JSON.parse(opts.body).data_b64;
  calls.push(id);
  return {ok:calls.length !== 2, id};
};
(async () => {
  const m = {q:'QA', pick13:{}, handoverRun13:'run-42'}, launches = [];
  Object.assign(globalThis, {liveMsg13:() => ({m,t:c}), liveAIds13:[null,'qa'],
    livePickNoteЗакрыть13:()=>{}, liveThinkStart13:()=>{}, liveCtx13:()=>'',
    liveRun13:async (_,t,opts) => launches.push(opts.handover_run_id)});
  await Promise.all([livePickRun13(1,'qa'),livePickRun13(1,'qa')]);
  assert.deepEqual(launches,['run-42']);
  assert.equal(await flushFiles13(c), false);
  assert.equal(pendFiles13.get(c)[0], items[1]);
  assert.equal(await flushFiles13(c), true);
  assert.deepEqual(calls, [1,2,2]);
  api = async () => { throw Error('offline'); };
  await livePollRuns13(); await livePollRuns13();
  assert.equal(liveRunsRunning.length, 1);
  let status = 'awaiting_hitl';
  api = async path => path.includes('/jobs/') ? {status, run_id:'r1'} : {runs:[], running:[]};
  await livePollRuns13(); assert.equal(notices.length, 0);
  status = 'done'; await livePollRuns13(); await livePollRuns13();
  assert.equal(notices.length, 1); assert.equal(notices[0][3], 'detail:r1');
})().catch(e => { console.error(e); process.exitCode = 1; });
''').encode(), check=True)
