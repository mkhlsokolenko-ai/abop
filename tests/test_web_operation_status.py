"""Реальные обработчики веб-клиента с подменой fetch, без доступа к серверу."""
import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.skipif(not shutil.which('node'), reason='нужен Node.js')
def test_web_operation_status():
    root = Path(__file__).resolve().parents[1]
    template = (root / 'webapp/src/template.html').read_text(encoding='utf-8')

    def between(start, end):
        i = template.index(start)
        return template[i:template.index(end, i)]

    methods = '\n'.join([
        between('  retireAgent(id)', 'deleteAgent(id, name)'),
        between('  loadScimStatus() {', 'loadMcp() {'),
        between('  clientReport(org) {', '  clientProbe() {'),
    ])
    save = between('      saveRecipe: () =>', '      previewOkCount:')
    script = '''
const assert = require('node:assert/strict');
let status, body;
const fetch = async () => {
  if (!status) throw Error('offline');
  return { status, ok: status >= 200 && status < 300, json: async () => body };
};
class Screen {
  state = {modal:'recipe', recipesList:[], sourceValue:'draft'};
  _canMutate() { return true; }
  setState(patch) { Object.assign(this.state, patch); }
  showToast(msg) { this.msg = msg; }
  reloadAgents() { this.reloaded = true; }
  loadData() { this.reloaded = true; }
  editor() { const s = this.state; return { ''' + save + ''' }; }
''' + methods + '''
}
(async () => {
  for (status of [0, 401, 403, 404, 422, 503, 200]) {
    for (const action of ['retireAgent','restoreAgent']) {
      const a = new Screen();
      await a[action]('agent');
      assert.equal(!!a.reloaded, status === 200);
      assert.match(a.msg, status === 200 ? /^Агент / : /^Не удалось/);
    }
    const r = new Screen();
    body = {recipe:'draft'};
    await r.editor().saveRecipe();
    assert.equal(r.state.modal, status === 200 ? null : 'recipe');
    assert.equal(r.state.sourceValue, 'draft');
    assert.equal(!!r.reloaded, status === 200);
    assert.match(r.msg, status === 200 ? /Рецепт сохранён/ : /Не удалось/);
    const c = new Screen();
    body = {findings:[]};
    await c.clientReport('org');
    assert.ok(c.msg);
    assert.equal(c.msg.includes('Прогонов с находками'), status === 200);
    if (status === 401) assert.match(c.msg, /Войдите/);
    if (status === 403) assert.match(c.msg, /Нет доступа/);
    await c.loadScimStatus();
    assert.equal(c.state.scimOn, status === 200);
    const label = c.scimStatusLabel(c.state);
    assert.equal(label === 'нужна авторизация', status === 401);
    assert.equal(label === 'конфигурация доступна', status === 200);
  }
  status = 200; body = {};
  const invalid = new Screen();
  await invalid.editor().saveRecipe();
  assert.equal(invalid.state.modal, 'recipe');
  await invalid.clientReport('org');
  assert.match(invalid.msg, /прочитать ответ/);
})().catch(err => {console.error(err); process.exitCode = 1;});
'''
    result = subprocess.run(['node', '-'], input=script, capture_output=True, encoding='utf-8', timeout=15)
    assert result.returncode == 0, result.stderr
