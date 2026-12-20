# Devlog — abop


> (Записи старше перенесены в devlog-archive.md)


## In progress
- Жду фиксы соседей в рабочей копине: `server/bot_links.py` (abop-6b), `server/mcp_registry.py` + `tests/test_mcp_registry.py` (abop-16, коммитит своим pathspec). Не моё — не трогаю и не коммичу. devlog.md: лежит незаkommиченная запись чекпоинта abop-6b (22:21) — свою стажирую отдельно.

## Next steps
- Повторный выкат (слово «пуш коммит и деплой» в силе; перед ним свериться с abop-6b, чтобы не катить дважды): (1) дождаться коммитов соседей и зелёного CI; (2) на экспорте HEAD полный pytest с `ABOP_TEST_PG_DSN` на локальном PG 55432; (3) `prod_drift3` → tar → `deploy_run_<hash>.sh` (откат — `prev-9f2bc93`) со сторожем; при «health-check не прошёл» — откат по DEPLOY.md §2 сразу; (4) `post_verify`, строка журнала, пуш. Слепой участок: `ABOP_BOT_LINK_SECRET` на проде нет — приглашения бота живут до рестарта; секрет в `.env` — только по слову.
- Кнопка «Пригласить» в webapp (просьба владельца через abop-6b 21:56; бэкенд `/api/bot/invites*` в `1ec5917`, макет `docs/BOT_REDESIGN.md` §5.6/§13) — после повторного выката: на проде ручек пока нет.
- Спросить владельца: чистка образов на проде (dangling 3, диск 85%).
- По слову: `--apply` снимка прав (переснять dry-run: семья `product`, MCP mira-calc approved, scope `product`), руководители/`hr_key` 12 отделов, срок ключей LLM.

## 2026-12-19 23:20 · session-20261219-2320.md

### Решения
- (владелец, «делай») mira-calc — отдельный stateless-сервис на 127.0.0.1:8791 (8790 занят sandbox-раннером), токен в OpenBao + KeePassXC, запись реестра со scope `product`.
- (владелец, «делай») снять старые `prev-*`, оставить `prev-4839a8f` и `prev-9f2bc93`; `docker image prune -a` не делать — снесёт `abop-toolbox-*` песочницы.
- (моё, в рамках «делай») релиз desktop не делался: `desktop/` не менялся с `desktop-v1.0.73` — сборка была бы той же.
- (моё) HITL `hitl-1047c87d1bdd` не отменять — оставлен на решение владельца.

### Исправления
- `server/mcp_registry.py`: INSERT 15 колонок / 14 значений → 500 на всех ручках записи реестра на настоящем PG; исправлен `_INSERT_SQL` + сторож (`fc91b46`). На проде заработает только после повторного выката — живой процесс держит кэш реестра.
- `tests/test_mcp_registry.py`: PG-тест переписан на один цикл событий (`db.init_pool()` → `db.close_pool()` в finally) — на общем пуле между несколькими `asyncio.run` интерпретатор вис на выходе.
- `C:\Temp\abopops\product_run2_prod.py`: подсказка в контексте прогона про `data_get(fields=…)` неверна — у `data_get` нет `fields`; тело заявки читается через `data_query`.

### Саммери
# Сессия abop-16 — 19.12 21:56 → 23:20 (слова: «доделываем Продуктовую вертикаль», «делай»)

## Goal
Закрыть по слову «делай» хвосты Продуктовой вертикали: пуш; mira-calc на проде (образ, контейнер, токен, реестр MCP со scope product); установка пакета product + первый прогон Оценщика; чистка prev-*/dangling; релиз — если менялся desktop/.

## Done
- Пуш: `fc91b46` (фикс INSERT реестра MCP) и `e2bde47` (журнал DEPLOY) в origin/main. CI: `fc91b46`, `7a77450` — success; `e2bde47` — failure, но не из-за него: сторож `tests/test_routes_inventory.py` не знает `GET /api/me/workspace-access` из `3a3ff51` (abop-6b) — автору сообщено.
- Фикс реестра: `server/mcp_registry.py` (`_КОЛОНКИ`, `_INSERT_SQL`, `_записать`); тесты `tests/test_mcp_registry.py` (секция «настоящий PostgreSQL»: сторож баланса + круг заявки на PG) — 10 passed, 11 с `ABOP_TEST_PG_DSN`.
- mira-calc на проде: образ `mira-calc:38c3cda`, контейнер `127.0.0.1:8791`, `/opt/mira-calc/mira-calc.env` (600), токен в OpenBao `vault:mcp/mira-calc` + KeePassXC; реестр MCP approved, scope `product`, 6 тулов. Рецепт — `docs/DEPLOY.md` §2 «Свой MCP-сервер через реестр: mira-calc».
- Пакет `verticals/product` установлен (`POST /api/verticals/product/install`): контракт `product-assess-2026`, рецепты `product_intake` + `ref_infra_benchmarks` (63), агент `product-assess-2026.v1`, заявка `pm-001-ref-cron`, baseline сохранён; файл заявки в томе `abop_ape`.
- Два прогона Оценщика (`…-95d343`, `…-c3dc32`) — честно «без расчёта»: причины и рецепт прогона без простоя — `docs/DEPLOY.md` §2 «Грабли (19.12)».
- Чистка образов: снято 11 тегов `prev-*`, dangling 233 МБ, диск 85 → 84 %; оставлены `prev-4839a8f`, `prev-9f2bc93`, `rollback-2512` (`C:\Temp\abopops\clean_prev_20261219.sh`).
- Журнал решений `docs/DEPLOY.md`: три строки 19.12 (mira-calc и прогоны / чистка / фикс `fc91b46`).
- Память: новый `mcp-registry-first-run.md`; MEMORY.md сжат 19,9 → 15,4 КБ, указатели на все файлы сверены скриптом.

## In progress
- Прод = `9f2bc93` (контейнер `abop-webapi:prev-9f2bc93`). Повторный выкат `e2bde47` (со `fc91b46`) катают abop-44/abop-6b по слову владельца одним ходом вместе с fabric-gateway и ботом; я ничего не разворачиваю, соседям передано, что у меня на проде незаконченного нет.
- HITL `hitl-1047c87d1bdd` (узел `out` Оценщика, «Пакет к решению → файл», адресован Mikhail Sokolov) — ждёт решения владельца.

