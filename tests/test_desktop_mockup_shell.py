# -*- coding: utf-8 -*-
"""Сторож разворота «мокап = оболочка» (14.12, слово владельца: «взять мокап полностью
и прикрутить ручки там, где они есть»).

Разделение труда: boot113.js (мокап v11.3.2) рисует ВСЁ — каркас, экраны, примитивы;
wire113.js (ES-модуль) подменяет данные и действия живыми ручками сайдкара. Прежний
каркас app.js и modules/*/panel.js не грузятся. Здесь правила:

1. оболочка = мокап: index.html подключает v113.css + boot113.js + wire113.js, и НЕ грузит
   старый app.js;
2. живой слой держит все перехваты (act/send/render + экраны runs/decisions/cabinet/filterRows);
3. Граф в десктопе нет (владелец 14.12: «Граф остаётся только в полноценной веб версии»);
4. файлы оболочки в бандле есть: v113.css, boot113.js, wire113.js, vendor/pdf.js;
5. живые ручки: вход, треды, агенты, очередь решений, расход, прогоны, расписания;
6. демо-данные уходят при входе: initLive заменяет threads/A на живые.
"""
from __future__ import annotations

import re
from pathlib import Path

КОРЕНЬ = Path(__file__).resolve().parents[1]
UI = КОРЕНЬ / "desktop" / "ui"
INDEX = (UI / "index.html").read_text(encoding="utf-8")
WIRE = (UI / "core" / "wire113.js").read_text(encoding="utf-8")
BOOT = (UI / "core" / "boot113.js").read_text(encoding="utf-8")
CSS = (UI / "core" / "v113.css").read_text(encoding="utf-8")
CHAT = (КОРЕНЬ / "desktop" / "sidecar" / "modules" / "chat" / "module.py").read_text(encoding="utf-8")


def test_оболочка_мокапа_подключена_целиком():
    assert 'href="core/v113.css"' in INDEX, "нет стилей мокапа"
    assert 'src="core/boot113.js"' in INDEX, "нет каркаса мокапа"
    assert '<script type="module" src="core/wire113.js">' in INDEX, "живой слой не модуль"
    assert 'src="core/app.js"' not in INDEX, "старый app.js-каркас не должен грузиться"
    assert 'src="core/vendor/pdf.js"' in INDEX, "PDF-экспорт мокапа без jsPDF"


def test_файлы_оболочки_в_бандле():
    for п in ("core/v113.css", "core/boot113.js", "core/wire113.js", "core/vendor/pdf.js"):
        assert (UI / п).exists(), "нет файла оболочки: " + п
        assert (UI / п).stat().st_size > 1000, "файл оболочки подозрительно мал: " + п


def test_живой_слой_держит_все_перехваты():
    for перехват in (
        "const superAct = act",          # роутер: наши действия раньше мокапа
        "send = liveSend",               # отправка стримом
        "const superRender = render",    # живые числа поверх мокаповского рендера
        "const superRunsList13 = runsList13",      # журнал прогонов
        "const superDecisions13 = decisions13",    # решения
        "const superCabinet13 = cabinet13",        # кабинет
        "const superFilterRows = filterRows",      # результаты
    ):
        assert перехват in WIRE, "живой слой потерял перехват: " + перехват


def test_графа_в_десктопе_нет():
    """Владелец 14.12: «Граф — только в полноценной веб версии платформы управления»."""
    for имя, текст in (("boot113.js", BOOT), ("wire113.js", WIRE), ("index.html", INDEX)):
        assert "graphlens" not in текст, имя + " снова знает про Граф"
        assert "Граф" not in текст or имя != "wire113.js", "живой слой упоминает Граф"


def test_живые_ручки_обвязаны():
    for ручка in (
        '"/api/auth/me"', "/api/auth/login",
        'M + "/threads"',                 # треды и история — через общий префикс чата
        'M + "/abop-agents"',             # карточки живых агентов
        '"/api/modules/decisions/queue',
        '"/api/modules/runs/spend"',
        '"/api/modules/runs/list',
        '"/api/modules/agents/schedules"',
        '"/api/modules/runs/item/"',
        '"/api/modules/runs/origin/"',
        "/decide",
    ):
        assert ручка in WIRE, "живой слой не звонит: " + ручка


def test_вход_и_демо_уходят():
    assert "initLive" in WIRE and "loginModal" in WIRE, "нет живого входа"
    assert "loadThreads" in WIRE and "threads = " in WIRE, "демо-треды не заменяются живыми"
    assert "A.length = 0" in WIRE, "демо-агенты не заменяются живыми"


def test_csp_пускает_к_сайдкару():
    assert re.search(r"connect-src[^;\"]*127\.0\.0\.1:\*", INDEX), \
        "CSP не пускает живой слой к сайдкару"
    assert re.search(r"script-src[^;\"]*'self'", INDEX), "CSP разболтан: чужие скрипты"


def test_стрим_разбирается_по_событиям():
    """SSE живого чата: события режутся по пустой строке, прирост — полем delta (грабля
    14.12: парсинг всего буфера на каждом chunk давал дубль «ООКОК»)."""
    assert 'buf.indexOf("\\n\\n")' in WIRE, "события не режутся по пустой строке"
    assert 'buf = buf.slice(i + 2)' in WIRE, "обработанное событие не покидает буфер"
    assert 'd["delta"]' in WIRE, "ответ собирается не по приросту delta"


def test_режим_ответа_х3_в_композере():
    """Тогл «Обычный/Усиленный ×3» (deep, 14.12 слово владельца) вернулся из прежнего чата:
    кнопка в композере каркаса, выбор переживает перезапуск и уходит в send-stream живым слоем.
    Режим развязан с маршрутом модели в шапке (прежде срослись через переменную model)."""
    assert "modeBtn13()" in BOOT, "кнопка режима не в композере каркаса"
    assert "chatDeep13" in BOOT and "abop113.deep" in BOOT, "выбор режима не переживает перезапуск"
    assert "deep=model===0" not in BOOT, "режим снова сросся с маршрутом модели"
    assert "deep: !!chatDeep13" in WIRE, "liveSend не передаёт deep серверу (×3 не работает)"


def test_хвосты_дифаудита_pdf13_и_мёртвый_back():
    """Хвосты паритета v11↔boot113 (15.12): (1) кнопка «Отчёт PDF» живого прогона — в liveAct
    ветка матчила ПОЛНЫЙ ключ (key === "pdf13"), а ключ с идом «pdf13:run-…» молчал — теперь
    по префиксу; кнопка вернулась и в строку журнала прогонов. (2) case 'back13' с viewHist13
    был мёртв (стек никто не наполнял) — живая механика «Назад» это back111()/history111."""
    assert 'a === "pdf13"' in WIRE, "pdf13 матчится не по префиксу — кнопка с идом молчит"
    assert 'key === "pdf13"' not in WIRE, "вернулся матч полного ключа pdf13"
    assert "pdf13:\" + m.id" in WIRE, "в строке журнала прогонов нет кнопки PDF"
    assert "viewHist13" not in BOOT, "мёртвый стек переходов вернулся в boot113"


