# AI Product Department — первая профессиональная вертикаль: концепция × репозиторий

Статус (2026-12-19): сверка концепции владельца и внешнего аудита (ChatGPT) с кодом ABOP и pmhucks. Решение владельца — §1; остальное — предложение, вопросы — §11. Связанные: досье [PRODUCT_DEPARTMENT.md](PRODUCT_DEPARTMENT.md), перенос МИРА [PRODUCT_FAMILY_ARCHITECTURE.md](PRODUCT_FAMILY_ARCHITECTURE.md) (MCP `mira-calc`, артефакты, 11 курсовых навыков).

## 1. Решение владельца (2026-12-19)

- ABOP AI Product Manager — **первый полноценный профессиональный сценарий платформы**, вокруг которого проверяются архитектурные гипотезы. Не агент с большим системным промптом, а **рабочее пространство продуктового отдела**: ассистенты по ролям, общие знания, профессиональные навыки, доступы к инструментам, накопление процедурной памяти.
- Это способ **ограничить scope**: вместо параллельной разработки десяти направлений — одна профессиональная вертикаль до зрелости, переиспользуя существующие компоненты.
- Владелец — **целевой пользователь**: ежедневная проверка на реальных задачах.
- Порядок прежний (слово 19.12): реализация поверх вставших прав доступа.

Терминология: «сценарий» — готовый агент отдела (вкладка канвы + демо-пакет); экономический сценарий так не называем.

## 2. Роли: концепция × ростер

Предложение: ростер семьи `product` = 6 профессиональных ролей владельца + супервайзер (вместо 7 этапных ролей §5 архитектуры). Этапные роли становятся цепочками навыков внутри Product Manager и Head of Product; сущности `pm_*` и переписывание 11 курсовых навыков (архитектура §4, §5.1) не меняются — супервайзер раскладывает задачи по артефактам, поэтому смена нареза ролей декомпозицию не ломает.

| Роль концепции | id в ростере | Навыки: есть → новые · взятые | Результат |
|---|---|---|---|
| Head of Product | `head-of-product` (вместо «Хранителя роадмапа») | plan-portfolio, plan-shift, roadmap-fact (+frontmatter) → wsjf · roadmap-update, stakeholder-update (KW) | `pm_roadmap`, отчёт о сдвиге, статус для заказчиков |
| Product Manager | `product-manager` (Оценщик + Экономист + Планировщик инфраструктуры) | researcher, market-research, grill-me, idea-scorer, idea-selector, unit-economics-checker, cost-estimator, mlsdd-writer, rag-architect, adr-writer → business-canvas, deep-research, market-sizing, initiative-score | `pm_opportunity`, `pm_assessment`, `pm_infra_plan`, `pm_economics`* |
| Product Analyst | `pm-analyst` | dashboard-builder, flow-metrics, status-report, weekly-update → okr, metrics, experiment, metrics-review | `pm_metric`, отчёты план/факт |
| UX Researcher | `product-discovery` | icp-interviewer, jtbd-formulator, researcher → summarize-interview, cjm | `pm_opportunity` (цитаты), гайд интервью |
| Product Designer | `product-designer` (новая роль) | process-map → cjm, wireframe, usability-review (в ABOP UX-навыков почти нет) | CJM, каркас, замечания к прототипу |
| Business Analyst | `pm-spec-writer` | bft-draft, user-stories, spec-reviewer, to-tickets, agent-design-writer, meeting-action-items → prd-writer, brd-nfr, acceptance-criteria | BFT/PRD (BookStack, репозиторий `product`), задачи под HITL |
| Супервайзер | `supervisor` (как у остальных семей) | spec-reviewer, one-three-one | подзадачи с критериями, вердикты, эскаляция |

\* в архитектуре §4 сущность зовётся `pm_scenario`; предложено переименовать в `pm_economics` (вариант «база / пессимизм / оптимизм» — поле), чтобы «сценарий» осталось за готовыми агентами.

