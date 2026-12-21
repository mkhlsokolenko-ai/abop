"""Сторожа экрана «Права доступа» веб-платформы (исходники webapp/src и сборка webapp/index.html):
шторка «Права агента» из паспорта агента и разделы-аккордеоны вкладки «Что получает» (слово владельца 19.12)."""
import io
import os

ROOT = os.path.join(os.path.dirname(__file__), "..", "webapp")


def _read(p):
    return io.open(os.path.join(ROOT, *p.split("/")), encoding="utf-8").read()


def test_шторка_прав_из_паспорта_смонтирована():
    t, o, r = _read("src/template.html"), _read("src/components/Overlays.dc.html"), _read("src/components/Rights.dc.html")
    assert "openAgentRights(a) {" in t and "rightsBack() {" in t, "в шаблоне нет перехода паспорт → права и возврата"
    assert "rightsOpen" in t and "rt.back" not in t
    assert "openAgentRights" in o and "права агента ▸" in o, "в паспорте нет кнопки «права агента ▸»"
    assert "openOuter(o) {" in r, "Rights не умеет открываться поверх паспорта"
    close = r[r.index("  close() {"):r.index("  back() {")]
    assert "rt.close(); return;" in close, "поверх паспорта панель должна закрывать обе шторки (владелец экрана)"


def test_что_получает_разделы_аккордеоны():
    r = _read("src/components/Rights.dc.html")
    assert 'aria-expanded="{{ b.open }}"' in r and "togFn" in r, "шапка раздела «Что получает» — не кнопка-аккордеон"
    assert "togSec(sc.id)" in r and "getOpen" in r
    assert "n <= 6" in r, "короткие разделы открыты сразу, длинные — свёрнуты"
    i, j = r.index('value="{{ b.open }}"'), r.index('list="{{ b.rows }}"')
    assert i < j < r.index("</sc-if>", i), "строки раздела должны лежать внутри раскрытого состояния"


def test_настроить_разделы_аккордеоны_и_живой_опрос():
    # слово владельца 19.12: «Настроить» — не плоская вкладка-куча, а разделы-дропдауны (инструменты · системы ·
    # подключения · клиенты) + строка «сейчас подключено» из опроса реестров при открытии шторки
    r = _read("src/components/Rights.dc.html")
    assert r.count('aria-expanded="{{ b.open }}"') >= 2, "вкладка «Настроить» — не аккордеоны разделов"
    assert "togESec(sc.id)" in r and "eOpen: {}" in r, "нет состояния раскрытых разделов «Настроить»"
    i = r.index('aria-expanded="{{ b.open }}"', r.index('aria-expanded="{{ b.open }}"') + 1)   # второй аккордеон — «Настроить»
    assert r.index('list="{{ eBlocks }}"') < i < r.index('list="{{ b.rows }}"', i) < r.index("</sc-if>", i), \
        "строки раздела «Настроить» должны лежать внутри раскрытого состояния"
    assert 'value="{{ eLiveHas }}"' in r and "сейчас подключено" in r and "eLive: e.live" in r, "нет строки «сейчас подключено»"
    assert "eTabs" not in r and "eRows" not in r and "st.sec" not in r, "плоские вкладки «Настроить» должны уйти"
    # компонент едет в бандл сжатым — эквивалентность сборки проверяет `python webapp/build.py check`


def test_отделы_редактор_потолка():
    r = _read("src/components/Rights.dc.html")
    assert "'/api/rights/departments/' + encodeURIComponent(s.id) + '/ceiling'" in r, "карточка отдела не пишет в ручку потолка"
    assert "edit: this._canGrant() ? 'full' : 'none'" in r, "потолок отдела правит только admin"
    assert "_lvlDirty()" in r and "dlevel: null" in r, "уровень лестницы — сегмент с черновиком, а не строка"
    assert "hasTill: live && !need && !узко && !st.card.dept" in r and "till: this.state.card.dept ? 'never' : ''" in r, "потолок отдела — без срока"
    assert 'aria-pressed="{{ o.on }}"' in r and "eBase: full, eCeil: dept" in r, "нет сегмента уровня или у отдела показана база Keycloak"
    assert "const full = isFull && !dept" in r, "у отдела не должно быть кнопок «отозвать доступ / сессии»"


