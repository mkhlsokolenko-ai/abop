"""Сторожа экрана «MCP Gateway» веб-платформы (слово владельца 21.12: выкатить только экран MCP Gateway
со всеми вкладками и подключить всё к живым ручкам прода). Компонент McpGateway.dc.html:
вкладки Шлюзы · Реестр серверов · Клиенты и вход, строка → правая панель «Что получает / Настроить»,
тоглы и группы инструментов; данные — /api/mcp/* и /api/rights/catalog."""
import io
import os

ROOT = os.path.join(os.path.dirname(__file__), "..", "webapp")


def _read(p):
    return io.open(os.path.join(ROOT, *p.split("/")), encoding="utf-8").read()


def test_шаблон_монтирует_компонент():
    t, m = _read("src/template.html"), _read("src/components/McpGateway.dc.html")
    assert '<dc-import name="McpGateway" mg="{{ mcpgwRt }}" hint-size="100%,700px"></dc-import>' in t, "компонент не смонтирован в шаблоне"
    assert "mcpgwDisp: s.screen === 'mcpgw' ? 'block' : 'none'" in t and "mcpgwRt: { active: s.screen === 'mcpgw', me: s.me }" in t
    assert "isMcpGwScreen: s.screen === 'mcpgw'" in t and "loadMcp()" in t, "старый роутинг mcpgw/loadMcp должен остаться"
    start = t.index('aria-label="MCP Gateway"')
    assert "McpGateway" in t[start:start + 300]
    for word in ("Шлюзы", "Реестр серверов", "Клиенты и вход", "Что получает", "Настроить"):
        assert word in m, word
    assert "class Component extends DCLogic" in m


def test_ручки_прода_подключены():
    m = _read("src/components/McpGateway.dc.html")
    need = [
        "'/api/mcp/gateways'", "encodeURIComponent(gid) + '/tools'", "encodeURIComponent(id) + '/journal'",
        "'/api/mcp/gw-settings'", "'/api/mcp/servers'", "'/discover'", "'/submit'", "'/approve'", "'/reject'", "'/revoke'",
        "'/api/mcp/clients'", "encodeURIComponent(cid) + '/token'", "encodeURIComponent(cid) + '/revoke'",
        "'/api/rights/catalog?kind=dept'", "send('DELETE', '/api/mcp/gateways/'", "send('DELETE', '/api/mcp/servers/'"
    ]
    for s in need:
        assert s in m, "нет ручки: " + s
    assert "tools_mode: 'selected'" in m and "tools_mode: mode" in m, "настройка инструментов не пишет tools_mode"
    assert "default_tier" in m and "catalog" in m, "настройки витрины не читаются/не пишутся"


def test_тоглы_инструментов_и_права():
    m = _read("src/components/McpGateway.dc.html")
    assert "_togTool(k)" in m and "_setMode(" in m and "_togOpen(" in m, "нет тоглов/групп инструментов"
    assert "swBg" in m and "knX" in m, "тогл не рисуется"
    assert "_canManage() { const l = this._lvl(); return l === 'admin' || l === 'support' || l === 'manager'; }" in m
    assert "_canAdmin() { return this._lvl() === 'admin'; }" in m
    assert "replace(/^mcp-/, '')" in m, "имя клиента должно уходить без префикса mcp- (его добавит сервер)"
    assert "клиент не должен создаваться на '*'" in m or "у клиента обязан быть отдел из реестра" in m
    assert "navigator.clipboard" in m, "копирование endpoint/секрета не работает"
    assert "keydown" in m and "Escape" in m, "Esc не закрывает правую панель"


def test_манифест_оболочка_сборка():
    man, sh, idx = _read("src/manifest.json"), _read("src/shell.html"), _read("index.html")
    assert '"file": "components/McpGateway.dc.html"' in man, "компонент не в манифесте"
    assert '{"id":"./McpGateway.dc.html","uuid":"c41f7a8e-2b93-4d65-9e18-7a6c5d0b3f24"}' in sh, "нет ext_resources в shell.html"
    assert "McpGateway" in idx and "c41f7a8e-2b93-4d65-9e18-7a6c5d0b3f24" in idx, "сборка index.html без компонента — пересобрать"
