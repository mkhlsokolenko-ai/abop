# Отдел продуктового менеджмента — первый реальный сценарий (воркспейс «Product»)

Дата: 2026-12-19. Статус: инвентарь поднят, план на слове владельца. До кода.

## 1. Договорённости

- 2026-12-18, слово владельца (блокер 17.1 плана прав — «Gate агентов»; строка в [DEPLOY.md](DEPLOY.md),
  журнал решений): порядок такой — **аудит всех агентов** и дополнение их контрактов, первый фокус —
  фин- и аудит-агенты; затем **собрать отдел продуктового менеджмента целиком** (тулы, инструменты,
  доступы) и доработать его контракты и описания; **отдельный воркспейс «Product»** для продуктового
  менеджера; и только после этого теневой режим 7 дней → включение gate.
- 2026-12-19: каждая возможность воркспейса видна **иконкой на панели Coder** и строкой в меню задач
  code-server — иначе работа «не сделана».
- 2026-12-19, слово владельца: **AI Product Department — первый полноценный профессиональный
  сценарий платформы** (рабочее пространство отдела: ассистенты по ролям, общие знания, навыки,
  инструменты, процедурная память), вокруг которого проверяются архитектурные гипотезы; способ
  ограничить scope — одна вертикаль до зрелости вместо десяти направлений; владелец — целевой
  пользователь. Сверка концепции и внешнего аудита с кодом — [AI_PRODUCT_DEPARTMENT.md](AI_PRODUCT_DEPARTMENT.md).
- 2026-12-19, слово владельца: реализация семьи — **поверх вставших прав**, старт после завершения
  работы соседней сессии по правам (`ACCESS_RIGHTS_IMPL_PLAN.md`).
- 2026-12-18: скиллы и MCP под роль едут той же механикой, что и репозитории: **роль Keycloak → файл
  в `homes/<юзер>` (пишет SSO-мост при каждом входе) → шаблон монтирует → образ настраивает**.
  Сегодня так едет только `gitaccess.json`.
- Действующие правила платформы: скиллы — по [AUTHORING.md](../skills/AUTHORING.md) (кураторский
  набор, одна задача — один скилл, eval до подключения, не «всё подряд»); MCP-сервер — только через
  реестр «заявка → ревью → публикация», scope = отдел (`server/mcp_registry.py`); туры отдела —
  эфемерные docker-тулы, видны только своему отделу (`server/department_tools.py`); коммиты — по слову.

## 2. Инвентарь

### 2.1. МИРА — pmhucks.pro, «AI Product Lab»
Исходники: `Desktop/pmhucks` (git, github.com/mkhlsokolenko-ai/pmhucks, ветка `public`, MIT по README),
бэкенд-деплой Supabase: `Desktop/MIRA_deploy` (SQL-миграции + Edge Functions).

- **Калькуляторы (4)** — `pmhucks/CALCULATOR_SCREENS.md`:
  1. AI Readiness Score — Delivery Model · Data Governance · ML/AI Operations · Cross-functional
     Alignment · Infrastructure & Tools → уровень готовности и рекомендации;
  2. Initiative Scoring — Basics · Business Impact · FTE Impact · Feasibility & Risk → балл и вердикт;
  3. Unit Economics Lab — Workload · Model Costs · Additional Costs · Revenue/Benefit · Scenarios &
     Sensitivity → P&L, NPV/IRR, окупаемость, CAC/LTV, TCO (+ valuation, отчёт);
  4. Infrastructure Planner — Workload · SLA · Model & RAG Architecture · Compute Strategy · Scaling &
     Redundancy · Storage · Cost Optimization → конфигурация и стоимость.
- **Расчётное ядро** (`pmhucks/src/lib`, ES-модули без DOM): `calculations.js` (buildPL, NPV, IRR,
  payback, DPP, CAC, LTV, breakeven, TCO, kv-cache), `scoring.js` (readiness score + рекомендации),
  `prioritization.js` (**ICE, RICE**), `cost-benchmarks.js` (стеки observability, vector DB, embedding,
  autoscale, backup), `criteria-scale.js` (шкала критериев и матрица), `token-budget.js`, `interpret.js`
  (толкование NPV / балла / TCO), `tax-regimes.js`, `currency.js`. Остальное привязано к UI или Supabase.
