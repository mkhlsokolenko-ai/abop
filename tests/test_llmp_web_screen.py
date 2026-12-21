"""Сторожа экрана «LLM Proxy» веб-платформы (слово владельца 21.12: приступай к LLM Proxy,
дизайн как у MCP Gateway + мокап ABOP_V7). Компонент LlmProxy.dc.html: вкладки Каталог ·
Профили маршрутизации · Доступы · Виртуальные ключи, строка → правая панель,
данные — /api/admin/providers, /api/llm/*, /api/rights/catalog."""
import io
import os

ROOT = os.path.join(os.path.dirname(__file__), "..", "webapp")


def _read(p):
    return io.open(os.path.join(ROOT, *p.split("/")), encoding="utf-8").read()


def test_шаблон_монтирует_компонент():
    t, m = _read("src/template.html"), _read("src/components/LlmProxy.dc.html")
    assert '<dc-import name="LlmProxy" lp="{{ llmProxyRt }}" hint-size="100%,700px"></dc-import>' in t, "компонент не смонтирован в шаблоне"
    assert "llmProxyDisp: s.screen === 'llm' ? 'block' : 'none'" in t
    assert "llmProxyRt: { active: s.screen === 'llm', me: s.me }" in t
    assert 'aria-label="LLM Proxy"' in t
    for word in ("Каталог", "Профили маршрутизации", "Доступы", "Виртуальные ключи", "Проверить маршрут"):
        assert word in m, word
    assert "class Component extends DCLogic" in m


def test_ручки_прода_подключены():
    m = _read("src/components/LlmProxy.dc.html")
    need = [
        "'/api/admin/providers'", "'/api/admin/providers/test'", "'/api/admin/llm'",
        "'/api/llm/pools'", "'/api/llm/keys'", "'/api/llm/status'", "'/api/rights/catalog'",
        "'/api/llm/model-policy'", "'/api/llm/routing'", "'/api/llm/runs-route'",
        "'/api/llm/keys/policy'", "'/revoke'", "'/accounts'", "'/pool'", "'/models'",
        "'/api/llm/v1'",
    ]
    for s in need:
        assert s in m, "нет ручки: " + s
    assert "PUT" in m and "DELETE" in m and "POST" in m, "мутации экрана не подключены"


def test_формы_тоглы_права_и_пустые_состояния():
    m = _read("src/components/LlmProxy.dc.html")
    assert "_canManage() { const l = this._lvl(); return l === 'admin' || l === 'support' || l === 'manager'; }" in m
    assert "_canAdmin() { return this._lvl() === 'admin'; }" in m
    assert "api_key: key || ''" in m and "f.api_key || ''" in m, "проверка подключения не отправляет введённый ключ"
    assert "navigator.clipboard" in m, "копирование endpoint/секрета не работает"
    assert "keydown" in m and "Escape" in m, "Esc не закрывает правую панель"
    for v in ("mEmpty", "poolEmpty", "keyEmpty", "keyEmptyTxt"):
        assert v in m, "нет пустого состояния: " + v
    assert "Модели не найдены" in m and "Профилей ещё нет" in m and "Ключей нет" in m


def test_манифест_оболочка_сборка():
    man, sh, idx = _read("src/manifest.json"), _read("src/shell.html"), _read("index.html")
    assert '"file": "components/LlmProxy.dc.html"' in man, "компонент не в манифесте"
    assert '{"id":"./LlmProxy.dc.html","uuid":"30bebd92-6201-407b-8a6a-e838112c2c4c"}' in sh, "нет ext_resources в shell.html"
    assert "LlmProxy" in idx and "30bebd92-6201-407b-8a6a-e838112c2c4c" in idx, "сборка index.html без компонента — пересобрать"