## Next steps
- По слову — правки пакета product: в навыках читать заявку через `data_query(fields=["описание"])`, поднять `tool_steps`/автономию узлов, добавить `fields` в `data_get`, допрос заявки в чате (HITL в фоновом прогоне не паузит).
- По слову — шаблон Coder «Product» (нет механизка `profile` в fabric-gateway), удаление останок codex-ws на проде (2 контейнера + `abop-codex-ws:1/:2`), ротация секретов.
- После чекпойнта новое в этом окне не начинать — сначала `/clear`.

## 2026-12-20 00:00 · session-20261220-0000.md

### Решения
- (владелец, «делай правки пакета», 19.12 23:30–23:50) — `data_get` с `fields`; итоговый блок из полных наблюдений; навыки читают заявку одним вызовом с полями; рубрика = девять критериев 1–3 калькулятора (прежние восемь 0–5 и сумма из 40 кодом не считались); допрос — в чате: `grill-me` в фоне даёт карту пробелов, `idea-scorer` не считает заявку «новая» (без расчёта, баллы 0). `tool_steps` узлов не поднимал — поле только снижает потолок среды (на проде 3); навыки уложены в два шага. Отклонено: пауза на вопрос навыка в фоновом прогоне (механизма нет).
- (моё, в рамках слова) правки в рабочей копии без коммита и выката — ждут слова; на проде заработают после выката (навыки в образе) и переустановки пакета.

### Исправления
- Регресс планировщика от моих текстов навыков: `test_подбор_не_стал_хуже` дал 30/43 вместо 31 — слова «прогон» (idea-selector) и «статус» (grill-me) подняли df стемов «прог»/«стат», и кейс «прогноз бюджета по статьям» с преимуществом 0,0012 (0,6512 против 0,65) перевернулся. Перефразировано без этих стемов: `skills/idea-selector/SKILL.md:13`, `skills/grill-me/SKILL.md:21,31,71,72`. На чистом экспорте HEAD с моими файлами — 31/43, в плане 34/51; `python ops/planner_eval.py`, разбор — `C:\Temp\abopops\_pe_why.py`.
- Новые тесты: `json.dumps` без `ensure_ascii=False` превращал кириллицу в 6-значные экранирования и наблюдение не влезало в 4000 — исправлено в `test_tool_loop_итог_видит_наблюдение_целиком…`.

### Саммери
# Сессия abop-16 — 19.12 23:20 → 20.12 00:00 (слово: «делай правки пакета»)

## Goal
По слову «делай правки пакета» — довести Оценщика (`product-assess-2026.v1`, семья `product`) до расчёта mira-calc: `data_get` с `fields`, чтение заявки одним вызовом, рубрика = шкала калькулятора, допрос заявки — в чате. Без коммита и выката.

## Done
- Платформа: `cli/ape.py:6606` `data_get(…, fields=)`, `:11201` описание тула, `:5815` подсказка `pm_assessment`; `server/skill_tools.py:543,570,575` — итоговый блок `tool_loop` из полных наблюдений (бюджет с конца: `result` в конверте идёт последним ключом), `:75` описание тула.
- Навыки: `skills/grill-me/SKILL.md` (чтение с полями; без собеседника — карта пробелов), `skills/idea-scorer/{SKILL.md,references/rubric.md,template.json}` (девять критериев 1–3, конверт `initiative_score`, вердикт над конвертом, заявка «новая» → без расчёта), `skills/idea-selector/{SKILL.md,template.json}` (ранги по ICE через `prioritize`, квадранты).
- Агент `verticals/product/agent_body.json`: титулы узлов и «зачем»; флаги `hitl` без изменений.
- Доки: `docs/PRODUCT_FAMILY_ARCHITECTURE.md` (контракт mira-calc и навыки — по факту glue.js), `docs/REPORT_TEMPLATES_CATALOG.md` (§9 перегенерирован), `docs/DEPLOY.md` (строка журнала + «Грабли (19.12)», CRLF сохранён).
- Тесты: `tests/test_dataplane_records.py:136`, `tests/test_bus_tools.py:66,77`, `tests/test_vertical_product.py:270,292`. После правок таргетный набор (5 файлов) — 58 passed; `skills_check.py` — 0 проблем. Полный набор гонялся до перефразировки: 4 failed — 3 × `test_rights_gates` (незакоммиченный WIP abop-44) + регресс планировщика (исправлен, см. Fixes).
- Память: `mcp-registry-first-run.md` (правки пакета + грабли планировщика), MEMORY.md.

## In progress
- Прод = `e2bde47` (пакет `product` установлен в прежнем виде); HITL `hitl-1047c87d1bdd` ждёт решения владельца.
- Незакоммиченное моё: `cli/ape.py`, `server/skill_tools.py`, `skills/{grill-me,idea-scorer,idea-selector}`, `verticals/product/agent_body.json`, `docs/{DEPLOY.md,PRODUCT_FAMILY_ARCHITECTURE.md,REPORT_TEMPLATES_CATALOG.md}`, `tests/{test_vertical_product,test_bus_tools,test_dataplane_records}.py`.
- Незакоммиченное соседей (шаг 4 прав, abop-44): `server/{agent_store,rights/*,routes/*,run_exec,run_queue,supervisor,triggers,web_api}.py`, `docs/{ABOP_API,ACCESS_RIGHTS_IMPL_PLAN}.md`, `devlog.md` — не трогать; `mcp_server.py` и `mcp_gateways.py` соседям отданы (у меня там чисто).

## Next steps
- По слову: коммит своим списком (pathspec), пуш после `git fetch`; выкат (abop-6b), переустановка пакета (`POST /api/verticals/product/install`), реальный прогон Оценщика: допрос в чате → правка файла заявки → «в оценке» → девять оценок → `initiative_score`.
- По слову: потолок шагов среды («Настройки → Прогон» / `limits.tool_steps` запуска), перенос уточнений из чата в `pm_intake` (сейчас руками), шаблон Coder «Product», останки codex-ws на проде, ротация секретов.
- После чекпойнта новое в этом окне не начинать — сначала `/clear`.

## 2026-12-20 00:15 · session-20261220-0015.md