- **Портфель и данные**: Decision Hub, Foresight Roadmap, KPI dashboard, Strategy, матрицы fit/X,
  Delphi; Edge Functions (30): auto-discovery, hf-models-sync, hiring-ingest, market-proxy, alerts,
  kpi-alerts… — требуют Supabase, в контейнер не едут.
- **Автономные HTML на рабочем столе** (одним файлом): «Калькулятор AI-инициатив»
  (`AI_InI_CAL_v.2.html`: NPV, экономия, суммарный балл), «AI Unit-Economics Calculator Pro»
  (`AI_UE_Calc_v7.0_FINAL.html`: ARPU, GPU-стоимость запроса, TCO, каналы), «AI Infrastructure
  Calculator Pro v9.6» (`AI_infra_calc_FINAL_v9.6.html`: autoscaling, availability, latency, RPS,
  IOPS, power, carbon, амортизация, SaaS), «Мультиметодологический калькулятор зрелости PM»
  (`pm_maturity_multi_calculator_final.html`: agile / kanban / lean / devops / stagegate / results ×
  отрасль × приоритет speed / quality / cost / predictability / innovation).
- Состояние (`pmhucks/GAPS_MIRA_final.md`, 02.07): широкое уже построено; за владельцем — деплой
  HF-каталога и getmatch, вливка ветки edge-функций, дамп схемы БД, монетизация.

### 2.2. Скиллы ABOP (`skills/`, 72)
- **Ядро под продакт-менеджмент** (у всех, кроме `grill-me`, есть `template.json` — схема результата):
  - discovery: `market-research`, `jtbd-formulator`, `icp-interviewer`, `researcher`;
  - оценка: `idea-scorer`, `idea-selector`, `devils-advocate`, `grill-me`, `unit-economics-checker`,
    `cost-estimator`;
  - требования: `bft-draft`, `user-stories`, `spec-reviewer`, `to-tickets`, `api-design`, `mlsdd-writer`;
  - портфель и план: `plan-portfolio`, `plan-shift`, `roadmap-fact`, `dashboard-builder`, `flow-metrics`;
  - коммуникации: `status-report`, `weekly-update`, `one-three-one`, `meeting-action-items`, `email-draft`.
- **Семьи** (`cli/ape.py:1158`): `research` (web-scout, discovery), `management` (project-manager,
  schedule-keeper, portfolio-keeper, flow-keeper, bft-writer, story-analyst, project-controller,
  acceptance-officer, supervisor), `critic` (devils-advocate, grill-me, spec-reviewer), `decisions`
  (ADR, eval). Семьи «Продуктовый менеджмент» нет.
- **Проблемы**: 11 скиллов написаны под **курс** (студент, pet-проект): idea-scorer, idea-selector,
  devils-advocate, grill-me, icp-interviewer, researcher, unit-economics-checker, adr-writer,
  agent-design-writer, mlsdd-writer, rag-architect; `cost-estimator` считает по курсовым тарифам;
  4 без frontmatter (flow-metrics, plan-portfolio, report-editor, sverka-report); `families`
  объявлен у одного скилла.
  Тот же набор живёт в курсе (`Desktop/AIProductEngeenier/ai-product-engineer/skills`, 45).

### 2.3. Механика воркспейса (готова, прод)
Образ `abop-codex-ws:3` (nodejs, python3, gh/glab, Codex, Claude Code, opencode, code-server), шаблон
`ai-factory` (версия `calm_barrows12`: параметры `git_repos`, `host_gateway`; иконки code-server, ABOP,
Codex, opencode, GitHub, GitLab), SSO-мост `coder-sso/sso.py` (роль KC → `git-policy.json` →
`homes/<юзер>/gitaccess.json`), persist 500 МБ. Рунбук: `fabric-gateway/DEPLOY.md`.

## 3. Разрывы