## 3. Пятнадцать навыков PM × репозиторий (сверено 19.12)

| № | Навык концепции | Есть в `skills/` (70) | Инструмент, источник | Что делаем |
|---|---|---|---|---|
| 1 | Web Search | нет | поискового инструмента нет: `researcher` читает только Data Plane (`tools: data_query, data_get, data_schema`); среди 24 встроенных тулов поиска нет | инструмент `web_search` в MCP-шлюзе отдела (ключ — файл-секрет); правила цитирования — в `researcher` |
| 2 | Research | researcher | — | переписать (архитектура §5.1) |
| 3 | Deep Research | researcher, market-research | pmhucks `report-engine.js` (`buildDeepResearchReport`), методика `public/help/deep-discovery.md` | новый `deep-research`: план → источники → перекрёстная проверка → отчёт |
| 4 | Market Intelligence | market-research | pmhucks `market-intelligence.js`: fetchTrends, fetchKeywordInsight, fetchWorldBank, fetchNews | инструмент `market_intel`; TAM/SAM/SOM — навык `market-sizing` (PoP) |
| 5 | Competitive Intelligence | market-research | fetchStartups, fetchCompetitorKeywords, fetchGitHub | новый `competitive-analysis` |
| 6 | Business Canvas | нет | — | новый: навык + JSON Schema + шаблон |
| 7 | Customer Discovery | icp-interviewer, jtbd-formulator | — | переписать (разбор настоящих интервью) + `summarize-interview` (pm-skills) |
| 8 | Product Analytics | dashboard-builder | Data Plane (postgres, http), встроенные `sandbox_python`, `sandbox_exec` | расширить: SQL через `data_query`, эксперименты — `experiment` (PoP) |
| 9 | Unit Economics | unit-economics-checker, cost-estimator, dcf-valuation | MCP `mira-calc` (`calculations.js`) | переписать; `cost-estimator` — по `ref_api_price` |
| 10 | Hypothesis Management | idea-scorer, idea-selector, devils-advocate | pmhucks `initiative-engine.js` (Stage-Gate, Stop/Pause/Resume) | переписать; MCP `initiative` под HITL — вторая очередь |
| 11 | Requirements Engineering | bft-draft, user-stories, spec-reviewer; `acceptance-check` — приёмка пунктов проекта, не критерии историй | — | новые `prd-writer`, `brd-nfr`, `acceptance-criteria` |
| 12 | Backlog Management | to-tickets, user-stories, meeting-action-items (`redmine_create_issue`) | трекер стенда — Redmine; адаптера Jira нет | вопрос владельцу: Jira или Redmine (§11) |
| 13 | Roadmap & Strategy | roadmap-fact, plan-portfolio, plan-shift | pmhucks `gantt.js`, `plan-dates.js` | + `roadmap-update` (KW); frontmatter трём навыкам без него |
| 14 | Meeting Intelligence | meeting-action-items; адаптер `transcript` | транскрибации (STT) нет | вопрос владельцу: инструмент STT (§11) |
| 15 | Product Reporting | report-editor, status-report, weekly-update | `report_compose.py`, `report_form.py`, `schema_store.py`; pmhucks `buildPitchDeck`, `renderToPDF` | перенос шаблонов в `report_store` |

Итог: 9 функций с прямыми кандидатами, 3 расширить (Web Search, Deep Research, Product Analytics), 3 новых (Business Canvas, Competitive Intelligence, PRD Writer). Это соответствие функций, не готовность: навыки курсовые и переписываются по архитектуре §8.

## 4. Role Pack: из чего собирается