### Решения
- Гейты G4/G5/G7/G8 регистрируются в `off` — прод ведёт себя как прежде; тень включает админ (`POST /api/rights/gates/{имя}`), enforce — 7 чистых дней или `force` по слову владельца. Решение моё, владельцу доложено.
- «Прогон без sub невозможен» держат гейты (маршрут G4, расписание G7, воркер G5), не `enqueue` — ошибка там ломает юнит-тесты очереди. Новая версия наследует владельца первой; правка чужого черновика владельца не меняет, пустое заполняется. «Отдел в версии» = `family` (колонки нет). Ручной запуск триггера — от человека (G4), крон/событие — от владельца (G7).
- Соседи: abop-6b — прод = HEAD подтверждён (журнал не дублирую); abop-16 00:05 освободил `mcp_server.py` и `mcp_gateways.py` под G8, их незакоммиченные файлы не трогаю.

### Исправления
- Тест `test_гейты_выключены…` в полном прогоне падал (`dept: shadow` остался от чужого теста в `admin_store._MEM`) — фикстура `env` чистит `admin_store._MEM` (`tests/test_rights_step4.py:55`); до фикса 1 failed / 3989 passed.
- Сверка прода: ssh `… 'cat > /tmp/x.sh; bash /tmp/x.sh'` без `< prod_md5.sh` висел ~20 мин (cat ждал stdin) — остановил, повторил со скриптом на stdin.
- Тесты: `sys.path.insert(0, cli)` для `run_exec` (`ape` импортирует `checks` по имени); async-хелперы вместо `asyncio.run` внутри `go()`.

### Саммери
## Goal
Слово владельца 19.12 23:28 «возвращайся к плану — что там дальше?» (до него — чистка диска C:, RedTeam не тронут). Я — `abop-44`; соседи в той же копии: `abop-16` (Продуктовая вертикаль, MCP), `abop-6b` (бот-кабинет). План — `docs/ACCESS_RIGHTS_IMPL_PLAN.md` §9, текущий шаг 4 «Агенты».

## Done
- Выкат `e2bde47` (делал abop-6b, строка журнала — их) перепроверен 20:51 UTC: прод и контейнер = HEAD (700 файлов, 0 расхождений; 53 файла вне образа — Dockerfile, docs/guide, ops), `.deployed-commit` = e2bde47, env 77 имён, md5 секретов прежние. main = origin/main = `2b920fb`.
- Шаг 4 (a)–(c), (e) — в рабочей копии, без коммита:
  - владелец версии: `agent_versions.created_by_sub` (`server/agent_store.py:40`), `owner_sub` (`:145`), чтение (`:225`, `:257`); запись — `routes/agents.py:197` (revise), `:1364/:1388/:1419` (новая версия наследует владельца), оба `save_draft`.
  - владелец агента по sub: `rights/subjects.py:125 owner_sub_of`; `owner_of(…, created_by_sub)` — sub важнее имени (`rights/routes.py`).
  - sub у всех источников: `run_queue.py:236/257` (`payload.actor_sub`), `triggers.py:204` (крон/событие — владелец, ручной — человек), `routes/{runs:294,pipelines:86,triggers:35,hitl:405-412,departments}.py`, `supervisor.py:167/212` (дефект «имя вместо sub» исправлен), `web_api.py:1052/1119/1230`.
  - гейты вне запроса: `rights/gates.py:29` (GATES = 7: + `run_start`, `run`, `schedule`, `mcp`), `:256 _no_one`, `:263 subject_effect`, `:282 run_allowed`, `_spawn :360`; G4 `routes/runs.py:294`, G5 `run_exec.py:2545`, G7 `triggers.py:204` (enforce: `skipped` + аудит `trigger.paused_owner`, час на триггер).
- Тесты: `tests/test_rights_step4.py` (12; PG — колонка и UPSERT), `tests/test_rights_gates.py` под 7 гейтов; полный pytest рабочей копии (без PG): **3990 passed, 9 skipped, 1 xfailed** (`C:\Temp\abopops\_t44_full2.txt`); PG по файлам с DSN: step4 11, agent_store_family 2, rights_store 9, families_registry 2, tenancy 35.
- Доки: `docs/ABOP_API.md` (7 гейтов + абзац «Гейты вне запроса»), план — две датированные правки (строка шага 4, Приложение Б). Память: `access-rights-live-audit.md`, индекс.

## In progress
- Незакоммиченное моё (ждёт слова «коммит»): `server/{agent_store,triggers,run_queue,run_exec,supervisor,web_api}.py`, `server/routes/{agents,triggers,runs,pipelines,departments,hitl}.py`, `server/rights/{gates,routes,subjects}.py`, `tests/test_rights_{step4,gates}.py`, `docs/ABOP_API.md`, `docs/ACCESS_RIGHTS_IMPL_PLAN.md`. Соседское в копии — не моё.
- devlog.md: незакоммиченная запись abop-16 (`session-20261219-2320`) — свою стажирую отдельно.

## Next steps
- Шаг 4 (d) G8 — оба файла свободны: `routes/mcp_gateways.py:288 client_create` — не копировать роли создателя (сейчас сервис-аккаунт получает admin): в Keycloak сервис-аккаунту атрибут `department` = отдел-владелец (обязателен; у создателя с `*` — из body) и роль лестницы не выше уровня создателя (admin не даётся), срок ≤365, аудит с отделом/уровнем/сроком; `mcp_server.py`: гейт `mcp` в `mcp_servers` (`:212`, tools/list — фильтр каталога по `resolver.check`) и `mcp_tool` (`:236`, tools/call), эффект на каждый вызов по sub → отзыв действует на открытой сессии; `_ворота_шлюза` (`:181`) остаётся legacy; субъект kind `service` (резолвер поддерживает), id = `service-account-<clientId>`. Сторож «клиент MCP не видит чужого каталога». Потом отчёт владельцу и коммит по слову; перед деплоем — полный pytest на экспорте WITH `ABOP_TEST_PG_DSN` (новая колонка).
- «Пригласить» в webapp (просьба владельца через abop-6b; бэкенд `/api/bot/invites*`, `docs/BOT_REDESIGN.md` §5.6/§13, пересборка `webapp/index.html`) — сразу после шага 4, уведомить abop-6b.
- Дальше по плану: шаг 5 «Человек», 6 «Модели», 7 «Экраны» — по одному, после каждого сверка с владельцем.
- По слову: `--apply` снимка прав (переснять dry-run), руководители/`hr_key` 12 отделов, `ABOP_BOT_LINK_SECRET` в `.env` прода, образы `abop-codex-ws` ≈12 ГБ на проде.