1. Нет роли и отдела «продуктовый менеджмент» (Keycloak, семья, потолок прав).
2. Образ один на все роли: навыки, MCP и инструменты ставятся либо всем, либо никому; «профиля роли»
   в механике нет.
3. Скиллы — курсовые, не корпоративные; часть без frontmatter и привязки к отделу.
4. Калькуляторы МИРА — браузерный JS: как инструменты агента (MCP) их нет.
5. Воркспейс «Product» не создан: нет шаблона, иконок, репозитория отдела.

## 3a. Калькуляторы МИРА как инструменты отдела (слово владельца 19.12)

**MCP-сервер `mira-calc`** — только расчёт, без хранения:
- код — чистое ядро pmhucks без Supabase и интерфейса: `calculations.js` (P&L, NPV, IRR,
  окупаемость, CAC/LTV, TCO), `scoring.js`, `prioritization.js`, `cost-benchmarks.js`,
  `criteria-scale.js`, `interpret.js` + расчёт зрелости PM из автономного HTML;
- инструменты: `readiness_score`, `initiative_score`, `unit_economics`, `infra_plan`,
  `pm_maturity`, `prioritize` (ICE / RICE), `benchmarks`;
- каждый результат несёт `model_version` (в ядре уже `MODEL_VERSION = '2026.10-unified'`) и
  допущения — расчёт воспроизводим;
- один пакет, два запуска: stdio в воркспейсе (Codex, Claude Code, opencode) и HTTP на server-1
  для агентов ABOP;
- в ABOP сервер получает агенты только через реестр MCP (заявка → ревью → утверждение), scope =
  отдел `product`: после утверждения его тулы сами появляются в поиске инструментов отдела
  (`server/skill_tools.py:561`), в «Правах доступа» — ресурс вида `mcp_client`.

**Хранение — по типу информации, в системах платформы** (предложение):

| Что | Где | Почему |
|---|---|---|
| инициативы, сценарии, результаты расчётов (входы + выходы + версия модели) | Data Plane ABOP: сущности `pm_initiative`, `pm_scenario` — схема по таблицам МИРА (`scenarios`, `scenario_states`, `exports`) | версии, provenance, доступ по отделам, видно в Графе |
| справочники и цены (модели, стеки) | Data Plane, сущность-справочник с TTL | в `cost-benchmarks.js` цифры зашиты и протухают, а Data Plane умеет freshness |
| документы для людей (карточка инициативы, PRD / БФТ, отчёт) | BookStack + репозиторий `product` | читаемость, история |
| задачи | Redmine (`to-tickets`) | |
| файлы прогонов | артефакты Data Plane (ADR-101), крупное — MinIO | |
| черновики и сессии PM | persist воркспейса | |

Supabase МИРА не поднимаем: её роль (личные кабинеты, paywall, edge-функции трендов) вне отдела;
переносим модель данных и ядро расчёта. Связка: навык → тул MCP → результат по схеме
(`template.json`) → запись в Data Plane → документ в BookStack. На панели воркспейса — иконка
«Калькуляторы МИРА»: человеку те же расчёты страницей, результаты в те же сущности.

## 4. План

| Шаг | Что делает | Где | Прод |
|---|---|---|---|
| 1. Исследование | обзор открытых скиллов PM, шорт-лист, карта «функция отдела → скилл / калькулятор / тул» | раздел 6 | нет |
| 2. Скиллы | курсовые → корпоративные, frontmatter + `families`, `template.json`, отобранные открытые — переписаны; eval A/B на 3–5 задачах | `skills/` | нет |
| 3. MCP и туры | `mira-calc` (stdio/HTTP, node ≥ 18): readiness, initiative, unit-economics, infra, зрелость PM, ICE/RICE, benchmarks — из чистого ядра pmhucks; в ABOP — через реестр MCP, scope = отдел; хранение — по раскладке 3a | `fabric-gateway/mira-calc/`, реестр | да |
| 4. Контейнер роли | образ `:4`: профили `/opt/abop-profiles/<профиль>/` (навыки, конфиг MCP, страницы калькуляторов); мост пишет `profile.json` по роли; шаблон «Product» из того же исходника (параметр `profile`), иконки «Калькуляторы МИРА», «Навыки отдела»; MCP подключён в Codex / Claude Code / opencode | `fabric-gateway/` | да |
| 5. Отдел | семья `product` с ростером и супервайзером, контракты, рецепты с вызовами MCP, потолок отдела, рабочее место | `cli/ape.py`, `verticals/product/` | да |
| 6. Первый прогон | реальная инициатива владельца: discovery → оценка → экономика → БФТ/PRD → тикеты → дорожная карта; демо, правки по логам | прод | да |