def test_композер_чипы_иконками_и_поле_5_строк():
    """Слово владельца 15.12 (утро): чип исполнителя и тогл «Обычный/Усиленный» место в
    форме жрали — стали иконками с tooltip (паттерн file/send), состояние читается в
    title («Исполнитель: Автовыбор»); поле ввода подросло до 4-5 строк (rows=5)."""
    assert "b('pick','','agents'" in BOOT, "чип исполнителя не иконка"
    assert "Исполнитель: " in BOOT, "tooltip исполнителя пропал"
    assert "b('mode13','',chatDeep13" in BOOT, "тогл режима не иконка"
    assert "chatDeep13?'Усиленный':'Обычный'" not in BOOT, "тогл снова с текстом на чипе"
    assert 'rows="5"' in BOOT, "поле ввода не подросло до 4-5 строк"


def test_цепочки_чипом_и_модалкой_в_чате():
    """Слово владельца 15.12: «Ваши цепочки» — чипом в строку действий лендинга (Навыки/
    Инструменты/Шаблоны/…), выбор через однотипную модалку; выбранная цепочка подставляется
    в чат чипом композера (c.pipeName13), отправка уходит в /pipelines/run контекстом.
    Прежняя отдельная секция #pipes13 на лендинге убрана."""
    assert "'pipePick13','Ваши цепочки','chain'" in BOOT, "чипа нет в строке действий acts111"
    assert 'id="pipes13"' not in BOOT, "старая секция цепочек на лендинге не убрана"
    assert 'b(\'pipeOff13\'' in BOOT, "в композере нет чипа выбранной цепочки"
    assert "function livePipePick13" in WIRE, "нет модалки выбора цепочек"
    assert 'a === "pipeSet13"' in WIRE and 'a === "pipeOff13"' in WIRE, "выбор/сброс цепочки не перехвачены"
    assert "c.pipeName13 = String" in WIRE, "выбор не подставляет имя цепочки в чат"
    assert "livePipeRun13(j, q)" in WIRE, "отправка не уходит в цепочку"
    assert "patchPipes13" not in WIRE, "патч старой секции не убран"
    assert "пользовательская цепочка" in WIRE, "в модалке нет пометки"


def test_меню_исполнителя_по_семье_и_сброс_контекста():
    """Слово владельца 14.12: выбор агента из отдела не вываливает весь список — меню режет
    по семье отдела; в меню есть сброс контекста иконкой и «Спросить без агента» (ответ модели
    без запуска прогона, как в прежнем чате)."""
    assert "livePick13" in WIRE and "ДЕПТ_СЕМЬЯ" in WIRE, "меню исполнителя не строится по семьям"
    assert "a.family" in WIRE, "семья агента не доезжает до меню исполнителя"
    assert "ctxReset13" in WIRE, "нет сброса контекста прямо в меню"
    assert "Спросить без агента" in WIRE, "нет вопроса без агента"
    assert "'Автовыбор'" in BOOT, "кнопка композера не называет состояние «Автовыбор»"


def test_плюс_нового_чата_у_блока_чатов():
    """Слово владельца 14.12: плюс в правом углу блока чатов левого рейла — новый чат
    в один клик, рядом с «Недавними чатами»."""
    assert "chHeadRow13" in BOOT and "chPlus13" in BOOT, "нет плюса у «Недавних чатов»"
    assert "chPlus13" in (UI / "core" / "v113.css").read_text(encoding="utf-8"), "плюс не стилизован"


def test_запуск_агента_из_чата_живой():
    """Возврат утерянного (аудит разворота 14.12): выбранному в меню живому агенту уходит
    настоящее поручение — run-agent через очередь ABOP, поллинг run-job, отмена, повтор без кэша.
    Карточка ответа получает поля прогона (бейдж/цена) и ручки по id сообщения."""
    for кусок in ('"/run-agent"', "run-job", "liveRun13", "finishRun13", "liveJob13", "liveAIds13", "no_cache: !!no_cache"):
        assert кусок in WIRE, "запуск агента из чата потерял: " + кусок
    assert "stopSure" in WIRE and "/cancel" in WIRE, "нет отмены идущего прогона"
    assert 'run_agent' in WIRE, "карточки прогонов из истории не распознаются (meta.run_agent)"


def test_вложения_живые():
    """Возврат утерянного: скрепка композера грузит файл в контекст диалога (attach-file,
    base64), снятие чипа убирает файл с сервера; файлы до создания нити доезжают с первым
    поручением (pendFiles)."""
    assert "attach-file" in WIRE and "data_b64" in WIRE, "нет живой загрузки вложений"
    assert 'method: "DELETE"' in WIRE and '"/files/"' in WIRE, "снятие чипа не удаляет вложение"
    assert "pendFiles13" in WIRE and "flushFiles13" in WIRE, "файлы без нити теряются"


def test_треды_переименование_и_удаление():
    """Возврат утерянного: в панели «Все чаты» у живых чатов есть ✎/✕ — переименование
    (PATCH + автоназвание) и удаление с подтверждением (DELETE)."""
    for кусок in ("renCh", "delCh", "delSure13", "/autotitle", 'method: "PATCH"'):
        assert кусок in WIRE, "треды потеряли ручку: " + кусок
    assert "chRender13" in WIRE, "панель «Все чаты» не дооснащается иконками живых чатов"


def test_pdf_и_регулярное_запуск_живые():
    """Возврат утерянного: «Скачать отчёт PDF» (карточка прогона, «/отчёт», more12) идёт
    на серверный отчёт в «Загрузки»; «Сделать регулярным» создаёт крон-триггер агента."""
    assert "agents/report" in WIRE and "pdf13" in WIRE, "нет живого PDF прогона"
    assert "lastReport" in WIRE, "навык «/отчёт» не ведёт на живой PDF"
    assert "agents/trigger" in WIRE and "schedGo13" in WIRE, "нет создания расписания из карточки"
    assert "liveCron13" in WIRE, "форма расписания без выбора крона"


def test_личные_списки_избранное_шаблоны_проекты():
    """Фичевые остатки мокапа (хвост 14.12): избранное прогонов (вкладка «Избранное»
    в «Результатах»), «Передать агенту» (черновик поручения живому агенту), шаблоны
    поручений и проекты — личные списки в localStorage (ручек на сервере нет, данные
    живут в браузере); вёрстка и места — мокаповские."""
    for кусок in ("abop113.stars", "lstar13", "handover13", "pass13", "abop113.tpl",
                  "saveTpl13", "tpl13", "abop113.projects", "assignP13", "projectChat13",
                  "t.projectDraft13", "c.projectDraft13"):
        assert кусок in WIRE, "личные списки потеряли: " + кусок
    assert "liveStars13.has(String(m.id))" in WIRE, "вкладка «Избранное» не фильтрует живые прогоны"
    assert "Проверь результат №" in WIRE, "«Передать агенту» не готовит черновик поручения"
    assert "projectNames.push(...liveProj13.list)" in WIRE, "экран «Проекты» не кормится личным списком"
    assert "liveTpl13.push({ q: m.q, ag: инфо.agent_id, an: инфо.agent_name" in WIRE, \
        "шаблон не запоминает живого агента"