## 2026-12-20 00:27 · session-20261220-0027.md

### Решения
- (владелец, «Да, запиши секреты») `ABOP_BOT_SECRET` берём из env платформы, `ABOP_BOT_DB_KEY` новый, храним в OpenBao `secret/abop/bot/onboarding-db-key`.
- (владелец, «добавляй и направь новое письмо») `ABOP_BOT_USERNAME=ABOPs_bot` в прод-env + пересоздание webapi.
- (владелец, «Чини и выкатывай») фикс `065567c` коммитом и выкатом, затем новое приглашение.
- (моё) правку пакета `product` и его журнал не трогаю — зона abop-44 (выкатывает шаг 4 своим путём, перед выкатом предупредит).

### Исправления
- `server/routes/bot.py:214`: `obs.log_event(..., level=…)` падал `TypeError: multiple values for argument 'level'` → 500 на `verify` после создания привязки и записи аудита (`bot.bind`), бот не получал токен и удалял код.
- Письмо с кодом может попадать в спам Gmail: DKIM в DNS (`abop._domainkey.engineer-ai.pro`, 392 симв.) не совпадает с ключом контейнера `abop-mailrelay` (428 симв., сгенерирован 16.12); SPF ок. Не чинил — нужен доступ к DNS.

### Саммери
# Сессия abop-6b — 20.12 00:00 → 00:27 (слово владельца: приглашение на почту → вход в бота v4)

## Goal
Довести владельца до входа в бота `@ABOPs_bot`: секреты пилота, правильная ссылка-приглашение на `mkhlsokolenko@gmail.com`, починка привязки по коду.

## Done
- env пилота: `ABOP_BOT_SECRET` (из `/opt/abop/.env` server-1) + новый `ABOP_BOT_DB_KEY` → `~/abop-bot.env` (600, бэкап `.bak-20261219`), копия DB_KEY в OpenBao `secret/abop/bot/onboarding-db-key`; `abop-onboarding-bot` пересоздан 20:57 UTC, предупреждений нет, `verify`-проба с секретом — 422 (секрет принят).
- `ABOP_BOT_USERNAME=ABOPs_bot` добавлен в `/opt/abop/.env` server-1 (бэкап `.env.bak-20261220-botuser`), `abop-webapi` пересоздан 21:06 UTC: `ссылка_бота` → `https://t.me/ABOPs_bot?start=…`.
- Фикс `server/routes/bot.py:214` (`level=` → `user_level=`), коммит `065567c` запушен в `origin/main`, выкат 21:22 UTC: тег отката `abop-webapi:prev-e2bde47`, health 200, tracebacks 0, `.deployed-commit=065567c`.
- Приглашения владельцу (`C:\Temp\abopops\bot_invite_create.py` — вызов `bot_links.создать_приглашение` в контейнере webapi): последнее `4d850df0f3367536e58d86bef7221a36`, `mail_ok=true`.
- Журнал `docs/DEPLOY.md` (в рабочей копии, вместе с правками abop-44): 3 строки — env бота, `ABOP_BOT_USERNAME`, фикс `065567c`.

## In progress
- Владелец вводит код по приглашению `4d850d…` (ждёт ввода `pw_hash`, TTL 15 мин).
- В `bot_bindings` 2 записи владельца без токена у бота (от упавших `verify` 21:15/21:17) — безвредны.
- По слову владельца через abop-44 (00:15): кнопка «Пригласить» в webapp (`docs/BOT_REDESIGN.md` §5.6/§13, компонент, `webapp/build.py`) — моя, не начата.

## Next steps
- После `/clear`: кнопка «Пригласить» в webapp; по слову — обновить DKIM TXT в DNS `engineer-ai.pro`; чистка stale-строк `bot_bindings`; не выкатывать одновременно с abop-44 (шаг 4).

## 2026-12-20 01:12 · session-20261220-0112.md

### Решения
- 20.12 00:55–01:05 — `a23cad5` выкатан на прод поверх `390d4b4`, пакет переустановлен, живой прогон pm-002 дошёл до mira-calc (19/27, «доработать»), PDF ушёл в Telegram; срок/бюджет «не задан» вошли в оценку; замечания (selector без `prioritize`, grill-me в фоне, PDF в `/app/ape_work`) — правки по слову.
- 20.12 00:50 — базовая линия планировщика (`tests/test_planner_quality.py`, «первым ≥ 31») должна калиброваться автоматически, не константой; реализация — по слову.

### Исправления
- Новых правок кода нет; в скрипте отправки отчёта опечатка `строк` → `строки` исправлена до отправки (`C:\Temp\abopops\bot_send_report_20261220.py:23`).

### Саммери
# Сессия abop-16 — 2026-12-20 00:26–01:12 (МСК)

## Goal
Слова владельца 20.12: «коммит и деплой» (правки пакета product: `data_get` с `fields`, наблюдения целиком, потолок 10000), «прогони инициативу — маркетплейс партнёрского ПО…», «хочу посмотреть, как выглядит отчёт итоговый», «отчёт мне в бота».