Полная архитектура шагов 3–5 (крон справочников, MCP-сервер, артефакты, ростер семьи по методологии «что делает — ожидаемые результаты — антипаттерны», потоки, пакеты) — `docs/PRODUCT_FAMILY_ARCHITECTURE.md`, предложение 19.12; там же §5.1 — что делают после переписывания 11 курсовых навыков, у кого в ростере, в каком потоке и с какими турами.

Порядок (слово владельца 19.12): реализация семьи — поверх вставших новых правил и методов прав доступа, старт после завершения работы соседней сессии по правам (`docs/ACCESS_RIGHTS_IMPL_PLAN.md`); семья, агенты, MCP-клиент и расписания заводятся только новыми методами, код ABOP до того не трогаем. Сверка концепции «AI Product Department» (роли, 15 навыков PM, память отдела, RBAC моделей, готовые цепочки, переиспользование pmhucks) с кодом — [AI_PRODUCT_DEPARTMENT.md](AI_PRODUCT_DEPARTMENT.md).

## 5. Решения по умолчанию (спорить — словом)

- Роль: новая realm-роль Keycloak `product`, отдел (семья) — `product`.
- Шаблон: отдельный «Product» из того же исходника `coder-template/` (профиль по умолчанию), а не
  третья копия `main.tf`.
- MCP: один сервер `mira-calc` и для воркспейса (локально, stdio), и для агентов ABOP (реестр) —
  подтверждено 19.12 (см. 3a).
- Репозиторий отдела: новый приватный `product` (сегодня PAT выдан ровно на `Test`).

## 6. Исследование открытых скиллов (19.12.2026)

Только чтение (GitHub API, поиск skills.sh). Звёзды, лицензии и даты push сверены по API.

### 6.1. Откуда брать
- **phuryn/pm-skills** — MIT, 28.8k★, push 08.11. 72 скилла «один фреймворк — один файл», без
  скриптов: prioritization-frameworks (ICE, RICE, Kano, MoSCoW, Opportunity Score),
  opportunity-solution-tree, market-sizing (TAM/SAM/SOM), porters-five-forces, pestle-analysis,
  job-stories, ideal-customer-profile, summarize-interview, create-prd, user-stories,
  test-scenarios, brainstorm-okrs, product-vision / strategy / positioning / pricing,
  outcome-roadmap, stakeholder-map, pre-mortem, strategy-red-team, north-star-metric,
  ab-test-analysis, cohort-analysis, metrics-dashboard. Слабости: 70–90 строк без рубрик качества,
  стартап-лексика, нет WSJF / cost of delay.
- **product-on-purpose/pm-skills** — Apache-2.0, 883★, push 15.12. Эталон формы: SKILL.md +
  references (TEMPLATE, EXAMPLE) + evals/trigger-fixtures.json + output.schema.json + HISTORY.md;
  фильтр применимости фреймворка по данным, sensitivity, «When NOT to Use», refusal protocols.
  Брать только `skills/*` — в пакете 116 скриптов и 22 hooks.
- **anthropics/knowledge-work-plugins** — Apache-2.0, 38.4k★, push 18.12. PM-ветка (8 скиллов):
  synthesize-research, competitive-brief, write-spec, roadmap-update (Now/Next/Later, dependency
  mapping), stakeholder-update (по аудитории, G/Y/R), metrics-review (North Star / L1 / L2).
  Шаги «Pull Context» рассчитаны на MCP-коннекторы — заменить своими (Redmine, BookStack, Data Plane).