def test_чистый_ллм_вызов_без_контекста():
    """Слово владельца 14.12: «нужен чистый ллм вызов». Слот 0 в A = «Ассистент» (без
    agent_id → send-stream, без прогона): сообщения без агента и вся история больше не
    подписываются первым агентом каталога («Методолог НСИ · Outline»). «Спросить без
    агента», «Сбросить контекст» и новый чат ставят «Без клиента · Любой» и пустые
    источники; звезда/булавка чатов персистятся (abop113.chflags)."""
    for кусок in ("АССИСТЕНТ13", "liveNoOrg13", "Без клиента", "Любой", "abop113.chflags",
                  "liveAIds13.push(undefined)", "liveAIds13[0] != null"):
        assert кусок in WIRE, "чистый чат потерял: " + кусок
    assert "org: liveNoOrg13, per: liveAnyPer13" in WIRE, "база истории рисует подключённого клиента"
    assert "c.agent = 0; c.org = liveNoOrg13" in WIRE, "«Спросить без агента» не сбрасывает контекст"
    assert "scenario111" in WIRE and "patchLanding13" in WIRE, "лендинг живых агентов демо-текстом"


def test_автовыбор_живой_подбор_агента():
    """«Автовыбор» мокапа был демо-регулярками по тексту; теперь — серверная ручка
    /api/agents/match (лексика nlu + семантика, ABAC) через прокси сайдкара:
    уверенный матч (score ≥ 0.3) → прогон подобранного агента, мало слов или неуверенно —
    честный ответ модели. «Спросить без агента» остаётся гарантированно чистым LLM."""
    assert "agents-match" in WIRE and "liveMatch13" in WIRE and "auto13" in WIRE, \
        "«Автовыбор» не ходит в живой подбор"
    assert '"/api/agents/match"' in CHAT, "сайдкар не проксирует подбор"
    assert "score || 0) >= 0.3" in WIRE, "нет порога уверенного подбора"
    assert "need_more" in WIRE, "мало слов для подбора не объясняется"


def test_автовыбор_по_умолчанию_карточка_подбора():
    """Слово владельца 21.12: «Автовыбор» — режим по умолчанию; на действии срабатывает логика
    старого чата (/api/modules/chat/orchestrate): карточка визуально показывает, какой агент
    подобран (счёт-полоска, альтернативы), сборку из навыков и уточнение; вопрос — чистый ответ
    модели. Автозапуска нет — запуск кнопкой; карточка переживает перезагрузку заметкой нити."""
    assert "const th = { agent: -1," in WIRE, "новый тред не в «Автовыборе» по умолчанию"
    for кусок in ("/orchestrate", "liveOrchestrate13", "liveПоказатьПодбор13", "livePickCard13",
                  "выглядитВопросом13", "livePickRun13", "livePickBuild13", "livePickChat13",
                  "apRun13", "apChat13", "apBuild13", "apDraft13", "auto_pick13", "pMeter13"):
        assert кусок in WIRE, "автовыбор-карточка потеряла: " + кусок
    css = (UI / "core" / "v113.css").read_text(encoding="utf-8")
    assert ".pick13{" in css and ".pMeter13" in css, "карточка подбора не стилизована"


def test_подключено_что_не_было_подключено():
    """Аудит 14.12 (разрез А): нарисованное, что не было живым, получает ручки. Клиенты —
    реестр/проба/сохранение/перечитка/вкл-выкл; ИКА отдела; задачи отдела супервайзером;
    реестр находок; навыки чата; сборка агента (author); личная база (/api/me/kb); ЭДО
    (коннекторы+ingest+OCR); права (security/me); доска отдела; фильтры и переходы —
    в localStorage. Живые модалки получают мокаповский облик через route12 (liveRoute13)."""
    for кусок in (
        "liveRoute13",                       # облик живой модалки = мокаповский (критично аудита)
        "loadClients13", "clients/registry", "clients/probe", "clients/save",
        "clRef13", "clState13", "addClient13",
        "families/ika", "liveStats13", "stats13",
        "departments/", "teamGo13", "liveDeptTask13", "dtask13",
        "loadFindings13", "find13", "liveFind13Index", "exportIssues",
        "loadSkills13", "skill13", "skills",
        "liveBuild13", "auth13", "agents/author",
        "liveKbModal13", "kb13", "kbAdd13", "kbFile13", "kbDel13", "kbMsg13",
        "newSched13", "scGo13", "sched13", "schedDel13", "pipe13", "pipeRun13", "loadPipelines13",
        "board13", "bRun13", "bdel13", "board/from-run",
        "liveEdoModal13", "cfile13", "ocr13", "connectors/ingest", "ocr/recognize",
        "privacy111", "security/me",
        "abop113.filter", "abop113.urls",
    ):
        assert кусок in WIRE, "разрез А не подключён: " + кусок


def test_контекст_чата_уходит_в_вызовы():
    """Жалоба владельца 14.12: «кнопки сброса не реагируют — контекст не собирается».
    Строка контекста (клиент/период из композера) уходит и в прогон (run-agent context),
    и в стрим ответа (send-stream context → сайдкар SendIn.context → _build_prompt)."""
    assert "liveCtx13" in WIRE, "нет сборки контекста поручения"
    assert "context: контекст" in WIRE, "контекст не уходит в запуск агента"
    assert "context: liveCtx13(t)" in WIRE, "контекст не уходит в стрим ответа (тред-aware с 21.12)"
    assert 'context: str = ""' in CHAT, "сайдкар не принимает контекст поручения"
    assert "_build_prompt(thread_id, body.prompt, body.context, kb)" in CHAT, "контекст не попадает в промпт"


def test_оргс_клиенты_живые_в_строке_контекста():
    """Решение владельца 14.12: клиенты «полностью живые». Названия живых клиентов
    подменяют демо-строки orgs (строка контекста чата и пульт отдела), «Без клиента»
    держится последним; clients[] пульта — той же длины, что orgs."""
    assert "orgs.splice(0, orgs.length," in WIRE, "живые клиенты не подменяют orgs"
    assert 'к["состояние"] !== "выключен"' in WIRE, "выключенные клиенты лезут в контекст"
    assert "clients.splice(0, clients.length," in WIRE, "пульт отдела рисует демо-статусы клиентов"
    assert "liveClIdx13" in WIRE, "нет карты id → индекс для контекста"

