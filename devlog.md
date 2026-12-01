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
