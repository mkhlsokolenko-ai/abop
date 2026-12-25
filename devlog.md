# Devlog — abop


> (Записи старше перенесены в devlog-archive.md)

- Выкат 22:24:07 МСК: конверт `_deploy_12f452a.tar` md5 `4b00d4c8…` (8 замен + 1 новый), контейнер пересоздан (StartedAt `2026-12-20T19:24:07.343807671Z`, ~30 с), образ `7cc467738cc7`; health 200, restarts 0, md5 хост = контейнер по 9 файлам, `/api/modules/*` = 67, env 78, md5 секретов без изменений, tracebacks 0, диск 79 %, `.deployed-commit` = `12f452a`; в прод-PG таблицы и индексы стора на месте; живьём под владельцем `after_12f452a_check.py` — 14/14.
- Журнал `docs/DEPLOY.md` + devlog — коммит `f892292` (HEAD; origin/main `36948ad`, push не делал). Откат: тег `prev-a421212` + `/opt/abop/_rollback_a421212.tar` (снимает и `desktop_state_store.py`).
- Соседи предупреждены до выката, отбой дан (abop-6b принял, базу следующего конверта `_deploy_12f452a.tar` записал). Память: `prod-drift-check.md`, `thin-client-web-mode-testing.md`; MEMORY.md сжат по требованию хука (28,7 → 20,8 КБ, вырезанное перенесено в тематические файлы).

## In progress
- Ничего не идёт: на проде очередь пуста, выкат завершён. Пункт 3 — не начат, ждёт подтверждения модели владельцем.
- Чужой WIP в рабочей копии (не трогать): `server/skill_tools.py` (abop-16, ждёт слова), `server/chat_tools.py`, `server/clients.py`, `server/runner.py`.

## Next steps
- Пункт 3 — по подтверждению: `GET /api/me/workspace` (`server/routes/families.py:257`) — список мест + личный выбор; админ — все отделы; отделы — из личных строк прав с `dept`; `desktop/ui/core/app.js:364–477` (кнопка в рейле всегда, при <2 отделах не активна, переключение = `включитьПредставление`), витрина `modules/verticals/panel.js` (убрать «Сделать активной», «Установить»/«Нулевой прогон» → подсказка с адресом); тесты `test_workspace.py`, `test_desktop_verticals_ui.py:100, 272`; перед правкой `desktop/ui` предупредить abop-16.
- Push — по слову (HEAD `f892292`, origin/main `36948ad`). Следующий конверт — от `_deploy_12f452a.tar`, old StartedAt `2026-12-20T19:24:07.343807671Z`. HITL-pdf — по слову.

## 2026-12-21 04:19 · session-20261221-0419.md

### Решения
- Новых решений нет. Действует слово владельца 20.12 22:13 «коммит и деплой» (исполнено); пункт 3 и push — только по слову.

### Исправления
- Новых исправлений нет. Прошлого окна: три ошибки проверочного скрипта живой проверки (md5 компонентов через `webapp.build._decode`/`_names`; аноним на настройках совместимого слоя — 501; id отдела — `items[].id`).

### Саммери
# Сессия abop-44 — 2026-12-20 22:32 → 2026-12-21 04:19: после выката 12f452a — только координация, новой работы нет

## Goal
- Слово владельца 20.12 22:13 «коммит и деплой» исполнено в прошлом окне (итоги — `claude-sessions/session-20261220-2232.md`): пункты 1, 2, 4 закоммичены `12f452a`, прод = `12f452a` с 20.12 22:24:07. Это окно — приём сообщений abop-16, пункт 3 (переключение отделов в рейле тонкого клиента) не начат: ждёт подтверждения модели владельцем.

## Done
- (20.12) Коммит `12f452a`, ворота (4172 passed с настоящей PG, `_startup()`, путь обновления 78 → 80 таблиц), выкат, живая проверка 14/14, журнальный коммит `f892292`, откат `prev-a421212` + `_rollback_a421212.tar` — детали и file:line в `session-20261220-2232.md`.
- (20.12 22:3x) MEMORY.md сжат по требованию хука: 28,7 → 20,8 КБ (14,5 тыс. символов); вырезанные детали пяти длинных строк перенесены в `product-department-scenario.md`, `mcp-registry-first-run.md`, `access-rights-live-audit.md`, `prod-drift-check.md`, `thin-client-web-mode-testing.md` (скрипт `C:\Temp\abopops\_mem_compact_20261220.py`). В строке прода: HEAD `f892292`, следующий конверт от `_deploy_12f452a.tar`.
- (20.12 ~23:00) Принял от abop-16 два факта и ответил (SendMessage): (1) на проде применена настройка «Прогон» — PG `admin_store` runLimits max_tokens 16000 / free 32000 / template 32000 (слово владельца в его окне, аудит id 2948) — настройка, не дрейф кода; (2) его конверт строится от `_deploy_12f452a.tar` (old StartedAt `2026-12-20T19:24:07.343807671Z`), новая таблица `web_chat_attachment` → на старте 81; мои файлы не трогает. Передал ему: экспорт `C:/Temp/abopops/_head_tree_12f452a` не удаляю до его отбоя (для его `upgrade_check` fresh), с моей стороны параллельного pytest не будет.
- abop-16 запустил предварительные ворота (~5–7 мин, до ~23:20 20.12; pytest с PG на экспорте HEAD + оверлей его файлов в `_head_tree_16pre`, `_startup()` на `abop16_startup`, `upgrade_check` fresh `12f452a` → keep). Отбоя о воротах в это окно не пришло; его конверт не закоммичен (HEAD `f892292` на 04:19 21.12).

## In progress
- У меня ничего не идёт: ни кода, ни прогонов, ни ворот. Прод с 20.12 22:24 не трогал; по последним данным прод = `12f452a` (образ `7cc467738cc7`), сверки после 22:28 не делал.
- Чужой WIP в рабочей копии — конверт abop-16 (ждёт слова владельца; не трогать): `desktop/ui/core/wire113.js`, `docs/{ABOP_API,DEPLOY,LIMITY_PROGONA}.md`, руководство администратора HTML+PDF, `server/{chat_tools,clients,doclink}.py`, `server/routes/{chat,desktop_chat,desktop_compat,skills}.py`, `server/web_api.py`, `server/runner.py`, `skills/grill-me/SKILL.md`, новые `server/chat_attachments_store.py`, `tests/test_chat_attachments_web.py`; `server/skill_tools.py` — его хинт `data_query`, в конверт не входит. `devlog.md` — записи хука, коммитятся с его журналом.

## Next steps
- Пункт 3 — по подтверждению модели владельцем: `GET /api/me/workspace` (`server/routes/families.py:257`) — список мест + личный выбор; админ — все отделы; отделы из личных строк прав с `dept`; `desktop/ui/core/app.js:364–477` (кнопка в рейле всегда, при <2 отделах не активна, переключение = `включитьПредставление`), витрина `modules/verticals/panel.js` (убрать «Сделать активной», «Установить»/«Нулевой прогон» → подсказка с адресом); тесты `test_workspace.py`, `test_desktop_verticals_ui.py:100, 272`. До правки: предупредить abop-16 (его конверт меняет `desktop_compat.py`, `desktop_chat.py`, `wire113.js` — он ждёт предупреждения) и дождаться его отбоя.
- Push — по слову (HEAD `f892292`, origin/main `36948ad`). HITL-pdf — по слову. Следующий конверт (abop-16) — от `_deploy_12f452a.tar`; после его выката сверить `.deployed-commit` и StartedAt перед любой работой с продом. Локально держать `_head_tree_12f452a`, `_deploy_12f452a.tar` до отбоя abop-16.

## 2026-12-21 09:09 · session-20261221-0909.md

### Решения
- 2026-12-20 22:1x — слово владельца «кобинируем сразу все кроме D и E»: A + B + C (D, E отклонены); A применён на проде сразу (настройка, не код), B/C — кодом, ждут слова.
- 2026-12-20 22:1x — grill-me активировать словом вызова (`chat_triggers` в frontmatter навыка), а не автовыбором/автоподключением инструментов: при «Автовыборе» вопрос об оценке уходил в подбор агента; формат общий для любых «вопросных» навыков.
- 2026-12-20 22:3x — диагноз вложений: не хранение PG (`use_cache=False` при непустом контексте, карточки привязаны к нити через `meta.run_agent.run_id`), а 501 «только в приложении» в вебе + передача второму агенту одного черновика; лечится стором вложений в PG + `handover_run_id`, id прогона не меняем.