def test_быстрый_старт_недавние_и_избранные():
    """Слово владельца 14.12: в «Быстром старте» — агенты, использованные последними,
    или отмеченные звёздочкой. Недавние пишутся при живом запуске (liveRun13), звёзды
    каталога — тогл 'fav' по agent_id; оба списка — localStorage + сервер (14.12, перенос
    в PG: запись через prefSave13), карточки лендинга — те же quick-узлы мокапа, клик →
    scenario111:j → живой choose."""
    assert "liveARemember13(agent_id)" in WIRE, "запуск агента не пишется в недавние"
    assert 'ls13("abop113.arecent"' in WIRE and 'prefSave13("abop113.arecent"' in WIRE, "недавние не персистятся"
    assert 'ls13("abop113.astars"' in WIRE and 'prefSave13("abop113.astars"' in WIRE, "звёзды агентов не персистятся"
    assert 'a === "fav" && liveAIds13[+n] != null' in WIRE, "звезда каталога не перехвачена живым слоем"
    assert "liveAStars13.delete(id); fav.delete(+n);" in WIRE, "тогл не синхронизирует fav мокапа"
    assert "liveAIds13.forEach((id, j) => { if (id != null && liveAStars13.has(id)) fav.add(j); })" in WIRE, "звёзды не восстанавливаются при загрузке"
    assert "for (const id of liveARecent13)" in WIRE, "лендинг не начинает с недавних"
    assert 'el.setAttribute("data-a", "scenario111:" + j)' in WIRE, "quick-карточка не ведёт на живого агента"


def test_строка_контекста_скрыта_когда_не_выбрана():
    """Жалоба владельца 14.12: «даже при сбросе контекста остаётся Ромашка · Ноябрь 2026».
    Стартовый чат и открытые нити — контекст «Без клиента · Любой», строка контекста
    композера скрывается, пока контекст реально не выбран (иначе мокап врёт демо-именем)."""
    assert "c.org = liveNoOrg13; c.per = liveAnyPer13;" in WIRE, "стартовый чат держит демо-контекст"
    assert "org: liveNoOrg13, per: liveAnyPer13, title:" in WIRE, "открытая нить без контекста падает в демо-индекс 0"
    assert "function patchContextRow13" in WIRE, "нет патча строки контекста"
    assert 'row.style.display = пусто ? "none" : ""' in WIRE, "строка не скрывается при пустом контексте"
    assert "patchContextRow13(); patchSkillsChips13(); patchDept13()" in WIRE, \
        "патч строки (и чипов навыков) не вызывается на рендере"


def test_доработки_аудита_модалок():
    """Аудит модалок (17 хвостов): булавка/звезда в таб-порядке + Enter/Space; sticky-футер
    не только sheet13; деструктивные confirm — warn-кнопка, не primary; фокус возвращается
    на источник при закрытии; хардкод цвета глифа — css-токен."""
    assert 'role="button" tabindex="0"' in BOOT, "span role=button вне таб-порядка"
    assert 'tabindex="-1"' not in BOOT, "остались выключенные из таба ручки"
    assert 'e.key !== "Enter" && e.key !== " "' in WIRE, "нет клавиатурной активации span-ручек"
    assert "#dlg.center12>.stack>.row:last-child,#dlg.pop12>.stack>.row:last-child{position:sticky" in CSS, "sticky-футер только у sheet13"
    assert "b('deleteRule111:'+i,'Удалить','close','warnBtn13')" in BOOT, "primary на деструктивном подтверждении"
    assert "b('removeKB111:'+i,'Удалить','close','warnBtn13')" in BOOT, "удаление ЛКБ-материала — обычный вес"
    assert 'modal.addEventListener("close"' in WIRE, "фокус не возвращается при закрытии модалки"
    assert "--info: #659df7;" in CSS and "var(--info)" in BOOT, "хардкод цвета глифа не вынесен в токен"


# ── волна «делай что осталось» (14.12, вечер): живые экраны остатка бэклога ─────────────────────
SIDE_FINDINGS = (КОРЕНЬ / "desktop" / "sidecar" / "modules" / "findings" / "module.py").read_text(encoding="utf-8")
ABOP_CLIENT = (КОРЕНЬ / "desktop" / "sidecar" / "abop_client.py").read_text(encoding="utf-8")


def test_итоги_дня_живые():
    """«Итоги дня» пульта показывали демо-группы «за сеанс». Теперь — живой композит:
    очередь решений, СЕГОДНИШНИЕ прогоны (по created) и расход за сутки; тишина названа."""
    assert 'key === "v13:day" && (liveQueue || liveRuns || spend)' in WIRE, "кнопка «Итоги дня» не перехвачена"
    assert "function liveDay13" in WIRE, "нет живого композита дня"
    assert "toDateString() === сегодня" in WIRE, "прогоны не фильтруются по сегодняшней дате"
    assert 'empty("Сегодня тихо — очередь пуста.")' in WIRE, "пустая очередь не названа тихой"
    assert 'empty("Прогонов сегодня не было.")' in WIRE, "пустой день прогонов не назван"


def test_маршрут_модели_витрина():
    """Модалка «Модель» была демо-переключателем трёх моделей. Маршрут выбирает сервер —
    экран стал витриной /api/llm-status: активная модель, каскад, тариф, честная подпись."""
    assert 'key === "model" && ME && ME.authed' in WIRE, "кнопка модели не перехвачена живым слоем"
    assert 'api("/api/llm-status")' in WIRE, "состояние маршрута не тянется"
    assert "Маршрут выбирает сервер" in WIRE, "нет честной подписи про сервер"
    assert "mbtn.innerHTML = '<span class=\"dot\"></span>'" in WIRE, "шапка не показывает живую модель"


def test_демопрофиль_из_токена():
    """«Демопрофиль» предлагал подменить роли локально. Права из токена: экран показывает
    реального пользователя, подмена выключена и названа."""
    assert 'key === "role111" && ME && ME.authed' in WIRE, "демопрофиль не перехвачен"
    assert "function liveRole13" in WIRE, "нет живого экрана профиля"
    assert "подмена прав в десктопе ничего не меняет" in WIRE, "не сказано, что подмена бессмысленна"


def test_ика_403_вслух():
    """ИКА чужой семьи падала 403 — и пульт молча рисовал демо-ИКА, «не считается» было
    не отличить от «посчитано». Теперь 403 говорит тостом, один раз на отдел."""
    assert "liveIkaWarn13" in WIRE, "нет памяти об уже сказанных тостах ИКА"
    assert "р.status === 403 && !liveIkaWarn13.has(fam)" in WIRE, "403 не проходит в тост (память — по семье места)"
    assert "ИКА отдела не считается" in WIRE, "тост не называет причину"


def test_место_с_сервера_а_не_демо_три_отдела():
    """21.12 (слово владельца «переключение»): живой каркас знал три демо-отдела мокапа по
    индексу (ДЕПТ_СЕМЬЯ[dept]) — реальные отделы в шапке не появлялись. Теперь место приходит
    с сервера: список мест, личный выбор (POST), чип всегда на месте и не активен при <2 местах,
    ручки отдела (ИКА, задачи, исполнитель, доска) идут по семье места."""
    assert 'api("/api/me/workspace")' in WIRE and "await loadМесто13()" in WIRE, "место не грузится на старте"
    assert 'method: "POST", body: JSON.stringify({ отдел: fid })' in WIRE, "выбор места не уходит на сервер"
    assert 'if (key === "departments" && ME && ME.authed && МЕСТО13) { liveМеста13(); return true; }' in WIRE, \
        "клик по чипу отдела ведёт в демо-экран мокапа"
    assert "места13().length >= 2" in WIRE and "delete чипОтдела.dataset.a" in WIRE, \
        "при одном месте чип отдела всё ещё ведёт на выбор"
    старт = WIRE.index("async function initLive()")
    assert WIRE.index("await loadМесто13()", старт) < WIRE.index("loadIka13(), loadDeptTasks13()", старт), \
        "место грузится после ИКА и задач отдела — те посчитаются по прежнему месту"
    остаток = [л for л in WIRE.splitlines() if "ДЕПТ_СЕМЬЯ[dept]" in л and "function семьяМеста13" not in л]
    assert not остаток, "мимо семьи места: " + " | ".join(остаток)