| Часть пакета (концепция) | Где в ABOP сегодня | Чего не хватает |
|---|---|---|
| Навыки | ростер `AGENT_FAMILIES` (`cli/ape.py:1158`): член = название + список навыков | — |
| Инструменты | реестр `тул` отдела (`department_tools.py`, эфемерные docker-тулы); реестр MCP по области (`mcp_registry.py`) | запись `mira-calc` для `product` |
| Шаблоны | `template.json` навыка, `schema_store.py`, `report_store.py`, `report_form.py` | продуктовые шаблоны (canvas, PRD, deep research) |
| Доступные модели | `llm_policy.py`: глобал ∩ роль ∩ отдел ∩ ключ; пулы `model_pools.py` | роли технические (analyst/manager/support/admin), измерения «профессиональная роль × сценарий» нет (§5) |
| Политики исполнения | `deployment_contract` (автономия, HITL-точки, SLO, границы), `skill_safety` (mode/egress/cite) | — |
| Стартовые цепочки | тело агента `agent_body.json`; пакет вертикали несёт несколько агентов — `содержит.сценарии`, каждый под свой контракт (20.12, `verticals/product` 1.2.0: Оценщик + Исследователь + Экономист; до этого — ровно один, как `verticals/finance`) | формат «набор агентов и цепочек на отдел» |
| Критерии качества | `template.json` required, eval-сценарии как данные (`tests/fixtures/agent_eval_scenarios.json`), NCR качества (`quality_audit.py`) | профессиональные критерии — примеры «хорошо / плохо» на 3–5 задачах |

Предложение: пакет вертикали получает раздел `роли/` — по файлу на роль (навыки, тулы, MCP, шаблоны, модели, цепочки, критерии); ростер семьи читается из пакета, а не из кода. Правка загрузчика вертикалей — после прав.

## 5. RBAC моделей

Есть (`server/llm_policy.py:1-30`): allowlist у ключа, роли и отдела; каскад сужается пересечением глобал ∩ роль ∩ отдел ∩ ключ; «нет политики или нет пула» — 403 с причиной; `failClosed` по умолчанию выключен, все слои пустые = разрешено всё. Пулы — `model_pools.py`, виртуальные ключи с бюджетом, списанием, отзывом и `allowed_models` — `llm_keys.py`. Файл на правке у соседней сессии (R-04 → резолвер, гейт G3 плана прав).

Матрица концепции «профессиональная роль × сценарий → класс модели → пул» сегодня не выражается: роли технические, измерения «сценарий / навык» нет. Предложение (после прав): класс модели — во frontmatter навыка (`model_class`: standard / research / tables / code / reasoning), шлюз берёт из пула класса ∩ политика отдела; профессиональная роль агента — строка «отдел @ роль» в резолвере (вид `models`). Статистика «навык × модель → качество» — новая телеметрия (§6), сегодня есть только стоимость прогона.

## 6. Память отдела: что есть и что новое

| Тип памяти (концепция) | Что уже есть в ABOP | Чего нет |
|---|---|---|
| Личная, 500 МБ, 7–365 дней | `personal_kb.py` — своя коллекция sLAVA по sub + реестр документов в Postgres; `agent_memory` по агенту/процессу (`userdata_store.py`); история чата по sub и арендатору (`chat_store.py`) | квота, классы TTL, долговременная память решений, извлечение по релевантности с бюджетом токенов |
| Оперативная отдела, 30–90 дней | доска (`blackboard.py`): слои working / validated / cross / user, переиспользование по точному ключу; сущности Data Plane с TTL; `артефакт` (TTL 7 дней) | квота 2 ГБ, TTL по классам |
| Проектный контекст, 90–180 дней | сущности `pm_*` (архитектура §4) | пересмотреть «нулевой TTL»: закрытая инициатива — 180 дней |
| Утверждённые решения — без удаления | слой `validated`/`cross` доски (продвижение — вердикт супервайзера или человек manager+, ADR-082); журнал решений `plan_choices`; аудит | отдельная политика хранения |
| Процедурная память | сохранённые сценарии (`user_scenarios`), версии агентов, eval-сценарии как данные | телеметрия «какие цепочки запускают, что принимают и исправляют» |

