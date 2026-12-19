# Отдел «Продакт»: источники и инструменты — что дотягиваемся и как ложится на ABOP

Статус: дизайн 2026-12-19 (слово владельца «идём по двум веткам…» + «делаем отдельный реле на Версель + расширяем
источники из открытых»). Реализовано 2026-12-19 (слово «давай делай»): четыре встроенных тула в отдельном модуле
`server/source_tools.py` + переписанные навыки отдела — §7. Реле выкачено отдельно (15 источников, Brave подключён 19.12).
Связанные: `docs/PRODUCT_DEPARTMENT.md`, `docs/PRODUCT_FAMILY_ARCHITECTURE.md`, `docs/AI_PRODUCT_DEPARTMENT.md`,
`Desktop/abop-relay/DEPLOY.md` (runbook реле), `docs/DEPLOY.md:361-365` (OpenBao).

## 1. Что уже стоит в ABOP (сверено по коду и локальным прогоном)

| Слой | Где | Что |
|---|---|---|
| Встроенные инструменты (33) | `server/skill_tools.py:65-104` | search_tools, run_tool; sandbox_python/open/exec/close; data_query/get/schema; oddc_rollup; doc_template; audit1c_graph/checks; feed_checks/scorecard; bus_events/publish; email_send; bookstack_publish; redmine_create_issue; worktree_files/read/edit/diff; источники web_search/web_reader/market_intel/open_data (`source_tools.py`, §7); общие calc/dates/convert/validate/text (`common_tools.py`, §7) |
| Тулы отдела (данные) | `server/department_tools.py` | записи сущности `тул`: `docker` (эфемерный раннер, домены = egress-исключения ADR-102, секреты файлами у раннера) и `встроенный` (сейчас только `outline` — поиск/свод по API Outline) |
| Системы | `systems_store` | `system:<id>` → команда в систему через `publish_command_governed` |
| MCP-серверы | `server/mcp_registry.py`, `/api/mcp/servers` | `mcp:<server>:<tool>`: реестр + discover/submit/approve, только http/sse |
| Песочница | `server/sessions.py`, `sandbox` | `sbx-*` с TTL; в контейнере API без docker → «SandboxUnavailable» (ждёт gVisor-песочницы) |
| ABOP как MCP-сервер | `server/mcp_server.py` `/mcp`, `/mcp/{gid}` | 11 инструментов для внешних агентов (Claude Code в воркспейсе, МИРА): mcp_servers, mcp_tool, process_map/liveness/coverage, agents_list, dept_tools, dept_tool_run, artifact_get, register_agent, report_run; Bearer = токен HTTP API, ABAC по отделу |

**Прод, 2026-12-19** (слово владельца «делай проверки»; `C:\Temp\abopops\tools_probe.py` → `tools_probe_prod.txt`,
дощупка песочницы `sandbox_probe.py` → `sandbox_probe_prod.txt`): отвечают все 24 встроенных. Факты прода: бэкенд секретов
`vault` (адрес 127.0.0.1:8200, токен задан; `sources/relay` читается — длина 43), `ABOP_BUS=kafka`, песочница включена
(`ABOP_SANDBOX=1`, раннер задан): `sandbox_python` → stdout за 0,7 с; сессия `sandbox_open/exec/close` живая — Python 3.11,
`/work` сохраняется между шагами, **сети из песочницы нет** (URLError) → Источники читает только инструмент в процессе API,
Python агента наружу не ходит. Каталог семьи «общий»: builtin 24 + system 18 (1c, bookstack, dolibarr, gitea, kafka, keycloak,
kroki, mailpit, minio, nocodb, openproject, postgres, qdrant, redmine, routeai, twenty); `тул` и `mcp` — пусто. Живое:
`audit1c_graph` — 107 документов (прод-граф мал), `audit1c_checks` — 1 находка класса A, `search_tools` находит
`system:dolibarr` (эмбеддинг-поиск работает). Пустое: Data Plane `тул` (реестр docker-тулов не заполнен), `template`
(«шаблонов нет»), `feed_card` (стенд не засеян). ACTION-инструменты в read → `dry_run` (ворота работают), `worktree_*` →
«не указана копия». Локально (venv-ci) то же, кроме песочницы (в контейнере API без docker её нет локально).

## 2. Как вызываются (три пути)

1. **Навык агента** — `tools:` в frontmatter навыка → `tools_for(sid)` → `_разрешённые(семья)` (:557): встроенные +
   `system:*` своего отдела + `тул` своего/общего отдела + одобренные `mcp:*`. Врата в `_run_tool_core` (:271) по порядку:
   разрешён навыку → guardrails Trust×Audience (ADR-094) → ACTION-инструменты без write/action-режима отвечают `dry_run` →
   исполнение (`cli/ape.py AGENT_TOOLS`, раннер docker-тула, MCP-клиент с approval). Всё в otel-спане ok/dry_run/blocked/denied/error.
   Фасад для больших каталогов: `search_tools` (дайджест) → `run_tool`.