### Исправления
- `server/chat_tools.py:344–352` — `\s*` после `chat_triggers:` съедал перевод строки, YAML-список читался как «- пункт» → `[ \t]*` (поймано тестом).
- `server/clients.py:307` — пустой content не по длине подписывался «reasoning исчерпал», событие каскада в `chat()` писало исходный бюджет, в `chat_stream` — конечный → единая `_причина_пустого`.
- `server/routes/desktop_chat.py`, `server/doclink.py` — docx по ссылке разбирается stdlib (`текст_docx`), тесты в `tests/test_chat_attachments_web.py`.
- `C:\Temp\abopops\startup_full_abop16.py` — принимает корень дерева ворот (аргумент), по умолчанию рабочая копия.

### Саммери
# Сессия abop-16 — 2026-12-20 22:12 → 2026-12-21 09:10: слова «кобинируем сразу все кроме D и E… навык грилл-ме не приходит в чат викториной» и «…возвращает прошлый прогон… не работает передача другому агенту» — A+B+C, grill-me по слову, вложения и передача; всё без коммита

## Goal
- Исполнить два слова владельца 20.12 22:1x–22:3x: (1) снять ограничения на «размышления» reasoning-моделей — A + B + C (D и E — не делаем) и активировать grill-me викториной в чате; (2) починить вложение нового файла и «Передать агенту» (карточка «ещё») — владелец подозревал хранение PG без id прогона. Коммит/выкат — только по слову.

## Done
- A (на проде, 20.12 22:35): Настройки → Прогон `runLimits` max_tokens 16000 / free 32000 / template 32000 (аудит `admin.run_limits` id 2948; `C:\Temp\abopops\runlimits_abc_prod_20261220.py --go`).
- B: `server/runner.py` — поле `tool_max_tokens` в `LIMIT_FIELDS` (400…32000), `default_limits`, `run_live` → `tool_loop(max_tokens=int(_lim["tool_max_tokens"]))` (~854–857); умолчание — `skill_tools.TOOL_MAX_TOKENS`.
- C: `server/clients.py:297` `_бюджет_эскалация` (×4, потолок 32000), `:307` `_причина_пустого`; `chat()` ~454–466 и `chat_stream()` ~684–686: пустой content + `finish_reason=length` → повтор той же модели с бюджетом ×4 (`llm.reasoning_escalation`, метрика `abop_llm_reasoning_escalation_total`), каскад (`llm.cascade_fallback`, `error="empty content: …"`) — только после второго пустого.
- grill-me по слову: `skills/grill-me/SKILL.md` `chat_triggers: ["grill me", "grill-me", "прожар", "допроси", "стресс-тест заявки"]`; `server/chat_tools.py:331` `слова_вызова`, `:357` `навыки_по_слову` (ABAC семей); `server/routes/chat.py:187`, `server/routes/desktop_compat.py:368` (слово → состав нити), `:610–627` `triggers`, `server/routes/skills.py:63` `chat_triggers`; клиент `desktop/ui/core/wire113.js:1977` `liveSkillByWord13` (по слову — не в подбор агента).
- Вложения/передача в вебе: стор `server/chat_attachments_store.py` (PG `web_chat_attachment`, таблиц 80 → 81; docx stdlib), инициализация `server/web_api.py:646`, `server/doclink.py:125`; фасады `server/routes/desktop_chat.py:157–173` `attach-file`/`attach`, `:207–226` `handover_run_id` → блок «РЕЗУЛЬТАТ ПРОГОНА №…» (≤12000, данные, не инструкции), `:329`; `server/routes/desktop_compat.py:277–289`, `:341–388` (вложения в контекст `run-agent`/`send-stream`/`send`), `files`/`DELETE files/{id}`; `raw` — только в приложении; клиент `wire113.js:2514`, `:3806–3925`, `:4177–4206`.
- Тесты (62 passed с `ABOP_TEST_PG_DSN`): `tests/test_chat_attachments_web.py` (13), `tests/test_llm_empty_content.py` (9), `tests/test_run_limits.py` (+2 → 15), `tests/test_chat_tools.py` (+5 → 25).
- Доки: `docs/LIMITY_PROGONA.md`, `docs/ABOP_API.md`, `docs/DEPLOY.md` (строка журнала + пункт «Reasoning-модель вернула пустой content»), `docs/guide/RUKOVODSTVO_ADMINISTRATORA.html` (§11.1 «Двенадцать полей», `chat_triggers`) + PDF. Память: `product-department-scenario`, `llm-route-abop`, `chat-quiz-protocol`, `thin-client-web-mode-testing`, `prod-drift-check`, `MEMORY.md`.
- Координация: abop-44 уведомлён (A на проде — настройка PG, не дрейф; состав конверта, новая таблица → 81), возражений нет, параллельных ворот не держит; его `C:/Temp/abopops/_head_tree_12f452a` — база fresh для моего `upgrade_check`.

## In progress
- Предварительные ворота без слова (`C:\Temp\abopops\_gate16_pre.sh`, фоновая задача; логи `_gate16_pre.out`, `_gate16_pre.full.log`): экспорт HEAD `f892292` + оверлей 22 моих файлов → `C:/Temp/abopops/_head_tree_16pre`; полный pytest с PG (`rights_test`) — на 09:09 47 % (машина спит между шагами, часы рваные); далее `_startup()` на `abop16_startup` и `upgrade_check` fresh `12f452a` → keep. Красное — править сразу.

## Next steps
- Дождаться ворот, доложить владельцу; по слову: коммит по pathspec (22 файла без `devlog.md`; перед ним `git diff --cached --stat`) → ворота на экспорте коммита → конверт от `_deploy_12f452a.tar` (old StartedAt `2026-12-20T19:24:07.343807671Z`, откат `prev-a421212`) → выкат → на проде: викторина по слову «прожарь меня», вложение, передача, повтор «Экономиста» с лимитами A/B.
- Человеку сейчас: grill-me в чате — чип «Grill Me» (по слову — после выката); A уже действует на проде.
- Ждут отдельного слова: пуш (HEAD `f892292`, origin/main `36948ad`), 10 HITL-pdf, 220 записей `ref_fx_rate`, семантика `cogs_monthly`, бокс qwen3, Планировщик ИИ-инфры (`C:\Temp\abopops\infra_planner_brief.md`).

## 2026-12-21 09:52 · session-20261221-0952.md

### Решения
- Слово «коммит и деплой» пришло в два окна (abop-16 09:16, abop-44 09:21) — исполняет автор конверта, второй сеанс не дублирует; abop-44 остановлен.
- Коммит по pathspec забирает рабочую копию целиком — перед ним сверять блобы общих файлов со своей последней копией (правки abop-6b в `wire113.js` в `ac64a71` не попали — проверено).
- abop-6b выкатил `dbe7cf1` поверх `ac64a71` (слово владельца «выкатывай сразу после abop-16»); прод = `dbe7cf1`, мои файлы целы (md5, 71 маршрут, tracebacks 0).
- Пуш — отдельным словом; HEAD `c579a8b`, origin/main `f892292`.

### Исправления
- Снимок маршрутов: `test_routes_inventory.py::test_поверхность_не_изменилась` красный на предварительных воротах (4 новые ручки) → `tests/fixtures/routes.json` пересобран `C:\Temp\abopops\routes_snapshot_16.py --go` (538 → 542; порядок (метод, путь), 2 исторические строки нормализованы).
- Проверка в контейнере: `from cli import ape` без `/app/cli` в PYTHONPATH падает, `слова_вызова` глотает ошибку → exec с `-e PYTHONPATH=/app:/app/cli`. Дефект устойчивости `слова_вызова` отмечен, не правил.

### Саммери
# Сессия abop-16 — 2026-12-21 09:52

## Goal
Слово владельца «коммит и деплой» (21.12 09:16) по конверту A+B+C (reasoning-лимиты), grill-me по слову вызова, вложения чата и «Передать агенту» (продуктовая вертикальлиния, `verticals/product`).