def test_панель_сейчас_сам_приходит():
    """Очередь решений обновлялась только перезапуском. Теперь — поллинг раз в минуту (и в
    фоне: нужны уведомления), новые пункты — тостом и извещением (звук/заголовок/favicon/ОС)."""
    assert "setInterval(() => { void livePoll13(); }, 60000)" in WIRE, "нет поллинга очереди"
    assert "function livePoll13" in WIRE, "нет функции поллинга"
    assert 'известить13("решение", "Нужны решения · +" + новые.length' in WIRE, "новые решения не всплывают тостом"
    assert "livePollSeen13" in WIRE, "нет памяти об уже показанных пунктах"
    assert "function livePollRuns13" in WIRE and "function известить13" in WIRE, "нет общего извещения о готовом прогоне"
    assert "ЗВУК_КЛЮЧ13" in WIRE and "function favicon13" in WIRE, "нет звука/favicon заголовка вкладки"


def test_инструменты_отдела_живые():
    """«Инструменты» были демо-списком из 9 тулов с локальной симуляцией. Теперь — живой
    каталог /abop-tools, запуск в песочнице POST /abop-tools/run, артефакт — в «Загрузки»."""
    assert 'key === "toolList" && ME && ME.authed' in WIRE, "каталог не перехвачен"
    assert 'api(M + "/abop-tools")' in WIRE and 'api(M + "/abop-tools/run"' in WIRE, "нет живых ручек каталога/запуска"
    assert "Array.isArray(р.tools)" in WIRE, "каталог в тонком клиенте не понимает форму {tools} веб-релея"
    assert "toolGo13" in WIRE and "toolSave13" in WIRE, "нет запуска/сохранения артефакта"
    assert '"/abop-artifact/"' in WIRE, "артефакт не забирается через сайдкар"


def test_инструменты_разговора_в_чате():
    """Слово владельца 20.12: «+ инструмент» — дубль кнопки «Инструменты», убран. Инструмент
    подключается к разговору в окне «Инструменты отдела» (весь каталог с запуском в песочнице,
    переключатель «В чат» у чат-тулов) или кнопкой у выбора исполнителя в открытом разговоре;
    выбор живёт весь разговор и уходит в теле каждого send-stream; чипы выбранного — у поля
    ввода с крестиком; журнал tool_start/tool_done — как раньше, форма запуска — из args_schema."""
    assert 'api(M + "/capabilities")' in WIRE and '"/abop-tools?чат=1"' in WIRE, "нет рукояток возможностей/каталога чипов"
    assert 'd["tool_start"]' in WIRE and 'd["tool_done"]' in WIRE and "тулЖурнал13" in WIRE, "журнал инструмента не рисуется"
    assert "+ инструмент" not in WIRE, "кнопка «+ инструмент» не убрана"
    assert "toolAttach13" in WIRE and "toolsChat13" in WIRE and "chipTool13" in WIRE, "нет подключения к разговору/чипов"
    assert "liveThrTools13" in WIRE and 'prefSave13("abop113.chattools", liveThrTools13)' in WIRE, "выбор не живёт весь разговор"
    assert "тулы13.length ? { tools: тулы13 }" in WIRE and "msgTools13" not in WIRE, "выбор не уходит в send-stream"
    assert 'insertAdjacentElement("afterend", div)' in WIRE and "ctxRow13" in WIRE, "чипы не под полем ввода"
    assert 'т["args_schema"]' in WIRE and "toolFields13" in WIRE and "toolInputs13" in WIRE, "форма запуска не из каталога"
    assert "ТУЛ_" not in WIRE, "форма/иконка тулов — на сервере, в клиенте копий нет"
    assert "createObjectURL" in WIRE and '"/abop-artifact/"' in WIRE, "веб не качает артефакт браузером"


def test_кнопка_обновлений_в_шапке():
    """Слово владельца 14.12: «вынеси иконку автопроверки обновлений на верхний реил рядом
    с „Сейчас“». Кнопка update13 рядом с inbox, живёт только в Electron (window.ape),
    готовое обновление подсвечивает кнопку само (onStatus)."""
    assert 'b("update13", "", "refresh"' in WIRE, "нет кнопки проверки обновлений"
    assert '#head [data-a=inbox]' in WIRE, "кнопка не встала рядом с «Сейчас»"
    assert "window.ape.updater && window.ape.updater.onStatus" in WIRE, "нет подписки на готовое обновление"
    assert 'key === "update13"' in WIRE and 'key === "updateGo13"' in WIRE and 'key === "updateDl13"' in WIRE, "нет перехватов check/install/download"
    assert "Автообновление в этой сборке не поддержано" in WIRE, "неподдержанный канал не назван честно"
    # жалоба 15.12: «две кнопки проверки обновлений в рейле» — чип перезагрузки окна
    # (uiLive13) рисовал ту же иконку refresh, что и update13; разводим: repeat ≠ refresh
    assert 'b("uiLive13", "", "repeat"' in WIRE, "чип перезагрузки окна снова как кнопка обновлений"


def test_нормы_канона_живые():
    """«Нормы · CANON» были демо-коллекцией Outline из трёх карточек. Теперь — витрина
    /api/data/canon через сайдкар: список, карточка с текстом-срезом и диффом, «В черновик чата»."""
    assert 'key === "norms" && ME && ME.authed' in WIRE, "нормы не перехвачены"
    assert 'api("/api/modules/findings/canon"' in WIRE, "UI не зовёт ручку норм"
    assert "function liveNorm13" in WIRE and "function liveNormDraft13" in WIRE, "нет карточки нормы/черновика"
    assert "draft8(" in WIRE, "«В черновик чата» не пишет в композер"
    assert '@router.get("/canon")' in SIDE_FINDINGS, "сайдкар не отдаёт список норм"
    assert '@router.get("/canon/{key}")' in SIDE_FINDINGS, "сайдкар не отдаёт норму целиком"
    assert "def canon_list() -> dict:" in ABOP_CLIENT, "клиент не ходит в /api/data/canon"


def test_разметка_находок_пакетом():
    """«Обработать · N» реестра находок говорил «идите в веб». Теперь — форма decide-batch:
    состояние, причина, обязательная дата для «отложено» (иначе сервер 400), в журнал пишется каждая."""
    assert '@router.post("/mark")' in SIDE_FINDINGS, "сайдкар не принимает разметку"
    assert "findings_decide_batch" in SIDE_FINDINGS, "разметка не уходит в decide-batch"
    assert 'api("/api/modules/findings/mark"' in WIRE, "UI не зовёт ручку разметки"
    assert 'select("mark13", ["подтверждено", "отклонено", "исправлено", "отложено"]' in WIRE, "нет выбора состояния"
    assert 'состояние === "отложено" && !до' in WIRE, "«отложено» без даты не остановлено на клиенте"
    assert "КАЖДАЯ" in SIDE_FINDINGS, "не сказано, что журнал пишет каждую находку"