def test_сузить_модели_без_срока():
    # D1 (слово владельца 21.12 «пункт 2 — права»): мокап «Права агента», m2 — «сузить» и наследование без срока;
    # чипы моделей у наследующей строки (admin и manager своего агента) сужают без лестницы срока и без основания
    r = _read("src/components/Rights.dc.html")
    assert "d.st === 'on' ? !this._narrow(s) : (d.st === 'off' && s.st === 'inh')" in r, "строка «вкл · список» не должна требовать срок"
    assert "live || (models && stt === 'inh' && (o.full || o.lim))" in r, "у наследующей строки моделей нет чипов «сузить»"
    assert "this._touch(id, { st: 'on', till: '', days: null, date: false, pick: false, seg, off })" in r, "чип наследства не делает черновик строкой «вкл · список»"
    assert "seg.length >= всё.length" in r and "delete dr[id]" in r, "все чипы возвращены — черновик должен сниматься"
    assert "hasTill: live && !need && !узко && !st.card.dept" in r and "'сужено · '" in r, "у суженной строки не должно быть кнопки срока"
    assert "rows.some(r => r.st === 'on' && !(r.seg && r.seg.length && !r.till))" in r, "«сузить» не должно требовать основание при сохранении"
    assert "const выдаёт = " in r and "!выдаёт" in r, "сохранение не различает выдачу и сужение"


def test_сборка_несёт_экран_прав():
    # компоненты едут в бандл сжатыми (манифест): содержимое проверяет `python webapp/build.py check` в CI
    b, man = _read("index.html"), _read("src/manifest.json")
    assert "openAgentRights" in b and "rightsBack" in b, "в сборке webapp/index.html нет перехода паспорт → права — пересобрать"
    assert "Rights.dc.html" in man and "Overlays.dc.html" in man, "компонент экрана прав не зарегистрирован в манифесте"


def test_отделы_реестр_шаг2():
    # шаг 2 плана прав: в «Настроить» отдела — блок реестра (руководитель, статус, кадровый ключ), PATCH до потолка
    r = _read("src/components/Rights.dc.html")
    assert "реестр отдела" in r and 'value="{{ eReg }}"' in r, "нет блока реестра отдела"
    assert "<select value=\"{{ eHeadVal }}\"" in r and 'value="{{ eKeyVal }}"' in r and "eStatus" in r, "нет полей реестра"
    assert "method: 'PATCH'" in r and "_regPatch()" in r and "eCeil: dept && !archived" in r, "реестр не сохраняется или архив не гасит потолок"
    assert "this._regDirty()" in r and "regHead: undefined" in r, "черновик реестра не входит в несохранённые изменения"


def test_отделы_бюджет_суток():
    # слово владельца 20.12 «1 — понял дела»: экран бюджета отдела — «Права доступа» → «Отделы» → карточка:
    # суточный лимит ₽ + расходы за 24 ч; читает любую карточку отдела, лимит правит admin (PUT отдельной кнопкой)
    r = _read("src/components/Rights.dc.html")
    assert "'/api/departments/' + encodeURIComponent(s.id) + '/budget'" in r, "карточка отдела не читает бюджет суток"
    assert "budget: (bud && bud.ok && bud.j) || null" in r and "pBudHas: !!bud" in r, "бюджет не доезжает до «Что получает»"
    assert "бюджет · сутки" in r and "лимит" in r and "за 24 ч" in r, "нет строки бюджета в карточке"
    assert "eBud: dept && !archived && !!bud" in r, "лимит правит только admin и не в архиве"
    assert "method: 'PUT'" in r and "лимит_руб: лимит" in r, "лимит не пишется ручкой бюджета"
    assert "resetBud() { this._budPut(null" in r and "eBudResetFn" in r, "нет сброса лимита"
    assert "budVal: undefined" in r, "черновик лимита не сбрасывается вместе с «Отмена»"
