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
                  "pendProject13"):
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
    assert "context: liveCtx13()" in WIRE, "контекст не уходит в стрим ответа"
    assert 'context: str = ""' in CHAT, "сайдкар не принимает контекст поручения"
    assert "_build_prompt(thread_id, body.prompt, body.context)" in CHAT, "контекст не попадает в промпт"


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
    каталога — тогл 'fav' по agent_id; оба списка в localStorage, карточки лендинга —
    те же quick-узлы мокапа, клик → scenario111:j → живой choose."""
    assert "liveARemember13(agent_id)" in WIRE, "запуск агента не пишется в недавние"
    assert 'ls13("abop113.arecent"' in WIRE and 'lsSave13("abop113.arecent"' in WIRE, "недавние не персистятся"
    assert 'ls13("abop113.astars"' in WIRE and 'lsSave13("abop113.astars"' in WIRE, "звёзды агентов не персистятся"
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
    assert "patchContextRow13(); patchDept13()" in WIRE, "патч строки не вызывается на рендере"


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