def test_патруль_методолога():
    """Кнопка «Патруль методолога» в правах: заявки по всей установке (manager+) — сверка,
    способы, NCR, назначение; применимое расхождение применяется заявкой через человека."""
    assert 'entry("meth13", "Патруль методолога"' in WIRE, "в «Правах и доступе» нет входа в патруль"
    assert 'api("/api/modules/agents/methodology/patrol")' in WIRE, "патруль не тянется живым слоем"
    assert "methApply13" in WIRE, "нет применения применимого расхождения"
    assert '"/apply"' in WIRE, "применение не уходит в ручку"
    assert 'out("methRefresh13", "Пересобрать", "refresh")' in WIRE, "нет пересбора заявок"


def test_реестр_находок_индексы_не_плывут():
    """Сортировка реестра «по сумме» открывала чужую находку и размечала чужие id: чекбоксы
    несли позицию в СОРТИРОВАННОМ списке, а карточка ждала индекс по items. Теперь клики и
    чекбоксы несут индекс по несортированному items."""
    assert '.map((c, x) => ({ c, x }))' in WIRE, "индекс назначается до фильтрации и сортировки"
    assert 'sel.has(1000 + x)' in WIRE, "разметка использует индекс исходного списка"


def test_плашка_продолжить_по_ширине_композера():
    """Жалоба владельца 14.12: «плашка Продолжить работу не по ширине текстового окна
    чата». Причина: v113.css — склейка style-блоков, и базовое правило .caseBar оказалось
    приклеено к литералу "</style><style>" — селектор невалиден, rule мёртв, плашка
    рисовалась автошириной. Маркеры склейки из css убраны, rule живой (width:100%)."""
    assert "</style>" not in CSS and "<style" not in CSS, "в css остались литералы склейки style-блоков"
    assert "body .caseBar,body .caseStat{display:flex" in CSS, "базовое правило плашки мертво"
    assert "width:100%" in CSS.split("body .caseBar,body .caseStat{")[1].split("}")[0], "плашка не тянется на ширину композера"


def test_контекст_чата_применяется_без_источника():
    """Жалоба владельца 14.12: «сброс агента и контекста в чате не работают». Причина найдена
    репродукцией (jsdom, живой boot113+wire113): в модалке «Контекст чата» каркаса гвард
    «сначала источник» (скопирован с панели «Источники») отказывался применять клиента/период
    без отмеченного источника — «Применить к чату» не менял ничего; строки «Исполнитель»
    в модалке тоже не было, агент оттуда не сбрасывался. Меню исполнителя работало, но видимый
    вход «Контекст чата» не давал ни того, ни другого. Гвард остаётся только у saveSources."""
    assert "case 'ctx':break" in BOOT, "«Применить к чату» снова гвардится чем-то до применения"
    участок = BOOT[BOOT.index("case 'saveSources'"):]
    assert "Выберите источник или приложите файл" in участок.split("case 'resetSources'")[0], \
        "гвард источника потерян у панели «Источники» (там он нужен)"
    сегмент = BOOT[BOOT.index("case 'context'"):BOOT.index("case 'sync'")]
    assert "entry('pick',name(c.agent),'Исполнитель'" in сегмент, \
        "в «Контексте чата» нет входа «Исполнитель» — агента оттуда не сменить/не сбросить"
    assert "case 'ctx':c.org=+id('org').value" in BOOT, "применение org/per не доезжает до мокап-ядра"


def test_клик_человека_не_перетирается_поздней_нитью():
    """Жалоба 14.12: «глюки при переходах по меню и сайдбару — не всегда открывается то, на
    что кликнул». Репродукция (jsdom, нить грузится 400 мс): клик в нить левого рейла,
    пользователь успевает уйти в «Прогоны» — догрузившаяся нить делала render("chat") и
    затирала экран человека. Правило «последнее действие человека побеждает»: тик actSeq13
    ставит каждый клик, openThread/liveSend проверяют его после await и молча выходят.
    Плюс инвариант clients[]/orgs[] в деградации: без реестра orgs удлиняется, clients —
    нет, и clients[m.org].live в route111state ронял render целиком (экран не открывался)."""
    assert "actSeq13++" in WIRE, "тик действий человека не ставится в обёртке act"
    assert "actSeq13 !== тик" in WIRE, "openThread больше не выходит при устаревшем тике"
    assert WIRE.count('if (view === "chat") render("chat")') >= 3, \
        "render после создания/завершения отправки не гвардится текущим экраном"
    деградация = WIRE[WIRE.index("orgs.length < 3"):]
    assert "clients.length < orgs.length" in деградация[:500], \
        "в деградации без реестра clients[] короче orgs — route111state читал undefined"


# ── волна 15.12: жалобы владельца на чат и модалки ───────────────────────────────────────────────

def test_f28_бар_продолжить_работу_живой():
    """Жалоба 15.12: «ПРОДОЛЖИТЬ РАБОТУ · F-28 — клик ничего не делает». Причина найдена
    репродукцией (jsdom): внутри boot-бара inspect13 строил кнопку по lastCase13() (демо-
    дело), в живом режиме его нет — primary('sendPrep111:'+lastCase13().id,…) падал на
    undefined и клик умирал в исключении. Бар подменён живой нитью (thread:0), inspect13
    гвардится от демо-данных живого режима."""
    assert "superResumeBar13" in WIRE, "бар «Продолжить работу» не подменён живой нитью"
    assert "Демо-дело недоступно в живом режиме" in WIRE, "inspect13 не гвардится от демо-данных"


def test_вкладки_автоматизаций_живые():
    """Жалоба 15.12: «в Автоматизации вкладки не переключаются». Мокаповский tabs.auto
    имел 4 демо-вкладки — живой рендер понимал только первые три, четвёртая не имела
    ветки. Вкладки нормализуются к «Все / Расписания / Цепочки» перед отрисовкой."""
    assert '["Все", "Расписания", "Цепочки"]' in WIRE, "набор вкладок не нормализуется"
    assert "liveAutoTabs13()" in WIRE, "нормализация не вызывается"


def test_цепочки_без_object_object():
    """Жалоба 15.12: «анализ → [object Object] → [object Object]». Шаг живой цепочки —
    объект {agent_id|agent|name|title|join}, мокаповская сборка звала toString. Имя шага
    собирает pipeШаг13 (агент по имени → id → честный хвост), слияние помечено словом."""
    assert "pipeШаг13" in WIRE, "нет сборки имени шага цепочки"
    assert '"слияние"' in WIRE, "узел слияния не назван словом"
    assert "pipeШаг13(ш)" in WIRE, "шаги цепочек не проходят сборку имени"