Принципы: база знаний (корпуса sLAVA/Qdrant, `knowledge_store.py`) — документы, память — рабочие записи с владельцем и TTL; «обогащение памяти отдела не автоматически» — это уже слои доски: исполнители пишут в `working`, утверждённое человеком поднимается в `validated`; новое — записи памяти с классами TTL и квотами (логический размер, индексы и копии отдельно), сборщик контекста с бюджетом токенов и причинами (ACL — из эффекта резолвера, после прав), телеметрия процедурной памяти.

## 7. Пять готовых цепочек (онбординг)

| Цепочка | Навыки | Результат | Роль |
|---|---|---|---|
| Исследование новой идеи | researcher → market-research → business-canvas → report-editor | отчёт (`report_compose`) | Product Manager |
| Еженедельный продуктовый отчёт | dashboard-builder → flow-metrics → weekly-update | отчёт + панель | Product Analyst |
| Подготовка фичи к разработке | jtbd-formulator → prd-writer → acceptance-criteria → to-tickets | PRD (BookStack) + задачи в трекере под HITL | Business Analyst |
| Анализ конкурентов | researcher → competitive-analysis → report-editor | отчёт | Product Manager, UX Researcher |
| Обработка продуктовой встречи | meeting-action-items → redmine_create_issue (HITL) | протокол, задачи, запись в память | Business Analyst |

Каждая цепочка — тело агента роли (версия в `agent_body.json`); пользователь копирует и правит; расписание — триггер-узел (`server/triggers.py`). «Сохранить как сценарий» и библиотека с числом запусков не сделаны (`docs/RAZBOR_SCADA.md` §2.2). Потоки А/Б/В архитектуры (заявка → решение → после решения) остаются для AI-инициатив.

## 8. Переиспользование pmhucks — сверено (HEAD e623ad0, 2026-10-29)

| Компонент | Файл в `src/lib` | Что берём | Как |
|---|---|---|---|
| Расчёты | `calculations.js`, `scoring.js`, `prioritization.js`, `cost-benchmarks.js`, `hf-catalog.js` | P&L, NPV/IRR, CAC/LTV, readiness, ICE/RICE, бенчмарки | MCP `mira-calc` (архитектура §3) |
| Рыночные источники | `market-intelligence.js` (1284 строки): fetchGoogleSearch, fetchTrends, fetchKeywordInsight, fetchCompetitorKeywords, fetchNews, fetchStartups, fetchFinancialData, fetchGitHub, fetchOpenAlex, fetchSemanticScholar, fetchPackages, fetchHackerNews, fetchWorldBank, fetchStackExchange, fetchReddit, fetchProductHunt, fetchPatents | инструменты `web_search`, `market_intel` | MCP-сервер отдела; кэш 7 дней; платные источники — ключ RapidAPI файлом-секретом на server-1 (в pmhucks ключ в секретах функции `market-proxy` и реле на Vercel — RapidAPI отвечает 451 на адрес Supabase); подписки не проверены |
| RAG | `lib_rag.js` (582): embedYandex, embedVoyage, detectLanguage, ragRetrieve, ragAugmentPrompt, rerankChunks | только приёмы rerank и определение языка | в ABOP уже есть sLAVA/Qdrant и cite-навыки — не переносим |
| Инициативы | `initiative-engine.js` (521): STATUS, engine, handleInitiativeAction | Stage-Gate, Stop/Pause/Resume | сущности `pm_intake`, `pm_assessment`; MCP `initiative` под HITL — вторая очередь |
| Отчёты | `report-engine.js` (719): buildPitchDeck, buildDeepResearchReport, renderToPDF | шаблоны pitch deck и deep research | в `report_store` |
| Методики | `public/help/` (14 файлов): discovery, deep-discovery, initiative, unit-economics, infrastructure, valuation, portfolio-strategy, foresight, decision-hub, kpi-dashboard, reports, readiness | корпус профессиональных знаний | тексты — в `skills/*/references/` с указанием источника |
| Планирование | `gantt.js`, `plan-dates.js`, `dashboard-data.js` | расчёт дат и зависимостей роадмапа | в навыки роадмапа |