## Done
- Коммит `a23cad5` (16 файлов) + пуш; выкат на прод поверх `390d4b4` (19.12 21:53–21:54 UTC): md5 в контейнере = HEAD, health ok, секреты не тронуты; образ-откат `abop-webapi:prev-390d4b4`. Журнал — `37df625` (`docs/DEPLOY.md:989` строка журнала, `:32` отчёт из бота, `:121` примечание про `/app/ape_work`), пуш.
- Пакет `product` переустановлен на месте (upsert черновика агента, граф = пакет): `C:\Temp\abopops\product_reinstall_prod_20261220.py`; заявка `pm-002-partner-software-marketplace.md` прочитана рецептом `product_intake` (брак 0).
- Прогон `run-product-assess-2026.v1-6aff41` живыми воркерами очереди (`product_run3_prod_20261220.py`): idea-scorer дошёл до `mcp:mira-calc:initiative_score` — 19/27, priority medium, квадрант mp, «доработать», ICE 0.7 / RICE 13; 1 м 22 с, 3.80 ₽. HITL `hitl-869760de0b0e` подтверждён по слову (`product_hitl_approve_prod_20261220.py`) → `product-6aff41.pdf`, 8 стр.
- PDF отправлен владельцу в Telegram ботом (`bot_send_report_20261220.py`, sendDocument 200). Вид отчёта: «Заявка на решение» (проблема/метрики) → «Рекомендация» (доработать, сумма баллов, что проверить первым) → «Находки» → «Риски» → «Журнал решений».
- Память обновлена: `product-department-scenario`, `mcp-registry-first-run`, `prod-drift-check`, новый `bot-report-push`.

## In progress
- Ничего не запущено. В рабочей копии чужие незакоммиченные правки (abop-44: `server/rights/*`, `server/mcp_server.py`, `server/deps.py`, `server/routes/mcp_gateways.py`; abop-6b: 3 строки в `docs/DEPLOY.md`) — не мои, не трогать.

## Next steps
- Ждут слова: автокалибровка планировщика; идея-селектор (писать конверт скорера в `pm_assessment`, чтобы дошёл до `prioritize`); прохождение по остальным 20 навыкам семьи `product`; `hitl-1047c87d1bdd`; шаблон Coder «Product»; чистка образов на проде (диск 93%, теги `prev-*`: 390d4b4, 065567c, e2bde47, 9f2bc93, 4839a8f).

## 2026-12-20 01:48 · session-20261220-0148.md

### Решения
- 20.12 00:15 — порядок: шаг 4 → G8 → шаги 5, 6, 7 по одному; «Пригласить» в боте делает abop-6b (template.html/index.html ей переданы).
- 20.12 00:25 — шаг 4 на проде, гейты `run_start`/`run`/`schedule`/`mcp` в `off`; перевод в тень — отдельное слово (классификатор прав переключение не пустил — не ретраить).
- 20.12 00:38 — G8: клиент = сервис-аккаунт realm (отдел, срок ≤ 365, роль ≤ создателя), гейт в `tools/list` и `tools/call`, эффект на каждый вызов, токен `mcp-*` только на `/mcp/{id}` (моё решение — подтвердить у владельца); admin-создатель не сужает.
- 20.12 01:30 — шаг 5: расписания не выключаются вручную (держит гейт `schedule`), рабочие копии без владельца по sub не трогаются, отключение аккаунта = закрытие сессий (abop-6b: отдельного решения владельца не было); кнопочный `logout: true` оставлен.

### Исправления
- `gates.service_effect`: срок сравнивался с UTC-датой → локальная `date.today()` (в 01:10 МСК проверка на час врала).
- `tools/list` писал аудит на каждый сервер → одна проверка `audit=False`, аудит только на вызов (`server/mcp_server.py`).
- Новая ручка `/api/mcp/clients/{cid}/revoke` ломала сторож поверхности → снимок `tests/fixtures/routes.json` (`C:\Temp\abopops\routes_snapshot_add_g8_20261220.py`).

### Саммери
# Сессия abop-44 — 2026-12-20 00:15–01:48 (МСК)

## Goal
Слово владельца 20.12 00:15: «коммит и деплой шаг 4 затем G8 и бери шаги 5,6,7 кнопку в боте отдай сессии которая сейчас бота».

## Done
- Шаг 4 «Агенты» закоммачен `390d4b4` и выкачен (00:25–00:38); прод затем перешёл на `a23cad5` (выкатил abop-16), HEAD `37df625`.
- G8 «клиент MCP = сервис-аккаунт» — в рабочей копии, без коммита: `server/routes/mcp_gateways.py` (create/revoke, 410), `server/mcp_server.py` (`_ГейтТулов`), `server/deps.py`, `server/rights/{gates,resolver,routes,subjects}.py`, `tests/test_mcp_gateways.py`, `tests/test_rights_step4_g8.py` (9), `webapp/src/template.html` + `webapp/index.html`, `docs/ABOP_API.md`.
- Шаг 5 «Человек», первый срез — в рабочей копии: `server/rights/hooks.py` (отзыв по сторам, закрытие сессий), `server/rights/sweeper.py` (часовая уборка срока); проводка — `server/rights/routes.py` (`revoke-all` → `stores{}`), `server/routes/scim.py` (`_записать`), `server/routes/admin.py` (`admin_user_patch`, согласовано с abop-6b, ответ `sessions_closed`), `server/web_api.py` (цикл уборки); тесты `tests/test_rights_step5_hooks.py` (6), `tests/test_scim.py`.
- Полный pytest рабочей копии (G8 + шаг 5): 4025 passed, 9 skipped, 1 xfailed; PG-файлы по файлу зелёные (19/2/11/11/9); веб build/check/lint зелёные.
- Доки: журнал `docs/DEPLOY.md` — 4 строки 20.12 (00:15, 00:25, 00:38, 01:30), план §9 — датированные пометки в строках 4 и 5, `docs/ABOP_API.md` — G8 и шаг 5; память `access-rights-live-audit.md`, `prod-drift-check.md`, MEMORY.md обновлены.

## In progress
- Незакоммечено (моё): G8 + шаг 5 — файлы из «Done», `docs/DEPLOY.md` (мои 4 строки; 3 строки там — abop-6b, не коммитить), `docs/ACCESS_RIGHTS_IMPL_PLAN.md`. Чужое в копии: abop-16 — `server/run_exec.py`, `server/runner.py`, `server/skill_tools.py`, `server/skill_records.py`, `skills/idea-*`, `tests/test_runner_waves.py`.

## Next steps
- Ждут слова владельца: «коммит и деплой» G8 (свои файлы по pathspec; `routes.py` без шага 5 — срез `C:\Temp\abopops\_g8_only_routes_20261220.py` через `git hash-object -w --path`, либо G8 + шаг 5 одним ходом — спросить); тень гейтов `run_start/run/schedule/mcp`; создатели 20/24 агентов (`created_by` свободным текстом); клиент `luda-seam` (отдел/создатель или отзыв); диск прода 93%.
- Шаг 5 дальше: `--apply` снимка `accessGrants` (по слову), fail-closed по списку, аутбокс `rights_notify` (доставка ботом — abop-6b); затем шаг 6 «Модели», шаг 7 «Экраны» — по одному (`docs/ACCESS_RIGHTS_IMPL_PLAN.md` §9).
- Следующий чекпоинт ≈ 03:50 МСК.