## Done
- Коммит `ac64a71` (23 файла по pathspec, 1244+/87−): `server/clients.py`, `server/runner.py` (B: `tool_max_tokens` в `LIMIT_FIELDS`, C: `_бюджет_эскалация`), `server/chat_tools.py` (`слова_вызова`, `навыки_по_слову`), `skills/grill-me/SKILL.md` (`chat_triggers`), `server/chat_attachments_store.py` (новый, PG `web_chat_attachment`), ручки `server/routes/chat.py` (`attach-file`/`attach`/`files`/`DELETE files/{id}`, `handover_run_id`), `desktop/ui/core/wire113.js`, доки (`ABOP_API.md`, `LIMITY_PROGONA.md`, руководство администратора), `tests/fixtures/routes.json` (538 → 542), тесты (`test_chat_tools.py`, `test_llm_empty_content.py` 9, `test_run_limits.py`, `test_chat_attachments_web.py`).
- Ворота на экспорте коммита (`C:\Temp\abopops\_gate16_ac64a71.sh`): build check ok, pytest 4199 passed / 12 skipped / 1 xfailed, `_startup()` error=None ×2 (81 таблица), upgrade `12f452a` fresh (80) → `ac64a71` keep (81).
- Выкат `ac64a71` на прод 09:32:15–09:33:08 МСК (StartedAt `2026-12-21T06:32:57.36695928Z`, образ `7cabd518a566`): тар `_deploy_ac64a71.tar` md5 `1156353f…` залит за 9 с, откат `prev-12f452a` + `_rollback_12f452a.tar`; md5 хост = контейнер = git (15 файлов), 71 маршрут `/api/modules/*`, health 200, env 78, tracebacks 0. Проверка в контейнере чтением: 5 слов вызова grill-me, `tool_max_tokens` 400…32000 (в `runLimits` прода не задан → 2000), эскалация ×4 сработала живьём (2000 → 8000 через 31 с), `runLimits` 16000/32000/32000, таблица вложений есть.
- Журнальный коммит `c579a8b` (`docs/DEPLOY.md` +1 строка через `stage_deploy_line.py`, без pathspec). Память обновлена (5 файлов + `MEMORY.md`), соседи уведомлены.

## In progress
Ничего; рабочая копия чиста, ждёт слова владельца.

## Next steps
- По слову: push (HEAD `c579a8b`); повтор «Экономиста» с лимитами A/B (образец `C:\Temp\abopops\product_run12_economist_prod_20261220.py`); поднять `tool_max_tokens` на проде до 8000 (Настройки → Прогон).
- Владельцу руками в браузере: «прожарь меня» / «grill me» / «допроси» → карточка «Вопрос 1 из M»; вложение файла в чат; «Передать агенту» через карточку «ещё».
- Без слова не трогать: 10 HITL-pdf, 220 записей `ref_fx_rate`, `cogs_monthly`, бокс qwen3, Планировщик ИИ-инфры (`C:\Temp\abopops\infra_planner_brief.md`), чистка тегов/таров на проде (тегов `prev-*` 8, таров 15).

## 2026-12-21 10:30 · session-20261221-1030.md

### Решения
- (21.12 10:13, по слову 09:50) Гейты прав `off → shadow` — «Тень до принуждения»; enforce этих восьми не раньше 28.12 при чистой тени и по слову, откат `{"mode":"off"}`. `system` остаётся только тенью: код `SHADOW_ONLY` («до шага 4») не пускает в enforce, хотя шаг 4 на проде — снимать по слову владельца.
- (21.12 ~10:20, рабочая копия) D1 закрыт по мокапу как **умолчание**: «сузить» — ограничение, не выдача → без срока и основания. Владелец может отменить. Отклонено: требовать срок и на сужение (жилое поведение шторки), «запретить со сроком» вместо сужения.
- Деплой трёх коммитов не делался — код уже на проде (`dbe7cf1`), два старших коммита журнальные.

### Исправления
- `tests/test_workspace.py::test_личный_выбор_места` — 409 на чужом месте без эффекта: в тесте `gates.effect` → `depts=["credit"]`.
- `tests/test_desktop_mockup_shell.py::test_ика_403_вслух` — дедуп тоста 403 переведён на семью места (`liveIkaWarn13.has(fam)`).
- D1-тест: менеджер получал 403 «выше потолка» — отдел с `narrow` без строки org даёт пустое наследство; в тест добавлена строка org `allow` (как на проде из снимка).
- `tests/test_chat_attachments_web.py` (abop-16) не собирался без `sys.path` для `cli/` — передано ему, он исправил (13 passed).

### Саммери
# Сессия abop-44 — 2026-12-21 04:19 → 10:30: пункты 1 и 3 плана исполнены, пункт 2 (права, D1) — по умолчанию; всё в рабочей копии, ждёт слова на коммит

## Goal
- Слово владельца 21.12 09:50 «пуш и деплой 3-х коммитов, отчистка диска, затем по плану Пункт 1 и 3 - переключение, пункт 2 - права». Пункт 1 = переключение рабочих мест в рейле тонкого клиента, 3 = гейты прав `off → shadow` (enforce — после 7 чистых дней, по слову), 2 = права (вопрос D1 шторки «Права агента»).

## Done
- (04:25) `git push origin main`: `36948ad..f892292`, `origin/main` = `f892292` (журнальные коммиты). Деплой трёх коммитов не понадобился: код `bf5846f`/`c579a8b` — только журналы, прод = `dbe7cf1` с 09:43 (выкат abop-6b), `.deployed-commit` сверен.
- (~09:30) Чистка диска прода: 79 → 77 % (образы-слои старых конвертов); ~31 ГБ образов можно вернуть ещё — только по слову. Локально C: 93 %.
- **Пункт 1** (модель одобрена владельцем 20.12, `session-20261220-2115.md:26`): `server/routes/families.py:260–336` — `GET /api/me/workspace` отдаёт `отделы` (JWT ∪ отделы строк прав с `dept`; admin — весь реестр), `отдел` = личный выбор (`prefs_store` ключ `abop113.dept`), `название`, `профиль`, `полный_рейл`; `POST /api/me/workspace {отдел}` → 409 чужое. Прокси тонкого клиента `desktop/sidecar/app.py:434`. Живой рейл — `desktop/ui/core/wire113.js:603–640` (`МЕСТО13`, `loadМесто13`, `семьяМеста13()` вместо `ДЕПТ_СЕМЬЯ[dept]`, окно мест, чип в шапке `patchHeader13`, перехват `departments`/`место13:*` в `liveAct`, `:3632`). Резерв-витрина `modules/verticals/panel.js` — только «Точка отсчёта» + адрес настроек. Тесты: `tests/test_workspace.py` (+3), `tests/test_desktop_mockup_shell.py` (+1, правка `test_ика_403_вслух`), `tests/test_desktop_verticals_ui.py` (2 правки), `tests/fixtures/routes.json` (+POST). Доки: `docs/ABOP_API.md:734–735`, `docs/ТОНКИЙ_КЛИЕНТ_ДЕЙСТВИЯ_И_НАСТРОЙКИ.md:113`. Проверка TestClient с `_startup()`: admin видит 12 семей, выбор persists, 409 чужое, сброс.
- **Пункт 3**: 21.12 10:13:46–48 МСК гейты `run_start`, `run`, `schedule`, `mcp`, `models`, `registry`, `workspace`, `keys` → `shadow` как владелец (`POST /api/rights/gates/{имя}`, аудит `gate_switch`; скрипт `C:\Temp\abopops\gates_shadow_20261221.py`, вывод `_gates44_{dry,apply}.txt`). После: 11 гейтов shadow/enforce, расхождений 0, health 200, StartedAt `2026-12-21T06:43:51Z`, рестартов 0.
- **Пункт 2 (D1)**: мокап (`docs/ABOP_V7_ACCESS_MOCKUP.html:4161,4203`) — «сузить» и наследование без срока; живая шторка требовала срок на любую строку «вкл». Сделано по мокапу: `server/rights/routes.py:686–704` — `action == "narrow"` (`models` с непустым `seg` ⊂ каталога) → `till=None, never=True`, основание не требуется (в журнал — «сужение: пересечение со списком выше»), заметка «сужено: …»; всякая выдача — срок и основание как раньше. Шторка `webapp/src/components/Rights.dc.html`: `_narrow()` `:551`, `_need` не требует срок у сужения, `_rows` не шлёт срок, `chip()` `:583` у наследующей строки делает черновик «вкл · список» (все чипы возвращены — черновик снимается), чипы моделей у `inh`-строки для admin/manager `:835`, статус «сузить · N из M» / «сужено · …» `:820`, без кнопки срока, `save()` `:606` не требует основание. Тесты `tests/test_rights_routes.py:230`, `tests/test_rights_web_screen.py:56`; `webapp/index.html` пересобран (build/check ok). Доки: `docs/ABOP_API.md:840`, `docs/ACCESS_RIGHTS_IMPL_PLAN.md:342`, `docs/DEPLOY.md:997`.
- Суммарно 176 passed (права, workspace, mockup shell, verticals, inventory, compat, sidecar routes, prefs, gates, resolver).