def test_результат_прогона_вниз_и_pdf_открывается():
    """Жалоба 15.12: «клик на результат в прогоне никуда не ведёт» — нужна кнопка «В конец»
    в модалке прогона; «PDF не открывается сразу после скачивания» — скачанный файл
    открывается мостом Electron (window.ape.openFile)."""
    assert '"runDown13"' in WIRE, "в модалке прогона нет кнопки «В конец»"
    assert "modal.scrollTo" in WIRE, "«В конец» не скроллит модалку"
    assert "ape.openFile" in WIRE, "PDF не открывается после скачивания"


def test_обновление_интерфейса_переписывает_кэш():
    """Жалоба 15.12: «обновление пришло, но ничего не изменилось». Chromium держал
    StaticFiles эвристической свежестью и отдавал старый boot113/wire113 из HTTP-кэша.
    Перезагрузка сначала переписывает кэш (fetch cache:'reload' по всем файлам
    оболочки), только потом location.reload()."""
    assert "liveUiReload13" in WIRE, "нет процедуры перезагрузки оболочки"
    assert "cache: \"reload\"" in WIRE, "перезагрузка не переписывает HTTP-кэш"


def test_файл_в_чат_скрепка_вставка_дроп():
    """Жалоба 15.12: «файл нельзя взять через копировать-вставить»; «надо кинуть документ
    в чат и текстом дать команду, что с ним сделать». Вставка (Ctrl+V) и перетаскивание
    идут тем же путём, что скрепка: liveAttachFiles13 → attach-file → контекст нити."""
    assert "clipboardData.files" in WIRE, "вставка файла не ловится"
    assert "dataTransfer.files" in WIRE, "дроп файла не ловится"
    assert "dropEffect = \"copy\"" in WIRE, "дроп не показывает «копирование»"


def test_чипы_выбранных_навыков_у_рамки():
    """Жалоба 15.12: «не видно выбранный скилл». Выбранные навыки рисуются чипами над
    рамкой ввода (клик по чипу снимает навык), перерисовываются с render и закрытием
    модалок, уходят в состав нити (PATCH /threads/{id} skills)."""
    assert "patchSkillsChips13" in WIRE, "чипы навыков не рисуются"
    assert "chipSkill13" in WIRE, "чип не снимает навык кликом"
    assert ".skillChips13" in CSS, "стили чипов не в css"
    assert "skills: скиллы" in WIRE, "навыки не переносятся в новую нить"


def test_личный_кабинет_по_имени():
    """Жалоба 15.12: «при клике на имя открывается модалка настроек, а не личный кабинет».
    Чип имени в рейле открывает ЛК (уровень/отдел, роли, расходы, приватность, модель,
    вход в Кабинет, выход); гостю — экран входа."""
    assert "Личный кабинет" in WIRE, "ЛК не собран"
    assert 'key === "profile" && ME && ME.authed' in WIRE, "клик по имени не ведёт в ЛК"
    assert '"logout13"' in WIRE, "в ЛК нет выхода"


def test_описания_агентов_фолбэк_и_роль_по_русски():
    """Жалоба 15.12: «описания агентов не заполнено». Серверного поля description нет;
    сайдкар собирает «Навыки: …» из графа, без навыков карточка пустела. Фолбэк — системы
    («Работает с: Redmine, почта»), роль переводится на русский (methodology →
    «методология»), неизвестные роли остаются как есть."""
    assert "РОЛЬ_RU13" in WIRE, "нет словаря перевода ролей"
    assert "Работает с: " in WIRE, "нет фолбэка описания по системам"
    assert "(a.systems || []).length" in WIRE, "фолбэк не смотрит системы карточки"


def test_расходы_столбцы_и_перечень():
    """Жалоба 15.12: «Расходы — шире, вверху статистика по дням (1/7/30), столбец из
    агентных сценариев и чат-запросов, токены и ₽, внизу перечень прогонов с цветовой
    дифференциацией». Числа — серверный учёт (/api/modules/runs/usage); старый сайдкар
    ручку не знает — ось из liveRuns по ₽ с честной пометкой, не тихий ноль."""
    for кусок in ("bdays13:", "bmetric13:", "liveSpendDays13", "liveSpendMetric13",
                  "bars13", "barLeg13", "агентные сценарии", "запросы чата",
                  "Запрос в чате", "log13 gold13"):
        assert кусок in WIRE, "расходы: нет " + кусок
    assert "dialog.wide13" in CSS, "модалка расходов не расширяется"
    assert ".bars13 .b13" in CSS, "столбцы статистики не в css"
    assert "после обновления приложения" in WIRE, "нет честной пометки фолбэка"
    assert "wide13" in WIRE, "модалке не ставится класс расширения"


def test_инструменты_файлы_и_меню_ещё():
    """Жалоба 15.12: «Инструменты — очень плохая модалка, нельзя приложить файл и указать
    действия с ним». Карточка тула получает параметры-JSON, «Прикрепить файл», список
    файлов с удалением; файлы уезжают телом {файлы:{имя:base64}} — сайдкар ToolRunIn их
    уже принимал. «Ещё ⌄» композера больше НЕ перехватывается каталогом тулов: это меню
    «Возможности чата», каталог открывает только пункт «Инструменты отдела» (toolList)."""
    for кусок in ("liveToolFiles13", "toolFile13", "toolDel13", "Прикрепить файл",
                  "больше 25 МБ"):
        assert кусок in WIRE, "инструменты: нет " + кусок
    assert "{ файлы }" in WIRE, "файлы не уходят в запуск тула"
    перехват = WIRE[WIRE.index('key === "toolList"'):]
    assert 'key === "tools"' not in перехват[:120], "«Ещё ⌄» снова перехватывается каталогом тулов"
    assert "файлы: dict = {}" in CHAT, "сайдкар не принимает файлы тула"


def test_первый_клик_не_сам_открывает_модалку_обновления():
    """Жалоба 15.12: «съедание первого клика» + «версия с кнопкой автообновления не
    доехала». Самопроизвольных модалок версия-чек больше не открывает: расхождение кэш/
    сервер — тост (кликабельный) и постоянный чип в шапке. Кнопка автообновления —
    ape.updater в шапке (мост Electron)."""
    assert 'flash13("uiReload13"' in WIRE, "расхождение версий не тостит"
    assert "uiLive13" in WIRE, "нет постоянного чипа обновления в шапке"
    тело = WIRE.split("function liveUiCheck13")[1].split("\nfunction ")[0]
    assert "display8" not in тело, "чек версий снова открывает модалку сам"


def test_быстрый_старт_подсвечен():
    """Жалоба 15.12: «Быстрый старт ничего не делает (либо это действие не видно)».
    Клик по карточке быстрого старта выбирает агента и подсвечивает карточку (.on),
    тост подтверждает выбор."""
    assert 'el.classList.toggle("on", j === c.agent)' in WIRE, "карточка не подсвечивается"