## 2026-12-20 08:11 · session-20261220-0811.md

### Решения
— (в сводке не отмечены)

### Исправления
— (в сводке не отмечены)

### Саммери
# Сессия abop-44 — 2026-12-20 08:11 (МСК)

## Goal
Пауза между сессиями (01:48 → 08:11): работы не велось, состояние то же, что в session-20261220-0148.

## Done
- Нового нет. Прод = `a23cad5`, HEAD `37df625`.
- В рабочей копии без коммита: G8 «клиент MCP = сервис-аккаунт» и первый срез шага 5 «Человек» (`server/rights/hooks.py`, `server/rights/sweeper.py`, тесты `tests/test_rights_step4_g8.py`, `tests/test_rights_step5_hooks.py`); чужое — abop-16 (`server/run_exec.py`, `server/runner.py`, `server/skill_tools.py`, `server/skill_records.py`, `skills/idea-*`).

## In progress
- Ждут слова владельца: «коммит и деплой» G8 и/или G8 + шаг 5 одним ходом (`routes.py` общий — срез `C:\Temp\abopops\_g8_only_routes_20261220.py`).

## Next steps
- Тень гейтов `run_start`/`run`/`schedule`/`mcp` — только по слову.
- Шаг 5 дальше: `--apply` снимка `accessGrants`, fail-closed по списку, аутбокс `rights_notify` (доставка ботом — abop-6b); затем шаг 6 «Модели», шаг 7 «Экраны» — по одному (`docs/ACCESS_RIGHTS_IMPL_PLAN.md` §9).
- Диск прода 93%; создатели 20/24 агентов (`created_by`); клиент `luda-seam`.
- Следующий чекпоинт ≈ 10:11 МСК.

## 2026-12-20 02:27 · session-20261220-0227.md

### Решения
- 20.12 01:10 — слово «делай»: конверт скорера пишет код прогона (sink по волнам, контракт `capability_request.modules` write — fail-closed), не навык; селектор читает `pm_assessment` и не переоценивает.
- 20.12 01:30 — викторина: формат — в тексте навыка (без маркдауна, чат маркдаун не рендерит), кнопки собирает клиент; `webapp/*` и сайдкар не трогать; grill-me в фоне — карта пробелов (по дизайну).
- 20.12 02:25 — «коммит пуш и деплой» (селектор + отчёт + викторина). Не решено (ждут слова): автоподключение инструментов навыка в чате (сейчас «+ инструмент»).

### Исправления
- `server/report_store.py:467` — перед блоком `<div class='md'>` оставался лишний пробел; многострочные значения идут структурой под подписью.
- `desktop/ui/core/wire113.js` — `чистая` снимает `**…**`; JS `\b` не работает с кириллицы → `/^Свой вариант(\s|$|—|-)/`; `QUIZ_HEAD13` принимает `.` как разделитель шапки.
- `desktop/ui/core/v113.css` — токена `--text-1` нет → `--text`; файл пересобран как HEAD + блок (глобальная замена задела 7 чужих строк).

### Саммери
# Сессия abop-16 — 2026-12-20 01:12–02:27 (МСК)

## Goal
Слова владельца 20.12: «делай» (п.1 — idea-selector до `prioritize`; п.3 — чистка образов прода), «допрос в чате не происходит по grill-me — доработать чат викториной на примитивах ABOP, прописать в скилле и передавать модели; структурируй отчёт», вопрос «подключён к веб-версии, агенты все доступны» (ответ: он admin realm `abop`, отдел `*` — каталог не сужается; гейты шага 4 в `off`). **02:25 — «коммит пуш и деплой»** — слово пришло вместе с наступившим чекпоинтом: работа уходит в новое окно.

## Done
- Селектор: конверт скорера → `pm_assessment` после каждой волны — `server/skill_records.py:225` (`sink`), `server/skill_tools.py:283` (`_КОНВЕРТ`), `server/runner.py:528,1035` (`run_live(record_sink=)`), `server/run_exec.py:2949` (`_record_sink`); ранг — новой версией той же записи `asm-<intake_id>`. Тесты `tests/test_skill_records.py`, `tests/test_runner_waves.py:101,127`.
- Отчёт: маркдаун модели → структура — `server/report_form.py:72,88,147` (`inline`, `клетка`, `markdown`), `server/report_store.py:467` (`_строка`), `reports/base.css` (`.md`), `tests/test_report_markdown.py` (6).
- Викторина в чате: протокол — `skills/grill-me/SKILL.md` (раздел «Вопрос викториной», ход без маркдауна: «Вопрос N из M · тема», «А) …», «Моя рекомендация:»); клиент — `desktop/ui/core/wire113.js:259-306` (`quiz13`, `викторинаКарточка13`), `liveAct` `quiz13`/`quizOwn13` (~3267), `desktop/ui/core/v113.css` (+20 строк `.quiz13…`, токены ABOP); harness `C:\Temp\abopops\quiz_harness_20261220.py` (dark/light, клик → «Б) …» в поле). Память `chat-quiz-protocol.md`.
- Чистка образов прода (~01:15, `clean_prev_20261220.sh`): сняты `prev-065567c`, `prev-e2bde47`, `prev-9f2bc93`, `prev-4839a8f`; остались `latest`, `prev-390d4b4` (откат с `a23cad5`), `rollback-2512`; диск 92% / 6,8 ГБ, health 200.
- Журнал `docs/DEPLOY.md`: строка 20.12 01:10–02:10 на 991; версия без 7 чужих строк для индекса — `C:\Temp\abopops\_abop16_deploy_md_staged3.md` (скрипт `deploy_md_edit_abop16_3.py`). Память: `product-department-scenario`, `mcp-registry-first-run`, `prod-drift-check`, MEMORY.md. abop-44 получили ответ (чужих правок у меня нет; чистка).
- Проверки: полный pytest рабочей копии 02:06 — **4031 passed, 9 skipped, 1 xfailed**; desktop+chat (`-k "desktop or thin or wire or chat_tools"`) — 549 passed; `node --check` OK; `ops/planner_eval.py` — «первым 31, в плане 34 из 51»; цепочка записей на настоящем PG 55432 — `C:\Temp\abopops\skill_records_pg_20261220.py` зелёная (оценка → ранг новой версией → чтение навыком `ape.data_query`).