## In progress
- У меня ничего не идёт: ни прогонов, ни ворот, ни выката. Прод не трогал после 10:14 (только гейты через admin-ручку).
- Окно abop-16 (слово владельца 10:24 «делай коммит и деплой, согласуй выкат с соседями»): коммит маскота ~10:40, ворота 10:40–10:55, выкат ~11:00–11:05; я ответил «ок», полный pytest в это окно не запускаю, конверт не качу. Его pathspec не берёт мои файлы; `webapp/index.html` он соберёт из HEAD src + свой `template.html` — мою сборку с `Rights.dc.html` заменит, пересоберу после его коммита. После его выката прод = его хеш, md5 конверта и old StartedAt жду от него.

## Next steps
- Отчёт владельцу (пункты 1–3, чистка, «деплой не нужен», D1 как умолчание, `system` SHADOW_ONLY).
- Коммит пунктов 1 и 2 — только по слову владельца мне (файлы: `server/routes/families.py`, `server/prefs_store.py`, `desktop/sidecar/app.py`, `desktop/ui/core/wire113.js`, `desktop/ui/modules/verticals/panel.js`, `server/rights/routes.py`, `webapp/src/components/Rights.dc.html`, `webapp/index.html`, тесты и доки выше). Перед выкатом: полный pytest на экспорте HEAD с `ABOP_TEST_PG_DSN`, конверт от `_deploy_<хеш abop-16>.tar`.
- Известное ограничение пункта 1: `начальный_экран` профиля места в живом рейле не читается (только в спящем `app.js`); гость видит чип мокапа. Enforce гейтов — ≥ 28.12 по слову. HITL-pdf — по слову.

## 2026-12-21 10:48 · session-20261221-1048.md

### Решения
- (21.12 10:15) Знак ABOP — растр-маскот, один файл; веб вшивает байты `data:` (бандл самодостаточен). Отклонено: трассировка в SVG, общий файл через `/desktop-ui`. Не тронуто до слова: заставка веба `__bundler_thumbnail`, герой и `apeMascot`, иконка окна/трея.
- (21.12 10:24) Наложение цвета «маячка» на антенну маскота не делаем (слово «нет не надо»); `--beacon` в `brandMark` остаётся без потребителя.
- Окно выката 10:40–11:05 согласовано с abop-44 и abop-6b, старт ровно в 10:40; отбой дан 10:44.

### Исправления
- Испорченный PNG в первом коммите (`ba98453`): `desktop/ui/** text eol=lf` перекрывал `*.png binary`, байты `0D 0A` резались при `git add` → правило `.gitattributes:27`, `git rm --cached` + `git add`, amend → `879e92a`; блоб HEAD = файл (md5 сверен).
- `tests/test_chat_attachments_web.py` в одиночном прогоне падал на `import checks` → вставка `cli/` в sys.path (ранние по сборке тесты кладут его только в полном прогоне).
- `test_знак_совпадает_с_вебом` переписан с кусков SVG на сверку байтов PNG.

### Саммери
# Сессия abop-16 — 2026-12-21 09:52 → 10:48: знак ABOP = маскот владельца (веб, десктоп, тонкий клиент): коммит `879e92a` и выкат на прод

## Goal
- Слово владельца 21.12 ~10:05 «поменяй везде иконку ABOP в верхнем левом углу на нашего нового маскота — в веб платформе, десктопе и тонком клиенте»; 10:24 «нет не надо (маячок), делай коммит и деплой, согласуй выкат с соседями».

## Done
- `desktop/ui/assets/brand/mascot.png` — новый, 160×160, 27 707 Б, md5 `c9c847b6` (вырезан по кругу из PNG владельца в Downloads; скрипт `C:\Temp\abopops\_mascot\apply_logo.py`, снимки Playwright `shot_logo.py` — знак 30×30 рядом с «ABOP» в десктопе и вебе).
- Десктоп/тонкий клиент: `desktop/ui/core/boot113.js:79,83` (`kitAssets.logo` = `<img src="assets/brand/mascot.png">`, brandMark больше не пересоздаёт картинку на каждой смене состояния), `desktop/ui/core/ape.js` `apeLogo()` — тот же файл; размер для img — `desktop/ui/core/v113.css:235`, `design113.css:226`.
- Веб: `webapp/src/template.html:796` — те же байты `data:image/png;base64`; `webapp/index.html` пересобран (в коммите — чистая сборка из `git archive HEAD webapp` + свой template, md5 `16eeda71`).
- `.gitattributes:27` — `desktop/ui/assets/**/*.png binary`. Тесты: `tests/test_desktop_premium_ui.py::test_знак_совпадает_с_вебом` сверяет байты файла в вебе и десктопе; `tests/test_chat_attachments_web.py` — sys.path для `cli/`.
- Коммит `879e92a` (11 файлов) + журнал выката `350143c` (`docs/DEPLOY.md:996`; строка решения 10:15 — `:997`). Память: `brand-mascot-raster-logo.md`, `prod-drift-check.md`, индекс MEMORY.md.
- **Выкат на прод**: ворота `_gate16_879e92a.sh` — 4200 passed / 12 skipped / 1 xfailed, `_startup()` 81 таблица, upgrade fresh dbe7cf1 → keep 879e92a (81 → 81); конверт `_deploy_879e92a.tar` md5 `418379b8f2d09b475c7af38c3272cf40` (878 записей); контейнер пересоздан 10:42:24 МСК (StartedAt `2026-12-21T07:42:24.780491064Z`, образ `8e1f6a48c45b`), health 200, restarts 0, tracebacks 0, md5 хост = контейнер по 7 файлам, env 78, секреты прежние, диск 78 %, `.deployed-commit` = 879e92a. Живьём: `/desktop-ui/assets/brand/mascot.png` 200, бандл UI `f423fd59c807` (binary 31 → 32, ключ `assets/brand/mascot.png`), веб-индекс с `data:image/png`, старого знака-SVG нет. Откат: `rollback_879e92a.lf.sh` (`prev-dbe7cf1` + `_rollback_dbe7cf1.tar`).

## In progress
- У меня ничего не идёт: ни ворот, ни прогонов, ни рук на проде (только чтение).
- abop-44 по своему слову (10:35) катит `68636de` + `5504923` поверх моего `879e92a`: конверт от `_deploy_879e92a.tar` (локально `C:\Temp\abopops`), old StartedAt `2026-12-21T07:42:24.780491064Z`; после него прод = его хеш. Мой `rollback_879e92a` действителен до его пересборки.

## Next steps
- После отбоя abop-44: сверить прод с его хешем (только чтение), обновить `prod-drift-check.md` и строку индекса MEMORY.md (сейчас там прод = 879e92a).
- Push — только по слову: локальный main впереди `origin/main` = `c579a8b` на 4 коммита (`879e92a`, `68636de`, `5504923`, `350143c`).
- Заставка/герой/иконка окна на новом маскоте — по слову владельца (нужен растр 512+ px из исходника).

## 2026-12-21 10:58 · session-20261221-1058.md

### Решения
- (21.12 10:44, по слову ~10:30) Выкат `5504923` — строго после отбоя abop-16, конверт от его `_deploy_879e92a.tar` (общая рабочая копия, один прод); журнальные коммиты docs-only не пересобирают конверт (в путях выкатки их нет).
- (21.12 10:50) Удаление образов/диска — только по отдельному слову владельца: список дан, ничего не снято.

### Исправления
- За этот отрезок исправлений кода нет; грабли записаны в память: режимы гейтов без кредов читать `docker exec abop-webapi python -c "… gates.modes()"`; `post_verify_<H>.sh` проверяет только `/api/modules/*` — новые ручки сверять отдельным curl.

### Саммери
# Сессия abop-44 — 2026-12-21 04:19 → 10:58: пункты 1–3 плана исполнены, `5504923` на проде; перечень образов/диска владельцу дан — удаление и push ждут слова

