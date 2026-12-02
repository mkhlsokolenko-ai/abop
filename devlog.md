# Devlog — abop

> Долгосрочная память проекта. Пишется хуком автоматически из claude-sessions/*.md
> (краткосрочная память): решения, исправления и саммери каждой сессии.
> Руками не редактировать — записи добавляет хук. Старые записи: devlog-archive.md.

## 2026-12-01 16:50 · session-20261201-1650.md

### Решения
- Модель в аудите = инспектор, не судья (ADR-098): вердикт → NCR-предложение человеку, обязательные цитаты.
- «За» в меморандуме = молчание наблюдателей, не похвала; строка «против» без источника запрещена тестом.
- Сайдкар-правка без готового тега: поднимать версию в том же коммите (CI даёт warning, не error).

- server/quality_audit.py, server/secretary.py, server/routes/departments.py, desktop/ui/modules/agents/panel.js, desktop/ui/core/abop.css, desktop/sidecar/abop_client.py, desktop/sidecar/modules/agents/module.py
- Тесты: 2965 passed. Коммиты: 98fe7c4, c530121, 55fa6f0, d47582a.
- Память: prod-admin-accounts.md переписана (KC26 reset-password, email владельца закрыт, SMTP нет).
- Меморандум живой: 401 без токена = маршрут под auth; чип появится с бандлом/1.0.54.

### Исправления
- Кириллический `т` vs латинский `t` в хелпер-стрелке показатьМеморандум — ESLint no-undef.
- Инлайн-бюджет 1161: окно меморандума переписано на классы .memo-* в abop.css.
- `UID` в bash на сервере readonly → `KUID`.
- Стаб теста секретаря кормил доску готовыми спорами; исправлено на сырые записи (Board.contradictions живой).

### Саммери
# Сессия 01.12, 16:50 — 7.4 семантика, меморандум секретаря, релизы 1.0.53/1.0.54, вход владельца

## Goal
Дорога владельца 01.12: 7.4 (выборочная семантика через LLM в аудите качества) → меморандум секретаря → песочница Python → Масштабирование. Плюс инцидент «не пускает в веб».

## Done
- **7.4 семантика** (98fe7c4, на проде): `server/quality_audit.py` `_семантика` — сверка вывода прогона (итог/вывод/резюме из structured) с доской `run-<id>` через `clients.chat` (standard, t=0). Выборка от ИКА: ≥80→1, ≥60→2, ≥40→4, ниже→6 (кап МАКС_ВЫБОРКА=6). NCR «семантика» ТОЛЬКО с цитатами обеих сторон; без цитат — не фабрикуем, причина в сводке. Шлюз лёг — аудит не падает («не проверена + причина»). 5 тестов в test_quality_audit.py. Дока OTDELY_AGENTOV §8 + шаг 7 отмечены.
- **Меморандум секретаря** (55fa6f0, на проде): `server/secretary.py` + `GET /api/departments/{fid}/memorandum` (manager+, ABAC). за=молчание наблюдателей (NCR нет/сверка чиста/доска без споров); против=NCR+заявки методолога С ИСТОЧНИКОМ; конфликт=contradictions доски; решать_вам=эскалации/возвраты+заявки (заявка приписывается отделу через подзадачу прогона); вердикт детерминирован конфликт>против>за; кап 8/группу. Пульт: чип «меморандум: вердикт · решать ×N» → окно 4 секций (классы .memo-* в abop.css). Сайдкар: прокси `/memorandum` (abop_client.memorandum + роут). Тесты: test_secretary.py (5), сторож цепочки в test_desktop_pult_wiring. routes.json + ABOP_API.md + беклог обновлены.
- **Релизы**: 1.0.53 (сеть сайдкара: config.открыть, прокси только env) и 1.0.54 (прокси меморандума) — оба тега по слову владельца, Windows собраны, latest.yml в канале. Записи в RELEASE_DISCIPLINE.
- **Вход владельца починен**: причина — вход в веб это email+пароль Keycloak, Google не участвует; смена пароля Google не меняет пароль Keycloak. Сделано: email прописан (+emailVerified), brute-force снят, пароль сброшен через `PUT /users/{id}/reset-password` (НОВЫЙ KC26: старый приём с полем `type` отвергается), resetPasswordAllowed=true, живой вход проверен. Пароль временный: `smena-parol-2026`.

## In progress
- Песочница Python (следующий пункт дороги) — старт дан словом «начинай», работа НЕ начата.

## Next steps
1. Песочница Python: sandbox-субпроцесс (без сети/ФС, лимиты) для pandas/numpy; НЕ exec() в API. Срез 3 tool-calling.
2. Затем #17 Масштабирование (XL).
3. Хвосты: SMTP для «Забыли пароль» (ждёт app-пароль Gmail владельца); постоянный пароль владельца; Дима 1.0.54; репетиция клика «Аудитор 1С»; family='finance' у v99; после демо — Елена (склады/партии/себестоимость), КлинСервис.

## 2026-12-01 19:02 · session-20261201-1902.md

### Решения
- Владелец одобрил прод-деплой (вопрос с планом шагов) — записано в DEPLOY.md «Журнал решений».
- Раннер слушает только localhost: наружу не торчит, X-Runner-Key — второй слой (отвергнуто: торчать на 0.0.0.0).
- FR-8 значения — env хоста при деплое, НЕ в .env: эксплуатация бокса, не конфигурация приложения.
- pip в образе раннера — `--break-system-packages` (PEP 668 alpine; в одноразовом контейнере безопасно).

### Исправления
- Раннер без uvicorn-блока — контейнер молча выходил (см. Done).
- PEP 668: `pip3 install` в docker:cli отказал → флаг в Dockerfile (ops/sandbox-runner/Dockerfile:4).
- Грабля кавычек ssh+docker exec+python -c → скрипт файлом через stdin (`ssh 'docker exec -i … python -' < f.py`).

### Саммери
# Сессия 01.12, 19:02 — песочница Python доведена до живого прода

## Goal
Пункт дороги владельца «песочница Python» (после 7.4 и меморандума): код был готов 29.11
(ADR-090, e8b224e/318caf2), но раннер ни разу не поднимался. Довести до прода + проверить живьём.

## Done
- **Фиксы кода** (2604baa): `ops/sandbox-runner/runner.py` — точки входа uvicorn НЕ БЫЛО, `python3 /runner.py` молча выходил (раннер никогда не слушал 8790); теперь слушает 127.0.0.1:8790 (ABOP_RUNNER_HOST/PORT). `ops/deploy-sandbox-runner.sh` — новый: сборка abop-sandbox + раннера, ключ из .env (сгенерирует при отсутствии), `/tmp:/tmp` 1:1 (пути bind-томов резолвит демон хоста), health-check. `ops/deploy-webapi.sh:29-36` — FR-8: ABOP_WEBAPI_MEM/CPUS из env ХОСТА (были обещаны ADR-090, но отсутствовали). Сторож-тест `tests/test_sandbox.py:99` (точка входа + localhost).
- **Прод включён** (21b6e7d + заливка): server-1 подняты `abop-sbx-runner` (host-net, 127.0.0.1:8790, docker-сокет) и образ `abop-sandbox:latest` (pandas 3.1.2/numpy/openpyxl); .env: ABOP_SANDBOX=1, ABOP_SANDBOX_RUNNER, ABOP_SANDBOX_IMAGE, ABOP_RUNNER_KEY (сгенерирован на сервере, в транскрипт не попадал); API-контейнер пересоздан deploy-webapi.sh, health-ok.
- **Живая проверка из контейнера API**: pandas-расчёт верный (1.3 с), соединение наружу (1.1.1.1:80) отвергнуто — сеть закрыта, `1/0` → `ZeroDivisionError` данными, exit 1, прогон не падает.
- **Дока**: DEPLOY.md §6г (топология/включение/проверка/траблшутинг) + строка в §1 + строка env в §6 + «Журнал решений» (создан); API_ENDPOINTS_PORTS.md §3 — блок песочницы; PRODUCT_BACKLOG срез 3 → ✅; ADR-090 «Доведено до прода 01.12».

## In progress
— (пункт дороги закрыт)

## Next steps
1. #17 Хартия-масштаб (XL) — следующий пункт дороги владельца.
2. Хвосты из прошлой сессии: SMTP для «Забыли пароль» (ждёт app-пароль Gmail), постоянный пароль владельца, Дима 1.0.54, репетиция клика «Аудитор 1С», family='finance' у v99, после демо — Елена, КлинСервис.
3. Опционально: объявить `sandbox_python` в конвертах расчётных навыков finance (сейчас тул в реестре, но ни один навык его не заявляет — конверты не расширяются сами).

## Key files
- ops/sandbox-runner/{runner.py,Dockerfile,Dockerfile.sandbox}, ops/deploy-sandbox-runner.sh, ops/deploy-webapi.sh, tests/test_sandbox.py, docs/{DEPLOY.md,API_ENDPOINTS_PORTS.md,PRODUCT_BACKLOG.md,ABOP_ADR.md}
- Тесты: sandbox 6 passed. Коммиты: 2604baa, 21b6e7d. Прод: abop-sbx-runner Up, API health-ok.

## 2026-12-01 21:20 · session-20261201-2120.md

### Решения
- Раннер — ЕДИНЫЙ исполнитель контейнеров; тулы отделов ходят через POST /run (были мертвы на
  проде с 14.11). Отвергнуто: раннер запускает образ из args модели.
- Файлы контрактом base64: вход аргументом `файлы:{имя:b64}`, выход из /work/out; большие файлы —
  в Data Plane по частям (молчано не теряются: имя:null).
- Каталог первого сида: расчёт/ocr-скан/архивы/документы/оптимизация/ms-project (6 записей `тул`).
- ADR-100 занят (Loki FR-14) — новый = ADR-101.

### Исправления
- Моки тестов: `mount.split(":")[0]` ломался о двоеточие диска Windows → `mount[:mount.rfind(":/work")]`.
- Дубликат ADR-100 пойман сторожем test_docs_process_model_sync (№ уникален) — переименование в 101.

### Саммери
# Сессия 01.12, 21:20 — ресерч инструментов + срез 1 (раннер = единый исполнитель)

## Goal
Ресерч аналогов песочниц/тулов (E2B, Modal, Daytona, Runloop, Morph, OpenHands, SWE-ReX,
Docker MCP Toolkit, Manus, ChatGPT CI) → предложение каталога инструментов → «делаем» → срез 1.

## Done
- **Ресерч** (WebSearch, источники в переписке): паттерн зрелых систем — каталог контейнеров как
  данные + один исполнитель; nobody даёт произвольный образ модели. Предложен каталог: расчёт
  (science-python: scipy/statsmodels/duckdb/rapidfuzz/or-tools/extract-msg), ocr-скан (tesseract-rus),
  архивы, документы (docx/pptx/pandoc), оптимизация, ms-project (JVM+mpxj); потом natasha/ssdeep/
  OSRM/ЭДО-XML/Playwright. MATLAB → Octave (лицензии нет); mathworks/matlab вписывается в каталог позже.
- **ADR-101, срез 1** (bbe5b33): `sandbox.тул_исполнить` (server/sandbox.py:106) — единая точка:
  раннер (прод) / локальный docker (dev); `department_tools.вызвать_эфемерно` — обёртка
  (server/department_tools.py:67). Раннер: `POST /run` (ops/sandbox-runner/runner.py) — образ/команда
  из записи реестра `тул`, аргументы JSON в stdin, файлы base64 → /work, выходные ← /work/out
  (капы 5 МБ/файл, 8 МБ/вызов, превысившие = имя:null). Модель образ НЕ выбирает. Отказ среды ≠
  отказ тулa (фразы различимы).
- **Тесты**: 19 в test_sandbox+test_department_tools (файлы вход/выход через мок-docker, раннер
  живой/мёртвый, границы команды, контракт-отказ). Полный прогон: 2970 passed, 1 failed был
  (сторож уникальности ADR — мой ADR-100 конфликтовал с Loki-ADR-100 от прошлой сессии) →
  переименован в ADR-101, сторож зелёный.
- **Дока**: ADR-101 + строка в индексе; DEPLOY.md §6г (тулы через /run) + журнал решений (2 строки).

## In progress
- Срез 1 закоммичен, но НЕ ВЫКАЧЕН на прод: нужен деплой раннера v2 (пересборка abop-sbx-runner)
  и webapi (server/ менялся) + живая проверка /run из контейнера API.

## Next steps
1. Деплой среза 1 на прод: залить ops/sandbox-runner + server/, `bash ops/deploy-sandbox-runner.sh`
   (пересоберёт раннер), `bash ops/deploy-webapi.sh`; живая проверка: тул-запись с образом
   abop-sandbox:latest → department_tools.вызвать_эфемерно из docker exec (вход JSON в stdin,
   файл из /work/out).
2. Срез 2: артефакты в Data Plane (сущность, TTL, в чат вложением) + запуск из шторки «Инструменты»
   чата (desktop/ui/modules/chat/panel.js:143) — карточки каталога → форма → SSE-хвост → результат.
3. Срез 3: сессии (open/exec/close, volume, TTL-жнец, квоты параллелизма).
4. Сид каталога: 6 записей сущности `тул` + сборка образов (science-python = толстый слой к
   abop-sandbox; tesseract-rus; mpxj) на server-1.
5. Конверты навыков: вписать тулы в tools: скиллов соотв. отделов (audit: ocr/архивы; finance:
   расчёт; management: ms-project).

## Key files
- server/sandbox.py (тул_исполнить, _выход_файлы), server/department_tools.py, ops/sandbox-runner/runner.py,
  tests/test_sandbox.py, tests/test_department_tools.py, docs/ABOP_ADR.md (ADR-101), docs/DEPLOY.md.
- Полный прогон 2970+ passed. Коммит: bbe5b33.

## 2026-12-01 20:25 · session-20261201-2025.md

### Решения
- 404 манифеста мака = «обновлений нет» (любой mac-релиз публикуется со своим манифестом),
  а не ошибка канала.
- Сетевые ошибки отличаем от серверных 502 по ФОРМЕ текста (URLError/Connection… в начале):
  сервер с осмысленным detail больше не зовёт «проверьте сеть» и не красит офлайн-индикатор.
- Семья демо-агента v99 = finance (ADR-085); лечится set_family на месте, БЕЗ новой версии —
  id вшит в существующие прогоны.
- Неизвестный предикат: одна карточка ПРЕДИКАТ_НЕИЗВЕСТЕН на правило (было: per-record спам,
  агрегаты — молчание). Молчание = ложное «нарушений нет» (кейс P4 на проде).

### Исправления
- desktop/electron/main.js (проверитьМакВручную): 404 → state none; версии 1.0.55
  (desktop/package.json, desktop/sidecar/config.py); docs/RELEASE_DISCIPLINE.md — правило
  Windows-only релизов + запись 1.0.55.
- desktop/ui/modules/clients/panel.js:118-127,166 — точечный #clBusy.
- cli/ape.py:6768 — адрес рендерера в «Gotenberg ошибка»; server/charts.py:176-190 (_число_руб)
  — строка «30 000 ₽» не роняет отчёт; desktop/sidecar/abop_client.py:858-876 — report-html
  парсит detail; desktop/ui/core/app.js:25-31,43-46,60-62 — ветка 502; runs/panel.js:474-487 и
  agents/panel.js:995-999 — защита window.open.
- desktop/ui/modules/agents/panel.js:1426-1446 — кнопка «Каталог агентов» из dept-вида.
- server/agent_store.py:246-270 set_family; scripts/report_demo_elena.py:35-44 — самозалечивание
  v99; cli/checks.py:1150-1168 — агрегаты с неизвестным предикатом не молчат.
- docs/DEMO_ELENA_instrukciya.html:131 — FAQ «5 вместо 6»; docs/DEPLOY.md §8 — PDF-502 и
  молчащие правила.
- Тесты: test_smoke_api.py::test_run_report_pdf_branch; tests/test_charts_specs.py (новый);
  tests/test_agent_store_family.py (новый).

### Саммери
# Сессия 01.12, 20:25 — пять багов репетиции демо «Аудитор 1С» (багрепорт Димы)

## Goal
По каждому из 5 пунктов багрепорта (скриншоты 18-05/18-10/18-24): диагноз → фикс → тест.
Ограничения: без SSH/деплоя, sandbox.py+department_tools.py+ops/sandbox-runner/ не трогать
(параллельная работа владельца), полный pytest не гонять.

## Done
- Баг 1 (404 апдейтера): Windows-only релизы 1.0.53/54 увели GitHub latest с релиза без
  latest-mac.yml. Клиент: 404 → «нет обновлений» (не авария); версия 1.0.55; дисциплина дополнена.
- Баг 4 (мигание «Клиентов»): дедуп статуса + точечное обновление #clBusy, полный рендер только
  при смене статуса.
- Баг 2 (отчёты): обе кнопки ходят через один рендер; правки по всей цепочке (см. Fixes).
  Прод-причина 502: Gotenberg на server-2:3050, а для server-1 там явно открыты только порты
  шины (гипотеза, проверить curl с server-1).
- Баг 3 (рейл): НЕ баг — профиль места finance (ADR-099); «Отделы»/«Мои агенты» = вкладки
  «Пульта отдела». Дыра: dept-вид без выхода к вкладкам — добавлена кнопка «Каталог агентов».
- Баг 5 (6 vs 5): сид локально даёт 6/6 (самоверификация ✓); на проде 5, потому что образ/сид
  старше efe6e7b (набор P4 «госпошлина», 30.11 23:10). Доки верны («6 карточек, 5 строк-причин»).
- Локальные прогоны: seed 6/6 ✓; тесты затронутых файлов 159 passed.

## In progress
— (всё закоммичено: e3418f7, 6af7750, 95850d1, d7c5653, ac3470f, 581b682, 4db4487, 07cbca8)

## Next steps
1. Владельцу (прод): связность `curl -m 3 http://201.51.5.24:3050/health` с server-1 → открыть
   3050 в ufw/DOCKER-USER на server-2 ИЛИ свой Gotenberg на server-1 + `GOTENBERG_URL`.
2. Владельцу (прод): обновить webapi (до efe6e7b+), перезапустить scripts/seed_demo_elena.py
   внутри контейнера, перезапустить демо-прогон — в реестре должно стать 6 карточек.
3. Владельцу (релиз): тег desktop-v1.0.55 и workflow с mac=true+publish=true в окне 2 ч —
   оживит mac-канал навсегда; стоп-гэп — доложить latest-mac.yml (version 1.0.52) в релиз 1.0.54.
4. UI-правки (Путь А) приедут бандлом после деплоя webapi; electron-часть — релизом 1.0.55.

## 2026-12-01 21:25 · session-20261201-2125.md

### Решения
- Контракт тулов: входные файлы раннер кладёт в /work, в stdin их НЕТ — тул сканирует /work; сборщик выходных ходит в подпапки out/; пустой файл — законный артефакт (b64 "" ≠ None).
- Тулы из чата: без require_level (как чтения Data Plane, доступ = отдел; квоты — срез 3); ядро исполнения одно для агентов и человека.
- Деплой тулов одним выкатом webapi+раннер (грабли локали: bash-переменные ASCII; pkill -f убивает свою ssh-сессию — паттерн [x] классом).

### Исправления
- Тулы ждали `файлы` из stdin → пустые ответы: переделаны на os.listdir("/work") (ops/toolbox/{ocr,arch,docs}/tool.py).
- artifacts.сохранить: `if not b64` → `if b64 is None` (server/artifacts.py:55).
- _выход_файлы: os.walk + "/"-разделитель (server/sandbox.py:141, ops/sandbox-runner/runner.py:47).
- seed_tools.py: + sys.path /app/cli (dr.query → cli.ape → checks) — иначе «каталог: 0 тулов».
- Кириллический path-параметр {арт_id} в сайдкаре → {art_id} (мёртвый маршрут).

### Саммери
# Сессия 01.12 (поздняя): каталог тулов живой + срез 2 UI (инструменты из чата)

## Goal
Довести срез 2 ADR-101 до конца: каталог тулов (4 образа + сид + live-проверки), UI-запуск тулов из шторки чата, деплой на прод.

## Done
- Образы abop-toolbox-{science,ocr,arch,docs}:1 собраны на server-1 (ops/deploy-toolbox.sh); сид `scripts/seed_tools.py` на проде — 4 тулa (все «общий»).
- Live-проверки всех 4 тулов через skill_tools.run_tool: расчёт 42.0, OCR → артефакт, архив → артефакт из подпапки, md→html → артефакт (арт-bcfbfa6f69, арт-90cda6bf3b, арт-e2daa13302).
- Сервер: server/routes/tools.py — GET /api/tools, POST /api/tools/{id}/run (ядро то же: найти → вызвать_эфемерно → артефакты; уровней нет, доступ = отдел JWT); регистрация в web_api.py:420.
- Сайдкар: abop_client.tools()/tool_run()/artifact_file() (байты — отдельным raw-запросом); chat module.py — /abop-tools, /abop-tools/run, /abop-artifact/{art_id}/save в «Загрузки».
- UI: panel.js — секция «ИНСТРУМЕНТЫ ABOP» в шторке, модалка запуска (JSON-вход + файлы FileReader→base64), результат + кнопки артефактов; классы tl-* в core/abop.css (инлайн-бюджет соблюден 1161).
- Деплой: webapi + abop-sbx-runner пересобраны, health-ok; /api/tools и /api/artifacts — 401 без токена; MCP 16 тулов; panel.js с abop-tools отдаётся Путём А.
- Тесты: 2995 passed (новые: test_tools_route.py 5, тесты пустого файла и подпапок out/).
- Коммиты: функциональность + docs(DEPLOY §6г, журнал).

## In progress
— (всё срез-2 закрыто; деплой завершён и проверен)

## Next steps
- Владелец: тег desktop-v1.0.55 + mac workflow — сайдкар-ручки /abop-tools доедут только релизом (до тега в шторке на 1.0.54 строка ошибки).
- Срез 3: сессии (open/exec/close, volume, TTL-жнец с артефактами, квоты тулов).
- Срез 4: network allowlist, secret brokering, CPU-sec. Хвосты: SMTP «Забыли пароль», Дима 1.0.54→55, отчёт Елены, КлинСервис, #17 Хартия-масштаб.

## 2026-12-01 23:30 · session-20261201-2330.md

### Решения
- 2026-12-01 — Egress среза 4: ACL squid без кавычек (кавычки = файл-список); default-маршрут squid возвращать на gw default bridge после connect egress (NET_ADMIN, netns контейнера). Отвергнуто: ACCEPT по IP в DOCKER-USER (iptables недоступны раннеру), squid в host-сети (порт-коллизии параллельных вызовов).
- 2026-12-01 — Тег desktop-v1.0.56 (владелец: «Лепи сам»): Windows+macOS одним dispatch-прогоном (publish=true, mac=true, окно 2 часов — правило 1.0.55).

### Исправления
- `runner.py:_squid_конфиг` — ACL без кавычек (af08242).
- `runner.py:_поднять_egress` — `--cap-add NET_ADMIN` + `ip route replace default via <gw bridge>` после connect (8b22ab3).
- Сторож `сводная_таблица_полна` красный — ADR-102 не был в индексе; добавлен.
- Грабля релиза: тег desktop-v1.0.56 поставлен ПРИ версии 1.0.55 в package.json — первый run отменён, тег снят, версии подняты (package.json + config.py), тег переставлен на e3b07b0. Поднимать версию ДО тега.

### Саммери
# Сессия 01.12 23:30 — срез 4 egress добит живьём; релиз 1.0.56 в сборке

## Goal
Закрыть живую проверку egress-whitelist (последний незакрытый механизм среза 4) и выпустить desktop-v1.0.56 (фикс «Internal Server Error» в каталоге тулов шторки чата).

## Done
- Диагноз egress: squid 403 → `squid -k parse` показал `Can not open file www.cbr-xml-daily.ru` — кавычки у `acl dstdomain` squid читает как ПУТЬ к файлу-списку, ACL пустел. Фикс: домены без кавычек, инъекция исключена РЕ_ДОМЕН (`runner.py:_squid_конфиг`, af08242). Тест-сторож `test_squid_acl_не_файл` (импорт файла раннера, чистая функция).
- Вторая грабля: разрешённый домен после фикса — timeout. `ip route` squid показал `default via 172.26.0.1 dev eth1` — docker отдаёт default gw ПОСЛЕДНЕЙ подключённой user-defined сети; squid выходил src из egress-подсети, которую сам же DOCKER-USER режет. Фикс: после `network connect` раннер возвращает default через gw default bridge (`docker network inspect bridge -f Gateway`), `--cap-add NET_ADMIN` — маршрут в netns контейнера, до хоста прав нет (`runner.py:_поднять_egress`, 8b22ab3). Отвергнуто: ACCEPT по IP squid (раннер в контейнере, iptables недоступны), host-сеть (порт-коллизии).
- Живая проверка на проде из контейнера API, все три механизма: секрет → `SecretMissing` fail-closed; сеть → разрешённый cbr через squid = **200**, чужой example.com = **403**, прямой без прокси = Network unreachable; цпу = 1.08 cpu-сек за спин, `цпу_сек` в каждом ответе. Раннер пересобран на проде (deploy-sandbox-runner.sh, health-ok).
- docs/ABOP_ADR.md: абзац живой проверки ADR-102 + строка в сводной таблице (пропуск поймал сторож `сводная_таблица_полна`). docs/DEPLOY.md: журнал решений (грабли squid + отвергнутое), топология §6г (squid двужильный, NET_ADMIN). f3b851b.
- Полный прогон **3018 passed** (9 в test_srez4.py).

## In progress
- Релиз 1.0.56: run **46737115997** (workflow_dispatch desktop-v1.0.56, publish=true, mac=true) — win + 3 mac-арки + склеенный latest-mac.yml. Push-триггер-дубликат (46737000341) отменён, отменён и первый run 46736539473 (тег до версии). UI шторки (чипы с прокруткой) на проду уже живёт Путём А.

## Next steps
- Дождаться зелёного 46737115997 (~30 мин): сверить активы релиза (win Setup+blockmap+latest.yml, dmg×2, zip×2, latest-mac.yml), строку «Релиз 1.0.56» в журнал решений DEPLOY.md (формат 1.0.55).
- Хвосты роадмапа: SMTP «Забыли пароль» (ждёт app-пароль Gmail), отчёт Елены, КлинСервис, #17 Хартия-масштаб.

— после прочтения запустите /clear

## 2026-12-02 11:30 · session-20261202-1130.md

### Решения
- Сеть в каталоге — только у «веб-запроса» и только доменами записи; периметр по-прежнему у раннера (ADR-102), тул — честный HTTP.
- Фильтр сводки — без скобок/; (`ЗАПРЕЩЕНО` в tool.py): контракт «код от модели не исполняется» держим, полный парсер WHERE отвергнут.
- UI в проде правится docker cp panel.js в контейнер (мгновенно); ребилд образа подберёт то же из /opt/abop — пути сходятся.

### Исправления
- `ops/toolbox/pdf/tool.py:53,58` — кириллическое «в» вместо `in` (SyntaxError на проде, ловится py_compile и живым прогоном). Грабля класса «look-alike буквы».
- `ops/toolbox/tables/tool.py` — pd.read_csv без sep давал одну колонку «регион;сумма;год»: теперь `sep=None, engine="python"` (русские csv почти всегда «;»).
- `tests/test_toolbox.py` — Dockerfile-пин ослаблен: старые тулы на python:3.12-slim, новые на abop-sandbox.

### Саммери
## Goal
Продолжение 01.12: досыпать 3 новых тула в каталог (таблицы-сводка, веб-запрос, pdf-таблицы) по приоритету владельца «начинай», довести до прода с живой проверкой.

## Done
- Тулы: `ops/toolbox/{tables,web,pdf}/{Dockerfile,tool.py}` — duckdb-сводка (декларативная, без кода от модели), httpx-запрос (единственный с сетью), pdfplumber по текстовому слою (скан → честное «пусто»).
- Сид: `scripts/seed_tools.py` КАТАЛОГ += 3 записи (веб-запрос: `"сеть": True, "домены": [cbr-xml-daily.ru, www.…]`); шапка «сеть выключена у всех» переписана под срез 4.
- Сборка: `ops/deploy-toolbox.sh` цикл += tables web pdf (7 образов, все `FROM abop-sandbox:latest`, кроме старых ocr/arch/docs на python:3.12-slim).
- UI: `desktop/ui/modules/chat/panel.js` ТУЛ_ИКОНКА += таблицы-сводка→board, веб-запрос→search, pdf-таблицы→doc.
- Тесты: `tests/test_toolbox.py` — контракты 7 тулов, Dockerfile-пин, сид-набор id, сеть только у веб-запроса и только с доменами, сторож фильтра сводки. Полный прогон: **3029 passed**.
- Прод (server-1): образы собраны, сид `docker cp` + exec → 7 записей; panel.js docker cp в контейнер → бандл `d824febdab48` (иконки 3, СКРЫТЫЕ_ТУЛЫ есть).
- Живые проверки на раннере (127.0.0.1:8790, ключ `docker exec abop-webapi printenv ABOP_RUNNER_KEY`): веб-запрос cbr → 200, example.com → 403 squid (ADR-102 держит); сводка csv → Север 130/Юг 50 + out/сводка.csv; pdf → 1 таблица, 4 строки, CSV в out/.
- `docs/DEPLOY.md`: §каталог тулов → 7 образов + сеть у web; журнал += строка 02.12 про 3 тулов.

## In progress
Ничего. Бэклог §9: вторая реплика API (XL, решение владельца).

## Next steps
- Второй релиз десктопа: активирует сайдкар `/api/llm-status` (баннер модели сейчас спит на 404) — тег по слову владельца.
- Доставить новые тулы в промпты навыков: agent-ам они уже видны через `prompt_block()` «ТУЛЫ ОТДЕЛА» (общие), при желании — зафиксировать в SKILL.md frontmatter `tools:`.

## 2026-12-02 09:23 · session-20261202-0923.md

### Решения
- 1.0.57 везёт единственную дельту сайдкара с 1.0.56: `/api/llm-status` (+11 строк, ошибки ABOP данными — грабля 1.0.56); UI-баннер уже жив на Путю А.
- Мак в релиз включаем как раньше (для Димы): dispatch после зелёного win-рана, mac-джобы arm64+x64 на macos-15/-intel + склейка latest-mac.yml (`if: inputs.mac && inputs.publish`).
- `gh run watch` может падать по сетевому таймауту api.github.com (был один) — итог проверять `gh run view`, не доверяя одному watch.

### Исправления
(пусто — фиксы тулов закрыты в session-20261202-1130)

### Саммери
## Goal
Релиз десктопа 1.0.57 (активация сайдкар-роута `/api/llm-status` для баннера модели) по команде владельца «релизь и едим дальше».

## Done
- Коммит тула каталога: 191bb9e (3 тулa + сид + сборка + UI-иконки + тесты, см. session-20261202-1130).
- desktop/package.json → 1.0.57, коммит «release: 1.0.57», тег `desktop-v1.0.57`, push (версия поднята ДО тега — грабля 1.0.56 учтена).
- CI run 46823909116 (win) запущен; фоновый watch висит.
- Workflow-механика уточнена: тег публикует ТОЛЬКО win (`PUBLISH=always` на push, `MAC=no`); мак — отдельный `workflow_dispatch` с `mac=true publish=true` (--ref тега), как в 1.0.55/56.

## In progress
Релиз 1.0.57: ждём win-джоб run 46823909116 → dispatch mac → проверка 12 активов + Latest → строка журнала в DEPLOY.md.

## Next steps
- Хвост релиза (выше), затем «едем дальше»: §9 остаток — вторая реплика API (XL, топология за владельцем).

## 2026-12-02 11:31 · session-20261202-1131.md

### Решения
- Владелец: полный аудит десктоп- и веб-версий — код, функции, дизайн, вычистка мусорного кода. Инструмент: deslop-please (https://github.com/deterministic-machines/deslop-please) + собственное ревью. Записано в docs/DEPLOY.md журнал (строка 2026-12-02 «Директива владельца»).
- До конца аудита бэклог §9 (вторая реплика API) не двигаем.

### Исправления
- Ничего в этом окне (окно закрылось на вотчере релиза + чекпоинте).

### Саммери
## Goal
Продолжение 02.12 (после session-20261202-1130): доследить релиз desktop-v1.0.57; принять новую директиву — полный аудит десктопа и веба.

## Done
- Релиз `desktop-v1.0.57` затеган; win-джоб CI — **completed success** (фоновый вотчер tasks/bzpaowynw.output). Сайдкар-роут `/api/llm-status` теперь доедет до клиентов — баннер состояния модели оживёт после апдейта. Мак-джоб в этом окне не проверялся.
- Тулы каталог 7 + прод — см. session-20261202-1130 (не повторять).

## In progress
Аудит десктоп+веб — директива получена, работа НЕ начата (свежее окно после /clear).

## Next steps
- Изучить deslop-please (репо deterministic-machines): режим запуска (MCP/CLI), какие правки вносит, на чём основан (llm.txt). Решить: гонять по исходникам `desktop/ui` + `webapp`, НЕ по прод-бандлам (docker cp-патчи подхватит ребилд).
- План аудита: (1) deslop-проход; (2) ревью функций по модулям (рейл/отделы/чат/конверт/флот — как docs/AUDIT_DESKTOP_2026-11-23.md, но свежее и с вебом); (3) мёртвый код/дубли/CSS-трупы grep-ом; (4) тесты 3029 держать зелёными, каждую чистку проводить прогоном; отчёт в docs/AUDIT_*_2026-12-02.md.
- Учесть грабли: прод-бандл webapp патчится docker cp (docs/DEPLOY.md), тесты-сторожи (баннер, очередь, тулы) ловят регресс — не ломать контракты.

## 2026-12-02 11:32 · session-20261202-1132.md

### Решения
- field-leak ×13 `Decision::*` — ПРИНЯТ: value-объект, поля = интерфейс (as_dict/объясни);
  акцессоры = механическое прятанье, запрещённое самим инструментом.
- wide-directory ×3, long-file ×2 — приняты (плоская раскладка сознательна; ape.py — курсовое
  наследие; run_exec — кандидат на вынос отчётной секции, см. «Дальше» в отчёте).
- Конфликт keyframes веба решён в пользу ТЕКУЩЕГО вида (Overlays), а не «первого объявления».
- `термин()` удалён вместе со сторожем-утверждением трупа (тест переписан на живой
  `ctx.вертикаль`); вертикали-раздел удалён 01.12 — потребителя терминов не осталось.

### Исправления
- server/report_form.py, report_store.py, run_exec.py (seat_ops), routes/process.py,
  skill_tools.py (+удалён tool_facade.py), web_api.py (импорт seat_ops), orchestrator.py
  (объясни), routes/plan.py; desktop/ui: core/app.js, core/cards.js, core/theme.css,
  11 панелей (esc); webapp/src: template.html, 5 компонентов, index.html пересобран;
  tests: process_liveness, orchestrator, tool_facade (5 ссылок), shell_profile.
- docs/RASKLADKA_SERVERA.md §6: перекрёстные ссылки «по имени у владельца» (was: у роутера).

### Саммери
# Сессия 02.12 (аудит deslop-please)

## Goal
Полный аудит десктоп- и веб-версий (код, функции, дизайн, мусор) инструментом
deslop-please + собственное ревью — после фикса трёх production-багов по репорту Димы 01.12.

## Done
- Изучен deslop-please (v0.2.0): структурный линтер tree-sitter БЕЗ LLM; Windows-бинарника
  нет, Rust нет — гонял musl-бинарником на server-1 (`/tmp/deslop/`) по tar-архиву исходников.
- Прогон 1: 22 замечания, все в Python; JS структурно чист. Прогон 2 (после правок): циклов/tangle ноль.
- Циклы закрыты: `label/is_number` → report_form (report_store — потребитель); `seat_ops` →
  run_exec (routes/process больше не владелец); tool_facade (107 строк) СЛИТ в skill_tools секцией
  FR-10, файл удалён; `Decision.объясни()` вместо модульного explain().
- Десктоп вычищен: 30 строк CSS-трупов theme.css (sheen, rail-narrow, лестница b-*, ika-scale,
  dept-*, ape-toast/overlay/h1/iconbtn, tile-row, state-zone…), мёртвые overlayOpen/термин/TAG/
  реэкспорты app.js, `esc` ×11 консолидирован в общий импорт (opslens/security — было БЕЗ
  экранирования кавычек). verticals/ — второй потребитель cards.js/theme.css, сверял с ним.
- Веб вычищен: applyLayout/assignsIn, 4 мёртвых keyframes, дубли keyframes компонентов;
  конфликт ab-slide-in (24↔28px) и ab-drop (−14↔−16) разрешён ЕДИНСТВЕННЫМ источником в
  template.html со значениями Overlays (которые сегодня и выигрывали) — вид не меняется;
  фантомные `<script src="./support.js">` ×5 убраны; `build.py build` — ок.
- Полный прогон: **3035 passed**. Коммиты: **e116ba2** (аудит), **0cbef6c** (журнал).
- Отчёт: `docs/AUDIT_2026-12-02.md`; долг: `.deslop-please.allow` в корне с обоснованием.

## In progress
- **Деплой e116ba2 на прод остановлен системой разрешений** (git archive → scp → deploy-webapi.sh
  не выполнены). Ждёт слова владельца. Вместе с кодом аудита образ закрепит вчерашние
  docker cp-патчи UI (бандл dc79ed1ba0cd) постоянными.

## Next steps
- Слово владельца → раскатка: `git archive HEAD cli server skills webapp demo Dockerfile.webapi
  ops desktop/ui -o _deploy.tar` → scp на /opt/abop → `bash ops/deploy-webapi.sh` → проверить
  health + бандл-версию /desktop-ui-bundle.
- Дальше по отчёту аудита: вынос отчётной секции из run_exec.py; судьба cli/ape.py (11k строк).
- Бэклог §9 (вторая реплика API) — по-прежнему заморожен до конца аудита (аудит завершён,
  можно размораживать).
- Дима должен перезапустить десктоп, чтобы получить фиксы 3b4538a (Путь А).