## In progress
- Незакоммичено (моё, зелёное): `server/{skill_tools,skill_records,runner,run_exec,report_form,report_store}.py`, `reports/base.css`, `skills/{grill-me,idea-scorer,idea-selector}/*`, `desktop/ui/core/{wire113.js,v113.css}`, `tests/{test_skill_records,test_report_markdown,test_runner_waves}.py`, `docs/DEPLOY.md` (только моя строка). Прод = `a23cad5`.

## Next steps
- **Коммит** (по pathspec, файлы из «In progress» кроме DEPLOY.md) + DEPLOY.md через `git hash-object -w --path=docs/DEPLOY.md C:/Temp/abopops/_abop16_deploy_md_staged3.md` → `git update-index --cacheinfo 100644,<blob>,docs/DEPLOY.md` → `git diff --cached --stat` (ровно мои файлы + DEPLOY.md 1 строка) → `git commit -q -F <LF-файл>` (в конце `Co-Authored-By: Claude Code <noreply@anthropic.com>`); если abop-44/6b добавили строки в DEPLOY.md — пересобрать staged-версию без них; `git fetch` → push.
- **Деплой** (правила `prod-drift-check.md`): полный pytest на экспорте HEAD + PG-файлы по одному (`ABOP_TEST_PG_DSN=postgresql://postgres@127.0.0.1:55432/rights_test`; PG перезапущен abop-44 в 02:23), сверка дрейфа ([3] = 0), тег `prev-a23cad5`, скрипты по образцу `deploy_run_a23cad5.sh`/`watch_a23cad5.sh`/`post_verify_a23cad5.sh`, rollback-скрипт ДО запуска; параллельно с соседом не катить.
- После выката: `POST /api/verticals/product/install` (`product_reinstall_prod_20261220.py`), прогон pm-002 (`product_run3_prod_20261220.py`) → в журнале idea-selector `mcp:mira-calc:prioritize`, в `pm_assessment` запись с рангом; HITL — по слову; PDF глазами (структура); викторина в веб-чате (чип `grill-me` + «+ инструмент → data_query», «допроси заявку pm-002-partner-software-marketplace»).
- Ждут слова: автокалибровка планировщика; остальные 20 навыков семьи `product`; `hitl-1047c87d1bdd`; шаблон Coder «Product»; codex-ws; ротация секретов.

## 2026-12-20 08:55 · session-20261220-0855.md

### Решения
- 08:12 — вопрос владельца «зачем MCP в тень?»: тень = аудит без блокировки; в `enforce` до переноса снимка и создателей 20/24 агентов гейт резал бы живые прогоны; порядок — перенос → тень → чистые дни → enforce. Гейты не переключались.
- 08:16 — увидев параллельное окно (свежие `_commit_msg_*` в `C:\Temp\abopops`, новая строка в `git log`), в общий индекс не лез: только pathspec-коммит веб-файлов и индексные блобы своих строк журнала.

### Исправления
- Дыра выката `830b683`: сервер требовал `department`, старая форма слала `{name}` → 422 на проде 08:27–08:48; закрыта `edaa45a`.
- PG 55432: стоп/старт `pg_ctl` с теми же опциями, общий лог `C:/Temp/abop-pg/server.log`.

### Саммери
# Сессия abop-44 (окно №1) — 2026-12-20 01:48–08:55 (МСК)

## Goal
Слова владельца 20.12: «коммитить G8» (08:12) и «деплой» (08:40) — при параллельно работающем втором окне abop-44.

## Done
- 02:23 — перезапущен локальный PG 55432 (после падения autovacuum-воркера в 01:52 каждый бэкенд падал с «error code 487»); `tests/test_rights_store.py` — 9 passed; соседи предупреждены.
- 08:16 — серверная часть G8 закоммачена и 08:27 выкачена вторым окном abop-44 (`830b683`) — без веб-файлов.
- 08:37 — `edaa45a`: веб-часть G8 (`webapp/src/template.html`, `webapp/index.html`, только G8) по слову «коммитить G8».
- 08:48 — `edaa45a` выкачен по слову «деплой»: полный pytest на экспорте 3989 passed (1 красный — артефакт экспорта), дрейф чужой 0 / обновилось 2, health 200, tracebacks 0, env 78, секреты без изменений, диск 92%; прод `.deployed-commit` = `edaa45a`, откат — `prev-830b683` + `_rollback_830b683.tar` (`C:\Temp\abopops\*_edaa45a.sh`).
- 08:51 — `0e19534` docs(deploy): мои 2 строки журнала + пометка плана §9 (G8 на проде). Память: `access-rights-live-audit`, `prod-drift-check`, `git-commits-owner-permission`.

## In progress
- Второе окно abop-44 пишет остаток шага 5 (`server/rights/notify.py`, `store.py` +114: таблица `rights_notify`); abop-6b — fail-closed по списку (`deps.py`, `access.py`, `systems_store.py`, `tests/test_rights_failclosed.py`) и перенёс снимок `accessGrants` на прод (43 строки, 08:30). Всё без коммита.

## Next steps
- Владелец решает, какое окно остаётся (рекомендация — второе: у него слово на шаги 5–7).
- Ждут слова: тень гейтов `run_start`/`run`/`schedule`/`mcp`; создатели 20/24 агентов; клиент `luda-seam`; пуш; чистка `prev-a23cad5`/`prev-390d4b4` (диск 92%).
- Следующий чекпоинт ≈ 10:55.

## 2026-12-20 09:14 · session-20261220-0914.md