## Goal
- Слово владельца 21.12 09:50 «пуш и деплой 3-х коммитов, отчистка диска, затем по плану Пункт 1 и 3 - переключение, пункт 2 - права», затем ~10:30 «коммит и деплой, и дай перечень того что за образы на проде и что мы можем удалить». Пункт 1 = переключение рабочих мест в рейле тонкого клиента, 3 = гейты прав `off → shadow`, 2 = права (D1 шторки «Права агента»). Предыдущий чекпоинт: `session-20261221-1030.md`.

## Done
- (04:25) push `origin/main` = `f892292`; (~09:30) чистка прода 79 → 77 %; (10:13) гейты прав в тени; пункты 1 и 2 собраны — детали в `session-20261221-1030.md`.
- (10:35) Коммиты по слову: `68636de feat(workspace)` (переключение мест) и `5504923 feat(rights)` (D1 «сузить» без срока) поверх `879e92a` abop-16; строка журнала `docs/DEPLOY.md`.
- (10:44) Конверт `C:\Temp\abopops\_deploy_5504923.tar` от `_deploy_879e92a.tar`: 7 файлов = `git diff 879e92a..5504923`, 878 записей, md5 `fb9617eb8899069534c91a9e210ef10d`, 40 908 800 байт; скрипты `deploy_run/watch/post_verify/rollback_5504923.lf.sh` (`_gen_5504923.py`, old StartedAt `2026-12-21T07:42:24.780491064Z`).
- (10:44–10:52) Ворота `_gate44_5504923.sh` на экспорте с PG (`abop44_test`): build check ok, pytest 4205 passed / 12 skipped / 1 xfailed (7:12), `_startup()` 81 таблица, upgrade fresh `879e92a` → keep `5504923` 81→81, `test_gitignore_packages` 1 passed.
- (10:53–10:55) Выкат после отбоя abop-16 (его `879e92a` с 10:42:24): конверт залит (md5 сходится), `prev-879e92a` + `_rollback_879e92a.tar`, контейнер пересоздан StartedAt `2026-12-21T07:54:03.581714413Z`, образ `00e91c44b2a5`, health 200, restarts 0, tracebacks 0, md5 хост = контейнер = конверт по 7 файлам, env 78, секреты прежние, `.deployed-commit` = `5504923`, диск 78 %; `/api/me/workspace` GET+POST в openapi (аноним 401), маскот в контейнере = коммит; гейты после рестарта: `level`/`dept` enforce, 8 в тени.
- (10:57) Журнал: строка в `docs/DEPLOY.md:996`, коммит `4c858c5` (docs-only, поверх `aea05a5` abop-16). Отбой abop-16 дан (он ждёт своей очереди — его коммиты docs-only).
- (10:50) Владельцу дан перечень образов (62, 45 с контейнерами; данные `C:\Temp\abopops\_images44_20261221.txt`, `_disk44_20261221.txt`): безопасно ≈0.5 ГБ — `prev-ac64a71`, `abop-coder-sso:1`, старые тары, apt/journal; по решению владельца — `/opt/redteam/backups/gpu-box` 16 ГБ, дубли `harvest`, `rollback-2512`, тома-сироты, демо `svod-*`; не трогать — toolbox, sandbox, `fd1e8d0274f1`, red-team. Память `prod-drift-check.md` и индекс обновлены.

## In progress
- У меня ничего не идёт: ни прогонов, ни выката, ни ворот. Прод не трогаю с 10:55.
- abop-16 в очереди за моим выкатом (его слово «коммитить и деплой после стоящих в очереди коммитов»): `350143c`/`aea05a5` — только `docs/DEPLOY.md`/`devlog.md`, отдельного выката по содержанию нет; его сверка прода — только чтение.

## Next steps
- Жду слова владельца: какие пункты из перечня удалять (А — безопасно ≈0.5 ГБ; Б — gpu-box 16 ГБ, harvest, `rollback-2512`, тома, демо `svod-*`); push `origin/main` (`c579a8b` → `4c858c5`) — только по слову.
- Enforce восьми гейтов — ≥ 28.12 при чистой тени и по слову; `system` — SHADOW_ONLY. Ограничение пункта 1: `начальный_экран` профиля места в живом рейле не читается.
- Рабочая копия: чужое `docs/ABOP_V7_ACCESS_MOCKUP.html` (abop-16, не трогать).

## 2026-12-21 12:57 · session-20261221-1257.md

### Решения
- 2026-12-21 docs/DEPLOY.md:996 — сначала достоверность и удаление своих чатов, затем сквозные файлы; навигация после статусов, хранилище оригиналов согласовать отдельно.

### Исправления
- desktop/ui/core/wire113.js:4115,4151 — общая строка чата в рейле и поиске, подтверждение удаления по объекту, очистка флагов/проекта/истории; server/chat_store.py:173 — убрать свои web-вложения вместе с чатом. DELETE и проверка владельца существовали.
- wire113.js:3262 — проверять исчезнувшие задания через /api/modules/agents/jobs/{id}; :1086 и boot113.js:85 — null не «Проверено».
- wire113.js:3589,4039,4538 — проект и инструменты черновика, повтор неудачных загрузок, без отправки при частичном отказе; резервный agents-match показывает карточку вместо liveRun13.
- server/chat_tools.py:395, server/routes/tools.py:200 — распознавать JSON ошибки инструмента.

### Саммери
# Сессия Desktop и тонкий клиент — 2026-12-21 12:57

## Goal
- Слово «делай и добавь возможность в чате удалять собственно чаты ... ты полностью на десктопе и тонком клиенте». Основной Downloads/ABOP_Desktop_UX_Audit.md, опора ABOP_UX_Flow_Backend_Audit.md.

## Done
- Локальный первый срез А, без коммита, прода и push. Веб-админка и мокап прав — чужая работа, не трогать.
- 99 passed (chat_tools, desktop_chat_state/ui_syntax/web_compat/web_facades/chat_history_store), 72 passed (desktop_mockup_shell и новый tests/test_desktop_chat_reliability.py:1); node syntax и diff --check. Проверки функций, не E2E.

## In progress
- А не закрыт: нужны реальный браузер с моками API и проверка Windows, PG-удаление. Проверить рендер действий в рейле и открытом чате, переход назад, отказ API, пустой чат, Alt+N, передачу результата при подтверждении подбора, сетевые статусы, утрату артефакта. Проверить статусы прямых встроенных тулов, смену пользователя, доступность кнопок.

## Next steps
- Довести А, затем Б (оригиналы и контрольная сводка South 250 North 180 всего 430), В D05–08 поиск и проекты, Г D09–12 Electron. Не менять гейты/расписания. Коммит и деплой только по слову.

## 2026-12-21 13:05 · session-20261221-1305.md

### Решения
- Из мокапа не перенесено (нет ручек): заметка/лимит/HITL/журнал-вкл/размер журнала/allow_clients/default/mounted шлюза, метаданные `op` инструмента, симулятор «Проверить вызов».
- `/api/mcp/clients` грузится лениво при входе на вкладку «Клиенты и вход»: без доступа ручка отвечает 501, а общий fetch веба тостит любой 5xx.
- push — только по отдельному слову владельца.

### Исправления
- `srvLinksHas`/`srvLinksEmpty` были статичными false/false → вычисляются из `srvLinks` (связи сервера со шлюзами).
- Убран опечаточный `cliError: true`; тоглы/группы инструментов через плоский список строк (`_toolRowsFor`, `_togTool`/`_togOpen`/`_setMode`).

### Саммери
# Сессия abop-6b — 2026-12-21 13:05: экран MCP Gateway выкачен на прод (`c883d2d`)

## Goal
- Слово владельца 21.12 «выкатывай только экран MCP Gateway со всеми вкладками и подключай все к ручкам на проде».

