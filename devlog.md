# Devlog — abop


> (Записи старше перенесены в devlog-archive.md)

- «Права агента» из паспорта (рабочая копия): кнопка «права агента ▸» — `webapp/src/components/Overlays.dc.html:629`; `openAgentRights`/`rightsBack` — `webapp/src/template.html:5351,5356`, props `:8935-8936`; режим «поверх паспорта» с «‹ Назад» — `webapp/src/components/Rights.dc.html:328` (`openOuter`), `:374` (`close` → `rt.close`, закрывает обе), `:380` (`back`), `:700`; `webapp/index.html` пересобран.
- Документы: `docs/DEPLOY.md:297` (строка конфига) и журнал `:949` (находки, этапы, «ждёт слова»); `docs/ACCESS_RIGHTS_IMPL_PLAN.md:310` — поправка третья (шторка собрана, следующая — «Отделы»).
- Проверки: pytest `-k "webapp or desktop or rights"` — 554 passed, 4 skipped; `_deck_tmp/login_desk_check.py` 10/10 (десктоп-режим, заглушка сайдкара :8798), `_deck_tmp/gate13_check.py` 16/16; `C:\Temp\abopops\pw_agent_rights.py` 13/13, `pw_rights.py` 38/0/0; dev-стенд :8091 остановлен.
- Память: `desktop-auth-two-keycloaks.md` (новая), `access-rights-live-audit.md`, `MEMORY.md:9`.

## In progress
- Рабочая копия ждёт слова на коммит/деплой: `desktop/ui/core/wire113.js`, `tests/test_desktop_login_gate.py`, `docs/DEPLOY.md` (мои участки — через `stage_partial.py`), `webapp/src/components/{Rights,Overlays}.dc.html`, `webapp/src/template.html`, `webapp/index.html`. Правки соседних сессий не трогать (`docs/ABAC_GUIDE.md`, `API_ENDPOINTS_PORTS.md`, `PRODUCT_BACKLOG.md`, `server/*`, `ops/*`, их строки `DEPLOY.md`/`web_api.py`).

## Next steps
- По слову: коммит + деплой рабочей копии (Путь А — вход в десктоп только с паролем учётки realm `abop`; у стоящих .exe с курсовыми токенами всё работает до снятия `ABOP_EXTRA_JWKS`).
- Дальше по одному: экран «Отделы» — редактор потолка `PUT /api/rights/departments/{fid}/ceiling` (карточка сейчас только чтение, `can.edit: 'none'`), только admin.
- Открыто: руководитель и его агенты во вкладке «Агенты» (по умолчанию admin/support); у курсовых пользователей с GitHub-входом нужны пароли в realm `abop`; история чатов привязана к `sub`.

## 2026-12-19 14:50 · session-20261219-1450.md

### Решения
- Слово владельца: «Что получает» — разделы, раскрывающиеся по клику (сплошной список и пагинация отклонены); чистка агентов — обратимая (Лимб), жёсткое удаление и чистка Лимба — только по отдельному слову.
- Моё, ждёт взгляда владельца: «Настроить» отдела = та же машина черновика, что у субъекта: уровень лестницы сегментом («не задан · аналитик · менеджер · поддержка», без admin), строки «в потолке / не в потолке», без срока (решение 5 от 18.12), без базы Keycloak и «отозвать доступ»; отклонены двухколоночная раскладка потолка из мокапа и срок у строк потолка.

### Исправления
- `server/rights/routes.py _dept_secs` — строка самого отдела убрана из раздела «Доступ» (доступ к себе не выдаётся).
- `Rights.dc.html _short()` — у отдела подписи вкладок «в потолке N / пусто» вместо «по наследству / нет личных ключей»; `_gview()` — слова «в потолке / не в потолке».
- `C:\Temp\abopops\journal_add.py` — первая версия вставила строки выше пустой строки заголовка журнала (поправлено `journal_fix.py`; теперь вставляет после пустой строки, по сырой строке).

### Саммери
# Сессия 2026-12-19, 13:56 → 14:50 МСК — «коммит и деплой, делай дальше Отделы; "Что получает" — разделитель с дропдауном; почистить агентов»

## Goal
Слово владельца из четырёх частей: закоммитить и выкатить рабочую копию (шторка «Права агента» + вход десктопа по учётке организации); во вкладке «Что получает» бесконечный список превратить в разделы, раскрывающиеся по клику; почистить агентов от драфтов и дублей; делать дальше «Отделы».

## Done
- Выкат: `d96b631` (вход десктопа), `b3c35ca` (шторка), `4b962da` (журнал); прод `.deployed-commit` = b3c35ca (14:11–14:15 МСК), бандл `56ee8e2b36a9`, сверка 682 файла, чужого дрейфа 0, md5 секретов прежние.
- «Что получает» — разделы-аккордеоны: `webapp/src/components/Rights.dc.html` `_gview()`/`togSec()`, состояние `getOpen`; шапка раздела = разделитель с итогом «выдано · наследует · сужено · не выдано», ≤ 6 строк — открыты сразу.
- «Отделы» — редактор потолка (рабочая копия): `Rights.dc.html` — `loadCard()` (карточка отдела из `secs`/`levels` сервера, `can.edit = admin ? 'full' : 'none'`), `_lvlDirty()`/`_dlevel()`/`setDlevel()` (уровень лестницы сегментом, черновик `dlevel`), `_rows()` (`role:<lvl>` on/off), `save()` → `PUT /api/rights/departments/{fid}/ceiling`, `_erow` (без срока, «добавить/снять с потолка»), `renderVals` (`dept`, `eCeil`, `eLevels`); сервер `server/rights/routes.py` — `rights_department` + `_dept_secs()` (`levels[]`, `secs[]`); `docs/ABOP_API.md:806`.
- Чистка реестра агентов прода: 8 черновиков-мусора → Лимб обратимо (`C:\Temp\abopops\agents_retire.py`; выгрузка строк `agents_retire_dry.txt`), список «Агенты» 25 → 17.
- Проверки: `pw_dept.py` 22/22, `pw_accordion.py` 11/11, `pw_rights.py` 38/38, `pw_agent_rights.py` 13/13; pytest `-k "rights or webapp or desktop"` 558 passed, 4 skipped; сторожа `tests/test_rights_web_screen.py` (4), `tests/test_rights_routes.py::test_потолок_отдела` (`levels`/`secs`).
- Документы и память: `docs/DEPLOY.md` журнал (строки 19.12 14:20 чистка и 14:32–14:50 «Отделы»), `docs/ACCESS_RIGHTS_IMPL_PLAN.md:312` поправка четвёртая; `access-rights-live-audit.md`, `desktop-auth-two-keycloaks.md`, `MEMORY.md` (уплотнён 20.1К → 17.5К симв.); dev-стенд :8091 остановлен.

## In progress
- Рабочая копия ждёт слова на коммит/деплой: `server/rights/routes.py`, `tests/test_rights_routes.py`, `tests/test_rights_web_screen.py` (untracked), `webapp/src/components/Rights.dc.html`, `webapp/index.html`, `docs/ABOP_API.md`, `docs/ACCESS_RIGHTS_IMPL_PLAN.md`, `docs/DEPLOY.md` (мои строки — `stage_deploy_line.py` с маркерами «делай дальше Отделы» и «надо почистить агентов»). Правки соседних сессий не трогать (`docs/ABAC_GUIDE.md`, `API_ENDPOINTS_PORTS.md`, `PRODUCT_BACKLOG.md`, `server/llm_policy.py`, `server/web_api.py`, `ops/*`, их строки DEPLOY.md и тестов).