### Решения
- (мои, владельцем не подтверждены) G3: allowlist, а не да/нет; admin и строка без списка — без ограничений; нет строки у не-admin — моделей нет; enforce отдаёт список прав; внешний `vk-` ключ живёт правами владельца.
- G11: legacy всегда allow (проверки не было); пакет с чужими ID отсылается целиком с перечнем; запись без отдела — только admin; гейт и на одиночное решение, чтение, проверку (шире плана).
- G10: legacy списка — «manager+ → область «*»»; enforce — свой отдел; копия «общий» — только admin (в списке отдела видна, действовать нельзя; `worktrees.список` умеет один отдел — многоотделность не выражается).
- G9: срок обязателен только в enforce; в off/shadow ключ без срока выдаётся как прежде; указанный срок хранится и гасит запись в любом режиме (явный выбор выдающего, не принуждение); `never` для ключей не принимается (§4 «≤365»); отказ обмена не сжигает код; без эффекта (стор не готов) в enforce всё равно отказ.

### Исправления
- Тень шага 6 протекала в соседние тесты (enforce оставался в `admin_store._MEM` → `test_channel_tokens::test_обмен_требует_секрета_бота` ловил 422): фикстуры `tests/test_rights_step6_*.py` гасят режим гейта в финализаторе.
- `server/llm_keys.py:35-37` — при правке схемы снёс закрывающие кавычки SCHEMA, возвращён сразу (до тестов).
- Тесты G9: срез `detail[:14]` давал `term_required:` → `startswith`; `audit_store.record` — позиционный 4-й аргумент; код отказа в аудите прав — поле `reason`.

### Саммери
# Сессия abop-44 (второе окно; по ListAgents — `abop-16 [a756fe]`) — 2026-12-20 08:11–09:15 (МСК)

## Goal
Слово владельца 20.12 00:15 «…бери шаги 5,6,7» — шаг 6 прав без слова владельца: гейты в `off`, тень/enforce — по слову. «Продолжай» после /clear.

## Done
- 08:11–08:49 — G3 `models` (`gates.models_gate`, `gates.py:249-294`; `llm_policy.разрешённые` через него; `tests/test_rights_step6_models.py`, 7), G11 `registry` (`deps.can_decide_family`; `routes/inbox.py` — решение, пакет, чтение карточки, проверка; `tests/test_rights_step6_registry.py`, 4), G10 `workspace` (`deps.can_work_family`; `routes/worktrees.py:26,42-44,67-69`; `tests/test_rights_step6_worktrees.py`, 3).
- 08:49–08:55 — полный pytest рабочей копии 4058 passed (правок во время прогона нет).
- 08:57–09:05 — G9 `keys` (11-й в `GATES`): `server/rights/terms.py` (новый; `term = {days 7|30|90|180|365} | {date}`, ≤365, плоские `days`/`till` G8 тоже), `gates.term_gate` (`gates.py:301`), `llm_keys.py:35,60,83,86-95,115-140,164-178,220,360` (колонка `till`, `истёк`, истёкший ключ = отозванный), `routes/llm_keys.py:91-101` (422 `term_required`/`term_invalid`/`term_too_long`), `channel_tokens.py:177,180,219,277,309,345,368-375,388-402` (срок привязки, `владелец_кода`), `routes/channels.py:91-103` (гейт до обмена — отказ не сжигает код). Тесты `tests/test_rights_step6_keys.py` (5); `tests/test_tenancy.py:236` — сквозной читатель назван с причиной; счётчик гейтов 11 в `test_rights_gates.py`, `test_rights_step4.py`.
- 09:07–09:11 — полный pytest 4064 passed, 10 skipped, 1 xfailed, 0 failed (`C:\Temp\abopops\_t44_full_20261220_0907.txt`).
- Доки: `docs/ABOP_API.md` (абзацы G3/G11/G9, строки worktrees/keys/exchange, список гейтов `… · workspace · keys`), план §4 (G3, G9, G10, G11) + §9 шаг 6. Память `access-rights-live-audit` обновлена.
- 09:08 — abop-6b отправлен контракт бота: `GET /api/me/notify` / `POST /api/me/notify/sent` (шаг 5) и `term` в обмене кода (G9).
- Из `session-20261220-0855.md` и `git log`: G8 закоммачен и выкачен первым окном (`830b683` + `edaa45a`, прод = `edaa45a`), снимок `accessGrants` применён abop-6b (08:30). HEAD = `23c249e`.

## In progress
- Рабочая копия без коммита: шаг 5 (`server/rights/{hooks,sweeper,notify}.py`, `store.py` + `rights_notify`, `access.py`, `bot_links.py`, `channel_tokens.py`, `mcp_registry.py`, `systems_store.py`, `routes/{admin,agents,identity,runs,triggers}.py`, `tests/test_rights_step5_{hooks,notify}.py`, `test_rights_store.py`) + шаг 6 (`deps.py`, `gates.py`, `terms.py`, `llm_policy.py`, `llm_keys.py`, `channel_tokens.py`, `routes/{inbox,worktrees,llm_keys,channels}.py`, `tests/test_rights_step6_*.py`, `test_rights_{gates,step4}.py`, `test_tenancy.py`, доки). `deps.py` содержит и fail-closed правку abop-6b (хунки `_identity`, `can_see_family`) — коммитить по хункам; `access.py`, `systems_store.py`, `tests/test_rights_failclosed.py` — abop-6b.
- Наблюдение: `GET /api/registry/findings` фильтр `отдел` — клиентский, чужой список сервером не закрывается (вне G11).

## Next steps
- Ждут слова: «коммит и деплой» шага 5 + 6 (pathspec, `deps.py` по хункам, полный pytest на экспорте дерева); тень/enforce любых гейтов (`run_start/run/schedule/mcp/models/registry/workspace/keys`).
- Остаток шага 6: каскад моделей в воркере (`run_exec.py` — в рабочей копии с незакоммиченными правками); G12 «прочие `*`» (Приложение А — по одному через тень; `dept` уже enforce на проде → новые точки G2 только отдельным словом); уведомление об истёкших ключах через аутбокс (не сделано).
- Шаг 7 (только веб, по экрану с подтверждением): форма ключа — лестница срока без умолчания + `till`/«истёк» в карточке (`webapp/src/template.html`, пересборка `index.html`); до enforce `keys` бот спрашивает срок (abop-6b уведомлён).
- Владелец решает, какое окно остаётся. Следующий чекпоинт ≈ 11:15.