## Done
- `webapp/src/components/McpGateway.dc.html` (1508 строк): вкладки Шлюзы · Реестр серверов · Клиенты и вход, правая панель «Что получает / Настроить», создание/правка/удаление шлюзов, заявка и ревью серверов, выпуск/отзыв OAuth-клиентов, тоглы и раскрывающиеся группы инструментов (all/selected).
- Руки: `/api/mcp/gateways` (+`/tools`, `/journal`), `/api/mcp/gw-settings` (PUT), `/api/mcp/servers` (+discover/submit/approve/reject/revoke), `/api/mcp/clients` (+`/token`, `/revoke`), `/api/rights/catalog?kind=dept`.
- Регистрация: `webapp/src/manifest.json` (uuid `c41f7a8e-2b93-4d65-9e18-7a6c5d0b3f24`), `webapp/src/shell.html:393`, dc-import в `webapp/src/template.html` (гейт `mcpgwDisp`/`mcpgwRt`), `webapp/index.html` пересобран.
- `tests/test_mcpgw_web_screen.py` — 4 сторожа; общий прогон 15 passed.
- Коммит `c883d2d` → выкат на прод 21.12 13:01–13:03 МСК поверх `5504923` (`deda924` — журнал DEPLOY.md). Ворота: 4209 passed / 12 skipped / 1 xfailed, `_startup()` 81 таблица, upgrade 81 → 81. Живая проверка: md5 host = container = эталон, health 200, restarts 0, tracebacks 0, env 78, секреты те же, `/` с uuid компонента, `/api/mcp/*` анон 401, диск 78 %.

## In progress
- Нет — выкат завершён; `docs/ABOP_V7_ACCESS_MOCKUP.html` (свой WIP-мокап) не закоммичен.

## Next steps
- Ждать слова владельца: push `deda924`, либо доработка шлюзов после появления ручек под недостающие поля мокапа.
- Откат при нужде: `abop-webapi:prev-5504923` + `_rollback_5504923.tar`.

## 2026-12-22 10:43 · session-20261222-1043.md

### Решения
- Чинить поддержкой `.xls` (xlrd), а не показом ошибки; отдельный индикатор прогресса не нужен — отказ не из-за скорости (состояния чипов «К отправке»/«Загружается»/«Принят»/«Не загрузился» уже есть).
- Правки — в изолированном worktree `attachfix` от прод-коммита `db4abc5` (main worktree занят чужим WIP по файлам).

### Исправления
- attachfix: `server/chat_attachments_store.py`, `desktop/sidecar/modules/chat/module.py` (ветка xls), `Dockerfile.webapi`, `.github/workflows/{ci,web-smoke}.yml`, `desktop/sidecar/requirements.txt`, `desktop/build-sidecar.spec` (xlrd), `desktop/ui/core/wire113.js` (ошибка сервера в notify), `tests/test_chat_attachments_web.py`, `tests/test_nul_sanitize.py`, `tests/fixtures/attach_1c.xls`.

### Саммери
## Goal
Владелец: скрепка в чате десктопа и тонкого клиента — файлы видны чипами, но пишет «не загружены»; проверить причину и, если медленно, добавить индикатор загрузки.

## Done
- Причина (22.12 ~10:04 МСК): прикладывались `.xls` из 1С (`~/Downloads`: Статьи ДДС.xls, Карточка счета 51….xls, Банковские операции 2025г..xls, Оборотно-сальдовая….xls) — OLE2/BIFF (`d0cf11e0…`), не `.xlsx`. Оба экстрактора (`server/chat_attachments_store.py:95`, `desktop/sidecar/modules/chat/module.py:685`) знали только pdf/docx/xlsx/текст → `.xls` отвергался «похож на бинарный без текстового слоя», UI глотал причину → чип «Не загрузился» + «Не загружено файлов: N». Не медленная загрузка — мгновенный отказ.
- Подтверждение: прод-тред 95 «подготовь сверху по ОДДС» создан 07:04 UTC без сообщений и без строки в `web_chat_attachment` (PG) — `liveSend` оборвался на `flushFiles13`.
- Фикс готов в `C:/temp/abopops/attachfix` (detached `db4abc5`, не закоммичен): ветка `ext=="xls"` на xlrd в обоих экстракторах; `xlrd` в `Dockerfile.webapi`, `ci.yml`, `web-smoke.yml`, `desktop/sidecar/requirements.txt`, `desktop/build-sidecar.spec`; `wire113.js:4229–4242` — причина отказа сервера в notify; тесты + `tests/fixtures/attach_1c.xls`.
- Прогон: `test_chat_attachments_web.py` + `test_nul_sanitize.py` + `test_desktop_sidecar_build.py` — 27 passed; 4 реальных `.xls` владельца извлекаются (1.3–2.4 млн знаков, в вебе cap 400k); `node --check wire113.js` ok. `xlrd 2.0.1` установлен в системный Python.

## In progress
- Ничего не закоммичено/не выкачено: ждём слово владельца. Тонкий клиент получит фикс после коммита + пересборки образа (Dockerfile.webapi) и выката; десктоп — после ближайшего релиза (sidecar в exe, нужен xlrd в сборке; 1.0.75 уже у abop-d7).

## Next steps
1. По слову «коммить/деплой»: коммит из attachfix (11 файлов + фикстура), полные ворота с PG, конверт поверх `_deploy_db4abc5.tar`, пересборка образа (xlrd), выкат, журнал.
2. Владельцу: после выката `.xls` заработает в тонком клиенте; в десктопе 1.0.74/75 — со следующим релизом (обход — пересохранить как `.xlsx`).

## 2026-12-22 11:15 · session-20261222-1115.md

### Решения
- Лимиты подняты до 100k знаков (бюджет вложений, контекст прогона, `data_block`): больше в окно модели (~128k токенов) не влезет; хранение — без потолка.
- 1.0.76 выпущен по тегу (Windows) + dispatch `publish+mac` (macOS arm64/x64), как 1.0.75.

### Исправления
- `.xls` из 1С больше не отвергается — читается через `xlrd` в вебе и сайдкаре; причина ошибки загрузки видна в тосте.

### Саммери
## Goal
Владелец 22.12: «подними и потом пересобирай релиз коммит и деплой и выкатывай» — поднять лимиты вложений, собрать Desktop 1.0.76, выкатить на прод и выпустить релиз.

## Done
- Коммит `5ffcc08` (ветка `fix/attach-xls-1.0.76` от `db4abc5`): `.xls` (BIFF/1С) через `xlrd` в обоих экстракторах (`server/chat_attachments_store.py`, `desktop/sidecar/modules/chat/module.py`); снят потолок хранения `ТЕКСТ_МАКС` 400k; `БЮДЖЕТ`/`_ATTACH_BUDGET` 24k→100k; `КОНТЕКСТ_МАКС`/`_КОНТЕКСТ_ПОЛЬЗОВАТЕЛЯ_МАКС` 20k→100k (`desktop_chat.py`, `routes/runs.py`); `runner.py:713` `data_block(limit=100000)`; `wire113.js` — причина отказа сервера в тосте; `xlrd` в `Dockerfile.webapi`, `ci.yml`, `web-smoke.yml`, `desktop/sidecar/requirements.txt`, `build-sidecar.spec`; версия 1.0.76 (`desktop/package.json`, `package-lock.json`, `sidecar/config.py`, `RELEASE_DISCIPLINE.md`), `ABOP_API.md`; тесты + `tests/fixtures/attach_1c.xls`.
- Ворота на экспорте `5ffcc08` (свои базы `abop6b_test76`/`abop6b_startup76`/`abop6b_upgrade76`): 4401 passed / 13 skipped / 1 xfailed (386.9s), build check ok, `_startup()` дважды 81 таблица, push_store OK, upgrade `db4abc5` fresh → `5ffcc08` keep 81→81, gitignore 1 passed.
- Выкат на прод: конверт `_deploy_5ffcc08.tar` md5 `2cb1542a01f5c7c7fa7e800616fb73af` (7 файлов), StartedAt `2026-12-22T08:04:52Z`, health 200 `version 1.0.76` skills 88 families 12, tracebacks 0 / restarts 0, env 78 и секреты прежние, 6 файлов совпали в контейнере (+`Dockerfile.webapi` на хосте; в контейнере его нет — норма), `.deployed-commit=5ffcc08` записан руками. Откат: `prev-db4abc5`, `_rollback_db4abc5.tar`, `rollback_5ffcc08.sh`.
- Push: `5ffcc08` → origin `main` (ff от `0b0dae8`), тег `desktop-v1.0.76`; Windows job `51006757613` success → Release `v1.0.76` (exe + latest.yml); mac dispatch `51007782832` (`publish=true mac=true`) — в процессе.
- Журнал: plumbing-коммит `1af124d` (`docs/DEPLOY.md`, 2 вставки) → origin `main`; devlog-запись вошла в `5ffcc08`.