- **menkesu/awesome-pm-skills** — MIT (файл LICENSE), 486★, push 06.10. 25 скиллов «диагноз →
  выбор пьесы → прогон»: metrics (North Star + дерево с owner'ами + guardrails), prioritize,
  exec-comms, validate-idea, eval-plan.
- **Точечно**: RefoundAI/lenny-skills (MIT) — интервью, ICP, pricing; wondelai/skills (MIT) — Mom
  Test, JTBD; wshobson/agents (MIT) — before-you-build, market-sizing-analysis;
  anthropics/skills (Apache-2.0) — doc-coauthoring, internal-comms, skill-creator (методика eval);
  mattpocock/skills (MIT) — grill-me, to-spec; yonatangross/orchestkit (MIT) — business-case
  (ROI / NPV / TCO build-vs-buy); gethamster/skills (MIT, 9★) — WSJF, HEART, только как методика.

### 6.2. Не брать
- deanpeters/Product-Manager-Skills (8.4k★) — **CC BY-NC-SA 4.0**: пользоваться можно, встраивать
  в продукт нельзя; только чек-лист тем.
- Без лицензии или NC: SpaceZephyr/pm-skills, Digidai/product-manager-skills,
  travisvn/awesome-claude-skills, Productfculty-aipm/PM-Copilot.
- Зеркала-агрегаторы (происхождение не отслеживается), BMAD (обёртка над своим движком),
  obra/superpowers целиком (hooks, телеметрия) — только паттерн brainstorming.
- Привязанные к чужим инструментам и устаревшие: прайсы AWS 2024–2025, SaaS-коннекторы Composio.

### 6.3. Пробелы — пишем своё
1. **Экономика AI-продукта в корпоративном контуре**: себестоимость запроса и задачи агента,
   token-бюджет сценария, маржа прогона, API vs self-host — здесь ценность МИРА (Unit Economics
   Lab, Infrastructure Planner) и наших `unit-economics-checker`, `cost-estimator`.
2. Зависимости и портфель: dependency mapping — лишь раздел roadmap-update, портфеля нет.
3. Корпоративные требования: BRD, NFR, traceability matrix, UAT — у нас `bft-draft`,
   `spec-reviewer`, `to-tickets`.
4. Аналитика внутреннего продукта: adoption и высвобожденное время, источники Redmine / Postgres.
5. B2B-discovery: buying committee, закупки, раскатка по подразделениям.

### 6.4. Что перенять по форме
- Progressive disclosure: SKILL.md — ядро, детали в references / examples; скрипты только для
  детерминированной работы; LICENSE.txt на скилл и THIRD_PARTY_NOTICES.md — при переписывании
  чужих MIT / Apache сохранять уведомление о копирайте.
- Eval: with-skill против baseline, слепое сравнение, оптимизация триггеров — ложится на наш
  AUTHORING (A/B на 3–5 задачах).

### 6.5. Предложение по отбору

| Функция отдела | Своё (переписать с курса) | Взять извне | Инструмент |
|---|---|---|---|
| Discovery | market-research, jtbd-formulator, icp-interviewer | pm-skills summarize-interview; PoP market-sizing | — |
| Приоритизация | idea-scorer, idea-selector → рубрика ICE / RICE | pm-skills prioritization-frameworks; PoP prioritization (sensitivity); WSJF | MCP ICE / RICE |
| Оценка инициативы | новый `initiative-score` | — | MCP readiness, initiative |
| Экономика AI-продукта | unit-economics-checker, cost-estimator | orchestkit business-case | MCP unit-economics, infra |
| Требования | bft-draft, user-stories, spec-reviewer, to-tickets | KW write-spec; PoP acceptance-criteria, edge-cases | — |
| Стратегия и OKR | новый `okr` | pm-skills, PoP okr-writer / grader | — |
| Роадмап и портфель | plan-portfolio, plan-shift, roadmap-fact | KW roadmap-update, stakeholder-update | MCP зрелость PM |
| Аналитика | dashboard-builder | menkesu metrics; PoP experiment | — |
| Критика | devils-advocate, grill-me | PoP pre-mortem, strategy-red-team | — |