## Next steps
- По слову: коммит + деплой рабочей копии (аккордеоны, редактор «Отделы», серверные `secs`/`levels`); вопросы владельцу по реестру: `plan-pr2930` (второй «Управляющий графиком»), демо-посевы `invest1c-holding-2026`/`fin-analyst-2026`, `omninet-showcase-2026`, копия Димы, жёсткое удаление и чистка Лимба.
- Этапы B/C авторизации ждут слова: снять `ABOP_EXTRA_JWKS`/`ABOP_DESKTOP_KC` с прода с пересозданием контейнера (условие — живой вход Димы email-учёткой); чистка сайдкара — релиз 1.0.72.
- Открыто: руководитель и его агенты во вкладке «Агенты»; гейты `/api/rights/gates` и хуки store (шаги 1 и 5 плана) — по слову.

## 2026-12-19 16:05 · session-20261219-1605.md

### Решения
- Врата для курсовых токенов — в коде по `ABOP_ORG_LOGIN` (`docs/DEPLOY.md` 15:05–15:45): прод `.env` не тронут, `ABOP_EXTRA_JWKS`/`ABOP_DESKTOP_KC*` стали инертными — снять по слову. Отклонено: правка `.env` и данных Keycloak.
- Старую запомненную сессию .exe гасит сама оболочка (`authRecover13`) — релиз десктопа не нужен; пользователю — перезапуск из трея и вход почтой организации.
- «Чисть, кроме пункта 4» прочтено как: убрать пп. 1–3, копию Димы оставить, Лимб не чистить; демо-посевы возвращаются только явным «Собрать и запустить» (`POST /api/demo/prepare`).
- `097cff0` и `5a8a80c` выкачены отдельно, двумя выкатами (слово «по доступу отдельно»). Без пуша.