Не берём: интерфейсы (`src/pages`), авторизацию, `lib_rbac.js`, `lib_routerai.js`, `token-budget.js` (дублируют права и шлюз ABOP), Supabase-контур, Foresight / Delphi / найм / патенты (платные ключи и таблицы).

## 9. Поправки к внешнему аудиту

- Верно (на 19.12): 70 навыков, `skills/README.md:9` тогда говорил «21 скилл»; 21.12 добавлены 18 навыков из §3 (стало 88), README/AUTHORING поправлены, frontmatter `plan-portfolio`/`plan-shift` дописан; файлы `lexicon.py`, `report_compose.py`, `report_form.py`, `routes/templates.py`, `model_pools.py`, `llm_keys.py`, `chat_store.py`, `test_chain_handoff.py` есть; вертикали есть; grill-me — предшественник викторины; `lexicon.py` подбирает агента, а не ищет по памяти.
- Неточно или пропущено: поиска как инструмента нет — «Research: есть» это инструкция без поискового API; `acceptance-check` — приёмка проекта; трекер ABOP — Redmine, не Jira; транскрибации нет, есть адаптер `transcript` для готовых расшифровок; пакет вертикали несёт одного агента, ростер — в коде; в модельной политике роли технические; память — аудит не увидел готовых примитивов (доска со слоями, `personal_kb`, `agent_memory`, TTL Data Plane).
- Названия «PIE», «Lexical Engine», «Output Contracts», «Template Registry», «Skills Engine» — из внешнего аудита; в коде и документах ABOP их нет (одно упоминание в `DEMO_2026-10-06.md`). Соответствие: навыки — `skills/`; исполнение — `run_exec.py`, `run_queue.py`; шлюз LLM — `llm_policy.py`, `model_pools.py`, `llm_keys.py`; шаблоны — `report_store.py`, `report_form.py`, `report_compose.py`, `schema_store.py`, `skill_templates.py`; планировщик — `triggers.py`; MCP-шлюз — `mcp_server.py`, `mcp_registry.py`, `mcp_client.py`; конверт и HITL — `contract_store.py`, `delivery.py`.
- Оценки 23–43 чел.-дн. — внешние; своя — после слова по §11.

## 10. Порядок с учётом прав

Не трогает код ABOP (по слову «шли»): MCP `mira-calc` + `web_search` / `market_intel` (`fabric-gateway/`), тексты навыков (переписывание 11 курсовых + новые: business-canvas, prd-writer, deep-research, competitive-analysis, cjm + взятые), методики `public/help` в references, шаблоны отчётов, файлы пакета `verticals/product/`.

Поверх прав (после соседней сессии): сид семьи и ростер, раздел `роли/` в пакете вертикали, запись MCP в реестре, память (записи с TTL и квотами, сборщик контекста), `model_class` навыка и политика по профессиональной роли, телеметрия процедурной памяти, роль `product`, выкат, воркспейс «Product».

## 11. Вопросы владельцу (умолчание в скобках)

1. Ростер: 6 профессиональных ролей + супервайзер вместо 7 этапных (да).
2. Трекер: Jira или Redmine (Redmine — есть на стенде).
3. Поиск: платный RapidAPI-пакет pmhucks (какие подписки живы) или свой ключ поискового API — без этого Web Search и Deep Research не работают (свой ключ, провайдер — по доступности).
4. Транскрибация встреч: какой STT-инструмент (без него — заметки и готовые расшифровки).
5. Квоты памяти 500 МБ / 2 ГБ по логическому размеру (принять).