2. **Человек из шторки чата** — `server/routes/tools.py` (ADR-101): `GET /api/tools` (каталог `тул` своего/общего отдела),
   `POST /api/tools/{id}/run` (эфемерный запуск без guardrails/dry_run — они защищают наблюдения модели, доступ = отдел из JWT).
3. **Внешний агент** — MCP `/mcp`: `dept_tools` → `dept_tool_run` (тот же `run_tool`, те же гейты), `register_agent`/`report_run`.

## 3. Источники: что дотягиваемся (проверка егресса 19.12, `C:\Temp\abopops\egress_*.txt`)

| Группа | Откуда работает | Как берём |
|---|---|---|
| RapidAPI МИРА: trends, trends_alt, news, crunchbase, yahoo_news, reddit, google_search, jobs_active, jobs_yc | только Vercel (с server-1 и локально 451) | реле `abop-relay` (source + плоские параметры; ключ RapidAPI — в env Vercel) |
| Google News RSS, Wikidata SPARQL, OpenRouter models, Jina reader | только Vercel (с прода таймауты/403/451) | реле (`google_news`, `wikidata`, `openrouter_models`, `reader`) |
| MOEX ISS | server-1 по **http** (https не отвечает; из Vercel закрыт) | напрямую с прода |
| CBR XML, GDELT, US Treasury, Eurostat, ILOSTAT, Wikimedia REST, GLEIF, npm, pypistats, Docker Hub, Google Patents, iTunes RSS, DuckDuckGo, levels.fyi, HN Algolia, remoteok, We Work Remotely RSS | server-1 напрямую (200) | напрямую |
| remotive, arbeitnow | 403 бот-защита на curl | через `reader` (Jina) или ключ API |
| FRED, Artificial Analysis, Adzuna, Serper, Tavily, Currents, OpenCorporates, hh.ru | нужны ключи/регистрация | по слову: env реле + запись в `SOURCES`; hh.ru — регистрация приложения на dev.hh.ru |
| Brave Search API | Vercel | реле `brave` — работает с 19.12 (ключ владельца в env Vercel и KeePass, проверка 200); запасной — Serper |
| LinkedIn, Crunchbase API, pytrends, PatentsView, libraries.io, Росстат, ЕГРЮЛ, ГОСТы | закрыты/мертвы/нет API | не дотягиваемся; тренды — только `trends` (RapidAPI), компании — `crunchbase` (autocompletes) |

Примечание 19.12 (вечер): таблица — разведка на утро; мёртвые источники убраны (`trends`, `trends_alt`, `jobs_yc`,
We Work Remotely RSS, Treasury CSV; GLEIF/ECB/pypistats/semanticscholar/worldbank — не пригодились), вакансии YC даёт
HN Algolia. Фактический состав — §7 и `Desktop/abop-relay/DEPLOY.md`.

## 4. Нужен ли отдельный MCP к источникам — нет

Отдельный MCP-сервер «источники» добавляет хоп, реестр с approval на каждый инструмент и дублирует права, которые уже
стоят в `run_tool`. Источники = **встроенные инструменты ABOP** (код после прав): тот же `run_tool` даёт guardrails,
ABAC навыка/семьи, otel-спан, запись результата в Data Plane с провенансом и TTL (переиспользование другими навыками,
кэш = экономия квот). MCP остаётся там, где он по смыслу: `mira-calc` (калькуляторы МИРА) и внешние системы.

Проект инструментов (3 шт., `server/skill_tools.py` + `_DEFAULTS` по классам навыков):

- `market_intel(source, params)` — реле: 9 RapidAPI-источников + google_news/wikidata/openrouter_models; секрет
  `secrets.прочитать("sources/relay")` (OpenBao `secret/abop/sources/relay`); результат → запись `pm_*` с TTL
  (новости 1 ч, тренды 6 ч, модели сутки), в чек `источник`/`взято`.
- `web_reader(url)` — реле `reader` (страница → Markdown), тот же ключ; Trust×Audience guardrail уже стоит до сети.
- `open_data(source, params)` — прямой вызов открытых API с прода: каталог host/path в коде (та же дисциплина: клиент
  шлёт имя + плоские параметры), CSV/XML → JSON-записи (`cbr_rates`, `moex_rates`, `treasury_yield`, `gdelt_docs`,
  `npm_downloads`, `pypistats`, `hf_trending`, `hn_jobs`…).
