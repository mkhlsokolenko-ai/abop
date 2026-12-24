import asyncio
import shutil
import subprocess
from pathlib import Path

import pytest
from test_chat_attachments_ingest import _вложение, _окружение, ai, ape
from server import run_exec


def test_структура_важнее_имени_и_нет_старого_справочника():
    with _окружение():
        def загрузить(*files):
            return asyncio.run(ai.загрузить_вложения({'id': 'oddc'}, 'Составь ОДДС за 2025 год по счёту 51', list(files)))

        card = dict(_вложение(1, 'Карточка счета 51.xlsx'), name='данные.xlsx')
        articles = dict(_вложение(2, 'Статьи ДДС.xlsx'), name='ОСВ.xlsx')
        first = загрузить(card, articles)
        assert not first['ошибки']
        assert any(z['рецепт'] == 'oddc_dds_articles' for z in first['загружено'])
        second = загрузить(card, dict(articles, name='Карточка счета 51.pdf'))
        assert not second['ошибки']
        package = second['пакет_оддс']
        assert not ape.записи_без_демо('dds_article', {'пакет': package})
        result = {'verdict': {'ok': True}, 'findings': [{'skill': 'oddc-build', 'structured': {}}]}
        run_exec._оддс_подменить(result, package, second['ограничения'])
        notes = result['findings'][0]['structured']['пояснения']
        assert all(x in notes for x in ('ОСВ', 'справочника', 'банковских операций', 'не включён'))
        assert not result['verdict']['ok']


@pytest.mark.skipif(not shutil.which('node'), reason='нужен Node.js')
def test_чат_ждёт_действия_до_запуска():
    core = Path(__file__).resolve().parents[1] / 'desktop/ui/core'
    subprocess.run(['node', '--input-type=module'], cwd=core, check=True, encoding='utf8', input=r'''
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
const src = readFileSync('wire113.js','utf8');
const intakeSrc = readFileSync('documentIntake.js','utf8');
const {intake, intakeQuestion} = await import('data:text/javascript;base64,' + Buffer.from(intakeSrc).toString('base64'));
const quiz = src.slice(src.indexOf('const QUIZ_HEAD13'), src.indexOf('function quizАктивен13'));
const send = src.slice(src.indexOf('async function liveSend()'), src.indexOf('// ── старт живого слоя'));
const c = {files:['data.xlsx'], attachments13:[{name:'data.xlsx',id:1,signals:['card'],chars:200000}], messages:[], agent:0, draft:'посмотри'};
const calls = [], A = [['ОДДС']], liveAIds13 = ['oddc'], liveIds = new Map([[c,1]]), preparing13 = new WeakSet();
const view = 'chat', dept = 0, render = ()=>{}, flushFiles13 = async ()=>true, liveThinkStart13 = ()=>{}, refreshChBlock13 = ()=>{}, liveCtx13 = ()=>'';
const liveRun13 = async m=>calls.push(['run',m.q]), liveStream13 = async m=>calls.push(['chat',m.q]);
const notify12 = msg=>{throw Error(msg)};
let _seq = 0, threads = [];
const [liveSend, quiz13] = eval(quiz + send + '\n[liveSend,quiz13]');
await liveSend();
assert.equal(calls.length,0);
const parsed = quiz13(c.messages.at(-1).answer);
assert.match(parsed.хвост,/ОСВ/);
assert.match(parsed.хвост,/100 000/);
assert.match(parsed.варианты[0].текст,/ОДДС/);
c.draft = 'А) ' + parsed.варианты[0].текст;
await liveSend();
assert.equal(calls.length,1);
assert.match(calls[0][1],/^Подготовь ОДДС/);
c.messages = []; c.attachments13[0].id = 2; c.draft = 'Сверь обороты за 2025 год';
await liveSend();
assert.deepEqual(calls[1],['run','Сверь обороты за 2025 год']);
c.messages = []; c.draft = ''; await liveSend();
assert.equal(calls.length,2);
c.draft = 'Б'; await liveSend();
assert.equal(calls[2][0],'chat');
c.messages = []; c.attachments13[0].signals = ['balance']; c.draft = 'Подготовь ОДДС за 2025 год';
await liveSend();
assert.equal(calls.length,3);
assert.match(c.messages.at(-1).answer,/не запущен/);
assert.equal(c.draft,'Подготовь ОДДС за 2025 год');
c.messages = []; c.attachments13[0].signals = ['balance']; c.draft = 'Подготовь ОДДС за 2025 год';
await liveSend();
assert.equal(calls.length,3);
assert.match(c.messages.at(-1).answer,/не запущен/);
assert.equal(c.draft,'Подготовь ОДДС за 2025 год');
assert.equal(intake(c.attachments13,'Проанализируй динамику затрат').ask,false);
assert.equal(intake(c.attachments13,'проанализируй документы').ask,true);
''')