## In progress
- Mac-сборка `51007782832` (arm64+x64) — ждём; после успеха проверить ассеты `v1.0.76` (dmg/zip/latest-mac.yml).

## Next steps
- Дождаться mac job, проверить Release `v1.0.76`, доложить владельцу.

## 2026-12-24 12:00 · session-20261224-1200.md

### Решения
- Новых решений владельца по архитектуре или выкату нет. Разрешены локальные автотесты; при лимите Bash владелец запускал команду через !.

### Исправления
- server/consult_sources.py:42,85 — некорректная выдача sLAVA не подтверждает источник, проверяются типы вывода, оснований и применения. tests/test_consultant_agents.py:35,49 — отрицательные проверки, удалён дубль теста недоступности.
- server/routes/departments.py:237 — смешанные действия feedback отклоняются с 422 до назначения. tests/test_dept_chain.py:439,501 — проверка отсутствия лишней задачи и смены источников после приёма вместо дубля.

### Саммери
# Сессия abop-38 · 2026-12-24 12:00

## Goal
Продолжить продуктовый отдел и проверить автотестами сценарии, консультации и возврат на пересчёт.

## Done
- C:/Temp/abopops/product38-release, release/product-38-feedback от 5da681b. Не путать с Business Fabric соседнего abop-c4 и старым product38.
- Владелец через ! запустил PYTHONPATH='C:/Temp/abopops/pydeps;cli' python -m pytest -q tests/test_{consultant_agents,dept_chain,product_skill_inputs,vertical_product,skill_records}.py --tb=short. 98 passed за 7,07 с, 4 предупреждения FastAPI on_event (server/web_api.py:641,862).
- docs/ABOP_API.md:687 — описаны несовместимые действия и повторная сверка источников. .gitignore:61,64 исключает сводки и .claude.

## In progress
- Незакоммиченные изменения, включая 16 сценариев и консультантов legal/architecture/finance. Коммит, push и деплой не выполнялись. sLAVA в целевых тестах подменена.

## Next steps
- При продолжении — расширенная регрессия в изоляции. Живую индексацию, платные прогоны, коммит и выкат не выполнять без разрешения. Перед релизом сверить актуальную базу: после 5da681b на сервер выкатывали карту офиса.

## 2026-12-24 15:43 · session-20261224-1543.md

### Решения
- Изолированный PG :56439, кластер WIN1251 и тестовая БД UTF8. C:/Temp/abopops/diag38_025b061.py:16. Не включать ABOP_OFFICE_EDITORS глобально в pytest: ранний пул Office Map переживает цикл. Глобальный Selector ломает подпроцессы ACP.

### Исправления
- tests/test_families_registry.py:75 — TRUNCATE вместе с kb_collection_grants из-за FK. skills/researcher/template.json:260 — вместо несовместимого pattern описание ID вопроса.
- reports/index.json:6156, reports/consultation.html:1, reports/effort.html:1 — формы четырёх навыков, удалён дубль, добавлены источники, методика, оговорки и подписи.

### Саммери
# Сессия abop-38 · 2026-12-24 15:43

## Goal
Продолжить тестирование продуктового отдела поверх Office Map в C:/Temp/abopops/product38-integrated, release/product38-integrated, HEAD 025b061.

## Done
- C:/Temp/abopops/p38-025b061.DFYcjE4e/upgrade.log:16 — миграция 3b72f00 → 025b061, 84 таблицы. startup.log:17 — 84.
- suite38-hvtw91zg.log:163 — 4564 passed, 3 failed на экспорте. После правок на рабочей копии suite38-is3_rda5.log:146 — 4582 passed, 2 skipped, 1 xfailed, 3 failed только по новым формам.
- После доработки форм 86 passed за 3,58 с: tests/test_report_blank_render.py:159, tests/test_report_blanks.py:150 и tests/test_report_forms.py:81, запуск владельцем.

## In progress
- Правки не закоммичены. Финальный полный прогон после доработки форм не подтверждён. Bash периодически блокирует лимит классификатора, владелец согласен запускать вручную. Прод не трогали.

## Next steps
- Проверить наличие нового suite38-*.log в C:/Temp/abopops/p38-025b061.DFYcjE4e. Если ещё не запущено: git diff --check && python -u C:/Temp/abopops/diag38_025b061.py из product38-integrated (~11 минут). Проверить итог и git status, включая новые HTML. Без коммита, push и выката до разрешения.

## 2026-12-24 20:13 · session-20261224-2013.md

### Решения
- Для проверки переходов использовать локальные HTTP, реальные графы, claim/finish и событие супервайзера, синтетические личности и результаты без внешних отправок. Это не проверка моделей, PDF или Keycloak.
- manager + product недостаточно для доступа только к тонкому клиенту. До проверки серверных ограничений пилот не открывать.

### Исправления
- desktop/ui/core/wire113.js:1620–1640: распознавать успешное поручение по задача.id, различать пустой план, эскалацию и отказ загрузки карточки.
- desktop/ui/core/wire113.js:3607: локально исключён переход в демоменю при недоступном каталоге в WEB; ещё не проверено.
- ../p38_manager_accept.py:152–191: вместо 2,4 с ожидать ответы каталога и списка, проверить отказ 503, сохранять browser-error.log. Повторный запуск ожидается.

### Саммери
## Goal
abop-38: пройти цепочки продуктового отдела как менеджер, устранить ошибки, затем дать инструкцию и подготовить 2–3 персональные учётки только для тонкого клиента.

## Done
- release/product38-integrated: eeacb84 развёрнут поверх ОДДС, HTTP 200, перезапусков 0; DEPLOY.md:29. Не повторять выкат.
- ../p38_manager_accept.py:84–142: 92 теста, 7 маршрутов, 22 этапа завершены на синтетических ответах; ../manager38-qj6pjmt2/results.json:254. Очередь без незавершённых заданий до Chromium.
- ../p38_manager_accept.py:119–139: delivery без одобрения 403, преждевременное и устаревшее 409, с актуальными прогонами 3/3.
- ../p38_manager_accept.py:75–83: finance не видит product, аналитик не создаёт поручения. Два менеджера product видят общие карточки и прямой API.
- ../p38_manager_accept.py:160–179: прежний прогон manager38-9c7m2ay3 подтвердил один POST, уведомление и открытие карточки после перезагрузки.

## In progress
- Последний Chromium не дошёл до submit/card, причина неизвестна: ../manager38-qj6pjmt2/results.json:258–307, errors пуст. Вывод терминала обрезан.
- DEPLOY.md и wire113.js не закоммичены; исправления UI не выложены. Без нового разрешения не коммитить и не выкатывать. Следить за дублями вставок Edit.

## Next steps
- [NEW] Повторить git diff --check && python -u C:/Temp/abopops/p38_manager_accept.py | При блокировке Bash запуск вручную через !; проверить results.json и browser-error.log, негативные сценарии Chromium.
- [NEW] Довести интерфейс сценариев | Найти штатную привязку pm_intake, добавить выбор маршрута, уточнения, результаты, подтверждение реализации и отчёты.
- [NEW] Ограничить пилот | Проверить разрешённые функции на сервере и Keycloak, затем согласовать реальные модельные проверки и PDF до инструкции и создания учёток.

## 2026-12-25 03:52 · session-20261225-0352.md

### Решения
- Живой пример: итоги встречи с двумя поручениями и вопросом без владельца; не отправлять в трекер, не подтверждать HITL. Проверить настоящую модель, PDF, перезагрузку и дубли.

### Исправления
- desktop/ui/core/wire113.js:1605–1665 — явный выбор 6 сценариев с ID заявки, уточнения, ответы и PDF. Автовыбор ошибочно назначал market-research; сам алгоритм не менялся. Убраны дубли объявления и полей, добавлена проверка в harness.

### Саммери
# abop-38 · 2026-12-25 03:52 · C:/Temp/abopops/product38-integrated

## Goal
«коммит и деплой и проверка на реальном примере поиск багов». Коммит готов, деплой и живой пример не сделаны.

## Done
- release/product38-integrated `569f369` поверх `eeacb84`, дерево чистое, push не запрошен. DEPLOY.md:29 — предыдущий выкат, не гарантирует текущий прод.
- ../manager38-ft0wf5_5/results.json:254–303 и ../p38_manager_accept.py:164–190: 92 passed, синтетика 7 маршрутов/22 этапа, Chromium один POST, после перезагрузки карточка 200, meeting-action-items, при 503 нет демо, JS ошибок нет.