# ── волна 15.12, вторая пачка ────────────────────────────────────────────────
def test_клик_чат_открывает_стартовую_страницу():
    """Жалоба 15.12: «КЛИК НА ЧАТ НЕ ОТКРЫВАЕТ СТАРТОВУЮ СТРАНИЦУ ЧАТА». Кнопка «Чат»
    в рейле при открытой нити перехватывается и делает liveAct("new") — стартовая
    страница; к переписке возвращаются «Недавние чаты» и бар «ПРОДОЛЖИТЬ РАБОТУ»."""
    assert 'key === "go:chat" && ME && ME.authed' in WIRE, "клик «Чат» не перехватывается"
    assert 'return liveAct("new")' in WIRE, "клик «Чат» не ведёт на стартовую страницу"


def test_шапка_не_мигает_при_прямых_вызовах_chrome():
    """Жалоба 15.12: «при каждом клике верхний реил изменяет вид — исчезает и появляется
    кнопка проверки обновления». Мокап зовёт chrome() напрямую мимо render-обёртки, и
    шапка пересобиралась без живых кнопок. Теперь chrome обёрнут так же, как render, а
    чип обновления интерфейса живёт в patchHeader13 по флагу liveUiDirty13."""
    assert "superChrome13" in WIRE, "chrome() не обёрнут"
    assert "const superChrome13 = chrome;" in WIRE
    хвост = WIRE.split("const superChrome13 = chrome;")[1].split("\nfunction ")[0]
    assert "patchHeader13()" in хвост, "обёртка chrome не патчит шапку"
    тело = WIRE.split("function patchHeader13")[1].split("\nfunction ")[0]
    assert "uiLive13" in тело, "чип обновления не держится в patchHeader13"
    assert "liveUiDirty13" in тело, "вставка чипа не по флагу"


def test_у_живого_текста_чата_нет_демо_ручек_прогона():
    """Жалоба 15.12: «даже просто в работе чата — открывается модалка проверки
    документов». Под живым ответом без прогона мокап рисовал кнопки «Как получено? /
    Сделать регулярным / Ещё ⌄», чей клик вёл в ДЕМО-карточку прогона. Живые
    сообщения-без-прогона помечаются plain13 и рисуют свои ручки: скопировать,
    сохранить в личное."""
    for кусок in ("plain13 = 1", "copyMsg13", "kbMsg13:" + '" + m.id'):
        assert кусок in WIRE, "plain13: нет " + кусок
    обёртка = WIRE.split("const superReady12 = ready12;")[1].split("\nasync function")[0]
    assert "Скопировать" in обёртка, "у живого текста нет ручки «Скопировать»"
    assert "Как получено?" not in обёртка, "мокаповская демо-кнопка снова рисуется"
    assert "liveSend" in WIRE and "m.plain13 = 1" in WIRE, "стрим-ответ не помечается plain13"


def test_документ_находки_строкой_а_не_объектом():
    """Жалоба 15.12: карточка находки показывала «Документ: [object Object]» — сервер
    присылает документ объектом {тип, Номер, Дата, Контрагент} (+ готовый doc_line).
    Клиент собирает строку: docLine13-хелпер с фолбэком по полям объекта."""
    assert "function docLine13(" in WIRE, "нет хелпера docLine13"
    хелпер = WIRE.split("function docLine13(")[1].split("\nfunction ")[0]
    for поле in ("тип", "Номер", "Дата", "Контрагент"):
        assert поле in хелпер, "docLine13 не собирает поле " + поле
    карточка = WIRE.split("function liveFindingCard13")[1].split("\nfunction ")[0]
    assert 'doc_line: c.doc_line || docLine13(c.doc)' in карточка, "документ не собирается строкой"
    assert '[object Object]' not in карточка


def test_карточка_находки_как_в_мокапе():
    """Жалоба 15.12: «Реестр находок — полное отличие от мокапа». Карточка находки
    получает мокаповские элементы живыми данными: цепочка «Как получено» со звеньями
    и ссылками в 1С, нормативная база, переход в 1С по doc_url и разметка состояний
    (та же серверная ручка /findings/mark, что и пакетная)."""
    карточка = WIRE.split("function liveFindingCard13")[1].split("\nfunction ")[0]
    for кусок in ("evidenceSections09", "norms", "safeSource09", "markOne13"):
        assert кусок in карточка, "карточка находки: нет " + кусок
    assert "evidenceText09" in карточка, "выгрузка не использует модель карточки"
    assert "liveMarkOne13" in WIRE, "нет одиночной разметки находки"


def test_модалка_прогона_как_в_мокапе():
    """Жалоба 15.12: «раздел Прогон — модалка прогонов отличается от мокапов». Живая
    карточка прогона получает мокаповские блоки живыми данными: «Вывод» из
    summary_lines (что сказал прогон — считал сервер), «Основания и исполнение» —
    модели из счёта, стоимость, замены, объём навыков/доставки."""
    карточка = WIRE.split("async function liveRunCard")[1].split("\nasync function ")[0]
    for кусок in ("summary_lines", "Вывод", "Основания и исполнение", "by_model"):
        assert кусок in карточка, "карточка прогона: нет " + кусок


def test_порожек_markOne13_читает_состояние_из_ключа():
    """markOne13:<индекс>:<состояние> — liveAct парсит третью часть ключа (k)."""
    assert "const [a, n, k] = key.split(\":\")" in WIRE, "liveAct не парсит k"
    assert 'if (a === "markOne13"' in WIRE, "нет ручки markOne13 в liveAct"


def test_разметка_пакетом_считает_решённые():
    """Пакетная разметка считает по списку «решено» сервера: до F09 тост говорил
    «Размечено: N» и тогда, когда реестр не нашёл ни одной записи."""
    пакет = WIRE.split("async function liveMarkGo13")[1].split("\nfunction ")[0]
    for кусок in ('Array.isArray(р["решено"])', "сделано < выбр.length"):
        assert кусок in пакет, "пакетная разметка: нет " + кусок


def test_бегущие_прогоны_и_клиент_находки():
    """Остатки диф-аудита v11 (слово владельца 15.12 «доделывай»):
    1) hero бегущего прогона — журнал хранит только завершённое, сводка /api/runs теперь
       несёт `running` (очередь/в работе/ждёт человека), фронт рисует секцию «Выполняется»
       над журналом с шагом, позицией и остановкой;
    2) fOrg — карточка находки несёт клиента/период из audit_scope прогона: реестр по всем
       клиентам сразу, «у кого не сошлось» читается из строки, а не из карточки прогона."""
    assert 'р["running"]' in WIRE, "сводка бегущих не читается из /runs/list"
    assert "function бегущая13" in WIRE, "нет строки бегущего задания"
    assert "Выполняется</b>" in WIRE, "нет заголовка секции бегущих"
    assert 'a === "runsLive13"' in WIRE, "клик по бегущей строке не обновляет журнал"
    assert 'a === "runCancel13"' in WIRE, "остановка задания не перехвачена"
    assert 'encodeURIComponent(jobId) + "/cancel"' in WIRE, "отмена не адресует job_id"
    assert 'c["клиент"] || c["организация"]' in WIRE, "в строке реестра находок нет клиента"
    evidence = (UI / 'core/evidence09.js').read_text(encoding='utf-8')
    assert 'c["организация"] || c["клиент"]' in evidence, "карточка находки не называет клиента"
