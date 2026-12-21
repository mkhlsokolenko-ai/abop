# Стартовый набор скиллов

Раздаётся студентам в неделю 1 как `.opencode/skills/` (или эквивалент для их клиента).
Скилл = папка с `SKILL.md` (frontmatter `name` + `description`, дальше — инструкция агенту),
плюс опц. `references/` (шаблоны, справочники) и `scripts/` (исполняемые помощники), которые
подгружаются по необходимости — прогрессивная загрузка.

**Формат, создание и eval скиллов — см. [`AUTHORING.md`](AUTHORING.md).** Набор курируемый
(88 скиллов, без авто-retrieval из маркетплейса), модули сфокусированные, каждый скилл перед
подключением проходит code review + A/B «со скиллом vs без».

Скиллы с артефактами (прогрессивная загрузка): `mlsdd-writer`, `agent-design-writer`,
`adr-writer`, `idea-scorer` — шаблоны в `references/`; `eval-generator` — раннер
`scripts/run_eval.py` + промпт-судья в `references/`.

## Discovery и продуктовое мышление
- **researcher** — направленное desk-исследование (рынок, данные, конкуренты).
- **icp-interviewer** — симулирует представителя ICP, прожимает гипотезу ценности.
- **jtbd-formulator** — формулирует Job To Be Done.
- **idea-scorer** — оценивает одну идею по рубрике.
- **idea-selector** — сравнивает и отбирает лучшую из нескольких.
- **devils-advocate** — жёсткая критика идеи без похвалы.

## Дисциплина проектирования
- **mlsdd-writer** — ML System Design Doc по шаблону Reliable ML.
- **agent-design-writer** — дизайн агента (границы, инструменты, память, деградация).
- **architecture-chooser** — workflow vs agent vs hybrid.
- **rag-architect** — проектирование RAG-pipeline.
- **memory-architect** — двухуровневая память с дистилляцией.

## Инженерная дисциплина
- **adr-writer** — ADR в формате Nygard.
- **spec-reviewer** — полнота acceptance-критериев.
- **test-writer** — тесты ДО реализации (TDD).
- **eval-generator** — eval-датасет + грейдеры (code / LLM-judge / human).
- **grill-me** — безжалостный допрос по плану/дизайну/защите.

## Бизнес-контур
- **cost-estimator** — стоимость user-flow по токенам и тарифам.
- **unit-economics-checker** — unit-экономика на дыры.

## Продуктовый отдел (PM-навыки, матрица docs/AI_PRODUCT_DEPARTMENT.md §3)
- **deep-research** — глубокое исследование под решение (план подвопросов, перекрёстная проверка, отчёт).
- **market-sizing** — TAM/SAM/SOM снизу-вверх с множителями, сценариями и чувствительностью.
- **competitive-analysis** — конкурентная матрица, силы Портера, дифференциация.
- **business-canvas** — Business Model Canvas (9 блоков + шаблон в `references/`).
- **summarize-interview** — разбор расшифровки интервью: цитаты, боли, JTBD, инсайты.
- **experiment** — дизайн A/B/пилота: MDE, выборка, guardrail, критерий остановки.
- **prd-writer** — PRD: проблема, метрики, требования, границы, риски.
- **brd-nfr** — бизнес-требования и измеримые NFR с трассировкой.
- **acceptance-criteria** — критерии приёмки «дано — когда — тогда».
- **roadmap-update** — обновление дорожной карты «было → стало → причина».
- **stakeholder-update** — апдейт для заказчиков и руководителей.
- **wsjf** — приоритизация по WSJF (CoD / трудозатраты).
- **okr** — цели и измеримые ключевые результаты.
- **metrics** — дерево метрик: северная звезда, input/output/guardrail.
- **metrics-review** — ревью план/факт, аномалии, гипотезы причин.
- **cjm** — карта пути клиента.
- **wireframe** — каркас экрана/потока, состояния, вложенность ≤ 2.
- **usability-review** — юзабилити-ревью по эвристикам.

## Переиспользовано из sLAVA (generic, под «Build»)
- **conventional-commits** — дисциплина коммитов.
- **fastapi-patterns** — паттерны FastAPI-сервисов.
- **docker-patterns** — паттерны Docker.

> В sLAVA (`~/Desktop/slAVA/.claude/skills`) есть ещё `claude-security-review`,
> `rag-engineer`, `devsecops-practices`, `verify-claude-setup` — подтянуть по мере
> надобности (напр. security-review к неделе 9 про threat model / prompt injection).