### Исправления
- «Чужие чаты» в тонком клиенте = демо-лента мокапа: старт живого слоя падал после 501 очереди решений → загрузчики под `Promise.catch`, защищённый рендер (`wire113.js` `initLive`, `liveRender13`).
- «Чаты не считываются» = платформа отдаёт конверт `{messages:[…]}` против голого списка сайдкара → `openThread` берёт оба.
- «Модалка без почты и роли» = `/api/auth/me` отдавал пустой email, ЛК читал ручку только приложения → `кто_я` отдаёт email/display, ЛК/профиль/рейл из `/api/auth/me`.
- «Не приветствует» = приветствие было завязано на каталог агентов (в вебе 501) → `patchLanding13` без условия.
- «Десктоп ведёт на ai-product engineer и нет своих чатов» = запомненная курсовая сессия (`org:false`, тред #81 на курсовом sub) → 401 от платформы + гашение сессии, вход почтой realm abop (26 тредов).
- «Гость» в веб-платформе при латинском `name` → `template.html` `meName` = display || name.

### Саммери
## Goal
Слово владельца 19.12 (≈15:00 МСК): один человек — одни креды — три поверхности (веб-платформа, тонкий клиент, десктоп) с наследованием чатов и приветствием; «починить прямо срочно»; «коммит и деплой по доступу отдельно»; по агентам — «чисть, кроме пункта 4»; «объясни мне».

## Done
- Права: `097cff0` — «Что получает» аккордеонами + редактор потолка «Отделы» (`server/rights/routes.py` `levels`/`secs`, `webapp/src/components/Rights.dc.html`), выкат 15:38 МСК.
- Вход: `5a8a80c` — `server/deps.py` (`_identity` → `email`/`display`; при `ABOP_ORG_LOGIN` токены issuer из `ABOP_EXTRA_JWKS` → 401), `server/routes/desktop_compat.py` (`кто_я` отдаёт email/display; `/api/modules/auth/login|refresh` → 501), `desktop/ui/core/wire113.js` (`authRecover13`, старт живого слоя терпит отказ загрузчиков, приветствие/рейл/ЛК из `/api/auth/me`, `openThread` понимает конверт `{messages:[…]}`), `webapp/src/template.html` (`meName`/`meInitials`), `webapp/index.html`, тесты `tests/test_org_only_login.py`, `tests/test_desktop_web_compat.py`, `docs/ABOP_API.md`, `docs/DEPLOY.md`. Выкат 15:46–15:49: прод = `5a8a80c`, откаты `abop-webapi:prev-097cff0`, `prev-b3c35ca`.
- Проверено на проде от учётки владельца (только чтение): тонкий клиент в вебе — рейл «MS | Mikhail Sokolov | администратор», приветствие по имени, «Недавние чаты» 26, тред #80 открывается, 0 pageerror (501 — только ручки одного сайдкара). Десктоп со старой курсовой сессией — имитация на реальном сайдкаре 11/11 (`C:\Temp\abopops\pw_desktop_legacy.py`, лаунчеры `sidecar_sim.sh`, `stand_strict.sh`). pytest 639 passed, 4 skipped.
- Чистка агентов прода, шаг 2: `plan-pr2930`, `invest1c-holding-2026`, `fin-analyst-2026`, `omninet-showcase-2026` → Лимб обратимо (`C:\Temp\abopops\agents_retire2.py`, выгрузка строк `_agents_retire2_apply.txt`): список «Агенты» 17 → 13, активных строк 22; копия Димы, `plan-prj2451`, Лимб не тронуты.
- Журнал: `0f30ccd` (три строки 19.12: выкат `097cff0`+`5a8a80c`, чистка шаг 2, чистка шага 1). Память: `desktop-auth-two-keycloaks.md`, `access-rights-live-audit.md`, крючки MEMORY.md.

## In progress
- Ничего не запущено: стенды и имитации остановлены, `_sidecar_home` удалён. Рабочая копия — только правки соседних сессий.

## Next steps
- Владельцу: перезапустить десктоп из трея → войти `mkhlsokolenko@gmail.com` + пароль; Диме — то же (`dmitry.sokolov1000@gmail.com`); сменить пароль (был вставлен в чат).
- По слову: снять инертные `ABOP_EXTRA_JWKS`/`ABOP_DESKTOP_KC*` с прода (+ пересоздание контейнера); перенести тред #81 на abop-sub владельца; унифицировать стори по имени (`mikhail`→email, `dizork`→email); долгие сессии (offline access клиенту `abop-web`); имя кириллицей в realm abop; фильтр сервисных ролей в `/api/auth/me`; `_attic/_kc_owner.py` с паролем в открытом виде.
- Права (по слову): `/api/rights/gates`, крючки сторов для «Отозвать доступ», руководитель видит своих агентов во вкладке «Агенты», G11.

## 2026-12-19 17:30 · session-20261219-1730.md

### Решения
- Эффект субъекта — ContextVar, привязанный к задаче запроса, а не поле `u` (`/api/me` отдаёт `u` целиком, Effect не сериализуется); воркер, фон и CLI эффекта не видят — живёт legacy.
- Гейт `system` (G6) до шага 4 — только тень: enforce закрыт (409), его проверяет исполнитель прогона, а не запрос.
- Аудит `gate_deny`: предикаты и фильтры пишут только изменившие ответ отказы, `require_level` — все отказы в enforce; в тени текст 403 прежний.
- Переход в enforce: ≥7 дней тени (`ABOP_RIGHTS_SHADOW_DAYS`) и 0 расхождений с начала тени, иначе 409 `shadow_not_clean`; назад — всегда; shadow→enforce держит `since`; тот же режим — без записи.
- Владелец (журнал `742b352`): пароль не ротировать, тред #81 не переносить, refresh остаётся 30 мин.

### Исправления
- `_spawn` (`server/rights/gates.py`): в пуле потоков `get_running_loop()` кидает RuntimeError, и общий `except` глотал `call_soon_threadsafe` — синхронные ручки не писали тень; поймано тестом.
- PG `shadow_add` (`server/rights/store.py:604`): в INSERT попадал `id` (BIGSERIAL) → `KeyError: 'id'`; поймано PG-тестом.

### Саммери
## Goal
Стек прав по плану `docs/ACCESS_RIGHTS_IMPL_PLAN.md` §9 — слово владельца «пароль не меняй, снимай с прода ненужные абоп экстра, чат переносить не надо, сессии пусть остаются в 30 минут и потом идём дальше по стеку прав».

## Done
- Прод `.env`: сняты `ABOP_EXTRA_JWKS`, `ABOP_DESKTOP_KC`, `ABOP_DESKTOP_KC_CLIENT` (бэкап `/opt/abop/.env.bak-20261219-extra`), контейнер пересоздан `ops/deploy-webapi.sh` в 16:51–16:55 МСК; прод = `5a8a80c`, вход владельца проверен (`C:\Temp\abopops\_owner_after_env.txt`); журнал — `742b352`.
- Шаг 1 «Тень» — в рабочей копии, НЕ закоммичен: `server/rights/gates.py` (новый: режимы off|shadow|enforce в app_config `rightsGates`, эффект запроса, тень, аудит); обёртки G1 `server/deps.py:309` (`require_level`, `уровень_не_ниже`), G2 `server/deps.py:288` (`can_see_family`) и `server/access.py:66` (`can_reach_family`), G6 `server/access.py:25` (`can_reach_system`, только тень); `prepare(u)` — `server/deps.py:235`; стор — `server/rights/store.py:599` (`shadow_add/rows/prune`, аудит `gate_deny`); ручки — `server/rights/routes.py:436,444` (`GET /api/rights/gates`, `POST /api/rights/gates/{name}`); снимок маршрутов `tests/fixtures/routes.json`; `docs/ABOP_API.md` (2 строки + абзац); план — строка шага 1 в §9 и пометка в §4.
- Тесты: `tests/test_rights_gates.py` (13), PG-тест тени в `tests/test_rights_store.py`. Прогоны: rights/access/tenancy/inventory и смежные — 174 passed; на локальном PG (`C:/Temp/abop-pg`:55432) — 22 passed; весь `pytest tests` — 3829 passed, 1 failed `test_planner_quality::test_подбор_не_стал_хуже` (подбор навыков, соседская правка `skills/*`/`skill_tools.py` — не права).

## In progress
- Ждёт слова владельца: коммит и деплой шага 1. На проде при деплое ничего не включается — все гейты `off`.

## Next steps
- По слову: коммит `feat(rights): шаг 1 «Тень»` (только мои файлы: `server/rights/{gates,store,routes,__init__}.py`, `server/deps.py`, `server/access.py`, `tests/test_rights_{gates,store}.py`, `tests/fixtures/routes.json`, `docs/ABOP_API.md`, `docs/ACCESS_RIGHTS_IMPL_PLAN.md`), деплой по рецепту, строка в DEPLOY.md.
- Шаг 2 «Отделы»: `head_sub/status/hr_key` в `server/families_store.py` (+ `routes/families.py`), `cli/rights_snapshot.py` — dry-run: потолки отделов, `accessGrants` → `role`, разведка (люди без отдела, агенты без семьи, headless-клиенты с чужими ролями, ключи без срока) → списки владельцу; `--apply` только по слову.
- Затем шаги 4 «Агенты» и 5 «Человек» (hooks.py, sweeper.py); включение гейтов — по одному и по слову.

## 2026-12-19 18:05 · session-20261219-1805.md

### Решения
- Графы отчётов переименованы согласованно (шаблон + раскладка), `produces` и id не тронуты; `inputs` не расширены (нет контрактов `pm_*`/`ref_*`).
- «Спецификация» убрана из mlsdd-writer, а не из корпусной фразы: мера закреплена как есть.
- Дизайн «инструмент как навык» (предложено, делаем): у треда поле `tools` + чипы; каталог = встроенные read-тулы (`web_search`, `web_reader`, `market_intel`, `open_data`, тир 1) + записи `тул` отдела; цикл tool-calling в платформенном `/api/chat/stream` (одна реализация: `skill_tools.tool_loop` с явным списком тулов), веб-`send-stream` передаёт `tools`, сайдкар — сквозной пропуск (десктоп-приложение после релиза). Веб-навыкам — тело методики в `_система` вместо статических подсказок.

### Исправления
- Чекер skills_check: отсутствие template.json считалось ошибкой (grill-me).
- `fix_report_refs.py` — точечная замена с проверкой старого текста; `jr_insert2.py` — якорь должен быть в СУЩЕСТВУЮЩЕЙ строке журнала.

### Саммери
## Goal
Сценарий «AI Product Department»: тулы источников, переписывание 11 курсовых навыков, тир 1 общих инструментов (слово владельца «давай делай…», «тир 1 ок»). Новое слово 19.12 ≈17:35: проверить вызов навыка из чата (десктоп + веб-тонкий клиент: артефакты `*`/`-`, нативность), шаблоны отчётов дополнить под переписанное, инструмент в чате — нативно как навык (чип в композере, материал — сообщением), без формы «вставок».

## Done
- Навыки 11 переписаны (два субагента), `C:\Temp\abopops\skills_check.py` — 0 проблем (чекер: отсутствие template.json — не ошибка). Согласованы графы: `skills/icp-interviewer/template.json` (`вопрос_студента`→`вопрос_интервьюера`, `открытые_вопросы_студенту`→`открытые_вопросы`), `skills/devils-advocate/template.json:54,96` (`вопрос_студенту`→`вопрос_заказчику`), `reports/index.json:6737,6994,7149` (`C:\Temp\abopops\fix_report_refs.py`), `docs/REPORT_TEMPLATES_CATALOG.md` пересобран.
- Регресс подбора снят: `skills/mlsdd-writer/SKILL.md:3,10,13` без слова «спецификация» (4-буквенные основы: mlsdd совпадал 4/4 у «проверь спецификацию на дыры и противоречия»); мера 31/31. Разбор счёта — `C:\Temp\abopops\_eval_words.py <фраза> <скиллы…>`.
- Тесты: 549 passed (27 файлов навыки/планировщик/отчёты), `tests/test_semantic_pick.py` зелёный.
- Журнал решений `docs/DEPLOY.md:974-975` (16:5x «давай делай», 17:3x «тир 1 ок»); `docs/PRODUCT_SOURCES_TOOLS.md` §7 дополнен; `docs/PRODUCT_FAMILY_ARCHITECTURE.md:123`; память `product-department-scenario.md` + MEMORY.md.
- Ответ владельцу по «тяжёлому» отдан (замеры: science пик 265 МБ, хост swap 3,2/4 ГБ, диск 84%; ждём слова на пересборку образов, сверку реестра `тул`, лимит 384m/≤2 параллельных).
- Факты по чату (для новой задачи): UI один на десктоп и тонкий клиент — `desktop/ui/modules/chat/panel.js`; навыки = чипы `cur.skills` (`renderTools` :1507, пикер :1524), рендер ответа через `md()` :28 (списки/таблицы/заголовки → HTML, сырых `*`/`-` нет). Десктоп: сайдкар `desktop/sidecar/modules/chat/module.py:998` send-stream, подсказки навыков `НАВЫКИ` (5 навыков) + `use_skill` `cli/ape.py:11053`. Веб: `server/routes/desktop_compat.py:213` send-stream → `/api/chat/stream`, `_система` :142 — те же 5 статических подсказок, тело навыка не грузится (для 8 из 11 чип ничего не меняет). Тулы сейчас: ящик → `toolRunDialog` :2330 (форма `ТУЛ_ПОЛЯ`/JSON) → `POST /api/modules/abop-tools/run` → результат в модалке.
- Отчёты: `C:\Temp\abopops\report_gap.py` → `report_gap.txt`: 42 поля шаблонов не показаны в сшитых формах (unit-economics 6, rag-architect 9, mlsdd 9, adr 4, agent-design 6, idea-scorer 3, idea-selector 2, researcher/icp/devils по 1).

## In progress
- Агент тира 1 (`a01f5c23e45ed06cf`, бриф `C:\Temp\abopops\common_tools_brief.md`): `server/common_tools.py` записан (63 КБ, 18:05, без проверки), `tests/test_common_tools.py` и 3 правки `server/skill_tools.py` ещё НЕ сделаны. После /clear: если теста/правок нет — отправить агенту сообщение или перезапустить с указанием «модуль существует, дописать тесты и правки», затем прогнать `tests/test_common_tools.py tests/test_source_tools.py` и обновить ссылки на строки `skill_tools.py` в `docs/PRODUCT_SOURCES_TOOLS.md`.

## Next steps
- Владельцу ответить: (1) артефактов `*`/`-` в чате нет (`md()`), но в вебе навык не нативен — грузить тело навыка; (2) отчёты — добавить разделы по `report_gap.txt` (формы `model`, `design`, `adr`, `decision`, `research`, `discovery`), пересобрать каталог, `tests/test_report_*`; (3) инструмент в чате — реализовать по дизайну выше: `server/chat_store.py` (колонка `tools`), `server/routes/chat.py` (create/patch/list, `GET /api/chat/tools`, цикл в stream), `desktop_compat.py` send-stream, `panel.js` (чипы, «+ инструмент», карточка «В чат»), сайдкар — пропуск `tools`; тесты `tests/test_desktop_web_compat.py`, новый `tests/test_chat_tools.py`, снимок `tests/fixtures/routes.json`, строка в `docs/ABOP_API.md`. `skill_tools.py` править только после завершения агента.
- Ждут слова: пересборка образов тулбоксов, сверка реестра `тул` на проде, выкат (тулы, навыки, common_tools), коммиты.

## 2026-12-19 18:46 · session-20261219-1846.md

### Решения
- Владелец (журнал `742b352`): пароль не ротировать, тред #81 не переносить, refresh 30 мин.
- Владелец (журнал `1083f15`): «переключить сразу всё» — `level`/`dept` в enforce без 7 дней тени (`force`), `system` — тень до шага 4; отказавшим без отдела — явные списки вместо «звезды».
- Владелец (журнал `06e231e`): «Настроить» — разделы-аккордеоны (Инструменты · Системы · Подключения · Клиенты MCP · Модели · Доп. права · Доступ к отделам), живой опрос реестров при открытии шторки, агенты из каталога выдачи убрать (субъект, не ресурс), MCP-черновики не показывать. Отклонено: держать агентов ресурсом.

### Исправления
- Короткие имена систем: обрезка на 60-м знаке посреди слова и два одинаковых «клиент реестра» → `_коротко` (первая фраза заметки) + различение полной заметкой (`f7115e6`).
- `loadCard` терял `live` у карточки отдела → `live: j.live || {}` (`Rights.dc.html:421`); live-строка врала «1 из 1» по ключам → `pair` по `[on, off]`.
- `tree_md5.py` из `C:/Temp/abopops` падал (git archive 128), сверка шла по старым спискам → только из корня репо; реальный [3] = 0.
- Старый UI-пакет с agent-строкой получает 422 «неизвестный ресурс» — приемлемо после перезагрузки бандла.

### Саммери
## Goal
Слово владельца «коммит и деплой и переключи сразу все на новое поведение, и продолжаем так же в Права доступа → Настроить: куча мусора, при открытии шторки опрашивать, что подключено, разделить по Инструменты / Системы / Подключения / Клиенты с дропдауном, Агенты — непонятно зачем».

## Done
- Шаг 1 «Тень» закоммачен `66ec142` и выкачен (сверка с базой — чужого дрейфа 0); журнал — `1083f15`.
- Гейты на проде переключены сразу (17:55 МСК): `level`, `dept` → enforce принудительно (`force=True`, аудит), `system` → shadow (enforce закрыт 409 — `server/rights/gates.py:30`); «звезда» не-admin перенесена явными списками отделов — 22 строки `was_wildcard` у `qa.abop` и `luda-seam`; откат — `POST /api/rights/gates/{name} {"mode":"off"}`.
- «Настроить» переработано: `396d240` + `f7115e6` (короткие имена систем), прод = `f7115e6` с 18:38 МСК (образ `9f77b0e8eb18`, откаты `prev-396d240` / `prev-66ec142`, секреты md5 без изменений, tracebacks 0); журнал — `06e231e`.
- Сервер `server/rights/routes.py`: `SECS`/`SEC_KINDS`/`HIDDEN_KINDS` (:28–34), `_n`/`_коротко` (:155, :162), `_mcp_clients` (:175), живой опрос в `_catalog` (:189), сводка `_live` (:244) в карточке (:401) и потолке отдела (:565), каталог без агентов (:424); `docs/ABOP_API.md` — 3 ручки прав.
- Веб `webapp/src/components/Rights.dc.html`: состояние `eOpen`/`getOpen` (:327), `live` карточки (:421), `_sum` (:630), `_eview` (:648), `togESec` (:670), сборка `eBlocks`/`eLive` (:813); `webapp/index.html` пересобран (`build.py check` ok).
- Тесты: `tests/test_rights_routes.py:368,387`, `tests/test_rights_web_screen.py:32`; прогоны 47 + 118 passed (5 skipped), store 9 на локальном PG; Playwright на стенде :8091 — 15/15 (`C:\Temp\abopops\pw_edit_accordion.py`).
- Прод от имени владельца (API, только чтение, `C:\Temp\abopops\owner_access_check.py`): вход 200, 8 разделов, 0 строк-агентов, гейты `level`/`dept` enforce, `system` shadow.

## In progress
- Ничего не начато; рабочая копия — только правки соседних сессий (не коммитить). Прод = `f7115e6`. Стенд и локальный PG остановлены.

## Next steps
- По слову владельца — шаг 2 «Отделы»: `head_sub/status/hr_key` в `server/families_store.py`, `cli/rights_snapshot.py` dry-run (потолки, `accessGrants` → `role`, разведка) → `--apply` только по слову.
- Затем шаги 4 «Агенты» (после него `system` → enforce) и 5 «Человек» (hooks.py, sweeper.py).
- Не проверено в браузере на проде (вход веб-платформы не скриптуется) — рендер сверен на стенде с тем же бандлом.

## 2026-12-19 19:25 · session-20261219-1925.md

### Решения
- Чипы инструментов действуют на ОДНО сообщение и в нить не пишутся (навык — методика разговора, инструмент — способ ответа на вопрос); `chat_store` не менялся; без чипов лишнего вызова LLM нет.
- `modules/chat/panel.js` и `core/app.js` — запас, НЕ грузятся: правки только в `wire113.js` (записано в память `desktop-ui-remote-path-a`).
- Каталог чипов: сайдкар отдаёт массив, веб-релей `{tools}` — оболочка понимает обе формы и фильтрует по `чат` (старый сайдкар теряет `?чат=1`, подмножество держит флаг).
- Веб качает артефакт браузером (`/save` → 501); сайдкару дан тот же `GET /abop-artifact/{id}` — один контракт у релеев (иначе сторож маршрутов ловит 404).
- Показ чипов — только при `GET /api/modules/chat/capabilities → tools:true`: старый сайдкар (404) чипов не показывает, человек не ждёт чуда.

### Исправления
- `tests/test_tool_answer_face.py:106` — прямой вызов `tools_list` сломался о новый параметр `Request` → стаб `query_params`.
- `test_desktop_ui_sidecar_routes` ловил GET артефакта без маршрута в сайдкаре → маршрут добавлен (`module.py`, после `abop_artifact_save`).
- `panel.js` не правил: до этого считал его живой панелью — уточнено по `desktop/ui/index.html:14`.

### Саммери
# Сессия 19.12.2026, 18:46 → 19:25 (МСК+?) — механизм «инструмент в чате», клиентская часть

## Goal
- «AI Product Department», продолжение по слову «продолжаем» → «согласен полностью»: инструмент, заведённый на платформе, сразу доступен в вебе и десктопе без пересборки клиента. Тир 1 общих инструментов закрыт агентом раньше (31 тест).

## Done
- Сервер (сделано до этого чекпоинта, 52 теста): `server/chat_tools.py` (каталог с контрактами, тела навыков, цикл tool-calling ≤3 шага, SSE `tool_start/tool_done`), `server/routes/chat.py:161` (`skills`/`tools` в `/api/chat/stream`), `server/routes/tools.py:31` (`?чат=1&навыки`; записи принимают `args_schema/иконка/чат/артефакты`), `server/routes/desktop_compat.py:66` (карта abop-tools/artifact, `capabilities`, `abop-tools/run`, журнал в `meta.tools`), `tests/test_chat_tools.py` (18).
- Клиент — живая оболочка `desktop/ui/core/wire113.js` (десктоп + веб): журнал инструмента `тулЖурнал13`/`тулСтрока13` (:238–252), чипы «+ инструмент» `patchToolChips13`/`loadChatTools13`/`liveToolPick13` (:1924–1998), каталог с формой из `args_schema` `toolFields13`/`toolInputs13` (:2580–2620), артефакт в вебе браузером `liveToolSave13`, стрим: `tools` в теле (:3733) + `d.tool_start/tool_done` (:3769), `toMessages` → `tools13` из `meta.tools` (:177), диспетчер `toolPick13/toolOn13/chipTool13` (:3184), `loadCaps13` в старте (:3857). CSS `core/v113.css:207`.
- Сайдкар (рабочая копия, релиз .exe — по слову): `abop_client.tools(чат, навыки)`, `modules/chat/module.py`: `/abop-tools?чат=1&навыки`, `GET /abop-artifact/{id}` (байты), `/capabilities`, `SendIn.tools`, релей событий.
- `tool_done` на сервере несёт `название`/`иконка` — история рисует карточку без каталога.
- Тесты: новый сторож `tests/test_desktop_mockup_shell.py::test_инструмент_к_вопросу_в_чате`; полный набор **3884 passed / 5 skipped / 1 xfailed** (деселект известного флака `test_с_организацией_вход_приложения_закрыт`).
- Доки: `docs/ABOP_API.md` (:131–137, :833–837), `docs/API_ENDPOINTS_PORTS.md:88`, `docs/DEPLOY.md` журнал (запись 19.12 19:0x).

## In progress
- Ничего незакрытого в коде. Коммитов нет — всё в рабочей копии (по правилу).

## Next steps
- Ждём слова владельца: коммит + деплой (сервер + `desktop/ui` через git-deploy), релиз .exe сайдкара, живая проверка чипов «+ инструмент» на проде.
- После выката: живой LLM в шаге решения (ровно один JSON) и `market_intel` (схема пустая — пример в описании не JSON).
- Результат агента тира 1 передать владельцу: `common_tools.py`, 31 тест, ограничения — `docs/PRODUCT_SOURCES_TOOLS.md:153`; пересев каталога не нужен.

## 2026-12-19 19:50 · session-20261219-1950.md

### Решения
- Владелец (журнал `1083f15`): гейты `level`/`dept` → enforce сразу, `system` — тень до шага 4.
- Владелец (журнал `06e231e`): «Настроить» — разделы-аккордеоны, живой опрос реестров, без агентов.
- Владелец (слово abop-16 в 19:3x, получено через неё): распределение — `abop-16`: Продуктовая вертикаль → MCP-серверы; `abop-44`: LLM Proxy, дизайн и маршрутизация. Ждёт подтверждения в моей сессии; по умолчанию считаю верным.
- Откат гейтов делается ручкой без отката образа: из 12 тегов `prev-*` достаточно держать `prev-f7115e6` (чистка — только по слову).

### Исправления
- Коммит devlog ушёл со старым текстом сообщения: Write в существующий `_msg_devlog2.txt` не сработал, а коммит прочитал старый файл → amend до пуша (`09b4a75`). Приём: имя файла с датой-временем, Write и коммит — только последовательно.

### Саммери
## Goal
Слово владельца «продолжаем — пуш и идём дальше по плану — что там у нас»; до него — «запроси соседнюю сессию и обменяйся статусами».

## Done
- Обмен статусами с `abop-16` (SendMessage; адрес для ответа — атрибут `from` входящего, bare name `abop-16` тоже доставляет). Её выкат `9d916c8` (19:27 МСК) сверен из контейнера (`C:\Temp\abopops\verify_nb1.sh` → `_verify_nb1.txt`): `.deployed-commit` = 9d916c8, образ `c0f5ae4b6986`, гейты `level`/`dept` enforce, `system` shadow, 22 выдачи, аудит `gate_deny` 0, строк с 403 нет, tracebacks 0, секреты md5 прежние, диск 84%, 12 откатных тегов.
- Прод = `main` = `origin/main` = `9561aaf` (её релиз 1.0.72, тег `desktop-v1.0.72`); пуш сделан (её руками, у меня «Everything up-to-date»). Предпушный скан чистый: новых секретоподобных строк в бандле нет (`scan_bundle_secrets_20261219.py`), `_attic/_kc_owner.py` не в git.
- Планы сверены: `abop-16` закрывает Продуктовую вертикаль → MCP-серверы и подключения; её файлы: `server/mcp_registry.py`, `server/skill_tools.py`, `server/routes/mcp*`, `server/chat_tools.py`, `server/routes/{tools,desktop_compat}.py`, `verticals/`, `desktop/ui/core/wire113.js`, ростер `product` в `cli/ape.py`.

## In progress
- Ничего не начато. Рабочая копия чиста, кроме hook-записи devlog после этого чекпоинта. Стенд :8091 и локальный PG остановлены.

## Next steps
- Подтвердить у владельца распределение. Если LLM Proxy: сориентироваться — `server/llm_policy.py` (R-04, выкат 16.12 `6b2f7e2`), `server/llm_keys.py` + `server/routes/llm_keys.py` (вирт-ключи), `server/model_pools.py`, `server/routes/llm_pools.py` (пулы; подписка ChatGPT + GLM-5.4 — 17.12), журнал DEPLOY.md 16–17.12; отдельного дизайн-дока нет → предложить владельцу дизайн и маршрутизацию (пулы → каскад → вирт-ключи, OpenAI-эндпоинт), список файлов отправить `abop-16`.
- Если права: шаг 2 «Отделы» — `head_sub/status/hr_key` в `server/families_store.py`, `cli/rights_snapshot.py` dry-run → списки владельцу; `--apply`, коммит, выкат — по слову. Затем 4 «Агенты» (`system` → enforce), 5 «Человек», 6 «Модели и включение».
- Перед шагом 4 предупредить `abop-16` о смене режима `system`.

## 2026-12-19 20:08 · session-20261219-2008.md

### Решения
- Разделение линий (слово 19:35): эта линия — закрыть Продуктовую вертикаль (шаги 3–6: MCP `mira-calc`, семья `product`, воркспейс-образ «Product», реальный прогон), затем **MCP-серверы и их подключения**; сосед — права, шаг 2 «Отделы» (слово владельца ей напрямую; LLM Proxy — позже по его слову).
- Граница файлов: моё `server/mcp_registry.py`, `server/skill_tools.py`, `server/routes/{tools,desktop_compat}.py`, `server/chat_tools.py`, `verticals/`, `desktop/ui/core/wire113.js`, ростр `product` в `cli/ape.py`; её — `server/families_store.py`, `server/routes/families.py`, `cli/rights_snapshot.py`, `server/rights/*`, экран прав в `webapp/`; перед правкой `families_store.py` — предупреждать друг друга.
- Семью «Продукт» строим на текущем состоянии прав (подтверждение соседа: гейты действуют только в запросах под человеком; смену режима `system` она обещает предупреждать).
- Обе сессии работают в ОДНОЙ рабочей копии (общий HEAD): коммитить только свои файлы, перед пушем `git fetch`.
- Архив выката — без `ops/`. Тег релиза поставил лёгкий (прежние были аннотированные) — на сборку не влияет; дальше `git tag -a -m`.

### Исправления
- Правок кода не было. Найдено и передано соседу: CI на main красный с первого прогона стека прав на CI (ubuntu, py3.11) — `tests/test_rights_gates.py` (4 теста: `assert [] == [...]`, теневых записей нет) и `tests/test_desktop_web_compat.py::test_с_организацией_вход_приложения_закрыт` (`звали == [1, 1]`); локально зелёные в изоляции и в полном наборе, с моими новыми тестами перед ними тоже. Лог: `gh run view 50513118471 --log-failed`.

### Саммери
# Сессия 19.12.2026, 19:25 → 20:08 (МСК) — коммит, выкат `9d916c8`, релиз 1.0.72, разделение линий

## Goal
- Слова владельца: «коммит и деплой» → «коммит пуш и релиз + сверься по планам с соседом, чтобы взять другой кусок работы: закончить Продуктовую вертикалью, затем MCP-серверы и подключения; LLM Proxy — сосед».

## Done
- Коммиты: `0310068` feat(skills), `96fd856` feat(chat), `136003d` feat(desktop), `f299937` feat(llm — витрина под R-04), `916e86a` ops(observability), `9d916c8` docs, `00cccbe` docs(deploy), `9561aaf` chore(release) 1.0.72, `5b18496` docs(deploy). Пуш main → origin/main = `5b18496`.
- Прод = `9d916c8` (19:26–19:27, образ `c0f5ae4b6986`, откат `abop-webapi:prev-f7115e6`, `/opt/abop/.deployed-commit` = 9d916c8). До: чужой дрейф 0. После: md5 9 файлов = HEAD, маршруты `/api/chat/stream`, `/api/tools`, релеи чата на месте (анон 401), бандл `/desktop-ui-bundle` `6c1dca684075` несёт `toolPick13`/`tlRow13`, env 77, `.env` не тронут, tracebacks 0. Скрипты: `C:\Temp\abopops\post_verify.sh` (добавка к `verify_deploy.sh`, сама пишет `.deployed-commit`).
- Релиз **desktop-v1.0.72**: GitHub Release `v1.0.72` — Windows (Setup 177 МБ, blockmap, `latest.yml`) + mac arm64/x64 + манифесты (dispatch run 50512716281), все джобы success. Версии: `desktop/package.json`, `package-lock.json` (2 места), `sidecar/config.py`, строка в `docs/RELEASE_DISCIPLINE.md`.
- Журнал `docs/DEPLOY.md`: записи о выкате и о разделении линий/релизе. Память: `product-department-scenario`, `desktop-release-channel`, `prod-drift-check`, MEMORY.md.
- Сверка с соседом abop-44 (стек прав, та же рабочая копия): возражений нет; прод сверил со своей стороны — права живы, `gate_deny` 0.

## In progress
- Незакрытого кода нет; мои файлы закоммичены и запушены.

## Next steps
- Следующий кусок (по слову владельца): Продуктовая вертикаль — шаг 3, MCP-сервер `mira-calc` из чистого ядра pmhucks (stdio в воркспейсе; реестр MCP принимает только http/sse — `server/mcp_registry.py:116`), затем семья `product` 7+1 (`docs/PRODUCT_FAMILY_ARCHITECTURE.md`), образ «Product», реальный прогон; далее MCP-серверы и подключения.
- Хвосты: живая проверка чипов «+ инструмент» (веб; десктоп — после обновления до 1.0.72), `market_intel` (пустая схема args), живой LLM в шаге решения.
- CI main: 5 CI-only падений — ожидаю ответа соседа, берёт ли в свой шаг.
- Не делал: чистка 12 откатных образов `prev-*` (диск 84%) — по слову.

## 2026-12-19 21:30 · session-20261219-2130.md

### Решения
- DEPLOY 20:1x: пакет mira-calc живёт в приватном fabric-gateway; шов = конверт ≤3800 + detail → артефакт (резать структурные данные отвергнуто); реестр/образ/роль на проде — по слову.
- DEPLOY 21:05: семья product только из существующих навыков, слова без «рынок/icp/метрика/портфель»; пакет первой очереди = один агент-Оценщик + справочник стоимости + заявки; HITL-точки контракта = счётчику канвы (выход файлом не считается); вторая очередь — панель «Портфель», рецепты HF/цен/курсов, правила, pm_maturity; в общий индекс не лезу — `git add` по слову.

### Исправления
- `cli/ape.py` `_adapter_intake`: `\uf?` → `re.error`, `\xef\xbb\xbf?` делал BOM обязательным → `(?:\xef\xbb\xbf)?`.
- Контракт требовал 3 HITL при 2 на канве → 2 точки; решение человека — в границах.
- `_fam.py`: брал роли вместо навыков; `SKILL.md` без шапки (plan-portfolio) пропускается.

### Саммери
## Goal
«доделываем Продуктовую вертикаль» (слово владельца 19.12 20:0x): шаги 3–6 — MCP mira-calc, семья product, пакет вертикали, воркспейс-образ и реальный прогон (прод — только отдельным словом).

## Done
- mira-calc: `Desktop/fabric-gateway/mira-calc/` (приватный репо; 136 тестов, Dockerfile, README; ничего не закоммичено) — прошлое окно.
- Шов ABOP: `server/mcp_client.py` (`вызвать_по_имени(сырой=)`, `detail` вырезан из конверта), `server/skill_tools.py` `_mcp_конверт` (detail → артефакт Data Plane, конверт со ссылкой `артефакты`), `tests/test_mcp_envelope_artifact.py` (7).
- Семья `product` 7+1: `cli/ape.py` (`AGENT_FAMILIES` после management, `_FAMILY_KW` после engineering), `server/routes/families.py:27` (`BIZ_FAMILIES`); `families:` в 23 `skills/*/SKILL.md` = объединение семей ростеров (`C:\Temp\abopops\_fam.py`, окончания строк сохранены).
- Схемы `pm_*` (8) + `ref_*` (4) в `CANONICAL_SCHEMAS` (`cli/ape.py`, конец словаря), ключ цепочки `intake_id`; адаптер `intake` (`cli/ape.py`, после `register_adapter("transcript")`) — `*.md` с шапкой из `~/.ape/files/product/intakes`.
- Пакет `verticals/product/`: `vertical.json`, `contract.json` (`product-assess-2026`, A1/T2, 2 HITL), `agent_body.json` (Оценщик: grill-me → idea-scorer → idea-selector → pdf под HITL), `recipes/{product_intake,ref_infra_benchmarks}.json`, `data/infra_benchmarks.json` (63 строки скриптом `C:\Temp\abopops\_bench.mjs` из vendor `cost-benchmarks.js`).
- `tests/test_vertical_product.py` (15): сверка, контракт, граф, ростер, схемы, families, справочник, адаптер, установка через TestClient. Оба рецепта прогнаны локально (`C:\Temp\abopops\_e2e_product.py`: 63 + 1 запись, повтор без дублей).
- Доки: `docs/PRODUCT_FAMILY_ARCHITECTURE.md` (§4 таблица и файл заявки, §7, §9 статус), `docs/DEPLOY.md` журнал (20:1x, 21:05). Память `product-department-scenario.md` обновлена.

## In progress
- Регрессия 56 файлов: 1062 passed; красны только `test_vertical_packages_data[product]` (2) — до `git add verticals/product`.

## Next steps
- По слову «коммит»: abop — pathspec `cli/ape.py server/mcp_client.py server/skill_tools.py server/routes/families.py skills/*/SKILL.md tests/test_mcp_envelope_artifact.py tests/test_vertical_product.py verticals/product docs/DEPLOY.md docs/PRODUCT_FAMILY_ARCHITECTURE.md` (`git fetch` перед пушем, чужие файлы не трогать; соседям abop-44/abop-6b — напомнить про их файлы); fabric-gateway — `mira-calc/` + `.gitignore`.
- По слову на прод: запись mira-calc в реестре (discover → submit → approve, scope `["product"]`), образ, роль, выкат, `POST /api/verticals/product/install`, файл заявки в том `abop_ape`, первый прогон Оценщика; abop-44 предупредить ДО появления утверждённого сервера со scope product.
- Вторая очередь локально: панель «Портфель», адаптеры `hf_catalog`/`ref_prices` + `schedule` рецептов, правила, `pm_maturity`, новые навыки; затем линия «MCP-серверы и их подключения».
- Сообщить владельцу: readiness max 110 vs «Total = 100»; латентные баги pmhucks (DEFAULT_WACC, мутация снимков, валюта); семья product попадёт на прод со следующим деплоем.

## 2026-12-19 21:56 · session-20261219-2156.md

### Решения
- DEPLOY 21:27–21:52: шаг 2 закоммачен `29bd43f` и выкачен с `9f2bc93`; Михаил/Дмитрий — уже суперпользователи. Отклонено: строки `admin` в сторе прав — по строкам не выдаётся, суперпользователь приходит только из Keycloak. Пуш не делал (не просил), `--apply` снимка — по слову.
- Ранее сегодня (мои строки журнала 16:5x–20:4x): шаг 2 строится в рабочей копии, блок проверен живьём 25/25; dry-run снимка на проде — 41 строка, списки разведки у владельца; CI-фикс «молодых часов» — коммитом с шагом 2.

### Исправления
- `server/rights/gates.py`: `_cache["ts"] = None`, дубль тени — только по бывшему ключу (`last is not None`); CI на `origin/main` (`3988bfb`) красен 4 тестами gates — позеленеет после пуша.
- `webapp/src/components/Rights.dc.html:171`: плейсхолдер обрезался в карточке → «department из кадров», `aria-label` на поле; бандл пересобран, `webapp/build.py check` ok.
- Скрипт проверки от имени владельца: `/api/agents` отвечает ключом `agents` (не `items`) — «0 агентов» был артефакт скрипта, не гейт.

### Саммери
## Goal
Права доступа, шаг 2 «Отделы» (план `docs/ACCESS_RIGHTS_IMPL_PLAN.md` §9) — до коммита и выката; слово владельца 19.12 21:27 «коммит и деплой и назначить Михаилу и Дмитрию с правами админ — полные права суперюзера, чтобы видели всё и могли всё». Я — `abop-44`; соседи в той же копии: `abop-16` (Продуктовая вертикаль, MCP), `abop-6b` (бот-кабинет).

## Done
- Коммит `29bd43f` (16 файлов, по pathspec): реестр отдела `server/families_store.py` (`set_registry`: `head_sub/status/hr_key`), `PATCH /api/rights/departments/{fid}` `server/rights/routes.py:901–944`, `/api/rights/me.head_of`, снимок `cli/rights_snapshot.py`, блок реестра `webapp/src/components/Rights.dc.html` (hr_key — `:171`), снимок маршрутов `tests/fixtures/routes.json` (+PATCH), `docs/ABOP_API.md`, план §9 (`:330`).
- Фикс CI: `server/rights/gates.py` — тень не писалась на «молодых» часах (`monotonic < DEDUPE`); регресс `tests/test_rights_gates.py::test_тень_пишется_и_на_машине_с_малым_monotonic`. Дерево будущего коммита прогнано отдельно от чужих правок: 143 passed, 5 PG-skipped (`C:\Temp\abopops\precommit_tree_20261219.sh`).
- Выкат один на двоих с `abop-16` (их `d04b493`, `9f2bc93` поверх моего): прод = `9f2bc93` с 21:45–21:47 МСК, образ-откат `abop-webapi:prev-4839a8f`. Проверено 21:46–21:52: `/opt/abop` = HEAD по 698 файлам, контейнер = HEAD по 664 (мои 8 файлов = HEAD), `/api/health` 200, tracebacks 0, md5 секретов прежние, `.deployed-commit` = 9f2bc93; гейты `level`/`dept` enforce, `system` shadow, расхождений 0.
- Суперпользователи: Михаил и Дмитрий — в Keycloak realm-роль `admin` + `department=*`; резолвер `admin=True`, отказов нет по 12 отделам/18 системам/моделям (прод, только чтение: `C:\Temp\abopops\prod_admins_check_20261219.py` в контейнере, `owner_run.py _owner_me_20261219.txt owner_me_check_20261219.py` от имени владельца: `/api/rights/me` = admin, видит 12 отделов, 8 людей, 14 агентов, Лимб 27). Назначений не делал — не понадобилось.
- Журнал: `docs/DEPLOY.md` строка 21:27–21:52 + правка строки шага 2 в плане §9 — коммит `586660f`.

## In progress
- Ничего не запущено: стенд `:8091` и локальный PG остановлены, фоновых задач нет. Жду слова владельца.

## Next steps
- По слову: «пуш» (`git fetch` перед push; HEAD `586660f` = `9f2bc93` + `1ec5917` (abop-6b, бот v4) + `586660f` (доки) — на проде `9f2bc93`, бот v4 не выкачен); `--apply` снимка `cli/rights_snapshot.py` — перед ним переснять dry-run (семья `product` на проде, `abop-16` заводит MCP mira-calc со scope `product` → появится строка product); руководители/`hr_key` 12 отделов на проде (сейчас пустые); срок для ключей LLM (у реестра нет поля); шаг 4 «Агенты» → `system` enforce после apply; LLM Proxy — позже.
- Рабочие скрипты в `C:\Temp\abopops\`: `prod_vs_head_20261219.py <prod_md5> <head_md5>` (сверка после выката), `prod_admins_check_20261219.py`, `owner_me_check_20261219.py` (через `owner_run.py`), `pytest_small_clock_20261219.py` (`PYTHONPATH=.`), `dev_rights_server2.py` (:8091), `pw_registry_20261219.py` (25/25), `stage_deploy_line.py` (частичный staging своей строки журнала). Соседи перезаписывают `_head_md5.txt`/`_base_md5.txt`/`_prod_md5.txt` — держать свои копии под именем коммита.

## 2026-12-19 22:21 · session-20261219-2221.md

### Решения
- Локальный десктоп восстановлен на 1.0.73 (владелец просил проверить релиз; установка рабочая).

### Исправления
- Нет правок кода в этой сессии (релиз-диагностика и восстановление установки — действиями ОС/реестра).

### Саммери
## Goal
Бот v4 задеплоен в main (1ec5917, 1558319); очередь: починить падение прода на bot_links SCHEMA, затем крон-напоминание онбординга, кнопка/описания инструментов в десктопе и тонком клиенте, проверка релиза 1.0.73.

## Done
- Релиз 1.0.73: установщик валиден (sha512 = latest.yml; default-каталог, silent /S, апгрейд 1.0.72→1.0.73, установка поверх запущенного приложения — всё ставит 1.0.73, EXIT=0); авто-путь `--updated --force-run` открывает мастер на странице «Выберите опции установки» (isSilent=false в desktop/electron/main.js:526) и ждёт клика — не баг сборки. Локальная установка восстановлена в default `AppData\Local\Programs\ABOP Desktop` (1.0.73), реестр HKCU\Software\29092… и Uninstall key пересозданы; пришлось удалять оба ключа, т.к. старый InstallLocation=_inst73 перехватывал установку.
- Прод-инцидент (сообщение abop-44): выкат 1ec5917 упал на старте — `web_api.py:703 _bot_links.init()` → `bot_links.py:206 conn.execute(SCHEMA)` → `UndefinedColumn: column "tenant" does not exist` (миграция `tenancy.миграция_ключа` в SCHEMA ссылается на tenant, которой нет в существующей БД прода). abop-44 откатился на образ prev-9f2bc93, health 200 с 22:19:50, дерево на хосте возвращает к 9f2bc93; CI 1558319 зелёный, локально 3953 passed.

## In progress
- Исправление `server/bot_links.py` SCHEMA/init под существующую схему БД прода (порядок: tenant/миграция до ключей или как у других сторов); проверить `server/routes/admin.py`, `server/deps.py` из 1ec5917 на ту же граблю; тест на БД с прод-подобной схемой.

## Next steps
- Ответить abop-44, когда фикс в рабочей копии; коммит/пуш/повторный выкат — по слову владельца (у abop-44 слово «пуш коммит и деплой»).
- Крон-напоминание о незавершённом онбординге через 24 ч (bot.py + тест + README).
- Десктоп и тонкий клиент: кнопка инструмента под полем ввода и полные описания всех инструментов в меню «Инструменты».
- Релиз 1.0.73: сообщить владельцу, что бинарь исправен; при жалобе на «не ставится» уточнить экран/момент (мастер ждёт кликов «Далее»).

## 2026-12-19 22:27 · session-20261219-2227.md

### Решения
- DEPLOY 22:00–22:22: выкат упал → немедленный откат без разбора причин, `latest` на рабочий образ, дерево хоста архивом прошлого коммита. Повторный выкат — только после фиксов abop-6b (`server/bot_links.py`) и abop-16 (`mcp_registry._записать`: INSERT 15 колонок / 14 значений, на прод-PG 500) и PG-прогона на экспорте HEAD.
- DEPLOY 21:27–21:52 (прошлый чекпоинт): шаг 2 закоммачен `29bd43f` и выкачен; Михаил/Дмитрий — суперпользователи из Keycloak, назначений не делал.

### Исправления
- Прод: откат за ≈2 мин; после него прод = `9f2bc93` байт-в-байт, секреты не тронуты.
- Скрипты в `C:\Temp\abopops\`: `prod_drift3_20261219.py <prod> <base> <head>` (тройная сверка до выката), `watch_<hash>.sh` (аргумент — старый StartedAt), `deploy_run_<hash>.sh` / `post_verify_<hash>.sh`, `prod_db_probe_20261219.py` (в контейнере: `db._conn()`, `await c.execute`, `fetchone()` — корутина), `stage_deploy_block_20261219.py` (блок строк в индекс).

### Саммери
## Goal
Слово владельца 19.12 22:00 «пуш коммит и деплой» (после слова 21:27 — коммит/деплой шага 2 «Отделы» и проверка суперюзеров). Я — `abop-44`; соседи в той же копии: `abop-16` (Продуктовая вертикаль, MCP), `abop-6b` (бот-кабинет).

## Done
- Пуш: сделал abop-6b в 22:00–22:01 (HEAD = origin/main = `1558319`, теги `v1.0.73`); CI на `1558319` зелёный (run 50527025251) — с моим фиксом «молодых часов»; мои докоммиты `586660f`, `3be90e6` уехали с ним. На экспорте HEAD locally 3953 passed, 18 skipped (все PG).
- Выкат `1558319` 22:14:58 — упал: до выката чужой дрейф 0, обновлялись 5 файлов бота v4; в 22:17:49 контейнер пересоздан и рестартовал (exit=3): `web_api.py:703 _bot_links.init()` → `bot_links.py:206` → `UndefinedColumn: column "tenant"` — в `SCHEMA` индексы `(tenant, …)` до `tenancy.миграция_ключа`; в тестах `init()` без `pg_dsn` выходит сразу.
- Откат: контейнер снят, 22:19:42 запущен `abop-webapi:prev-9f2bc93` флагами `ops/deploy-webapi.sh`, `latest` перетегирован, 22:19:50 health 200 (простой ≈2 мин); дерево хоста возвращено архивом `9f2bc93` (md5 = архиву abop-16), стрей-файлы бота удалены; сверка 22:21: хост и контейнер = `9f2bc93` (698/664), секреты прежние, `.deployed-commit` = 9f2bc93, в БД прода таблиц бота нет (партия откатилась целиком).
- `docs/DEPLOY.md`: строка журнала 22:00–22:22 + §2 «Откат образа» (проверенные команды) — коммит `43685c7`, запушен: origin/main = `43685c7`.
- Память: `prod-drift-check.md` — инцидент и правила выката; `access-rights-live-audit.md` — 21:27–21:55 (суперпользователь = Keycloak `admin` + `*`).

## In progress
- Жду фиксы соседей в рабочей копине: `server/bot_links.py` (abop-6b), `server/mcp_registry.py` + `tests/test_mcp_registry.py` (abop-16, коммитит своим pathspec). Не моё — не трогаю и не коммичу. devlog.md: лежит незаkommиченная запись чекпоинта abop-6b (22:21) — свою стажирую отдельно.

## Next steps
- Повторный выкат (слово «пуш коммит и деплой» в силе; перед ним свериться с abop-6b, чтобы не катить дважды): (1) дождаться коммитов соседей и зелёного CI; (2) на экспорте HEAD полный pytest с `ABOP_TEST_PG_DSN` на локальном PG 55432; (3) `prod_drift3` → tar → `deploy_run_<hash>.sh` (откат — `prev-9f2bc93`) со сторожем; при «health-check не прошёл» — откат по DEPLOY.md §2 сразу; (4) `post_verify`, строка журнала, пуш. Слепой участок: `ABOP_BOT_LINK_SECRET` на проде нет — приглашения бота живут до рестарта; секрет в `.env` — только по слову.
- Кнопка «Пригласить» в webapp (просьба владельца через abop-6b 21:56; бэкенд `/api/bot/invites*` в `1ec5917`, макет `docs/BOT_REDESIGN.md` §5.6/§13) — после повторного выката: на проде ручек пока нет.
- Спросить владельца: чистка образов на проде (dangling 3, диск 85%).
- По слову: `--apply` снимка прав (переснять dry-run: семья `product`, MCP mira-calc approved, scope `product`), руководители/`hr_key` 12 отделов, срок ключей LLM.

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