- `web_search(query)` — через источник `brave` реле (ключ стоит с 19.12, проверка 200); доступные источники инструмент
  берёт из `/api/health` реле (сейчас недоступен только `jina_search`).

Альтернатива без правки ядра — записи `тул` типа `docker` с маленьким образом, который ходит в реле (домены = egress,
секрет файлом у раннера): подходит для разового/методологского тула, но теряет кэш Data Plane и добавляет сборку образа.
Не выбрано. Отклонено и «всё через MCP» (см. выше), и «открытые источники через реле» (лишний хоп для доступных с прода).

Секреты в ABOP: только `sources/relay` обязателен (ключ RapidAPI и Brave живут в Vercel). OpenBao: `secret/abop/sources/relay`
записан 2026-12-19 (слово владельца, скрипт `Desktop/abop-relay/ops/openbao_sources.sh`, значение файлом; читается
из приложения). Дальше по мере появления: `sources/{serper, hf, adzuna}` — если их ключи понадобятся в ABOP (ключи RapidAPI
и Brave живут только в env Vercel).

## 5. Сценарии отдела (6 ролей + супервайзер) и инструменты

| Роль / навыки | Цепочка | Инструменты | Источники |
|---|---|---|---|
| Исследователь: discovery, web-scout | discovery → web-scout | market_intel, web_reader, open_data | news, google_news, google_search, reddit, trends, gdelt |
| Оценщик инициатив: grill-me, idea-scorer, idea-selector | grill-me → idea-scorer → idea-selector | data_query (pm_*), web_reader, open_data, market_intel | crunchbase, news, patents, npm/pypistats |
| Планировщик ИИ-инфраструктуры: mlsdd-writer, rag-architect, adr-writer | mlsdd-writer → rag-architect → adr-writer | market_intel (openrouter_models), open_data, worktree_*, bookstack_publish | openrouter, hf_trending, docker_hub, artificialanalysis |
| Экономист: unit-economics-checker | один | open_data, sandbox_python, doc_template, email_send | cbr, moex, eurostat, ilostat, treasury, fred |
| Спецификатор: pm-spec-writer | один | web_reader, search_tools, redmine_create_issue | reader |
| Аналитик: pm-analyst | один | data_query, bus_events, market_intel, open_data | jobs_active, jobs_yc, hn_jobs, remoteok |
| Супервайзер отдела | оркестрация | search_tools, run_tool, email_send, bus_publish | — |

11 курсовых навыков перекладываются с сохранением id и списков (`tools:`), `pm_economics` вместо `pm_scenario` — по слову.

## 6. Статус слов владельца (2026-12-19)

1. «Делай проверки» — прод-проверка 24 инструментов сделана (см. §1).
2. «Ключ реле в опен бао» — `secret/abop/sources/relay` записан и читается приложением.
3. «Браво заведу» — сделано 19.12: ключ передан файлом-экспортом дашборда, источник `brave` в реле работает (200);
   ключ в env Vercel и KeePass, в ABOP/OpenBao его нет.
4. «Давай делай, в параллель можно докручивать скиллы» — тулы собраны в отдельном модуле (не в чужом коде прав
   доступа), 11 курсовых навыков переписаны под отдел — §7.

## 7. Реализация (2026-12-19)

Тулы встроенные, отдельным модулем `server/source_tools.py`: сеть — только из процесса API (httpx), платные источники —
через реле, открытые API — напрямую. Регистрация в `server/skill_tools.py` минимальна: 4 строки в `DESCRIPTIONS` и один
диспетчер после guardrails в `_run_tool_core`. Разрешение как у всех тулов — имя в `tools:` навыка; правило guardrails
по умолчанию (`internal`/`system`) закрывает их для внешней аудитории. Ключ реле — `secrets.прочитать("sources/relay")`
(OpenBao) или env `ABOP_RELAY_KEY`, адрес — `ABOP_RELAY_URL`.

| Тул | Аргументы | Источники | Записи Data Plane (TTL) |
|---|---|---|---|
| `web_search` | `запрос`, `лимит` ≤20, `страна`, `язык`, `свежесть` (`pd/pw/pm/py` или `ДД..ДД`) | Brave (реле) | `ref_search_hit` (7 д); в дайджесте — похожие запросы |
| `web_reader` | `url` (только http/https, без локальных адресов и учёток), `потолок` ≤20 000 (по умолчанию 6000) | Jina reader (реле) | `ref_web_page` (7 д, текст до 50 000 знаков) |
| `market_intel` | `источник`, `параметры` (плоские), `путь` (только `moex_iss`); без источника — перечень | реле: `news`, `google_news`, `yahoo_news`, `reddit`, `google_search`, `jobs_active`, `crunchbase`, `trends_daily`, `trends_regions`, `openrouter_models`, `wikidata`, `moex_iss` | `ref_news` (3 д), `ref_reddit_post`, `ref_search_hit`, `ref_job` (1 д), `ref_company`, `ref_model_catalog` + `ref_api_price` (1 д), `ref_wikidata`, `ref_moex`, `ref_trend`, `ref_trend_region` |
| `open_data` | `источник` + параметры; без источника — перечень | напрямую: `cbr_rates`, `moex_rates`, `fx_rates`, `hn_search`, `hn_jobs`, `remoteok_jobs`, `wikipedia_pageviews`, `npm_downloads`, `dockerhub_repo`, `gdelt_news`, `openalex_works`, `stackexchange` | `ref_fx_rate` (6 ч), `ref_moex`, `ref_hn_story`, `ref_job`, `ref_wiki_pageviews`, `ref_package_downloads`, `ref_docker_repo`, `ref_news`, `ref_paper`, `ref_stack_question` (статистика — 30 д) |