## In progress
- ../p38_gate_569f369.py:10–22 запускает фрагмент ../p38_integrate.py:35–60 с экспортом и изолированным PG :56439. Процесс bimz9rgje убит системой из-за нехватки памяти. ignore/build 0; ../gate38-569f369-3mra9p9z/startup.log:9–19 — 2 старта по 86 таблиц, затем error connecting pool-1. Нет подтверждения завершения startup, upgrade и полного pytest. Bash периодически блокирует классификатор.

## Next steps
- Проверить память и оставшийся PG :56439 (не трогать чужие процессы), завершение пула после startup, перезапустить ворота. Не считать прошлые 4585 тестов новой проверкой.
- Сверить server-1 через ssh -F C:/Temp/ssh-abop-config: marker, Image, StartedAt, host/container wire113.js (eeacb84 git SHA256 3f3655df097e2789aac5c3154b31fc38c8f9ef557251ea430c74d9a0dfd3e0f5). Доступ пока не подтверждён.
- Адаптировать ../p38_ship.py:5–38 и ../p38_remote.py:5–87 под новый единственный JS, не запускать старые как есть. Сохранить проверки, откат, журнал. Затем живая проверка, поиск и исправление ошибок.

## 2026-12-25 08:46 · session-20261225-0846.md

### Решения
- Выкат разрешён. Живой пример — два поручения и открытый вопрос без владельца; не создавать тикеты и не подтверждать HITL.

### Исправления
- Новых нет. В коммите desktop/ui/core/wire113.js:1605–1665 — явный выбор маршрута и заявки, уточнения, PDF. Автовыбор ранее ошибся, сам алгоритм не менялся.

### Саммери
# abop-38 · 2026-12-25 08:46 · C:/Temp/abopops/product38-integrated

## Goal
«продолжай деплой» — выложить 569f369 и проверить реальный пример по предыдущему поручению. Push не запрошен.

## Done
- Подробности и эталонный SHA256: claude-sessions/session-20261225-0352.md:4–16. После 03:52 новых запусков и изменений прода не было с нашей стороны.
- release/product38-integrated: 569f369 поверх eeacb84. ../manager38-ft0wf5_5/results.json:254–303 — 92 теста, 22 синтетических этапа, Chromium подтвердил meeting-action-items и отсутствие дублей.

## In progress
- ../p38_gate_569f369.py:10–22 — предыдущий процесс убит из-за нехватки памяти. ../gate38-569f369-3mra9p9z/startup.log:9–19 — 2 старта по 86 таблиц, затем error connecting pool-1. Upgrade и полный pytest не подтверждены.

## Next steps
- Проверить память и остаточный изолированный PG :56439, завершение пула, возобновить проверки. Не трогать чужие процессы.
- Сверить текущий прод и образ server-1, включая host/container wire113.js. DEPLOY.md:29 описывает прошлый выкат, не текущую сверку.
- Адаптировать ../p38_ship.py:5–38 и ../p38_remote.py:5–87 под один JS и фактическую базу, не запускать старые как есть. Сохранить проверки и откат. Затем живой прогон с моделью, PDF, перезагрузка, проверка дублей и журнал.

## 2026-12-25 10:51 · session-20261225-1051.md

### Решения
- 2026-12-25 — 569f369: явный маршрут, заявка, уточнения и PDF на карточке отдела вместо одного автовыбора.
- 2026-12-25 — 4476758: статус по доставке и HITL, текст встречи вместо демоданных, не читать ссылки из методик как пользовательские документы.

### Исправления
- server/dept_chain.py:7 и server/routes/departments.py:167 — единый статус в списке и карточке.
- server/supervisor.py:199, server/run_exec.py:1268, server/report_context.py:137 — источник встречи и граница методик. tests/test_dept_chain.py:516 — регрессии.

### Саммери
# Сессия abop-38 · 2026-12-25 10:51 · release/product38-integrated

## Goal
По команде «коммит и деплой» исправить два замечания прогона встречи. Без push.

## Done
- DEPLOY.md:29–30 — прод 4476758 поверх 569f369, старт 07:51:00 UTC, HTTP 200 внутри и снаружи, 0 перезапусков. Журнал 17f12fa + 304ecff.
- ../p38_final_4476758.py:26, ../gate38-4476758-lfsic7aw/passed:1 — startup, upgrade 86→86, 4587 passed, 17 skipped, 1 xfailed. Проверка gitignore отдельно в чистом ../verify38-4476758 из-за вложенных .claude/worktrees.
- ../p38_remote_4476758.py:5–87 — 7 файлов сверены. Image sha256:3b942fe4e8e1de403dbea7c8fa2e8fb434e36c617b394189aa5136e582c55260, StartedAt 2026-12-25T07:51:00.239369242Z. Откат abop-webapi-before-4476758, /opt/abop-releases/product-4476758-qorub5f_/before.tar.

## In progress
- Деплой завершён. Живой прогон task-bb326a4aea / d00063 (../meeting-d00063.pdf) был ДО исправлений: два поручения, один открытый вопрос, дублей нет. HITL не подтверждался.

## Next steps
- По команде владельца повторить живую встречу на 4476758 с новым ID: проверить источник PDF, статус, перезагрузку, дубли. Не создавать тикеты и не подтверждать HITL.

## 2026-12-25 12:56 · session-20261225-1256.md

### Решения
- 2026-12-25 — Начать с онбординга через @ABOPs_bot; запись Keycloak включается только кодом из бота (временная запись без активации оставляла вход открытым); доступ ABOP не ждёт Coder; профиль «Менеджер» — тонкий клиент + OpenCode на платформе; надстройка Office — отдельная задача без Coder и десктопа.

### Исправления
- tests/test_scim.py:292,318 — регрессии создания с приглашением и активации кодом (почта, отзыв, сбой Keycloak). Убраны повторные вставки прошлого прохода в 5 файлах. ../p38_onb_gate.py:8 — отметка ворот из `TREE` (цикл fresh/keep перезаписывал `tree`).

### Саммери
# Сессия «Повторный прогон» [ebee67] · 2026-12-25 12:56 · release/product38-integrated

## Goal
Слово «давай начнем с полноценного онбординга через бота», затем «продолжай деплой в конце»: сотрудник включается кодом из @ABOPs_bot; плагин Office — в память и бэклог.

## Done
- DEPLOY.md:28–33 — прод `46a97ba` поверх `4476758` с 12:52 МСК (старт 09:52:17 UTC), HTTP 200, 0 перезапусков, столбец `bot_invites.activate_user` создан, 5 файлов сверены на хосте и в контейнере.
- ../gate38-a18565151b47-_di0hvyf — startup, upgrade, gitignore, сборка веб-клиента, 4592 passed, 17 skipped, 1 xfailed; `passed` = дерево a185651, экспорт сверен с HEAD (1804 файла).
- server/routes/admin.py:223,268 — `invite_bot`: выключенная запись Keycloak + письмо №1. server/bot_links.py:104,596 — `activate_user`, атомарное погашение кода. server/routes/bot.py:134,143,255 — активация после кода со сверкой карточки, `activate_after_code` только для веб-админа.
- webapp/src/template.html:2393,10780 — галка в «Пригласить». ops/onboarding_bot/bot.py:46,1445,4103 — «Открыть тонкий клиент»; бот на пилоте `abop-onboarding-bot:onb-46a97ba`, `ABOP_WEB_URL=https://abop.engineer-ai.pro`, откат `abop-onboarding-bot-before-46a97ba`.
- docs/PRODUCT_BACKLOG.md:3 — MSOFFICE-01; память office-addin-direction.md, onboarding-telegram-activation.md; devlog.md онбординга — «Саммери» хука.

## In progress
- Незакоммиченного нет. HEAD `2670fc8` (журнал), код `46a97ba`; push не делался. Живой цикл с настоящим письмом на проде не прогонялся.

## Next steps
- [NEW] Вход в тонкий клиент по одноразовой ссылке из бота | нужен механизм выдачи сессии Keycloak (token-exchange?) — проверить на проде
- [NEW] Воркспейс Coder по профилю при активации + шаблон «Менеджер» | «Рабочее место» бота ходит в фабрику 91xx, не в Coder; мост — репо fabric-gateway
- [NEW] Живой прогон онбординга на проде новым сотрудником | нужен реальный почтовый ящик — по слову владельца