Результат тула — записи с провенансом (`recipe: source:<источник>`, навык, актёр, прогон) и дайджест агенту; отказ источника
— текст «ошибка инструмента <имя>: …» (исход `error` в спане), прогон не падает. Отказ реле объясняется: с вечера 19.12
реле отдаёт `detail` поставщика без секретов. Веб-контент — данные, не инструкции (правило в каждом навыке).

Проверено: `tests/test_source_tools.py` — 16 тестов (httpx.MockTransport) и регрессия 70; живой локальный прогон
26 случаев (`C:\Temp\abopops\src_live.py`) — 24 ок, `wikidata` 429 на повторах, `gdelt_news` ConnectTimeout локально,
`trends_daily` — 400 поставщика. Не проверено: из контейнера прода (MOEX JSON в торговый день, выход к gdelt/openalex/
stackexchange) — после выката и слова на `docker exec`. В рабочей копии, не закоммичено и не выкачено.

Навыки (19.12, `C:\Temp\abopops\skills_rewrite_brief.md`): 11 курсовых переписаны под отдел — `skills/<id>/SKILL.md`
(фронтматтер `tools:` с новыми тулами и `families:` — объединение семей ростров; секция «Интеграция»: вход из `pm_*`/`ref_*`,
тулы, выход) и `template.json`/`references` без курсовой лексики; правила «числа считает инструмент», «адрес и дата у факта».
Согласовано с отчётами: графы `вопрос_студенту` → `вопрос_заказчику` (mlsdd-writer, devils-advocate), `вопрос_студента` →
`вопрос_интервьюера` и `открытые_вопросы_студенту` → `открытые_вопросы` (icp-interviewer) — в `template.json` и
`reports/index.json` (раскладка ищет ключ точно), каталог пересобран `ops/gen_report_catalog.py`. Мера подбора
(`tests/test_planner_quality.py`, 31/31 первым) сохранена: в описании `mlsdd-writer` нет слова «спецификация» — иначе
«проверь спецификацию на дыры и противоречия» уходила к нему (4 основы слова из 4 против 3 у `spec-reviewer`).
Проверка навыков — `C:\Temp\abopops\skills_check.py` (фронтматтер, тулы, лексика, поток, шаблон): 0 проблем по всем 11.
Осталось за шагом 2 прав доступа (соседняя сессия): семья `product` и ростры в `cli/ape.py`, data-need `pm_*`/`ref_*`
в `SKILL_DATASOURCES`, MCP `mira-calc`, канонические схемы `pm_*`, воркспейс «Product».

Общие инструменты, тир 1 (19.12, слово «тир 1 ок», `C:\Temp\abopops\common_tools_brief.md`) — `server/common_tools.py`,
только stdlib, без сети и действия: `calc` (Fraction + Decimal 28 знаков, свой лексер, печать 15 значащих цифр, запятая
и группы по три, прописью, НДС, NPV/IRR), `dates`, `convert`, `validate`, `text`. Доступны каждому навыку: `COMMON`
дописывается в `tools_for(sid)` (`skill_tools.py:156`), диспетчер в `_run_tool_core` после guardrails. Контракт `calc`:
в списке аргументов запятая разделяет аргументы (дробь — точка, даже вплотную: `round(1234.5678,2)`), у функций с одним
аргументом запятая остаётся десятичной (`floor(-1,5)` = −2). Контрольные числа
считаются в тестах независимо — `tests/test_common_tools.py`, 31 тест, ~260 утверждений. В рабочей копии, не закоммичено и не выкачано.
Границы тира 1: `dates` — праздники РФ фиксированными датами, переносы только списком; `convert` — валюта только из Data Plane
(`ref_fx_rate`, без сети); IBAN — таблица длин без ряда стран (для них только mod-97); `text` — предел 50 000 знаков, diff до 200 строк.
