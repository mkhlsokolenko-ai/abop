# ABOP — разворачивание, восстановление, настройка (runbook)

> Актуально на 2026-09-27. Прод: **server-1 `5.129.192.63`** (API, БД, auth, мониторинг) + **server-2 `201.51.5.24`** (шина Redpanda, коннектор-воркер, sLAVA) + арендованный **GPU-бокс** с LLM. Полный список эндпоинтов/портов — в [`API_ENDPOINTS_PORTS.md`](API_ENDPOINTS_PORTS.md). Инструкция для пользователя (как запускать агентов) — [`INSTRUKCIYA_ZAPUSK_AGENTA.md`](INSTRUKCIYA_ZAPUSK_AGENTA.md). Индекс документации — [`README.md`](README.md).
>
> **Чистая установка «с нуля»** — не этот runbook, а [`deploy/README.md`](../deploy/README.md):
> `cd deploy && cp .env.example .env && docker compose up -d --build`. Обязательных значений
> два (`PG_PASSWORD`, `ROUTEAI_API_KEY`); профили `auth`/`obs`/`bus` включаются явно.

---

## 1. Что где работает (топология)

### Публичный HTTPS-вход — `https://abop.engineer-ai.pro`

Caddy на пилоте (`ai-product-engineer-caddy-1`, `/home/slava/ai-product-engineer/Caddyfile`, сертификат Let's Encrypt автоматически) проксирует весь прод ABOP (`5.129.192.63:8091`): веб-платформа — `/`, тонкий клиент — `/desktop-ui/`, API — `/api/*`. DNS: `abop.engineer-ai.pro` A → `201.51.5.24` (reg.ru, вручную). Вход — тот же `/api/auth/login` (realm `abop`); Keycloak курса (`auth.engineer-ai.pro`) и портал не затронуты: отдельный поддомен и свои host-only cookie. Прямой адрес `http://5.129.192.63:8091` остаётся рабочим.

### server-1 `5.129.192.63` (Timeweb) — сервисы

| Что | Где | Порт | Персистентность |
|---|---|---|---|
| **ABOP Web API** (`abop-webapi`) | docker, `--network host`, `--memory=1536m` | 8091 | код в образе; данные — в томе `abop_ape` + Postgres |
| Воркеры очереди прогонов | внутри процесса API (`ABOP_RUN_WORKERS=4`) — **можно вынести, см. «Роль процесса»** | — | очередь `run_jobs` в Postgres |
| Postgres | server-1 | 5433 | том `ape_pg` (agents/contracts/runs/run_jobs/skills/schema_templates/report_templates/рецепты/…) |
| Keycloak | server-1 | 8811 | realm `abop` (JWT); **аутентификация на проде включена**, API без токена → 401 |
| Prometheus | docker (`ops/`) | 9091 | том `abop_prom_data`; цели: abop-webapi, redpanda, abop-connector |
| Grafana | docker (`ops/`) | 3300 | том `abop_grafana_data`; дашборды `abop-overview`, `abop-manager`, `abop-infrastructure` из `ops/grafana/dashboards/` |
| Демо-системы реестра (Redmine :3000 / BookStack :6875 / Twenty :3002 / Mailpit :8025,1025 / NocoDB / Gitea / Kroki / MinIO) | server-1 | см. API-док | свои тома |
| **Раннер песочницы** `abop-sbx-runner` | docker, host-сеть, слушает **только** `127.0.0.1:8790`; исполнение — в `abop-sandbox:latest` (`--network none`, лимиты) | 8790 | см. §6г |

### server-2 `201.51.5.24` — шина, коннектор, RAG

| Что | Порт | Заметки |
|---|---|---|
| **Redpanda** (Kafka-совместимая шина) | 9092 (SASL/SCRAM-SHA-256, user `abop`), admin 9644 | single node, `--memory 1G`, том `abop_redpanda`, пароль в `/root/abop_redpanda.env`; 9092/9644 открыты в DOCKER-USER/ufw **только для server-1** |
| **Коннектор-воркер** `abop-connector` | 9105 (`/healthz`, `/metrics`) | образ из `connector/`, том `abop_connector` (SQLite-дедуп), секреты систем в `/opt/abop-connector/systems.env` — см. [`CONNECTOR_WORKER.md`](CONNECTOR_WORKER.md) |
| **ТГ-бот онбординга** `abop-onboarding-bot` | — (исходящие) | заявка→код на почту→апрув; пилот видит и Telegram, и прод — бот здесь, платформа на server-1; env-файл `~/abop-bot.env` (600, секреты из Bao прода), том `abop_bot_db` (заявки) — см. [`ops/onboarding_bot/README.md`](../ops/onboarding_bot/README.md); отчёт прогона в чат владельца по слову — из контейнера бота `bot._скачать_отчёт(tg_id, bot.алиас(tg_id, "run", rid), None, bot.привязка(tg_id))` после `bot._token = bot.BOT_TOKEN` (тот же код, что кнопка «Отчёты»; токены не печатать) |
| sLAVA API + Qdrant | 8000 / 6333 | граф-RAG по семьям и нормам |
| Gotenberg | 3050 | HTML→PDF для отчётов |
| Снимок 1С (дамп + веб-клиент) | 8092 | `audit-data/dump.json`; ссылки из карточек находок (`ABOP_1C_WEB_URL`) |

### GPU-бокс (аренда Vast, L40S) — LLM

vLLM с **Qwen3-30B-A3B-Instruct-2507-FP8** (`http://95.3.33.46:44633/v1`, модель `qwen3-30b-a3b`), OpenAI-совместимый API, `response_format=json_schema` (xgrammar). Стоимость для ABOP = 0 ₽. IP:port меняются при пересоздании бокса — см. §6в. Ключи Vast/HF — вне репо. **Второй инстанс на том же аккаунте (red-team.tech) не трогать.**

**Где живут данные (важно для восстановления):**
- **Postgres (`ape_pg`)**: агенты, контракты, прогоны и очередь заданий, навыки-правки, **шаблоны навыков** (`schema_templates` — источник правды для рантайма), **шаблоны отчётов** (`report_templates`), определения рецептов/коннекторов (`dp_recipes`/`dp_connectors`), admin-config (в т.ч. override LLM), RBAC, память агентов, HITL-заявки, разметка находок, конформанс.
- **Том `abop_ape` (`/root/.ape`)**: файловые копии рецептов/коннекторов, сессии/память CLI, архив доски прогонов и **наследие** — `data/*.jsonl` (doc1c/ref1c/transaction/…) до переноса в Postgres. С 08.10 канонические записи Data Plane лежат в БД (`dp_records`, `server/dataplane_records.py`), и сервер на старте одноразово заливает туда каждую сущность, которая в БД пуста, а в файле есть. Том по-прежнему монтировать обязательно — но единственной точкой потери Data Plane он уже не является.
- **Том `abop_connector` (server-2)**: `connector.sqlite` (id исполненных команд — защита от дублей) и `1c-requests/` (заявки на выгрузку 1С).

---

## 2. Раскатка кода = пересборка образа `abop-webapi`

Каноничный скрипт: [`../ops/deploy-webapi.sh`](../ops/deploy-webapi.sh) — жёстко фиксирует том `abop_ape`, env-файл, health-check. В образ (`Dockerfile.webapi`) копируются `server/ cli/ skills/ reports/ scripts/ verticals/ webapp/ demo/ desktop/ui` — то есть **навыки (`SKILL.md` + `template.json`), бланки отчётов, сиды и UI десктопа едут вместе с кодом**; их правка на диске без пересборки живёт до пересоздания контейнера (`docker cp` — только для горячей проверки).

```bash
# на server-1
cd /opt/abop
# 1) выкатить код (из git или tar из git archive)
git pull   # или: tar -xf _deploy.tar

# 2) собрать и перезапустить (ВСЕГДА с томом abop_ape!)
bash ops/deploy-webapi.sh
```

Что делает скрипт (эквивалент вручную):
```bash
docker build -q -f Dockerfile.webapi -t abop-webapi .
docker rm -f abop-webapi 2>/dev/null || true
docker run -d --name abop-webapi --network host --restart unless-stopped --memory=1536m \
  --env-file /opt/abop/.env -v abop_ape:/root/.ape abop-webapi
curl -sf http://127.0.0.1:8091/api/health   # → {"ok":true,...}
```

### MCP-сервер на проде

С 08.10 в `/opt/abop/.env` стоит `ABOP_MCP=1`: сервер для чужих агентов поднят на `/mcp`
(streamable-http) того же порта 8091, то есть доступен везде, где доступен `/api`. Проверка:

```bash
curl -s -X POST http://127.0.0.1:8091/mcp/ -H 'Content-Type: application/json'   -H 'Accept: application/json, text/event-stream'   -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"probe","version":"0"}}}'
# в логах старта: {"event": "mcp.mounted", "tools": 11} и {"event": "mcp.lifespan_started"}
```

**Привязки тулов к шлюзам (11.12).** Шлюз `/mcp/{gid}` по умолчанию наследует ВСЕ тулы
отдела (конверт отдела не сужается сам). Нарезка — `PUT /api/mcp/gateways/{gid}/tools`
с `{tools:[{server,tool}]}` (пустой список = сброс к отделу): витрина шлюза становится
точной до тула — `mcp_servers` показывает только привязанное, непривязанный тул
отказывает честным текстом («не привязан к шлюзу… агентам видно только: …») и пишется в
журнал `GET /api/mcp/gateways/{gid}/journal` (кольцевой буфер процесса, 200 записей,
рестарт чистит; полный след — `mcp.gateway.call*` в observability). Валидация
привязок: сервер approved + scope отдела шлюза, тул из discover (иначе `422`); смена —
живой перемонт endpoint без рестарта.

Рукопожатие открыто (это сам протокол), **вызов инструмента без Bearer отвечает 401** — проверено
на проде. Выключение — убрать строку из `.env` и перезапустить контейнер; пересборка не нужна.

**Свой MCP-сервер через реестр: `mira-calc` (19.12).** Отдельный stateless-сервис вне webapi:
контейнер `mira-calc` (образ `mira-calc:38c3cda`, исходники `/opt/mira-calc/src/mira-calc`,
репозиторий — приватный fabric-gateway), `127.0.0.1:8791 → 8790` (8790 и 8795 на хосте заняты:
8790 — sandbox-раннер `abop-sbx-runner`), `--restart unless-stopped`, лимит 256 МБ, **без тома
`abop_ape`** — состояния не держит. Токен — `MIRA_TOKEN` в `/opt/mira-calc/mira-calc.env` (600);
webapi берёт его из OpenBao (`auth_ref = vault:mcp/mira-calc`), копия — KeePassXC. Проверка:
`curl -s http://127.0.0.1:8791/healthz`; `POST /mcp` без Bearer → 401.

Грабли (19.12):
- **Кэш реестра — process-local**: живой процесс видит новую запись только после пересоздания/рестарта
  контейнера (в шине инвалидации `cachebus` канала реестра нет). Прогон без простоя: исполнить в своём
  процессе внутри контейнера (`docker exec`, `ABOP_ROLE=worker`, `ABOP_RUN_WORKERS=0`, полная инициализация
  `app.router.on_startup`, задание забрать `run_queue.claim` сразу после `enqueue`, в Kafka сигнал не слать).
- **Запись реестра на прод-PG падала 500** (INSERT 15 колонок / 14 выражений) — исправлено `fc91b46`;
  до повторного выката ручки записи (`POST /api/mcp/servers*`) на проде отвечают 500, чтение работает.
  Заявку mira-calc на проде записали исполнением кода реестра в exec-процессе с исправленным SQL.
- MCP-тулы доходят до модели только текстом промпта навыка (`mcp:<сервер>:<тул>` в JSON-шаге
  `{"tool":…,"args":…}`), бюджет шагов — потолок среды («Настройки → Прогон», `limits.tool_steps` запуска; поле узла
  `tool_steps` умеет только снижать; в прогоне 19.12 — 3): длинная заявка обрезанными чтениями
  `data_get` (лимит был 4000 знаков; с 20.12 — 10000 на наблюдение) съела шаги до калькулятора.
  Лекарство (19.12, правки пакета): читать с `fields` (теперь есть и у `data_get`) — шапка заявки
  одним вызовом, тело отдельно; навыки уложены в два шага (чтение → расчёт); журнал шага и итоговый
  блок `tool_loop` несут наблюдения целиком, без выжимки (20.12) — потолок один: бюджет шагов
  (на проде 3 шага ≈ 31,5 тыс. знаков).

> ⚠️ **Никогда не запускать без `-v abop_ape:/root/.ape`** — потеряете память прогонов, архив доски и файловые рецепты. Канонические записи Data Plane с 08.10 в Postgres (`dp_records`), но переносом из файлов занимается старт сервера: подняв контейнер без тома ДО переноса, вы потеряете и их.

> HITL, подтверждённый из `docker exec` (cwd `/app`), рендерит PDF в `/app/ape_work/` — слой контейнера, не том: файл живёт до пересборки. Забирать `docker cp` либо рендерить заново по `GET /api/runs/{id}/report?format=pdf` (так делает бот).

### Деплой с локальной машины (как в разработке)
```bash
git -c core.autocrlf=false archive HEAD cli server skills reports scripts verticals webapp demo Dockerfile.webapi ops desktop/ui desktop/package.json docs/guide docs/execution/ABOP_Mindmap.html docs/execution/board.csv docs/execution/tasks.json docs/execution/Office.md docs/execution/progress.py docs/execution/progress docs/execution/office/work.json docs/execution/office/gaps.json -o _deploy.tar
scp _deploy.tar root@5.129.192.63:/opt/abop/
ssh root@5.129.192.63 'cd /opt/abop && tar -xf _deploy.tar && bash ops/deploy-webapi.sh'
```
> Список путей = тому, что копирует `Dockerfile.webapi` (server/cli/skills/reports/scripts/verticals/webapp/demo/desktop/ui + desktop/package.json + docs/guide + комплект Office из docs/execution): узкий tar без `reports`/`scripts` оставлял бы на сервере старые бланки и сиды — образ собирался бы из вперемешку.
> `/opt/abop` на сервере — не git-клон, а распакованный архив. `desktop/ui` в архиве нужен для **сайдкар-UI-прокси** (§10): ABOP отдаёт свежий UI десктопа через `/desktop-ui-bundle`. Перед раскаткой: `python webapp/build.py check` (бандл веба собран из `webapp/src`) и `ABOP_DEV_AUTH=1 pytest -q` — см. [`RELEASE_DISCIPLINE.md`](RELEASE_DISCIPLINE.md).
> `-c core.autocrlf=false` обязателен при сборке архива с Windows: без него `git archive` смуджит LF→CRLF (14.12 выкат приехал в CRLF целиком — JS жив, но «прод = репо байт-в-байт» и хэши бандла плывут). Страховка вторым слоем — `desktop/ui/** text eol=lf` в `.gitattributes`.

### Откат образа (новый контейнер не прошёл health) — проверено 19.12
`deploy-webapi.sh` печатает «health-check не прошёл», контейнер рестартует (`exit=3`, в логах `Application startup failed`). Простой идёт с момента `restart container`, поэтому откат — сразу, а причина разбирается потом:

```bash
cd /opt/abop
docker rm -f abop-webapi                                        # снять рестарты
docker tag abop-webapi:prev-<был> abop-webapi:latest            # latest — на рабочий образ
docker run -d --name abop-webapi --network host --restart unless-stopped \
  --env-file /opt/abop/.env -v abop_ape:/root/.ape abop-webapi:prev-<был>   # флаги = deploy-webapi.sh
curl -sf http://127.0.0.1:8091/api/health                        # ждём до минуты
```

Дерево хоста вернуть архивом прошлого коммита (тот же список путей; файлы, которых в нём нет, удалить руками), `.deployed-commit` остаётся прежним — его пишет `post_verify` только удачного выката. Причина: `docker logs abop-webapi 2>&1 | grep -A14 Traceback | tail -40`. **Перед выкатом коммита с новым стором или схемой — PG-тесты на настоящей базе (`ABOP_TEST_PG_DSN`)**: без неё на экспорте skip ≈ 18 тестов — все по базам; 19.12 так проехал `SCHEMA` бота с индексами по `tenant` до миграции, и прод стоял 2 минуты.

### 2а. Раскатка шаблонов навыков БЕЗ пересборки образа

Рантайм читает шаблоны только из БД (`schema_templates`); репо — посев. При старте образа `server/skill_templates.seed` идемпотентно сеет `skills/<sid>/template.json` (builtin, маркер отпечатка). Чтобы обновить шаблоны на работающем проде, не трогая образ:

```bash
python scripts/check_templates.py skills/*/template.json        # strict-совместимость + секция delivery
python scripts/push_templates.py --base http://5.129.192.63:8091 --user <admin> --password '...'   # все
python scripts/push_templates.py --base ... --only audit1c-rank,audit1c-explain --force            # выбранные, перезаписать ручные
```
Скрипт логинится (`POST /api/auth/login`) и шлёт `POST /api/schema-templates/import {source:"repo"}` (admin). Ручные правки в UI (`builtin=false`) без `--force` не перезаписываются; `POST /api/schema-templates/{id}/reset` возвращает версию из образа. Подробно — [`SKILL_TEMPLATES.md`](SKILL_TEMPLATES.md).

Шаблоны **отчётов** (`reports/<id>.html` → `report_templates`) сеются так же как builtin; правка в веб-редакторе (Данные → «Редактор шаблонов», `POST /api/report-templates/{id}`) имеет приоритет и переживает перенакат.

**Агент «Сверка двух актов» (по вложениям чата)** — черновик агента, сеется отдельным скриптом ПОСЛЕ раскатки образа (шаблон навыка и бланк подхватит старт контейнера, агент — нет):

```bash
ssh -F /c/temp/abop-ssh/config abop-prod
docker exec abop-webapi python scripts/seed_sverka_acts.py   # скрипт уже в образе (Dockerfile COPY scripts)
```

Идемпотентен (save_draft — UPSERT по `sverka-acts-2026`; Сверщика расхождений `finance-sverka-2026` не трогает). Проверка: `GET /api/agents` содержит «Сверка двух актов (по вложениям чата)», семья finance.

---

## 2б. Карта процессов: миграция при первой раскатке

Линза «Эксплуатирую» читает карту из собственных таблиц (`process_map`, `process_seats`,
`process_revisions`, `process_changes`, `process_presence`). Таблицы создаются сами при старте
(`process_store.init()`), но **данные не переезжают сами**: карта и назначения со старого стенда
лежат в `app_config.tree` / `app_config.assignments`.

Порядок на стенде, где карта ещё в `app_config`:

```bash
# 1. сухой прогон — показывает, что получится, ничего не пишет
docker exec abop-webapi python scripts/migrate_process_map.py

# 2. запись (после того, как отчёт устроил)
docker exec abop-webapi python scripts/migrate_process_map.py --apply
```

Что показывает отчёт и на что смотреть:

* **области процессов** — от них зависит, какой отдел сможет править какую ветку. По умолчанию
  заданы в самом скрипте, перекрываются `--area "Процесс=область"`. Область должна существовать
  среди семей, иначе процесс останется под `*` и править его сможет только администратор;
* **не сопоставлено с реестром агентов** — назначение ссылалось на агента по имени, и такого
  имени в реестре нет. Участок останется пустым: лучше видеть пустой участок, чем посаженного
  неизвестно кем.

**Окно между раскаткой и миграцией.** Пока миграция не прошла, карта пуста, и клиент у
администратора попытается создать её из демонстрационного сида. Это не разрушительно (та же
структура, следом ляжет миграция отдельной редакцией), но стенд будет выглядеть странно. Поэтому
миграцию запускают сразу после рестарта, тем же заходом.

После проверки карты в интерфейсе ключи `app_config.tree` и `app_config.assignments` сервером не
читаются — их можно удалить.

---

## 3. Observability-стек (Prometheus + Grafana)

```bash
cd /opt/abop
docker compose -f ops/docker-compose.observability.yml up -d
```
- Prometheus `http://5.129.192.63:9091` — пять целей (`ops/prometheus.yml`): `abop-webapi` (host :8091/metrics), `redpanda` (server-2 :9644/public_metrics, 30 с), `abop-connector` (server-2 :9105/metrics), `container-metrics` (:9102, CPU/RAM контейнеров), `node` (node-exporter :9100 + textfile — серверы, контейнеры, воркспейсы). Порты server-2 открыты только для server-1.
- Grafana `http://5.129.192.63:3300` (пароль админа неизвестен: admin/admin и env-креды дают 401,
  сброс — только по слову владельца). Источники: `abop-prom` (default), `Tempo`, `Loki` (18.12,
  `ops/grafana/provisioning/datasources/loki.yml` → `http://loki:3100`), `abop-pg`. Дашборд `abop-overview` (26 панелей) из смонтированной папки `ops/grafana/dashboards/`: прогоны/успех/стоимость/LLM-inflight, латентности, HTTP, **очередь** (ждут / выполняются / ждут HITL / RSS, p95 ожидания и исполнения), **шина и коннектор** (up, DLQ, лаг консьюмеров по `abop.*`, сообщения/с, команды по типам, p99 брокера, память/диск).
- Метрики ABOP: `abop_http_*`, `abop_runs_total`, `abop_run_seconds`, `abop_findings_total`, `abop_run_cost_rub_total`, `abop_deliveries_total`, `abop_run_soft_errors_total`; очередь — `abop_run_queue_depth`, `abop_run_queue_jobs{status}`, `abop_run_workers`, `abop_process_rss_mb`, `abop_run_queue_wait_seconds`, `abop_run_job_seconds{kind}`, `abop_run_jobs_total{status}`, `abop_run_backpressure_total`; LLM — `abop_llm_inflight`, `abop_llm_fallback_total{model}`; шина — `abop_bus_messages_total{topic}`, `abop_bus_events_total{system}`, `abop_bus_errors_total`, `abop_bus_dlq_total{source}`; коннектор — `abop_connector_{consumed,done,failed,dlq,duplicate}`, `abop_connector_commands_total{kind}`.
- Сквозной `trace_id` — заголовок `X-Trace-Id` (генерится/пробрасывается), в прогоне поле `trace_id`, в сообщениях шины заголовок `x-trace-id`.
- В интерфейсе ABOP (рейл «наблюдаемость») — ссылки **Loki** и **OpenTelemetry**: обе ведут в Grafana Explore и фильтруются по `trace_id` последнего прогона (LogQL `{job="abop"} |= "…"`, TraceQL `{traceId="…"}`). Datasource Grafana с именем `Loki` провижинится (18.12); сам Loki — отдельный compose `/opt/loki`, с 18.12 на bridge-сетях (`loki_default` + `ops_default`), порт 3100 опубликован только на `127.0.0.1` (для webapi в host-сети) — до 18.12 был `network_mode: host`, и 3100 был открыт из интернета. **Трейсы (P1-7):** в стеке — `tempo` (`ops/tempo-config.yml`, OTLP/HTTP на `127.0.0.1:4318`, datasource `Tempo` провижинится из `ops/grafana/provisioning`); включаются `ABOP_OTEL_URL=http://127.0.0.1:4318` в `/opt/abop/.env` + рестарт `abop-webapi`. Спаны — `abop.run` (ход, итоговая стоимость), `gen_ai.chat` (модель, токены, `abop.cost_rub`), `abop.tool` (исход). OTel traceId — лог-`trace_id` (16 hex) + 16 нулей.
- LLM-трейсы (langfuse) — каркас; включаются заданием `LANGFUSE_URL/PUBLIC_KEY/SECRET_KEY`.

**Инфраструктурный дашборд `abop-infrastructure` (18.12.2026, слово владельца)** — отдельный дашборд
«серверы · сервисы · воркспейсы» (`ops/grafana/dashboards/abop-infrastructure.json`, 32 панели): диск/RAM/
swap/load/uptime по серверам, сеть, контейнеры обоих серверов (состояние · RAM · CPU · лог · перезапуски ·
время работы), доступность целей, воркспейсы Coder (том, persist, CPU/RAM, статус). Источники:
- `node-exporter` + textfile-коллектор `/var/lib/node-exporter/textfile_collector/abop_infra.prom`, который раз в
  минуту пишет `abop-infra-metrics.timer` → `/usr/local/sbin/abop-host-metrics.sh all` (показатели хоста из
  `/proc`, все контейнеры через `docker inspect`, воркспейсы; исходники — `ops/abop-host-metrics.sh` и
  `ops/abop-log-guard.sh` в репозитории, на серверах те же файлы). Показатели **server-2 тянутся по SSH** (forced-command ключ
  `/root/.ssh/abop_metrics_pilot` → `slava@pilot:~/abop-host-metrics.sh host`): порт node-exporter на pilot
  открыт из интернета, поэтому там экспортер не поднят. В `prometheus.yml` у job `node` стоит `honor_labels: true`.
- CPU/RAM контейнеров — cgroup-экспортер (`abop_container_cpu_seconds_total`, `abop_container_memory_bytes`).
  У Coder нет `/metrics` — состояние воркспейсов выводится из контейнеров `coder-<владелец>-<имя>`.
- Логи: `json-file` **20 МБ × 5** на контейнер (100 МБ; задано явно в compose стека и Loki), повёрнутые сегменты
  старше **14 дней** удаляет `abop-log-guard.timer` (04:20, `/usr/local/sbin/abop-log-guard.sh`; активный лог
  без лимита >100 МБ режется до 20 МБ; контейнеры `redteam*`/`rt-*` не трогаются), journald — 500 МБ / 30 дней
  (`/etc/systemd/journald.conf.d/50-abop-limits.conf`), Grafana и Loki — `log_level: warn`.
- **Нужен перезапуск dockerd** (`systemctl restart docker`, окно согласовывать): default `log-opts` из
  `daemon.json` действуют только для контейнеров, созданных после рестарта; кроме того после
  `systemctl reload docker` демон (29.1.3) теряет адрес `host-gateway` и подставляет `invalid IP` — до рестарта
  стек поднимается с `ABOP_HOST_GATEWAY=172.17.0.1`, а создание новых воркспейсов Coder (`ip = "host-gateway"`
  в шаблоне) будет падать. `live-restore: true` уже включён.
- Prometheus: при ошибке `WAL truncation in Compact` (каждые 2 ч с 24.11) — битый сегмент WAL; лечится
  остановкой Prometheus и очисткой `wal/` + `chunks_head/` в томе `ops_abop_prom_data` (потеря ≤ последних часов,
  блоки целы). 18.12 потеряно ~2,5 ч.

**Второй источник данных — Postgres (13.10, ADR-065).** Prometheus отвечает «как работает
система», Postgres — «что сделали люди и их агенты»: дашборд `abop-manager` (прогоны и стоимость
по дням и отделам, «кто что запускал», «что ушло наружу», «не дошло»).

Три вещи, без которых панели пустые, и каждая проверена на проде:

1. **Роль только на чтение.** Grafana — SQL-консоль в руках вошедшего; прикладной пользователь
   позволил бы править журнал прогонов.
   ```sql
   CREATE ROLE grafana_ro LOGIN PASSWORD '…';
   GRANT CONNECT ON DATABASE abop TO grafana_ro;
   GRANT USAGE ON SCHEMA public TO grafana_ro;
   GRANT SELECT ON runs, run_jobs, hitl_items TO grafana_ro;
   ```
2. **Адрес базы — по сети контейнеров, а не через host-gateway.** Postgres опубликован как
   `127.0.0.1:5433`, то есть только на петлевом интерфейсе хоста: из контейнера Grafana
   `host.docker.internal:5433` даёт `connection refused`. Поэтому контейнер базы подключается в
   сеть стека, и Grafana ходит по имени:
   ```bash
   docker network connect ops_default svod-analytics-pg     # имя контейнера базы на server-1
   ```
3. **Пароль и имя хоста — в `/opt/abop/ops/.env`** (рядом с compose-файлом, права 600):
   `GF_DS_PG_PASSWORD=…`, `GF_DS_PG_HOST=svod-analytics-pg:5432`. В репозитории их нет.

Проверка роли без Grafana (пароль админа Grafana может быть сменён):
```bash
P=$(grep -oP 'GF_DS_PG_PASSWORD=\K.*' /opt/abop/ops/.env)
docker run --rm --network ops_default -e PGPASSWORD="$P" postgres:16-alpine \
  psql -h svod-analytics-pg -p 5432 -U grafana_ro -d abop -t -c 'SELECT count(*) FROM runs'
docker run --rm --network ops_default -e PGPASSWORD="$P" postgres:16-alpine \
  psql -h svod-analytics-pg -p 5432 -U grafana_ro -d abop -t -c 'DELETE FROM runs WHERE false'
# первая команда отдаёт число, вторая обязана ответить «permission denied for table runs»
```

---

## 4. Восстановление Data Plane (если прогоны дают 0 находок)

Симптом: прогон отрабатывает <1с, `findings: 0`, LLM не звался. Диагностика по шагам:

```bash
# 1) том смонтирован?
docker inspect abop-webapi --format '{{json .Mounts}}' | grep abop_ape

# 2) файлы данных есть и непустые?
docker exec abop-webapi wc -l /root/.ape/data/*.jsonl
#   ожидаемо: doc1c.jsonl ~300+, ref1c.jsonl ~150+, transaction.jsonl ~15

# 3) data_query отдаёт записи?
docker exec abop-webapi python -c "import sys;sys.path.insert(0,'/app/cli');import ape;print('doc1c',len(ape.data_query('doc1c',limit=99999)))"
```

- **Файлы есть, но data_query=0** → это была бага бинарного TTL (исправлено 2026-09-18: версионная freshness — последняя версия не протухает по времени). Если снова всплывёт — проверить `_fresh`/`data_query` в `cli/ape.py`.
- **Файлы пусты** → прогнать рецепты наполнения:
```bash
TOKEN=$(curl -s -XPOST http://127.0.0.1:8091/api/auth/login -H 'Content-Type: application/json' \
  -d '{"username":"<admin>","password":"<pass>"}' | python3 -c 'import sys,json;print(json.load(sys.stdin)["access_token"])')
for r in audit1c_docs audit1c_refs invoices crm_deals payments redmine_issues; do
  curl -s -XPOST "http://127.0.0.1:8091/api/data/recipes/$r/run" -H "Authorization: Bearer $TOKEN"; echo
done
```
Рецепты тянут из источников (дамп 1С `201.51.5.24:8092`, CRM и т.п.) и пишут в `~/.ape/data/*.jsonl`.

**Версионная семантика (решение владельца 2026-09-18):** `data_query` держит ПОСЛЕДНЮЮ созданную версию записи всегда (не протухает по wall-clock); по TTL уходят только перекрытые старые версии (`_data_compact` при `data_run`). `include_stale=True` → вся история версий.

---

## 5. Запуск демо-агента (после разворачивания)

Три готовых сценария (кнопка «▶ Собрать и запустить» на канве, либо API):
```bash
# идемпотентно собрать агента из demo/<scenario>/ и запустить
curl -s -XPOST http://127.0.0.1:8091/api/demo/prepare -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' -d '{"scenario":"invest1c"}'   # invest1c | fin | mailtasks | bft | oddc
# синхронно (201 с результатом) …
curl -s -XPOST http://127.0.0.1:8091/api/runs -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' -d '{"agent_id":"audit1c-holding-2026.v1"}'
# … или через очередь (202 + job_id, статус по GET /api/runs/jobs/{id})
curl -s -XPOST 'http://127.0.0.1:8091/api/runs?async=1' -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' -d '{"agent_id":"audit1c-holding-2026.v1"}'
```
Демо-пакеты — `demo/<ключ>/` (contract*.json + agent_body.json): invest1c, fin, mailtasks, bft, oddc; `demo/plan` без контракта — prepare отвечает 404 «неполон». Ручка смотрит только `demo/` (`server/routes/admin.py:45`), поэтому Аудитор 1С отсюда не собирается — он шаблон отдела `verticals/audit1c/` (проверено на проде 2026-12-19). Требуют наполненного Data Plane (§4). Результат аудитора с шаблонами доставки (`audit1c-explain`, `audit1c-rank`) создаёт HITL-заявки с превью задач Redmine — подтверждение в чате десктопа или в очереди HITL веба.

---

## 6. Конфигурация (`.env` на server-1)

Полный список — в [`API_ENDPOINTS_PORTS.md` §3](API_ENDPOINTS_PORTS.md). Ключевое:

| Группа | Переменные | Заметки |
|---|---|---|
| База / auth | `POSTGRES_DSN`, `KEYCLOAK_ISSUER`, `KEYCLOAK_JWKS_URI`, `KEYCLOAK_JWKS_INTERNAL`, `KEYCLOAK_AUDIENCE`, `ABOP_ORG_LOGIN` | Без `KEYCLOAK_JWKS_URI` API **fail-closed** (401). `ABOP_DEV_AUTH=1` — аноним = admin, **только локальная разработка/CI**, на проде не задавать. Вход — только учётной записью организации на всех трёх поверхностях: веб и тонкий клиент → `/api/auth/login`, десктоп → сайдкар `/api/auth/org-login` → `/api/auth/login` (realm `abop`, ключ — `ABOP_ORG_LOGIN`); при заданном `ABOP_ORG_LOGIN` токены доп. issuer получают 401, ручки `/api/modules/auth/*` — 501. `ABOP_EXTRA_JWKS` (доп. доверенный issuer, курсовой Keycloak) и `ABOP_DESKTOP_KC`/`ABOP_DESKTOP_KC_CLIENT` (запасной вход «аккаунтом приложения») **с прода сняты 19.12** — остались в коде как необязательные. Смена env = правка `/opt/abop/.env` (бэкап рядом, root 600: `.env.bak-20261219-extra`) + пересоздание контейнера `bash ops/deploy-webapi.sh` (`docker restart` env не перечитывает) |
| LLM | `LOCAL_LLM_BASE_URL`, `LOCAL_LLM_MODEL`, `LOCAL_LLM_API_KEY` (`EMPTY`), `ROUTEAI_BASE_URL`, `ROUTEAI_API_KEY`, `ROUTEAI_STANDARD_CASCADE` (`local/qwen3-30b-a3b,…` — local первым, RouteAI fallback), `ROUTEAI_RESEARCH_CASCADE`, `ROUTEAI_CODE_CASCADE`, `ABOP_LOCAL_LLM_TIMEOUT` (300 — свой бокс, длинные схемы), `ABOP_LLM_TIMEOUT` (120 — облако), `ABOP_LLM_MAX_INFLIGHT` (12), `ABOP_CHAT_MAX_TOKENS` (8192 — длина свободного ответа в чате, лимит сервера) | Override адреса бокса — §6в |
| Прогон | `ABOP_RUN_LLM_CONCURRENCY` (8 на своём боксе; 2–3 на RouteAI), `ABOP_RUN_MAX_TOKENS` (1600, нарратив), `ABOP_RUN_MAX_TOKENS_TEMPLATE` (3200 — навыки с подробной схемой без своего `max_tokens`), `ABOP_RUN_MAX_TOKENS_FREE`, `ABOP_RUN_STRUCTURED` (1), `ABOP_RUN_LLM_RETRIES/BACKOFF/TRUNCATE`, `ABOP_RUN_CACHE`, `ABOP_TOOL_STEPS` (2 — шагов tool-calling на навык) | |
| Очередь | `ABOP_RUN_WORKERS` (4 на проде, код-дефолт 2; **0 — процесс не исполняет прогоны**), `ABOP_USER_CONCURRENT` (1), `ABOP_RUN_TIMEOUT` (600), `ABOP_RUN_STALE_SEC` (90 — переклад зависших раз в минуту), `ABOP_RUN_MEM_SOFT_MB` (бэкпрешер по RSS), `ABOP_FAMILY_CONCURRENT` (4; 0 — выключен) — лимит одновременных прогонов на отдел, 02.12 §9 | |
| Роль процесса | `ABOP_ROLE`: `all` (умолчание — и отвечает, и считает), `api` (только отвечает), `worker` (только считает) | см. «Роль процесса» ниже |
| Сменный рантайм (ACP) | `ABOP_ACP_COMMAND` (команда запуска внешнего движка-адаптера, shlex; **пусто — внешние прогоны невозможны**), `ABOP_ACP_TIMEOUT` (900), `ABOP_ACP_PERMISSION_TIMEOUT` (300 — сколько ждать решения человека по `session/request_permission`) | Прогон агента с `graph.engine=acp` идёт ACP-мостом (`server/engine_acp.py`, P1-1): песочница прогона, fs-гейты, единый HITL и журнал. Переключение агента — `POST /api/agents/{id}/engine`. Демо-движок для стенда: `ABOP_ACP_COMMAND="python /app/scripts/acp_demo_engine.py"` (детерминированный ACP-сервер без LLM; спрашивает разрешение при `ABOP_DEMO_ACP_ASK=1`) |
| Эмбеддер | `EMBED_BACKEND`: `routeai` (умолчание — облако) \| `local`; `EMBED_BASE_URL` (`http://127.0.0.1:8085/v1`), `EMBED_MODEL_LOCAL` (`intfloat/multilingual-e5-base`), `EMBED_TIMEOUT` (60) | см. «Свой эмбеддер» ниже |
| Шина | `ABOP_BUS` (`kafka` \| `pg`), `ABOP_KAFKA_BROKERS` (`201.51.5.24:9092`), `ABOP_KAFKA_SASL_USER`, `ABOP_KAFKA_SASL_PASSWORD`, `ABOP_KAFKA_TOPIC_REQUESTS/RESULTS/DLQ`, `ABOP_KAFKA_GROUP` (`abop-run-workers`), `ABOP_KAFKA_EVENTS_GROUP` (`abop-triggers`), `ABOP_KAFKA_PARTITIONS` (3) | Брокер недоступен → откат на PgBus, задания не теряются |
| Rate-limit | `ABOP_USER_RATE_MAX` (30), `ABOP_USER_RATE_WINDOW` (300 с) | 429 при превышении |
| Планировщик | `ABOP_SCHEDULER` (0=выкл), `ABOP_SCHEDULER_TICK`, `ABOP_SCHEDULER_MIN_INTERVAL`, `ABOP_SCHEDULER_MAX_FIRES` | leader-election через advisory lock |
| RAG / данные | `SLAVA_API_BASE_URL`, `QDRANT_URL`, `QDRANT_API_KEY`, `EMBED_MODEL` (`baai/bge-m3`), `ABOP_1C_WEB_URL` (веб-клиент 1С для ссылок из карточек) | |
| OUT-доставка | `GOTENBERG_URL`, `BOOKSTACK_URL/TOKEN`, `MAILPIT_HOST/PORT`, `REDMINE_*`; реальные API — `YOUGILE_TOKEN/COLUMN_ID`, `YANDEX_SMTP_*` | Без токенов — dry_run. Команды через шину исполняет коннектор со **своими** секретами (`systems.env` на server-2) |
| Observability | `LANGFUSE_URL/PUBLIC_KEY/SECRET_KEY`, `LOG_LEVEL` | |
| Лестница ответственности | `ABOP_COLLEAGUE_DOMAINS` (контур организации; на проде `demo.local`) | **Fail-closed:** не задан ⇒ любой адресат внешний (У2), и отправка из мессенджера закрыта. По нему письмо коллеге — У1, клиенту — У2 (ADR-060) |
| Агент бэклога | `REDMINE_CLOSED_STATUS_ID` (на проде `5` = «Закрыта», `is_closed=true`) | Не задан ⇒ агент **комментирует** задачу, но статус не трогает. Идентификаторы статусов свои в каждой установке: `GET /issue_statuses.json` (ADR-067) |
| Песочница | `ABOP_SANDBOX` (**1** — включена по умолчанию, `=0` — осознанное выключение), `ABOP_SANDBOX_RUNNER` (`http://127.0.0.1:8790`), `ABOP_RUNNER_KEY` (общий с раннером), `ABOP_SANDBOX_IMAGE` (`abop-sandbox:latest`), `ABOP_SANDBOX_MEM/CPUS/PIDS/TIMEOUT` (512m/1/128/60), `ABOP_SANDBOX_CPU_BUDGET` (120 cpu-сек/прогон, 0=выкл), `ABOP_SANDBOX_SECRETS_DIR` (локальная разработка, прод — `/opt/abop-runner-secrets` у раннера); `ABOP_WEBAPI_MEM/CPUS` — лимиты контейнера API, env **хоста** при деплое, в `.env` не класть | Тул `sandbox_python` — см. §6г |
| Секреты | `ABOP_SECRETS_BACKEND` (`db` — ключи в PG, поведение по умолчанию; `vault` — значения во внешнем менеджере, в PG только ссылка `vault:<имя>`), `VAULT_ADDR`, `VAULT_TOKEN`, `ABOP_VAULT_MOUNT` (`secret`), `ABOP_VAULT_PREFIX` (`abop`), `ABOP_VAULT_TIMEOUT` (5), `ABOP_CONNECTOR_VAULT_PATH` (`connectors` — путь секретов коннектора) | `GET /api/admin/secrets` — состояние; см. §6д |
| Дизайн v9 | ~~`ABOP_UI_SCREENS`~~ — **выпилен 10.12 16:10** (слово «убирай флаги»: все 12 экранов перенесены и выкачены, гейт больше не нужен), **выкачено на прод 17:07** (переменная в `.env` мертва и оставлена безвредной; v9-рейл/развод чипа/§5.9 тем же деплоем) | Механизм переноса v9 (09.12–10.12) шёл по экранам: env → `/api/health` → `ui_screens` → фронт. После завершения переноса выпилен: `server/web_api.py` (health без `ui_screens`), `webapp/src/template.html` (условия гейтов → безусловные экраны, «Клиенты» — экран приложения, «Расходы» — постоянный пункт рейла). Откат = git до 003bb0d. Экраны v9: Обзор, Клиенты, Данные (+Правила), Навыки, Загрузка, Расходы, Настройки, Админ, MCP Gateway, LLM Proxy, Инструменты, База знаний |

## 6а. Аудируемость, трассировка, наблюдаемость

- **Grafana дашборд** (`ops/grafana/`, auto-provisioning): datasource Prometheus + дашборд «ABOP — Обзор» (см. §3). Grafana `:3300`, Prometheus `:9091`.
- **Аудит-трасса прогона** (`result.trace`): по каждому навыку — какие сущности читал + **происхождение данных** (`ape.entity_provenance`: рецепт/источник/сколько записей/свежесть `fetched_at`), какая модель рассуждала, токены, тайминг, формат вывода, вызовы инструментов (`kind=tool` на доске). В каждом прогоне (`GET /api/runs/{id}`); структурированные ответы навыков — `result.skill_outputs`.
- **Сквозной trace_id** (`X-Trace-Id`), структурные JSON-логи (`docker logs abop-webapi`), per-skill тайминги (`run_metrics.timings`), «не молчим» (`soft_errors`).
- **Langfuse LLM-трейсы** (`server/langfuse_trace.py`): каркас, no-op без ключей. Self-host langfuse v3 требует ClickHouse+Redis+PG — на memory-tight хост не влезает, использовать облако или отдельную машину.

## 6б. Шина Redpanda и коннектор-воркер (server-2)

- **Топики** (создаются идемпотентно при старте API): `abop.runs.requests`, `abop.runs.results`, на каждую из систем реестра (`GET /api/systems`) — `abop.<система>.events` и `abop.<система>.commands`, единый `abop.dlq` (заголовки `source-topic`, `error`, `x-trace-id`, `command-id`). Схемы `abop.event/1.0` / `abop.command/1.0`: `{system, type, payload, ts, trace_id, actor}`.
- **События → триггеры**: `run_bus.events_loop` (группа `abop-triggers`) → `triggers.on_bus_event` → последние версии агентов с event-триггером на систему (ABAC по семье, фильтр `event_type`); служебные `command.*` триггеры не будят без явной подписки.
- **Команды → коннектор**: навык публикует через `publish_command_governed` (система в реестре + доступна семье + режим навыка; `write`/`payload.hitl` → HITL канала `command`), коннектор исполняет и отвечает `command.done|failed`.
- **Проверка**: `GET /api/bus` (драйвер, брокеры, топики), `GET /api/bus/tail?topic=abop.redmine.events`, `GET /api/bus/dlq`; `POST /api/bus/publish {system:"redmine", kind:"commands", type:"echo", payload:{}}` → `command.done` за миллисекунды. На server-2: `docker logs abop-connector`, `curl 127.0.0.1:9105/healthz`.
- **Поднять/обновить коннектор** (server-2): `docker build -t abop-connector connector/ && docker run -d --name abop-connector --restart unless-stopped --env-file /opt/abop-connector/systems.env -v abop_connector:/data -p 9105:9105 abop-connector`. `ABOP_CONNECTOR_DRY_RUN=1` — ничего наружу. Ошибочную команду переиграть = опубликовать заново с новым id.
- ⚠️ У `redpanda start` этой версии нет флага `--admin-addr` — admin API слушает 0.0.0.0:9644 внутри контейнера, достаточно `-p 9644:9644`.
- Подробно: [`CONNECTOR_WORKER.md`](CONNECTOR_WORKER.md), [`CONCEPT_SCALING_OBSERVABILITY.md` §15](CONCEPT_SCALING_OBSERVABILITY.md).

## 6в. LLM-бокс: адрес, override, каскад

- **Два места адреса.** Базовый — `.env` (`LOCAL_LLM_BASE_URL`, `LOCAL_LLM_MODEL`), применяется при старте контейнера. Поверх — **runtime-override** `POST /api/admin/llm {base_url, model?, api_key?}` (manager+; хранится в `admin_config` ключ `llmOverride`, переживает рестарт, разлетается по репликам через cachebus); пустой `base_url` → сброс на env. Текущее: `GET /api/admin/llm` или `GET /api/models` (`local.base_url`, `local.override`, `profiles.standard.cascade`, `active`).
- **Пересоздали бокс (новый IP:port)** → либо `POST /api/admin/llm` с новым адресом (без рестарта), либо поправить `.env` и пересоздать контейнер. Если override указывает на недостижимый бокс, при старте он игнорируется — лог `llm.override_unreachable` (fallback на env).
- **Признаки отката каскада** (local → RouteAI, платно): в логах `docker logs abop-webapi | grep llm.cascade_fallback` (модель, base_url, ошибка), метрика `abop_llm_fallback_total{model}` в Prometheus/Grafana, в прогоне `model` навыка ≠ `local/qwen3-30b-a3b` и стоимость > 0. Типичная причина — ReadTimeout на длинных схемах: у своего бокса таймаут `ABOP_LOCAL_LLM_TIMEOUT=300`, у облака `ABOP_LLM_TIMEOUT=120`.
- **Reasoning-модель вернула пустой content** (`finish_reason=length` — «мышление» съело `max_tokens`): сначала та же модель повторяется с бюджетом ×4 (до 32000) — событие `llm.reasoning_escalation` (model, было, стало), счётчик `abop_llm_reasoning_escalation_total{model}`; каскад (`llm.cascade_fallback` с `reasoning исчерпал max_tokens=<конечный бюджет>`) — только если и повтор пуст. Частые эскалации — знак, что лимит ответа навыка или бюджет шага инструментов в «Настройки → Прогон» задран ниже, чем модель «думает»; пустой content с иным `finish_reason` (`finish_reason=…` в событии) бюджетом не лечится — это отказ провайдера.
- **Проверка бокса напрямую**: `curl http://<ip>:<port>/v1/models`; в ABOP — `GET /api/models` и тестовый прогон (`skill_outputs` с моделью local, стоимость 0 ₽).
- **Каскад/`active` в витрине — под политикой человека** (17.12): `/api/models` и `/api/llm/status` с Bearer сужают каскад модельной политикой R-04 тем же резолвером, что чат (`server/llm_policy.py`, `видимый_каскад`) — веб показывает то, чем ответят. Без Bearer `/api/models` открыт и отдаёт каскад среды целиком (диагностика бокса — как раньше); политики нет — ответ прежний.
- Инцидент 27.09: основной бокс застрял в очереди Vast, на время подняли новый; когда старый поднялся — вернулись на него (адрес выше), временный удалить/удалён. Правило: после смены бокса — `GET /api/models` и тестовый прогон с `model=local/…`, 0 ₽. Ключи и IP боксов — вне репо.

## 6г. Песочница `sandbox_python` (FR-6, ADR-090)

- **Зачем.** Тул `sandbox_python` — произвольные pandas/numpy-расчёты навыков в изоляции; закрывает RCE-риск `exec()` в процессе API (бэклог #3). С 05.12 (P0-2) **включена по умолчанию**; `ABOP_SANDBOX=0` — осознанное выключение. Нет docker/раннера — тул честно отвечает `SandboxUnavailable`, прогон не падает. С 01.12 раннер же исполняет и **тулы отделов** (`POST /run`, ADR-101): образ/команда из записи реестра `тул`, аргументы JSON в stdin, файлы base64 в `/work`, выходные — из `/work/out` (капы 5/8 МБ).
- **Артефакты результатов (срез 2, 01.12).** Файлы из `/work/out` ложатся записями сущности `артефакт` в Data Plane (TTL неделя): в наблюдении тулa и в ответах MCP — карточка с `id`, байты — `GET /api/artifacts/{id}` (Bearer, analyst+, чужой отдел = 404). Наружу каталог и запуск тулов — MCP `dept_tools` / `dept_tool_run` / `artifact_get` (те же гейты через `run_tool`). Закрытые сессии (срез 3) кладут урожай той же сущностью (`тул:"сессия"`).
- **Сессии (срез 3, 01.12).** `/work` между шагами: `sandbox_open → sandbox_exec×N → sandbox_close` (конверт навыка через frontmatter `tools:`; сущность `сессия` в Data Plane, ABAC отдела; TTL скользящий — шаг отодвигает срок). Прод: том `abop-sbx-*` на раннере (`/session/{open,exec,close,list}`); локально — папка `abop-sessions/`. Два жнеца: API-петля (`sessions.жнец_loop`, api-роль) закрывает протухшие по записям → урожай в артефакты; раннер-нить (минута) жнёт тома на диск (`abop-sbx-harvest/`, 7 дней — закрытие ответит «жнец_раньше») и чистит диск; рестарт раннера восстанавливает реестр из `docker volume ls`. Квоты: слоты исполнения `ABOP_SANDBOX_PARALLEL=4` (все виды, отказ = `SandboxQuota` данными), отделу `ABOP_SANDBOX_SESSIONS_DEPT=4`, установке `ABOP_SANDBOX_SESSIONS=16`, раннеру `ABOP_SESSION_MAX=64`; TTL `ABOP_SANDBOX_SESSION_TTL=3600` (потолок `_TTL_MAX=86400`, раннер `_HARD_TTL` тот же). Имена файлов: `..`-сегменты отклоняются («отклонены» в ответе), абсолютные нормализуются в /work.
- **Секреты и сеть тулов, цпу-учёт (срез 4, 01.12, ADR-102).** Запись тулa: `"секреты": ["имя"]` — имена файлов `/opt/abop-runner-secrets/` (KEY=VALUE, root:600, кладёт владелец; раннер подкладывает значения в env контейнера через `--env-file` — мимо argv/журнала/модели; нет файла = `SecretMissing`, тул не поднимается). `"сеть": true` требует `"домены": ["…"]` — per-call squid в сети `abop-egress` (ACL только эти домены; squid двужильный: слушает в egress, наружу ходит через default bridge — раннер после connect возвращает default-маршрут через gw моста, `--cap-add NET_ADMIN`), прямой egress из сети режет `DOCKER-USER`; полный доступ — осознанное `"сеть": "bridge"`. `сеть:true` без доменов = отказ `NetworkPolicy` fail-closed. Каждый ответ раннера несёт `цпу_сек` (честный cgroup v2 учёт); бюджет прогона `ABOP_SANDBOX_CPU_BUDGET=120` cpu-сек (0 = выкл): отказ данными ДО следующего запуска, работающий не прерывается; рестарт API обнуляет (мягкий). Локальная разработка: секреты — `ABOP_SANDBOX_SECRETS_DIR`, egress — честный отказ с подсказкой (периметр у раннера), `сеть:"bridge"` для тестов.
- **Каталог тулов (срез 2, 01.12; +3 тула 02.12).** 7 образов `abop-toolbox-{science,ocr,arch,docs,tables,web,pdf}:1` (ops/deploy-toolbox.sh; сеть выключена у всех, кроме `web` — и только на домены его записи, раннер ADR-102) + записи реестра сидом `scripts/seed_tools.py` (идемпотентен, reset по recipe — рукописные тулы методологов не трогает). Человек зовет те же тулы из чата: `GET /api/tools`, `POST /api/tools/{id}/run` (отдел из JWT, файлы результата — артефакты); контракт тула: stdin JSON — параметры, входные файлы — в /work, выходные — в /work/out.
- **Встроенные тулы (`тип: "встроенный"`, 12.12).** Запись без образа: поле `вид` выбирает исполнителя внутри ABOP (`department_tools.вызвать_встроенно`), поле `операция` — режим. Без песочницы, раннера, цпу-бюджета и артефактов — это HTTP/чтение, не docker; отдел-скоуп (`найти`) и guardrails — те же, в `run_tool` до ветки. Вид `outline` (забор НСИ, §5.14): `outline_search` / `outline_doc`, см. 7г.
- **Топология.** `abop-webapi` (host-сеть) → HTTP `127.0.0.1:8790` с `X-Runner-Key` → контейнер `abop-sbx-runner` (docker:cli + сокет) → `docker run --network none --memory 512m --cpus 1 --pids-limit 128 abop-sandbox:latest python -I /work/main.py`. Docker-сокета у API-контейнера НЕТ. Раннер слушает только localhost. Сессионные тома `abop-sbx-*` живут на хосте server-1 (`docker volume ls | grep abop-sbx-`, жатва раннера — `ls /tmp/abop-sbx-harvest/`). Срез 4: сеть `abop-egress` (docker network, тулы с сетью + пер-call squid `abop-squid-*` в ней; DOCKER-USER режет из её подсети всё, кроме 3128 внутрь), секреты `/opt/abop-runner-secrets` → `/secrets:ro` раннеру, `/sys/fs/cgroup:ro` — учёт цпу (нити читают `cpu.stat` живых контейнеров).
- **Два образа.** `abop-sandbox:latest` (исполнение, `ops/sandbox-runner/Dockerfile.sandbox`: pandas/numpy/openpyxl — меняли зависимости ⇒ пересобрать) и `abop-sbx-runner` (HTTP-раннер). Оба собирает `ops/deploy-sandbox-runner.sh` на server-1; `/tmp` пробрасывается 1:1 — пути bind-томов контейнеров резолвит демон хоста, путь раннера должен существовать на хосте.
- **Включение (день первый).** Флаг больше не нужен — песочница включена по умолчанию. (1) `bash ops/deploy-sandbox-runner.sh` — поднимет раннер, ключ `ABOP_RUNNER_KEY` возьмёт из `.env` или сгенерирует и допишет; тот же скрипт ставит egress-периметр (`ops/deploy-egress.sh`: squid-образ, сеть `abop-egress`, DOCKER-USER) + монтирует раннеру секреты и `/sys/fs/cgroup:ro`; (2) в `/opt/abop/.env` задать `ABOP_SANDBOX_RUNNER=http://127.0.0.1:8790`, `ABOP_SANDBOX_IMAGE=abop-sandbox:latest` (`ABOP_SANDBOX=1` уже не обязателен, но безвреден); (3) `bash ops/deploy-webapi.sh` — env читается только при создании контейнера, скрипт сам предупредит, если раннер не отвечает. Выключить песочницу целиком — `ABOP_SANDBOX=0` в `.env` и пересоздать контейнер (осознанное исключение: код снова исполняется в процессе API). Срезы 3–4 новых обязательных env не приносят — квоты/TTL/бюджет цпу работают на дефолтах; секреты тулов оживают, когда владелец положит файл(ы) в `/opt/abop-runner-secrets/`. ⚠️ Правила DOCKER-USER НЕ переживают ребут server-1 (docker восстанавливает свои цепочки, наши — нет): после ребута прогнать `bash ops/deploy-egress.sh` (или весь деплой раннера).
- **Проверка живьём.** `curl -s 127.0.0.1:8790/health`; затем код с pandas напрямую раннеру (`X-Runner-Key` из `.env`) и из контейнера API — тот же контракт: `docker exec abop-webapi python -c "import asyncio; from server import sandbox; print(asyncio.run(sandbox.исполнить('import pandas as pd; print(pd.__version__)')))"`. Сессии из контейнера API: `from server import sessions; s = sessions.открыть(отдел='audit', владелец='проверка'); sessions.исполнить(s['сессия'], код='open(\"out/x.txt\",\"w\").write(\"ок\")', отдел_читателя='audit'); print(sessions.закрыть(s['сессия'], отдел_читателя='audit'))` — в ответе артефакт `x.txt`, тома `abop-sbx-*` не осталось; `GET /session/list` у раннера — реестр томов.
- **Лимиты контейнера API (FR-8).** `ABOP_WEBAPI_MEM=2g ABOP_WEBAPI_CPUS=2 bash ops/deploy-webapi.sh` — из env хоста в момент деплоя.
- **Траблшутинг.** `SandboxDisabled` — песочница явно выключена `ABOP_SANDBOX=0`; `SandboxUnavailable` — раннер не поднят или ключ расходится (`docker logs abop-sbx-runner`); `ModuleNotFoundError: pandas` — образ `abop-sandbox` не пересобран после смены зависимостей; `SandboxTimeout` — поднять `ABOP_SANDBOX_TIMEOUT` (кап 300 с); `SandboxQuota` — слоты/лимит сессий заняты, повторить шаг или поднять env-квоту; `SessionClosed`/`SessionNotFound` — сессия закрыта (жнец) или чужого отдела; забытые тома после инцидента — `docker volume ls | grep abop-sbx-` (жнец раннера уберёт сам в течение часа, жатва будет в `/tmp/abop-sbx-harvest/`). Срез 4: `SecretMissing` — нет файла секрета в `/opt/abop-runner-secrets/` (кладёт владелец) или плохое имя в записи; `NetworkPolicy` — `сеть:true` без `домены` (fail-closed) или egress у локального пути без раннера; сетевой тул ходит мимо прокси — после ребута server-1 прогнать `ops/deploy-egress.sh` (DOCKER-USER), тул обязан уважать HTTP(S)_PROXY; «squid не поднялся/не открылся» — `docker logs` контейнера squid, образ `abop-squid` собирает deploy-egress.sh; «бюджет цпу-сек прогона исчерпан» — поднять `ABOP_SANDBOX_CPU_BUDGET` или завершить прогон (текущий вызов не прерывается, отказ получают СЛЕДУЮЩИЕ запуски).

## 6д. Секреты: внешний менеджер (P0-4)

- **Два бэкенда.** `ABOP_SECRETS_BACKEND=db` (по умолчанию) — ключи провайдеров лежат в PG, наружу идёт только маска. `=vault` — значение живёт в HashiCorp Vault KV v2, а в PG/конфиге хранится ссылка `vault:providers/<id>`; ключ коннектора — не в `systems.env`, а в Vault по пути `abop/connectors` (плоский словарь «имя env → значение»).
- **Включение Vault.** `VAULT_ADDR=http://127.0.0.1:8200`, `VAULT_TOKEN=<токен с read/write на mount>`, при необходимости `ABOP_VAULT_MOUNT` (по умолчанию `secret`) и `ABOP_VAULT_PREFIX` (`abop`). Записать секреты заранее: `vault kv put secret/abop/providers/<id> value=<ключ>` и `vault kv put secret/abop/connectors REDMINE_API_KEY=… MINIO_SECRET=…`. Проверка: `GET /api/admin/secrets` → `{"бэкенд":"vault","готов":true}`; `GET /api/admin/providers` показывает `секрет_в:"vault"` и ключ `***` (ни начала, ни конца).
- **Развёрнуто (05.12, server-1): OpenBao v2.7.3** — форк Vault с тем же API. Контейнер `openbao`, порт **только `127.0.0.1:8200`** (TLS выключен — наружу не смотрит), хранилище **integrated raft** (в 2.7 бэкенда `file` нет), KV v2 на mount `secret`, политика `abop` на `secret/data/abop/*`. Unseal-ключи и root token — `/root/openbao-init.json` (600, в чат/логи не печатать); токен приложения — `VAULT_TOKEN` в `/opt/abop/.env` (резерв `.bak-openbao`). Установка/распечатка: `bash ops/deploy-openbao.sh` (идемпотентен; запечатанный сервер распечатает сам). Gradbi: KV включается `-version=2 kv` (псевдоним `kv-v2` в 2.7 убран), `disable_mlock` не поддерживается.
- **Перенос ключей провайдеров (05.12).** `docker exec -i abop-webapi python - < ops/migrate-provider-secrets.py` — значения из `llm_providers` пишутся в `secret/data/abop/providers/<id>`, в PG остаётся ссылка `vault:providers/<id>`; повторный запуск безопасен. Перенесён DeepSeek (`секрет_в:"vault"`), финальная проверка — `GET https://api.deepseek.com/models` с ключом из OpenBao → 200.
- **Fail-closed.** Менеджер недоступен — сохранение провайдера отвечает 503, вызов модели и старт коннектора — явная ошибка; тихого отката на копию в PG/env нет. Перенос существующих ключей в Vault: записать значения вручную и пересохранить провайдера с ключом — в PG останется ссылка. Смена бэкенда на `db` вернёт прежний путь без потери реестра.
- **Границы.** Секреты тулов (`/opt/abop-runner-secrets/`) остаются файлами раннера: их читает раннер, а не API, и Vault туда не проксируется. Коннектор при `ABOP_SECRETS_BACKEND=vault` грузит значения при старте; явно заданный env сильнее менеджера (поэтому `ops/recreate-connector-vault.sh` вычёркивает секреты из env). Путь коннектора по умолчанию — `connectors`; скрипт ставит `ABOP_CONNECTOR_VAULT_PATH=abop/connectors`.
- **Коннектор на server-2 (06.12).** OpenBao смотрит только в localhost server-1, поэтому секреты коннектора идут через **обратный SSH-туннель server-1 → server-2**: `ops/deploy-openbao-tunnel.sh` (запуск на server-1) ставит systemd-юнит `openbao-tunnel` и ключ `/root/.ssh/abop-tunnel`; публичную часть один раз кладём в `~/.ssh/authorized_keys` пользователя `slava` на server-2 — скрипт печатает её при неудаче. После этого на server-2 `127.0.0.1:8200` — это OpenBao (проверка: `curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8200/v1/sys/health` → 200). KV: `secret/abop/connectors` — плоский словарь «имя env → значение». В проде 06.12 перенесено 6 ключей: `ABOP_KAFKA_SASL_PASSWORD, BOOKSTACK_TOKEN, MINIO_KEY, MINIO_SECRET, OPENPROJECT_TOKEN, REDMINE_API_KEY` (Gitea/Dolibarr/NocoDB в env коннектора не были заданы); проверено: в env контейнера осталось 0 этих имён, в логе `секреты коннектора загружены из Vault … (6)`, Kafka авторизуется SCRAM паролем из Vault. Токен коннектора — policy `connector` (только read этого пути), не root и не токен приложения. Пересоздание коннектора: `VAULT_TOKEN_CONNECTOR=<токен> bash ops/recreate-connector-vault.sh`; в логе должно быть `секреты коннектора загружены из Vault: … (N)`. Траблшутинг: `openbao-tunnel` failed — ключ не добавлен на server-2; `Vault недоступен` в логе коннектора — туннель лёг или токен отозван; `в Vault нет секретов по пути` — KV-путь не совпадает с `ABOP_CONNECTOR_VAULT_PATH`.
- **Секреты источников отдела (19.12).** `secret/abop/sources/relay` — сервисный ключ реле источников `abop-relay` (Vercel, `https://abop-relay.vercel.app`), та же форма `{"value": …}`, в коде `secrets.прочитать("sources/relay")`. Записан со слова владельца скриптом `Desktop/abop-relay/ops/openbao_sources.sh` (запуск на server-1, значения файлами, печатает HTTP-код и длину); проверка из контейнера — длина значения 43. Runbook реле и порядок для новых имён — `Desktop/abop-relay/DEPLOY.md`.

## 6е. Повторы и фенсинг попыток (P0-1)

- **Что включено.** `ABOP_DISPATCH_FENCING` по умолчанию **1**: каждая попытка задания — запись `run_dispatches` (active → settled / stop_unknown / abandoned). Завершение засчитывается только живому владельцу попытки; опоздавший воркер после requeue уходит в журнал разногласий, а не закрывает чужую работу. Задание, взятое до включения фенсинга (dispatch нет), закрывается только своим воркером по проверке владельца.
- **Автоматический повтор.** Heartbeat старше `ABOP_RUN_STALE_SEC` (90) → попытка помечается `stop_unknown`, задание возвращается в очередь (`attempts < 2`), вторая неудача — `failed` с кодом. Повторяемость кода — `server/failure_codes.py`; неповторяемый код (ключ отозван, бюджет, unknown) в очередь не возвращается.
- **Смотреть.** `SELECT dispatch_id,status,worker_id,attempt_no,started_at,finished_at,note FROM run_dispatches WHERE job_id=… ORDER BY started_at;`; конфликты — `docker logs abop-webapi | grep dispatch.conflict` и метрика `abop_dispatch_conflicts_total`. Объяснение конкретного прогона — `GET /api/runs/jobs/{id}/explain` (правило, попытка, заявки, следующий шаг).
- **Ручной повтор.** Отменённое/упавшее задание не «оживает» правкой строки: поставьте новый прогон тем же агентом (кнопка/`POST /api/runs`) — кэш при необходимости обойдите `no_cache:true`. Зависшее задание после рестарта возвращает `requeue_stale` при старте API и раз в минуту; если оно осталось `running` с чужим `locked_by`, смотрите `run_dispatches` прежде чем что-то менять.
- **Выключить (только для отладки).** `ABOP_DISPATCH_FENCING=0` + пересоздание контейнера возвращает прежний путь без попыток; на проде это снимает защиту FR-5 и допустимо лишь на время разбора инцидента.

## 6з. SCIM: включение провижининга из IdP (P1-4; ранбук 07.12, включение — по слову владельца)

`server/routes/scim.py` — SCIM-сервер 2.0 уже в образе: IdP толкает `Users`/`Groups` (RFC 7643/7644),
ABOP переносит их в realm `abop` через Admin REST. Мост готов: `KC_ADMIN_USER/KC_ADMIN_PASS/
KEYCLOAK_ADMIN_BASE` на проде заданы. Не хватает одного — `SCIM_TOKEN` (Bearer для IdP; можно
несколько через запятую для ротации). Без него ручки честно отвечают 503.

Включение (секреты не покидают сервер):

```bash
ssh -F <cfg> abop
T=$(openssl rand -hex 24) && echo "SCIM_TOKEN=$T" >> /opt/abop/.env   # токен живёт только в .env
/opt/abop/ops/deploy-webapi.sh
# проверка: без токена 401, с токеном список живой
curl -s http://127.0.0.1:8091/scim/v2/Users -H 'Accept: application/scim+json' | head -c 200
T=$(grep ^SCIM_TOKEN /opt/abop/.env | cut -d= -f2)
curl -s http://127.0.0.1:8091/scim/v2/Users -H "Authorization: Bearer $T" -H 'Accept: application/scim+json' | head -c 300
# живой push: создать пользователя IdP-запросом (группа = роль, department = ABAC-область)
curl -s -X POST http://127.0.0.1:8091/scim/v2/Users -H "Authorization: Bearer $T"   -H 'Content-Type: application/scim+json' -d '{"schemas":["urn:ietf:params:scim:schemas:core:2.0:User","userName":"scim.probe","name":{"familyName":"Проверка","givenName":"SCIM"},"emails":[{"value":"scim.probe@abop.local"}],"password":"Probe-12345678","urn:ietf:params:scim:schemas:extension:enterprise:2.0:User":{"department":"management"}}' | head -c 300
# появился в Keycloak -> виден в админ-панели ABOP; убрать за собой:
#   DELETE /scim/v2/Users/{id} тем же Bearer
```

**ВКЛЮЧЕНО 09.12:** токен в `.env` (прод), рестарт — без токена 401, с токеном
`ListResponse` (7 юзеров); живой push-тест: создание `scim.probe` → `204` при удалении,
счёт вернулся к 7. Подключение реального IdP — когда будет (группа = роль,
department = ABAC-область).

## 6и. Настоящий LLM-движок ACP (`scripts/acp_llm_engine.py`, 07.12; накат — по слову)

Сменяет демо-движок: тот же протокол ACP v1, но «мысль» — живой вызов LLM
(OpenAI-совместимый `/chat/completions`). Приоритет `ABOP_ACP_LLM_*`, фолбэк `LOCAL_LLM_*`
(свой Qwen-бокс → стоимость 0); тарифы `ABOP_ACP_LLM_PRICE_IN/OUT` $/1M токенов.
Инструментов нет — прогон всегда `end_turn`; токены/цена — из `usage` модели в `usage_update`.
Локальные тесты: `tests/test_acp_llm_engine_local.py` (фейк-модель: полный цикл, цена по тарифам)
и фолбэк-тест (локальный бокс → 0.0 USD).

```bash
# с машины: залить движок в /opt/abop/scripts
tar -czf - scripts/acp_llm_engine.py | ssh -F <cfg> abop 'cd /opt/abop && tar -xzf -'
# на сервере: переключить команду движка (демо остаётся в репо рядом)
sed -i 's|^ABOP_ACP_COMMAND=.*|ABOP_ACP_COMMAND=python /app/scripts/acp_llm_engine.py|' /opt/abop/.env
/opt/abop/ops/deploy-webapi.sh
# живой цикл — как у демо-движка (см. журнал 06.12): временный юзер → агент v5 engine=acp →
# POST /api/runs → в результате текст НАСТОЯЩЕЙ модели и стоимость из usage; после — откат v5, удалить прогон и юзера
```

**ЗАКРЫТО 07.12 (12:0x–12:4x UTC):** движок на проде, `ABOP_ACP_COMMAND` переключён, деплой
`health-ok` (×2 — вторая сборка с таймаутом `ABOP_ACP_LLM_TIMEOUT=120` и честными
`HTTPError`/`URLError`). Vast-бокс `62214457` поднят после пополнения (кредит $13.65,
`http://82.79.85.125:42242/v1`, модель `qwen3-30b-a3b`, адрес совпал с `.env` — правки не
потребовались). Живые проверки: e2e в контейнере — модель ответила за 1.5 с (96→181 ткн,
usage 277, cost 0.0 USD, `end_turn`); **полный API-цикл** — `engine=acp`, `stopReason=end_turn`,
живой разбор данных модели в `acp.вывод` бегуна `livecheck-llm`. Чистка выполнена: агент
откачен (v9 `internal`), тестовый прогон удалён, пользователь `livecheck-llm` удалён из
Keycloak. Грабля: `kcadm delete users -q` не поддерживается (405) — искать id и удалять
`delete users/<id> -r abop`; `UID` в bash readonly — использовать другое имя.

UI (этап 4б, сделан 08.12, сверен 15.12 на проде): веб — пилюля-переключатель движка в
паспорте агента (`apEngineToggle` → `setAgentEngine` → `POST /api/agents/{id}/engine`,
manager+, `_canMutate`-гвард), мета «· движок ACP» в карточке портфеля и карточка «Внешний
движок ACP» в Настройках→Модели (`GET /api/admin/acp`, только чтение — env правит ops);
десктоп — строка «движок: ACP · внешний процесс» в паспорте
(`desktop/ui/modules/agents/panel.js`), только чтение (работа не настраивает рантайм).
Сервер отдаёт `engine` в паспорте и списке, сайдкар `/passport/{id}` прокидывает как есть.

## 6к. Лимит параллельности на инсталляцию (P2-8, 07.12)

**Что:** сколько прогонов исполняется ОДНОВРЕМЕННО на всей инсталляции. Отличается от
`/api/admin/run-limits` (лимиты ОДНОГО прогона: токены, шаги, повторы) и от лимитов
пользователя (`ABOP_USER_CONCURRENT`) и отдела (`ABOP_FAMILY_CONCURRENT`).

**Источники по старшинству:** настройка админки `runConcurrency` (app_config) → env
`ABOP_RUN_CONCURRENCY` → 0 («без дополнительного лимита»; верхняя граница — пул воркеров
`ABOP_RUN_WORKERS`). Действует **без рестарта** (кэш 15 с; сохранение сбрасывает его).

**Поведение сверх лимита:** задания остаются `queued` и ждут слота — **не падают**; воркеры
простаивают до освобождения. Освободился слот (finish/fail/cancel) — следующее задание по
классу приоритета берётся сразу.

**Ручки:** `GET /api/admin/parallelism` — лимит, занято, источник, воркеры, пределы;
`POST /api/admin/parallelism {"параллельно": N}` (manager+, подрезается 0..64, запись в
аудит и `app_config`). Проверка:

```bash
curl -sk -H "Authorization: Bearer <manager-токен>" https://abop.local/api/admin/parallelism
curl -sk -X POST -H "Authorization: Bearer <manager-токен>" -H 'Content-Type: application/json' \
  -d '{"параллельно": 2}' https://abop.local/api/admin/parallelism
```

**UI (07.12):** строки «Одновременных прогонов» живут в «Настройки → Прогон» и «Админ-панель →
Лимиты» (webapp/src/template.html + AdminScreens.dc.html).
Тесты: `tests/test_run_queue_parallelism.py` (ждут, а не падают; настройка > env; кэш).

## 6м. Идемпотентность мутаций по `X-Request-ID` (P2-3, 07.12)

Клиент, повторяющий POST после таймаута, присылает `X-Request-ID` (уникальный на попытку):
первый запрос исполняется, ответ запоминается (`idempotency_keys`, TTL 24 ч); повтор с тем же
ID получает **тот же ответ** с `X-Idempotent-Replay: 1`, обработчик второй раз не вызывается.
Пока первый ещё исполняется — **409** с `X-Idempotent: pending` (честнее двойного действия).

Границы: только `POST/PUT/PATCH/DELETE` на `/api/*`, `/scim/*`; только JSON до 256 КБ
(SSE/стримы и бинарники мимо); ключ включает хэш Authorization — чужой токен с тем же ID
чужой ответ не получит. Без заголовка поведение не меняется. Метрика
`abop_idempotent_replays_total`; журнал `idempotent.replay`.

```bash
# пример: два одинаковых заказа — второй вернёт первый ответ, сущность одна
curl -sk -X POST -H "Authorization: Bearer <токен>" -H "Content-Type: application/json" \
  -H "X-Request-ID: order-2026-12-07-0001" -d '{...}' https://abop.local/api/...
```

Клиентам: генерировать ID на попытку действия (не на HTTP-запрос ретрая), хранить до успеха.
Тесты: `tests/test_idempotency.py`.

**Проверено вживую 07.12:** двойной SCIM-POST с одним `X-Request-ID` → первый `201`, второй
`201` с `X-Idempotent-Replay: 1`, тела идентичны, дубль в Keycloak не создан (DELETE 204).
Грабля проверки: SCIM отвечает `application/scim+json` — фильтр кэша принимает и его
(`_json_тип`), иначе повтор исполняется по-настоящему.

## 6л. Расписания: таймзона и история (P2-9, 07.12)

**Таймзона.** Cron-время — человеческое: «06:00» и «0 6 * * 1-5» срабатывают в **06:00 по
таймзоне расписания**, а не по UTC (раньше матчилось в UTC — расписание «06:00» фаерило в
09:00 МСК). Источники: `trig.tz` у триггера → настройка админки `schedulerTz` → env
`ABOP_SCHEDULER_TZ` → **UTC** (прежнее поведение сохраняется, пока зона не задана).
Интервальные `*/N` от зоны не зависят. Смена — без рестарта (кэш планировщика 30 с).

```bash
curl -sk -H "Authorization: Bearer <manager>" https://abop.local/api/admin/scheduler-tz
curl -sk -X POST -H "Authorization: Bearer <manager>" -H 'Content-Type: application/json' \
  -d '{"таймзона":"Europe/Moscow"}' https://abop.local/api/admin/scheduler-tz   # мусор → 422
```

⚠️ **Смена зоны сдвигает действующие расписания**: после переключения UTC→Europe/Moscow
расписание «06:00» начнёт фаерить в 03:00 UTC (06:00 МСК). Перед сменой — предупредить
владельца триггеров; журнал фаеров (ниже) покажет, во сколько срабатывало раньше.

**История.** Журнал `trigger_fires` (агент, триггер, kind, run_id/задание, статус
fired|pending_hitl|skipped|error, note, время) — ручка `GET /api/triggers/history
?agent_id&trigger_id&limit` (ABAC по отделу; `run_id` может быть job_id — прогон появляется
после исполнения, как у `/api/triggers/mine`). В панели расписаний (десктоп «Расписания»)
показывается tz рядом с cron и последний фаер со статусом словами (запущен/ждёт
подтверждения/пропущен/ошибка; desktop/ui/modules/chat/panel.js); история — ручкой,
витрина истории — по плану дизайна. Per-trigger `trig.tz` в редакторе расписаний канвы —
не сделано (отдельная работа).
Тесты: `tests/test_triggers_tz.py`.

## 6ж. Возобновление прогона (P1-2, FR-11 / ADR-096)

- **Что включено (default-on, флага нет).** Готовые части навыков лежат в `run_parts` по ключу задания (у шага цепочки — `job_id#шаг`); повторная попытка считает только недостающее. Перед взятием частей `run_exec` проверяет eligibility: нет активной HITL-заявки, нет живых братьев группы, нет чужих активных `run_dispatches` (свой текущий Dispatch исключается). Отказ — холодный старт с причиной словами в `run_metrics.resume.деградация`.
- **Точка паузы.** Пишется в `run_resume` при requeue из `run_queue.fail` (таймаут попытки, сбой воркера) и в `requeue_stale` (протухший heartbeat).
- **Триггеры.** Прогон по триггеру — задание очереди (`kind=run`, приоритет 7 «отдел»), а не прямой вызов исполнителя: переживает рестарт webapi. В `trigger_fires.run_id` лежит `job_id`; страница «Мои расписания» резолвит его в прогон после исполнения.
- **Смотреть.** `SELECT job_id,parts,used,saved_at,note FROM run_resume WHERE job_id=…;` и `SELECT skill,rev,created_at FROM run_parts WHERE job_id=…;`; в карточке прогона — блок `run_metrics.resume` (продолжен / частей_спасено / деградация).

---

## 7. Производительность прогона (замеры 2026-09-18 … 2026-09-26)

Оптимизация прогона audit1c (10 находок, снимок 1С):
| | до | дайджест данных | повтор |
|---|---|---|---|
| время | 357 с | **110 с** | 299 с (разброс латентности) |
| входные токены | 779 655 | **93 836** | 93 836 |
| стоимость | 15.35 ₽ | **2.80 ₽** | 2.76 ₽ |
| находки/нормы | 10 / 5 | **10 / 5** (без изменений) | 10 / 6 |

**Выводы:** реальный и СТАБИЛЬНЫЙ выигрыш — **дайджест данных** в LLM-промпт (счётчики по типам = полный scope + сэмпл, вместо полного дампа): −8× входных токенов, −5× стоимость, качество 1:1 (детекцию считает детерминированный код, не LLM). Разброс времени 110↔299с — вариативность латентности RouteAI. Параллелизм на **одной** карте RouteAI упирается в троттлинг; выше 2-3 имеет смысл только со своим vLLM.

**Выделенный инстанс LLM (с 2026-09-18):** self-host **Qwen3-30B-A3B FP8** на Vast, local первым в каскаде, RouteAI fallback. На выделенной карте параллелизм заиграл: **conc=8 → 77с**, срез нарратива **max_tokens=1600 → ~50с**. Structured output (`response_format=json_schema`) + grounded объяснение (детекцию считает код ДО прогона, навык объясняет реальные находки): **357с → ~40с (≈9×)**, стоимость LLM ≈0, находки 10 (A1 B6 C1 D2) 1:1.

**Формат вывода навыка** — per-skill флаг `output` (structured|freeform), тумблер в редакторе навыка; хранится в PG (`skill_overrides.patch.output`). С 27.09 у 51 навыка есть свой **шаблон** (подробная схема + `max_tokens`), см. [`SKILL_TEMPLATES.md`](SKILL_TEMPLATES.md). Глобальный kill-switch `ABOP_RUN_STRUCTURED=0`.

**Нагрузка очереди (2026-09-26, `bench/LOAD_RESULTS.md`):** 20 пользователей Keycloak × 3 прогона, `ABOP_USER_CONCURRENT=1`: 2 воркера → 6,6 прогона/мин (ожидание p50 386 с), **4 воркера → 16,9 прогона/мин** (p50 99 с, исполнение p95 18 с), 0 сбоев, приём задания p95 516 мс, RSS < 100 МБ при лимите 1,5 ГБ, 0,34 ₽/прогон. Узкое место — воркеры × задержка LLM, не память/CPU. По ходу починены: падение сервера от `SystemExit` CLI-инструмента, вечно «running» задания после рестарта, файловые чтения в event loop.

**HTTP (2026-09-20, 1 uvicorn-воркер):** `/api/health` ~450 RPS; `/api/skills` 33→100-127 RPS после кэша парсинга `.md`; `/api/runs` ~50 RPS — потолок одного uvicorn-воркера (GIL, PG-пул 8); дальше — `--workers`/вторая реплика (§7а).

## 7а. Горизонтальное масштабирование (2+ реплики API)

Механика готова, реплики безопасно работают параллельно:
- **Очередь на N репликах**: `run_jobs` с `FOR UPDATE SKIP LOCKED` — воркеры любой реплики берут задания; дедуп по `idempotency_key`; `run_jobs.priority` есть в схеме (классы приоритетов — не реализованы).
- **Инвалидация кэшей между репликами** (`server/cachebus.py`): Postgres `LISTEN/NOTIFY` канал `abop_cache` (топики `skills`, `dataplane`, `llm`). Проверка: `docker logs abop-webapi | grep cachebus`.
- **Leader-election планировщика** (`triggers.scheduler_loop`): `pg_try_advisory_lock(0x41424F50)` — фаерит только лидер; лог `scheduler.leader_acquired`.
- **Admission control к LLM**: глобальный семафор `ABOP_LLM_MAX_INFLIGHT` (12); метрики `abop_llm_inflight`/`_max`.
- **Per-user rate-limit** и **идемпотентность прогонов** (двойной клик → 1 реальный + 1 cached). NB: rate-limit и idempotency-lock — per-replica (в памяти).
- **Что уже общее (PG):** agents/contracts/runs/run_jobs/skills/шаблоны/рецепты/admin/RBAC/память/HITL и **канонические записи Data Plane** (`dp_records`, с 08.10 — `server/dataplane_records.py`). Том `abop_ape` остаётся нужен для памяти прогонов и архива доски, но Data Plane им больше не ограничен: реплика на другом хосте видит те же сущности.
- **Вторая реплика — НЕ поднята**: на server-1 свободно ~370 МБ; реплике на server-2 нужен доступ к Postgres server-1 (туннель/TLS или перенос PG) + свой порт и LB/Caddy upstream.

## 7в. Роль процесса: развести ответы и счёт (`ABOP_ROLE`)

**Зачем.** Прод держит один процесс `uvicorn server.web_api:app` без `--workers`, и в нём же
крутятся воркеры прогонов. Тяжёлые шаги движок уносит в поток, но GIL остаётся: пока идёт прогон,
API отвечает медленно. Замер 13.11.2026 с машины владельца — первый `/api/health` **18 секунд**,
следующие три по 0,23 с. Для десктопа это «Нет связи с ABOP»: подбор предмета работы отваливается
по таймауту, и человек видит поломку агента вместо занятого сервера.

**Что умеет код (с 13.11.2026).**

| `ABOP_ROLE` | HTTP | воркеры прогонов | одиночные циклы (метрики очереди, уборка черновиков, сроки решений) |
|---|---|---|---|
| `all` (умолчание) | да | `ABOP_RUN_WORKERS` | да |
| `api` | да | **нет** | да |
| `worker` | да (не используется) | `ABOP_RUN_WORKERS` | **нет** |

`ABOP_RUN_WORKERS=0` тоже отключает исполнение (раньше `max(1, …)` этого не позволял).
Планировщик триггеров под роль НЕ загнан: у него своя защита от раздвоения — leader-election
через advisory lock, и в роли `worker` расписания просто перестали бы срабатывать.

**Как развести на проде.** Очередь к этому готова: задания захватываются `FOR UPDATE SKIP LOCKED`,
то есть второй процесс безопасно берёт свои. Порядок:

1. поднять worker-реплику каноническим скриптом (P2-4, 09.12) — она начнёт брать задания:
   ```bash
   # на server-1, лимиты cgroup — env ХОСТА (не заданы → без лимитов)
   ABOP_WORKER_MEM=1g ABOP_WORKER_CPUS=1.5 bash ops/deploy-worker.sh
   ```
   Скрипт: тот же образ `abop-webapi`, `ABOP_ROLE=worker` + `ABOP_RUN_WORKERS=4` (по умолчанию),
   том `abop_ape`, `--network host`, HTTP — **свой порт 127.0.0.1:8092** (`ABOP_WORKER_PORT`),
   наружу не торчит (8091 занят API; CMD образа зашит в 8091 — скрипт перекрывает команду).
   Контейнер = cgroup-скоуп: `--memory/--cpus` держат залп прогонов, не давя соседей бокса.
2. в `.env` API-контейнера — `ABOP_ROLE=api` (воркеры уходят), рестарт `abop-webapi`
   (исполнение не прерывается: worker уже берёт задания);
3. проверить журналы: у обоих `run_queue.started` с полем `role`, у API `workers=0`;
4. мерить тем же способом, что и прежде: `docker logs abop-webapi | grep http.request` и сложить
   по `route`/`ms` (начало запроса = `ts - ms/1000`).

Откат: `docker rm -f abop-worker` и убрать `ABOP_ROLE=api` из `.env` — API снова берёт задания сам.
Сторож обещаний скрипта (порт/том/роль/лимиты) — `tests/test_deploy_package.py::test_worker_скрипт_держит_обещания`.

**Чего это не чинит.** Дорогие ручки остаются дорогими: `/api/skills` 707 КБ и `/api/findings`
260 КБ считаются заново на каждый запрос (1,1–1,6 с). Разведение ролей убирает конкуренцию с
прогонами, а не стоимость самих ручек — кэш и пагинация остаются отдельной работой.

## 7г. Свой эмбеддер вместо облачного (`EMBED_BACKEND`)

**Зачем.** `clients.embed` зовётся при каждом подборе исполнителя — то есть внешний сервис стоит в
горячем пути чата: его задержка становится нашей, а его недоступность — нашей. До 13.11.2026
функция была прибита к RouteAI жёстко (`ROUTEAI_EMBED_MODEL=google/gemini-embedding-2`), хотя у
реранкера выбор бэкенда есть с самого начала.

**Чего рядом нет.** sLAVA эмбеддинги наружу не отдаёт: у неё только RAG-ручки (`/api/v1/query`,
`/ingest`, `/collections`). Внутри она считает `intfloat/multilingual-e5-large`, но эндпоинта нет —
переиспользовать её как эмбеддер-сервис нельзя, нужен свой.

**Поднять сервис** (любой OpenAI-совместимый; TEI легче прочих, порт — только на loopback, наружу
открывать нечего):

```bash
docker run -d --name abop-embed --restart unless-stopped \
  -p 127.0.0.1:8085:80 -v /opt/abop-embed/data:/data --memory=2g \
  ghcr.io/huggingface/text-embeddings-inference:cpu-1.8 \
  --model-id intfloat/multilingual-e5-base --auto-truncate
```

Проверка: `curl -s http://127.0.0.1:8085/v1/embeddings -H 'Content-Type: application/json' -d '{"model":"intfloat/multilingual-e5-base","input":["проверка"]}' | head -c 120`.

**Переключить ABOP:** `EMBED_BACKEND=local` в `.env` + рестарт `abop-webapi`. Откат — вернуть
`routeai`, он остаётся рабочим.

**Прежде чем переключать — измерить, а не поверить.** Набор для этого есть:
`tests/fixtures/planner_sim.json` (63 навыка × 2 формулировки = 126 запросов). Смена эмбеддера
меняет качество подбора, и это видно числом, а не ощущением.

### Замер 13.11.2026: почему остались на облаке

Мерили одно и то же: как часто нужный навык оказывается ПЕРВЫМ в порядке близости и как часто он
попадает в тройку. Текст навыка собирался так же, как в проде (`_skill_semantics`), локальные
модели крутились в TEI на CPU.

| эмбеддер | dim | первым | в тройке | на запрос | прогрев 68 навыков |
|---|---|---|---|---|---|
| **облако `gemini-embedding-2`** | 3072 | **83 %** | **96 %** | 101 мс | 3 с |
| `BAAI/bge-m3` | 1024 | 72 % | 87 % | 57 мс | 59 с |
| `BAAI/bge-m3` + префиксы | 1024 | 75 % | 83 % | 67 мс | 76 с |
| `multilingual-e5-large` + префиксы | 1024 | 68 % | 83 % | 62 мс | 38 с |
| `multilingual-e5-base` + префиксы | 768 | 61 % | 72 % | 62 мс | 24 с |

Выводы, которые не надо проверять заново:

* **Скорость аргументом не является.** Разница в горячем пути — 44 мс на подбор, а сам подбор
  идёт ~8 с (подбор агентов ≈3 с, план ≈4,8 с). Локальный при этом проигрывает на прогреве:
  минута против трёх секунд после каждого рестарта.
* **Цена независимости — 11 пунктов точности** (83 % → 72 %): каждый девятый подбор назвал бы не
  того исполнителя. Поэтому `EMBED_BACKEND` остался `routeai`.
* **Префиксы `query:`/`passage:`** обязательны для e5 (без них −1…−2 пункта) и необязательны для
  bge-m3: с ними лучше первое место, но хуже тройка.
* **sLAVA эмбеддером служить не может** — наружу отдаёт только RAG-ручки.
* Если возвращаться к своему эмбеддеру, разумный кандидат — `bge-m3` **как резерв, а не замена**:
  облако основное, свой подхватывает, когда RouteAI молчит. При этом обязательно подмешать имя
  бэкенда в ключ кэша эмбеддингов (`_SKILL_EMB_CACHE`, `_AGENT_EMB_CACHE`): векторы 3072 и 1024
  несопоставимы, и смешанный кэш даст нули вместо похожести.
* Для резерва `bge-m3` нужен server-2 (на server-1 он не помещается: ~3 ГБ при 4 ГБ свободных и
  живом свопе), а значит и открытый для server-1 порт — как у Redpanda. Это отдельное решение.

**Что чинить после смены.** Векторы разных моделей несопоставимы. Кэши в памяти (`_SKILL_EMB_CACHE`,
`_AGENT_EMB_CACHE`) пересчитаются сами при рестарте, а сохранённые в базе — нет:

| где | что делать |
|---|---|
| `reglament.embedding` (JSONB) | пересчитать: векторы от прежней модели сравнивать с новыми нельзя |

С 13.11 `vectors.cosine` на паре разной длины возвращает **0.0** («сравнивать нечем»), а не
правдоподобное число: раньше `zip` молча обрезал длинный вектор до короткого, и подмена модели
дала бы похожесть, посчитанную по обрубку, — без ошибки и без следа в журнале.

## 7б. Резервное копирование и восстановление

Том обязателен и бэкапа у него до 08.10 не было — это была единственная точка потери данных,
не прикрытая ничем. Теперь копируем оба слоя: базу и том.

**Что где лежит.**

| слой | где | что потеряем без копии |
|---|---|---|
| Postgres | БД `abop` | агенты, прогоны, очередь, карта процессов, рецепты, шаблоны, RBAC, аудит, **канонические записи Data Plane** |
| том `abop_ape` | `/var/lib/docker/volumes/abop_ape` | долгая память, архив доски прогонов, конфиг `~/.ape` |

**Снять копию** (обе команды — на server-1, без остановки сервиса):

```bash
# 1) база
docker exec abop-pg pg_dump -U abop -Fc abop > /opt/backup/abop-$(date +%F).dump
# 2) том (tar изнутри временного контейнера — не зависит от прав на хосте)
docker run --rm -v abop_ape:/v -v /opt/backup:/out alpine \
  tar czf /out/abop_ape-$(date +%F).tgz -C /v .
```

Хранить вне server-1: том и база лежат на той же машине, что и сервис, — копия рядом спасает от
ошибки оператора, но не от потери машины.

**Восстановить:**

```bash
docker run --rm -v abop_ape:/v -v /opt/backup:/in alpine \
  sh -c "rm -rf /v/* && tar xzf /in/abop_ape-ГГГГ-ММ-ДД.tgz -C /v"
docker exec -i abop-pg pg_restore -U abop -d abop --clean --if-exists < /opt/backup/abop-ГГГГ-ММ-ДД.dump
bash ops/deploy-webapi.sh
```

**Проверка, что копия живая** (делать после каждой: нечитаемый бэкап хуже отсутствующего):

```bash
pg_restore -l /opt/backup/abop-ГГГГ-ММ-ДД.dump | head
tar tzf /opt/backup/abop_ape-ГГГГ-ММ-ДД.tgz | head
```

**Частота.** База — ежедневно, хранить 14 копий. Том — еженедельно: он меняется медленнее.
Перед каждой раскаткой — внеочередная копия базы: перенакат образа данные не трогает, но
миграции схемы необратимы.

## 7в. MCP-сервер (чужие агенты внутри конверта ABOP)

Включается переменной, **по умолчанию выключен**: это новая сетевая поверхность поверх всех
данных, и включать её надо осознанно.

```bash
# в /opt/abop/.env
ABOP_MCP=1
```

После перезапуска контейнера MCP доступен по `POST /mcp/` (streamable-http, JSON-RPC). Проверка:

```bash
curl -s -X POST http://127.0.0.1:8091/mcp/   -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream'   -H "Authorization: Bearer $TOKEN"   -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"curl","version":"1"}}}'
```

В логе при старте: `mcp.mounted` и `mcp.lifespan_started`; каждый вызов инструмента пишет
`mcp.tool` с именем инструмента и отделом вызвавшего.

**Что отдаётся.** Восемь инструментов, все на чтение: `data_query`, `data_get`, `data_schema`,
`audit1c_graph`, `audit1c_checks` (те же, что у внутренних агентов) плюс `process_map`,
`process_liveness`, `agents_list`. Действий наружу (письмо, задача, публикация) в наборе нет и
быть не должно без отдельного решения: в ABOP они идут через OUT-узел с подтверждением человека.

**Права.** Те же, что у HTTP-API: Bearer разбирается функцией `web_api.user` (multi-issuer JWKS),
ABAC по отделу отрабатывает внутри тех же функций. Без токена — 401, как везде.

**Периметр.** Наружу публиковать только через Caddy и только с allow-list источников. Продукт
ещё не обкатан нагрузкой реальной эксплуатации; выставлять MCP в открытый интернет рано.

## 7г. Outline — база знаний норм для CANON (§5.14, фаза 1)

Стек `/opt/outline/docker-compose.yml` (server-1): `outline` (порт **8098**), `outline-db`
(postgres:16-alpine, том `outline-pg`), `outline-redis`, `outline-kc-proxy` (nginx, порт
**8812** → `keycloak:8080`, сеть `luda-net`). Секреты в `/opt/outline/.env` (600, не печатаются).

Вход — OIDC через Keycloak realm `abop`: клиент `outline` (confidential, standard flow,
redirect `http://5.129.192.63:8098/*`). Браузерный флоу идёт через kc-proxy (KC слушает
только 127.0.0.1:8811; `KC_HOSTNAME_STRICT=false` строит ссылки по Host), серверные
запросы токена — внутри docker-сети (`http://keycloak:8080/...`). **realm `abop`
`sslRequired=none`** — единственное изменение прода: браузерная страница входа KC по http;
прод и так без TLS, issuer `KC_HOSTNAME` не тронут — вход ABOP невредим (401-проверка после
смены). Первый вошедший создаёт команду и становится админом. Приглашения — SMTP через
mailpit (`:1025`, читать `:8025`); файлы — local-драйвер, том `outline-data`.

Назначение: методологи ведут там регламенты/нормы; синк-воркер (фаза 2) тянет документы в
корпуса sLAVA, CANON (фаза 4) по ключу НСИ находит ревизии нормы → черновик с диффом в
правило. S3-драйвер при росте.

**Фаза 2 — синк-воркер (11.12).** `server/outline_client.py` (документы/экспорт/коллекции
Outline API, ключ `OUTLINE_API_KEY` в env прода) + `server/knowledge_store.py` (таблица
`knowledge_sync`: source, doc_id, collection, title, version, synced_at — чекпоинты по
версии документа) + `server/routes/knowledge.py`:

- `GET /api/knowledge/sources` — витрина: подключён ли Outline, сколько документов уже в
  корпусах, когда был последний синк;
- `POST /api/knowledge/sync {source:'outline', collection:'fam:<семья>'|'outline'}` — запуск
  фоном (`asyncio.create_task`): ручка отвечает `started`, не держа HTTP-запрос;
- `GET /api/knowledge/sync/status` — статус/итог последнего синка (в памяти процесса);
  полный след — аудит `knowledge.sync`.

Повторяемость: по документу чекпоинт `version` (updatedAt); неизменное пропускается,
изменившееся — `slava.ingest(..., replace=True, doc_id="outline-<id>")`, дублей чанков нет.
Права: свой отдел — manager, чужой корпус и общий `outline` — admin (срез шлюзов/тулов);
409 при идущем синке, 503 без ключа, 422 на мусорную цель.

**Тулы отдела `outline_search` / `outline_doc` (12.12, владелец: «проектируй и заводи»).**
RAG-корпус — это подборка чанков под запрос; агенту нередко нужен сам документ (или список).
Две записи реестра `тул` (`тип: "встроенный"`, `вид: "outline"`, `отдел: "общий"`):
`outline_search` — поиск по подстроке названия (вход `{"запрос": "инвентаризация", "предел": 8}`,
выход `[{документ, название, обновлён}]`), `outline_doc` — Markdown-текст целиком с потолком
6000 знаков и `полная_длина` (вход `{"документ": "<id>"}`). Исполнение — `outline_client`
(ключ из env, мимо модели). Забор агентом: `run_tool {тул: outline_search…}` (строка в
подсказке «тулы отдела» + фасад `search_tools`); наружу — MCP `dept_tools`/`dept_tool_run`.
Живое доказательство всей цепочки (клон агента с corpus-узлом `outline`): прогоны
`run-audit1c-holding-2026.v100-7c1d94` (LLM упал на инциденте пула, забор жив) и
`…-f57d66` (после фикса: LLM жив, `norms_enriched=3` — нормы ФСБУ/ПБУ в находках).
Живая проверка самих тулов на проде (12.12, оба пути): `run_tool` внутри контейнера и
`dept_tool_run` по MCP с JWT luda-seam — оба вернули «[3][01][001] Инвентаризация»
(документ живого Outline, текст ФСБУ 28/2023). Грабля проверки в docker exec: скрипт
обязан звать `dr.init()`, иначе `department_tools.записи()` глушит исключение пустого
пула и реестр выглядит пустым (в живом web_api init уже есть — там фича и работает).
Экран «База знаний» — по мокапу
v9 scr-kb: карточка Outline живая (синк из карточки), Jira/Confluence/«свой источник»/
БД-обмен — карточки-обещания фазы 3 (честный тост, фейковых чисел мокапа нет). Тесты
`tests/test_knowledge.py` (5), fixtures routes.json, `docs/ABOP_API.md`.

**Фаза 3 — семейный разрез правил (11.12).** Каскад «пакет ← общая правка ← правка семьи»:

- **Модель**: `check_rules` получил `family_id` (PK `(tenant, family_id, id)`; миграция при
  старте). Разрез — `contextvar` в `rules_store` (`с_семьёй(fam)`), срез в `ЭФФЕКТИВНЫЕ.get/все()`:
  семейный слой поверх общего поверх пакета. Воркер прогона ставит разрез в
  `execute_agent_run` по **agent.family** (семья у агента, не у юзера: запуск менеджера
  чужого отдела не подменяет правила агента).
- **Ручки** (`routes/rules.py`): все принимают `?family=`/`{family}` — list/get/save/revert/
  dryrun; list отдаёт «семьи» для селекта разреза. Семейная правка снимается **revert'ом**
  («вернуть к общему»), delete набора с семейной правкой → 422 «снимают revert'ом».
  Семейный набор пустышкой в общий контур **не сеется**.
- **Права разреза** `_разрез`: fam≠свой отдел и не admin → 403 (чтение и запись); `*` —
  это «общий контур», приводится к `''`, не 403. family валидируется по `families_store`.
- **Автосоздание MCP-шлюза**: при создании НОВОЙ семьи `family_save` поднимает
  `mcp_gateways.создать_для_семьи` (department=fid, auto=«family», mounted требует живое
  app): семье не нужен визит в витрину шлюзов. Дедуп по department; MCP выключен — поле
  «шлюз» честно отсутствует.
- **UI «Данные → Правила»** (слово владельца 10.12: «фильтры без чипов… когда их 50?»):
  чипы групп → два селекта — «семейный разрез» (общий/семьи из `famCatalog`) и «набор»
  (без потолка 8 штук) + поиск. Семья уходит во все запросы (list/get/save/revert/dryrun);
  ledger помечает строку «семейная vN не прогнана», карточка — «семейная правка vN · кто»,
  revert честно подписан «Вернуть к общему». Фильтры — одной строкой (поиск · разрез · набор),
  поиск на **onInput** (11.12 багрепорт: `onChange` не фильтрует при печати — change файрится
  только на blur).

Тесты `tests/test_rules_family.py` (9): каскад/срез, права разреза, revert, delete-422,
воркер, автошлюз (вкл/выкл), валидация family. Приёмка `_deck_tmp/v9_rules_fam.py` (16/16,
порт 8189). Грабля: `с_семьёй` — синхронный `@contextmanager`, `async with` в
`execute_agent_run` падал `AttributeError: __aenter__` (ловится `test_engine_acp`) —
открыт синхронным `with` (contextvar не требует await).

**Фаза 4 — CANON (11.12, выкачена 12.12, коммит `8b796d1`).** Норма = документ
БЗ с ключом НСИ в заголовке (`server/canon_store.py`: ключ regex `[:80]`, таблица
`canon_docs` + `canon_revisions`; ревизия = version=updatedAt, дифф difflib двух последних;
питается синком — `routes/knowledge.py` зовёт `upsert_из_синка`). Ручки `routes/canon.py`:
`GET /api/data/canon` (витрина) и `GET /api/data/canon/{key}` (норма: текст-срез 4000,
ревизии, дифф; 404 «нет в каноне» — правило ссылается мимо реестра). Правило получило поле
`норма` (данные, валидатор не срезает). Дрейф семейного слоя (только fam-ветки API): директ
`{устарела, расхождение[]}` — общ_когда > сем_когда + расхождение кодов — бейдж
«семейная vN · общий ушёл вперёд» в ledger, строка расхождения в карточке. UI карточки
(«Данные → Правила»): поле «норма нси · канон» + панель канона по fetch (клиентский кэш на
один ключ, гаснет при смене фокуса/ключа). Тесты `tests/test_canon.py` (7), приёмка
`_deck_tmp/v10_canon.py` (19/19, порт 8190). **Урок: параметр пути — латиницей**
(`/api/data/canon/{key}`): кириллический `{ключ}` Starlette экранирует литералом — маршрут
виден, но мёртв (405); поймал сторож `test_routes_inventory` (тест_canon звал функцию
напрямую, мимо HTTP-роутинга).

**Живой канон на проде (12.12).** В Outline (server-1:8098) коллекция «Нормы · Аудитор 1С»:
7 документов-норм с ключами НСИ в заголовке (ИНН контрагента `[1][01][001]`, дубли
контрагентов, план счетов 94н `[1][02][001]`, учётная политика ПБУ 1/2008 `[2][01][001]`,
ОДДС ПБУ 23/2011, инвентаризация ФСБУ 28/2023, МСА 265). Синк (изнутри контейнера,
`routes._синк_outline`) залил корпус `slava_fam_audit` (11 документов) и канон: 7 норм,
у `[2][01][001]` две редакции (дополнение «Редакция 2» через `documents.update append`) —
дифф ревизий живой. Завод норм: `_deck_tmp/seed_canon.py` / `revise_canon.py`
(`docker exec -i … python -`, ключ из env, не печатается). Недействительные нормы
(приказ 49/ИНВ) не заводились. **Урок деплоя: git archive распаковывать ПОВЕРХ
`/opt/abop`** — `deploy-webapi.sh` билдит образ из `/opt/abop`; распаковка в
`/opt/abop-new` подняла СТАРЫЙ код (замечено по `ModuleNotFoundError: server.canon_store`;
health-ok скрипта — про живость контейнера, не про версию кода).

## 8. Частые проблемы

| Симптом | Причина / решение |
|---|---|
| API отвечает 401 на всё | Auth fail-closed: не задан `KEYCLOAK_JWKS_URI` (или токен не от известного issuer; доп. issuer задаются через `ABOP_EXTRA_JWKS` — на проде с 19.12 не заданы). `ABOP_DEV_AUTH=1` — только локально. С заведённой организацией (`ABOP_ORG_LOGIN`) токены доп. issuer (курсовой Keycloak приложения) получают 401 всегда — вход только учёткой организации (19.12): десктоп со старой запомненной сессией аккаунта приложения после обновления UI (путь А) сам гасит её и просит войти почтой организации |
| Прогон 0 находок, <1с | Data Plane пуст/протух — §4 |
| Задание висит `queued` | воркеры заняты (`GET /api/runs/queue`: глубина, воркеры, память) или лимит «1 прогон на пользователя»; `running` без движения > `ABOP_RUN_STALE_SEC` перекладывается автоматически |
| Прогон стал платным / медленным | каскад откатился на RouteAI: `grep llm.cascade_fallback`, `abop_llm_fallback_total`; проверить бокс `GET /api/models`, override `GET /api/admin/llm` — §6в |
| Ответ навыка «⚠ обрезан» | лимит токенов шаблона: поднять `max_tokens` в `template.json` (или `ABOP_RUN_MAX_TOKENS_TEMPLATE`) и переимпортировать — §2а |
| Команда коннектора не исполнилась | `GET /api/bus/dlq` (текст ошибки), `docker logs abop-connector` на server-2; система не в реестре/недоступна семье → `mode: denied` в прогоне; `ABOP_CONNECTOR_DRY_RUN=1` — только события |
| HITL-заявка без «✓ выполнено» | коннектор не ответил `command.done` за 90 с (десктоп перестаёт опрашивать) — смотреть `GET /api/hitl/{id}` (`result_state`, `result`) и DLQ |
| «Собрать и запустить» → «нет демо-пакета» | сценарий без `demo/<key>/` (готовы: audit1c, invest1c, fin) |
| «нет доступа к семье» | ABAC: у пользователя нет прав на семью — войти админом |
| OUT не отправился реально | у OUT-узла нет `✓ Реальная отправка` / стоит `Под HITL` / нет токенов в env |
| Фронт не обновился после деплоя | hard refresh (Ctrl+F5); бандл должен быть собран из `webapp/src` (`build.py check`) |
| Деплой «прошёл», но контейнер старый | смотрите `/tmp/deploy.log`: `set: pipefail: invalid option name` = скрипт приехал с CRLF. Лечится `sed -i 's/
$//' ops/*.sh`; в репозитории закрыто `.gitattributes` (`*.sh text eol=lf`) и тестом `tests/test_release_eol.py` |
| Шаблон навыка в UI не тот, что в репо | ручная правка (`builtin=false`) имеет приоритет: `POST /api/schema-templates/{id}/reset` или `push_templates.py --force` |
| Двойной запуск триггера | планировщик фаерит только лидер (advisory lock); проверить `pg_locks objid=1094864720` |
| «Отчёт PDF» → 502 «PDF не собран: Gotenberg ошибка …» | webapi (server-1) не достучался до рендерера: Gotenberg живёт на server-2 `:3050`, а для server-1 на server-2 явно открыты только порты шины (§1). С 01.12 адрес рендерера печатается в тексте ошибки. Проверка: `docker exec abop-webapi env \| grep GOTENBERG`, связность `curl -m 3 http://201.51.5.24:3050/health` с server-1; решение — открыть 3050 для server-1 (ufw/DOCKER-USER) или поднять Gotenberg на server-1 и указать его в `GOTENBERG_URL` |
| Правило в БД, находки нет, и тишина | предикат правила новее движка (правило — данные, предикат — код): обновить образ. С 01.12 такое правило помечается карточкой «ПРЕДИКАТ_НЕИЗВЕСТЕН», а не молчит |

---

## 9. Что дальше (см. `CONCEPT_SCALING_OBSERVABILITY.md` §15, `SESSION_SUMMARY_2026-09-27.md`)

Фаза 1 и Блоки 1–5 реализованы (очередь/async API, цепочки и HITL через очередь, шина + коннектор + tool-calling, продукт пилота 1С, фронт в исходниках + CI). Доставка по шаблонам закрыта 28.09 (d8a3bfb: инвест → BookStack, письмо → почта, БФТ → задача — секции `delivery` в template.json, валидатор зелёный). Баннер состояния модели сделан 02.12 (UI на проду, сайдкар-роут `/api/llm-status` доехал с релизом 1.0.58). Шина/DLQ в админке (вкладка «Шина» в Настройках: состояние, топики, хвосты, DLQ с повтором/списанием) и прогресс прогона по навыкам («навыки N/M · сейчас …» в поллинге job) уже жили — строка §9 была протухшей. Приоритетные классы + лимиты отделам сделаны 02.12. Осталось: вторая реплика API (XL, решение владельца о топологии).

---

## 10. ABOP Desktop: сайдкар-UI-прокси и schema-driven вывод

### 10.1 Сайдкар-UI-прокси («путь А»)
Проблема: правки UI десктопа требовали пересборки `.exe`. Наивный «путь А» (грузить UI прямо с публичного ABOP) ломается о **Chromium Private Network Access (PNA)** — публичная страница не может делать fetch на `127.0.0.1`.

Решение: сайдкар отдаёт UI **с того же origin, что и API** (`127.0.0.1/ui`), а свежую версию берёт с сервера:
- ABOP: `GET /desktop-ui-bundle` → `{version, files:{relpath:text}}` по всем файлам `desktop/ui/`.
- Сайдкар (`desktop/sidecar/app.py`): `_sync_ui()` на старте тянет бандл в `DATA_DIR/ui-cache` (атомарно `.new`→rename), фолбэк `_bundled_ui()` (копия `ui_fallback`, вшитая PyInstaller). Монтирует `/ui` как StaticFiles.
- Electron (`main.js`): грузит `apiBase + "/ui/index.html?api=…"`; при сбое — локальный фолбэк.

**Итог:** правки UI выкатываются обычным деплоем (`desktop/ui` в архиве, §2) — `.exe` пересобирать не нужно. Пересборка (тег `desktop-vX.Y.Z`, ставит владелец) нужна только при изменении Python-сайдкара/Electron-оболочки — см. [`RELEASE_DISCIPLINE.md`](RELEASE_DISCIPLINE.md). Текущая версия — 1.0.68 (последний тег desktop-v1.0.68, win+mac обе арки).

### 10.2 Schema-driven вывод (вид без передеплоя)
Вид отчёта и структура извлечения — в БД, правятся без пересборки образа:
- `report_templates` (`server/report_store.py`) — HTML/CSS/PDF-опции отчёта; посев из `reports/<id>.html` (default, audit1c, invest, digest). `render()` — безопасная подстановка `{{key}}` (без exec/Jinja); `{{skills}}` / `{{skill_<sid>}}` — структурированные ответы навыков. API `GET/POST/DELETE /api/report-templates`, `/preview`; отчёт прогона по требованию — `GET /api/runs/{id}/report?template=&format=html|pdf`; OUT-узел ссылается по `report_template_id`.
- `schema_templates` (`server/schema_store.py`, посев `server/skill_templates.py`) — JSON Schema извлечения + инструкция + `max_tokens` + `delivery`. `response_format()` → OpenAI `json_schema` strict. Навык ссылается по `schema_template_id`, иначе берётся шаблон с id навыка. API `GET/POST/DELETE /api/schema-templates`, `/import`, `/{id}/reset`.
- LLM только **форматирует** по схеме, не «сочиняет» поля.

### 10.3 Единые реестры и адресность
- `families_store` — единый реестр семей (сид из `ape.AGENT_FAMILIES` + кастомные из UI); семья=отдел (ABAC). API `/api/families`.
- `systems_store` — реестр систем (эндпоинты, egress, scope семей, Kafka-топики). API `/api/systems`; на каждую систему — пара топиков шины.
- `identity_store` — **сквозной ID**: `identity{uid,system,external_id,display,attrs}`, `bundle(uid)` → карта систем. Агент адресен: доставка идёт под аккаунтом юзера. API `/api/identity/*`.
- `edit_scope` агента: `family∈{management}` или `source=authored` → правит **пользователь**; специализированные (Аудитор 1С, Финаналитик, Следователь) → только **методолог**. Отдаётся как `can_edit`.

### 10.4 Планировщик — только последняя версия
`triggers._latest_versions()` дедуплицирует по `contract_audit_id`, оставляя max-версию. Чинит дубли писем (агент срабатывал во всех старых версиях) и «удаление расписания не работает».

### 10.5 Экран отдела на Верстаке — та же страница в вебе и десктопе (P1-9)
Один маршрут `GET /verstak/otdel.html?отдел=<семья>` рисует любой отдел; раскладка — данные, не код страницы:
- именованные раскладки — `webapp/verstak/blocks.json` раздел `раскладки` («менеджмент», «расчётный»); переопределение — `families.профиль_места.раскладка` (имя или своя структура, `PUT /api/families/{fid}/workspace`);
- сервер отдаёт раскладку в `GET /api/departments/{fid}/screen` (`server/dept_screen.py:раскладка_отдела`; реестр не читается → страница берёт умолчание из своего blocks.json);
- веб: пункт рейла «Мой отдел» (department из JWT; без своего отдела пункта нет);
- десктоп: кнопка «экран отдела» на пульте открывает ту же страницу в окне — сайдкар отдаёт статику `/verstak/*` и проксирует ровно четыре ручки (`/api/departments/{fid}/screen|tasks`, `/api/hitl/{id}`, `/api/hitl/{id}/approve`), токен прикладывает сайдкар. Кнопке нужен десктоп-релиз с этим кодом сайдкара (текущий тег `desktop-v1.0.61`) — на старом кнопка даст 404 статики.

## Остаток на GPU в интерфейсе (необязательно)

Баннер Обзора показывает кредит арендованного GPU, если серверу дан ключ провайдера:

```bash
echo "VAST_API_KEY=$(cat /root/.vast_api_key)" >> /opt/abop/.env && docker restart abop-webapi
```

Ключ читается только сервером (наружу не отдаётся), ответ кэшируется на 10 минут; без ключа блок GPU скрыт.
Без кредита бокс останавливают, и прогоны молча уходят в облачный каскад — баннер это показывает («откатов на облако: N»).

## Журнал решений
- 2026-12-24 00:15 МСК — Выкат `d589db4` поверх `3e598dc` (слово владельца «вливай в мейн» → «продолжай - коммит и деплой»): в main влита `fix/oddc-provenance` (прод-линия `478da75`→`5da681b`→`e5dcb2f`: verticals/oddc, вложения чата, AI Office; правка `3e598dc` — фильтр демо в `entity_provenance`; журнал и чекбокс SUBPRODUKT_1C.md; Desktop 1.0.78) вместе с `origin/main` (`421d068` карта исполнения, `e3d7f18`/`8b4bf7f` — гранты коллекций KB и sLAVA). Ворота: `test_kb_grants` + `test_dataplane_records` 28 passed, `webapp/build.py check` ok. Health 200, `/api/modules` 71, restarts 0, tracebacks 0, диск 83 %, md5 7 файлов совпали на хосте и в контейнере (в т.ч. новый `server/kb_grants.py`), `.deployed-commit` = d589db4. Откат: `prev-3e598dc` + `_rollback_3e598dc.tar` (tar `_deploy_d589db4.tar`, md5 `536520a598af774198c28aa3561558eb`).
- 2026-12-23 22:15 МСК — Выкат `3e598dc` поверх `e5dcb2f` (слово владельца «поправляй все»): провенанс (`entity_provenance`, шапка «Источник данных» PDF) читает `записи_без_демо` — при наличии прод-записей демо-источники в шапку не попадают. Прод-PG: засеяны 11 рецептов `verticals/oddc` (install-путь), удалены демо-рецепты (`oddc_cash`/`oddc_lines`/`oddc_rules`/`oddc_purposes`/`oddc_report`/`oddc_balances`/`oddc_bank`/`oddc_transactions`/`demo`) и все демо-записи; реальные файлы клиента за 2025 (Карточка счёта 51, ОСВ 51, Статьи ДДС) прогнаны через `chat_attachments_store` + `attachments_ingest`: `accounting_entry` 7262, `cash_movement` 7262, `cash_balance` 1, `account_balance` 1, `account_turnover` 27, `dds_article` 230, `oddc_report_line` 6903, `oddc_line` 41, `oddc_rule` 6, `payment_purpose_rule` 15, `oddc_kind_line` 24, ошибок/пропусков 0, демо 0; `entity_provenance` показывает только прод-источники. Ворота: `tests/test_dataplane_records.py` 20 passed (+тест «провенанс не смешивает демо с продом»), `test_report_blank_render` + `test_async_hygiene` 12 passed. Health 200, `/api/health` version 1.0.77, `/api/modules` 71, restarts 0, tracebacks 0, диск 82 %, md5 `cli/ape.py` b0d79579 на хосте и в контейнере; `.deployed-commit` = 3e598dc. Desktop 1.0.78: тег `v1.0.78` + dispatch `publish=true mac=true` (run 51420710254; arm64 с третьей попытки — первые два dispatch джобу macos-15 так и не получили, отмена по 15 мин в очереди; релиз v1.0.78: exe Win + dmg/zip x64 и arm64, latest-mac.yml с обеими арками). Откат: `prev-e5dcb2f` + `_rollback_e5dcb2f.tar` (tar `_deploy_3e598dc.tar`, md5 `9a1061745253016a544ed2cfcc2c5718`).

- 2026-12-22 11:05 МСК — Выкат `5ffcc08` поверх `db4abc5` (слово владельца 22.12 «подними и потом пересобирай релиз коммит и деплой и выкатывай»): вложения чата читают старые `.xls` (BIFF, выгрузки 1С) через `xlrd` — веб-стор и сайдкар; снят потолок хранения 400k знаков; бюджет вложений и контекст прогона 24k/20k → 100k знаков (включая блок `data_block` в промпте навыка), причина ошибки загрузки видна в тосте. Ворота 4401 passed / 13 skipped / 1 xfailed, `_startup()` дважды 81 таблица, upgrade 81→81, push_store OK. Health 200, version 1.0.76, skills 88, tracebacks/рестартов 0, env прежний; 6 файлов совпали на хосте и в контейнере (`Dockerfile.webapi` в контейнере нет — норма), `.deployed-commit` записан руками. Desktop 1.0.76: GitHub Release `v1.0.76` по тегу `desktop-v1.0.76`, macOS — dispatch `publish+mac`. Откат: `prev-db4abc5` + `_rollback_db4abc5.tar`.

- 2026-12-22 — Универсальный разбор 1С-выгрузок рецептами-данными как продовская поставка `verticals/oddc` (не demo): рецепты параметризованы (`path`/`счёт`/`на_дату` — параметры запуска, `требуемые_параметры`/`разрез_сброса`), поэтому один рецепт обслуживает ЛЮБОЙ счёт; общий слой учёта (`accounting_entry`/`account_balance`/`account_turnover`), денежные слои (`cash_movement`/`cash_balance`) отбирают только счета 50/51/52/55/57 — неденежные счета не засоряют ОДДС; сброс по счёту не стирает другие. Инструмент агента `data_compute` (stats/group_by/top/reconcile). Переиспользован движок рецептов/адаптеров/compute; добавлены примитивы карты (`if`/`coalesce`/`template`/`sub`/`line`/`negate`), правила `||`/`&&`, `_param`/`@_param`, `.xls/.xlsx`-адаптер. Отвергнуто: демо-дефолты и парсер кодом под каждый кейс/счёт. Изоляция от демо: прод-рецепты справочника/отчёта — `oddc_form_*` (не перекрывают демо при установке), `записи_без_демо` отбрасывает демо-записи до дедупа при наличии прод-данных (раскладка, `data_compute`, подмена отчёта), а демо-рецепты не обновляют прод-сущности.
- 2026-12-22 — Внешние данные из чата как единый путь для ВСЕХ агентов: файл, прикреплённый в чате, сохраняется с оригиналом (PG `raw` + файл в `ABOP_UPLOADS_DIR`/том `abop_ape`), прогон получает ссылки на вложения (id), рецепт сам объявляет блок `"вложения"` (маски, параметры `path`/счёт/период из поручения/имени/дат данных, `подготовить`, `после_загрузки`), `server/attachments_ingest.py` до `_refresh_source_data` запускает подходящие рецепты, пересчитывает `computed`-слои и итоговые раскладки; чат веба, сайдкар (загрузка оригинала на `POST /api/attachments`), очередь и HITL-spawn передают вложения; кэш при вложениях обходится. Данные за коннекторами по-прежнему идут политиками извлечения. Отвергнуто: ручной `data_run` и парсинг вложений кодом под конкретный счёт/агент.
- 2026-12-21 — Согласован Tier 2: 13 общих инструментов в серверном ядре для агентов, десктопа и тонкого клиента. Переиспользовать источники, проверять права и передачу данных, кэшировать публичные ответы; без отдельной логики у каждого клиента. Это решение, не отметка о выкате.
- 2026-12-21 23:36 МСК — Выкат `b5857d6` поверх `3a34e1b` (слово 22:32 «пуш коммит и деплой»): 18 PM-навыков с формами отчётов и ростерами product; ответы чата без `*` (md13); веб-аудит release/web-audit-38. Перед выкатом: `2c62bbf` убрал случайный infra-planner, `b5857d6` — формы/ростеры/подбор. Ворота 4366 passed / 13 skipped / 1 xfailed, `_startup()` и upgrade 81→81. Health 200, version 1.0.74, skills 88, 48 файлов совпали на хосте и в контейнере, рестартов/traceback 0. Откат: `prev-3a34e1b` + `_rollback_3a34e1b.tar`.

- 2026-12-21 22:27 МСК — Выкат `3a34e1b` поверх `11200df`: чип и адаптивные карточки «Инструментов», два файла webapp. Ворота 4237 passed / 13 skipped / 1 xfailed, gitignore 1 passed, `_startup()` и upgrade 81→81. Health 200, рестартов и traceback 0, файлы совпали на хосте и в контейнере. Откат: `prev-11200df` + `_rollback_11200df.tar`.

- 2026-12-21 22:08 МСК — Выкат `11200df` поверх `b4b8ce3` (ветка `release/web-audit-38`, без `dc22a43`): веб-аудит, 6 файлов webapp. Ворота 4237 passed / 13 skipped / 1 xfailed, gitignore 1 passed, `_startup()` и upgrade 81→81. Health 200, рестартов и traceback 0, 6 файлов совпали на хосте и в контейнере. Откат: `prev-b4b8ce3` + `_rollback_b4b8ce3.tar`.

- 2026-12-21 — Сначала исправить пять P1 веб-аудита: показывать только подтверждённые операции и различать отказ, отсутствие данных и доступность SCIM. Визуальную унификацию отложить до устранения ложных статусов.

- 2026-12-21 17:49 МСК — Выкат `b4b8ce3` поверх `cc65058`: LLM Proxy — фильтры выпадающими меню как в «Агентах» во всех вкладках (Каталог: модели/подключения; Профили: профили/назначения; Доступы; Виртуальные ключи), опции со счётчиками, «Сбросить», «показано N из M», пустые состояния под фильтр; 3 файла — `webapp/src/components/LlmProxy.dc.html`, `webapp/index.html`, `tests/test_llmp_filters_20261221.py`. Ворота 4236 passed / 13 skipped / 1 xfailed, gitignore 1 passed, `_startup()` 81 таблица, upgrade 81→81. Health 200, рестартов и traceback 0, 2 файла совпали на хосте и в контейнере. Откат: `prev-cc65058` + `_rollback_cc65058.tar`.

- 2026-12-21 16:54 МСК — Выкат `cc65058` поверх `c081161`: Агенты — карточки с чипами как в мокапе (иконка, статус, автономия, роль, проверка конверта) и фильтры выпадающими меню (чей / отдел / статус, счётчики, сброс); 2 файла — `webapp/src/template.html`, `webapp/index.html`. Ворота 4234 passed / 13 skipped / 1 xfailed, gitignore 1 passed, `_startup()` 81 таблица, upgrade 81→81. Health 200, рестартов и traceback 0, 2 файла совпали на хосте и в контейнере. Откат: `prev-c081161` + `_rollback_c081161.tar`.

- 2026-12-21 16:10 МСК — Выкат `c081161` поверх `f0dc7f9`: main HEAD — сводка из выбранной таблицы чата (`29eb590`) и журнал выкатов; 2 файла — `desktop/ui/core/wire113.js`, `server/department_tools.py`. Ворота 4232 passed / 13 skipped / 1 xfailed, gitignore 1 passed, `_startup()` 81 таблица, upgrade 81→81. Health 200, рестартов и traceback 0, 2 файла совпали на хосте и в контейнере. Откат: `prev-f0dc7f9` + `_rollback_f0dc7f9.tar`.

- 2026-12-21 15:26 МСК — Выкат `c842661` поверх `a947d79`: LLM Proxy — пустые состояния, проверка подключения с введённым ключом, перезагрузка кэша после удаления провайдера. Ворота 4219 passed / 12 skipped / 1 xfailed, gitignore 1 passed, `_startup()` 81 таблица, upgrade 81→81. Health 200, рестартов и traceback 0, 3 файла совпали на хосте и в контейнере. Откат: `prev-a947d79` + `_rollback_a947d79.tar`.

- 2026-12-21 15:46 МСК — Выкат `f0dc7f9` поверх `c842661`: Настройки без разделов ниже «Наблюдаемости»; шторка навыка — семья дропдауном, дубль убран, поля шаблона результата строкой через запятую, контракт раскрываемый; рецепт — source с подразделами и map раскрываемые, подписи по шагам. Ворота 4224 passed / 12 skipped / 1 xfailed, gitignore 1 passed, `_startup()` 81 таблица, upgrade 81→81. Health 200, рестартов и traceback 0, 3 файла совпали на хосте и в контейнере. Откат: `prev-c842661` + `_rollback_c842661.tar`.

- 2026-12-21 13:23:48 МСК — Выкат `a947d79` поверх `c883d2d` (Desktop и тонкий клиент, Путь А, без пересборки Electron). Удаление чатов, повтор вложений, статусы и подтверждение подбора. Первый прогон выявил потерю передачи результата, исправлено до выката. Финал: 4215 passed / 12 skipped / 1 xfailed, gitignore отдельно 1 passed, PG startup и upgrade 81→81, изоляция удаления на PG, Chromium с тестовым API в двух режимах. Health 200, рестартов и traceback 0, 6 файлов совпали на хосте и в контейнере, 3 файла UI сверены через HTTPS. Откат: `prev-c883d2d` + `_rollback_c883d2d.tar`.

- 2026-12-21 — Каждая выкатка Desktop и тонкого клиента — после регрессионных тестов. Совместимый UI доставляем Путём А без пересборки; изменения Electron и встроенного sidecar накапливаем для отдельного релиза, не выпускаем установщик на каждую правку.

- 2026-12-21 (12:45 МСК, слово владельца «выкатывай только экран MCP Gateway со всеми вкладками и подключай все к ручкам на проде»; abop-6b) — **экран MCP Gateway перенесён в прод-вебплатформу одним dc-компонентом** `webapp/src/components/McpGateway.dc.html` (коммит `c883d2d` поверх `5504923`): вкладки Шлюзы · Реестр серверов · Клиенты и вход, правая панель «Что получает / Настроить», создание/правка/удаление шлюзов, заявка и ревью серверов (discover/submit/approve/reject/revoke), выпуск и отзыв OAuth-клиентов, тоглы и раскрывающиеся группы инструментов (all/selected); всё на живых ручках `/api/mcp/*` и `/api/rights/catalog?kind=dept`, права как на сервере (управление manager/support/admin, настройки витрины и шлюз с пустым отделом — только admin). Не перенесено из мокапа — нет ручек: заметка/лимит/HITL/журнал-вкл/размер журнала/allow_clients/default/mounted шлюза, метаданные `op` инструмента, симулятор «Проверить вызов». `/api/mcp/clients` грузится лениво (вкладка «Клиенты и вход»): без доступа ручка отвечает 501, а общий fetch веба тостит любой 5xx.

- 2026-12-21 (13:01–13:03 МСК; abop-6b) — **выкат `c883d2d` поверх `5504923`**: конверт `_deploy_c883d2d.tar` md5 `f975e51e55486aced9d2a358c91422fd` (от `_deploy_5504923.tar`, 879 записей; 4 изменённых + 1 новый файл: `webapp/index.html` `0a3abd8f`, `manifest.json` `d59f5c4c`, `shell.html` `a87c5c7a`, `template.html` `3116c19d`, `components/McpGateway.dc.html` `1298c886`). Сверка перед выкатом: прод = HEAD, кроме этих 5 файлов, чужого дрейфа 0. Ворота на экспорте с PG: 4209 passed / 12 skipped / 1 xfailed (7:07), `_startup()` 81 таблица, путь обновления fresh 5504923 → keep c883d2d (81 → 81). Живая проверка: host = container md5 = эталон, health 200, restarts 0, tracebacks 0, контейнер с 10:02:15 UTC, env 78, секреты те же (`a2855c3f 22893545 296bfe2b`), `/` отдаёт новый бандл с uuid компонента, `/api/mcp/*` анон 401. Диск 77 → 78 %. Образ-откат `abop-webapi:prev-5504923` (цепочка `latest c883d2d → prev-5504923 → prev-879e92a → prev-dbe7cf1`), тар `_rollback_5504923.tar`. push — по отдельному слову.

- 2026-12-21 — Desktop и тонкий клиент: согласован план по UX-аудиту, сначала достоверность состояний и запусков + удаление собственных чатов, затем сквозные файлы. Перестройку навигации отложили до проверки статусов; хранилище оригиналов согласовать отдельно.

- 2026-12-21 (11:05 МСК, слово владельца «А» на перечень abop-44; abop-44) — **чистка прода, группа «А» (безопасное)**: образы `abop-webapi:prev-ac64a71` (откат на два шага назад; цепочка `latest 5504923 → prev-879e92a → prev-dbe7cf1`) и `abop-coder-sso:1` (контейнер на `:2`) — контейнеров на них 0; тары `_deploy_dbe7cf1.tar`, `_rollback_ac64a71.tar`, `_rollback_dbe7cf1.tar`, `_deploy_879e92a.tar` (байт-в-байт копия `_rollback_879e92a.tar`); apt-кэш 110 → 0 МБ, журнал systemd 256 → 97 МБ. Диск 78 → 77 % (60 → 59 ГБ), health 200, 50 контейнеров вверх; остались тары `_deploy_5504923.tar`, `_rollback_879e92a.tar`, `_bl.tar`, `_ui_deploy.tar`. Группа «Б» (`/opt/redteam/backups/gpu-box` 16 ГБ, дубли `harvest`, `rollback-2512`, тома-сироты, демо `svod-*`) — не тронута, ждёт слова. Отклонено: `docker prune` общим списком — задел бы живой PG `fd1e8d0274f1` и red-team.
- 2026-12-21 (10:44–10:55 МСК, слово владельца «коммит и деплой, и дай перечень того что за образы на проде и что мы можем удалить»; abop-44) — **выкат `5504923` поверх `879e92a`: переключение рабочих мест в рейле тонкого клиента (пункт 1) + D1 «сузить» без срока и основания (пункт 2)**, коммиты `68636de` + `5504923`, после отбоя abop-16 (его `879e92a` с 10:42). Ворота на экспорте с PG: 4205 passed / 12 skipped / 1 xfailed (7:12), `_startup()` 81 таблица, путь обновления fresh 879e92a → keep 5504923 (81 → 81, новых таблиц нет). Конверт `_deploy_5504923.tar` md5 `fb9617eb8899069534c91a9e210ef10d` (от `_deploy_879e92a.tar`, 878 записей; 7 файлов = `git diff 879e92a..5504923`: `wire113.js` `3cffc5b2`, `verticals/panel.js` `7e52ba61`, `prefs_store.py` `7db858ee`, `rights/routes.py` `77e2b4f6`, `routes/families.py` `d64f5741`, `webapp/index.html` `073f68d0`, `Rights.dc.html` `876b863e`), контейнер пересоздан за ~30 с (StartedAt `2026-12-21T07:54:03.581714413Z`, образ `00e91c44b2a5`), health 200, restarts 0, tracebacks 0, md5 хост = контейнер = конверт, env 78, секреты прежние, диск 78 %, `.deployed-commit` = `5504923`; `/api/me/workspace` GET+POST в openapi (аноним 401), гейты прав после рестарта прежние (`level`/`dept` enforce, 8 в тени). Откат: `prev-879e92a` + `_rollback_879e92a.tar` (копия `_deploy_879e92a.tar`). Перечень образов и диска дан владельцу: безопасно ≈0.5 ГБ (`prev-ac64a71`, `abop-coder-sso:1`, старые тары, apt/journal); по решению владельца — `/opt/redteam/backups/gpu-box` 16 ГБ, дубли `harvest`, `rollback-2512`, тома-сироты, демо `svod-*`; удаление — по отдельному слову. Push — отдельным словом.
- 2026-12-21 (10:24–10:43 МСК, слово владельца «нет не надо, делай коммит и деплой согласуй выкат с соседями»; abop-16) — **выкат `879e92a` поверх `dbe7cf1`**: знак ABOP = маскот владельца (7 файлов: `ape.js` `1c27b15a`, `boot113.js` `fcb83941`, `design113.css` `f11a97a9`, `v113.css` `b1122436`, `webapp/index.html` `16eeda71`, `template.html` `e75ba831`, новый `desktop/ui/assets/brand/mascot.png` `c9c847b6`); цвет «маячка» на антенне (состояние чата через `--beacon`) на растре не воспроизводится — владелец: «нет не надо» (наложение цвета не делаем; `--beacon` в `brandMark` остаётся без потребителя). Окно 10:40–11:05 согласовано с abop-44 и abop-6b (без прогонов и выкатов). Ворота на экспорте с PG: 4200 passed / 12 skipped / 1 xfailed, `_startup()` 81 таблица, путь обновления fresh dbe7cf1 → keep 879e92a (81 → 81). Конверт `_deploy_879e92a.tar` md5 `418379b8f2d09b475c7af38c3272cf40` (от `_deploy_dbe7cf1.tar`), контейнер пересоздан за ~2 мин (StartedAt `2026-12-21T07:42:24.780491064Z`, образ `8e1f6a48c45b`), health 200, restarts 0, tracebacks 0, md5 хост = контейнер, env 78, секреты прежние, диск 78 %, `.deployed-commit` = `879e92a`; бандл UI `f423fd59c807` (binary 31 → 32: `assets/brand/mascot.png`), `/desktop-ui/assets/brand/mascot.png` отдаётся 200 (27 707 байт), веб-индекс содержит `data:image/png` (1), старого знака-SVG нет. Откат: `prev-dbe7cf1` + `_rollback_dbe7cf1.tar` (копия `_deploy_dbe7cf1.tar`). Push — отдельным словом.
- 2026-12-21 (10:35 МСК, слово владельца «коммит и деплой, и дай перечень того что за образы на проде и что мы можем удалить»; abop-44) — **коммит пунктов 1 и 2 плана поверх `879e92a`** (переключение рабочих мест в рейле тонкого клиента + D1 «сузить» без срока): слово на коммит без возражений = D1 принят как умолчание. Выкат — строго после выката маскота abop-16 (его окно 10:40–11:05, слово 10:24), конверт от `_deploy_<его хеш>.tar`, полные ворота на экспорте с PG. Перечень образов прода и что можно удалить — по прочтении `docker images`/`system df`, удаление — по отдельному слову.
- 2026-12-21 (10:15 МСК, слово владельца «поменяй везде иконку ABOP в верхнем левом углу на нашего нового маскота — в веб платформе, десктопе и тонком клиенте»; abop-16) — **знак ABOP в рейле = новый маскот (фиолетовый робот с мятной антенной), растр**. Один файл `desktop/ui/assets/brand/mascot.png` (160 px, круглая плашка; вырезан из PNG владельца 1254²): десктоп и тонкий клиент берут файл (`kitAssets.logo` в boot113), веб вшивает те же байты `data:` в шаблон (бандл самодостаточен), тест `test_знак_совпадает_с_вебом` сверяет байты. Отклонено: трассировка в SVG (мягкие градиенты 3D-рендера теряются), общий файл для веба через `/desktop-ui` (платформа зависела бы от чужой статики). Не тронуто до слова: заставка веба `__bundler_thumbnail` (знак ×5 — нужен растр 512+ px, +280 КБ в бандл), герой лендинга и состояния `apeMascot`, иконка окна/трея `desktop/build/icon.*`.
- 2026-12-21 (10:13 МСК, исполнение пункта 3 по слову 09:50 «переключение»; abop-44) — **гейты прав `off → shadow`: `run_start`, `run`, `schedule`, `mcp`, `models`, `registry`, `workspace`, `keys`** руками владельца через `POST /api/rights/gates/{имя}` (аудит `gate_switch`); до этого восемь в `off`, `level`/`dept` в enforce, `system` в тени. После: все 11 считают, расхождений 0, прод здоров (`dbe7cf1`, рестартов 0). В enforce — не раньше 28.12, при чистой тени и по слову; откат `{"mode":"off"}`. `system` остаётся только тенью: код `SHADOW_ONLY` («до шага 4») не пускает в enforce, хотя шаг 4 на проде — снимать по слову. Пункт 2 (права, вопрос D1): по умолчанию принято как в мокапе — «сузить» (строка `models` со списком, `action = narrow`) без срока и основания, всякая выдача — со сроком и основанием; в рабочей копии, владелец может отменить.
- 2026-12-21 (09:50 МСК, слово владельца «пуш и деплой 3-х коммитов, отчистка диска, затем по плану Пункт 1 и 3 - переключение, пункт 2 - права»; abop-44) — **push `f892292..c579a8b` и чистка прода; redeploy не делался** (код трёх коммитов уже на проде с `dbe7cf1` 09:43, `bf5846f`/`c579a8b` — только журналы): диск 79 → 77 %, сняты старые теги `prev-*` и тары (оставлены `_deploy_dbe7cf1.tar`, `_rollback_ac64a71.tar`, `prev-ac64a71`); порядок — пункт 1 (переключение отделов) → 3 (гейты прав в shadow) → 2 (права, вопрос D1). Пункт 1 собран в рабочей копии по модели 20.12 21:15: живой переключатель отдела в тонком клиенте был мокаповским (три демо-отдела по индексу) — заменён на места с сервера (`GET/POST /api/me/workspace`, prefs `abop113.dept`, чип всегда на месте, при <2 местах не активен); ждёт слова на коммит.
- 2026-12-21 (09:43–09:44 МСК, слово владельца «выкатывай сразу после abop-16»; abop-6b) — **выкат `dbe7cf1` поверх `ac64a71`**: «Автовыбор» по умолчанию + карточка подбора старого чата в тонком клиенте (2 файла: `desktop/ui/core/wire113.js` `43532dbc`, `desktop/ui/core/v113.css` `43cd4d43`). Ворота на экспорте: полный pytest без DSN 4187 passed / 25 skipped / 1 xfailed (SQL/сервер не менялись), `node --check` ок. Конверт `_deploy_dbe7cf1.tar` md5 `407a3e6ad45a4c675f50bbfbf978498b` (от `_deploy_ac64a71.tar`), контейнер пересоздан за ~19 с (StartedAt `2026-12-21T06:43:51.417134425Z`, образ `c6ba10c2b5ba`), health 200, restarts 0, tracebacks 0, md5 хост = контейнер, env 78, секреты прежние, диск 79 %, `.deployed-commit` = `dbe7cf1`; бандл `b795965027b4` содержит `livePickCard13`. Откат: `prev-ac64a71` + `_rollback_ac64a71.tar` (копия `_deploy_ac64a71.tar`).
- 2026-12-21 (09:25 МСК, слово владельца «Автоподбор режим по умолчанию при этом срабатывает логика старого чата — визуально показывает какие агенты будут подобраны для задачи»; abop-6b) — **«Автовыбор» снова режим по умолчанию** (`agent: -1` у нового чата/треда/сброса контекста); на отправке — логика старого чата: вопрос → чистый стрим модели, действие → `/api/modules/chat/orchestrate` → карточка подбора (подобранный агент + альтернативы со счётом-полоской, «Запустить», «Собрать из навыков», «Ответь в чате»), карточка сборки из навыков, карточка уточнения; карточка сохраняется заметкой нити (`meta.auto_pick13`) и переживает перезагрузку. «Спросить без агента» — явный выбор.
- 2026-12-21 (09:16–09:34 МСК, слово владельца «коммит и деплой»; abop-16) — **коммит `ac64a71` и выкат поверх `12f452a`: лимиты reasoning-моделей B/C, навык по слову вызова, вложения чата и передача результата прогона в вебе** (состав — строка 20.12 22:30). Ворота на экспорте коммита: полный pytest с PG 4199 passed, `_startup()` fresh + рестарт — 81 таблица, путь обновления `12f452a` (80) → `ac64a71` (81). Прод: StartedAt `2026-12-21T06:32:57.36695928Z`, образ `7cabd518a566`, health 200, md5 15 файлов хост = контейнер = git, маршрутов `/api/modules/*` 71 (+4 ручки вложений, анонимно 401), env 78, секреты без изменений, tracebacks 0; откат `prev-12f452a` + `_rollback_12f452a.tar`. В контейнере (только чтение): слова вызова grill-me на месте, поле `tool_max_tokens` 400…32000 (в `runLimits` прода не задано → 2000), эскалация ×4 сработала живьём через 31 с после старта (`llm.reasoning_escalation`, 2000 → 8000), `runLimits` 16000/32000/32000, таблица `web_chat_attachment` есть. Слово пришло и в окно abop-44 — исполнено один раз, abop-44 остановлен; следом по слову владельца abop-6b выкатывает `dbe7cf1` («Автовыбор» по умолчанию). Браузерные проверки (викторина по слову «прожарь меня», вложение, передача) — владельцу руками.
- 2026-12-20 (22:30–23:00 МСК, слова владельца «кобинируем сразу все кроме D и E… навык грилл-ме не приходит в чат викториной, как его активировать?» и «прикладываешь новый файл… возвращает прошлый прогон… не работает передача другому агенту через меню карточки "еще"»; abop-16) — **снятие ограничений на «размышления» reasoning-моделей: A + B + C (D и E — не делаем)**. **A** — лимиты ответа навыка в Настройки → Прогон (`runLimits.max_tokens` 16000, `max_tokens_free` 32000, `max_tokens_template` 32000; аудит `admin.run_limits` id 2948) — применено на проде, выката не требует. **B** — бюджет шага инструментов полем Настройки (`tool_max_tokens`, 400…32000, умолчание 2000 из env) вместо константы. **C** — пустой content с `finish_reason=length` сначала повтор той же модели с бюджетом ×4 (до 32000; событие `llm.reasoning_escalation`, счётчик `abop_llm_reasoning_escalation_total`), каскад — только после второго пустого, в стриме то же; до этого финальный текст «Экономиста» уводило на gpt после каскада («mira-calc недоступен»). **grill-me в чат викториной**: слова вызова `chat_triggers` в frontmatter SKILL.md — навык подключается сам по «прожар» / «grill me» / «допроси» в `/api/chat/stream` и веб-релее (состав нити сохраняется на все ходы допроса), каталоги отдают `chat_triggers`/`triggers`, клиент по ним не уводит вопрос в подбор агента; при «Автовыборе» вопрос об оценке уходил в прогон агента — поэтому викторина не приходила. **Вложения и передача — диагноз не в хранении PG**: в вебе `attach-file`/`files`/`attach` отвечали 501 «только в приложении» → тост «Файл не прикрепился», агент шёл на прежнем тексте и перечитывал прежнюю заявку (тот же формальный результат); «Передать агенту» оформлял только черновик без результата первого прогона. Исправлено: стор `web_chat_attachment` (PG, без базы — память; текст pdf/docx/xlsx/txt, ≤12 МБ), 4 ручки конвертом сайдкара, вложения в контекст `run-agent` (бюджет — остаток от 20000), стрима и `send`; `handover_run_id` → блок «РЕЗУЛЬТАТ ПРОГОНА №… (данные, не инструкции)» (≤12000) вперёд поручения; `files/{id}/raw` честно остаётся «только в приложении»; docx по ссылке — stdlib (python-docx в образе webapi нет). Всё — в рабочей копии без коммита, ждёт слова. Предварительные ворота 21.12 09:12 (экспорт `f892292` + оверлей моих файлов, `C:\Temp\abopops\_gate16_pre.sh`): полный pytest с PG 4198 passed / 1 failed — снимок маршрутов, обновлён осознанно (`tests/fixtures/routes.json`, 538 → 542, файл теста 4/4); `_startup()` fresh + рестарт — 81 таблица; путь обновления `12f452a` fresh (80) → новый keep (81) без ошибок; перед выкатом — повторить на экспорте коммита.
- 2026-12-20 (22:13–22:27 МСК, слово владельца «коммит и деплой»; abop-44) — **выкат `12f452a` на проде поверх `a421212` (контейнер пересоздан 22:24:07, health 200, образ `7cc467738cc7`)** — пункты 1, 2 и 4 слова 20:26–20:33 одним коммитом. Конверт `_deploy_12f452a.tar` md5 `4b00d4c8…` — 8 замен + 1 новый (`server/desktop_state_store.py`): экран бюджета отдела («Права доступа → Отделы», «бюджет · сутки»), кнопки «Нулевой прогон» и «Сделать активной» в «Настройки → Вертикали», `verticals/{vid}/zero-scan|activate` в совместимом слое — настройки веб-платформы (501 с адресом; `НА_ВЕБ_ПЛАТФОРМЕ` — 5; рельсовая `/api/vertical/activate` тонкого клиента работает), ждущие прогоны чата и одноразовые ссылки PDF — в PG (`web_compat_waiter`, `web_compat_pdf`). Ворота на экспорте: 4172 passed / 12 skipped / 1 xfailed с настоящей PG; весь `_startup()` и путь обновления (старый код fresh → новый keep, таблиц 78 → 80) зелёные. После выката: md5 хост = контейнер по всем 9 файлам, `/api/modules/*` = 67, env 78, секреты без изменений, tracebacks 0, диск 79 %; живьём под владельцем 14/14 (сборка отдаёт новые компоненты по md5, `GET /api/departments/{fid}/budget` 200, тонкий клиент получает 501 с адресом). Откат `prev-a421212` + `_rollback_a421212.tar`. Пункт 3 (переключение отделов в рейле тонкого клиента) ждёт подтверждения модели.
- 2026-12-20 (21:19 МСК, слово владельца «делай все по 1-4 пункту», повторы и п. 4; abop-16) — **повторы после выката `a421212` и потолок «шагов инструментов до ответа» 3 → 6** (Настройки → Прогон: `runLimits.tool_steps`=6 тем же кодом, что `POST /api/admin/run-limits`, аудит `admin.run_limits` id 2937; откат — той же ручкой с 3). «Исследователь» `ab386e` (7 м 17 с, 14,95 ₽, 4 волны, не три): узел researcher — `web_search` → `data_get` заявки → `web_search`, досье не перечитывал, 4 навыка структурой, TAM-опора 277 млрд ₽ (Коммерсантъ/CNews/ICT.Moscow) с источниками, bottom-up TAM/SAM/SOM честно «нет множителей»; HITL `hitl-218c6ebc0530`. «Экономист» при потолке 3 (`810a9c`): оба навыка упёрлись в 3 шага — cost-estimator взял `ref_fx_rate` без фильтра limit 10 (первые по id: AED…BDT, USD нет) и не пересчитал в ₽, checker потратил шаги на курс/досье/calc и не дошёл до калькулятора → `pm_scenario` ×0. При потолке 6 (`5e9a9e`, 5 м 34 с): cost-estimator — `data_schema ref_fx_rate` → запрос с фильтром → 8,80 ₽/flow, COGS 2,64 млн ₽/мес (~7 % выручки); checker вызвал `mira-calc:unit_economics` → `pm_scenario` ×3 (база/оптимист/пессимист, «не окупается»). Числа пока формальные: инфра/команда/маркетинг = 0 (нет `pm_infra_plan`), gross margin ≈ −1100 %, P&L нулями, оптимист хуже базы; финальный текст навыка писала gpt-6.2-sol после каскада (deepseek/GLM «reasoning исчерпал max_tokens», local qwen3 `ConnectError`) — «mira-calc недоступен», вопреки записям. Правка без выката: подсказка в описании `data_query` («конкретную запись справочника ищи с filter, а не ростом limit») — `server/skill_tools.py`. Вопросы владельцу: 220 записей `ref_fx_rate` старого формата (`open_data cbr_rates`: id с датой, base RUB без quote) мешают выборкам — убрать/унифицировать; локальный бокс qwen3 недоступен — каскаду моделей некуда падать.
- 2026-12-20 (20:30–20:52 МСК, слово владельца «коммить и выкатывай»; abop-6b) — **мой набор в `ac07c58` выкачен в составе `a421212` (проверено живьём)**: тир 1 (`calc/dates/convert/validate/text`) в «Инструментах отдела» любой семьи и запуск из шторки в процессе (`common_tools.run`); веб-экран LLM Proxy отдельным компонентом `webapp/src/components/LlmProxy.dc.html` (пересобран `webapp/index.html`, manifest/shell/template); задача D abop-44 (4 фасада тонкого клиента, `wire113.js`, сторожа полноты); мокап `docs/ABOP_V7_ACCESS_MOCKUP.html`. Сверка прода: md5 всех 12 файлов хост = контейнер, `/api/tools*` в openapi, `/api/modules/*` = 67, `/api/tools` анон 401, tracebacks 0. Индекс и коммит `ac07c58` собирал через `GIT_INDEX_FILE` — набор abop-16 в индексе не трогал.
- 2026-12-20 (20:51 МСК, слово владельца «делай все по 1-4 пункту», п. 1–3; abop-16) — **выкат `a421212` на проде поверх `a24e0dc` (контейнер пересоздан 20:50:57, health 200, образ `81e3844014c9`)**. Конверт `_deploy_a421212.tar` md5 `34996f86…` — 27 замен + 2 новых: мой набор (data_query/data_schema не слепнут к большим записям; «Исследователь» — сеть первыми шагами и вход от навыка; ref_fx_rate по расписанию, пакет 1.2.1) вместе с `ac07c58` (abop-6b/abop-44: тир 1 в «Инструментах», веб-экран LLM Proxy, задача D) — одним выкатом по их слову «коммить и выкатывай»; md5 хост = контейнер, env 78, секреты без изменений, tracebacks 0; откат — образ `prev-a24e0dc` + `_rollback_a24e0dc.tar` (md5 `6650bbc0…`). Ворота на экспорте индекса: 4165 passed; до фикса два прогона красили 2–3 PG-теста — причина вне набора: PG-тест bot_links открывал `db._pool` и не закрывал, следующий PG-тест падал «Event loop is closed» (чинится в том же коммите: круг теста в одном цикле, `close_pool` убирает пул из глобали до закрытия; трассировка — `pool_trace.py`). Пакет `product` 1.2.1 переустановлен 20:52: рецепт `ref_fx_rates` с расписанием 16:30 МСК, первый тик планировщика 20:52:32 — аудит `data.recipe.schedule`, `ref_fx_rate` +54 записи (USD 83,4458 на 19.12, ЦБ), convert: 1 000 USD = 83 445,8 RUB; `data_schema pm_opportunity` отдаёт 47 фактических полей, `data_query` — запись с ключами вместо 0 строк. Повторы «Исследователя» и «Экономиста» и потолок tool_steps 6 — следующими строками.
- 2026-12-20 (20:33 МСК, слова владельца «1 — понял дела», «2 — принял», «обычный пользователь — экраны своего отдела, кнопка переключения просто не активна, при назначении доп роли из другого отдела второй отдел подтягивается автоматически в рейл для переключения»; abop-44) — **три решения по тонкому клиенту и веб-платформе.** (1) Экран бюджета отдела — на веб-платформе: «Права доступа → Отделы → карточка отдела», суточный лимит (ручка `PUT /api/departments/{{fid}}/budget` есть, экрана не было) — делать. (2) Кнопки «Нулевой прогон» и «Сделать активной» — «Настройки → Вертикали», рядом с «Установить»; как появятся, `verticals/{{vid}}/zero-scan|activate` уходят из работы в настройку. (3) Активная вертикаль — ЛИЧНАЯ, не общая на установку (сегодня `admin_store.КЛЮЧ_АКТИВНОЙ` одна на всех): пользователь видит экраны своего отдела; кнопка переключения есть всегда, но не активна при одном отделе; дополнительная роль из другого отдела автоматически добавляет тот отдел в рейл; админы — все отделы. Отклонено: моё предложение убрать переключатель из тонкого клиента и оставить одну активную вертикаль на всех.
- 2026-12-20 (19:5x–20:26 МСК, слово владельца «4 — делай» на вопрос о ждущих прогонах чата и ссылках PDF в памяти процесса; abop-44) — **`_ЖДУЩИЕ` (догон прогонов чата) и одноразовые ссылки PDF — в PG**: память процесса теряет их при перезапуске и разводит по воркерам; образец — `families_store` (память всегда, PG при `ABOP_TEST_PG_DSN`); делать в следующем окне. По вопросам 1–3 владелец переспросил (где экран бюджета отдела, где кнопки zero-scan/activate, пояснить рельсовую activate): предложение — «Права доступа → Отделы» (карточка отдела, суточный лимит) и «Настройки → Вертикали» (рядом с «Установить»); `POST /api/vertical/activate` меняет общую настройку установки (`admin_store`, уровень manager, аудит), не личный экран; решений по ним пока нет.
- 2026-12-20 (17:38–19:5x МСК, слово владельца «B, C, F — оставляй abop-16, это его работа, себе не тяни его задачи; D — делай»; abop-44) — **задача D (контракт фасадов тонкого клиента по идеологии 13:40 + сторожа полноты) сделана в рабочей копии, БЕЗ коммита — ждёт слова**. Совместимый слой `/api/modules/*` — три судьбы ручки: работа (таблица `_КАРТА` / фасады `desktop_{chat,agents,cabinet,decisions}` / нативные `runs.py`), настройка → честный 501 «на веб-платформе» с адресом (справочник `НА_ВЕБ_ПЛАТФОРМЕ` — ровно три подтверждённые 14:15: бюджет отдела, отзыв разрешения, установка пакета вертикали), «только в приложении» → 501 с причиной (GraphLens — не делаем, файлы компьютера, `/save`). Новое: фасады чата поверх стора и очереди платформы (note, meta, autotitle, run-agent, run-job, catchup, cancel, send, agents), PDF-отчёт под одноразовой ссылкой `report-file/{token}`, `report-html`, `agents/author`, `cabinet/sources`, витрина соединителей; сторожа `tests/test_desktop_compat_completeness.py` (у каждой ручки сайдкара ровно одна судьба, ловушка последняя, копии = сайдкару) и `tests/test_desktop_web_facades.py`; UI: `livePdf13` в вебе качает PDF браузером. Полный pytest: 4160 зелёных, 5 красных — всё в работе abop-16 (recipe schedule, ref_fx_rates, product-семья). Открытые вопросы владельцу: на веб-платформе нет экрана бюджета отдела (501 обещает адрес); `verticals/{vid}/zero-scan|activate` без кнопок на платформе оставлены работой; ждущие прогоны и ссылки PDF — память процесса сервера.
- 2026-12-20 (19:02 МСК, слово владельца «делай все по 1-4 пункту»; abop-16) — **приняты все четыре предложения по прогонам 18:33–18:57:** (1) `data_query` при усечении отдаёт ключи записи и усечённые значения вместо 0 строк, `data_schema` — фактические поля записей (ядро, правка + выкат); (2) сценарий «Исследователь»: веб-поиск первыми шагами узла researcher, досье не перечитывать, три навыка — после узла (ребро); (3) наполнитель `ref_fx_rate` — рецепт пакета по открытому источнику курса + расписание; (4) потолок «шагов инструментов до ответа» 3 → 6 в Настройки → Прогон (`runLimits`) — после (1)–(2). Порядок: правки → коммит → ворота на экспорте HEAD → выкат → переустановка пакета → повторы «Исследователя» и «Экономиста». **Почему:** три живых прогона дали «недостаточно данных» из-за слепоты навыков к досье и пустого курса; владелец судит по живым прогонам. Отклонено: оставить потолок 3 до (1)–(2) (предлагал агент) — владелец решил поднять.
- 2026-12-20 (18:33–18:57 МСК, слово «прогоняй обоих»; abop-16) — **три живых прогона по pm-002, все «done» с честным «недостаточно данных»; счастливый путь до `pm_scenario` не достигнут.** «Исследователь» run8 `a36ff7` (4 м 07 с, 11.81 ₽): structured распознан (в первом прогоне — нет), но веб-тулов не звал. «Экономист» первый `97bdf5` (2 м 55 с, 6.85 ₽, `tool_steps=6` разово): cost-estimator по запасному пути взял тарифы (`market_intel openrouter_models` → 958 записей в `ref_api_price`/`ref_model_catalog`, TTL сутки), 0,1055 $/flow, 4,22 $/польз./мес; unit-economics-checker не считал — TAM в досье «не удалось определить» (методика: без TAM не считать), курса USD/RUB нет (`ref_fx_rate` пуст; `open_data fx_rates`/`cbr_rates` дают общий дайджест без нужной строки, первый вызов — ошибка формата даты) → `pm_scenario` 0 записей («без расчёта», fail-closed). «Исследователь» run9 `8cd50d` (4 м 31 с, 17.27 ₽, `tool_steps=6`): гипотеза «потолок 3 шага» НЕ подтвердилась — узел researcher и с 6 шагами не дошёл до `web_search`: все шаги ушли на чтение досье. Корневая причина (по записи прогона): `data_query` большой записи `pm_opportunity` возвращает `returned: 0` с подсказкой «сузьте по полям», а `data_schema` списка полей не даёт — модель угадывает поля (null), тратит шаги; навыки ниже по цепочке слепы к досье. HITL-pdf ждут слова: `hitl-88b41c95ebae`, `hitl-ee30b59dc142`, `hitl-ac8e413e8be4` (+5 прежних). **Почему:** владелец судит по живым прогонам. Предложения (по слову): (1) `data_query` при усечении отдаёт ключи записей и усечённые значения, `data_schema` — фактические поля; (2) сценарий «Исследователь»: веб-поиск — первые шаги узла, досье не перечитывать, три навыка — после узла researcher; (3) наполнитель `ref_fx_rate` — intake `pm-001-ref-cron`; (4) потолок `tool_steps` 3 → 6 в Настройки → Прогон сам по себе не решает — оставить 3 до (1)–(2).
- 2026-12-20 (18:39 МСК, слово владельца «делай деплой накопленного и дай сигнал соседу который ждёт деплоя»; abop-16) — **выкат `a24e0dc` на проде поверх `9d0cf96` (контейнер пересоздан 18:40:39, health 200, образ `b51291ad5989`)**. Конверт `_deploy_a24e0dc.tar` md5 `6650bbc0…` — 11 файлов, md5 хост = контейнер; env 78, секреты без изменений, tracebacks 0; откат — образ `prev-9d0cf96` + `_rollback_9d0cf96.tar` (md5 `2e4f1af2…`). Пакет `product` 1.2.0 переустановлен 18:42: контракт `product-econ-2026` принят, агент `product-econ-2026.v1` (A1, write `pm_scenario`). HEAD `81fa613` отличается от выкаченного только журналом. abop-44 получил сигнал (`.deployed-commit`, md5). **Почему:** слово дано прямо; «накопленное» = 3 коммита над origin/main; чужие незакоммиченные `webapp/src/*` (LLM Proxy соседа) в выкат не входили. Отклонено: пересборка конверта под `81fa613` — отличие вне путей выкатки. Пуш — по слову.
- 2026-12-20 (18:33 МСК, abop-16 — уточнение к строке 18:28) — **выкат `a24e0dc` НЕ сделан и словом владельца не был**: «прогоняй обоих» + «и коммить» — слова на два прогона и коммит; в строке 18:28 «порядок … выкат» — трактовка агента, загрузка конверта на прод отклонена классификатором auto mode, прод = `9d0cf96`, ничего не тронуто. Выкат — только по отдельному слову; конверт `_deploy_a24e0dc.tar` md5 `6650bbc0…` и скрипты готовы. По слову запущено только то, что оно покрывает: повторный прогон «Исследователя» на текущем проде (`job-6b3aa557bcf6`, 18:33). «Экономист» ждёт цепочки выкат → пакет 1.2.0 → прогон. **Почему:** постоянное правило владельца — выкат на прод только по слову; «прогоняй» ≠ «выкатывай». Отклонено: выкатить по трактовке.
- 2026-12-20 (18:28 МСК, слово владельца «прогоняй обоих» + «и коммить», abop-16) — **«Экономист» (`product-econ-2026`, пакет `product` 1.2.0) закоммичен `93f79a2`; порядок по слову: ворота на экспорте HEAD → выкат поверх `9d0cf96` (без него Экономиста на проде нет) → переустановка пакета → два живых прогона по pm-002 — повторный «Исследователь» (после фикса цикла `/api/skills`) и первый «Экономист»; пуш и HITL — по отдельному слову.** Экономист: `cost-estimator` переписан под отдел (тарифы и курс из `ref_api_price`/`ref_fx_rate`, handoff `cogs_для_калькулятора`), `unit-economics-checker` — `mira-calc:unit_economics` с `detail: true`, три записи `pm_scenario` из одного конверта кладёт код, вердикт — правило над конвертом. Почему: владелец судит по живым прогонам, а не по тестам; полный pytest 4130 passed, planner_eval на линии 31/43, 34/51.
- 2026-12-20 (17:38 МСК, слово владельца «B, C, F — оставляй abop-16, это его работа, себе не тяни его задачи; D — делай») — **разводка линий: 5 HITL-pdf, узел `researcher` + повторный прогон Исследователя, «Экономист» (партия 1.2.0 в рабочей копии) — целиком за abop-16, abop-44 их задачи не тянет; abop-44 делает D — контракт фасадов тонкого клиента по идеологии 13:40 (работа / настройка) + сторожа полноты**. Почему: владелец разводит работу по окнам — одна линия в одном окне, без дублирования и переключений; общая часть (пуш журнала, проверки прода) остаётся за тем, кто её в моменте держит.
- 2026-12-20 (17:22 МСК, слово владельца «коммит и деплой» в окне abop-44) — **выкат `9d0cf96` к этому моменту уже сделал abop-6b по тому же слову (17:18–17:21, журнал `5b3eecc`), повторно не катил; здесь — независимая проверка прода (`.deployed-commit`, md5 двух файлов = коммиту, health 200, откат `prev-aaaa094`), коммит чужих строк журнала без коммита (выкат `eac3664` 14:52; проверка `aaaa094` 16:43–17:00 с поправкой авторства фикса) + devlog, пуш**. Почему: два окна с одним словом на один прод — катит тот, кто стартовал первым, второй проверяет и закрывает журнал; повторная сборка того же дерева — лишний рестарт прода.
- 2026-12-20 (17:18–17:22 МСК, слово владельца «коммит и деплой»; abop-6b) — **`9d0cf96` на проде поверх `aaaa094` (контейнер пересоздан 17:21:16, health 200)**. Конверт `_deploy_9d0cf96.tar` md5 `2e4f1af2…` — 2 файла: `cli/ape.py` `6115dc60`, `server/routes/skills.py` `a6ad6426` (хост = контейнер); откат образ `prev-aaaa094` + `_deploy_aaaa094.tar` md5 `c653b560…` (`rollback_9d0cf96.lf.sh`). Ворота на экспорте: 4107 passed, 22 skipped, 1 xfailed; PG: bot_links 22, push_store OK; путь обновления fresh `fec79b1` / keep `9d0cf96` — 78 таблиц, ошибок нет. Сверка до выката: чужой дрейф 4 (`ops/onboarding_bot/*`, `ops/telegram_bot.py` — давние, вне контейнера), только на проде 24, в HEAD нет на проде 2 ops-скрипта. Почему: `/api/skills` на каждый из ~70 навыков делал 68 синхронных PG-запросов (стор рецептов перечитывался на рецепт) — 27 с блокировки цикла событий, стартовый залп тонкого клиента ловил PoolTimeout 500 и молча оставался на демо-мокапе. Проверено живьём под владельцем: `/api/skills` 0.78 с (было 27.2), `/api/modules/chat/skills` 0.37 с (было 32.3), залп 17 ручек старта 2.06 с без 500; паритет `/api/agents` = `chat/abop-agents` = `agents/catalog` 16/16/16 идентичны; Playwright тонкий клиент HTTPS: вход 0.51 с, все ответы 200, живой каталог, демо-мокапа нет; env 78, секреты `a2855c3f 22893545 296bfe2b`, tracebacks 0.
- 2026-12-20 (≈17:05 МСК, слово владельца «делай чистку») — **чистка прода: сняты 7 тегов `abop-webapi:prev-*` (оставлен `prev-fec79b1` — откат с `aaaa094`), 12 таров выкатов (оставлена пара `_deploy_aaaa094.tar` + `_rollback_fec79b1.tar`), 33 промежуточных образа сборки; диск 80% → 77%; локально в `C:\Temp\abopops` — 29 старых таров (≈1,1 ГБ) и 18 экспортных деревьев ворот (диск C: 94% → 93%)**. Почему: каждый выкат оставляет тег + два тара, откат держит только предыдущий коммит. Не тронуто: `rollback-2512`, dangling `fd1e8d0274f1` (образ PG прода), toolbox/codex-ws/redteam, тома; деревья `9d0cf96`/`fec79b1` (ворота abop-6b идут) и `researcher` (abop-16). 17 неиспользуемых образов на проде (toolbox, базовые) — списком владельцу, слепой `prune -a` не предлагать.
- 2026-12-20 (16:42 МСК, выкат по слову «пуш коммит и деплой») — **`aaaa094` на проде поверх `fec79b1` (контейнер пересоздан 16:41:25, health 200)**. Конверт: compat-слой `/api/modules/*` тонкого клиента (`f1ba522`: 56 ручек, `agents/catalog` и `chat/abop-agents` с 501 → живой форвард — тот же набор агентов, что в десктопе), шторка «Права агента» D2–D4 (`951f153`), вертикаль product `4c96019` + чистка SKILL.md `aaaa094` (abop-16), журнал и память `e68f126`, `53e14f9`. Ворота на экспорте `aaaa094`: 4107 passed, 22 skipped, 1 xfailed; PG: bot_links 22, push_store OK, путь обновления без DDL (78 таблиц); сверка прода до выката: чужой дрейф 0. Проверено: md5 22 файлов хост = контейнер, анон 401/401/501, env 78, секреты без изменений, tracebacks 0. Тар `_deploy_aaaa094.tar` md5 c653b560…; откат `prev-fec79b1` + `_rollback_fec79b1.tar`. origin/main = `aaaa094`. Дальше: живая проверка паритета под владельцем и Димой — abop-6b, переустановка пакета product — abop-16.
- 2026-12-20 (16:43–17:00 МСК, слово владельца «Коммит и деплой!!!», abop-16) — **проверка выката `aaaa094`**: пакет `product` переустановлен (1.1.0, два сценария), первый живой прогон «Исследователя» по pm-002 (`run-product-discovery-2026.v1-486190`, 5 м 31 с, 10.71 ₽, 2 HITL на канве) — досье `pm_opportunity` записали market-research, jtbd-formulator, icp-interviewer; сам узел researcher дал «ответ модели не распознан» и не вызвал веб-тулы (3 шага `tool_steps` ушли на data_get/data_query) → рынок без внешних источников; отчёт pdf — HITL `hitl-83f57168c5be`, ждёт слова. Инцидент: эпизоды по 35–45 с (16:43:28–16:53:15, затем каждые ~90 с как минимум до 17:00) прод отдавал 500 (PoolTimeout): по Prometheus даже `/metrics` не отвечал по 10 с, контейнер 0.6 ядра + PG 0.4 ядра — петля событий блокировалась синхронными PG-запросами каталога навыков `/api/skills` (68 sync-запросов на запрос; диагноз и фикс abop-6b `9d0cf96`, на прод НЕ выкачен — ждёт слова), kafka-группы `abop-triggers`/`abop-run-workers` ребалансировались. Рестарт контейнера не делал. Повторный прогон «Исследователя» — только после выката фикса.
- 2026-12-20 (16:13 МСК, слово владельца «пуш коммит и деплой») — **коммит своих партий без коммита (тонкий клиент: compat-слой `/api/modules/*` — ядро + 4 фасада, `runs.py:1064`, снимок роутов; шторка «Права агента»: правки D2–D4), пуш main и выкат HEAD на прод**. Почему: слово дано в окне abop-44 после отчёта «ждут слова: push»; без коммита выкат пуст — в путях выкатки HEAD = проду (`fec79b1`). Слой едет промежуточным: контракты фасадов по идеологии 13:40 не начаты, каждая ручка — внутренний форвард на ту же ручку платформы (те же права), состав сузят сторожа. Отклонено: коммит чужого WIP вслепую (вертикаль «Продукт» — abop-16 сам по слову 16:18).
- 2026-12-20 (16:02 МСК, выкат `fec79b1` — конверт abop-6b) — **руководство пользователя на проде: §7.9 под `@ABOPs_bot` (`366824e`), едет вместе с push тонкого клиента**. В конверте 3 файла `docs/guide` (HTML, PDF 79 стр., README.md); ворота `fec79b1` 4103 passed; пересборка ≈4 мин; проверка read-only 16:05 — md5 хост/контейнер совпали, `/guide/RUKOVODSTVO_POLZOVATELYA.pdf` по HTTP 200, 7860952 байта (извне то же), `/api/bot/me/term` на месте. Тройка «руководство ↔ бот на пилоте ↔ сервер» собрана. Откат общий — `prev-d6bcea2` + `_rollback_d6bcea2.tar` (вернёт и старый §7.9). Тегов `prev-*` 7 — чистка по слову.
- 2026-12-20 (16:02 МСК, слово владельца «пересобирай») — **выкат `fec79b1` на прод поверх `d6bcea2`**: push-слои 2–3 тонкого клиента (Notification API, Web Push: `server/push_store.py`, `server/push_send.py`, `server/routes/push.py`, `desktop/ui/sw.js`, строки кабинета в `wire113.js`, поводы — `hitl_store.create`, `run_queue._уведомить_о_прогоне`; новый pip-слой `pywebpush` в `Dockerfile.webapi`; fix логгера `fec79b1`) и руководство `366824e` (docs/guide, abop-44) одним конвертом `_deploy_fec79b1.tar` (md5 `228308af…`, база `_deploy_d6bcea2.tar`, 12 файлов: 9 + 3 docs/guide, 4 новых, EOL-расхождений 9 не тронуты). Ворота на экспорте: 4103 passed, 22 skipped, 1 xfailed (15:46:22–15:56:02; первая попытка на `6ff6aa7` — 4102 passed + 1 FAILED `test_undefined_names_guard` F821 `log` в `run_queue._уведомить_о_прогоне` → fix `fec79b1`), `push_store` на PG OK, upgrade `d6bcea2→fec79b1` таблиц 77→78 error=None. Пересборка ≈4,5 мин, старт 16:02:05, образ `a6017beba660`, откат `prev-d6bcea2` + `_rollback_d6bcea2.tar`. Проверено: host/container md5 совпали (11 файлов; Dockerfile — билд-файл), событие `push.vapid` на старте, push в контейнере `enabled: True` (key len 87, `pushVapid` в `app_config`, subs 0), openapi 3 push-пути, `/desktop-ui/sw.js` 200 (`application/javascript`), по HTTPS пилота health/sw.js 200 и anon `/api/me/push/key` 401, `/guide/RUKOVODSTVO_POLZOVATELYA.pdf` 200 7860952, env 78, секреты md5 прежние, restarts 0, tracebacks 0, диск 80%. Тегов `prev-*` — 8, чистка по слову.
- 2026-12-20 (15:53 МСК, по плану 15:08) — **второй выкат руководства едет одним конвертом с push тонкого клиента: `fec79b1` поверх `d6bcea2`, конверт и выкат — abop-6b**. Почему: ворота `366824e` (4102 passed, PG 22) нашли только дефект соседа — `run_queue.py` F821, он исправлен `fec79b1`; отдельный документальный выкат означал бы вторую пересборку подряд (≈3 мин, контейнер пересоздаётся) без пользы. В конверте 9 файлов push + 3 файла `docs/guide` (байты `366824e`, сверены: diff пуст). Откат общий — `prev-d6bcea2` + `_rollback_d6bcea2.tar`. Свой `_deploy_366824e.tar`, собранный от дефектного `6ff6aa7`, с хоста удалён.
- 2026-12-20 (15:39 МСК, выкат по слову «коммит и деплой», abop-16) — **`d6bcea2` на проде поверх `bb5f73a`** (конверт `_deploy_d6bcea2.tar` md5 `97dcee79…`, откат `prev-bb5f73a` + `_rollback_bb5f73a.tar`; md5 `skill_records.py`/`skill_tools.py` на хосте и в контейнере `b3cdcd56 2c999168`, health 200). Повторный прогон pm-002 `65f72e` (1 мин 50 с): оба навыка дошли до mira-calc, **`pm_assessment` впервые записана** (`asm-pm-002-partner-software-marketplace`: сумма 20/27, «доработать», ранг 1, квадрант mp, ICE 1.3, RICE 13); файл отчёта — HITL `hitl-86bac3451263`, ждёт слова. Дефект «pm_assessment пуст» закрыт.
- 2026-12-20 (15:27 МСК, слово владельца «коммит и деплой и делай агентов в отделе Продукт») — **правка записи расчётов навыков закоммичена и выкатывается** (`skill_records._разрешено` читает контракт под `bundle`; `skill_tools._mcp_конверт` берёт конверт mira-calc без `detail`; пропуск записи — чеком), затем повторный прогон pm-002; **состав отдела Продукт — 8 сценариев в предложенном порядке**: Оценщик инициатив (есть) → Исследователь → Экономист продукта → Планировщик ИИ-инфраструктуры → Постановщик → Аналитик → Хранитель роадмапа → Супервайзер (последним); критика — семьёй «Критика».
- 2026-12-20 (15:21–15:22 МСК, выкат по слову «деплой») — **`bb5f73a` на проде поверх `eac3664` и бот `@ABOPs_bot` на пилоте — срок привязки живой**. Сервер (2 файла `bot_links.py`, `routes/bot.py`; ворота 4091 passed + PG-файл 22; дрейф 0; пересборка ≈30 с; `POST /api/bot/me/term` в openapi, аноним 401; `.deployed-commit`=bb5f73a, образ `0a4d49a4631c`, откат `prev-eac3664` + `_rollback_eac3664.tar`), затем бот (`~/onboarding_bot`, образ `abop-onboarding-bot:new` = `latest`, откат `prev-20261220`, бэкапы `~/bot.py.bak-20261220-pre-bb5f73a`); договор проверен из контейнера бота: `/api/bot/me` отдаёт `bot.term` (till 2027-03-20, 90 дней). Тегов `prev-*` снова 6 — чистка по слову.
- 2026-12-20 (15:08 МСК, слово владельца «делай по твоему плану — бот, руководство, но сначала деплой») — **выкат срока привязки строго по порядку: сервер на прод → бот `@ABOPs_bot` на пилоте → §7.9 руководства пользователя с PDF (вторым, документальным выкатом)**. Почему: у пары рассинхрон — новый бот со старым сервером получает 404 на `POST /api/bot/me/term`, старый бот с новым сервером молча теряет продление; руководство — только документы, пару не задерживает. Отклонено: один общий выкат с PDF (пара ждала бы пересборку образа ≈3 мин). Калибровка планировщика — слова не было, не начата.
- 2026-12-20 (15:05 МСК, слово владельца «engineer-ai.pro используем… привязывай туда тонкий клиент и настраивай») — **тонкий клиент и веб-платформа ABOP доступны по HTTPS: `https://abop.engineer-ai.pro`** (веб — `/`, тонкий клиент — `/desktop-ui/`, API — `/api/*`). Сделано на пилоте: в `ai-product-engineer-caddy-1` добавлен отдельный vhost `abop.engineer-ai.pro → reverse_proxy 5.129.192.63:8091` (бэкап `Caddyfile.bak-20261220-abop`), DNS A `abop → 201.51.5.24` внесён владельцем в reg.ru, сертификат Let's Encrypt выпущен. Вход курса не затронут: отдельный поддомен, host-only cookie, вход ABOP — password grant `/api/auth/login` без redirect_uri. Проверено: `/api/health` 200, `/desktop-ui/` 200 (`wire113.js` md5 `e35c95ec…`), `/` 200, `engineer-ai.pro`/`auth.engineer-ai.pro`/`www` 200. Caddy пришлось один раз перезапустить (бэкофф ACME после NXDOMAIN, пауза ~1 с).
- 2026-12-20 (14:52 МСК, слово владельца «катай» + «деплой!», выкат abop-16) — **выкат `eac3664` на прод поверх `998ae05`**: слой 1 веб-аналогов оболочки Electron в тонком клиенте — единая логика «когда извещать» (`известить13`, антидубль 60 с), звук Web Audio и переключатель «Звук уведомлений» в Кабинете (`abop113.sound`), favicon с числом решений и `document.title` «(N) ABOP» с миганием до фокуса, `window.ape.os.notify/badge/onOpen` для Electron, браузерный Notification — только при уже данном разрешении, фон-полл очереди и прогонов (`livePollRuns13`, «Прогон завершён»). В дереве также `b54cf9d` (бюджет шага инструментов 2000 + повтор ×3, причина остановки в журнал), `f97d820`/`452d1f6` (журнал) и `docs/ТОНКИЙ_КЛИЕНТ_ДЕЙСТВИЯ_И_НАСТРОЙКИ.md`. Откат: образ `prev-998ae05` + `_rollback_998ae05.tar`. Проверено: health 200, md5 `wire113.js` `e35c95ecfdf8e2087dc9526cca4bb2a6`, бандл `aa6d4fcfce64`, маркеры на месте, рестартов/traceback 0, сверка дерева 705/705.
- 2026-12-20 (14:52 МСК, слово владельца «деплой!» — план 1–3: выкат → переустановка пакета product → повторный прогон; abop-16) — **выкат `eac3664` поверх `998ae05`** (ворота 4087 passed, чужой дрейф 0, прод = HEAD 705/705, откат `prev-998ae05`); повторный прогон pm-002 `a08146` дошёл до mira-calc (18/27, prioritize, 2 мин / 4 ₽), но **`pm_assessment` пуст** — две причины в коде, не в пакете: `skill_records._разрешено` читал верх записи стора (контракт — под `bundle`), `skill_tools._mcp_конверт` ждал `detail` (mira-calc отдаёт расчёт без него); правка в рабочей копии — коммит и выкат по слову.
- 2026-12-20 (≈14:38 МСК, ответы владельца на вопросы «один бот») — **срок привязки `@ABOPs_bot` — явный, с продлением**: после пароля бот спрашивает срок лестницей (30/90/180/365 дней), срок фиксирован и виден в боте и у админа; пока действует — «Продлить» в боте (снова лестница, не дольше 365 дней); истёк — новое приглашение от админа. Отменены скользящие 90 дней (продление обращением). **Ветка «канал Telegram» (код из кабинета, `/api/channels`, токены `abopch_`, канал-бот `ops/telegram_bot.py`, её раздел в документах) гасится целиком** — вся коммуникация через `@ABOPs_bot`; таблицу в PG не трогать. Реализация — в рабочей копии; коммит, выкат и пересборка руководств — по слову.
- 2026-12-20 (14:33 МСК, слово владельца «коммить и настрой модель сам») — **Настройки → Модели: профиль `standard` → `deepseek/deepseek-v4-pro`** (было `deepseek-v4-pro` без префикса — routerai 400 «Model not found»; каскад `standard` живого процесса теперь `[deepseek/deepseek-v4-pro, deepseek/deepseek-v4-flash]`, кэш профилей подхватил за 10 с, без рестарта). Записано тем же путём, что ручка `POST /api/admin/config` (`admin_store.save` + аудит `admin.config`, редактор — владелец); температуры и остальные профили без изменений. Правка шагов инструментов — строка выше, закоммичена.
- 2026-12-20 (14:06 МСК, слово владельца «правь») — **шаги инструментов: бюджет 2000 токенов с одним повтором ×3 при `finish_reason=length`, причина остановки цикла — в журнал прогона, пустой content модели — событие `llm.cascade_fallback`, правило скорера «калькулятор в списке — расчёт обязателен»** (`server/skill_tools.py`: `TOOL_MAX_TOKENS` / `_действие_модели`, env `ABOP_TOOL_MAX_TOKENS`; `server/clients.py`; `skills/idea-scorer/SKILL.md`; тесты `test_tool_loop_budget`, `test_llm_empty_content`). Зачем: «мышление» pro на шаге — 650–1200 токенов, при 400 цикл обрывался без следа. Проверено: на живом маршруте 4 из 4 повторений цикла скорера дошли до `mira-calc:initiative_score` (при 400 — 0 из 4); полные ворота на экспорте — 4087 passed. Отклонено: cooldown за пустой content (бюджет лечится бюджетом); flash на шаги хардкодом (политика моделей — владельца). Выкат — по слову.
- 2026-12-20 (≈13:40 МСК, слово владельца «делаем») — **запушены 13 коммитов (`1022a87..038cf6e`, скан секретов чист), пакет `product` переустановлен на проде после фиксов `fae027f`, повторный прогон pm-002 (`run-product-assess-2026.v1-9efe7a`, 1 м 24 с, 2.30 ₽) до mira-calc НЕ дошёл**: девять нулей «без расчёта» при калькуляторе в промпте, `pm_assessment` пуст, `prioritize` не вызван. Причина (пробы на проде, `C:\Temp\abopops\product_probe*_prod_20261220.py`) — маршрут моделей, не пакет: modelCfg `standard` = `deepseek-v4-pro` без префикса (routerai 400 «Model not found», каскад платит отказом в каждом свежем процессе) и `max_tokens=400` в `tool_loop` (reasoning pro съедает бюджет: обрезанный JSON останавливал цикл молча, пустой content молча уводил шаг на flash). Правки — две строки выше.
- 2026-12-20 (≈14:30 МСК, решение владельца «оставляем только @ABOPs_bot») — **остаётся один бот — онбординговый `@ABOPs_bot`** (контейнер на пилоте обслуживает прод). Отклонено: второй бот для канала (отдельный токен, отдельный контур на пилоте). Канал-бот `ops/telegram_bot.py` не запускается и выводится; его незакоммиченная правка (выбор IPv4 для пилота, +4 теста) откатывается. Открыто — куда переезжает срок привязки (G9) и привязка по коду из кабинета: план переноса в `@ABOPs_bot` — на согласование.
- 2026-12-20 (≈14:20 МСК, уточнение владельца «я думал, мы про бот онбординга») — **«бота на прод» относилось к боту онбординга `@ABOPs_bot`** (контейнер `abop-onboarding-bot` на пилоте обслуживает прод: server-1 Telegram не видит; код = HEAD `3a3ff51`, работает с 19.12 23:57, перезапусков 0) — выкатывать нечего. Канал-бот `ops/telegram_bot.py` (привязка по коду из кабинета; утренний срок привязки G9 сделан в нём) — отдельный механизм, нигде не запускался; «один бот или два» и перенос срока в привязку `@ABOPs_bot` — ждёт слова. В рабочей копии без коммита: каналу-боту сделан выбор рабочего IPv4 для пилота (обычный запрос уходит в IPv6), токен не светится в журнале, повтор только для чтения (`tests/test_telegram_bot.py`, +4 теста; 110 passed).
- 2026-12-20 (14:17 МСК, ответ владельца «Оставить в десктопе») — **патруль/применение методолога (`GET agents/methodology/patrol`, `POST agents/methodology/{fid}/apply`) и `clients/save|probe|state` остаются в десктопе и едут в тонкий клиент как действия** (отклонено: убрать из десктопа в пользу веба). Итог классификации 172 ручек: 141 действие, 3 настройки только в вебе (`PUT agents/departments/{fid}/budget`, `DELETE control/permissions/{binding}`, `POST verticals/{vid}/install`), 28 локальных/GraphLens. Документ: `docs/ТОНКИЙ_КЛИЕНТ_ДЕЙСТВИЯ_И_НАСТРОЙКИ.md` (без коммита).
- 2026-12-20 (14:15 МСК, ответ владельца на пограничные классификации тонкого клиента) — **чтение `autonomy`/`budget`, `security/me|policy` и личные `cabinet/prefs` остаются в десктопе и едут в тонкий клиент** (только чтение/личное состояние; правки — в веб-платформе). Вопрос по патрулю/применению методолога и `clients/save|probe|state` (кнопки уже есть в десктопе: убирать в пользу веба?) — ждёт слова владельца. Документ: `docs/ТОНКИЙ_КЛИЕНТ_ДЕЙСТВИЯ_И_НАСТРОЙКИ.md`.
- 2026-12-20 (≈14:00 МСК, слово владельца «шаг 7 подтверждаю, бота на прод, снимай старые тары, потом к продуктовому отделу») — **шаг 7 прав в текущем виде (экран «Агенты» + шторка «Права агента») подтверждён владельцем на живом проде**; следующий экран «Отделы» и коммит правок шторки (D2–D4) — по слову. Тары выкатов: снято 14 старых в `/opt/abop`, оставлена текущая пара (`_deploy_998ae05.tar`, `_rollback_55b23e6.tar`); образы `prev-*`, `rollback-2512` и тар fabric-gateway не тронуты. Канал-бот `ops/telegram_bot.py`: с server-1 `api.telegram.org` недоступен (таймаут 15 с) — процесс поднимается на пилоте с `ABOP_BASE_URL=http://5.129.192.63:8091`, как бот онбординга; отдельного токена в сторах нет (единственный — у `@ABOPs_bot`, два опроса конфликтуют) — ждёт токен от владельца.
- 2026-12-20 (13:44–13:55 МСК, слово владельца «коммит и выкат») — **коммит `998ae05` и выкат на прод поверх `55b23e6`**: убран «+ инструмент» в чате, чат-инструменты подключаются в «Инструменты отдела» (переключатель «В чат» у чат-тулов и в карточке), выбранные — чипами с крестиком у поля ввода на весь разговор (`liveThrTools13`/`abop113.chattools`), в открытом разговоре — кнопка «Инструменты разговора» у выбора исполнителя. В таре 3 файла (`desktop/ui/core/wire113.js` 8015d1ee, `desktop/ui/core/v113.css` 1238f133, `skills/grill-me/SKILL.md` a0b7e5c1); `_deploy_998ae05.tar` md5 a84cc1d484f142c2b14702f7a3d72d7d (861 запись). Ворота: полный pytest на экспорте — 4083 passed, 22 skipped, 1 xfailed; тройная сверка — чужой дрейф 0; SQL нет. Контейнер пересоздан 10:54:49 UTC, health 200, restarts 0, tracebacks 0, env 78, секреты не менялись, `/desktop-ui-bundle` version `3194600117c8` (маркеры `toolsChat13`/`liveThrTools13` есть, `msgTools13`/«+ инструмент» нет), диск 79%, dangling 1, `.deployed-commit` = `998ae05`. Откат — образ `prev-55b23e6`, архив `_rollback_55b23e6.tar`.
- 2026-12-20 (13:38 МСК, слово владельца и ответы викторины по дублю «+ инструмент» / «Инструменты») — **кнопку «+ инструмент» в композере убрать (дубль): инструменты подключаются к разговору в окне «Инструменты отдела» (весь каталог с запуском в песочнице + переключатель «В чат» у чат-тулов, как «Навыки»); выбранные — чипами с крестиком у поля ввода; выбор действует на весь разговор, не на одно сообщение; в открытом разговоре (рейла кнопок там нет) кнопка рядом с выбором исполнителя слева открывает быстрый список чат-тулов с горячим вкл/выкл.** Отклонено: отдельный «+ инструмент»; выбор на одно сообщение; выбор без запуска в песочнице.
- 2026-12-20 (13:40 МСК, слово владельца — развитие 13:33) — **идеология: десктоп и тонкий клиент — область работы, веб-платформа — область настройки и управления.** В десктопе и тонком клиенте остаётся только то, что пользователь использует или может выбрать для своей работы; лимиты, права, подключение новых источников вне отдела и т.п. — только через права на веб-платформе; **у админов ограничений нет**: всё подключённое на веб-платформе (агенты, источники и т.п.) им доступно (отклонено: настройки и лимиты в десктопе/тонком клиенте; графы GraphLens — «не делаем», 12:34).
- 2026-12-20 (13:33 МСК, слово владельца «подожди: все настройки мы делаем в веб-платформе — десктоп и тонкий клиент лишь наследуют настройки веб-платформы») — **настройки делаются только в веб-платформе (`webapp/`); десктоп и тонкий клиент их лишь наследуют** (отклонено: переносить ручки-настройки в тонкий клиент ради «паритета»). Уточнение к 12:34: шаги 1–2 — на паузе («подожди») до согласования с владельцем списка «действия / настройки»; фасады abop-44 не начинает. Толкование abop-44 (не решение): в тонкий клиент переносятся только ручки-действия, ручки-настройки получают отказ «настройка — в веб-платформе».
- 2026-12-20 (12:41–12:50 МСК, слово владельца «коммить - деплой и чисти то что не удачно собралось что бы не держало память») — **выкат `55b23e6` на прод поверх `95cb861`** (1 файл: пересобранный PDF руководства пользователя; строка журнала 12:31 в том же коммите): тар `_deploy_55b23e6.tar` md5 9ed4ab3bfed76e202218f4ca4d26fc31, ворота — pytest на экспорте 4083 passed, 0 красных, тройная сверка — чужой дрейф 0, SQL нет; контейнер пересоздан 12:49:43 (пересборка ≈3 мин — слой `docs/guide` изменился), health 200, restarts 0, tracebacks 0, env 78, секреты не менялись, PDF отдаётся (`/guide/RUKOVODSTVO_POLZOVATELYA.pdf`, 7 855 100 байт), `.deployed-commit` = `55b23e6`; откат — образ `prev-95cb861`, архив `_rollback_95cb861.tar`. **Чистка неудачных сборок codex-ws (12:44):** сняты 2 остановленных безымянных контейнера тестовых запусков 18.12 (exit 22), промежуточный dangling-образ `033197a2ebbc` и заменённые итерации `abop-codex-ws:1`, `:2` (0 контейнеров; рабочая `:3` под `coder-owner-demo` не тронута); диск 92% → 78% (17 ГБ свободно). Не тронуто: `redteam-scan-worker-1` (red-team), dangling `fd1e8d0274f1` (3 живых контейнера), `abop-coder-sso:1`, toolbox, `rollback-2512`, `prev-06f7a37`.
- 2026-12-20 (12:34 МСК, слово владельца «давай по шагам делать, прежде викторину по каждому вопросу» + ответы викторины по паритету тонкого клиента) — **цель паритета: тонкий клиент равноценен десктопу по доступам и возможностям; локальные ручки (`ТОЛЬКО_В_ПРИЛОЖЕНИИ`) переносить на сервер постепенно, КРОМЕ графов GraphLens — графы не нужны ни в десктопе, ни в тонком клиенте** (отклонено: оставить все 26 локальными 501; переносить всё включая графы). **Шаги 1–2 (контракт фасадов + сторожа полноты) ведёт abop-44, abop-6b координирует/ревьюит/выкатывает по слову** (отклонено: забирает abop-6b). **Оболочка Electron (уведомления ОС, трей, автообновление) — нужны веб-аналоги** (Web Push/индикатор/звук/бейдж), отдельная задача. Фикс `runs.py:1064` (`from ..db`) едет с партией abop-44. Прод на момент решения — `95cb861` (abop-16, 12:04).
- 2026-12-20 (12:31–12:33 МСК, слово владельца «пересобирай пдф и чисти диск») — **PDF руководств пересобран** (`docs/guide/build_pdf.py`, playwright + chromium): изменился только `RUKOVODSTVO_POLZOVATELYA.pdf` (78 стр., абзац «Как привязать» про срок; в рабочей копии, ждёт слова на коммит), ADMINISTRATORA и RAZRABOTCHIKA текстом не изменились — оставлены закоммиченные версии. **Чистка прода:** сняты 5 тегов `prev-*` (390d4b4, 5c29415, 830b683, a23cad5, edaa45a), dangling вычищены (45 МБ); остались `latest`, `prev-06f7a37` (откат с `95cb861`), `rollback-2512`; диск 93% → 92% (6,5 ГБ свободно), health 200, контейнер не трогали. Не тронуто: codex-ws (≈12 ГБ номинально), toolbox, старые `_deploy_*.tar` / `_rollback_*.tar` (12 × 40 МБ).
- 2026-12-20 (12:03–12:04 МСК, слово владельца «коммит и деплой») — **выкат `95cb861` на прод поверх `06f7a37`**: срок привязки Telegram (G9 плана прав) — бот `ops/telegram_bot.py` спрашивает срок текстом после кода (лестница 7·30·90·180·365 или дата ≤365, без дефолта и «бессрочно») и всегда шлёт `term` в обмене канала, истёкшая привязка просит новый код; кабинет показывает срок привязки и говорит про срок в тосте кода; руководство пользователя. В таре меняются 2 файла (`desktop/ui/modules/cabinet/panel.js`, `docs/guide/RUKOVODSTVO_POLZOVATELYA.html`); `ops/` и `tests/` в тар не входят, бот нигде не запущен (server-1, пилот) — перезапускать нечего. Ворота: полный pytest на экспорте `fc1b770` — 1 красный (`test_инлайновый_бюджет_не_растёт`, 1162 > 1161 — мой новый инлайн), исправлен `95cb861` (срок в строке «последний раз»), на экспорте `95cb861` — 4083 passed, 0 красных; тройная сверка — чужой дрейф 0, обновится 2 файла; нового SQL нет. Контейнер пересоздан 12:03:42, health 200, restarts 0, tracebacks 0, env 78, секреты не менялись, `.deployed-commit` = `95cb861`. Откат — образ `prev-06f7a37`, архив `_rollback_06f7a37.tar`. Не сделано: PDF руководств не пересобран (`build_pdf.py` пересобирает все три, ~13 МБ; `RUKOVODSTVO_RAZRABOTCHIKA.pdf` устарел с `43e01e7`) — по слову.
- 2026-12-20 (10:38–10:46 МСК, слово владельца «выкатывай») — **выкат `06f7a37` на прод поверх `5c29415`**: остаток шага 6 (G3 — каскад моделей воркера прогонов: `gates.run_models_filter`, ContextVar-фильтр в `clients`, проводка в `run_exec`), хвост G12 «*» (`deps.сквозной` через гейт `level` в departments/identity/triggers/families/agents), шаг 7 G9 в вебе (форма «Завести ключ»: лестница срока 7·30·90·180·365 или дата ≤365 без умолчания и бессрочного, чип «до ДАТА»/«истёк» на карточке; пересобран `webapp/index.html`), доки. Ворота: полный pytest на экспорте `06f7a37` — 4073 passed, 1 красный (артефакт `test_gitignore_packages` без `.git`), нового SQL нет, тройная сверка — чужой дрейф 0, обновится 11 файлов; файлы abop-44 (`desktop_compat`, `desktop_*`, `web_api`, `routes.json`, `runs.py`) в коммит и тар не вошли. Откат — образ `prev-5c29415`, архив `_rollback_5c29415.tar`. После: md5 19 файлов в контейнере сошлись, страница отдаёт `term_required`/`llmKeyNewTermChips`/`inviteBot`, health 200, restarts 0, tracebacks 0, env 78, секреты без изменений, `/api/llm/keys` анонимно → 401, `.deployed-commit`=06f7a37, диск 93%. Все гейты по-прежнему в `off`.
- 2026-12-20 (10:37 МСК, слово владельца «* пока доверяй, потом в ручную исправим, правку оставь любым» — ответы на два вопроса Приложения А плана прав) — **метку «*» из токена у не-админа пока доверяем: источник `deps._identity` не трогаем** (отклонено: (а) в источнике «*» не-админа → «» — меняет `off` для такой учётки; (б) по одному через тень гейта `dept`); такие учётки поправим вручную в Keycloak позже. **Правку «общего» шлюза («*») любым manager — оставить как есть.** Рукописные «*» = админ в 5 маршрутах идут через гейт `level` (`deps.сквозной`, в рабочей копии, в `off` инертно).
- 2026-12-20 (09:15–09:35 МСК, слово владельца «коммит и деплой») — **выкат `5c29415` на прод поверх `edaa45a`**: шаги 5–6 прав (крючки/sweeper/аутбокс `rights_notify`, гейты models/registry/workspace/keys в `off`, сроки `till`), G12 fail-closed, кнопка «Пригласить в бота» в веб-платформе, фиксы Оценщика/отчёта/викторины (`fae027f`), плюс `5c29415` — убран «#»-комментарий в SQL `llm_keys` (стоп-сигнал abop-16: PG не парсит, старт падал бы) и сторож `tests/test_sql_literals.py`. Ворота: полный pytest на экспорте `5c29415` — 4060 passed, 1 красный (артефакт экспорта `test_gitignore_packages`), PG-дым `llm_keys`/`channel_tokens` (`till`) и полный `_startup()` на PG 18 :55432, dry-run схемы на прод-PG с откатом, тройная сверка чистая. Откат — образ `prev-edaa45a`, архив `_rollback_edaa45a.tar`. После: md5 12 файлов в контейнере сошлись (вкл. `llm_keys` `832aca8d`), health 200, restarts 0, tracebacks 0, env 78, секреты без изменений, колонки `till` у `llm_keys`/`channel_tokens` и таблица `rights_notify` на прод-PG есть, анонимно `/api/bot/invites` и `/api/me/notify` → 401, диск 93%.
- 2026-12-20 (≈09:00 МСК, слово владельца «делай G12 хвосты и кнопку пригласить, а потом решим что делаем») — **abop-6b берёт: G12 «прочие `*`» (остатки fail-open в коде, не занятые вторым окном abop-44) и кнопку «Пригласить» в боте (веб-файлы `webapp/src/template.html`, `index.html` свободны).** Шаги 5–6 (notify, G3-модели, G9-ключи, G11-реестр) ведёт второе окно; коммит и выкат — по слову. Далее — разговор владельца о том, какое окно остаётся.
- 2026-12-20 (08:40–08:50 МСК, слово владельца «деплой») — **`edaa45a` выкачен на прод поверх `830b683`** (веб-часть G8 — форма клиента MCP с отделом, уровнем и сроком, отзыв с причиной). Ворота: полный pytest на экспорте — 3989 passed, 1 красный (артефакт экспорта `test_gitignore_packages`), нового SQL нет; тройная сверка — чужой дрейф 0, обновилось 2 файла (`webapp/index.html`, `webapp/src/template.html`). Откат — образ `prev-830b683`, архив `_rollback_830b683.tar` (`rollback_edaa45a.sh`). После: md5 веб-файлов и сервера G8 в контейнере сошлись, страница отдаёт новую форму (`setMcpClientNewDept`), health 200, tracebacks 0, env 78, секреты без изменений, диск 92%.
- 2026-12-20 (08:37 МСК, то же слово «коммитить G8») — **веб-часть G8 догонали отдельным коммитом `edaa45a` (только `webapp/src/template.html` + `webapp/index.html`).** Почему: `830b683` ушёл на прод без них — в старой форме новый клиент MCP отправлял `{name}`, новый API отвечал 422 «укажите department»; файлы содержали только G8 (сборка `check ok`), чужих правок в них не было. Выкат веб-части — по слову. Второе окно abop-44 в это время коммитило и выкатывало `830b683` — чтобы не столкнуться в общем индексе, здесь коммит только по pathspec.
- 2026-12-20 (08:30–08:33 МСК, то же слово владельца «…`--apply` снимка accessGrants…») — **снимок прав применён на проде (`cli/rights_snapshot.py --apply`, `source=migration`, `actor_sub=migration`): записано 43 строки** — 12 строк `org` (общие системы/инструменты/модели) и 31 потолок отдела (системы и инструменты из живых списков; у потолка `product` — инструмент `mira-calc`). Повторный прогон — 43 «уже есть», 0 новых (идемпотентно). `accessGrants` в `app_config` пуст; `qa.abop` и `luda-seam` уже имели явные списки (11 строк) — пропущены. Разведка: 12 семей без `hr_key`, 11 без руководителя, людей без отдела — 0, агентов без семьи — 0, 3 ключа LLM без срока, headless-клиентов 9 (сервис-аккаунт 1 — `luda-seam`). Следствие: расхождений «старое разрешало, новое запрещает» у людей и агентов без отдела нет (в списке один `qa.abop` — support без отдела, явный список 11 отделов; `product` в него не входит). **Fail-closed по техсписку — в рабочей копии 20.12:** без отдела — только общее (`deps._identity`: `department` `""` вместо `"*"`, support больше не суперпользователь; `can_see_family`, `access.scope_key`, `can_reach_family`, `systems_store.allowed_for`, `mcp_registry._ключ_видимости`, токены каналов), сторож `tests/test_rights_failclosed.py` (8); ждёт коммита и выката шага 5.
- 2026-12-20 (08:1x МСК, слово владельца «коммит и деплой G8 и продолжаем по шагу 5: --apply снимка accessGrants, fail-closed, аутбокс rights_notify, потом шаги 6–7») — **G8 «клиент MCP = сервис-аккаунт» закоммачен `830b683` и выкачен на прод (05:24–05:27 UTC: 7 файлов, health-ок, env 78, секреты без изменений, tracebacks 0; образ-откат `prev-a23cad5`, диск 92%/6,3 ГБ) — отдельно от шага 5** (срез `server/rights/routes.py` без шага 5; шаг 5 остаётся в рабочей копии). Дальше шаг 5 по порядку: `--apply` снимка `accessGrants`, fail-closed по списку, аутбокс `rights_notify`; затем шаги 6 «Модели» и 7 «Экраны» — по одному.
- 2026-12-20 (01:10–02:10 МСК, слова владельца «делай» и «допрос в чате — викториной на примитивах ABOP; пропиши в скилле; структурируй отчёт») — **в рабочей копии, ждёт «коммит и деплой»: (1) idea-selector дошёл до `mira-calc:prioritize` — конверт скорера пишется в `pm_assessment` после каждой волны (`skill_records.sink`, запись `asm-<intake_id>`), селектор читает её и не переоценивает; ранги возвращаются в ту же запись новой версией; (2) отчёт: маркдаун модели (заголовки, списки, таблицы, цитаты, код) рендерится структурой на примитивах ABOP, экранирование до разбора (`report_form.markdown`); (3) допрос grill-me в чате — вопросом викториной: протокол в SKILL.md (шапка «Вопрос N из M · тема», варианты «А) …», «Моя рекомендация:», без маркдауна), клиент (`wire113.js`/`v113.css`) собирает кнопки, клик отправляет вариант ответом; в фоне — карта пробелов (по дизайну). На проде сняты 4 старых тега `abop-webapi:prev-*`, оставлен `prev-390d4b4` (откат с `a23cad5`); диск 93 → 92 %, свободно 6,8 ГБ.** Отклонено: править `webapp/*` и пересобирать сайдкар — не нужно, чат живёт в `desktop/ui`. Ждут слова: автоподключение инструментов навыка в чате (сейчас — «+ инструмент»).
- 2026-12-20 (01:30–01:45 МСК, то же слово «…и бери шаги 5,6,7») — **шаг 5 «Человек», первый срез — в рабочей копии (без коммита):** «отзыв одним действием» (`POST /api/rights/subjects/{kind}/{id}/revoke-all`) гасит и сторонние сторы — ключи `vk-`, привязки каналов, заведённые субъектом клиенты MCP (у сервис-аккаунта — сам клиент); смена роли, отдела или отключение аккаунта всегда закрывают сессии (эпоха + logout, аудит `session_close`) — из админки и по SCIM; часовая уборка срока (`server/rights/sweeper.py`, цикл в старте API). Почему так: расписания не выключаются вручную — их держит гейт `schedule` шага 4 (владелец без права → срабатывание пропускается); рабочие копии репозиториев не имеют владельца по sub — крючком не трогаются; отключение = отзыв, поэтому сессии гаснут и тут (слово abop-6b: отдельного решения владельца «не трогать» не было). Кнопочный `{"logout": true}` в админке оставлен (гасит повторно). Осталось по шагу 5: перенос `accessGrants` (`--apply` — по слову), fail-closed по списку, аутбокс уведомлений `rights_notify`.
- 2026-12-20 (00:38–01:30 МСК, слово владельца «…затем G8…») — **G8 сделан в рабочей копии: клиент MCP = сервис-аккаунт Keycloak.** Клиент `mcp-*` → пользователь `service-account-<clientId>` с атрибутами realm `department`, `created_by`, `created_by_sub`, `until` (срок обязателен, 1–365 дней), mapper отдела в токене, одна лестничная роль: уровень `analyst|manager|support`, не выше создателя. Эффект клиента = отдел + уровень + звено «создатель» (админ-создатель не сужает — у него только строки org); без отдела, срока или создателя эффекта нет. Гейт `mcp` проверяет и `tools/list`, и `tools/call`; эффект считается на каждый вызов, поэтому отзыв (`POST /api/mcp/clients/{cid}/revoke` — отключение аккаунта, атрибуты `revoked_*`, выдача токена → 410) действует на открытой сессии. Почему: данные субъекта живут в realm, как у агентов, — без новой таблицы. Токен `mcp-*` принят только на `/mcp/{id}` (на остальном REST 403) — решение сессии abop-44, владельцем отдельно не подтверждено. Отклонено: отдельная кнопка «закрыть сессии» клиента (для сервиса реальный разрыв = отзыв). Коммит и выкат — по слову.
- 2026-12-20 (00:25–00:38 МСК, слово владельца «коммит и деплой шаг 4») — **шаг 4 «Агенты» закоммачен `390d4b4` и выкачен на прод** (health-check и сверка md5 прод↔коммит — без дрейфа). Гейты `run_start`/`run`/`schedule`/`mcp` зарегистрированы в `off`: код на проде, ничего не блокирует; перевод в тень — отдельное слово владельца. Находка: у 20 из 24 активных агентов `created_by` — свободный текст, создатель не резолвится → звено «создатель» для них не работает; правка данных — за владельцем. Прод затем перешёл на `a23cad5` (строка abop-16 ниже).
- 2026-12-20 (00:15 МСК, слово владельца «коммит и деплой шаг 4 затем G8 и бери шаги 5,6,7 кнопку в боте отдай сессии которая сейчас бота») — **порядок работ по плану прав: шаг 4 «Агенты» → коммит и выкат; затем G8 «клиент MCP как субъект прав»; затем шаги 5 «Человек», 6 «Модели», 7 «Экраны» (`docs/ACCESS_RIGHTS_IMPL_PLAN.md` §9) — по одному, коммит и выкат каждого по слову.** Кнопку «Пригласить» в боте делает сессия бота (abop-6b): `webapp/src/template.html` и `webapp/index.html` переданы ей, она пересобирает бандл поверх блока G8.
- 2026-12-20 (00:55–01:05 МСК, слова владельца «коммит и деплой», «прогони инициативу — маркетплейс партнёрского ПО…», «отчёт мне в бота») — **`a23cad5` выкатан на прод поверх `390d4b4` (21:53–21:54 UTC; откат — образ `prev-390d4b4`, архив `_rollback_390d4b4.tar`), пакет `product` переустановлен на месте, первый живой прогон Оценщика по заявке pm-002 дошёл до `mira-calc:initiative_score`: 19/27, priority medium, квадрант mp, «доработать» (1 м 22 с, 3.80 ₽), HITL подтверждён по слову, PDF ушёл владельцу в Telegram ботом**. Срок и бюджет в заявке «не задан» — вошли в оценку (cost 3, team_readiness 1). Замечено, правки — по слову: idea-selector до `prioritize` не дошёл (конверт скорера в `pm_assessment` не пишется, 3 шага уходят на переоценку), grill-me в фоне пишет «заявка не допрошена», PDF из exec-процесса падает в `/app/ape_work` (слой контейнера, не том).
- 2026-12-20 (00:50 МСК, слово владельца «планировщика поправим — нужна автокалибровка») — **базовая линия качества планировщика (`tests/test_planner_quality.py`, «первым ≥ 31») должна калиброваться автоматически, а не держаться константой**: линия держится на преимуществе 0,001 (кейс «прогноз бюджета по статьям»), любой текст навыка её двигает — 19.12 правка трёх навыков её перевернула. Дизайн и реализация — отдельным шагом по слову; до него правку текстов навыков сверять `python ops/planner_eval.py`. Отклонено: поднимать число руками под каждый прогон.
- 2026-12-20 (00:45 МСК, слово владельца «увеличить до 10 тысяч знаков бюджет на наблюдение») — **потолок одного наблюдения 4000 → 10000 знаков, одним числом на всех слоях**: ядро (`cli/ape.py`, `ПРЕДЕЛ_ОТВЕТА_ИНСТРУМЕНТА` — инструменты данных), цикл навыка и тулы сервера (`server/skill_tools.py`, `ПРЕДЕЛ_НАБЛЮДЕНИЯ`: MCP-конверт, тулы отдела, рабочие копии, песочница, общий путь); сторож равенства двух констант — `tests/test_tool_output_cap.py`. Зачем: «описание» заявки и ответы тулов отдела и рабочих копий не влезали в 4000 и резались посреди JSON. mira-calc свой конверт укладывает в 3800 сам — чтобы отдавал больше, нужна правка на его стороне (`fabric-gateway`). Побочно: журнал шага на проде до ≈ 21 тыс. знаков, итоговый блок до ≈ 31,5 тыс. Правка в рабочей копии, без коммита и выката — ждёт слова.
- 2026-12-20 (00:20–00:25 МСК, слово владельца «Чини и выкатывай») — **фикс привязки бота `065567c`: `obs.log_event("info","bot.bind", ..., user_level=…)` вместо `level=…`**. Симптом: после ввода пароля сообщение исчезало, бот молчал; в логе платформы `TypeError: log_event() got multiple values for argument 'level'` → 500 на `/api/bot/invites/{id}/verify`, при этом привязка и токен уже созданы и `bot.bind` записан в аудит (в `bot_bindings` остались 2 строки без токена у бота). Выкат `065567c` 21:22 UTC (образ-откат `abop-webapi:prev-e2bde47`, health 200, tracebacks 0, `.deployed-commit=065567c`); `ABOP_BOT_USERNAME` в env — `ABOPs_bot`; новое приглашение владельцу `4d850df0…` отправлено (`mail_ok=true`).
- 2026-12-20 (00:20 МСК, слово владельца «добавляй нужное количество до 10000, если надо — больше») — **наблюдения навыка идут в модель целиком — и в журнал следующего шага, и в итоговый блок `tool_loop`** (прежде выжимка 800 знаков с начала ответа на шаг: конверт mira-calc без баллов, следующий шаг по обрывку записи). Норма — до 10000 знаков (два шага); когда целым наблюдениям нужно больше — блок растёт до их полного объёма; единственный потолок — естественный, бюджет шагов (на проде 3 шага ≈ 13,5 тыс. знаков). Промежуточный предел 8000 (19.12) снят. Правка в рабочей копии, без коммита и выката — ждёт слова.
- 2026-12-20 (00:10–00:25 МСК, слово владельца «добавляй и направь новое письмо с правильным адресом») — **`ABOP_BOT_USERNAME=ABOPs_bot` добавлен в `/opt/abop/.env` server-1** (бэкап `.env.bak-20261220-botuser`, 600), `abop-webapi` пересоздан с тем же образом/томом/сетью: health 200, `ссылка_бота` даёт `https://t.me/ABOPs_bot?start=…`. До этого переменная не была задана — дефолт `abop_onboarding_bot` давал неверные ссылки в письмах. Приглашение владельцу `9836d3cd…` на `mkhlsokolenko@gmail.com` отправлено после правки (`mail_ok=true`).
- 2026-12-19 (23:55–00:05 МСК, слово владельца «сделай», затем явное «Да, запиши секреты») — **env бота онбординга на пилоте дополнен: `ABOP_BOT_SECRET` (перенесён из `/opt/abop/.env` платформы — тот же секрет, что у `/api/bot/*`) и новый `ABOP_BOT_DB_KEY` (32 байта base64, ASCII; копия — OpenBao `secret/abop/bot/onboarding-db-key`)**. Бэкап env — `~/abop-bot.env.bak-20261219` (600); контейнер `abop-onboarding-bot` пересоздан 20:57 UTC с тем же `--env-file`, `--network host`, томом `abop_bot_db`. Проверка: в логе предупреждений про секреты нет, `POST /api/bot/invites/x/verify` с секретом из контейнера — 422 «нужен числовой tg_id» (секрет принят, не 403/503). Старые привязки не восстановимы (шифровались случайным ключом процесса) — привязывать заново.
- 2026-12-19 (23:30–23:50 МСК, слово владельца «делай правки пакета») — **правки пакета `product`, чтобы Оценщик дошёл до расчёта: `data_get` получил `fields`; итоговый блок `tool_loop` читает наблюдения целиком (бюджет с конца — `result` в конверте mira-calc идёт последним ключом); навыки читают заявку одним вызовом с полями; рубрика `idea-scorer`/`idea-selector` приведена к шкале калькулятора (девять критериев 1–3, сумма 9–27, `priority`, квадрант) — прежние восемь 0–5 и сумма из 40 кодом не считались; допрос — в чате: `grill-me` в фоне выдаёт карту пробелов, `idea-scorer` не считает заявку «новая» (без расчёта, баллы 0).** `tool_steps` узлов не поднимал: поле умеет только снижать потолок среды («Настройки → Прогон», `limits.tool_steps` запуска; на проде 3) — навыки уложены в два шага (чтение → расчёт). Отклонено: пауза на вопрос навыка в фоновом прогоне — механизма нет, отдельная функция. Правки в рабочей копии, без коммита и выката — ждут слова; на проде заработают после выката и переустановки пакета.
- 2026-12-19 (23:05–23:35 МСК, слово владельца «проверь что лежит не закоммиченным и если всё ок — выкатывай всё одним ходом») — **выкат `e2bde47` (= `05d07d9` по коду) на прод: бот v4 («Рабочее место»), меню инструментов, фикс реестра MCP и `bot_links`; простой не зафиксирован**. До: прод `9f2bc93`, прод-дрейф 0 (хост), 11 новых/обновлённых файлов; тесты на экспорте с PG: 3967 passed, 2 PG-падения — интерференция общего пула в одном процессе (каждый файл на настоящем PG отдельно зелёный), `test_gitignore_packages` — артефакт экспорта без `.git`; `test_routes_inventory` упал на `GET /api/me/workspace-access` → фикс `05d07d9` (ABOP_API + снимок) запушен. Выкат 20:20–20:23 UTC: образ-откат `prev-9f2bc93`, health 200, tracebacks 0, env 77, md5 секретов прежние, `.deployed-commit` = e2bde47. Бот v4 на пилоте пересобран (`bot.py` = `3a3ff51`, «Рабочее место» на месте); в env пилота нет `ABOP_BOT_SECRET`/`ABOP_BOT_DB_KEY` — новые привязки не работают, ключ шифрования случаен на процесс (env из OpenBao — по слову). fabric-gateway `a698e8a` выкачен (образ `:3`, `/codex-auth`, адаптер shared) — журнал в `fabric-gateway/DEPLOY.md`; Codex ждёт повторный вход владельца (`refresh_token_invalidated`).
- 2026-12-19 (19:10–23:05 МСК, слово владельца «делай» на список «пуш и релиз; mira-calc на проде — образ, контейнер, токен, реестр MCP; установка пакета, заявка, первый прогон Оценщика; чистка») — **mira-calc поднят на проде отдельным stateless-сервисом: `127.0.0.1:8791 → 8790`, без тома `abop_ape`** (8790 занят sandbox-раннером), образ `mira-calc:38c3cda` из приватного fabric-gateway `38c3cda`. Токен — OpenBao `vault:mcp/mira-calc`, копия в KeePassXC; в реестре MCP запись `mira-calc` approved, scope `product`, 6 тулов, аудит по шагам. **Пакет `product` установлен** (контракт `product-assess-2026`, рецепты `product_intake` + `ref_infra_benchmarks`, агент «Оценщик инициатив» v1), нулевой прогон: `pm_intake` 1 строка (`pm-001-ref-cron`), `ref_infra_benchmark` 63, брак 0, базовая линия сохранена. **Два прогона Оценщика (`run-product-assess-2026.v1-95d343`, `…-c3dc32` — второй в своём процессе `ABOP_ROLE=worker`, от Identity владельца) — оба честно «без расчёта»**: живой процесс не видел mira-calc (кэш реестра process-local, снимется повторным выкатом), 3 шага инструмента ушли на обрезанный `data_get`, grill-me в фоновом прогоне не может спросить человека. Пакет повтора `hitl-1047c87d1bdd` (PDF, адресат Mikhail Sokolov) оставлен владельцу; пакет первого прогона закрыт отказом. Отклонено: третий прогон вслепую — сначала правки пакета/тулов по слову. Отклонено: токен в `.env` webapi и порт 8790/8091. Детали — §2 «MCP-сервер на проде».
- 2026-12-19 (22:45–22:55 МСК, то же слово) — **чистка образов: сняты 11 тегов `abop-webapi:prev-*`, оставлены `prev-4839a8f` (прежнее слово владельца) и `prev-9f2bc93` (рабочий образ, откат abop-44), `rollback-2512` не тронут; dangling вычищены (233 МБ), диск 85% → 84%**. Не трогал чужое: 2 остановленных контейнера неудачной сборки codex-ws 18.12 (держат dangling 714 МБ), `abop-codex-ws:1/:2` ≈ 12 ГБ — вопрос владельцу. Слепой `prune -a` не предлагать: снесёт toolbox-образы песочницы.
- 2026-12-19 (22:35–22:50 МСК, то же слово) — **фикс реестра MCP закоммичен и запушен `fc91b46`** (INSERT 15 колонок / 14 выражений → 500 на прод-PG; CI без PG пути не видел): SQL одним куском, сторож баланса, круг заявки на настоящем PG. Пуш до этого сделал abop-6b (`1558319`). **Релиз desktop не делался: `desktop/` не менялся с `desktop-v1.0.73`** — сборка была бы той же. **Шаблон Coder «Product» не собран**: в fabric-gateway нет механизма `profile` и в тех же файлах чужая незакоммиченная работа — ждёт её и слова.
- 2026-12-19 (22:00–22:22 МСК, слово владельца «пуш коммит и деплой») — **выкат `1558319` упал на старте и откатён: простой ≈ 2 мин, прод снова = `9f2bc93`**. Пуш и коммит к этому моменту сделал abop-6b (HEAD = origin/main = `1558319`, теги `v1.0.73`; CI на `1558319` зелёный — с фиксом «молодых часов»; на экспорте локально 3953 passed, 18 skipped — все PG). Выкат 22:14:58: чужой дрейф 0, обновлялись 5 файлов серверной части бота v4 (`server/bot_links.py`, `server/routes/bot.py` — новые; `deps.py`, `routes/admin.py`, `web_api.py`), образ-откат `prev-9f2bc93`, сборка ≈ 3 мин. В 22:17:49 контейнер пересоздан и ушёл в рестарты (exit=3): `_bot_links.init()` → `UndefinedColumn: column "tenant" does not exist` — в `SCHEMA` `bot_links` индексы `(tenant, …)` идут раньше `tenancy.миграция_ключа`, который колонку добавляет; в тестах `init()` без `pg_dsn` выходит сразу — схему CI не выполнял. Откат: рестартующий контейнер снят, в 22:19:42 запущен `abop-webapi:prev-9f2bc93` флагами `deploy-webapi.sh`, `latest` перетегирован на него, 22:19:50 health 200; дерево хоста возвращено архивом `9f2bc93` (md5 тара совпал с архивом abop-16), стрей-файлы бота удалены; сверка 22:21: хост и контейнер = `9f2bc93` (698/664, 0 расхождений), секреты без изменений, `.deployed-commit` = 9f2bc93, в БД прода остатков таблиц бота нет (партия `SCHEMA` откатилась целиком). Уроки — §2 «Откат образа»: команда отката готова до запуска выката; перед выкатом с новым стором — PG-тесты на настоящей базе. Ждёт: фикс `bot_links.py` (abop-6b) и `mcp_registry._записать` (abop-16: INSERT 15 колонок / 14 значений, на прод-PG 500) → повторный выкат; чистка образов (dangling 3, сломанный `1558319`, диск 85%) — по слову.
- 2026-12-19 (21:27–21:52 МСК, слово владельца «коммит и деплой и назначить Михаилу и Дмитрию с правами админ — полные права суперюзера, чтобы видели всё и могли всё») — **шаг 2 «Отделы» закоммачен `29bd43f` (16 файлов по pathspec; дерево будущего коммита прогнано тестами отдельно от чужих правок — 143 passed, 5 PG-skipped) и уехал на прод одним выкатом с `d04b493`/`9f2bc93` (см. 21:35 и 21:45); Михаил и Дмитрий — уже суперпользователи, назначать ничего не пришлось**. После выката (21:46–21:52): `/opt/abop` = `9f2bc93` по всем 698 файлам дерева, контейнер = HEAD по 664 файлам образа (все 8 файлов шага 2 — на хосте и в контейнере), `/api/health` 200, tracebacks 0, md5 секретов прежние; гейты от имени владельца — `level`/`dept` enforce, `system` shadow, расхождений 0. Суперпользователи проверены на проде только чтением: у обоих в Keycloak realm-роль `admin` + атрибут `department=*`; резолвер `admin=True`, отказов нет по всем 12 отделам, 18 системам и моделям, личных строк и `deny` нет; от имени владельца `/api/rights/me` = admin (`read`/`grant`/`request`), видны 12 отделов, 8 людей, 14 агентов и Лимб (27). Отклонено: заводить строки `admin` в сторе прав — по строкам `admin` не выдаётся, суперпользователь приходит только из Keycloak; править Keycloak не потребовалось. Реестр отделов на проде: 12 `active`, руководители и `hr_key` не заполнены — по слову. CI на `origin/main` (`3988bfb`) красен 4 тестами `test_rights_gates.py` — фикс «молодых часов» едет в `29bd43f`, позеленеет после пуша. Не делал: пуш (не просил), `--apply` снимка (41 строка) — по слову.
- 2026-12-19 (21:45–21:47 МСК) — **выкат `9f2bc93` на прод** (слово «коммит и деплой», см. 21:35): `git archive` без `ops/` → `/opt/abop` → `deploy-webapi.sh`, `[deploy] health-ok` за ~30 с. До: прод = `4839a8f`, чужой дрейф 0, [1] 132 / [4] 98 — норма; обновили 41 файл (мои + 8 файлов шага 2 «Отделы»). После: md5 в контейнере = HEAD, пакет `verticals/product` в образе, `/api/verticals*` анонимно 401, env 77, md5 `.env` без изменений, tracebacks 0, рестартов 0; `.deployed-commit` = 9f2bc93; образ-откат `abop-webapi:prev-4839a8f`; диск 84%, dangling 2 (чистка — по слову). Семья `product` сидится на проде при старте; установка пакета, реестр MCP/образ mira-calc, первый прогон — по отдельному слову. Пуш не делался.
- 2026-12-19 (21:35 МСК, слово владельца «коммит и деплой») — **коммит своих файлов и выкат HEAD на прод; пуш и релиз — не просил**. Коммит по pathspec двумя частями (шов MCP→артефакт; семья `product` + пакет `verticals/product` + схемы `pm_*` + адаптер `intake`), в fabric-gateway — `mira-calc/` без пуша. Выкат один на двоих: с ним едут `29bd43f` (шаг 2 «Отделы»; abop-44: «не качаю, кати ты») и `a9652bc`; база прода `4839a8f`, образ-откат `abop-webapi:prev-4839a8f`. Отклонено: заводить mira-calc на проде (образ, контейнер, токен, запись в реестре MCP) этим же словом — новый сервис и секрет на проде только отдельным словом.
- 2026-12-19 (21:05–22:00 МСК, продолжение «доделываем Продуктовую вертикаль», шаги 4–5) — **семья `product` и пакет `verticals/product` первой очереди в рабочей копии**. Ростер 7+1 только из существующих навыков, `_FAMILY_KW` — продуктовые слова без «рынок/icp/метрика/портфель»; `families:` в шапках навыков ростера = объединение семей ростеров (были чужие: `idea-scorer [analytics, research]`). Пакет ставит одного агента — «Оценщик инициатив» (`grill-me → idea-scorer → idea-selector`, контракт `product-assess-2026`, A1/T2, 2 точки HITL = счётчик канвы: выход файлом человеком не считается) и справочник стоимости (63 строки выписаны скриптом из `cost-benchmarks.js` pmhucks, не набраны), плюс рецепт заявок `product_intake` — новый адаптер `intake` читает `*.md` с шапкой из тома данных (заявки переживают выкатку); оба рецепта прогнаны локально (63 + 1 запись, повтор без дублей). Сущности `pm_*`/`ref_*` описаны, ключ цепочки — `intake_id`. Отложено во вторую очередь: панель «Портфель», рецепты HF/цен/курсов (нужны адаптеры), правила, `pm_maturity`. Не коммитил; `test_vertical_packages_data[product]` красный до `git add` (в общий индекс не лезу).
- 2026-12-19 (21:10–21:20 МСК, слово владельца «сделай исправление скорости до редизайна, по дизайну — сделай красиво») — **фикс скорости бота онбординга выкатан на пилот до редизайна**: `ops/onboarding_bot/bot.py` + `Dockerfile` (TLS-проба адресов Telegram с SNI и выбор рабочего IPv4 — `149.154.167.220`; патч `getaddrinfo` только IPv4; `gai.conf`; общий keep-alive `httpx.Client` для Telegram и платформы; connect 3 с / read 10 с / long-poll 50–65 с; повторы connect-ошибок и `429`; поллер + 4 воркера с маршрутом чата по `crc32`; один ответ на callback и ранний `answerCallbackQuery`; кэш users 12 с с инвалидацией, families 60 с; SQLite WAL, соединение на поток, один `UPDATE`). Контейнер пересобран на пилоте, откат — образ `abop-onboarding-bot:prev-20261219`, том `abop_bot_db` и env не тронуты. Замер: было 1/6 `getMe` с 8-секундными отказами, стало **30/30, медиана 0,049 с**, ошибок в логе нет. Тесты: 14 старых + 6 новых (`tests/test_onboarding_bot_speed.py`). Визуальный язык редизайна — `docs/BOT_REDESIGN.md` §13. Не коммитил.
- 2026-12-19 (21:0x МСК, ответы владельца на вопросы дизайна бота `docs/BOT_REDESIGN.md`) — **бот-кабинет**: вход по одноразовому паролю привязки из второго письма (не пароль аккаунта); в боте разрешены решения по находкам, заявки/решения по правам и HITL; отчёты доставляются файлом в чат; старую заявочную ветку (заявка→код→апрув→пароль в TG) выключаем — ею не пользовались. По умолчанию: приглашение кнопкой «Пригласить»/`/invite`, заявки на права приходят админам. Скорость бота: на пилоте TCP до Telegram — 5/6 отказов по 8 с (DNS даёт 149.154.166.110 и IPv6 без маршрута), платформа 0,1–0,3 с; меры — постоянные соединения, IPv4, failover IP, отдельный poller и воркеры, `answerCallbackQuery` первым.
- 2026-12-19 (20:1x–21:0x МСК, слово владельца «доделываем Продуктовую вертикаль») — **шаги 3–6 вертикали в этой линии; прод — отдельным словом**. Пакет MCP `mira-calc` живёт в приватном `fabric-gateway/mira-calc/` (не в публичном abop): ядро pmhucks `e623ad0` скопировано без правки формул, золотые векторы = оригинал. Решение по шву: текст ответа — конверт ≤ 3800 знаков (ABOP режет на 10000 с 20.12, было 4000 — потолок mira-calc теперь уже, чем пропуск ABOP), полный расчёт только `detail: true` в `structuredContent.detail`; в ABOP `skill_tools._mcp_конверт` сохраняет его артефтом Data Plane и отдаёт модели конверт со ссылкой `артефакты` — отвергнуто резать структурные данные (модель видела JSON посреди). Заводить `mira-calc` в реестре прода (discover → submit → approve, `scope: ["product"]`), образ и роль — по слову.
- 2026-12-19 (19:35–19:5x МСК, слово владельца «коммит пуш и релиз + сверься по планам с соседом, чтобы взять другой кусок работы; предлагаю закончить с Продуктовой вертикалью и тебе брать работу над MCP серверами, их подключениями и т.п. — LLM Proxy дизайн и маршрутизацию возьмет сосед») — **разделение линий**: эта линия — закрыть Продуктовую вертикаль (живая проверка чипов, хвосты `market_intel`/LLM в шаге решения, MCP `mira-calc`, семья `product`, реальный прогон), затем **MCP-серверы и их подключения** (реестр MCP — сейчас только http/sse, stdio-серверы в воркспейсе, подключение к агенту/навыку со scope = отдел, здоровье соединения); соседняя сессия (abop-44) — **права, шаг 2 «Отделы»** (слово владельца ей напрямую; дизайн и маршрутизация LLM Proxy — позже по его слову). Сверка планов 19:45–19:57: возражений нет; граница файлов — моё `server/mcp_registry.py`, `server/skill_tools.py`, `server/routes/{tools,desktop_compat}.py`, `server/chat_tools.py`, `verticals/`, `desktop/ui/core/wire113.js`, ростр `product` в `cli/ape.py`; её — `server/families_store.py`, `server/routes/families.py`, `cli/rights_snapshot.py`, `server/rights/*`, экран прав в `webapp/`; семью «Продукт» строим на текущем состоянии прав (гейты действуют только в запросах под человеком; перед правкой `families_store.py` — предупреждаем друг друга). Исполнение слова: пуш main → `9561aaf` (27 коммитов; следом `a0cb227` соседа); **релиз desktop-v1.0.72** — Windows 4 мин, релиз `v1.0.72` (Setup .exe 177 МБ, blockmap, `latest.yml`), mac arm64 + x64 и `latest-mac.yml` — dispatch на ref тега (run 50512716281, все 4 джобы success). Сайдкар релиза несёт маршруты инструмента-в-чате: чипы «+ инструмент» в десктопе появятся после обновления клиента.
- 2026-12-19 (19:10–19:30 МСК, слово владельца «коммит и деплой») — **выкат `9d916c8` на прод Путём А** (19:26–19:27, health-ok, образ `c0f5ae4b6986`, откат `abop-webapi:prev-f7115e6` = `9f77b0e8eb18`; `/opt/abop/.deployed-commit` = `9d916c8`). Сверка до выката: прод = `f7115e6`, чужого дрейфа 0; обновились 37 файлов + 3 новых (`server/chat_tools.py`, `common_tools.py`, `source_tools.py`). Шесть коммитов по линиям: `0310068` feat(skills) — тир 1 общих инструментов, тулы источников, 11 навыков под отдел, PRODUCT_*-доки; `96fd856` feat(chat) — каталог с контрактами и цикл tool-calling; `136003d` feat(desktop) — чипы «+ инструмент» и журнал тула в `wire113.js` (+ сайдкар в репо, релиз .exe — отдельно); `f299937` feat(llm) — витрина `/api/models`, `/api/llm/status` под политикой R-04 (с Bearer сужает, без Bearer открыта, как раньше); `916e86a` ops(observability) — метрики хоста, log-guard, дашборд abop-infrastructure (на проде с 18.12, в репо впервые; архивом не катится — `ops/` на проде не трогаем); `9d916c8` docs. Проверка после: md5 кода в контейнере = HEAD (9 файлов), импорты чат-тулов ок, `/api/chat/stream`, `/api/tools`, `/api/modules/chat/{capabilities,abop-tools/run}` в схеме, аноним — 401 (контрольный путь — 404), бандл `/desktop-ui-bundle` `6c1dca684075` несёт `toolPick13`/`tlRow13`, env 77 (минус два снятых), `.env` md5 без изменений, tracebacks 0. Что поехало вместе: витрина LLM (R-04) и правки сайдкара в репо. Не делал: пуш, релиз .exe, пересборка тулбокса (общие тулы идут в процессе API). Диск 84%, 2 dangling-образа.
- 2026-12-19 (19:0x–19:4x местное, реализация по слову «согласен полностью») — **инструмент в чате — клиентская часть (`desktop/ui/core/wire113.js`, живая оболочка десктопа и веба; `modules/chat/panel.js` — запас, не тронут)**: чипы «+ инструмент» действуют на ОДНО сообщение и в нить не пишутся (навык — методика разговора, инструмент — способ ответа на вопрос; `chat_store` не менялся); показывают их только при `GET /api/modules/chat/capabilities → tools:true` (старый сайдкар — 404, чипов нет); каталог чипов — `/abop-tools?чат=1&навыки=…` (сайдкар отдаёт массив, веб-релей `{tools}` — оболочка понимает обе формы и фильтрует по `чат`); журнал вызовов — строками выше ответа (live из `tool_start`/`tool_done`, история из `meta.tools`); форма запуска тула — из `args_schema` каталога (запасное JSON-поле без схемы), `ТУЛ_ПОЛЯ`/`ТУЛ_ИКОНКА` в клиенте не нужны; веб качает артефакт браузером (`/save` → 501). Сайдкар: `/abop-tools` передаёт `?чат=1&навыки`, `tool_done` несёт `название`/`иконка`. Релиз .exe — по слову. Отклонено: править panel.js (не грузится), хранить чипы в треде.
- 2026-12-19 (18:05–18:40 МСК, слово владельца «продолжаем так же: в Права доступа → Настроить куча мусора — при открытии шторки система опрашивала, что подключено и что есть; разделить по Инструменты, Системы, Подключения, Клиенты с дропдауном; Агенты — не понятно зачем») — **вкладка «Настроить» переработана и выкатена: `396d240` (18:32–18:33) + `f7115e6` (18:38–18:39, короткие имена систем)**, перед каждым сверка с базой — чужого дрейфа 0. Разделы-аккордеоны вместо плоских вкладок: `tools` Инструменты (MCP-серверы реестра, только approved) · `systems` Системы · `links` Подключения (каналы, ключи, воркспейсы) · `clients` Клиенты MCP (Keycloak `mcp-*`) · `models` · `extra` · `who`; короткие и с черновиком открыты, длинные свёрнуты до итога. Каталог = живой опрос реестров на момент запроса (systems_store, mcp_registry, llm_keys, channel_tokens, Keycloak): строка несёт `live {on, txt}` (область системы, «утверждён · N инструментов», «активен · расход», «N привязок», «включён/отключён»), карточка и потолок отдела — сводку `live` строкой «сейчас подключено» в шапке (прод: 18 систем, MCP-серверов нет, ключей активно 2 из 3, telegram — 0 привязок, клиентов MCP нет). Агенты убраны из каталога выдачи (`HIDDEN_KINDS`: агент — субъект прав, а не ресурс; историческая строка в потолке карточку не роняет), `default-roles-*` — тоже. Имя системы — имя до описания заметки (самый ранний разделитель, ≥ 3 знаков, скобки сбалансированы; одинаковые короткие имена различаются заметкой). Keycloak не ответил — клиенты пусты, шторка всё равно открывается. Отклонено: держать агентов ресурсом и показывать черновики MCP — тот самый мусор. Проверка: pytest 47 (routes/web/gates/resolver) + 118 широкий + store на локальном PG 9; Playwright на стенде :8091 — 15/15 (8/6 аккордеонов, системы свёрнуты, точки состояния, live-строка, клиенты, отдел); прод от имени владельца через `/api/auth/login` (только чтение): 8 разделов, 0 строк-агентов, гейты не тронуты (`level`/`dept` enforce, `system` shadow). Образ `9f77b0e8eb18`, откат `prev-396d240` / `prev-66ec142`, секреты md5 без изменений, tracebacks 0. Сторожа: `test_rights_web_screen.py::test_настроить_разделы_аккордеоны_и_живой_опрос`, `test_rights_routes.py::test_разделы_настроить_по_видам`.
- 2026-12-19 (17:45–18:05 МСК, слово владельца «коммит и деплой и переключи сразу все на новое поведение») — **шаг 1 «Тень» выкатен (`66ec142`, 17:48–17:50; сверка с базой — чужого дрейфа 0, обновились ровно 6 файлов `server/rights/*`, `server/deps.py`, `server/access.py`; health-ok, образ `89fad164a9b9`, откат `abop-webapi:prev-5a8a80c`), и гейты прав включены сразу, без недели тени**: `level` и `dept` → enforce с пометкой `forced` (аудит `gate_switch` от sub владельца, причина в записи), `system` → shadow (его enforce — шаг 4: системы в прогоне проверяет исполнитель прогона). Что изменилось: область по отделу — fail-closed (без отдела и без строк — ничего), уровень — по эффекту. Прежняя «звезда» у не-admin перенесена явным списком отделов (план §6: «все» не переносится) — 22 строки `dept` (`source=migration`, `scope.was_wildcard`, бессрочные; видны и отзываются в «Права доступа»): `qa.abop` (support) и сервисная учётка `luda-seam` (manager; шов LUDA читает `/api/contracts/{id}/run-metrics`), по 11 отделов. Остальные 6 человек без изменений (3 admin — суперпользователи, у троих свой отдел); активных привязок каналов на проде 0, потолков и личных строк 0. Откат — `POST /api/rights/gates/{level|dept} {"mode":"off"}` (назад — всегда). Проверка: вход владельца живой (профиль, приветствие, треды, `/api/modules/runs/list` 200), аудит `gate_deny` пуст. Отклонено: ждать 7 чистых дней тени — владелец сказал «сразу». Урок: проба входа с неверным паролем ×1 (мой запуск с ошибочно извлечённым паролем) — без блокировок.
- 2026-12-19 (16:10–16:55 МСК, слово владельца «пароль не меняй, снимай с прода ненужные абоп экстра, чат переносить не надо, сессии пусть остаются в 30 минут, и потом идём дальше по стеку прав») — **с прода сняты `ABOP_EXTRA_JWKS`, `ABOP_DESKTOP_KC`, `ABOP_DESKTOP_KC_CLIENT`** (инертны после `5a8a80c`): из `.env` удалены ровно 3 строки (бэкап `/opt/abop/.env.bak-20261219-extra`, root 600, значения не печатались), контейнер пересоздан каноническим `ops/deploy-webapi.sh` — образ тот же `abec55d0aa08`, код = `5a8a80c`; откат — вернуть 3 строки из бэкапа и пересоздать контейнер. Проверка: env в контейнере 80 → 77, health-ok, перезапуски 0, traceback 0, `/api/modules/auth/login|refresh` → 501, вход учёткой владельца на проде работает (токен realm `abop`, рейл «MS | Mikhail Sokolov | администратор», треды открываются); `ops/.env`, `bot.env` не тронуты. Решено владельцем: пароль не ротировать; тред #81 с курсовой учётки не переносить; refresh-токен остаётся 30 мин. Дальше — стек прав.
- 2026-12-19 (15:30–15:50 МСК, слова владельца «коммит и деплой по доступу отдельно» и «починить прямо срочно») — **выкат `097cff0` и `5a8a80c` на прод Путём А, двумя выкатами** (перед каждым сверка с базой: чужого дрейфа 0). `097cff0` (15:38): «Что получает» аккордеонами, редактор потолка «Отделы», API `levels`/`secs` — обновились ровно `server/rights/routes.py`, `webapp/src/components/Rights.dc.html`, `webapp/index.html`. `5a8a80c` (15:46–15:49): один Keycloak на три поверхности (строка ниже) — `wire113.js`, `server/deps.py`, `server/routes/desktop_compat.py`, `webapp/index.html`, тесты. После каждого: health-ok, перезапуски 0, traceback 0, md5 файлов в контейнере = архиву, `.env` не тронут (80 переменных), `.deployed-commit` = `5a8a80c`; откат — образы `abop-webapi:prev-097cff0` и `prev-b3c35ca`. Проверка тонкого клиента в вебе от учётки владельца: врата → вход → рейл «MS | Mikhail Sokolov | администратор», приветствие по имени, «Недавние чаты» — 26, тред #80 открывается, 0 pageerror (501 только у ручек одного сайдкара). Десктоп со старой курсовой сессией: имитация на реальном сайдкаре 1.0.71 — оболочка гасит её и просит войти (11/11); владельцу и Диме — перезапустить .exe из трея и войти почтой организации, релиз не нужен. Тесты: 639 passed, 4 skipped; без пуша.
- 2026-12-19 (15:50–16:00 МСК, ответ владельца на вопросы 1–5 «чисть, кроме пункта 4») — **чистка реестра агентов прода, шаг 2**: в Лимб обратимо отправлены `plan-pr2930` («Управляющий графиком · Пр2930» — дубль `plan-prj2451`), демо-посевы `invest1c-holding-2026` («Следователь 1С», v3 draft) и `fin-analyst-2026` («Финаналитик», v2 deployed), `omninet-showcase-2026` («Контролёр витрины»); активных строк 26 → 22, в аудите `agent.retire` от имени владельца с причиной. Оставлены: копия Димы `authored-9847e1-аудитор-данных-в-1с` (п. 4), `plan-prj2451`; Лимб (46 строк) не тронут. Демо-посевы вернутся в список новым черновиком только явным «Собрать и запустить» их сценария (`POST /api/demo/prepare` — upsert по audit_id, погашенные строки не воскрешает). Отклонено: жёсткое удаление и чистка Лимба — только по отдельному слову.
- 2026-12-19 (15:05–15:45 МСК, слово владельца «чтобы человек мог под одними кредами войти во все три поверхности — веб-платформа, тонкий клиент, десктоп — с наследованием чатов, приветствием; это надо починить прямо срочно; коммит и деплой по доступу отдельно») — **один Keycloak на три поверхности**: при заданном `ABOP_ORG_LOGIN` платформа не пускает токены доп. issuer (`ABOP_EXTRA_JWKS`, курсовой realm) — 401, вход и продление аккаунтом приложения (`/api/modules/auth/login|refresh`) закрыты — 501. История чатов и так общая: Postgres `chat_threads`/`chat_messages` по `sub`+tenant учётки realm abop, все три поверхности читают один стор. Диагноз жалобы на тонкий клиент в вебе: «чужие чаты» = демо-лента мокапа, потому что старт живого слоя падал после 501 очереди решений (бар мокапа шёл за демо-делом в уже пустом реестре находок); «чаты не считываются» = конверт платформы `{messages:[…]}` против голого списка сайдкара; «модалка без почты и роли» = `/api/auth/me` отдавал пустой email, а «Личный кабинет» читал ручку только приложения; «не приветствует» = приветствие было завязано на каталог агентов (в вебе 501). Исправлено в `wire113.js` (старт терпит отказ загрузчиков; приветствие, рейл и «Личный кабинет» — имя/роль/почта из `/api/auth/me`; 401 при живой локальной сессии = погасить её и просить войти) и на сервере (`_identity` несёт `email`/`display`). Десктоп: сайдкар 1.0.71 со старой запомненной курсовой сессией получает 401 → оболочка (путь А) сама гасит её и просит войти почтой организации — релиз не нужен. Отклонено: правка `.env` прода (снять `ABOP_EXTRA_JWKS`/`ABOP_DESKTOP_KC`) и данные Keycloak (claims уже несут email/name) — чистка env по отдельному слову. Открыты: refresh-токен realm abop живёт 30 мин (для «запомнить» в десктопе коротко — offline-доступ клиенту `abop-web`); имя владельца в realm abop латиницей («Mikhail Sokolov»).
- 2026-12-19 (14:32–14:50 МСК, то же слово владельца — «делай дальше Отделы») — редактор потолка отдела в «Права доступа» (рабочая копия, ждёт взгляда владельца → слова на коммит и деплой): у admin в карточке отдела есть вкладка «Настроить» — уровень лестницы сегментом («не задан · аналитик · менеджер · поддержка», без admin) и строки каталога тумблерами «в потолке / не в потолке», без срока и без кнопок «отозвать доступ / сессии»; один пакет `PUT /api/rights/departments/{fid}/ceiling` с `If-Match`, заметки сервера («в потолок / изменено / снято») — строкой статуса; сервер отдаёт вкладке весь каталог (`secs`, `levels`; сама строка отдела в «Доступ» не входит), «Что получает» отдела — те же разделы-аккордеоны. Отклонено: отдельная двухколоночная раскладка потолка из мокапа (та же машина черновика, что у субъекта) и срок у строк потолка (решение 5 от 18.12). Проверки: `pw_dept.py` 22/22, регрессии 11/11 + 38/38 + 13/13, сторожа `tests/test_rights_web_screen.py`, `test_потолок_отдела`.
- 2026-12-19 (14:20–14:30 МСК, то же слово владельца — «надо почистить агентов от драфтов, дублей, у нас куча однотипных агентов») — чистка реестра агентов прода: 8 черновиков-мусора отправлены в Лимб обратимо (`agent_store.set_status → retired`, запись `agent.retire` в аудите от имени владельца): пробы авторинга 04–05.10 (`authored-77fa87-*`: status-report, adr, email-draft, черновик-бфт, анализ-идеи, стресс-q3-сводка-по-подрядчикам) и непущенные копии (`authored-4daa76-*`: финаналитик v23, сверь-дорожную-карту v14); список «Агенты» 25 → 17. Не тронуты: старые черновики живых агентов (в списке не видны, цели отката), демо-посевы, системные и копия Димы — по отдельному слову. Отклонено: жёсткое удаление (`DELETE /api/agents/{id}`) и чистка Лимба — только по отдельному слову.

- 2026-12-19 (14:11–14:15 МСК, слово владельца «коммит и деплой делай дальше…») — **выкат `b3c35ca` Путём А** поверх `dc5f139` (сверка до: прод = base по 682 файлам, чужого дрейфа 0): `d96b631` — вход оболочки десктопа только учёткой организации realm `abop` (PKCE-веток в `wire113.js` нет), `b3c35ca` — шторка «Права агента» из паспорта агента. После выката: бандл `56ee8e2b36a9`, env 80, секреты не тронуты, откат `abop-webapi:prev-dc5f139`; стоящие .exe с курсовыми токенами работают до снятия `ABOP_EXTRA_JWKS` (ждёт слова).
- 2026-12-19 (14:0x МСК, слово владельца «вкладка "Что получает" — очень длинный бесконечный список; сделай разделитель, по клику открывается дропдаун с тем, что получает») — «Что получает» = разделы-аккордеоны, свёрнутые по умолчанию, раскрываются по клику (отклонено: сплошной список и пагинация).
- 2026-12-19 (13:25–13:50 МСК, то же слово владельца — «проверь путь авторизации в десктоп приложении: есть ощущение, что там остался путь из обучающего кейлока, а мы должны были перевести всех на кейлок АБОП») — **проверка: ощущение верное, курсовой Keycloak остался в трёх местах; вход оболочки десктопа переведён на учётку организации (рабочая копия, едет Путём А)**. Находки: (1) живая оболочка v11.3 (`desktop/ui/core/wire113.js`, `loginModal`, ветка без веба) входила PKCE-ручкой сайдкара `POST /api/auth/login` = курсовой `auth.engineer-ai.pro/realms/ai-product-engineer` + GitHub; модалка org-входа от 16.12 жила в ядре `app.js`, которое оболочка не грузит (Electron открывает только `index.html`) — в .exe она не доходила никогда; (2) прод `.env`: `ABOP_EXTRA_JWKS` доверяет курсовому issuer, `ABOP_DESKTOP_KC` + `_CLIENT=portal` ведут туда же запасной вход тонкого клиента; (3) сайдкар: константы `KC/MCP/PORTAL/CLIENT`, PKCE `login()`, ветки refresh/logout не-org. Рабочий путь ABOP на месте: `/api/auth/login` (realm `abop`, `ABOP_ORG_LOGIN=abop`), 8 учёток. Сделано: диалог входа — одна форма на веб и десктоп (логин/пароль → сайдкар `/api/auth/org-login`), PKCE-ветки в оболочке нет; сторож `tests/test_desktop_login_gate.py::test_вход_только_учёткой_организации`; Playwright: десктоп-режим 10/10 (`_deck_tmp/login_desk_check.py`), веб-врата 16/16. Ждёт слова: снять с прода `ABOP_EXTRA_JWKS` и `ABOP_DESKTOP_KC`(+CLIENT) с пересозданием контейнера (условие 16.12 — живой вход Димы email-учёткой); чистка сайдкара — релиз 1.0.72; после выката вход в десктоп только с паролем учётки realm `abop` (курсовые GitHub-учётки без пароля не войдут).
- 2026-12-19 (13:02–13:22 МСК, слово владельца «коммит и деплой, делай дальше и проверь путь авторизации в десктоп приложении…») — **выкат `dc5f139` на прод: шаг 3 прав — API `/api/rights/*` и экран «Права доступа» в веб-платформе**. Коммит `dc5f139` (14 файлов; `server/web_api.py` и этот журнал — частично, правки соседних сессий не тронуты), без пуша. Выкат: сверка — прод = `38ddbee`, чужого дрейфа 0, обновились ровно 9 файлов (`server/rights/*`, `server/web_api.py`, `webapp/index.html`, `webapp/src/*`); SQL-ветки шага 3 (amend, эпоха, заявки) прогнаны на локальном PG 18 и на прод-PG в транзакции с откатом (`C:\Temp\abopops\rights_prod_check.py` — 12/12, проверочный tenant пуст); health-ok, `/api/rights/*` без токена 401 (16 путей в `/openapi.json`), md5 в контейнере = архиву, админ-API Keycloak настроен (realm `abop`: 8 людей, 34 агента, 11 отделов), 0 traceback, `.env` md5 не тронут, `.deployed-commit` = dc5f139, бандл тонкого клиента `86f4966ea3c4` без изменений; откат — образ `abop-webapi:prev-38ddbee`.
- 2026-12-19 (≈10:00 МСК, слово владельца «Порядок такой…») — **права доступа — только веб-платформа**: настройка прав агента — из карточки агента, механика как в мокапе сейчас (шторка со вкладками); в левом сайдбаре отдельный пункт «Права доступа» с тремя вкладками Пользователи · Агенты · Отделы; вкладка «Права» из Админ-панели убирается и переезжает туда по согласованному дизайну (мокап `ABOP_V7_ACCESS_MOCKUP.html`). Порядок: шаг 3 API `/api/rights/*` → экраны по одному с подтверждением. Отклонено: экраны прав в тонком клиенте/десктопе (§8 плана имплементации — правится), отдельный мокап трёх вкладок не нужен.
- 2026-12-19 (09:35–09:50 МСК, слово владельца «а коммит и деплой и релиз новый») — **выкат `38ddbee` на прод + релиз desktop-v1.0.71**. Коммиты: `b581d72` врата входа тонкого клиента (слово 17.12, возвращены 1:1, сторож `tests/test_desktop_login_gate.py`), `13add61` сторож таблицы мокапа разворачивает ленивые `_IncludedRouter` FastAPI ≥ 0.162, `0058a50` журнал, `38ddbee` версия 1.0.71 (`package.json`, `package-lock.json`, `sidecar/config.py`, `RELEASE_DISCIPLINE.md`) — повод: сайдкар после v1.0.70 (`78b2edc`, `finding_history`). Пуш `0d82623..38ddbee`; тег → Windows за 4 мин → dispatch mac (run 50455335892: arm64 3:42, x64 10:53) → релиз `v1.0.71`: exe, dmg/zip arm64+x64, `latest.yml`, `latest-mac.yml`. Выкат: сверка — прод = `001fe02`, чужого дрейфа 0, обновились ровно `wire113.js` и `v113.css`; health-ok, `/openapi.json` 200, `/api/findings` без токена 401, 0 traceback, `.env` md5 не тронут, `.deployed-commit` = 38ddbee, бандл `/desktop-ui-bundle` `c1b3cc019e24` → `86f4966ea3c4`, прод = HEAD по 684 файлам; откат — образ `abop-webapi:prev-001fe02`. CI `ci` и `web-smoke` зелёные. Вопрос «где дизайн агентов и вкладки Управления доступами в веб-платформе»: только мокап `docs/ABOP_V7_ACCESS_MOCKUP.html` и планы — в `webapp/` не переносился (перенос не согласован 17.12; план ведёт экраны в тонкий клиент, шаг 7 и §8.8); мокап трёх вкладок ждёт слова.
- 2026-12-19 (09:5x МСК, слово владельца «пуш и деплой») — **пуш main до `0d82623`**; выкат не повторял: после выката `001fe02` (18.12) менялись только `devlog.md` и `docs/`, сверка md5 — прод = HEAD по всем 684 файлам путей выкатки, `.deployed-commit` = `001fe02`, `.env` не тронуты. CI: `web-smoke` зелёный; `ci` красный по двум причинам — не поднят релиз десктопа 1.0.71 (job «десктоп») и сторож таблицы маппинга не разворачивал ленивые `_IncludedRouter` свежего FastAPI (CI и образ ставят `fastapi>=0.115` без пина, на проде 0.168.3); сторож исправлен, коммит — по слову.
- 2026-12-19 (вопрос владельца «где размытие фона тонкого клиента») — **врата входа возвращены в рабочее дерево**: врата 17.12 (ниже) были сделаны только в рабочем дереве main и 18.12 выпали — коммит F09 (`78b2edc`) перезаписал `wire113.js` и `v113.css` версией из другой копии, на прод ушёл клиент без врат. Восстановлены из бэкап-патча `_deck_tmp/_main_dirty_backup_20261218-1705.patch`, логика без изменений; `_deck_tmp/gate13_check.py` — 16/16; добавлен сторож `tests/test_desktop_login_gate.py`. Коммит и выкат `/desktop-ui` — по слову. Урок: после очистки грязного main под merge сверять, что из бэкап-патча вернулось.
- 2026-12-19 (10:0x МСК, слово владельца «калькуляторы МИРА переиспользовать как инструменты отдела через МСР сервер + другие системы для хранения информации») — **калькуляторы МИРА становятся инструментами отдела продуктового менеджмента через MCP-сервер**: чистое расчётное ядро pmhucks без Supabase и интерфейса, один пакет — stdio в воркспейсе и реестр MCP в ABOP (scope = отдел). Хранение результатов — в системах платформы, не в сервере; раскладка по системам — предложение в `docs/PRODUCT_DEPARTMENT.md` §3a. Отклонено: калькуляторы только страницей в браузере; переписывание формул внутрь навыков.
- 2026-12-19 (10:2x МСК, слово владельца «запрос по крону [на Hugging Face] и возвращал актуальные данные; полная архитектура переноса МИРА в семье агентов продукт») — **справочники моделей, цен и курсов обновляются кроном, а не правкой файлов**. Уточнение по фактам: HF даёт только каталог open-source моделей (в МИРА так и есть: pg_cron → `hf-models-sync`); `cost-benchmarks.js` и курсы — статичные, цены API и курсы тянутся из других открытых источников. Конструкция (рецепты `ref_*` в Data Plane с расписанием, MCP `mira-calc` читает справочники без своего хранилища, ростер семьи 7+1) — предложение в `docs/PRODUCT_FAMILY_ARCHITECTURE.md`, ждёт слова. Отклонено: перенос pg_cron/Supabase; правка цен руками в коде.
- 2026-12-19 (10:4x местное = 07:4x МСК, слово владельца «дождёмся завершения работы по правам соседней сессии, чтобы делать уже поверх вставших новых правил и методов») — **реализация семьи «Продукт» строится поверх вставших прав доступа**: старт после завершения прав соседней сессией; семья, агенты, MCP-клиент и расписания заводятся только новыми методами (эффект резолвера, `created_by_sub`, сервис-аккаунты, гейты G2/G4/G5/G7/G8). Не ждёт прав и готово по слову «шли»: пакет `mira-calc`, тексты навыков, пакет вертикали. Разбор 11 курсовых навыков (что делают, держатель, поток, тулы, артефакт) — `docs/PRODUCT_FAMILY_ARCHITECTURE.md` §5.1. Отклонено: параллельная реализация до вставки прав с переделкой доступа потом.
- 2026-12-19 (11:1x местное = 08:1x МСК, слово владельца «ABOP AI Product Manager — первый полноценный профессиональный сценарий платформы, вокруг которого проверим практически все заложенные архитектурные гипотезы»; «способ ограничить scope»; «ты сам являешься целевым пользователем») — **первая профессиональная вертикаль = рабочее пространство продуктового отдела** (ассистенты по ролям, общие знания, навыки, инструменты, процедурная память), а не агент с промптом; **одно направление до зрелости вместо десяти параллельных**; владелец — целевой пользователь, ежедневная проверка на реальных задачах. Внешний аудит репозиториев abop и pmhucks сверен по коду (15 навыков, память, RBAC моделей, цепочки, переиспользование pmhucks) — `docs/AI_PRODUCT_DEPARTMENT.md`; порядок прежний — поверх вставших прав. Ждут слова: нарез ростра (6 профессиональных ролей + супервайзер), трекер (Jira/Redmine), поисковый API, STT.
- 2026-12-19 (13:3x местное = 10:3x МСК, слово владельца «пока ничего не делай… сделать менеджер паролей на локальной машине… потом почистим репы и хвосты, но сначала то, до чего можем дотянуться») — **порядок по секретам**: ротация ключей и чистка истории pmhucks отложены; сначала — использовать найденные доступы для сборки вертикали «Продакт» (RouteAI, RapidAPI через реле, данные МИРА, HF, GitHub, Resend, Adzuna), отдельная задача — локальный менеджер паролей вместо `cd.docx`/`1.txt`. Проверено 19.12: RapidAPI с прода отвечает 451 (как и из Supabase) — нужен реле (у МИРА — Vercel `api/market.js` под пользовательским JWT).
- 2026-12-19 (13:2x местное = 10:2x МСК, слово владельца «идём по двум веткам… ставим KeePassXC» + «делаем отдельный реле на Версель + расширяем источники из открытых») — **источники для отдела «Продакт»**: отдельный реле на Vercel (свой сервисный секрет, не пользовательский JWT МИРА; вариант «второй auth в `api/market.js` МИРА» отклонён — не смешиваем код продуктов), источники — RapidAPI (9 продуктов МИРА) + открытые (исследование 19.12); секреты источников — в OpenBao (`secret/abop/sources/*`), не в env и не в пакете; **менеджер паролей — KeePassXC** (локальная БД, перенос `cd.docx`/`1.txt` скриптом со сверкой sha8, мастер-пароль — только владельцу в локальный файл); ротация ключей и чистка репозиториев — по-прежнему после вертикали.
- 2026-12-19 (14:1x местное = 11:1x МСК, слово владельца «делаем отдельный реле на Версель + расширяем источники из открытых») — реле выкачено: Vercel-проект `abop-relay` (команда MIRA, iad1), `https://abop-relay.vercel.app` открыт для машин, адреса деплоев закрыты Vercel Authentication (не снимал — решение владельца); 15 источников: 9 RapidAPI МИРА (host/path зашиты, клиент шлёт имя + плоские параметры), google_news, wikidata, openrouter_models, moex_iss, reader, jina_search (нужен JINA_API_KEY). Проверено с Vercel: news/google_news/wikidata/openrouter/reader 200; moex_iss из Vercel закрыт → MOEX с server-1 напрямую по http. Ключ реле в KeePass (Инфраструктура), в OpenBao прода — по слову. Runbook `Desktop/abop-relay/DEPLOY.md`; MCP к источникам не делаем — встроенные инструменты ABOP после прав.
- 2026-12-19 (14:2x местное = 11:2x МСК, слово владельца «делай проверки, ключ реле в опен бао, Браво заведу») — разрешены read-only прогон 24 встроенных инструментов на проде (`docker exec` в `abop-webapi`) и запись `secret/abop/sources/relay` в OpenBao (`abop-relay/ops/openbao_sources.sh`, значение файлом); поисковый ключ — Brave Search API заводит владелец (Free: $5/мес кредита, нужна карта; запасной вариант без карты — Serper), ключ передаётся файлом + запись в KeePass, идёт в env Vercel `BRAVE_API_KEY` и источник `brave` реле.
- 2026-12-19 (14:5x местное = 11:5x МСК, владелец передал файл-экспорт `brave-api-key-*.json` — «прочитай») — **ключ Brave Search API подключён**: записан в env Vercel `BRAVE_API_KEY` (деплой `dpl_6m2nFHCjJ9u3WXJaSYfSDqEYYkcT`; источник `brave` реле — 200 за 1,3 с; в health 15 доступных, недоступен только `jina_search`) и в KeePass (запись «Brave Search — API-ключ» добавлена в базу без пересборки, мастер-пароль прежний). В OpenBao/ABOP ключ Brave не кладём — он нужен только реле; пересборка базы KeePass отклонена (меняла бы мастер-пароль). Файл-экспорт в «Загрузках» с ключом в открытом виде — удалить по слову. Попутно: `moex_iss` из Vercel ответил 200 (раньше 502) — нестабильно, MOEX для расчётов брать с server-1.
- 2026-12-19 (16:5x местное = 13:5x МСК, слово владельца «давай делай, в параллель можно докручивать скиллы») — источники отдела «Продакт» сделаны встроенными тулами в отдельном модуле `server/source_tools.py` (`web_search`, `web_reader`, `market_intel`, `open_data`; регистрация — 4 строки в `skill_tools.py` + диспетчер после guardrails; 16 тестов), реле почищено от мёртвых источников (`trends`, `trends_alt`, `jobs_yc` — YC Jobs API закрыт, вакансии YC теперь HN Algolia), 11 курсовых навыков переписаны под отдел (фронтматтер `tools:`/`families:`, секция «Интеграция»). Отклонено: ставить тулы в чужой код прав доступа, выкатывать и коммитить без слова. Рабочая копия; `docs/PRODUCT_SOURCES_TOOLS.md` §7.
- 2026-12-19 (17:3x местное = 14:3x МСК, слово владельца «тир 1 ок») — **общие инструменты каждому навыку**: пять stdlib-тулов без сети (`calc`, `dates`, `convert`, `validate`, `text` — `server/common_tools.py`, множество `COMMON` в `tools_for`: приходят во всех трёх ветках, во frontmatter перечислять не надо); числа считает инструмент, модель передаёт только данные. Тяжёлые библиотеки — в существующие образы тулбоксов (science/`расчёт-python`: sympy, scikit-learn, exchange-calendars, holidays, pint, phonenumbers, stdnum; песочница: matplotlib, num2words, babel; tables: xlsxwriter, formulas; docs/pdf: docxtpl, pypdf; ≈ +0,45 ГБ диска, импорт +23…146 МБ, пик science под нагрузкой 265 МБ при лимите 512m — замеры одноразовыми контейнерами без сети). Пересборка образов, `память: 384m` в расчётных записях и ≤2 параллельных тяжёлых тулов — по слову. Хост server-1: RAM доступно 3,9 ГБ, swap занят 3,2 из 4 ГБ, диск 84% (13 ГБ свободно). Отклонено: pyarrow (82 МБ) без надобности; отдельный профиль-образ — семи существующих хватает. Открыто: реестр `тул` на проде не сверен (нужен `docker exec` или UI). Попутно согласованы графы отчётов после переписания навыков (`вопрос_студенту` → `вопрос_заказчику`, `вопрос_студента` → `вопрос_интервьюера` в `template.json` и `reports/index.json`), мера подбора сохранена (31/31: из описания `mlsdd-writer` убрано слово «спецификация» — уводило проверку спеки от `spec-reviewer`).
- 2026-12-19 (17:3x местное = 14:3x МСК, слово владельца «проверить вызов навыка из чата… шаблоны отчётов дополнить… инструмент в чате — нативно как навык, без формы вставок») — **инструмент в чате как навык**: чип в композере, материал — сообщением. Проверка чата: сырых `*`/`-` нет ни в десктопе, ни в тонком клиенте (`md()` в `desktop/ui/modules/chat/panel.js`); в вебе навык не нативен — тело не грузится, пять статических подсказок → грузить тело навыка. Отчёты: 42 поля шаблонов не показаны в сшитых формах (`C:\Temp\abopops\report_gap.txt`) → добавить разделы. Отклонено: диалог «вставок» (`ТУЛ_ПОЛЯ`) — форма на клиенте.
- 2026-12-19 (18:1x местное = 15:1x МСК, слово владельца «продумай механизм — инструмент появляется в веб-платформе и добавляется сразу в десктоп/тонкий клиент») — **инструмент без пересборок**: платформа владеет всем (каталог с контрактами, промпт, исполнение), клиенты — только рендер. Единый каталог `GET /api/tools` с JSON-схемами аргументов (встроенные ∪ записи `тул`), цикл tool-calling в `/api/chat/stream`, сайдкар — прозрачный релей (один релиз .exe, дальше тулы/события приезжают без пересборки — Путь А), `capabilities` для старого сайдкара. Встроенный тул = код → только деплой сервера. Отклонено: контракты на клиенте, релиз клиента под каждый тул.
- 2026-12-19 (18:3x местное = 15:3x МСК, слово владельца «согласен полностью») — **механизм инструмента в чате реализовывать сразу, не дожидаясь агента тира 1**: каталог с контрактами и цикл tool-calling в `/api/chat/stream`, тело навыка в веб-чате вместо статических подсказок, форма «вставок» убирается; релиз .exe сайдкара-релея — по слову. Отчёты шести форм дополнены по переписанным навыкам (29 полей, пробел 0). Отклонено: ждать агента — файлы не пересекаются (`common_tools.py`, `skill_tools.py` против `chat.py`, `tools.py`, `panel.js`, сайдкара).
- 2026-12-19 (15:2x местное = 12:2x МСК, слово владельца «давай делай, в параллель можно докручивать скиллы для агентов») — **старт кода ABOP до конца прав**: встроенные инструменты источников `web_search` / `market_intel` / `web_reader` / `open_data` — новым модулем с минимумом регистрации в `server/skill_tools.py` (у соседа впереди G6 в `skill_tools.py:446,543`), тесты отдельным файлом; параллельно — перекладка 11 курсовых навыков отдела (id и списки инструментов сохраняются). Отклонено: ждать шагов 1–6 прав (экраны и API уже на проде, пересечение по файлам мало). Семья `product`, ростеры и `mira-calc` — после шага 2 соседа (реестр семей). Коммит/деплой — по слову, частичным staged.
- 2026-12-18 (20:2x МСК, слово владельца «коммит и деплой поправь тесты если они актуальны») — **выкат `001fe02` на прод**: 78b2edc (карточка F09 в дизайн-коде + починка `/openapi.json`), 18c459e (шаг 0 прав), b454076 (два сторожа подогнаны под код — оба актуальны, падали из-за хрупкости самой проверки, не продукта). До выката сверка: прод = 9493bee, чужого дрейфа нет; схема `rights_*` сперва прокатана на прод-PG (16.14) в транзакции с откатом. После: health-ok, `/openapi.json` → 200, шесть таблиц `rights_*` пустые, 0 traceback, `.env` не тронуты. `ops/` в архив не входил: там на проде живые правки соседней сессии. Откат — образ `abop-webapi:prev-9493bee`. Пуш и релиз десктопа не названы — не делал.
- 2026-12-18 (слово владельца «переходим к реализации этапа 0 по доступам на беке») — шаг 0 плана прав (`docs/ACCESS_RIGHTS_IMPL_PLAN.md` §9): один стор `rights_*` и чистый резолвер в `server/rights/`, без гейтов — прод ведёт себя как раньше, таблицы создаются пустыми при старте. Слои org → отдел (потолок) → роль@отдел → субъект: строка субъекта не поднимает выше потолка (`exceeds_ceiling`), `deny` терминален, `admin` только из Keycloak; аудит append-only триггером, ревизия в одной транзакции с записью. Отвергнуто: править старые гейты сразу (сначала неделя тени — шаг 1) и выдавать `role=admin` строками. Тесты: 13 резолвера + стор на памяти и на настоящем PostgreSQL (`ABOP_TEST_PG_DSN`). Выкладка шага — отдельным словом.
- 2026-12-18 (слово владельца, «запускай исправления и коммить») — карточка доказательств F09 в дизайн-коде (решение primary, заголовок без суммы, первый экран по мокапу, иерархия, цикл решений с «Отложить» и «Историей решений») коммитится; выкат на прод и релиз десктопа — по отдельному слову. Без релиза десктопа UI приезжает бандлом, две новые ручки сайдкара в приложении 1.0.70 отвечают «нужна новая версия» до следующего релиза. Заодно починен `/openapi.json` (ленивый импорт `StreamingResponse` в `routes/departments.py`, не F09). G11 (проверка отдела в `decide-batch`) не включается: список реестра ещё не срезан по отделу, иначе «выбрать все → решить» ломалось бы у менеджера отдела — шаг 1 плана прав, сначала тень.
- 2026-12-18 (слово владельца «делай по наблюдаемости») — Loki уведён с `network_mode: host` на bridge-сети с портом только на `127.0.0.1` (3100 был открыт из интернета — логи ABOP без авторизации); в Grafana провижинится datasource `Loki` (ссылка «Loki» в рейле платформы смотрела на несуществующий источник). Отвергнуто: анонимный Viewer в Grafana (публичный :3300); сброс пароля админа Grafana — только по отдельному слову; сброс пароля Coder `owner` снят — см. строку про авторефреш.
- 2026-12-18 (слово владельца «авторефреш делаем, как сделаешь сделаем пересоздание воркспейса») — админ-токен Coder (сессия `owner`, 24 ч; истёк 17.12) продлевается systemd-таймером `coder-admin-refresh` на server-1: вход учётными данными из `users.json` (JSON-логин), запись токена на место, мост `abop-coder-sso:2` перечитывает файл. Отвергнуто: сброс пароля `owner` + вечный токен (ломал бы коммунальный доступ; не был поимённо разрешён). После этого шаблон `ai-factory` запушен (образ `:2`), `owner/demo` пересоздан, история opencode перенесена в persist. Подробности — fabric-gateway/DEPLOY.md.
- 2026-12-18 (слово владельца, наблюдаемость) — отдельный дашборд `abop-infrastructure` «серверы · сервисы · воркспейсы», а не расширение `abop-overview`. Показатели хостов — своим textfile-скриптом поверх node-exporter, а не cAdvisor (на этом хосте отдаёт только systemd-юниты) и не node-exporter на pilot (порт открыт из интернета) — server-2 тянется по SSH с forced command; воркспейсы — из контейнеров Coder (у Coder нет `/metrics`). Числа доложены владельцу.
- 2026-12-18 (слово владельца, чистка server-1) — логи: `json-file` 20 МБ × 5 на контейнер + TTL 14 дней для повёрнутых сегментов (`abop-log-guard.timer`), journald 500 МБ / 30 дней, Grafana и Loki на `warn`; red-team не трогается. Отклонено: только daemon.json (действует после рестарта dockerd) и без TTL (Docker лимитирует объём, но не время). Числа — по умолчанию, владелец просил точный лимит и TTL.

- 2026-12-18 (F09, согласование v3) — карточка находки сохраняет штатную `.sheet13` без бокового режима. В «Отклонениях» и «Объектах 1С и источниках» при числе записей больше двух видны первые две, общий счётчик и нижняя кнопка раскрытия; TXT остаётся полным. Так длинные списки не раздувают карточку. Не выбраны отдельный CSS и показ всех записей по умолчанию. Согласование дизайна не означает выкат.
- 2026-12-18 (слово владельца, рамка оценки дизайна) — клин-дизайн (вложенность ≤ 2 экранов, правая шторка) — требования веб-платформы; на десктоп и тонкий клиент пока не распространяются, как и веб-дизайн. Десктоп оценивается по десктопным дизайнам (`ABOP_Desktop_v11.4_Personal.html`, `ABOP_Desktop_v11.2_Design_Brief.md`, мокап F09 `ABOP_desktop_v11_F09.html`). Отозваны замечания к F09: «лист вместо шторки» (лист `.sheet13` согласован 18.12) и «третий уровень вложенности» (слой объекта есть в мокапе F09).
- 2026-12-18 (слово владельца, карточка F09 → дизайн-код) — пять расхождений карточки доказательств исправлены на живых примитивах без потери содержания: первый экран по мокапу F09 (caseTop → симптом → «Отклонение | Эффект» в две колонки → подсвеченное «Что проверить первым»; «Контекст» и пустые «Нет данных» скрыты на экране, в TXT остались); в подвале решение — primary, скачивание пакета — outline (primary только когда решать некому); цикл «Признать группу → Сообщить об исправлении → Проверить повторно» (реальный `/verify`, закрытая находка сначала возвращается в реестр), «Отложить» — слой с обязательной датой, «История решений» — слой записи реестра (новая ручка `GET /api/registry/findings/{id}` + маршруты сайдкара + строки `_КАРТА`). Отклонено: отдельный CSS карточки (одна строка `#dlg .cols13` на ≤620px в `v113.css`), менять правила `решение()` в реестре. Коммит и выпуск — только по отдельному слову.
- 2026-12-18 (слово владельца, §8.4 плана прав) — «Права агента» в `docs/ACCESS_RIGHTS_IMPL_PLAN.md` — про веб-платформу, не про десктоп и тонкий клиент; часть плана про десктоп/тонкий клиент оценивается по десктопным дизайнам. Сам план не переписывался.
- 2026-12-18 (викторина, раунд 4 — план имплементации, часть 3) — «Права» из паспорта агента — вторым слоем той же шторки с «назад» (как слои диалога в проде), не отдельной шторкой; у таблиц прав колонка `tenant`; контракт ошибок — единый для всех ручек: машинный `detail = {code, why}`, разбор в общем `api()` — отдельный шаг после коммита F09 (отклонено: машинный `detail` только у ручек прав).
- 2026-12-18 (викторина, раунд 4 — план имплементации, часть 2) — у потолков отдела срока нет (срок — только у личных выдач и доп. ролей); общий агент («кому доступен») — срок обязателен, «бессрочно» явным выбором; человеку без отдела доступны модели и инструменты уровня организации. Принято по умолчанию, против возражений не вызвало.
- 2026-12-18 (викторина, раунд 4 — план имплементации, часть 1) — потолки отделов правятся сразу, с ревизией, историей и откатом (отклонено: черновик → публикация); доп. права агента — как у человека, не выше `support`; системные агенты настраивают и запускают только админы; руководитель отдела — поле реестра `head_sub`, потолок правит только admin, руководителю — письмо на почту (отклонено: руководитель правит сам; атрибут кадров).
- 2026-12-18 (слово владельца, мокап «Права агента») — права агента открываются выезжающей шторкой справа (механика паспорта агента: панель во всю высоту, выезд), разделы внутри — вкладками. Отклонено: модалка по центру с раскрывающимися разделами (версия 18.12 до обеда); дропдаун вместо вкладок.
- 2026-12-18 (викторина, раунд 3) — человек просит доступ из «Мои права» (чтение у всех): у заблокированной строки «Запросить» (что · зачем) → админу сразу, руководитель — в копии; видимость: админ — раздел целиком, руководитель — «Пользователи» своего отдела (чтение) и подача заявки, все — «Мои права»; конец срока: за 7 дней уведомление, в дату право гаснет, строка «истекло», сессии не трогаем, продление — новая заявка; уведомления — ботом в чат (админу — заявка, создателю и человеку — решение, за 7 дней — срок, отзыв и принудительный выход — человеку). Отклонено: заявка только через руководителя и только письмом админу; раздел только для админа; гашение срока с закрытием сессий и автопродление; уведомления только в разделе и почтой. Полное описание сценариев — `docs/ABOP_V7_ACCESS_PLAN.md` «Сценарии взаимодействия».
- 2026-12-18 (глобальное указание владельца, дизайн) — новые разделы и модалки собираем на примитивах, формах и цветах действующего прода, без отсебятины: скругления и элементы — оттуда, максимум переиспользования. Новый элемент — только если в проде нет эквивалента, и тогда из тех же токенов (радиус, цвет), не придуманный.
- 2026-12-18 (викторина, раунд 2) — потолок отдела правится теми же строками-тоглами (панель «Настроить»: роль — сегментами вверху, строки сгруппированы по типу ресурса) — один редактор для человека, агента и отдела; в разделе «Права доступа» строка агента открывает правую панель «Что получает / Настроить» с теми же строками (не модалку); отказ админа → строка возвращается в замок с мелкой строкой «отказ · дата · причина», подать снова можно сразу; срок в редакторе с тоглами выбирается в строке сразу после включения (строка янтарная, «Сохранить» не активна до выбора), у каждой доп. роли свой срок. Отклонено: матрица «роль × ресурс» и вид «по роли на экран»; модалка и «панель + кнопка» для строки агента; состояние «отказано» без повторной заявки и отказ только в уведомлении; срок в подвале одним местом и в модалке подтверждения.
- 2026-12-18 (викторина, раунд 1) — админ в новой модели = суперпользователь: проходит любую проверку прав, видит все отделы (как сегодняшний уровень admin); заявки — четвёртая вкладка «Заявки» со счётчиком, карточка «кто · что · зачем» → «Выдать» / «Отказать»; срок при выдаче обязателен — «Выдать» не активна, пока срок не выбран, умолчания нет; «Отозвать доступ» снимает личные выдачи и доп. роли и закрывает сессии, основную роль и отдел из кадров не трогает, подтверждение модалкой со списком. Отклонено: админ только «управляет правами»; фильтр заявок во вкладках и кнопка в шапке; 90 дней или бессрочно по умолчанию; отзыв без закрытия сессий и с блокировкой учётки.
- 2026-12-18 (слово владельца, админы при переезде) — текущие админы получают права админа в новой модели автоматически при миграции (шаг 0: по realm-роли `admin` Keycloak), иначе админ не сможет назначать; содержание админ-роли проработать отдельно — сессия дизайна 18.12 (викторина по разделам и модалкам, которые меняем).
- 2026-12-18 (слово владельца, fail-closed без отдела) — разведка прод-аккаунтов без `department`: отдельная разведка и цикл решений, не сейчас; отделы людям ставит админ; для теста передачи данных из кадров используем подключённый Outline. Не решено: кто назначает отделы в бою (кадры через SCIM или админ) — после разведки.
- 2026-12-18 (слово владельца, блокеры бека прав) — 1 стартовые потолки = срез живого на день перехода, миграция не переносит `*` (попадает в список «выдать вручную»); 2 сущность «отдел» — реестр ABOP (потолки, роли, маршрут, лимит; новый отдел заводит админ ABOP), членство — из кадров, связь по ключу, не по имени; 3 один стор `rights_grants` + резолвер, старые стори — реестры ресурсов, теневой режим 7 дней на каждый гейт; 4 слой прав — на агенте, действует сразу, перевод в другой отдел — только новой версией; 5 порядок бека: общий стор → агенты → человек. Отклонено: пустые потолки, права в версии агента, человек первым.
- 2026-12-18 (слово владельца, порядок включения gate агентов) — сначала аудит всех агентов: дополнить и уточнить контракты; первый фокус — фин- и аудит-агенты, затем собрать отдел продуктового менеджмента целиком (тулы, инструменты, доступы) и доработать его контракты и описания; отдельный воркспейс «Product» для продуктового менеджера; после — теневой режим 7 дней → включение. Отклонено: включение gate до аудита контрактов.
- 2026-12-18 (слово владельца, связка LUDA↔ABOP) — остаётся: LUDA передаёт в ABOP результаты аудитов, при необходимости фиксирует контракты; оба сервис-аккаунта шва (luda-seam, abop-seam) переходят на модель сервисного аккаунта с отделом-владельцем. Что делает связка — описано в руководстве администратора `docs/ABAC_GUIDE.md` §6.
- 2026-12-18 (слово владельца, CI/деплой) — CI проектируем под будущую AI Dev Platform: связка с CAT Factory (задача из Джоры → агент-разработчик → CAT Factory выполняет), деплой — не путём CAT Factory, а сервисным аккаунтом деплоя через платформенный слой ABOP; до того прод-секретов у CI нет, деплой ручной по ssh. Отклонено: деплой кредами CAT Factory.
- 2026-12-18 (слово владельца, хвосты доступов) — сервисный аккаунт = третий тип субъекта (человек · агент · сервисный аккаунт) с обязательным отделом-владельцем, права только allow-list в пределах потолка отдела, роли создателя не наследует; создаёт админ, срок обязателен ≤365 дней. Расписания: срабатывание несёт sub владельца, права пересчитываются в момент запуска, без снапшота; лишение права/увольнение → пауза с уведомлением, возврат или передача — одно действие; системный cron не трогать. Личных лимитов человека нет (лимиты = отдел + вирт-ключ агента); данные управляемым ресурсом не становятся; воркспейс получает человек отдела, ИИ-инструмент внутри работает от его sub. Gate: воркер перепроверяет права в начале прогона; без слоя снаружи — ничего. Отклонено: личные лимиты, снапшоты прав расписаний, ресурс «данные» в этом цикле.
- 2026-12-18 (слово владельца, агенты) — агент создаётся без админа: права при создании — по правам отдела агента и правам создателя; расширение полномочий (инструмент, к которому агент не имеет доступа) — заявка админу, админ решает сам. Переход на новую модель — без автоснимка: «назначим и переделаем просто агентов». Запрошена точная механика настройки прав в модалке агентов и наследования из раздела прав. Отклонено: подтверждение админа при создании агента; автоснимок слоя.
- 2026-12-17 (слово владельца) — срок личного и доп. ролей: лестница как у токенов GitLab/GitHub (7 · 30 · 90 · 180 · 365 дней · своя дата · бессрочно); бессрочный выпуск разрешён, помечается в таблице, уходит вместе с «Отозвать доступ» и кадровыми событиями. «Другой отдел — любой» и «повышение уровня — только доп. ролью» возражений не вызвали — приняты по умолчанию.
- 2026-12-17 (слово владельца «чтобы меньше работы») — упрощение модели человека: основная роль и отдел — из кадров, в ABOP не меняются; админ расширяет только права внутри роли (личное, со сроком и основанием) и добавляет доп. роли — не больше 2 в своём отделе + 1 в другом (пример — продакт-девелопер). Заменяет «админ переназначает основную роль/отдел, до 3 вторых ролей из любых отделов». Предложено, ждёт ответа: «другой отдел» — любой (реестр смежности не заводим); повышение уровня — только доп. ролью своего отдела (надбавка уровня `access_grants` переезжает туда); всё выданное — со сроком, постоянные — год + продление кнопкой.
- 2026-12-17 (слово владельца) — **выдача самим админом**: без второго подтверждения, действует сразу, с неудаляемой записью в аудите (записи аудита только добавляются). **Роль и отдел**: зеркало кадров — база, но админ вправе переназначать основную роль и отдел и добавлять вторые роли (роль × отдел, в том числе из других отделов) — не больше 3. Любая смена роли/отдела закрывает сессии. Отклонено: «роль/отдел в ABOP только чтение» и «второе подтверждение для заявки админа».
- 2026-12-17 (предложение владельца «сохранить виденье») — «Права доступа» отдельным пунктом сайдбара, три вкладки Пользователи · Агенты · Отделы; видение сохранено в `docs/ABOP_V7_ACCESS_PLAN.md` («Видение дизайна выдачи прав»): метамодель «потолок отдела ∩ роль ∩ личное», личное и слой агента редактируются здесь, слои отдела — во вкладках ресурсов, выдача только через заявку → подтверждение админа. Не подтверждено: роль/отдел только чтение; заявка админа без второго подтверждения; мокап вкладок. Не разрешение на выкат.
- 2026-12-17 (слово владельца «fail-closed принимаю; права до уровня support») — **fail-closed**: без отдела — только общее, без семьи у агента — ни одной системы; переход после техсписка заведённых без атрибута. **Потолок личного исключения — support** (все бизнес-роли: manager, support); admin личным не выдаётся. **Экран «Права»**: внешний вид — из `docs/ABOP_V7_ACCESS_MOCKUP.html`; личные исключения — таблицей под общими правами, клин-дизайн: клик по строке выезжает карточкой справа — назначенные права, срок действия каждого, добавить новое, удалить существующее.

- 2026-12-17 (слово владельца — ответы на вопросы по правам человека) — **отзыв**: понижение роли и смена отдела всегда закрывают сессии. **Личное исключение**: заявку подаёт менеджер, подтверждает администратор; подтверждение по логам автоматизировать позже (бэклог). **Источник ролей и отделов**: кадровая система зеркалит через SCIM; ABOP вправе поднять права или дать дополнительную роль после согласования вне системы (заявка/служебная записка) — в личном исключении предусмотреть основание. Без отдела fail-closed — пока не решено (владельцу пояснено).

- 2026-12-17 (слово владельца «без входа можно прокликать все вкладки… надо сделать») — **врата входа тонкого клиента**: без входа оболочка размыта и не кликается (`#app`, `#edge14` → inert), поверх плашка «Вы не авторизованы» + «Войти»; диалог входа открывается над вратами; закрытие диалога без входа в вебе закрывает и вкладку (тонкий клиент открыт из воркспейса ссылкой; иначе браузер не даёт — остаются врата). Сделано: `desktop/ui/core/wire113.js` (`gate13`, `loginDlg13`), `core/v113.css`; проверка `_deck_tmp/gate13_check.py` — 16/16. Не разрешение на выкат.
- 2026-12-17 (слово владельца «идти постепенно… начнём с человека») — **очерёдность по правам**: сначала выдача/отзыв прав человека на беке (предложения согласуются), затем агенты; разрешённые пулы в воркспейсе тянуть после нарезки прав по отделам и ролям; в настройки создания воркспейса добавить поле ключа GitLab/GitHub и git-клиент в образ, при выдаче прав выдавать права на ветку отдела в гите и привязывать её в opencode. Дизайн вирт-ключей отложен до этого.

- 2026-12-17 (слово владельца: выбор «одна панель, 2 вкладки» и «CLEAN за основу целиком» после сравнения с `ABOP_V7_LLM_PROXY_CLEAN.html` партнёра) — **основа мокапа R‑04 — CLEAN партнёра**: 4 экрана LLM Proxy (Каталог · Профили · Доступы · Ключи), диалоги — правые панели, pill-вкладки и карточки «Автороутинг/Эндпоинт» уходят. В «Доступах» строка → одна правая панель с вкладками «Что получает» (клик по ячейке; внутри модели с причинами и маршрут по задачам) и «Настроить»; публикация и история — там же; из CLEAN берём подсветку «кого заденет» через effective, цепочку агента через роль, краткую ячейку. Отклонено: две отдельные панели, модалки по центру, моя основа; кнопку «Проверить для…» над таблицей не берём. Не разрешение на выкат.

- 2026-12-17 (слово владельца «собирай» после вопроса «куда делись люди… может переключатель?») — **рамка вкладки R‑04**: уровень 1 — отделы («Организация» первой строкой, база); уровень 2 — переключатель «Роли · Люди · Агенты» (по умолчанию «Роли»), колонки одни: название · «Что получает» с пилюлей режима · «настроить»; четыре диалога (слой / проверить для / публикация / история); черновик внутри строк. Люди — личные надбавки и смена роли/уровня (→ Keycloak), агенты — AgentGrant, цифровой сотрудник — вид строки в «Агентах» (H4). Сначала рамка с пустым содержимым, наполнение — отдельным шагом.

- 2026-12-17 (слово владельца: «клин дизайн, вложенность не больше 2 экранов»; «Отдел → Роль внутри отдела: первый экран — отделы с пермишенами и настройкой, клик по отделу — роли с такими же настройками»; матрицу «отдел × роль» и показ черновика — интегрировать в таблицу «Правила» или убрать; карточку «пул по умолчанию · назначение выбирает маршрут» убрать — это вкладка «Маршрутизация» LLM Proxy) — **структура вкладки R‑04 «Маршрутизация»**: два уровня «Отделы → Роли отдела», одна и та же строка-настройка на обоих; черновик — внутри строк таблицы, без отдельной полосы; «Проверить для» — по клику на «что получает» строки; матрица и карточка назначения пула убраны. Отклонено: отдельные полосы/карточки поверх таблицы и раздел «Доступы» из 5 экранов.

- 2026-12-17 (слово владельца: «роли и отделы заводятся в Keycloak как атрибуты учётки → бек наследует пермишены», «пул на каждый отдел — глобальные настройки по ABAC, RBAC режет по пользователю и роли», «три субъекта доступа: сотрудник, агент, цифровой сотрудник») — **оси доступа**: отдел = потолок ресурсов (ABAC, пул моделей и MCP отдела), платформенный уровень = действия в системе (realm-роли analyst…admin), профессиональная роль = сужение внутри отдела; агент наследует отдел человека, но имеет свои права на действия; цифровой сотрудник наследует отдел и роль без отдельного слоя. Места хранения и разбиение экрана «Доступы» — предложение, ждёт согласования. Не разрешение на выкат.

- 2026-12-17 (слово владельца «с планом согласен, сделай мокап») — **план доработки R-04 в «Маршрутизации»** согласован по порядку: (1) три состояния слоя — наследовать / списком / запретить всё — + группы `local/*`, `pool:…`; (2) серверный `effective` → «Проверить для» + матрица роль × отдел с подсветкой ∅; (3) редактор одного слоя с фильтрами контур/цена/провайдер вместо стены чипов; (4) черновик → ревизия → откат; (5) прогоны под политику; (6) назначение пула «роль × отдел». Пункт 5 меняет модель для ограничённых — отдельного слова не было, остаётся отдельным решением. До реализации — мокап «как ляжет» на оболочке v7 (`docs/ABOP_V7_ACCESS_MOCKUP.html`, переключатель «сейчас ↔ предложение»).

- 2026-12-17 (слово владельца «запрет менять путь кодекса… чисто бековые изменения без изменения модели и типа транспорта») — **доступ: только серверные правки того, что веб показывает пользователю**, по действующей политике R-04; путь Codex и воркспейсы (fabric-gateway, общий ключ) не трогаем; модель и тип транспорта (нестрим/SSE) не меняем. Отклонено: этап 4 плана (перевод Codex на управляемый маршрут / отключение в профиле) и перенос экранов мокапа на фронт.

- 2026-12-17 — Мокап «Права / LLM Proxy / MCP Proxy» дорабатываем поверх оригинального `ABOP_web_v7.html`: сохраняем оболочку, навигацию и компоненты v7. Отдельная трёхэкранная оболочка отклонена владельцем: она меняла исходный стиль. Это решение по мокапу, не разрешение на выкат.

- 2026-12-16 (14:2x, слово владельца «делай сразу в новом проекте не клади в абоп заведи другую папку по названию нового репозитория на гите который мы под это завели») — **демо-контур воркспейсов = отдельный репо fabric-gateway** (Desktop/fabric-gateway → github.com/mkhlsokolenko-ai/fabric-gateway, private, R-06). Каркас собран: образ `abop-codex-ws:1` (Codex CLI musl-бинарь + ttyd + git, юзер ws, entrypoint копирует RO-том /communal/auth.json в $HOME — общий вход, личные сессии), фабрик `abop-ws-factory:1` (docker:cli + python3-stdlib, без FastAPI — ноль зависимостей; гейт X-Factory-Token, идемпотентное создание `fg-ws-<uid>`, порты 9100+, WS_MAX=20; сбои docker → 502 с текстом, healthz не 5xx-обрывается). Интеграция ABOP: `server/routes/workspaces.py` (POST/GET/DELETE /api/admin/workspaces, support+, аудит, 501 без env ABOP_WS_FACTORY — паттерн SCIM), кнопка «⌨ Воркспейс» в карточке юзера бота (`uw:<uid>`), routes.json+ABOP_API.md обновлены; тесты 8+2, полный парк 3740 passed. Развёртывание и живой тест Codex — по слову (нужно от владельца: auth.json коммунального аккаунта, egress — RU-IP прода блокируется ChatGPT).

- 2026-12-16 (14:1x, слово владельца «выкатывай и деплой») — **выкат fe293bd путём А**: вход тонкого клиента перевёрнут под заведённую организацию — `webLogin13` (wire113.js) первым идёт в `/api/auth/login` (realm abop, канон с 16.12: там учётки ABOP и их чаты), аккаунт приложения (`ABOP_DESKTOP_KC`, курсовой KC) — ветка только контуров без организации (501); отказ организации, кроме «не заведена», аккаунтом приложения не подменяется. Корень случая Димы: он пробовал тонкий клиент 10:05–10:13, ДО выката org-входа (10:4x) — маскированный 501-отказ выглядел как «неверный пароль»; после выката не пробовал. Гайд администратора (§4 + сноска идемпотентности) перевёрнут, PDF пересобраны. Смоук прода: wire113 c org-first, `/api/auth/login` 401 (не 501), гайд «канон веб-версии» на проде; полный pytest 3730 passed + 1 xfailed.
- 2026-12-16 (14:1x, слово владельца «gpt.qa — тестовый акк и он не нужен») — **gpt.qa в realm abop НЕ заводим**: его курсовой вход в веб после org-first закрыт, это осознанно (аккаунт тестовый, не живой). `ABOP_EXTRA_JWKS` снимаем после живого входа Димы email-учёткой (Дима «потом отпишется»).
- 2026-12-16 (14:1x, слово владельца: встреча с холдингом во вторник 22.12, демо-сценарий «без обвязки, но рабочий») — **демо-контур вторника**: (1) регистрация через ТГ-бота → (2) появление в веб-платформе → (3) раздача прав из бота — всё готово (бот v3 + admin-руки); (4) НОВОЕ: воркспейс-фабрика — докер-контейнер с Codex CLI и коммунальным ChatGPT-аккаунтом (подписка, auth.json read-only, без KG-прокси и квот — «пилотный вход» R-05), вход по ссылке-токену; (5) агенты через толстый/тонкий клиент — готово. Разбор Диминого входа: PKCE/Google = запасная ветка, «чатов нет» = 29 тредов на канон-субе `23b1808d`, dizork-суб пуст; агенты/ОДДС видны любому (dp_recipes без владельца).

- 2026-12-16 (00:2x, слово владельца «коммит и деплой») — **выкат 41456c2 путём А** (R-01 «хвосты аудита десктопа» закрыт): v113.css — все 10 data:font/woff2 → `url(../fonts/…)` (md5 прода = репо bdaf8123…, css 247→70 КБ), +2 woff2 (Manrope-200 cyr/lat); browser-дым: 6 woff2-запросов ×200, **font-ошибок 0** (было ~150 OTS-шумов; остаток консоли = задизайненные 501/404). Compat-руки: `GET /api/llm-status` (кебаб-алиас живой /api/llm/status внутренним форвардом; 401 без токена — жива, была 404×15) и `GET /api/ui/version` (веб-кэша нет — «актуально», чип/тост не показываются). Гайд 4.4 + список недоступного в вебе, PDF пересобраны. Полный pytest 3683 passed + 1 xfailed (один fail — сторож поверхности на новые ручки: осознанно, routes.json + ABOP_API.md обновлены). 4 трёхшаговых перехода аудитора проверены вживую: «Настройки» = дровер поверх рейла, реплей кликал кнопки под панелью — **не дефект**. **Грабля закрыта**: `.gitattributes` `desktop/ui/** text eol=lf` перекрывал `*.woff2 binary` (позже = сильнее) — woff2 с байтами 0D 0A в сжатых данных тихо портился при `git add` (поймано сверкой md5 блоба); фикс `desktop/ui/fonts/** binary` + перезаливка, все 30 woff2 сверены байт-в-байт, архив выката проверен до отправки.
- 2026-12-15 (23:38, слово владельца «репо сразу делаем, может быть пустым пока; ключ это подписка а не АПИ в этом и запутка; проксирование где будем брать в Киргызии?») — **порядок первого шага: репо первым** (вместо моей рекомендации «выемка после GATE-2»; состав шагов R-04/R-05/R-06 не меняется). Создан приватный репо **github.com/mkhlsokolenko-ai/fabric-gateway** (пустой каркас с README). **Upstream пилота = подписка ChatGPT, НЕ API-ключ** — следствия: официального API нет, проксирование веб-сессии = ToS-риск и хрупкость (Cloudflare/Arkose) → пилотный вход, банку не обещать; квоты на юзера считаем сами в запросах/сообщениях (usage_store уже считает); при появлении API-ключа шлюз не меняется, квоты станут ₽/токены. **Киргызстан подтверждён** в официальном supported-списке OpenAI (developers.openai.com/api/docs/supported-countries: KG/KZ/UZ/TM/TJ есть, РФ/РБ нет) → egress шлюза = один статический ISP/резидентный KG-IP на аккаунт, без ротации, datacenter-подсети ChatGPT режет. ROADMAP_2027.html обновлён (R-05 переписан, R-06 «репо создан», инфра-карта + строка KG-прокси).
- 2026-12-15 (23:32, слово владельца «правь что надо и сделай мне роадмап по шагам… не хочу кидаться сломя в новые проекты пока недоведен ABOP… первым шагом предлагаю закрытый репо + LLM Proxy RBAC/ABAC стабильного канала + 1 ключ ChatGPT на 10 юзеров; либо предложи свой; заключение и роадмап в HTML») — **применены правки пакета + создан docs/ROADMAP_2027.html** (R-01…R-14, фазы 0–4, гейты, инфра-карта: существующие серверы, новая только по требованию шага). Преамбулы «Текущая реализация» в Master_PRD/TDD/ADR заменены на W0-сводку (базлайн был занижен втрое); README: дыра versions/readiness закрыта W0-аудитом, W0_AUDIT.md включён в состав пакета. Рамка плана: доведение ABOP прежде новых проектов, каждый шаг = сквозной номер + описание/почему/тех/инфра/риски, опора на живой примитив W0. Первый шаг: рекомендация = R-04/R-05 (fail-closed + per-key политика + пилот 10 юзеров на 1 ключе) внутри ABOP, закрытый GitHub-репо fabric-gateway как упаковка в R-06 после GATE-2 — конец тот же, что у предложения владельца (порядок можно поменять его словом). Десктоп-аудит abop_audit разобран: 0 мутаций/0 дефектов, 501 = задизайненные заглушки, хвосты → R-01.
- 2026-12-15 (23:11, слово владельца «корпоративный контур - это вне нашего контроля - это образец того что мы хотим построить! это референс») — **корпоративный контур techtcb = референс, не цель интеграции**: он вне нашего контроля и не является инфраструктурой для развёртывания ABOP; Enterprise Fabric (EF-01..08 мастер-плана) строим как собственную реализацию по паттернам Platform Control (§24 аудита PLATFORM_ARCHITECTURE_FULL), заимствуя решения и избегая дыр R01–R22. Отвергнут фрейминг «Fabric встаёт в корпоративный контур». Для банковской презентации обещаем только честные возможности референса (асинхронное обнаружение/аудит DLP, централизованное управление ключами), без атомарного отзыва/анонимности/HA.
- 2026-12-15 (22:4x, слово владельца «делай документацию всю… не забудь в веб платформе перепривязать», затем «коммит и деплой») — **выкат 43e01e7 путём А**: ревизия трёх руководств. Пользователь: 5.3-кватро «Источники поручения» (живая панель — kb + включённые клиенты, демо-набор не отправляется), рис. 4.3 (вход в веб-версии) и 5.1-бис (строка размышления) — новые; d01/d10/d02 пересняты, процедура автоматизирована retake_shots.py (стенд+SSE-стаб; w31 — только с прода SHOT_BASE: на стенде диалог входа мигает пустым). Администратор: 6.3+прил. Б — каскады LLM по профилям (DeepSeek v4-pro первым, env ROUTEAI_*_CASCADE). Разработчик: прил. В — desktop/sidecar (модули, __init__.py обязателен). README гайдов: «Что обновлено 15.12» дополнен, «Как обновить снимки» под скрипт. PDF пересобраны; тесты гайдов 33 passed. **Перепривязка в веб-платформе: /api/guides отдаёт и руководство разработчика** (было 2 → 3, web_api.py, проверено на проде: все с PDF, 3-й гайд 200/96 КБ). **Фиксы из клик-теста (веб gpt.qa + десктоп-сайдкар)**: kb-модуль сайдкара — пустой `__init__.py` (без него pkgutil не видит пакет, «Личная база» 404; доедет в .exe со следующим релизом); runs.py — импорт psycopg внутрь try (без БД панель spend была 500, сейчас пустая; на проде 401-гейт = жива). Аккаунт **gpt.qa** (admin, realm приложения) для агента-тестировщика: вход чинен дозаполнением профиля KC (emailVerified/firstName/lastName — грабля «Account is not fully set up» при password grant), пароль передан владельцу лично. Прод: health-ok, spend не 500, devauth чисто. Хвост: сайдкар владельца (8799) старее репо — перезапустить приложение.
- 2026-12-15 (21:5x, слово владельца «коммит и деплой… меня тоже проверь по реалмам… вход идемпотентный») — **выкат 5904c7b путём А**: вход тонкого клиента идемпотентен — локальный realm организации под гейтом `ABOP_ORG_LOGIN` (обе ручки /api/auth/{login,refresh} → 501 «организационный вход не заведён», пока env не задан); webLogin13 при 501 показывает отказ аккаунта приложения, а не «не заведено». Тихий fallback (401 приложения → молчаливый org-вход с чужим sub) устранён — случай Димы закрыт системно. Механизм для заведения организации сохранён и описан: новый 5.5 руководства администратора (юзеры по 5.1 + env + пересоздание контейнера), обновлены 1.4/4.1/приложения А/Б, PDF пересобран. Дым прода: org-login 501, вход mikhail+пароль → 200. **По реалмам (владелец)**: mikhail — realm приложения (pilot) admin+lecturer; в realm abop @ server-1 есть учётка mkhlsokolenko@gmail.com (admin) — орг-ветка закрыта гейтом, учётка выпадает из игры; пароль mikhail в realm приложения установлен по слову владельца (передан лично, в git не пишется). **Дима**: входил в 21:10–21:11, ДО выдачи admin (~21:12) — потому «ничего не изменилось»; нужен повторный полный выход и вход dizork+пароль.
- 2026-12-15 (21:2x, слово владельца «выдай в реалме права админ Диме») — **dizork → realm-роль admin в realm приложения (ai-product-engineer @ pilot KC, kcadm add-roles --uid f611492d…)**. До этого у dizork была только manager → _role_level=manager → ABAC `can_see_family` показывал агентов лишь своего отдела — вот и «не админ / не все агенты». Проверено: в realm abop @ server-1 (сервисный реалм LUDA/шов) юзера dizork НЕТ — люди живут в realm приложения, тонкий клиент и веб-платформа читают права из ОДНОГО места: `realm_access.roles` JWT (deps.py), токен их не «срезает». Возможный источник «двойной бухгалтерии» — только fallback webLogin13 (wire113.js:31): при 401 от аккаунта приложения сессия тихо уезжает в локальный realm организации (ДРУГОЙ sub → другие права и треды); лечится входом dizork+пароль и «Выйти из ABOP» у застрявших сессий. Диме перелогиниться — JWT соберёт admin, department станет "*" (все агенты).
- 2026-12-15 (21:0x, слово владельца «ширина контента = ширина ответа модели, растянуто на весь экран — плохо») — **выкат b22d139 путём А** (UI): строка размышления/хода выполнения (bleed13) и фоновая строка над композером (bgBar13) — колонкой `min(810px,93%)`, вровень с ответом модели и полем ввода. bleed13 лежит в msg12 (display:contents) → ширину задаёт сама колонка .thread; обвязка --pane13 (patchPane13+ResizeObserver+resize) изъята; заодно убран её мёртвый вызов из render-обёртки, ронявший КАЖДЫЙ рендер «patchPane13 is not defined». Замер 1920×1080: thread/bleed13/bgBar13/dock9 = 810px, x=677 — вся вертикаль «думает/выполняет/ответ/ввод» одной колонкой (зрение+числа). Смоук прода: v113.css отдаёт min(810px,93%), var(--pane13 нет; wire113 без patchPane13, render-фикс на месте.
- 2026-12-15 (21:0x, баг-репорт Димы «500 при запуске любого агента», слово владельца «проверь весь путь») — **выкат f70d4da (в составе HEAD b22d139) путём А**: PG не хранит \x00 ни в text, ни в jsonb — psycopg UntranslatableCharacter → 500. Бинарное вложение чата (UTF-16-файл, fallback-utf8) уезжало мусором в user_context прогона. Санитайзер `без_nul` (server/textsafe.py) на записи: 4 точки (run_queue payload+task, chat_store create/patch/add, заявки HITL); сайдкар: _extract_text честно декодирует UTF-16 (BOM), отвергает бинарники без текстового слоя и NUL-мусор, чтение старых записей чистит (`_чистый`). pytest 3683 passed + 1 xfailed. Прод-дым (клиент luda-seam): POST /api/runs?async=1 с \x00 в user_context → 202 job-a8c2bf7d65e0 → status done, run_id выдан, error null; лог webapi без UntranslatableCharacter/500. Сайдкарные улучшения доедут только со следующим релизом .exe (путь А обновляет webapi+UI, не сайдкар).
- 2026-12-15 (17:5x, слово владельца «переведи и веб на дипсик… автоматом раздавались десктопу и веб версии») — **выкат a978710 + env**: DeepSeek-v4-pro первым во всех профилях. Причина рассинхрона «у Димы Qwen, у меня DeepSeek»: chat_stream (путь чата десктопа И веба) брал голый env-каскад, где с 23.11 первым стоял local/qwen (Vast-бокс), а modelCfg (выбор «Настройки→Модели» = deepseek-v4-pro) до стрима не доезжал; не-стрим чат и прогоны (пул llmRunRoute) уже ходили на DeepSeek. Фикс: chat_stream → каскад_профиля (modelCfg первым); дефолты каскадов в config.py — DeepSeek первым (standard/code), Qwen/флэш запасными; local/qwen выведен из каскада (остался вторым в пуле прогонов); /api/models и /api/llm/status показывают реальный маршрут; оценки цен (plan/agents) — той же моделью, что пойдёт в работу. env прода приведён к дефолтам (ROUTEAI_STANDARD/CODE_CASCADE). **Грабля: `docker restart` НЕ перечитывает `--env-file`** — значения запекаются при создании контейнера; подхват env только через deploy-webapi.sh (пересоздание). Полный pytest 3675 passed; /api/models: active=deepseek-v4-pro во всех профилях.
- 2026-12-15 (17:3x, слово владельца «заведи диме сам») — **пароль dizork в realm приложения** (kcadm на pilot, ai-product-engineer): до этого у dizork не было пароля (credentials: []) — веб-вход падал 401 в тихий локальный fallback. Сквозная проверка: POST /api/modules/auth/login dizork → 200, sub=f611492d… (его 27 тредов). Пароль передан владельцу лично, в git не пишется. У mikhail пароль жив с ~30.08 — владелец вводил не его (в этом была причина его локального входа); сброс не делался — ждёт слова.
- 2026-12-15 (17:4x, баг-репорт Димы «в вебке залогинился — стал Михаилом, история чатов не появляется», слово владельца на волне) — **выкат 0a25329+3a6d6dd путём А**: у dizork НЕТ пароля в realm приложения (ai-product-engineer, credentials: []) → password grant 401 → webLogin13 ТИХО падал в локальный realm abop (sub без тредов; 27 тредов Димы живут под dizork); «Михаилом» делали захардкоженные демо-имена мокапа (рейл-чип, приветствие, шапка «Настроек») и/или вход под mikhail — у того пароль появился после выката 52d535c (кто-то завёл; вероятно, сам Дима при попытке войти). Фикс: отказ 401 от аккаунта приложения помечает сессию (`локальная13`) — после входа notify12 предупреждает «история чатов приложения не видна, заведите пароль и войдите заново»; демо-имя нейтрализовано по всем трём местам (Аккаунт/ABOP, «С чем помочь?», «Аккаунт · роль»). Сессия Димы до сих пор на локальной паре токенов (refresh 200) — миграции не будет, пока он не нажмёт «Выйти из ABOP» и не войдёт dizork+пароль (завести в realm приложения — Дима сам или kcadm по слову). Смоук: 56 UI-тестов; бандл bd1cbeeaebfe (102 файла), boot113=ef0affdd (=репо), health-ok.
- 2026-12-15 (17:1x, слово владельца «надо обновить все доки») — **выкат 6fd4f5b путём А (теперь с docs/guide)**: руководства поставки обновлены под 15.12 — пользователь: 4.4 «веб-версия десктопа из браузера» (вход аккаунтом приложения из ABOP_DESKTOP_KC, история чатов общая), 5.1-бис «строка размышления и фон» (фазы/таймер/шкала, неблокируемое поле, фоновая строка, значки действий, md/docx/pdf), 5.1 переписан (строка действий, «Ваши цепочки» чипом), 7.1 «Выполняется» + PDF из строки; администратор: 1.4 (порт 8091, /api/modules/*, 501 мимо карты), env в 4.1/приложении Б, эндпоинты в приложении А; разработчик: desktop_compat.py и desktop/ui в карте репозитория. PDF пересобраны (playwright). **Попутно закрыта дыра выката**: команда пути А потеряла `docs/guide` — разъехалась со своим же правилом «список = COPY Dockerfile.webapi»; руководства на проде обновлялись только «по наследству» от старых распаковок. Прод проверен: /api/guides отдаёт, /guide/*.html содержит 4.4 и 5.1-бис, PDF 200. Снимки экранов 6.10 частично устарели (подписи обновлены, картинки нет) — пересъёмка по процедуре README гайда, помечено.
- 2026-12-15 (17:0x, слово владельца «коммит и деплой» волны) — **выкат 52d535c путём А + env**: баг «история чатов не подтягивается» в веб-версии. Диагноз: веб-логин ходил в локальный realm abop (sub 408f…), а треды привязаны к sub аккаунта, которым входит приложение (2488b86b…, GitHub в realm ai-product-engineer) — список был пуст при живых тредах. Фикс: compat-ручки `POST /api/modules/auth/{login,refresh}` — password/refresh grant в KC приложения из env `ABOP_DESKTOP_KC` (+`ABOP_DESKTOP_KC_CLIENT`, дефолт `portal`; добавлены в `/opt/abop/.env`, переживают выкаты — deploy-webapi.sh читает --env-file); webLogin13 сначала пробует вход приложения (маркер `abop113.kc`), при отказе — локальный realm. `claims_без_подписи()` вынесен в deps.py — сторож test_routes_modules запрещает jwt.decode в файлах маршрутов; routes/auth.py переведён на общий хелпер. Полный pytest 3675 passed; прод проверен: login с неверным паролем → 401 «неверный логин или пароль» (env виден, KC приложения достижим), не 501. Оговорка: у аккаунта mikhail НЕТ пароля в realm приложения (вход через GitHub-identity) — вход в вебе заработает после заведения пароля (kcadm на pilot, по слову владельца); PKCE-редирект упирается в sslRequired=external курсового realm — задел после TLS прода.
- 2026-12-15 (16:1x, слово владельца «коммит и деплой») — **выкат 18e90f6 путём А** (UI+сервер, бандл 1-в-1 с репо): веб-версия десктопа — тот же UI из браузера (`/desktop-ui` без ?api=, вход паролем, токены+refresh в localStorage), платформа держит контракт сайдкара `/api/modules/*` (compat-слой: манифесты, маппинг, send-stream с оркестрацией, гейт `/api/auth/me`). Полный pytest 3672 passed; прод проверен: гейт `authed:false`, send-stream → 401 с внутренним форвардом на `/api/chat/threads` в логах, wire113 с loginWeb13 отдаётся. `.exe` не тронут.
- 2026-12-15 (16:4x, слово владельца «вход в веб-версию нашего десктопа») — **веб-версия = слой совместимости `/api/modules/*` на платформе**: тот же UI десктопа из браузера, контракт сайдкара держит платформа (server/routes/desktop_compat.py), форвард внутрь себя (httpx.ASGITransport, тот же Authorization), живые роуты сами проверяют права. Таблица маппинга — единственное место связки; мимо таблицы — честный 501 «в приложении». Один API — точка схождения веб-чата и десктопа. Отвергнуто: стройка отдельного веб-фронта (двойной UI) и утоньшение Electron-сайдкара (он и так ~прокси, владелец этого не просил).
- 2026-12-15 (15:15, баг-репорт владельца «старая иконка в свёрнутом состоянии») — **иконка exe вшивается rcedit**: убран `win.signAndEditExecutable: false` (стоял с первого релиза — exe нёс стоковый атом Electron; Панель задач Win11 доказанно берёт иконку кнопки из exe/класса, из окна никогда). Плюс: бейджи трея в `build.files` (оверлей больше не получает пустую картинку — гвард `isEmpty`), AUMID `pro.abop.desktop`, `ie4uinit -show` в установщике. Отвергнуто: чинить рантайм-перестановкой WM_SETICON (1.0.67) — на Win11 кнопке это не меняет ничего, проверено вживую тремя экспериментами.
- 2026-12-15 (00:40, слово владельца «КОММИТ И ДЕПЛОЙ») — **выкат волны 15.12 путём А** (UI+сервер, без пересборки .exe): жалобы чата/модалок + серверный учёт расхода. Сайдкар-зависимое (прокси /usage, skills в PATCH нитей на сайдкаре) ждёт тега десктопа — его ставит только владелец.
- 2026-12-15 (08:59, то же слово владельца, вторая волна) — **выкат 368d442 путём А**: демо-модалки вырезаны из живого чата (plain13), «Чат» → стартовая, chrome()-мигание шапки, «Документ: [object Object]» → строка, мокап-паритет карточек находки/прогона, markOne13-разметка. Полный pytest: 3654 passed, 1 флейк test_engine_acp (изолированно зелёный, ACP-мост под нагрузкой — правок ACP в волне нет).
- 2026-12-15 (09:10, слово владельца «делай») — **диф-аудит паритета мокап v11 ↔ boot113** как основа сближения боевого дизайна с мокапом: по-экранное сравнение скелетов DOM, потом волны выравнивания + паритет-сторожа в CI. Отвергнуто: переписать boot с нуля по мокапу (потеря живых хуков wire113, недели работы).

- 2026-12-14 (вечер, вторая жалоба) — **гонка переходов закрыта** (коммит 2b9936b):
  «не всегда открывается то, что кликнул» = openThread дорабатывал await после ухода
  человека и рендерил чат поверх нового экрана. Правило «последнее действие человека
  побеждает»: тик actSeq13 в обёртке act, openThread выходит при устаревшем тике,
  render-ы в liveSend гвардятся `view === "chat"`. Отвергнуто: очередь отложенных
  рендеров — сложнее, а человек всё равно не ждёт догрузку. Заодно инвариант
  clients[]/orgs[] в деградации без реестра (clients[m.org].live ронял render).
  Проверено jsdom-репродукцией + сторожем; полный прогон 3630 passed. Не закрыто:
  «съедание» первого клика модалками showModal (вторичная гипотеза того же симптома).

- 2026-12-14 (вечер, фикс по жалобе) — **сброс агента/контекста из «Контекста чата»
  заработал** (коммит 771310e). Причина найдена репродукцией на jsdom (живой boot113+
  wire113, стаб сайдкара, клики как у пользователя): «Применить к чату» гвардился
  «сначала источник» (гвард скопирован с панели «Источники») — клиент/период без
  отмеченного источника не применялись вовсе; строки «Исполнитель» в модалке каркаса
  не было (в мокап-ядре была) — агента оттуда не сменить. Меню исполнителя (сброс
  иконкой, «Спросить без агента») при этом работало — но видимый вход «Контекст чата»
  не давал ничего. Решение: `case 'ctx'` каркаса — проходной (применение у мокап-ядра:
  org/per/src/manual), вход «Исполнитель» в модалке вернули (клик → живое меню),
  гвард остался только у saveSources. Сторож —
  test_контекст_чата_применяется_без_источника; сюита 3629 зелёных + 1 xfail.
  Отвергнуто: чинить гвард по месту (ослаблять условие) — semantics «источник обязателен»
  чужда смене клиента/периода, гвард там лишний целиком.
- 2026-12-14 (вечер, «доделывай хвосты не требующие кред») — **три хвоста мокапа закрыты
  кодом** (ЭДО-ящик остался — требует кред СБИС): (1) **личные списки → PG** — таблица
  `me_prefs` (sub, key, value jsonb, whitelist ключей `abop113.*`, потолок 256 КБ),
  ручки `GET/PUT /api/me/prefs`; клиент: сервер сильнее localStorage, пустой сервер
  миграционно принимает локальную копию один раз по ключу, запись при каждом изменении
  fire-and-forget, localStorage остаётся офлайн-кэшем. Отвергнуто: хранить списки в
  personal_docs — это организация РАБОТЫ, а не материалы; полный словарь одним ключом —
  миграция и запись стали бы all-or-nothing. (2) **квоты бюджета видны в десктопе**:
  `GET /api/me/quota` — скоупы user/dept/global из llm_limits, «потрачено» честно из
  прогонов (RunMetrics.cost) за окно лимита — llm_spend_log пишет только key/pool-скоупы,
  юзер-скоупа там нет; global без суммы (видна админу в вебе); без лимитов
  `назначено:false` — десктоп держит честную строку «квоту назначает администратор».
  Рейл «Расходы» — полоса демо-квоты мокапа с живыми числами (потрачено = max сервера и
  runs/spend, чтобы не занижать), экран — ряды лимитов. (3) **замены в «Как обработаны
  данные»**: внешний провайдер получает обезличенный текст (redaction.ПРАВИЛА →
  плейсхолдеры), ответ ВОССТАНАВЛИВАЕТСЯ на сервере по карте — человек видит свои
  значения, провайдер нет; карта живёт только внутри вызова и нигде не сохраняется.
  Счёт (сколько/по_видам/внешние_модели) копится в run_metrics.замены, в chat_stream —
  потоковое восстановление (плейсхолдер может резаться границей чанка: буфер держит
  возможное начало, флаш отдаёт остаток), метрика abop_redaction_replacements_total.
  Счёт v1 НЕ считает внутренние вызовы инструментов навыков (tool_loop) — наружу идёт
  только обезличенный текст, помечено на экране. Ноль замен = поле отсутствует: карточка
  говорит «идентификаторы наружу не передавались» — это правда по построению (внешний
  вызов с идентификаторами обязан породить счёт). Локальный бокс и совпадающий по адресу
  реестровый провайдер получают текст как есть. Десктоп: карточка прогона — строка
  замены + экран «Как обработаны данные» (что заменялось, модели внешний/свой, политика
  словами, честная пометка v1). Сайдкар: cabinet /prefs /quota (404 старого сайдкара =
  деградация на localStorage/честную строку — до релиза). UI-часть едет путём А,
  серверные ручки — выкатом, сайдкарные — релизом.
- 2026-12-14 (вечер) — **гварды обновлены под новую поверхность**: routes.json + ABOP_API.md
  (три ручки me), периодика wire113 = 2 (полл очереди 60 с + проверка обновлений 10 мин —
  вторая появилась со словом владельца «не вижу проверку обновлений в рейле», гвард не
  заметил), /*global*/ wire113 дополнен show13/reset13 (страховой перехват «Сейчас» жил
  до этого с no-undef — красный хвост с прошлой сессии), контракт события done стрима
  расширен замены/внешняя (test_chat_limits переписан). Сюита: 3632 зелёных.
- 2026-12-14 (вечер, «коммит и деплой») — **выкат ccd4478, бандл ffe1a0ba2b4d** — прод теперь
  байт-в-байт равен репо. Деплой вскрыл два слоя рассинхрона: (1) прежние выкаты возили только
  desktop/ui — панели вертикалей (finance/sverka, flow/potok) на проде старели незаметно,
  докатил /app/verticals тем же docker cp; (2) в /app/desktop/ui валялся артефакт
  _deck_tmp/local_rail.png (хвост колоды отделов) — лишние 88 КБ base64 в каждом бандле,
  удалён. Урок: docker cp мержит и не чистит лишнее — после выката сверять хэш с репо.
  Живой сайдкар прогрет sync (981221aba234 → ffe1a0ba2b4d). Иконка ABOP.ico едет не продом,
  а следующим релизом (переустановкой).
- 2026-12-14 (вечер, ABOP.ico владельца) — **иконка рабочего стола сменена на авторскую
  ABOP.ico** (Downloads → desktop/build/icon.ico, 10 кадров 16–256; icon.png пересобран 1024
  из 256-кадра): вшита в рабочую копию, **едет следующим релизом, не 1.0.65** — впереди
  «много правок», поднимать версию сейчас не стали. NSIS-конфиг не менялся (win.icon уже
  смотрит туда). Доедет только переустановкой, как любая иконка.
- 2026-12-14 (вечер, «не доезжает путём А» / «проверь работоспособность пути А» / «не вижу
  проверку обновлений в рейле») — **путь А оживлён по всей цепочке**: (1) бандл выкачен
  docker cp (9c7b6fbe7aad, затем с фиксами кнопки), живой сайдкар прогрет `POST /api/ui/sync`;
  (2) опрос обновления UI перенесён в живую оболочку wire113 — прежний жил в резервном app.js,
  окно вообще не узнавало о новом бандле до перезапуска; теперь `/api/ui/version` раз в 10 мин
  + при возврате на окно, при расхождении — тихий sync и модалка «Перезагрузить окно» (не
  молча: черновик чата); (3) кнопка проверки обновлений в шапке не появлялась никогда: анкер
  `#head [data-a=inbox]` не находил ничего («Сейчас»/edge14 живёт вне шапки) — якорь сменён на
  чип «Права» (`privacy111`). Попутно диагноз «не подгрузив данные»: заклинивший старый сайдкар
  (процесс до 1.0.63, без kb-маршрута): 11 маршрутов висят без сокета, initLive стоит на
  загрузках → демо-чип/пустая шторка; лечится перезапуском приложения — 1.0.65 поднимает
  свежий сайдкар. Грабля репро: страница на отдельном статик-сервере = кросс-орigin к сайдкару
  (CORS-префлайт на Content-Type) — живой слой молча падает в демо; проверять только через
  origin сайдкара (`/ui`).

- 2026-12-14 (вечер, слово «встрой эту иконку при установке десктопа») — **маскот — иконка
  установщика**: `desktop/build/icon.ico` + `icon.png` (робот на тёмно-синем круге, фон за кругом
  прозрачный, крап JPEG-шума сняты медианой по альфе). NSIS уже берёт их для установщика,
  деинсталлятора и ярлыка «ABOP Desktop» — конфиг не менялся. 1.0.64 собралась за час до
  иконки → релиз 1.0.65 (иконка доезжает только переустановкой). В 1.0.65 же вошли UI-правки
  wire113: вход/выход (чип «Войти» в рейле для гостя, «Выйти из ABOP» в профиле с перезагрузкой
  на чистый старт, 401 → самолечение экраном входа) и шторка «Сейчас» (group13 отдаёт массивы
  строк — .join мокапа падал TypeError, шторка висела пустой и не складывалась). Выкат бандла
  — следом же вечером, записью выше.

- 2026-12-14 (вечер, досылка) — **плашка «Продолжить работу» по ширине композера**
  (жалоба владельца: «не по ширине текстового окна чата — выровнять, дослать путём А»):
  v113.css — склейка style-блоков, базовое правило `body .caseBar,body .caseStat{width:100%…}`
  было приклеено к литералу `</style><style>` — селектор невалиден, rule мёртв, плашка
  рисовалась автошириной контента. Маркеры склейки из css убраны (всего 2), rule ожил:
  flex + width:100% = ширина композера; `.caseStats` пульта — грид minmax(0,1fr), не меняется.
  Сторож: test_плашка_продолжить_по_ширине_композера.

- 2026-12-14 (вечер, волна «делай что осталось») — **остаток бэклога десктопа — живым**
  (решение записано выше по плану): «Итоги дня» — живой композит (очередь/сегодняшние
  прогоны/расход; v13:day); модал «Модель» — витрина /api/llm-status вместо демо-радио
  (СМЕНА прежнего решения «модал демо»: выбор маршрута остаётся за сервером, клиент
  читает и не переключает — гварды test_desktop_model_banner переписаны); «Демопрофиль» —
  профиль из токена, подмена ролей выключена; ИКА-403 говорит тостом (один на отдел);
  очередь решений поллит раз в минуту (document.hidden пропускает такт), новые — тостом
  (СМЕНА «периодики только у входа»); «Инструменты» — живой каталог /abop-tools + запуск
  POST /abop-tools/run + артефакт в «Загрузки»; кнопка проверки обновлений в шапке рядом
  с «Сейчас» (мост window.ape — в браузере кнопки нет, готовое подсвечивает onStatus);
  нормы CANON — витрина findings/canon (список, карточка с диффом, «В черновик чата»);
  разметка находок — форма decide-batch findings/mark (СМЕНА «разметка только в вебе»:
  право/допустимость решает сервер, в журнале каждая); «Патруль методолога» — кнопка в
  «Правах», заявки methodology/patrol + применение /apply; починен плывучий индекс
  реестра при сортировке «по сумме». Сайдкарные ручки /canon и /mark доедут релизом
  1.0.64; до него UI отвечает «нужна новая версия приложения», не молчанием.
  Коммит 434556d; выкат путём А: бандл 0b88ae3757d3 (36 файлов), маркеры волны
  и живое правило caseBar подтверждены, /desktop-ui/index.html → 200.

- 2026-12-14 (вечер, слово «делай что осталось») — **весь остаток бэклога десктопа**: Итоги дня 
  (композит из живых ручек), маршрут модели (живое состояние llm), демопрофиль/ИКА-403/рельса LUDA/детали прогона, панель «Сейчас» 
  (поллинг очереди + тосты), инструменты (живой каталог тулов), разметка находок (decide_batch), методолог. Ждёт внешнего 
  (не делаем, помечаем честно): отправка ЭДО (ящик SBIS), замены в «Как обработаны данные», квоты бюджета, CANON — если нет серверной ручки норм.
- 2026-12-14 (вечер, слово владельца «ставь и релизь») — **релиз desktop-v1.0.63** (3bedfe3): 
  сайдкарные стыки разреза А доезжают до установленных копий — модуль ЛКБ (modules/kb → /api/me/kb) 
  и контекст поручения в send-stream. 1.0.62 ушла утром до них. Windows — по тегу, 
  CI success 3m31s, ассеты Setup-1.0.63.exe + blockmap + latest.yml. macOS не собирался (правило Windows-only; при потребности — dispatch mac=true, publish=true 
  в окне 2 часа от релиза, до 15:59 МСК). Обновление катится по electron-updater автоматом.
- 2026-12-14 (вечер, выкат по слову владельца) — **выкат b4da617** (путь А): разрез А живым 
  (клиенты/ИКА/задачи/находки/навыки/сборка/ЛКБ/авто/доска/ЭДО/права), быстрый старт — недавние+избранные, 
  строка контекста скрывается при пустом контексте, доработки аудита модалок. Живая проверка: 
  health-ok (families 11, skills 70), бандл 4c35c1e0f0e4 (36 файлов), /desktop-ui/index.html → 200, 
  маркеры подтверждены (liveRoute13/loadClients13/liveKbModal13/patchContextRow13/liveARemember13). 
  Сюита 3596 зелёных + 1 xfail: старые красные хвосты закрыты (/*global boot-лексики в wire113, запись 1.0.62 
  в дисциплину, xfail старого каркаса — b4da617). Сайдкарные правки (модуль ЛКБ, контекст в send-stream) ждут релиза сайдкара — тег ставит владелец.
- 2026-12-14 (ночь) — **«Быстрый старт» = недавние + избранные** (слово владельца):
  карточки лендинга чата — агенты, запускавшиеся последними (`abop113.arecent`, пишется
  в liveRun13, до 8 по agent_id), затем отмеченные ★ (`abop113.astars`, тогл 'fav'
  каталога), затем остальные живые. Оба списка в localStorage — индексы A плывут при
  каждой загрузке, ключ — agent_id. Узлы/облик — мокаповские quick, клик →
  scenario111:j → choose живого. Отвергнуто: держать список в памяти сессии (пропадал
  бы при перезапуске, звезда уже была такой — не реагировала).
- 2026-12-14 (ночь) — **строка контекста чата не врёт** (жалоба «после сброса остаётся
  Ромашка · Ноябрь 2026»): причина — fresh()/toThread клали демо-индекс 0. Стартовый
  чат (initLive) и открытые нити (toThread) получают «Без клиента · Любой»; патч
  patchContextRow13 скрывает строку, пока контекст реально не выбран (выбор остаётся
  через «Контекст» на лендинге и карточку клиента). Отвергнуто: рисовать «Без клиента»
  текстом — пустая строка честнее демо-имени.
- 2026-12-14 (ночь) — **доработки аудита модалок закрыты**: булавка/звезда чатов в
  таб-порядке (tabindex=0) + Enter/Space в wire; sticky-футер у pop12/center12 (был
  только sheet13); деструктивные confirm — warn-кнопка, не primary (deleteRule111,
  removeKB111), единый порядок «действия слева, отмена справа» (kbDel13, pipeDel13);
  фокус возвращается на источник при закрытии модалки (liveFocus13 + close);
  хардкод #659df7 → токен --info в v113.css.
- 2026-12-14 (ночь, аудит «не подключено + нарисовано-но-не-живое») — **разрез А подключён
  живым (4 решения владельца, без перерисовки вёрстки)**: (1) **Клиенты полностью живые** —
  реестр /api/modules/clients/registry?все=1 (probe → выбор организации из базы → save;
  перечитка refresh, вкл/выкл state; «В контекст чата»), названия живых клиентов подменяют
  демо-orgs → строка контекста чата и блок «Клиенты» пульта живые; clients[] той же длины,
  что orgs (инвариант dashboard13). (2) **Сборка агента — живой POST /api/modules/agents/author**
  (family/skills/name), собранный агент выбирается исполнителем и появляется в каталоге.
  (3) **ЛКБ — живая /api/me/kb** (модуль kb сайдкара): список/заметка/файл/удаление, «в
  личное» из вывода чата (kbMsg13), распознанный OCR → «в личную базу». (4) **Автоматизации**:
  «Добавить» = форма расписания агента (крон 08:30|*/N → POST /trigger), цепочки отдельным
  списком с «Запустить» (/pipelines/run) и удалением; «schedInfo» в кабинете — карточка с
  удалением вместо отписки «в вебе». Плюс из разреза А без отдельных вопросов: ИКА отдела
  (families/ika, слагаемые, кнопка показателей и полоса health14 — живые числа), задачи
  отдела супервайзером (POST /departments/{fid}/tasks, «Отдать отделу» = форма, блок
  «Поручения» пульта живой), реестр находок (findings/list → подмена issues живыми id
  1000+, strip10/finding14/«Сейчас»/metric-группы мокаповской вёрсткой, выгрузка CSV;
  разметка честно помечена «в веб-платформе»), навыки чата (каталог skills + состав нити
  PATCH {skills}), ЭДО (коннекторы/недавние файлы, ingest → вложение чата, OCR-кнопка),
  права (security/me + policy), доска отдела (board facts, «На доску» из карточки прогона,
  снятие факта), фильтр реестра и переходы — localStorage (abop113.filter/urls). Критичная
  находка аудита закрыта: liveRoute13 ставит route12/anchor12 до display8 — живые модалки
  получают мокаповский облик (поповер/центр/лист), а не облик прошлого действия.
- 2026-12-14 (ночь) — **контекст чата уходит в вызовы (жалоба «кнопки сброса не
  реагируют»)**: liveCtx13() собирает «Клиент: X · Период: Y» из строки контекста
  композера (≠ «Без клиента»/«Любой»); прогон агента получает context=[контекст,
  поручение], send-stream — новое поле context (сайдкар SendIn.context → _build_prompt:
  префикс «Контекст поручения:» в промпт). Сброс/выбор клиента реально меняет ответ.
- 2026-12-14 (ночь) — **сайдкар-обвязка для ЛКБ**: модуль desktop/sidecar/modules/kb
  (list/add/search/delete → abop_client.kb_*: GET/POST/DELETE /api/me/kb), пароль клиента
  нигде не хранится (проба/save — транзит, платформа держит секрет в установке).
- 2026-12-14 (ночь) — **порядок загрузки**: loadClients13 ПЕРВОЙ в initLive — живые
  названия клиентов должны занять orgs ДО загрузки истории (toMessages пишет индексы
  org/per); guard orgs switched на includes («Без клиента» уже добавлен), deptSwitch
  фоново перегружает ИКА/задачи отдела. Сторожей 21 (разрез А, контекст, orgs-инвариант).
- 2026-12-14 (вечер, вопрос владельца «лексический подбор работает?») — **«Автовыбор» живой**:
  мокаповский подбор был демо-регулярками; подключена серверная ручка /api/agents/match
  (лексика nlu + семантика BGE-M3 + ABAC + прибавка за прошлый выбор) через прокси
  сайдкара chat/agents-match. Порог уверенного подбора 0.3 (как на сервере): уверенно →
  прогон подобранного агента, мало слов (need_more)/неуверенно → честный ответ модели с
  пояснением. Кнопка композера «Автовыбор» (=agent -1), «Спросить без агента» (=Ассистент)
  остаётся гарантированно чистым LLM. Лежит в рабочей копии — ждёт слова на коммит.
- 2026-12-14 (вечер, выкат) — **выкат 73c6abe** (путь А): личные списки + чистый LLM
  (Ассистент, Без клиента · Любой, starCh/pinCh, лендинг живых агентов). Бандл
  dc7586d2b3a3 (sha256 a128f5a793bc), маркеры в wire113 подтверждены, health-ok.
  _deploy.tar вычищен (локально и на сервере).
- 2026-12-14 (вечер) — **«чистый LLM-вызов» развязан с агентом (слово владельца: «нужен чистый
  ллм вызов»)**: слот 0 в A = «Ассистент» без agent_id (liveAIds13[0]=undefined → send-stream,
  без run-agent) — раньше сообщения без агента и ВСЯ история подписывались первым агентом
  каталога («Методолог НСИ · Outline», мокаповский name(i)=A[i][0]); контекст без клиента:
  orgs+=«Без клиента», periods+=«Любой» (мокап всегда рисует строку контекста карточки);
  «Спросить без агента»/«Сбросить контекст»/новый чат ставят чистый контекст; звезда/булавка
  чатов персистятся (abop113.chflags, как личные списки); лендинг «Быстрый старт»: подписи
  живых агентов вместо демо-текстов (patchLanding13), клик выбирает исполнителя. Стриминг
  и ×3 не менялись — подтверждены: SSE-дельты send-stream, server/routes/chat.py:164
  max_tokens ×3 при deep.
- 2026-12-14 (после выката 716915c) — **фичевые остатки мокапа живыми личными списками
  (localStorage)**: избранное прогонов (звезда в карточке + вкладка «Избранное» в
  «Результатах», abop113.stars), «Передать агенту» (handover13 → черновик «Проверь
  результат №X» живому агенту — дальше штатный run-agent), шаблоны поручений
  (abop113.tpl, вменяются живому агенту), проекты (abop113.projects: список + чат→проект
  + прогон→проект; экран «Проекты» мокапа кормится живыми именами, projectChat13 через
  pendProject13 — как pendFiles). Почему localStorage: ручек на сервере нет, это
  организация человека в его браузере; вёрстка и места — только мокаповские. Отвергнуто:
  завязывать избранное на серверный PATCH — ручки не существует, выдумывать API нельзя.
- 2026-12-14 (день, выкат) — **выкат 716915c** (путь А: /desktop-ui-bundle): возврат
  потерянного живым слоем + плюс нового чата. Бандл e2fc3021c079 (sha256 c111dc02354a),
  маркеры liveRun13/chPlus13 подтверждены, health-ok. Временные _deploy.tar вычищены
  (локально и на сервере).
- 2026-12-14 (день, после тогла ×3) — **возврат потерянного при развороте «мокап=оболочка»
  живым слоем wire113** (слово владельца «начинаем с того что можно вернуть»): запуск
  агента из чата — та же кнопка «Отправить» (run-agent через очередь ABOP, поллинг
  run-job, отмена «Остановить», повтор без кэша из «Ещё ⌄»); вложения — скрепка композера
  (attach-file, чип = контекст диалога, снятие = DELETE); треды — ✎/✕ в панели «Все чаты»
  (PATCH/autotitle/DELETE); PDF прогона — карточка/«/отчёт»/«Скачать PDF» → серверный отчёт
  в «Загрузки»; «Сделать регулярным» → крон-триггер агента. Связка: карточка ответа =
  сообщение с meta.run_agent, ручки вешаются на id сообщения (liveMsgRun13). Отвергнуто:
  свои модалки поверх мокапа — точки уже нарисованы, перехватывается только act.
- 2026-12-14 (день) — **плюс нового чата в правом углу блока «Недавние чаты» левого рейла**
  (слово владельца): chHeadRow13 + chPlus13 в boot113/v113.css, действие — штатный «new».
- 2026-12-14 (~13:45, после 1.0.62) — **тогл «Обычный/Усиленный ×3» вернулся в композер
  оболочки** (слово владельца): самостоятельный режим `chatDeep13` в boot113 (выбор
  переживает перезапуск, `abop113.deep`), liveSend шлёт `deep` в send-stream — сервер уже
  умножает лимит ответа/рассуждений ×3 (server/routes/chat.py). Отвергнуто: срастить с
  селектором маршрута модели в шапке (в мокапе режим сросся с `model` — семантика врала).
- 2026-12-14 (~13:45) — **меню исполнителя режет агентов по отделу/семье + сброс контекста
  в меню + вопрос без агента** (слово владельца): живой `pick` (wire113.livePick13) —
  агенты своей семьи сверху, чужие под «Другие отделы» (7-й слот A = family);
  иконка «Сбросить контекст» (ctxReset13) возвращает исполнителя/клиента/период/источники;
  «Спросить без агента» = ответ модели без прогона (как в прежнем чате), кнопка композера
  честно называет состояние «Без агента». Сторожа — test_desktop_mockup_shell.py (10).

- 2026-12-14 (~13:50) — **разворот «мокап = оболочка» доведён до живых ручек и выкачен**
  (слово владельца «делай по плану… собран десктоп новой версией и доставлен путём А»):
  Фаза 2 — журнал прогонов (runs/list в log13-строках, фильтры/поиск живые), решения
  (очередь queue?mine=1 в gate12-карточках, decide/предмет), кабинет (расписания
  agents/schedules, полоса расхода живая), карточка прогона (runs/item: находки/деньги/
  токены, origin → «К диалогу»), результаты (готовые прогоны), расходы (spend + CSV),
  профиль в рейле из /api/auth/me, сворот рейла переживает перезапуск
  (abop113.railClosed). Сторожа пересобраны под оболочку: app.js-гварды →
  test_desktop_mockup_shell.py (466 passed). server/routes/runs.py не менялся (сайдкар
  и так обогащает /api/runs). Доставка путём А (git-deploy /desktop-ui) + тег
  desktop-v1.0.62 → CI win-инсталлер.

- 2026-12-14 (день, ещё позже) — **Граф — только в полноценной веб-платформе управления; в
  десктопе его нет вообще** (слово владельца): graphlens убран из десктопа целиком (кольцо и
  палитра, HIDDEN_MODULES), серверный модуль/тесты не трогаем. Разворот «мокап = оболочка»
  тоже без графа по построению: кольцо мокапа его не содержит.
- 2026-12-14 (день, позже) — **рейл = кольцо мокапа v11.3: состав, порядок, имена, значки**
  (слово владельца «состав меню как в мокапе… представление убрать, вообще не нужно»):
  РЕЙЛ_КОЛЬЦО — 8 пунктов мокапа по порядку (Чат → Агенты → Мой отдел → Решения → Прогоны →
  Результаты → Автоматизации → Кабинет); «Клиенты»+«Настройки» — подвал рейла (мокап foot,
  настройки — модал); «представление» убрано из шапки (verticalBox/renderVertical/vertBtn),
  смена представления — витрина «Отделы» пульта через включитьПредставление из ядра.
  Служебные разделы (контроль, OCR, коннекторы…) — палитра Ctrl K, не кольцо. Сторожа
  переставлены с RAIL_ORDER на РЕЙЛ_КОЛЬЦО/подвал. Отвергнуто: держать вертикальную плашку.
- 2026-12-14 (день) — **очередь фичевых остатков мокапа: избранное → «передать агенту» →
  проекты → ЭДО-инструменты → шаблоны** (слово владельца «делай» по предложенному порядку).
  Хранение новых сущностей — localStorage на машине пользователя (как в самом мокапе);
  серверная персистентность (PG) — следующий шаг лестницы по прецеденту admin/billing.
  Отвергнуто: сразу PG — требует серверных ручек и выката, а UI-механика нужна сейчас.
- 2026-12-14 (утро, позже) — **всё по десктопу сводится к живому коду с точной переноской
  айдентики мокапа** (слово владельца): оставшиеся элементы мокапа (ЭДО-экран и карточка
  документа, действия карточки результата, «К диалогу», «Общая доска», «Основания и
  исполнение») переносятся на живые ручки там, где данные есть, с DOM/классами мокапа;
  где ручки нет — честная пометка. Расхождений «мокап не перенесён» остаться не должно.
- 2026-12-14 (утро) — **весь UI мокапа обязателен к показу, включая нереализованное** (слово
  владельца): сравнение с мокапом — максимально точное, до модалок; разделы/элементы без живых
  данных (Проекты, папки/паузы автоматизаций и т.п.) рисуются в десктопе с честной пометкой
  «не реализовано», а не скрываются. Отменяет «пустышку не рисуем» в этой части.
  Уточнение следом: десктоп ГДЕ ВОЗМОЖНО подключён к живому коду и отдаёт живые данные —
  пометка «не реализовано» только там, где ручки/данных нет вовсе.
- 2026-12-14 (утро) — **супервайзер отдела планирует работу агентов** (идея владельца, петля
  из 6 шагов): 1) получает задачу от человека → 2) раскладывает до исполнителя → 3) планирует
  через аналог lplan С агентом-исполнителем → 4) груммит план через grill-me → 5) фиксирует
  итоговый план и ожидаемый результат → 6) принимает работу агента. Это контур шага 5 плана
  «Отделов агентов» (docs/OTDELY_AGENTOV.md).
- 2026-12-14 (ночь) — **рейл догнан до мокапа: + «Результаты», «Автоматизации», «Агенты»**
  (слово владельца «в мокапе больше разделов»): «Результаты» и «Автоматизации» — новые тонкие
  модули (sidecar-манифест без ручек, живые данные чужих реестров: runs/list и
  agents/schedules|pipelines), форма — page13/tabs/block10 мокапа; «Агенты» — навигационный
  псевдораздел (agents-catalog) в тот же модуль, вход в каталог, пульт остаётся «Пультом
  отдела». Папки/паузы мокапа не перенесены — ручек нет, пустышку не рисуем; «Проекты» мокапа
  не созданы — живых данных нет. Проверено живьём (CDP): все пункты рейла открываются.
- 2026-12-13 (ночь) — **чат: возврат тогла режимов ответа «Обычный/Усиленный»** (слово владельца
  «в одном из ТЗ было, но исчезло»; в мокапе modeBtn13 был определён, но не вставлен): сегмент
  из двух кнопок с иконками flash/deep у поля ввода; «усиленный» поднимает лимит ответа и
  рассуждения втрое (ABOP_CHAT_MAX_TOKENS × 3, сервер /api/chat/stream по `deep: true`),
  прокидывается через сайдкар, выбор живёт в localStorage (ape_chat_deep).
- 2026-12-13 (ночь) — **чат переведён на v11.3** (второй экран пересборки): сайдбар нитей в
  модуле снесён — «Недавние чаты» (chBlock13) в рейле (#chBlockSlot в index.html), полный список
  и поиск — панель «Все чаты» (#chats13, справа). Экран = мокап conversation: .thread с
  msg12-карточками (реплика .reply справа + карточка .report10 с лицом Эйпа), композер — один
  живой узел .dock9 (липкий низ в разговоре, переезд в лендинг home111 при пустом чате);
  лендинг = герой + «С чем помочь, {имя}?» + ярлыки + свои цепочки + «Быстрый старт». Мёртвые
  стили treads/tread/composer-input/send-btn из abop.css сняты. Живые контракты (ids,
  data-tpl/copy/regen/edit, .msg-text.bub для стрима, hitlBar/dock/tools/staged) сохранены.
- 2026-12-13 (ночь) — **выкат: каркас десктопа = каркас мокапа v11.3** (после реплики владельца
  «дизайн отличается»): `index.html` пересобран на структуру мокапа — `#app → nav#nav (244px,
  brand + Новый чат + Поиск + разделы + подвал с профилем) + main → header#head (64px, чипы
  версии/отдела/связи/модели/расхода/темы) + #page(#panel)`. Живые элементы сохранены на своих
  id (cmdBtn, brandDept, linkPill, modelPill, costPill, authBox, liveWorkSlot, updateBar,
  statusbar). Сворот рейла = body.closed; тему несёт body[data-theme]. Пульт рендерится в
  #panel без обёрток старого каркаса. Тест свёрнутого рейла переписан; подборка 460 passed.
  Контейнер 23:0xZ, health-ok, index на проде с #app/#nav/design113.
- 2026-12-13 (ночь) — **экран «Граф»: только веб, как есть** (слово владельца, категорично):
  канва остаётся в вебе без изменений; в десктопе её НЕТ и не будет — ни в толстом, ни в
  тонком клиенте. Из планов переноса вычеркнут полностью.
- 2026-12-13 (поздний вечер) — **выкат: пульт отдела на v11.3 — первый экран пересборки**:
  `desktop/ui/modules/agents/panel.js` переведён на DOM мокапа (desk14 → header14 → чипы
  отделов + health14 → taskbox13/task14 → grid14 [поток+задачи | ЭДО+фирмы]), ids и
  data-контракты прежние — живые данные и привязки не менялись. Слой `design113.css`
  подключён в index.html статически (выключение `ape_design113=0` — сравнение на время
  порта). «Запустить агента» на кнопке → «Запустить» (правило владельца 03.10, сторож
  держит тест). Подборка desktop/dept/agents: 460 passed; сторож дизайна видит слой.
  Контейнер 22:4xZ, health-ok; panel.js и слой в бандле проверены.
- 2026-12-13 (поздний вечер) — **«делай все» — весь план пересборки одобрен** (слово
  владельца): порт всех экранов v11.3 с живыми данными → тег desktop-релиза (win+mac arm)
  → выкат путём А → тонкий клиент следующим заходом. Порядок экранов: пульт → чат →
  решения → прогоны → клиенты → кабинет → настройки/расходы + модалки; правки по ходу
  показываю, отдельные врат-подтверждения экранов отменяются (подтверждает релиз целиком).
- 2026-12-13 (поздний вечер) — **смена плана: релиз десктопа на новом дизайне** (слово
  владельца «сделаем проще»): пересобираем UI десктопа на мокапе v11.3 с подключением живых
  данных → новый релиз desktop (win + mac arm) → катим путём А; тонкий клиент с тем же
  дизайном — следующим заходом. Витрина-iframe (b287c08) остаётся как справочник при
  пересборке. Правило «Граф — из живого прода» в силе.
- 2026-12-13 (вечер) — **выкат b287c08: мокап v11.3.2 в десктоп «как есть»** (слово владельца
  «катить как есть из мокапа надо в десктоп»): файл `desktop/ui/design/v11.html` (самодостаточный
  экспорт воркспейса дизайнера: шрифты data-URI, скрипты инлайн) едет бандлом пути А без
  пересборки .exe; вход — палитра Ctrl+K и быстрые кнопки рейла «Дизайн v11.3 · мокап»
  (уровень ≥ manager, iframe `.dsn-frame`, приём экрана Верстака из пульта). Контейнер
  22:24Z, health-ok; проверено живьём: `/desktop-ui/design/v11.html` → 200, ключ
  `design/v11.html` в `/desktop-ui-bundle` есть. Данные мокапа постановочные — витрина врат
  переноса: экраны пускаются вживую по одному после слова владельца.
- 2026-12-13 (вечер) — **двухколейность переноса дизайна** (слово владельца): мокап катится в
  **десктоп как есть** (desktop/ui, Путь А, по вратам — экран за экраном после подтверждения);
  Верстак **наследует дизайн** (токены), и из этого дизайна позже пересобираются экраны
  отделов. Веб (ЛК/админка) не трогаем.
- 2026-12-13 (вечер) — **тонкий клиент — только десктоп** (слово владельца): лёгкая
  десктоп-оболочка с входом логин/пароль или SSO, ведущая на порт веб-прода (8091);
  веб-PWA отвергнут (веб сам по себе тонкий, вторая оболочка в браузере — дублирование).
  Вход решает Keycloak realm `abop` (direct grant уже жив; SSO — identity brokering в
  realm при появлении внешнего IdP). Реализация — отдельным заходом; веб не трогаем.
- 2026-12-14 (день, позже) — **выкат 17d4820: рейл = кольцо мокапа + фичевые остатки** (слово
  владельца «коммит и деплой»): push origin → tar из git archive → /opt/abop →
  deploy-webapi.sh → health-ok (families 11, skills 70). Бандл `/desktop-ui-bundle`
  `bd65d4df52c7`, РЕЙЛ_КОЛЬЦО и store.js проверены в бандле; app.js/store.js md5 =
  локальным. Рейл: 8 пунктов мокапа + подвал «Клиенты/Настройки», представление из шапки
  убрано; индикатор бюджета живой (был мёртв — refreshCost читал несуществующие узлы).
  Сторожа переставлены (9 тестов). .exe не пересобирался (путь А).
- 2026-12-14 (день) — **выкат 38b5f85: сведение старых экранов к виду мокапа** (слово владельца
  «дизайн где нормальный? всё вперемешку» → «коммит и деплой»): слоем в design113.css токены
  карточек обнулены (без стекла/градиентов/теней), .kpi/.tile → stats10, .tag → chip10,
  кнопки/инпуты — базовые рецепты мокапа; скроллбары тонкие; «Недавние чаты» в рейле
  постоянные. Бандл `2760347486cf`, сведение проверено в файлах бандла. .exe не пересобирался.
- 2026-12-14 (утро, позже) — **выкат bf1167d (6d46024): весь мокап v11.3 в десктопе на живых
  данных** (слово владельца «коммит и деплой»): tar из git archive → /opt/abop (git-репо на
  сервере нет — только tar-выкат), контейнер health-ok, бандл `/desktop-ui-bundle`
  `b7e63ab0583c` (routePill/ЭДО/действия карточки/доска — проверены в бандле). Серверная
  ручка `GET /api/runs/{id}/thread` живая: 401 без токена; «К диалогу» end-to-end — прогон
  `run-sverka-acts-2026.v1-e0f7cd` → нить 42 «Документ: Акт_сверки…» + исходная задача.
  .exe не пересобирался (путь А); тег релиза не ставился.
- 2026-12-13 (вечер) — **выкат edaf590: перенос «Мой отдел» (пул, мокап v11.3.2) в Верстак**
  (слово владельца «переноси и важно встроить верстак»): контейнер 18:11Z, health-ok.
  Перенос = НЕ новая страница, а живой механизм: 4 блока реестра (поток_находок — группы
  причин с суммами/стадией петли, входящие_эдо — витрина ожидания ящика, клиенты_места —
  ape.клиенты×вычитка журнала, отчёты_агенты — прогоны семьи), раскладка «расчётный» = пул.
  Живая проверка через JWT-шов (luda-seam): finance → 1718 открытых · 21 группа, топ
  «Возврат аванса ×974 · 26,2 М ₽ · высокая», «способ выбран» у 187; клиенты 3, прогоны 6,
  ЭДО-слот ждёт словами («креды решает владелец»); блоки на проде: 25. exec-проб
  `AttributeError _pool` — артефакт голого exec (пул живёт в lifespan), живой API читает
  реестр. Десктоп открывает экран тем же маршрутом /verstak/otdel.html (сайдкар-прокси,
  панель агентов → «Отделы») — .exe не пересобирается. Сюит 3566. Воркспейс дизайнера
  распакован в _design_ws3/ (вне git); переносился смысл и состав, НЕ DOM мокапа (урок
  v5→v6): блоки на живых токенах Верстака.
- 2026-12-13 (вечер) — **выкат 7df1041 (Д2+Д8/cost_rub) на прод + пересборка серверного luda-v2
  из b04d9b3 (Д8+Г4)** (слово владельца «выкатывай»): контейнер 16:51Z, health-ok; бандл
  `/desktop-ui-bundle` `8427c2985fb0`, panel.js побайтово (md5 `6a703853`, paintEdgeInsp/
  seamHint/startPoll + theme .gnstat/.fld в бандле), `cost_rub` в llm_pools контейнера. luda-v2:
  образ `6924725c7753`, volume `luda-data` жив (аудит baf8f68c сохранился), env перенесён
  inspect→env-file (секретный файл удалён), health 200; живые проверки в exec: profiles
  assist/align/interpret в сторе, drift {None, off}, usage пишет вызовы/токены (fallback Router
  без cost_rub → ₽ 0 — честно), `compare(drift_pct=)` несёт reassessment, ручки
  /api/audits/reassessment и /api/settings/drift зарегистрированы (за Keycloak — входом);
  JWT-шов из контейнера 200 (токен 1246). Временные файлы вычищены. Отвергнуто коммитить
  designer-package.rar (не мой артефакт). Окно рассинхрона десктопа закрыто честной деградацией:
  панель на старом .exe подсказывает «обновите оболочку» (Python-сайдкар едет только тегом
  desktop-vX.Y.Z).
- 2026-12-13 (вечер) — **порядок хвоста: Д2+Д8+Г4 одним заходом** (слово владельца «дальше
  идем»): Д2 — единственный незаблокированный пункт волны 1 (F20 ждёт методолога — 30 НДС-кейсов
  с эталонами + слепое ревью; Tier 2 за данными/разрезами; Tier 3 за кредами СБИС). Д8 —
  репо luda-v2, экономный путь через шлюз ABOP (не свой реестр); Г4 прицепом в Д9-остаток.
- 2026-12-13 (ночь) — **выкат 019601c (П5) на прод** (слово владельца «коммит и деплой»):
  контейнер 15:38Z, health-ok. Живая проверка `dependents` в exec: audit1c-nsi → рецепт
  audit1c_refs + итог 5 (навыки); bank-base честно пуст в exec-контексте (агент выписок читает
  cash_movement, а рецепты PG в exec не инжектированы — в живом API стор отдаёт oddc_bank).
- 2026-12-13 (ночь) — **П5 «методолог-цикл»** (слово владельца «бери П5»): зависимые набора —
- 2026-12-13 (ночь) — **П5 «методолог-цикл»**: зависимые набора —
  `GET /api/data/rules/{rid}/dependents` (навыки по data-need / агенты по узлам-источникам /
  рецепты, кормящие предмет; UI-строка «зависимые — …» в шапке набора); откат несёт основание
  (`причина` → аудит, «не названа» при молчании). Версии/конверт/dry были живы. Остаток —
  история тел версий (ретроспектива остаётся конвертом прогона). Тесты 5, сюит 3550; в копии.
- 2026-12-13 (ночь) — **выкат 7891c73 (Д4) на прод** (слово владельца «комит и деплой»):
  контейнер 15:16Z, health-ok. Живая проверка в exec: `dedup_key` устойчив к порядку полей,
  конверт команды несёт ключ, `_статус_доставки` говорит «отправлено — результат уточняется».
  Первая команда, опубликованная с прода после выката, уже едет с контрактом abop.command/1.0.
- 2026-12-13 (ночь) — **Д4 «доставка» (сторона шва ABOP)** (слово владельца «да продолжай»):
  dedup_key в конверте команды (контракт abop.command/1.0 — републикация даёт тот же ключ,
  коннектор сходится к одному объекту), статусная машина заявки словами (подготовлено →
  отправлено/результат уточняется → создано/не создано), сверка ДО повтора в DLQ-replay
  (done → 409 с результатом; sent <15 мин → 409 «в полёте»). Остаток — коннектор-воркер
  (вне репо): хранить внешний id по ключу. Тесты 7, сюит 3545; в рабочей копии.
- 2026-12-13 (ночь) — **порядок хвоста: взят Д4 «доставка-статусная машина»** (слово владельца
  «да продолжай»): Д4 нужен до ЭДО/внешних действий — повтор отправки обязан сходиться к одному
  внешнему объекту. Отвергнуто: Д2 (GraphLens, десктоп-UI — не блокирует внешние контуры) и
  П5 (методолог-цикл — важен, но доставки дороже: необратимые действия без идемпотентности
  множат задачи в трекерах) — оба в очереди следом.
- 2026-12-13 (ночь) — **выкат 93bb138 на прод** (слово владельца «коммит и деплой»; Д3+F01+F11):
  контейнер 14:42Z, health-ok; бандл `41c689af` побайтово. Живая проверка в exec: типов
  первички 6 (укд и счёт на месте), `качество_полей` несёт разрез `по_типам`; типы и правила
  едут данными пакета — пересева не нужно.
- 2026-12-13 (ночь) — **Хвост волны 1 + F01 + F11** (слово владельца «делаем остаток волны 1,
  F20, Д8, F01, F11, Tier 2/3»): **Д3** — MCP-шлюзы с явными режимами `tools_mode`
  (all/selected; ноль выбранных = ноль доступных, не тихий возврат к отделу; новый тул реестра
  виден только «всем»; нарезка без режима = selected — совместимость с 11.12); **F01** — типы
  первички данными: `type-ukd` (признак схемы ON_NSCHFDOPRKORR, xpath-якоря формата
  корректировки; поле «схема» не объявлено, пока xsd не привезён — сторож «не обещай схему,
  которой нет») и `type-schet` (счёт на оплату: фразы, регулярки, деньги меткой слева порог
  0.95 — человеку); `качество_полей` несёт разрез `по_типам`; **F11** — результат несёт `входы`
  (снимок версий сущностей) + fingerprint, реестр адресно помечает `к_пересмотру` подтверждённые
  label при смене снимка (не сносит), ключ по фактическим полям — правка описания не рвёт
  историю. Сюит 3538 зелёный; правки в рабочей копии — коммит по слову. Остаток списка
  владельца: Д2/Д4/П5, F20 (эксперимент), Д8 (репо luda), Tier 2/3 — частично за данными/ЭДО.
- 2026-12-13 (ночь) — **выкат F21 на прод** (слово владельца «коммит и деплой», коммит
  `64621d2`): контейнер 14:04Z, health-ok; набор `audit1c-pairs` в образе (правила едут
  пакетом). Живая проверка в exec: организаций в данных прода 2, пара 1 — правило сразу
  нашло настоящее расхождение: РТ-0005 на 215 000 (15.05.2024) отражено одной организацией
  группы и не найдено у второй («техническое», P1). Волна 1 по §5 закрыта: F06/F12/F10/F21 —
  на проде.
- 2026-12-13 (ночь) — **Волна 1: F21-механика «Сверка взаиморасчётов»** (слово владельца
  «дальше F21»): `сверка_сторон` ищет почти-пару непарной строке и кладёт тип расхождения
  (датное/суммовое/техническое + кандидат) фактами — усиливает акты, банк и пары разом;
  раннер `проверки_пар_юрлиц` (контейнеры пар юрлиц из doc1c холдинга, набор `audit1c-pairs`,
  контроль `по_типам`, честное «меньше двух организаций»); в прогоне рядом с банком; CHECK_META
  + норма. Сальдо пары не сверяется — контрагентского разреза в данных нет, молчать об этом
  враньём. Тесты test_pair_recon.py (8), сюит 3529 зелёный; правки в рабочей копии — коммит
  по слову владельца.
- 2026-12-13 (вечер) — **выкат F12+F10 на прод** (слово владельца «коммит и деплой и дальше F21»,
  коммит `ab6794a`, 15 файлов +869/−384): контейнер 13:38Z, health-ok (families 11, skills 70),
  бандл `bee7d011` побайтово; правила банка с B4 и material-ветка approve — в образе, пересева
  и засева не нужно (заявки демо не требует: материал рождается только живым отказом правила).
- 2026-12-13 (вечер) — **Волна 1: F10 «Недостаточно данных»** (слово владельца «продолжай»):
  CANNOT_VERIFY — честный исход, не тишина: правило объявляет «исход: нельзя_проверить» +
  «нужен {что, у_кого}» (статпроверка набора требует «нужен» — «не знаем чего» это дыра);
  раннер метит находку видом «нельзя_проверить» и считает отдельно от расхождений; прогон
  создаёт HITL-заявки канала `material` (одна на правило, дедуп по pending; клиент прогона
  едет в заявку); approve = пометка «запрошено», доставки нет — материал приедет снаружи и
  проверка вернётся повторным прогоном. Носитель — B4 «сальдо выписки не заявлено» (bank-base).
  Метрика v1 — контрольные поля; корректность отказов — разметкой позже. Тестов 6 (включая
  approve-ветку), сюит 3520 зелёный; правки в рабочей копии — коммит по слову владельца.
- 2026-12-13 (вечер) — **Волна 1: F12 «Очередь исключений»** (слово владельца «продолжай»):
  заявка HITL несёт клиента прогона и сумму/риск узла, `?client=` фильтр очереди со списком
  клиентов (изоляция этажами: ABAC-семья и арендатор выше — клиент режет видимое), история
  повторных прогонов в карточке заявки (`hitl_store.повторы`), чипы клиентов в веб-карточке,
  клиент/сумма/риск в мета. Сумма — только объявленная (`cfg.сумма`/`payload.сумма`): код
  выдумывать не вправе. Тесты `test_hitl_f12.py` (5, изоляция проверена на всех трёх этажах),
  сюит 3514 зелёный; правки в рабочей копии — коммит по слову владельца.
- 2026-12-13 (день) — **выкат F06 на прод** (слово владельца «коммит и деплой», коммит
  `d0d3286`, 22 файла +1351): контейнер 12:46Z, health-ok (families 11, skills 70, адаптер
  `bank` в списке); правила банка едут пакетом finance из образа (пересева не нужно). Засев
  демо руками (`_deck_tmp/seed_oddc_bank.py`: save_recipe `oddc_bank` editor=f06-seed +
  data_run → 3 выписки / 29 строк, 0 отброшено). Живая проверка в exec:
  `проверки_банка` → 7 находок, все посевные числа до рубля (B1 дубль 19.09·120000, B2 итог
  августа −1000000, B3 разрыв 01–04.09, S1 ПП-1099+65000 и дубль-строка, S2 935000 и
  −1045000; июль чист). Находки в реестр попадут прогоном сверщика (audit1c-checks) —
  приёмка вместе с F08 (Яна).
- 2026-12-13 (день) — **Волна 1 стартовала: F06 «Контроль банка»** (слово владельца «потом иди
  в Волну 1»; по §9 сначала проверили Д1 — закрыт ранее `57cecbf`, статус в бэклоге). Сущность
  `bank_statement` + адаптер `bank` (1CClientBankExchange) + наборы `bank-base`/`bank-sverka`
  + раннер `ape.проверки_банка` в прогоне рядом с первичкой (находки в тот же реестр) + 3
  предиката + CHECK_META/нормы + демо-выписки с посевом (точные числа) + 11 тестов; весь сюит
  3509 зелёный. Правки в рабочей копии — коммит по слову владельца. Отвергнуто: второй движок
  для банка и жёсткий фильтр выписок по организации (счёт ≠ организация: незаявленная
  организация считается, счёт/период — в контроль).
- 2026-12-13 — **выкат-синк доков + abop-77 подтверждён** (слово владельца «коммить и деплой
  накопленное»): ночная автопушка отработала — `run_metrics.push` 03:00 МСК, окно 12.12,
  pushed 1 / orphans 9 / errors 0 (LUDA принял, транспорт чист). Код прода уже = main
  (md5 run_metrics_push/web_api/бандла побайтово; выкат F05 16:47Z всё покрывал), накопленное —
  только доки (журнал Д7/Д9 вечера 12.12 + devlog) → контейнер пересоздан из того же кода,
  /opt/abop синхронизирован с HEAD. `designer-package.rar` не коммитится (бинарник вне git).
- 2026-12-12 (вечер) — **№4 волны 1 (Г2/Д9): взяли в работу по слову владельца «делай 4»** —
  проверка показала: фича уже была (кнопка «Запустить пилот» + `/api/abop/send`, шов b507a82,
  выкачена с Д7), ручки жили без тестов. Закрыто тестами (`tests/test_seam_endpoints.py`, 5:
  шов не настроен / send несёт бандл+units плана / отказ ABOP честен / pull GET+ingest+201+
  сохранение) и live-проверкой (JWT из env контейнера luda-v2 → ABOP 200 — путь кнопки).
  Финальный визуальный клик — за владельцем (PKCE-логин не автоматизируем). Г4 (порог дрейфа)
  — остаток Д9, решение владельца.
- 2026-12-12 (вечер) — **Д7-остаток закрыт (порядок работ — слово владельца «делай Д7», F06
  отвергнут первым — большой спринт волны 1, петля короче)**: Г5 — declared-план
  vp-consumer-loan переведён в units-канон §9.1 (был 900 секунд без unit → compare прятал
  дельту навсегда; теперь 0.25 hours + rub/ratio, сторож-тест на равенство единиц плана и
  факта; luda-v2 `f5ba4f7`). Серверный luda-v2 пересобран и обновлён (units-код 202397a +
  базлайн: образ `c6523d1e`, контейнер `bff2d4ae`, env-file/volume/network прежние —
  `/root/luda-deploy-20261212.tgz` + `luda_deploy.sh`). **E2E петли доказан**: ручной
  `push_once` из abop-webapi → LUDA ingest **201 accepted** (демо-контракт `baf8f68c…`,
  window 2026-12-11, pushed 1 / orphans 9 / errors 0; actuals пуст — прогонов семьи нет,
  честно «в факте не измерено»); pull-ручка `GET /api/contracts/{id}/run-metrics` → 200 с
  бандлом. Автопуш ночью (03:00 МСК) повторит; abop-77 — утром по лог-строке
  `run_metrics.push`. Кнопка «Тянуть факт из ABOP» (POST /api/abop/pull) — проверить кликом
  в консоли владельцем (обе её половины доказаны API-уровнем).
- 2026-12-12 (ночь) — **F05 остаток: витрина источников первички (бэклог-аудит, Волна 0)**:
  `GET /api/pervichka/sources` собирает перечень из данных — реестр систем с новым полем
  «первичка» (`systems.primary_source`, колонка идемпотентным ALTER; сеется для mailpit —
  почта-демо), подключение — коннектор/рецепт с `system_id`, каналы приёма — рецепты шага 0
  с полем «источник», чат — та же env/предел, что у приёма (`ПРЕДЕЛ_ВЛОЖЕНИЯ_БАЙТ`). Блок
  «источники первички» — «Данные»→«Коннекторы» (веб), метка «первичка» в витрине «Доступ».
  Отвергнуто: переводить канал по `kind` системы (mailpit — kind rest, а почта; метка врала
  бы) и заводить справочник «банк-API/почта/папка» в коде ручки — новый источник должен
  становиться записью реестра, а не релизом. **Миграция прода после выката** (реестр там
  засеян раньше — `seed_if_empty` одноразовый; колонка приедет ALTER'ом):
  скрипт в контейнер тем же способом, что проверка миграций 12.12 (`docker cp` +
  `docker exec`, `sys.path` `/app`+`/app/cli`): `UPDATE systems SET primary_source=true
  WHERE id='mailpit'` через `server.db._conn`; коннектор «Почта (mailpit)» — тем же
  способом через `dataplane_store.save_connector`.
  Тесты: `tests/test_pervichka_sources.py` (9), снимок маршрутов обновлён.
- 2026-12-12 (~20:50) — **F05 витрина ВЫКАЧЕНА на прод (слово «комит и деплой»)**: коммит
  `11ed0fe` (11 файлов, +424/−14), `git archive` → `/opt/abop` → `deploy-webapi.sh` →
  **health-ok** (families 11, skills 70). Бандл md5 `94221737f34269b66fb9d7c2174542da`
  побайтово = /opt/abop = контейнеру; контейнер пересоздан (StartedAt 16:47Z). Ручка
  `/api/pervichka/sources` → 401 без токена (жива, за auth). Миграция выполнена
  скриптом (`_deck_tmp/f05_migrate.py`, docker cp + docker exec, `async with
  _db._conn` — `_conn` асинхронный контекст-менеджер): колонка есть, mailpit →
  `primary_source=true`; коннектор «Почта (Mailpit)» на проде УЖЕ был (`system_id=mailpit`,
  адаптер http) — новый не заводился, витрина видит его подключённым. Полный сьют
  3498 passed (+9). Грабля: `webapp/build.py` без аргумента = только `check` (сверка),
  запись бандла = `build` — «CHECK FAIL» без записи лечится явным `build`.
- 2026-12-12 (поздний вечер) — **v11 += четвёртая правка: «Недавние чаты» (владелец,
  «задание дизайнеру в работу»)**: сейчас блок — плоские 5 последних. Новая механика —
  DESKTOP_V11_SPEC §2.8: пин 📍 и звезда ★ в строке; свёрнуто 3 (пины → свежие), блок
  визуально отделён; дропдаун до 10 чатов, видно 5 (пины → звёзды → свежие), внизу
  «Показать ещё» акцентным цветом → правая панель на всю высоту (как live13 «Сейчас»)
  со секциями Закреплённые / Отмеченные / Другие и поиском в шапке; Ctrl+K открывает
  панель, Esc — послойно. Пакет дизайнера поднят до BRIEF v1.3 — задание в работу:
  v11 = v10.4 + восемь правок §2.1–2.8. Отвергнута модалка поиска чатов как отдельный
  экран: поиск уезжает в шапку панели всех чатов.
- 2026-12-12 (вечер) — **v11 += три правки владельца по работе со стартом чата и
  навигацией** (дополнение к принятию v10.4): (1) лаунчер старта — подразделы «Ещё»
  (навыки/инструменты/шаблоны/проект/контекст) отдельными плитками на лендинге чата,
  выбор из панели ложится в тред карточкой-следующим-действием; (2) адресат поручения
  наследует RBAC — дефолт «отдел пользователя → супервайзер», список агентов только из
  разрешённых, отдел пишется в мета всегда (сейчас `case 'pick'` — «автовыбор + все
  агенты», прав нет); (3) тупики навигации — аудит v10.4 нашёл: модалки без Esc и
  крестика (и глушат Ctrl+K), цепочки попапов без «← на уровень», полноэкранные вью
  без «назад», останов прогона без подтверждения; правила Н1–Н5 и чек-лист —
  DESKTOP_V11_SPEC §2.5–2.7, приёмка §4. Отвергнуто держать лаунчер только в «Ещё»:
  возможности нужны со старта, а не с третьего клика.
- 2026-12-12 — **дыра tenant у hitl/chat/board закрыта схемой и швом (владелец: «делай»)**:
  `hitl_items` — `миграция_ключа` (PK tenant+id, как у agent_versions) и tenant во всех
  запросах; `board_entries` — уникальный индекс пересоздан как `(tenant,scope,key,author)`
  (области fam-*/usr-* у двух компаний совпадают — без тенанта это порча записей, не только
  утечка), ON CONFLICT синхронно; `chat_threads` — второй замок поверх `sub` (tenant в
  owns/threads/create). Фоновые проходы без контекста запроса обходят арендаторов ПО ЗАПИСЯМ:
  `сроки_loop`/`уборка_loop` — через новый `hitl_store.аренаторы()`, шина (`command.done`) —
  через `find_by_command` (command_id глобально уникален, тело читается от имени найденного
  арендатора). Отвергнуто: чинить в ручках (каждая новая ручка — новая дыра; шов в сторах —
  политика tenancy.py). Тесты: +5 негативных в `test_client_isolation.py` (очередь не видит
  соседа, approve/purge чужого не действует, фон обходит обоих, шина пишет соседу от его
  имени, доска не слипается, чат закрыт вторым замком). Сторож раскладки (test_tenancy.py)
  расширен на три новые таблицы — и сразу нашёл: `blackboard.load` собирал фильтр списком
  условий (`" AND ".join(conds)`) — перестроен текстом запроса; у самого сторожа починен
  разбор f-строк (текстовые куски поодиночке давали ложную дыру «UPDATE … SET»). Сквозных
  читателей стало четыре — оба новых названы с причиной.
- 2026-12-12 (вечер) — **F09 остаток: альтернативы причины — отдельным полем (владелец:
  «дальше по беклогу»)**: правило объявляет `варианты_причины`, движок (`checks.проверить`) и
  перевод в форму аудита (`ape._audit1c_находка`) несут их в карточку и реестр. Карточка
  прогона — `explain.cause_alternatives` (подсказка про договор уехала из «последствий»:
  «чем грозит» ≠ «чем может объясняться»), реестр — поле в записи и группах, карточка реестра
  рисует «возможные иные причины» ПЕРЕД способом («а точно ли ошибка?» до «что делать»).
  Демо-правила M1 и «платёж по другому договору» объявляют по два варианта; руководство
  методолога — RULES_AUTHORING п. 6б. Отвергнуто везти варианты в consequences: смешение
  разных вопросов карточки.
- 2026-12-12 (поздно вечером) — **выкат d63621f на прод (слово владельца «коммит и деплой»)**:
  tenant-шов + сторож + F09; бандл UI `b68bc7a2916f` (`.cause-alt` подтверждён в
  `/desktop-ui-bundle`); миграции в PG подтверждены запросом (`hitl_items_tenant_pkey`
  составной, tenant-колонки у чата и доски, `idx_board_unique (tenant,scope,key,author)`,
  340 заявок унаследовали `default`); правила вертикалей читаются из образа живьём —
  пересева не нужно (в отличие от рецептов). Сьют перед выкатом: 3489 passed.
- 2026-12-12 — **F08 приёмка подготовлена на проде (владелец: «проверить и досеять»)**: рецепт
  `oddc_transactions` НЕ подхватывается деплоем сам (файл `demo/oddc/recipes.json` едет в образ,
  а стор рецептов живёт в PG и на старте не досеивается из демо-файлов) — засеян руками
  `save_recipe` + `data_run`: 36 проводок в canonical store. Проверено вживую: раскладка
  2026-08..09 — 10 строк расшифровки, все с дт/кт/пров_uuid; чужие 219 transaction-записей
  (Dolibarr/invoices/payments) демо-документов не касаются; шаблон отчёта oddc пересеялся с
  колонками Дт/Кт/Проводка. Осталась приёмка Яны: «Собрать и запустить», один период.
- 2026-12-12 — **десктоп v10.4 принят целевой канвой; вектор v11 зафиксирован (владелец,
  по оценке сверки с живым кодом)**: кожа v10.4 = живые токены 1:1 (bg/accent/Manrope/
  IBM Plex Mono, светлая `[data-theme=light]`), инжекты И1–И7 из v8-спеки в мокапе
  закрыты. Решения по развилкам: **граф-линза десктопу не нужна** (из врат переноса
  исключена; снятие живого graphlens — отдельное слово), **Кабинет вернуть** (личный
  стол: квота, системы, личная база, «Мои расписания»), **выбор модели юзером** — фича
  в PRODUCT_BACKLOG («Фронт из канвы v10.4»), **возражения/меморандум** — фича там же;
  обе канву не покидают. Дельта-правки v11: минимум 10px (9px в мокапе поднять),
  corpus виден узлом (не только селектор), шторка тулов при переносе наследует живые
  формы (ТУЛ_ПОЛЯ, артефакты, краткая строка ответа). Отвергнуто переносить шторку
  v10.4 как витрину без исполнения. Документ: `designer-package/docs/DESKTOP_V11_SPEC.md`,
  v10.4 скопирован в `designer-package/mockups/`.
- 2026-12-12 — **развилка §9.1 закрыта на проде в обоих продуктах (владелец: «делай»)**: ABOP
  `41ce990` выкачен (архив HEAD → scp → tar поверх → deploy-webapi.sh, health-ok; гейты
  RELEASE_DISCIPLINE: build-check + 3471 тестов зелёные). Pull-ручка `/api/contracts/{id}/
  run-metrics` на проде отдаёт бандл с `units` (у `baf8f68c` actuals пусты честно: прогонов
  кредитной семьи нет — незнание, не бага). Серверный luda-v2 (8810) пересобран из `202397a`:
  образ `b4c348d0`, volume `luda-data` жив, health 200, шов ABOP жив (JWT 200 → pull 200);
  compare внутри образа проверен вживую: days↔hours → `unit_mismatch`, дельта скрыта с
  причиной, legacy без unit — дельта как раньше.
- 2026-12-12 — **постоянный агент НСИ заведён (решение владельца «постоянный агент нужен»)**:
  `authored-74380c-методолог-нси-outline.v1` (methodology/methodologist, **deployed**,
  verification ok, конверт A2) — граф: corpus-узел `outline` (collection outline, top_k 4) →
  spec-reviewer → one-three-one. Живой прогон (run…-3561df, 49 сек, 1.61 ₽, job done): агент
  сам вызвал `outline_search` → `outline_doc` (ФСБУ 28/2023, [3][01][001], 388 симв) — тулы
  отдела и корпус в одном графе; раньше узла не было ни у одного прод-агента. Заведён через
  `/api/agents/author` + `/status` от сервис-аккаунта luda-seam (manager).
- 2026-12-12 — **F39 «изоляция/права/аудит» закрыт проверкой, а не обещанием (бэклог-аудит, Волна 0)**:
  негативные тесты `tests/test_client_isolation.py` (гейт данных `_gate_agent_data` закрывает
  сущность чужого клиента до исполнения + отказ в аудит ИБ; находки не видны соседнему
  арендатору; две организации одного арендатора не слипаются) + витрина `GET /api/access/matrix`
  (support+, область × система из тех же scope, что читает гейт). ПОСЫЛКА АУДИТА «кода почти не
  нужно» ОПРОВЕРГНУТА: `hitl_items`/`chat_threads`/`board_entries` — таблицы без tenant; на
  одноарендаторном проде невидимо, при втором арендаторе — утечка. Чинить схемой — отдельное
  решение владельца, в F39 не вошло.
- 2026-12-12 — **F05-минимум «вложение чата → реестр клиента» реализован (бэклог-аудит, Волна 0)**:
  `POST /api/pervichka/intake` принимает `клиент` (id/название из реестра; 404 нет, 422 выключен) —
  организацию даёт карточка, свободный набор не считается (грабля 09.11 поймана тем же приёмом, что
  в clients.py). Файл ложится в папку приёма И сразу в `primary_doc` шагом 0 того же адаптера inbox
  (не ждать прогона рецепта): хеш/дедуп, формат, текстовый слой; провенанс «чат:кем_прислано:кто_
  принял». Отвергнуто: писать запись собственной конструкцией мимо адаптера — разошлась бы форма
  записей конвейера и моста. Остаток F05 (витрина источников из реестра систем) — волна 1+.
- 2026-12-12 — **F08 «ОДДС до проводки» реализован (бэклог-аудит, Волна 0)**: происхождение
  строки — расшифровка несёт проводку документа (дт/кт/пров_uuid, счётчик при разнесении
  несколькими); спорное — тоже. Проводки — отдельная сущность `transaction` (демо: рецепт
  `oddc_transactions`, uuid = uuid5 от документа; у заказчика — postgres-адаптер к учёту),
  раскладка не фильтрует их по периоду: движение уже отобрано, а дата проводки та же.
  Отсутствие проводки — пустое происхождение, НЕ ошибка: выписка может прийти раньше учёта.
  Агент «Подготовка ОДДС» → «Агент банковских выписок» (agent_body.json, подхватится при
  следующем «Собрать и запустить»). Приёмка (один период, Яна) — после деплоя.
- 2026-12-12 — **развилка §9.1 (единицы time_to_close) → соседней сессии abop-77, я беру
  F08/F05/F39 (владелец: «отдай это соседней сессии а сам делай F08/F05/F39»)**: развилка
  расширяет wire §4-bis обоих продуктов и запирает только честный показ дельты Д7 — не
  блокирует банковскую линию; выбор единиц остаётся за владельцем в рамках закрытия Д7.
- 2026-12-12 — **встройка тулов по шаблону через API (владелец: «отдельную ручку в дата
  план по шаблону с настройками»)**: `GET/POST /api/tools/templates[/{tpl}]` + `DELETE
  /api/tools/{id}` в `routes/tools.py` рядом с рукописным заведением. Шаблон — код
  (`department_tools.ШАБЛОНЫ`, сейчас один: `outline` → тулы outline_search/outline_doc),
  экземпляр — запись сущности `тул` (append, повторная встройка = новая версия). Право —
  дверца рукописных: manager своего отдела, общий/чужой — admin. Отклонено: писать в PG
  напрямую (нет дороги снаружи контейнера, теряется версионность/тенант/аудит) и отдельный
  `routes/data.py` (тулы уже живут в tools.py). Отключение — append версии «отключен»: true.
- 2026-12-12 — **встроенные тулы отделов + Outline-тулы (владелец: «проектируй и заводи»)**: у
  записи реестра `тул` появился `тип: "встроенный"` — исполняет сам ABOP (`department_tools.
  вызвать_встроенно`), без песочницы/раннера/цпу-бюджета; отдел-скоуп и guardrails те же
  (проверяются в `run_tool` до исполнения). Вид `outline` — забор НСИ: тулы `outline_search`
  (поиск по названию, вход `{"запрос","предел"}`) и `outline_doc` (текст документа с потолком
  6000 зн., вход `{"документ"}`), отдел `общий`; наружу — через MCP `dept_tools`/`dept_tool_run`
  как у docker-тулов. Живой прогон-доказательство RAG-цепочки Outline: клон агента с
  corpus-узлом `outline` → `norms_enriched=3` (нормы ФСБУ/ПБУ в находках), run-audit1c-
  holding-2026.v100-f57d66.
- 2026-12-12 — **инцидент: routerai переименовал модели, прод-LLM лежал; пул починен (владелец:
  «Да, чини»)**: шлюз требует полные имена «вендор/модель»; member пула прогона
  `deepseek-v4-pro` → 400 «Model not found» (между 07 и 12.12; профильные env-каскады с
  префиксами не пострадали — сломан именно llmPools). Фикс: pool-c39932be `standard` →
  `deepseek/deepseek-v4-pro` (editor=owner-12.12-llm-pool-rename). `local/qwen3-30b-a3b`
  (Vast) мёртв (ConnectError, кредит) — оставлен в каскаде по решению владельца, перепрыгивается
  cooldown'ом. Проверка прогона после фикса: LLM жив, 4 вызова deepseek, 5.14 ₽.
- 2026-12-12 — **единицы time_to_close = часы + поле `units` в wire §4-bis (развилка §9.1 передана
  владельцем автору Д7 через abop-53; выбрано: явный unit у каждой метрики, канон hours)**:
  секунды давали ложно-точную дельту («улучшение в 40 000 раз» к базлайнам пакетов в днях),
  дни — грубо для прогонов; часы — общий знаменатель. Эмиттер конвертирует seconds→hours и
  шлёт `units` (run_metrics_emit.py, 13 тестов); LUDA-часть сделана в рабочей копии luda-v2
  (RunMetrics.units; compare: объект-базлайн пакета → value+unit, дельта скрыта при
  несовпадении — state `unit_mismatch`; emitter несёт unit из baseline.yaml, vp-1c-monthend
  помечен days; экран Result — чип «единицы несопоставимы»; тесты зелёные). Коммиты
  обоих репо — по слову владельца. Отвергнута безъединичная конвертация в
  compare: молчаливые допущения о единицах — источник самого бага.
- 2026-12-12 — **постоянный агент с corpus-узлом Outline (владелец: «постоянный агент нужен»)**:
  заводим на проде агента с узлом корпуса `outline` в графе — сейчас его нет ни у одного
  прод-агента (цепочка доказана клонами `…-7c1d94`/`…-f57d66`); очередь за заводом.
  До того — апдейт брифа дизайнера по десктопу под v7 и новые фичи.
- 2026-12-12 — **сироты автопуша не шумят (владелец: «делай»)**: контракты, чей аудит LUDA не
  знает («в LUDA не найден», §4-bis.4 — старые демо), уходят в категорию `orphans` с уровнем
  info, не warning — девять предупреждений каждую ночь глушат бы сигнал настоящих сбоев.
  Отвергнут фильтр по ingested_at: долгий живой пилот выпал бы из доставки по возрасту.
- 2026-12-12 — **автопуш RunMetrics ABOP→LUDA (владелец: push, окно = сутки)**: фоновый цикл
  `server/run_metrics_push.py` (lifespan web_api, 03:00 МСК, окно «вчера целиком», env-гейт —
  без LUDA_* молчит). Транспорт зеркальный: клиент `abop-seam` в realm `luda`
  (client_credentials, сервис-аккаунт approved/auditor в approvals.json LUDA — гейт проверен:
  422 вместо 401), секрет `/opt/abop-luda-seam-secret.txt`; env: LUDA_INGEST_URL (8810),
  LUDA_TOKEN_URL (8811), CLIENT_ID/SECRET. Бандл несёт `units` (12.12: единица каждой метрики
  факта; time_to_close в часах — развилка §9.1). Отвергнут auto-pull (крон в LUDA): семантика §4-bis —
  однократная доставка по закрытию окна. Оценка идей бэклога (пак доказательств, tpc-монитор,
  лестница обратимости, timeline, what-if, TTL, anti-drift, HITL-дайджест): приоритет
  версия-конверта-в-вердикте → tpc-монитор → лестница → timeline → PDF.
- 2026-12-12 — **шов LUDA→ABOP = JWT (владелец: «она на сервере, ты можешь прокинуть джвт»)**:
  отвергнут статик-токен X-Handoff-Token (код откачен из рабочей копии). Транспорт —
  service-client `luda-seam` в realm `abop` Keycloak server-1: client_credentials + realm-роль
  `manager` (ingest требует ≥ manager; department нет → «*»), `Authorization: Bearer`;
  секрет — `/opt/luda-seam-secret.txt` (600, root), в env luda-v2: `ABOP_TOKEN_URL`
  (`http://keycloak:8080/...`)/`ABOP_SEAM_CLIENT_ID`/`ABOP_SEAM_SECRET`. Код ABOP не менялся —
  деплой не нужен (JWT-шов работает на 33774d6). E2E с локальной консоли: send → 201 accepted
  (контракт с declared-baseline), pull → ingest record 5, comparison baseline↔actual. Серверный
  luda-v2 (8810) пересобран на образе `613f80d1` (полный src+web+verticals, volume жив,
  аудит baf8f68c), base_url=`http://172.22.0.1:8091` (host-gateway, снаружи 8811 закрыт);
  JWT-фетч из контейнера — 200/manager. LUDA-репо: b507a82.
- 2026-12-11 — **деплой 33774d6 на прод (~23:20)**: 16 коммитов 8a2e889→33774d6 (двухуровневый
  ledger правил, ручка `GET /api/contracts/{id}/run-metrics`, chore `.gitignore`); бандл md5
  `64d393f6` побайтово = HEAD, health-ok, контейнер старт 20:20Z, env/секреты не менялись.
  Следующий блок (слово владельца): **Г5+Д9 — замкнуть петлю LUDA↔ABOP** (baseline в dry-run
  + автопуш RunMetrics + кнопка «Отправить в ABOP»); П3/П4 остаются на решении владельца.
- 2026-12-11 — **обратная петля §4-bis, срез ABOP (поздно вечером)**: ручка
  `GET /api/contracts/{audit_id}/run-metrics` (окно `window_from/to`, 409 без baseline,
  egress-инвариант — агрегаты+run_ids) + эмиттер `server/run_metrics_emit.py`; LUDA тянет
  pull-ом в `POST /api/run-metrics/ingest`. Отложено: автопуш по окну — расписание
  не согласовано, следующий инкремент.
- 2026-12-11 — **двухуровневый показ правил (владелец: «показывать два уровня», ~23:05)**:
  в разрезе семьи — секции «ОБЩИЙ СЛОЙ · действует всем» (пакет/общая правка, что подложится
  под отдел) и «ПРАВКИ СЕМЬИ · только этот разрез»; карточка набора в общем контуре — счётчик
  «семейные правки: N · семьи» (`семейные_слои` в list/get). Отклонено:merge слоёв и бейдж
  «семейная устарела» — это фаза 4 CANON (ревизии+дифф), не обещать раньше.
- 2026-12-11 — **ИНЦИДЕНТ: прод упал на повторном деплое фазы 3 (~22:47–22:55)**. Первый
  деплой `58d80e9` прошёл health-ok, но миграция `check_rules` не была идемпотентной:
  fam-блок дропнул `tenant_pkey` и поставил `fam_pkey`, а tenantry-миграция при каждом
  старте добавляла `tenant_pkey` обратно поверх → «multiple primary keys», рестарт-луп
  (exit 3). Любой рестарт контейнера ронял прод — мина с первого деплоя. Хотфикс `37a83e8`
  (слово «комить и деплоц»): миграция сведена в один блок — сама поднимает tenant+family_id,
  сносит оба старых ключа, сходится к `fam_pkey` из любого состояния; сторож
  `test_миграция_идемпотентна_повторным_стартом`. Проверка на проде: **docker restart →
  health 200** (мигрант переживает рестарт), PK один `check_rules_fam_pkey`, бандл
  `89e8bd99` (фикс фильтров). Уроки: (а) миграция, меняющая PK, обязана проверяться
  ВТОРЫМ прогоном init — health-ok первого старта ничего не гарантирует; (б) сторож —
  текстовый (SCHEMA не добавляет `tenant_pkey`), живой PG в CI нет.
- 2026-12-11 — **багрепорт владельца «фильтр не работает в Правила» (~22:30)**: поиск
  правил слушал `onChange` — change у текстового поля файрится только на blur, при печати
  список не фильтровался (приёмка не ловила: `fill()` диспатчит change сам). Фикс —
  `onInput` (лекало поиска «Клиентов»); фильтры сведены в одну строку, селект набора
  330→230px (слово «в одну строку сократив ширину»). Приёмка дополнена честной печатью
  `keyboard.type` + проверкой ряда boundingBox — 18/18.
- 2026-12-11 — **§5.14 фаза 3 ВЫКАЧЕНА (слово «коммит и деплой», ~22:10)**: коммит `58d80e9`
  (10 файлов, +671/−123; бандл `832a375e`), `git archive` → `/opt/abop` →
  `ops/deploy-webapi.sh` → **health-ok**; контейнер пересоздан (StartedAt 19:08Z, проверен
  docker inspect — урок фазы 2), бандл md5 побайтово = `/opt/abop` = контейнеру. Живой
  smoke PG: `check_rules.family_id` есть, PK `check_rules_fam_pkey`, 2 прежние правки в
  общем слое; `GET /api/data/rules` → 401 без токена (ручки за auth), с `?family=audit`
  тоже 401. Урок: DSN в env контейнера называется `POSTGRES_DSN` (не ABOP_PG_DSN).
- 2026-12-11 — **§5.14 фаза 4 (CANON) готова в рабочей копии (~01:00)**: норма = документ БЗ
  с ключом НСИ в заголовке (canon_store, upsert из синка), ручки витрины и нормы с диффом
  ревизий, поле «норма» в правиле, панель канона в карточке (кэш на один ключ), директ
  семейного слоя (бейдж в ledger + строка в карточке). Приёмка 19/19, сьют 3438. Урок:
  **параметр пути — латиницей** — кириллический `{ключ}` Starlette экранирует литералом,
  маршрут мёртв (405), поймал только сторож роутов (юнит-тесты зовут функцию напрямую,
  мимо HTTP). Отклонено: отдельный редактор норм (канон читается из БЗ). **Ждёт слова на
  коммит+деплой**.
- 2026-12-12 — **§5.14 фаза 4 CANON ВЫКАЧЕНА (слово «деплой и коммит», ~09:10)**: коммит
  `8b796d1` (12 файлов, +576/−13), `git archive` → `/opt/abop` → `deploy-webapi.sh` →
  health-ok; restart-тест green (health 200, логи без ошибок), бандл md5
  `e5bdad1b` = /opt/abop = контейнеру. Живой канон заведён в Outline: 7 норм НСИ для
  кейса «Аудитор 1С» + вторая редакция `[2][01][001]` — дифф ревизий на проде. Грабля
  деплоя: архив распакован в `/opt/abop-new` — скрипт билдит из `/opt/abop`, поднялся
  старый код; перезалил поверх, далее всегда ПОВЕРХ. Правила в БД не трогал — владелец
  сам вписывает ключ в поле «норма» карточки (панель канона появится).
- 2026-12-11 — **§5.14 фаза 3 (семейный разрез правил) готова в рабочей копии (~22:00)**:
  каскад «пакет ← общая ← семья» (contextvar-срез в rules_store, воркер ставит agent.family),
  права разреза (чужой отдел — 403 и на чтение; `*` = общий контур), семейная правка
  снимается revert'ом («Вернуть к общему»), delete поверх слоя — 422; автоподъём MCP-шлюза
  новой семье (дедуп по department); UI-фильтры селектами без чипов (слово 10.12).
  Отклонено: сеять семейный набор пустышкой в общий контур; наследовать семью от юзера
  (семья — атрибут агента). Тесты 9, приёмка 16/16, сьют 3427. **Ждёт слова на коммит+деплой**.
- 2026-12-11 — **багрепорт владельца «Outline в веб — нет апи ключа» (~21:20)**: витрина
  падала на живом PG — knowledge_store был написан под asyncpg-API (`fetchrow`, `$1`), а пул
  ABOP — psycopg; тесты фазы 2 гоняются на `_MEM`-фолбэке и живой путь не видели (`e5ad165`).
  Следом smoke на проде поймал вторую: `миграция_ключа` делает PK составным с арендатором —
  ON CONFLICT и выборки обязаны идти с `tenant` (лекало rules_store; `6190bc3`). И третья: у
  админа `department='*'` — дефолт цели «в корпус моей семьи» превращался в `fam:*` (422);
  аккаунтам без своей семьи селект по умолчанию «в общий корпус (admin)». Урок: новый стор
  обязан прогонять живой smoke на проде (`docker exec python` с `init()+записать+сводка`),
  тесты на фолбэке зелёные и при неверном драйвере.
- 2026-12-11 — **§5.14 фаза 2 выкачена (слово «комит и деплой», ~20:30)**: коммиты `11f35de`
  (синк Outline→sLAVA + экран БЗ по мокапу v9 scr-kb) и `8e56d80` (живой формат Outline API:
  документы сразу в `data`-списке, пагинация отдельным ключом — замечено на проде сразу
  после первого выката). Прод health-ok, бандл md5 `cbb7fb1a`; ключ подхвачен, 4 документа
  читаются, ручки knowledge за auth (401 без токена). Экран БЗ: карточки-обещания
  (Jira/Confluence/свой источник/БД-обмен) — без фейковых чисел мокапа, честный тост
  «фаза 3 §5.14»; чип SLAVA и строка синка — живые. Приёмка 18/18, сьют 3412. Грабля:
  второй деплой оборвало по SSH (connection reset, PerSourcePenalties) — контейнер
  оставался старым; вылечил повторный заход (StartedAt 18:16Z), проверять надо
  `docker inspect`, а не только health-ok скрипта.
- 2026-12-11 — **§5.14 план из 4 фаз утверждён (слово «делай по порядку», ~17:00)**: (1) Outline
  на server-1, (2) коннектор+синк-воркер Outline→sLAVA, (3) правила по семьям (family_id
  набора, автосоздание при заведении семьи, срез прав, порядок общий→семья) + UI-фильтры
  селектом без чипов, (4) CANON: ключ НСИ + ревизии + черновик с диффом. Отклонено: .py-файл
  правил на отдел — ломает «правила-данные» (редактор/сухой прогон/версии уже на PG), точка
  отказа в движке, не в файле; изоляция — данными по паттерну department_tools. В фазу 3
  добавлено: автоподъём MCP-шлюза при создании семьи (вопрос владельца, ранее — только вручную).
- 2026-12-11 — **Выкат MCP-привязок (45fa971, слово «коммит + деплой», ~16:45)**. Прод
  health-ok, бандл md5 4906829f; mcp.mounted 16 тулов; обе ручки (PUT tools / GET journal)
  отвечают по своей логике (404 на несуществующий gid). Сьют 3407 passed.
- 2026-12-11 — **MCP Gateway: привязки тулов к шлюзу (слово «да делай», ~15:40)**. Схема
  «путь остаётся в коннекторах, решение переезжает в шлюз»: шлюз = PEP (проверка прав),
  коннектор = исполнитель (уже изолирован ADR-102). ДЕФОЛТ: шлюз наследует все тулы
  отдела — вариативность сценариев отдела не сужается; нарезка `tools:[{server,tool}]` —
  осознанный шаг владельца шлюза (manager своего отдела / admin), точность до тула.
  Отклонено: перевод исполнения в шлюз (второй рантайм, дублирование гейтов); нарезка
  по агентам внутри отдела (право на тул у отдела, не у агента — конверт отдела один).
  + журнал вызовов в карточке шлюза (кольцевой буфер 200, рестарт чистит; полный лог —
  observability).
- 2026-12-11 — **багрепорт владельца: модалка «Добавить провайдера» + GLM (~15:20)**.
  Диагноз GLM: был заведён с base_url `https://api.z.ai/api/anthropic` (Anthropic-
  совместимый), а каскад ABOP говорит OpenAI-стилем. На `/models` z.ai отдаёт
  **HTTP 200 с ошибкой в теле** (`{"code":500,"msg":"404"}`) — ручка `/test` верила
  статусу → «доступен, 0 моделей». Ключ живой: `paas/v4/models` отдаёт
  glm-4.5/4.5-air/4.6, но чат **429 «Insufficient balance»** — счёт GLM пуст,
  пополнение за владельцем. Сделано: (а) `/test` не верит коду 200 — доступность =
  список моделей, тело-ошибка → `доступен: false` с причиной (тест-сторож);
  (б) модалка: крестик закрытия в шапке, закрывается после успешного подключения
  (saveProvider → modal null); (в) на проде GLM перезаписан на
  `https://api.z.ai/api/paas/v4` + модели glm-4.5/glm-4.5-air/glm-4.6 (цены null —
  тарифы за владельцем, иначе ₽-атрибуция врёт); ключ не тронут (пустой api_key не
  меняет). Сьют 3401. См. коммит ниже.
- 2026-12-11 — **§5.15-ио + §5.10 + сшивка ВЫКАЧЕНЫ (слово «коммит и деплой», 14:40)**:
  коммит `853b89a` (12 файлов, +1043), tar → `/opt/abop` → `deploy-webapi.sh` →
  **health-ok** (families 11, skills 70, том abop_ape жив). Бандл md5 `5bbf703b…`
  побайтово = локальному; `POST /api/skills/import` → 401 (ручка жива, вход обязателен).
- 2026-12-11 — **сшивка чеклиста инсталляции с «Доступом» (хвост §5.11, ~15:00)**:
  в рабочей копии. «Состояние инсталляции» (Настройки → Обзор) получил пятую строку
  «Вход и доступ · 2FA» из живого `GET /api/me/access` ( enforced realm / вкл у себя /
  выключена — warn + переход в «Доступ»); строка появляется только когда ручка
  ответила — нет ответа, нет строки (без фейка). `route('settings')` подтягивает
  accessInfo при входе. Приёмка Настроек 25/25 (была 24, +check_access_row).
- 2026-12-11 — **§5.10 «персональные надбавки прав со сроком» (хвост v9, ~14:30)**:
  сделано в рабочей копии, НА ПРОД НЕ ВЫКАЧЕНО. Надбавка = уровень выше роли из Keycloak
  («b.buhgalter: manager — лично до 31.12»), применяется врезкой в `deps.user` (гейты
  `require_level` видят сразу), ABAC-области НЕ расширяет (полномочия ≠ доступ к данным),
  всегда со сроком ≤366 дней, админ надбавкой не выдаётся (IdP). Хранение — ключ
  `accessGrants` в app_config; чтение через кэш 30с (SELECT не на каждый запрос).
  Ручки: GET grants (support+), POST grants / revoke (admin), аудит `grant.grant`/
  `grant.revoke`. Фронт: блок на вкладке «Права» + модалки выдачи/списка. Срез
  матрицы RIGHT из мокапа сознательный: 7 отдельных прав = переписывание всех гейтов,
  уровень покрывает сценарий «доверить на срок». Тесты 10 + приёмка 18/18, сьют 3400.
- 2026-12-11 — **§5.15-ио «обмен навыками SKILL.md» (слово «давай доделаем выгрузку \
  загрузку в md… без ручной возни», ~14:00)**: сделано в рабочей копии, НА ПРОД НЕ
  ВЫКАЧЕНО. Бэк: `GET /api/skills/{sid}/export` (frontmatter+тело, attachment, ABAC
  чтения) + `POST /api/skills/import` {url|md, polish, sid} — manager+, url только
  http(s) и не из приватных сетей (SSRF-гейт 422), ≤2 МБ; `polish` — LLM профиля
  standard собирает карточку (когда/метод/DoD/анти русским), fail-closed: LLM молчит
  или не-JSON → 502, «заведём как есть» не бывает; id из frontmatter name,
  каталог-конфликт 409; аудит `skill.import`. Фронт: кнопка «⇩ импорт .md» в шапке
  Навыков (url/вставка + чекбокс LLM), кнопка «.md» на карточке (скачивание).
  Тесты 11 + приёмка Playwright 12/12, сьют 3390. Грабли: (а) FastAPI-порядок —
  `/api/skills/import` объявлен ВЫШЕ `/api/skills/{sid}`; (б) dc-грабля двойной
  распаковки event: обёртка renderVals уже передаёт `e.target.value` строкой — метод
  должен принимать значение (`setImpMd(v)`), а не снова читать `e.target.value`
  (ошибка «Cannot read properties of undefined (reading 'value')» = двойная
  распаковка, не onInput/onChange).
- 2026-12-11 — **LLM-данные на проде заведены (по слову «ключ у тебя есть в памяти
  проекта», ~13:30)**: вопрос «почему дизайн отличается» = экран пуст при живой
  вёрстке — прод: пулы [], вирт-ключи [], имя провайдера = UUID. DeepSeek-ключ уже
  был в реестре (владелец, 01.12, vault, sk-3***5688) — отдельный «тестовый» не
  понадобился. Заведено живыми роут-функциями с u владелька (sub mkhlsokolenko@…,
  валидация/гейты/аудит как через UI; прямой импорт routes/admin в docker-exec
  падает — `cli.ape` требует /app/cli в sys.path, потому провайдер через
  providers_store.сохранить + audit_store.record руками): пул **standard**
  (deepseek-v4-pro → local/qwen3-30b-a3b, лимит 5000 ₽/день, scope
  [management,audit], default) + вирт-ключ **тест-дипсик** (лимит 500 ₽/день) +
  провайдер переименован в «DeepSeek». Живые проверки: `POST /v1/chat/completions`
  с `model=standard` → «Работает.» 200, траты легли в витрину (пул 0.0109 ₽,
  ключ 0.023 ₽ — атрибуция живая); первый запрос словил разовый connect-флак 502
  (DeepSeek доступен, проверено /models 200). Бокс Vast (local/qwen3-30b-a3b,
  82.79.85.125:42242) МЁРТВ — кредит кончился; в пуле оставлен вторым на
  случай подъёма. Строка ключа показана владельцу один раз в чате.
- 2026-12-11 — **«полный пункт 2» ВЫКАЧЕН (слово «коммит и деплой», 13:10)**: коммит
  `63c6f13` (18 файлов, +2565/−1555), `git archive` → `/opt/abop` →
  `ops/deploy-webapi.sh` → **health-ok** (families 11, skills 70, том abop_ape сохранён).
  Прод: бандл md5 `b9c1ad9f…` побайтово = принятой копии (/opt/abop = контейнер),
  etag `7c6d6bba…`; живые проверки: `GET /api/llm/v1/models` → 200,
  `GET /api/me/access` → **401** (ручка жива, вход обязателен — как задумано);
  `KC_ADMIN_PASS` на проде задан — вкладка «Доступ» сразу с живым Keycloak (`kc: true`).
  Деплой НЕ переводит маршрут прогонов (дефолт profiles) и НЕ ретроактивен к выданным
  ключам («выдано — выдано»). Пуш в origin — за владельцем. Суть блока ниже, тем же днём:

- 2026-12-11 — **«полный пункт 2» (хвосты v9-стека): §5.11 «Доступ» + срез-2 пулов +
  прогоны через пулы + selMember-фикс**
  Решения: (а) сессии/пароль/2FA/срок живут в Keycloak, ABOP — мосты; смена СВОЕГО пароля —
  Account REST токеном человека (проверка старого — функция realm; админ-сброс отвергнут:
  это не «сменить себе»); без KC_ADMIN_PASS вкладка честно говорит `kc: false`, а не пустой
  список; (б) срез-2 — гейт на ВЫДАЧЕ/ПЕРЕВОДЕ ключа в пул (scope пуст = общий, admin байпас,
  403/404 словами), «выдано — выдано»: правка scope не отзывает существующие ключи;
  (в) прогоны через пулы — ЗА РУЧКОЙ `PUT /api/llm/runs-route` (дефолт profiles: выкат
  маршрута не меняет), каскад один раз на прогон, пул снят → к профилям; единое место
  порядка — `model_pools.каскад_пула`; арбитр остаётся на профиле. Отвергнуто: авто-перевод
  прогонов на дефолтный пул (молчаливое следствие). (г) selMember: `(…||{}).members||[])[0]||{}`
  — семья без members не валит renderVals. Приёмки: v9_access 29/29, сьют 3379 (2 фейла
  были несвежим routes.json — инвентарь дополнен 7 ручками; tenancy-фейк — накопление
  >200 аудит-событий в общем журнале, добавлена чистка в фикстуру).

- 2026-12-11 — **ВЫКАЧЕН весь стек блока владельца 11.12: MCP (§5.12+§5.13) +
  LLM Proxy (§5.6+§5.8) + чистка Настроек (слово «выкатывай … согласен с планом»)**
  Коммит `daab1c1` (17 файлов, +3888/−236), `git archive` → `/opt/abop` →
  `ops/deploy-webapi.sh` → **health-ok** (families 11, skills 70, том abop_ape
  сохранён). Прод: бандл md5 `5083d5f2…` побайтово = принятой копии (1 847 569
  байт), etag `3cd2b6ec…`; env `ABOP_UI_SCREENS` уже содержал `mcp,llm` —
  экраны MCP Gateway и LLM Proxy ожили этим же деплоем; живые проверки:
  `GET /api/llm/v1/models` → 200, `GET /api/mcp/servers` → 401 (вход
  обязателен — так и должно быть). Приёмки перед выкатом: Настройки 24/24,
  LLM 39/39, MCP 23/23, сьют pytest 3362. Пуш в origin сделан по слову
  владельца (11.12, `6cd8a9b..099da6b` — вместе с коммитами §5.7, ждавшими
  пуша); release-тег — за владельцем.

- 2026-12-11 — **Настройки: старьё выпилено (владелец «выкатывай … согласен с планом»)**
  Вкладка «Арендаторы» удалена целиком: два выдуманных «арендатора А/Б» были
  хардкодом, tenantMode писался в конфиг, который бэк не читал — мультиарендности
  в ABOP нет. «Подключения» стали чистой витриной живого реестра систем (ADR-079):
  выпилены фейк-кнопки — «Проверить» рисовал тост «ответ 42 мс, сертификат
  валиден · запись в аудит» без единого запроса, «Отключить/Подключить» менял
  только фронт-состояние (агенты продолжали ходить, после F5 снова «online»).
  «Авторизация»: блок «пороги эскалации» (escThresholds) удалён — значения
  сохранялись, но движок их не читал; роли/права живые не тронуты. Глобальная
  кнопка «Сохранить» (фейк-тост «Настройки сохранены») удалена — вкладки пишут
  точечно («Применить»/select). Мёртвые карточки-«обзоры» SETTINGS выпилены —
  константа стала списком имён вкладок; sanitize() сбрасывает сохранённый
  settingsTab, если вкладка исчезла из реестра (localStorage-хвост «Арендаторы»).
  Живые вкладки не тронуты: Модели/Прогон/Подбор/Шина/Биллинг/Вертикали/Память
  (/api/memory — Postgres). Приёмки после чистки: Настройки 24/24
  (`_deck_tmp/v9_settings_transfer.py`), LLM 39/39, сьют 3362.

- 2026-12-11 — **Archestra снесена с server-2 по слову владельца («больше не нужна»);
  Outline не найдена — вопрос «поднять» открыт**
  Удалены: контейнеры `archestra` (platform 1.5.0-rc.49) и `archestra-mcp-control-plane`
  (kind-нода), сеть `archestra-kind`, тома `archestra-postgres-data`/`archestra-app-data`
  + анонимный kind-том, образ `archestra/platform:latest` (kindest/node уже не было).
  Хвостов нет: authorized_keys slava без cgaudit-строки (ключ внешнего аудита отозван
  cron'ом ранее), cron пуст, контейнеров/томов с именем archestra — ноль. Диск `/`
  server-2: **96% → 64% занято (свободно 4 → 35 ГБ, ~30 ГБ освобождено)**. План владельца: Outline как
  персональная база знаний агентов (тест в десктоп-задачах, подключение в ЛК
  пользователя) — на обоих серверах контейнера Outline НЕТ (`docker ps -a` чисто);
  развёртывание — по отдельному слову.

- 2026-12-11 — **экран LLM Proxy приведён к мокапу v9 (§5.6+§5.8) — ГОТОВ, ждёт слова на деплой**
  (снимает блок из записи #10 роадмапа; правки в рабочей копии, коммита не было).
  Экран перестроен под scr-llm: 4 вкладки «Пулы моделей» / «Провайдеры» /
  «Виртуальные ключи» / «Маршрутизация». Пулы (§5.6): CRUD-модалка с каскадом
  (вверх/убрать/добавить кандидатов), живым итогом «первый запрос → …»,
  выдачей отделам, дневным лимитом и дефолт-пилюлей (дефолт ровно один,
  переносится, снять нельзя); local-контур — только local/-модели. Эндпоинт
  (§5.8): POST /api/llm/v1/chat/completions + GET /api/llm/v1/models — OpenAI-
  формат с настоящим usage; авторизация Bearer vk-… (свой вход по хэшу,
  НЕ Depends(user)); model = имя пула | auto (роутинг лёгкое/сложное,
  граница ~6 000 симв промпта) | точная модель; списание ₽ идёт вирт-ключу
  и пулу. Роутинг: тумблер + строки «лёгкое/сложное → пул» → PUT
  /api/llm/routing. Связка с §5.7: вирт-ключу назначается пул («маршрут
  внешних вызовов»), чужой пул с ключа — 403. Бэк `server/routes/llm_pools.py`
  (7 ручек: 4× pools + routing + 2× v1), сторожа tests/test_llm_pools.py,
  docs/ABOP_API.md §5з, routes.json 380. Приёмка 39/39
  (`_deck_tmp/v9_llm_pools.py`, мутации перехвачены, скриншоты трёх вкладок
  сверены с мокапом). Честные границы v1: стрим → 422; прогоны остаются на
  профилях (Настройки · Модели) — пул задаёт только маршрут внешних вызовов
  и вирт-ключей; выдача пулом отделам — витрина/срез-2; исчерпание пула →
  downgrade на local, не отказ. Найденная хрупкость (НЕ тронута, вне
  мандата): selMember в template берёт `.members[0]` у семьи — семья без
  members валит renderVals всего UI; живая ручка /api/families отдаёт
  members всегда.

- 2026-12-11 — **экран MCP приведён к мокапу v9 — ГОТОВ, ждёт слова на деплой**
  (снимает блок из записи ниже). Вкладки «Реестр серверов» / «Шлюзы» на самом
  экране (редирект «Админ ▸» и чипы «Мои/Общие» выпилены): реестр = живые
  карточки всех статусов с заявкой «＋ Подключить сервер» (переиспользован
  mcpDraft/mcpSave); шлюзы = карточка отдела, «Что получает агент ▸», 4 строки
  аутентификации, настройки витрины (тир/каталог → PUT), «другие шлюзы» с
  живым `origin + /mcp/{id}`, «＋ Создать шлюз» → POST → карточка без
  перезагрузки; клиенты/токен — модалка с одноразовым секретом. Доки:
  ABOP_API.md §5ж (7 ручек). Приёмка 23/23 `_deck_tmp/v9_mcpgw_gateways.py`,
  полный сьют 3347 passed, бандл lint-ok. LLM Proxy (§5.6+§5.8) — следующим,
  по отдельному подтверждению.
- 2026-12-11 — **Замечание владельца = блок: прод-экраны MCP и LLM Proxy
  отличаются от мокапа** («кнопки ведут не туда», нет «＋ Создать шлюз» и
  «＋ Пул»/«настроить выдачу», экраны другие). Причина: студийный слой v9-мокапа
  (вкладки Шлюзы/Пулы/Маршрутизация, `mockup_web_v9.html:3619-3697`) при переносе
  #9/#10 был посчитан «статикой без бэка» и отложен как §5.6/§5.12/§5.13.
  Решение: собрать недостающий бэк и привести ОБА экрана к мокапу — сначала
  MCP (§5.12+§5.13, слово дано 11.12), затем LLM Proxy (§5.6+§5.8). Реестр
  серверов — вкладкой на MCP-экране, а не редиректом «Админ ▸».
- 2026-12-11 — **Шлюз v1 = тонкий прокси**: endpoint `/mcp/{id}` поверх
  утверждённых серверов реестра отдела, вызов через `mcp_client.вызвать_по_имени`
  (те же гейты, что у внутренних агентов: approved + видимость отдела + Bearer).
  Тул-поверхность v1 — генерическая пара `mcp_servers`/`mcp_tool` (регистра
  нет, rebuild не нужен), тир S = вызовы запрещены, M/L = живые. «Режим
  инструментов» и «сон» мокапа НЕ переносим (проксирование по составу —
  срез-2, сна в одном процессе нет) — честные отклонения. OAuth-клиенты =
  Keycloak-клиенты realm abop через kc_admin (headless), «токен платформы» =
  client_credentials, показ один раз.
- 2026-12-11 — **§5.7 ВЫКАЧЕН на прод** (коммит `24c7413`, слово «коммить и
  раскатывай»; полный сьют 3335 passed): tar 666 файлов → scp →
  `bash ops/deploy-webapi.sh` — health-ok (families 11, skills 70), `/api/tools`
  и `/api/llm/keys` за auth (401), бандл в контейнере md5
  `9aff22674ae7abefe8a94ab007626a5b` = локальному. Тем же выкатом — фикс
  модалки входа (попап профиля под клипом рейла, см. запись §5.7 ниже).
- 2026-12-11 — **§5.7 «виртуальные ключи LLM»** (мокап scr-llm). Ключ = атрибуция
  трат и дневной бюджет ₽/день прогонов: наружу — только вирт-ключ (`vk-…`), сервер
  хранит хэш (канон `channel_tokens`), строка показывается один раз. Траты пишутся
  в общий журнал `llm_spend_log` (scope 'key', окно суток 86400) — тот же счётчик,
  что у лимитов скоупов; лимит хранится в записи ключа, не в llm_limits. Гейты на
  ручке запуска ДО очереди: 404 «не найден/отозван/недоступен», 402 «исчерпан»
  (решение тратить дальше — за владельцем лимита), 422 при политике-запрете без
  ключа. Политика `llmAllowNoKey` в admin_config, дефолт «разрешено» — выкат не
  ломает существующие запуски. ABAC-видимость: свои — всем, отдел — manager+,
  всё — админу; запускать по ключу может владелец или коллега отдела (без
  admin-обхода). Списание — после `run_store.save` живого прогона в обоих движках
  (run_exec/engine_acp), кэш-хит НЕ списывает (копия со старой ценой = двойной
  учёт). Выдача — manager+ СЕБЕ («на другого» — после внешнего эндпоинта §5.8);
  чат/туры остаются на пользователе. Ручки: GET/POST `/api/llm/keys`,
  `/{id}/revoke`, `/policy`. Тесты `tests/test_llm_keys.py` (10, гейты через
  полный web_api). Хвост по слову владельца: (а) импорт/экспорт навыков —
  перекладка внешних skills.md в нашу форму и выгрузка наших навыков с
  метаданными (сейчас завести можем, передать наружу — нет) — в PRODUCT_BACKLOG
  P2-12; (б) модалка входа обрезалась левым сайдбаром — ИСПРАВЛЕНА тем же
  коммитом: `overflow-y:auto` рейла (фикс влезания 10.12) неявно включал
  `overflow-x:auto` и клипал попап профиля на 176px (рейл 92px, попап 260px);
  `position:fixed` внутри рейла не годится (backdrop-filter рейла = containing
  block). Решение: прокрутка рейла перенесена на `#abopRail nav`
  (flex:1+min-height:0+overflow-y:auto) + `#abopRail{z-index:10}` — попап
  вылезает из свёрнутого рейла и рисуется над карточками main. Замер
  (`_deck_tmp/v9_profile_menu_diag.py`): все 6 интерактивных элементов попапа
  видны, elementFromPoint подтверждает. Сторож — `test_рейл_не_клипает_попап_
  профиля` в tests/test_v9_viewport_fit.py.
- 2026-12-10 — **дизайн-фикс «основная страница: нет прокрутки, съехали границы
  форм»** (замечание владельца после выката v9). Диагностика на стенде
  (воспроизведено на окне 1093×614 = ноут с Windows-масштабом 125%): (а) рейл
  v9-групп стал 1214px контента против 610-770px видимая высота — sticky
  `100vh` без прокрутки срезал низ (УПРАВЛЕНИЕ, «Помощь», профиль) →
  «прокрутки нет»; (б) модальные карточки не ограничены высотой — «Запуск
  прогона» на 614px выходил за края на 44px сверху/снизу → «съехали границы
  форм»; (в) тосты по центру накрывали заголовок экрана. Правки
  `template.html` (CSS): `#abopRail{overflow-y:auto;scrollbar-width:none;
  overscroll-behavior:contain}` + webkit-полоса скрыта;
  `[role="dialog"]>div{max-height:calc(100vh - 96px);overflow-y:auto}`;
  тосты — правый верх, `max-width:min(420px,86vw)`. Приёмка 1093×614 /
  1366×768 / 1600×900: рейл докручивается колесом (страница не дёргается),
  профиль достижим, карточка в окне (поля 48px), кнопки модалки достижимы
  скроллом, тост не пересекает заголовок. Сторожа `tests/
  test_v9_viewport_fit.py` (3). build 1611161, lint/check ok, pytest **3324**.
  Локально, НЕ задеплоено/НЕ закоммичено — по слову.
- 2026-12-10 — **v9-финал ВЫКАЧЕН на прод** (17:07, слово «пуши на прод»: пуш
  `003bb0d..37a3003` = `ab7b140` feat + `37a3003` docs; затем деплой). Состав:
  выпил гейта `ABOP_UI_SCREENS` (env НЕ меняли — переменная мертва, `.env:75`
  остался `…,llm,tools,kb` безвредно), v9-рейл (группы/глифы/navFold),
  развод чипа профиля, §5.9 «＋ Завести инструмент» (`POST /api/tools`).
  Конвейер: build 1610212, lint/check ok, pytest **3321**, tar 664 файла
  20.7МБ → `/opt/abop`, `deploy-webapi.sh` health-ok. Проверки прода:
  health без `ui_screens` (гейт мёртв), бандл md5 `a73b590a` = принятой
  копии, `/api/tools` 401 без токена, `tool_create` в контейнере.
- 2026-12-10 — **§5.9 «＋ Завести инструмент» сделан** (первый из «хвостов, которых
  нет»; мокап scr-tools: кнопка в шапке + dashed-карточка + модалка). Бэк: `POST
  /api/tools` в `routes/tools.py` — запись сущности «тул» в Data Plane (`dr.append`
  без reset; сид каталога идёт по recipe «каталог-тулов» и рукописные не трогает);
  manager — свой отдел, общий/чужой — admin (конверт изнутри не расширяется);
  409 дубль, 422 нет образа/id (образ обязателен — урок репорта «Пустить ничего
  не делает»), домены → осознанный egress. Фронт: модалка id/название/образ/
  отдел(дефолт свой)/описание/контракт → тост + `loadTools()`. Тесты +5
  (`test_tools_route.py`), routes.json+ABOP_API.md обновлены; сторож рейла
  переписан под v9 («Клиенты» — экран, дверь Верстака — «Мой отдел»).
  pytest **3321**, приёмка 9/9 (`_deck_tmp/v9_tools_create.py`: карточка в
  каталоге после живого POST, дубль-тост, analyst без кнопки). Бандл 1610212.
  Локально, НЕ задеплоено/НЕ закоммичено (ждёт слова).
- 2026-12-10 — **гейт `ABOP_UI_SCREENS` ВЫПИЛЕН** (16:10, слово «убирай флаги»;
  перенос v9 завершён — все 12 экранов на проде). Правки: `server/web_api.py`
  health без `ui_screens`; `template.html` — условия гейтов заменены на
  безусловные экраны (llmScreenOn/dataScreenOn/mcpGwOn/toolsGwOn/kbGwOn → true,
  isAdmV9/settingsV9/isRulesV9/… → без гейта, Old-ветки мертвы), «Клиенты» в
  рейле — экран приложения (не `/verstak/clients.html`), «Расходы» — постоянный
  пункт, health-фетч в loadBackend удалён. Бандл 1599664, приёмка 15/15 без
  env (`_deck_tmp/v9_noflags.py`): кнопки-двери Обзора, рейл, все хэш-экраны.
  **НЕ задеплоено** — ждёт слова «деплой» вместе с сайдбаром и чипом.
- 2026-12-10 — **экран #12 «База знаний» ВЫКАЧЕН на прод** (16:02, слово
  «деплой и продолжаем»). Конвейер: build 1602529, lint/check ok, pytest 3317,
  tar 664 → `/opt/abop`, `.env:75` `…,llm,tools,kb` (sed), `deploy-webapi.sh`
  health-ok; бандл побайтово = принятой копии (md5 `d72f56e9`), маркеры
  isKbScreen/runKbSeed/loadKb/kbTotalsLine в бандле, `/api/family/collections`
  за auth (401). Сидов не потребовалось: sLAVA жив (24 коллекции, 19
  непустых, 10 `slava_fam_*` — на проде 10 семей). Коммита НЕ было (слово
  без «коммит») — правки #12 в рабочей копии, ждут слова «коммит»/«пуши».
- 2026-12-10 — **экран #12 «База знаний» перенесён** (за гейтом `kb`, слово
  «делай»): v9-обёртка на живом sLAVA — каталог корпусов
  `GET /api/family/collections` (бейджи «ваша семья»/«семья»/«общий», фильтр
  `ape_stu_*`/`slava_user_*`/пустых), личное `GET /api/me/kb`, сид семьи
  `POST /api/family/seed` (admin). Мокап v6 есть, но его данные — статика
  → НЕ перенесено §5.14 (коннекторы/синк/БД-обмен). Приёмка 17/17
  (`_deck_tmp/v9_kb_transfer.py`), регресс #9/#10/#11 чист, бандл 1602529.
  **Ждёт слова «коммит и деплой»**; при деплое: env `…,llm,tools,kb`,
  сидов не нужно (sLAVA-коллекции на проде живые). **Грабля dc №8**:
  вычисляемое-по-вычисляемому отстаёт на рендер — чип считает из сырого
  `kbCols`, не из вычисляемого `kbRows`.
- 2026-12-10 — владелец **подтвердил экран #12 «База знаний»** (слово
  «делай»; §5.14 — Этап 5; гейт — новый ключ `kb`).
- 2026-12-10 — **экран #11 «Инструменты» ВЫКАЧЕН на прод** (15:41, слово
  «коммит и деплой»; коммит `7d21f77`). Конвейер: build check ok, pytest 3317,
  tar 664 → `/opt/abop`, `.env:75` `…,llm,tools` (sed), `deploy-webapi.sh`
  health-ok; etag `ef78228c`, бандл 1586839 = локальному, маркеры
  isToolsScreen/runToolTest/goToolsScreen в бандле, `/api/tools` за auth
  (401). **Реестр засеян**: `docker exec abop-webapi python
  scripts/seed_tools.py` — 7 тулов в Data Plane (до сида был пуст);
  образы `abop-toolbox-*` строит `ops/deploy-toolbox.sh` на server-1 —
  «тест ▸» на HTTP-раннере может отдать отказ среды, это честные данные
  экрана.
- 2026-12-10 — **экран #11 «Инструменты» перенесён** (за гейтом `tools`, слово
  «подтверждаю»): реестр тулов отдела — живая `GET /api/tools` (ADR-101),
  кнопка «тест ▸» — живой `POST /api/tools/{id}/run` (строка в карточке:
  ✓ песочница жива / ✕ ошибка — отказ среды это данные). Мокапа в v6 нет →
  v9-обёртка: шапка + 3 факта-карточки ADR-101/102 + каталог + пусто-стейт.
  НЕ перенесено §5.9 («＋ Завести инструмент», «загрузить лицензию» — ручек
  нет). Приёмка 13/13 (`_deck_tmp/v9_tools_transfer.py`), регресс #9 — 16/16,
  #10 — 19/19, бандл 1586839 симв. **Ждёт слова «деплой»**; при деплое: env
  `…,llm,tools` и **засидить каталог на проде** `docker exec abop-webapi
  python scripts/seed_tools.py` — реестр тулов на проде сейчас ПУСТ.
- 2026-12-10 — владелец **подтвердил экран #11 «Инструменты»** (класс C, §5.9 —
  реестр инструментов, потребует мини-бэка; гейт — новый ключ `tools`).
- 2026-12-10 — **экран #10 «LLM Proxy» ВЫКАЧЕН на прод** (15:12, слово
  «коммит и деплой»; коммит `2064418`). tar git-трекаемых (664 файла) → `/opt/abop`
  → `.env:75` `ABOP_UI_SCREENS=data,clients,spend,settings,admin,mcp,llm` (sed) →
  `deploy-webapi.sh` → health-ok; `ui_screens` с `llm`, etag `c9cac298…`, бандл
  побайтово = принятая копия (md5 `b71c7d8c…`), pytest 3317. Архитектура:
  экран-обёртка над живыми данными вкладки Модели (modelRows/providerRows, тот же
  saveConfig `POST /api/admin/config`) + A6-каскад из `/api/llm/status`
  (три живых состояния вместо статичной стрелки + чипы ₽/1К токенов и GPU);
  хэш `#llm`, вход — кнопка «LLM Proxy ▸» с Обзора и из вкладки «Модели».
  Отвергнуто: вирт-ключи §5.7 и «Разрешать без» (ручек нет), CRUD-черновик
  подключения и override self-host — остаются во вкладке «Модели» (BRIEF:
  «параметр, не раздел»). Приёмка 19/19, регресс #8/#9 чист.
- 2026-12-10 — **экран #9 «MCP Gateway» ВЫКАЧЕН на прод** (14:41, слово «деплой»;
  вместе с ним вошли два прод-фикса). tar git-трекаемых (664 файла, 20.7 МБ) →
  `/opt/abop` → `.env:75` `ABOP_UI_SCREENS=data,clients,spend,settings,admin,mcp`
  (sed) → `deploy-webapi.sh` → health-ok; `ui_screens: ['data','clients','spend',
  'settings','admin','mcp']`, etag `8ff3a525…`, бандл побайтово = принятая копия
  (md5 `4b7bb9ab…`), pytest 3317. Экран: шлюз-карточка отдела с живым endpoint
  (`location.origin + '/mcp'`), серверы из `/api/mcp/servers` с чипами
  «Мои/Общие со мной» (отдел из `/api/me`), «использован:» — последний
  `checked_at`, копирование URL, вход кнопкой «MCP Gateway ▸» из админ-вкладки
  MCP; приёмка 16/16 (`_deck_tmp/v9_mcpgw_transfer.py`), регресс #8 — 25/25.
  НЕ перенесено (ручек нет): «Создать шлюз» §5.12, OAuth-клиенты/токен §5.13,
  «настройки шлюзов», «другие шлюзы» — реестр остаётся в админке.
- 2026-12-10 — **два прод-фикса ВЫКАЧЕНЫ деплоем #9** (14:41): (1) **КРИТИЧНО —
  экран «Расходы» был сломан на проде с 13:40**: перенос модалок #8 утащил
  закрыватель `</sc-if>` гейта настроек → `isSpendScreen` оказался вложен в
  незакрытый `isSettingsScreen` (dc-грабля №10) → экран пустой. Фикс:
  `</sc-if>` возвращён перед блоком «══ РАСХОДЫ» (template.html ~2672), все
  Screen-гейты снова depth 1 (`_deck_tmp/_stack_check.py`), приёмка #6 14/14.
  (2) **Bearer-фикс скачивания отчёта**: `window.open('/api/runs/…/report')`
  шёл без заголовков → 401 `{"detail":"нужен Bearer-JWT"}` (репорт владельца);
  замена на авторизованный `fetch → blob → createObjectURL → window.open`
  (revoke 60 с), приёмка 8/8 (`_deck_tmp/dbg_client_report.py`).

- 2026-12-10 — **FOUC-фикс стартовой страницы ВЫКАЧЕН на прод** (13:57): бандлер
  ставит шаблон в документ (`documentElement.replaceWith`) до бута dc-runtime —
  `x-dc` со «открытыми» sc-if-гейтами один кадр (~100–300 мс) рендерился голым
  HTML (полноэкранные модалки прав, логин-блок, десятки полей; владелец видел
  «форму ввода» при загрузке). Фикс: инлайн-CSS в head шаблона
  `x-dc{display:none}` + фон `#0f172a` (dc-грабля №9); умирает вместе с тегом
  при `x-dc→#dc-root`, рендеру не мешает. Живьём: стоп-кадры прода — до бута
  0 видимых полей; md5 бандла `75982fff…`, etag `5c788986…`, приёмки #8 25/25
  и #7 24/24 на новом бандле.

- 2026-12-10 — **экран #8 «Админ» ВЫКАЧЕН на прод** (13:40, слово «деплой»): tar
  git-трекаемых (34 МБ) → `/opt/abop` → `.env:75`
  `ABOP_UI_SCREENS=data,clients,spend,settings,admin` (sed) →
  `deploy-webapi.sh` → health-ok, том `abop_ape` сохранён. Живьём
  (5.129.192.63:8091): `ui_screens` содержит `admin`, etag
  `d9c4c56a…`, бандл побайтово = принятая копия (md5 `2f55bae3…`,
  1666667 байт), маркеры `auditSecRows`/`isAdmV9`/`adminTab`/
  `adminLimitRows`/`quotaPolicy`/`massDlgOn`/`hasToasts` живы, pytest
  3317 passed перед раскаткой. Откат — убрать `admin` из env без
  пересборки. v9-дельты
  на живом экране security — Аудит ИБ из `/api/admin/audit` (чипы, уровни,
  фильтр), Права (карточки ролей + enforcement из `/api/admin/rbac`), рублёвые
  лимиты LLM (soft≠hard, часы→сек, `POST /reset`), политика «на пределе»
  (`quotaPolicy` → `/api/admin/config`), B1 «права ▾»/B2 массовый отзыв.
  Приёмка 25/25, регресс #7 — 24/24, сторож ручек — 4 passed, бандл
  lint-ok. Отклонения от мокапа (ручек нет): «Доступы» §5.11,
  надбавки §5.10, отзыв сессий/2FA. dc-грабля: глобальные fixed-узлы
  (B1/B2/invite-модалки, тост-зона) вынесены из гейта экрана на уровень
  сестёр `sc-if` — иначе не рендерятся на security.

- 2026-12-10 — **экран #7 «Настройки» ВЫКАЧЕН на прод** (12:45, слово «деплой»):
  tar git-трекаемых (28 МБ) → `/opt/abop` → `.env:75`
  `ABOP_UI_SCREENS=data,clients,spend,settings` (sed) → `deploy-webapi.sh` →
  health-ok, том `abop_ape` сохранён. Живьём (5.129.192.63:8091):
  `ui_screens: ['data','clients','spend','settings']`, etag
  `1cf026003224bef93ff8fc615d9b684a`; бандл побайтово равен принятой
  рабочей копии (cmp=0; build.py печатает длину в символах, UTF-8 кириллица
  2 байт/симв), маркеры `settingsV9`/`gridDisp`/`navDisp`/`liveDisp`/
  `massRevokeDisp`/`hideTabs`/«Обнулить траты окна» живы. Вместе с экраном
  уехали фиксы #6: dc-грабля №7 (тернарники в `{{ }}`) — `r.sumColor`,
  `resetLimitTitle/Op`, модалка лимита 480→560px. Откат — убрать `settings`
  из env без пересборки.
- 2026-12-10 — **экран #7 «Настройки» перенесён** (за гейтом `settings`, на проде
  НЕ включён — ждёт слова «деплой», env станет `data,clients,spend,settings`):
  v9-сайдбар (КОНТУР/ЛЮДИ И МОДЕЛИ/СВЯЗИ/ЕЩЁ) + подсекции Обзор (чеклист
  инсталляции из живых ручек: providers/systems/SCIM/Keycloak, «N требует
  действия»), Внешний вид (тема/плотность/язык — живые), Люди
  (B1 accessEditor-копия: Отмена/Esc/✕ не оставляют прав, один PATCH;
  B2 массовый отзыв с числом и именами; приглашение POST), Наблюдаемость;
  живые вкладки AdminScreens — в правой колонке grid, старая шапка скрыта
  (`hideTabs`). PUT /api/admin/rbac НЕ понадобился: PATCH /api/admin/users
  закрывает B1/B2. НЕ перенесено: «Доступ» §5.11 (за флагом), «Лимиты»
  (нет рублёвого скоупа «контур»), вирт-ключ §5.7, чеклист-пункты
  бэкап/песочница/пароль (нет живых ручек), мокапные Loki/Tempo. Приёмка
  24/24 (`_deck_tmp/v9_settings_transfer.py`), скриншоты визуально чистые.
- 2026-12-10 — **находка dc-resolve (грабля №7)**: `resolve()` рантайма dc
  не вычисляет тернарники `?:` и `||` в `{{ }}` (в т.ч. в style) — интерполяция
  тихо вырождается в вырезанное свойство. Канон: тернарники — в renderVals,
  в шаблоне только простые пути. Тотальной чисткой закрыты тихие дефекты #6
  (уже на проде, поедут со следующим деплоем): цвет нулевой суммы ledger
  (`r.sumColor`), title/opacity «Сбросить окно» (`resetLimitTitle/Op`); плюс
  подсветка сайдбара #7 (`w.bar/bg/fg/dot`) и «Отозвать доступ (N)»
  (`massRevokeDisp`).
- 2026-12-10 — **фикс замечания владельца**: модалка «Лимит · пользователь»
  (экран #6 «Расходы») узкая — `max-width` 480→560px, поля soft/hard ₽
  влезают (проверено скриншотом `v9_limit_modal.png`). На проде — со
  следующим деплоем.
- 2026-12-10 — **экран #6 «Расходы» ВЫКАЧЕН на прод** (11:30, слово «выкатывай»):
  tar рабочей копии (1228 файлов, 28 МБ) → `/opt/abop` → `.env:75`
  `ABOP_UI_SCREENS=data,clients,spend` (sed) → `deploy-webapi.sh` → health-ok,
  том `abop_ape` сохранён. Живьём (5.129.192.63:8091): `ui_screens:
  ['data','clients','spend']`, бандл 1604283 б с маркерами `loadSpend`/
  «лимит дня»/«Разрез: пользователи»/«Сбросить окно»/`goMySpend`, etag
  `2626e2a0573ac4b584b3d5376f16b326`; `/api/billing?дней&разрез` (энкод) и
  `POST /api/admin/llm-limits/reset` за auth (401 без токена — живы).
  Откат — убрать `spend` из env без пересборки.
- 2026-12-10 — экран #6 «Расходы» перенесён (за гейтом `spend`):
  KPI×4 / провайдеры / чипы разрезов / ledger / users-блок из /api/billing
  (`дней`+`разрез`; §5.5 users-разрез без отдельной ручки — ответ несёт
  `строки`+`пользователи`), A8-диалог лимита + `POST /api/admin/llm-limits/reset`
  (сброс окна = DELETE llm_spend_log за окно, лимит прежний). Мокапная KPI
  «откатов модели» НЕ перенесена — живой ручки нет, 4-я KPI = «вызовов LLM».
  «Мой расход» ЛК ведёт на экран за гейтом, без гейта — прежняя вкладка
  «Настройки → Биллинг». Приёмка 14/14 (`_deck_tmp/v9_spend_transfer.py`).
- 2026-12-10 — **v9-«Правила» + «Навыки» §5.15 ВЫКАЧЕНЫ на прод** (слово владельца
  «деплой»): tar git-трекаемых файлов (1227, 28 МБ) → `/opt/abop` →
  `deploy-webapi.sh` → health-ok, том `abop_ape` сохранён. env не менялся
  (`data,clients` — v9-Правила включились сами по ключу `data`; правки навыков
  без гейта). Живьём снаружи (5.129.192.63:8091): бандл с маркерами
  `isRulesV9`/`ruleLedgerRows`/`последствияНавыка`, etag
  `179157389713762add5b21ab61d18858`; ручки `/api/data/rules`, `/api/skills`,
  `/api/data/predicates` за auth (401 без токена — живы). Приёмки:
  Правила 31/31, Навыки 15/15 (`_deck_tmp/v9_*_transfer.py`). Откат — старый
  бандл/git, env для Правил уже был включён.
- 2026-12-10 — **правило получает редактируемое «название»** (замечание владельца):
  поле в карточке с иконкой ✎, в ledger слева — название (без него — причина),
  кнопка «＋ правило в набор» прямо в topbar карточки; ledger открытого набора
  рисуется из черновика — правки видны до сохранения. **ВЫКАЧЕНО 10.12 09:35**
  (etag `88743a5dddec1eaa1e23c0e3fd96d215`). Заодно закрыт контролируемость
  поиска: `ruleQuery` не выходил в renderVals → инпут «стирал» печать, фильтр
  оставался (template.html маппер). **10.12 09:55 — фиксы по скрину владельца
  «что-то не так»**: строка ledger (подпись стала 3-й grid-колонкой → имя
  сжималось до слова, бейдж уезжал — обёртка имя+подпись одним flex-блоком) и
  пустой стейт карточки (тусклый текст «Выберите правило» не был виден →
  «Кликните правило слева», 14px/w55). etag `86e59383b003b77a5d2b5a2b30f2d463`.
- 2026-12-10 — **экран #5 «Загрузка» ВЫКАЧЕН** (10.12 10:29, слово «деплой»): список
  контрактов v9-строками (код · автономия · семья/сегмент/навыки · «Открыть в графе ▸»),
  приёмка 9/9, etag `f0ab14a2d9d6429cec91002e06112eda`; экран без гейта. ЛК и Флот
  уже совпадали с мокапом. **Паспорт агента — решение владельца: из текущего веб-прода
  без изменений** (мокапную страницу не переносим).
- 2026-12-10 — **владелец: вкладка «Правила» — полная идентичность мокапу v9**
  (слово «подожди только правила» — Коннекторы в этой правке не тронуты,
  `abacLine` остаётся). Принято: двухколоночная раскладка ledger КОД|ПРАВИЛО|
  СОСТОЯНИЕ + карточка правила справа, поиск, чипы групп (=наборы), честные
  состояния «пакет / правка не прогнана / черновик / прогон ✓ · N». Отвергнуто:
  поля мокапа без живых данных (CANON-блок, версии и пользователи отдельного
  правила) — фейков не заводим. Гейт тот же env `data`, правка разворачивается
  вместе с экраном #3 без отдельного флага. Ждёт слова «деплой».
- 2026-12-09 — **Данные (экран #3) ВЫКАЧЕН на прод** (слово владельца «деплой»):
  tar рабочей копии (774 файла, 12.7 МБ) → `/opt/abop` → `.env:75`
  `ABOP_UI_SCREENS=data,clients` (sed) → `deploy-webapi.sh` → health-ok, том
  `abop_ape` сохранён. Живьём: `ui_screens: ['data','clients']`, бандл
  1432485 б с маркерами v9 (чипы отделов, «Назначить отделам», A2/B7/A5-ветки
  в Overlays — проверено распаковкой gzip-ресурса), etag `2d53259c7353f7ff1e8e211fb0ea65a5`.
  Экран закрывает предусловия роадмапа A2 (стейл-предпросмотр), A3 (impact-диалог),
  A5 (тест коннектора по комбинации полей), B7 (пустая выборка), §5.2
  (рецепты×отделы, POST `/api/data/recipes/{name}/depts`). Приёмка
  `_deck_tmp/v9_data_transfer.py` 22/22. Откат — убрать `data` из env без пересборки.
  Следующий экран — #4, только по подтверждению.
- 2026-12-09 — **Клиенты (экран #2) ВЫКАЧЕН на прод** (слово владельца «деплой»):
  tar рабочей копии → `/opt/abop` → `.env` += `ABOP_UI_SCREENS=clients` (строка 75) →
  `deploy-webapi.sh` → health-ok, том `abop_ape` сохранён. Живьём: `/api/health`
  `ui_screens: ['clients']`, бандл с маркерами «Паспорт клиента»/«Подключить и
  вычитать»/`llmScreenOn`, etag `c14a77a23abb52e083e98d2cdbde005f`. Откат — убрать
  `clients` из env (или всю строку) и пересоздать контейнер, без пересборки. Экран
  смотрелся владельцем по скриншотам приёмки; следующий экран — #3 Данные, только по
  подтверждению.
- 2026-12-09 — Экран #2 переноса — **Клиенты**: код готов в рабочей копии, деплоя НЕТ
  (ждёт показа владельцу и явного подтверждения — правила переноса). Внутри приложения
  по env `ABOP_UI_SCREENS=clients`: карточки живого `/api/clients` (поиск, фильтр
  состояний, паспорт по id, перечитка/отчёт/выключение), форма подключения (probe →
  выбор организации из базы → файл-секрет). Приёмка Playwright `_deck_tmp/v9_clients_transfer.py`
  — 14/14, 0 ошибок JS в обеих фазах; CI-smoke и сторожа шаблона зелёные; скриншоты
  `_deck_tmp/v9_cli_flag_on/off.png`, `v9_cli_passport.png`. По пути пойманы 5 мёртвых
  мест шаблона (тернарники и `>` в `{{ }}` dc-runtime не умеет → все условные подписи
  и краски считаются в renderVals; поиск без поля в renderVals съедал ввод; экран
  absent в `screens`-списке и хэш без `route()`), плюс неозвученный токен
  `--ab-action-fill` (кнопка «Подключить и вычитать» рисовалась без фона) — заменён
  на каноничный градиент главных кнопок.
- 2026-12-09 — **Обзор (экран #1) ВЫКАЧЕН на прод** (слово владельца «деплой»): tar из
  рабочей копии (без коммита) → `/opt/abop` → `deploy-webapi.sh` → health-ok; живьём:
  `/api/health` 200, `ui_screens: []` (env `ABOP_UI_SCREENS` не задан — кнопка
  «LLM Proxy ▸» спит до экрана LLM #10), бандл `/` свежий (маркер `llmScreenOn`,
  etag 09.12), контейнер Up. Следующий экран — по подтверждению: #2 Клиенты
  (предусловия A1/B1/B2).
- 2026-12-09 — Экран #1 переноса — **Обзор** (слово владельца: «начинай с Обзора»).
  Итог: Обзор в проде уже совпадает с каноном v9 (мокап наследован с прода, разница
  0 вёрстки) — перенос свёлся к механизму: env `ABOP_UI_SCREENS` → `/api/health.ui_screens`
  → фронт-гейт (по образцу SCIM-плашки), единственная дельта Обзора — кнопка
  «LLM Proxy ▸» в полосе модели (v9:350), видима только при `llm` в списке (экран
  LLM #10, появится вместе с ним). «Проверить» живая: /api/llm/status. Приёмка
  10/10 (флаг выкл/вкл, 0 ошибок JS) + CI-smoke 10/10; скриншоты
  `_deck_tmp/v9_over_flag_off/on.png`. Деплой не делался — ждёт подтверждения
  владельца (правила: по 1 экрану, замечания блокируют). B1/B2 (accessEditor)
  остались на экране «Настройки» #7.
- 2026-12-09 — Правила переноса дизайна v9 в прод (слово владельца): (1) привязка
  строго по 1 экрану, следующий — только после явного подтверждения; (2) замечание
  владельца к дизайну блокирует экран до устранения — не катится «с потом»; (3) экран
  «Граф» (канва) со всеми вкладками НЕ переносится из мокапа — источник живой прод,
  он идеален. Роудмап-слияние (аудит дизайнера + мёртвые кнопки + §5):
  docs/DESIGN_ROADMAP_2026-12-09.md; первый кандидат — Обзор (ждёт подтверждения).
- 2026-12-09 — Расходы: витрина лимитов пользователей (указание владельца — настройки
  и сброс отсутствовали). Ячейки «лимит дня» кликабельны → редактор порогов soft/hard
  ₽/сутки (пустые поля = снять лимит) + «Сбросить окно» (обнулить счётчик суток).
  Контракт — живые GET/POST /api/admin/llm-limits (user-скоуп); сброс окна ручки в бэке
  нет — мини-доработка §5.5 аудита, до неё кнопка = UX-спека. Playwright 18/18.
- 2026-12-09 — Дизайн веба ЗАВЕРШЁН (слово владельца: «и на этом с дизайном веба все»):
  канон = _deck_tmp/mockup_web_v9.html. Финальная правка — кнопка сворота рейла: круглая,
  на границе сайдбара (id navFold, right:-15px), шапка «ABOP · v1.1» в одну строку;
  регресс 102/0, vision-чисто в обоих состояниях рейла. Дальше только прод-перенос канона
  (карта A/A−/B/C, §7 аудита DESIGN_V8_AUDIT_2026-12-09.md) — по отдельному слову владельца.
- 2026-12-09 — P2-4 cgroup-скоупы воркеров закрыт кодом: `ops/deploy-worker.sh` (worker-реплика
  из того же образа, `ABOP_ROLE=worker`, лимиты `ABOP_WORKER_MEM/CPUS` env хоста, том `abop_ape`,
  HTTP 127.0.0.1:8092 — 8091 занят API и зашит в CMD); порядок смены топологии без простоя —
  §7в; сторож в `test_deploy_package.py`. Поднятие — НЕ сейчас (слово владельца 09.12: «сделаем
  отдельную ноду на сервере и там 3–4 реплики, посмотрим как будет работать»).
- 2026-12-09 — Выкат на прод по слову владельца («план огонь - делай» + подтверждение):
  одним пересбором d4f8ed0 (600ГБ-курсоры) + f5e34b0 (MCP-цена/used_by/PINNED) —
  health-ok, бандл с mcpPinned/ctx в отдаче, MCP 16 тулов; SCIM включён (§6з:
  токен в .env, живой push-тест создан/удалён, 7 юзеров). Сюита 3304 зелёная.
- 2026-12-09 — Директивы дизайна v8 (владелец, по экранам): MCP уходит из админки
  в основную панель (экран MCP Gateway, 2 таба — копия Archestra Registry/Gateway);
  «Модели» в настройках ведёт на отдельный экран LLM Proxy (Virtual Keys/Model
  Pools/Auto Routing); новые экраны LLM Proxy и Инструменты; «Лайнэдж» заменён
  «Картой» (прод-SVG); CANON-извлечение из sLAVA в Правилах; кнопка коллекций
  SLAVA в Базе знаний; удаление аудита — модал с красным Эйпом. Канон —
  _deck_tmp/mockup_web_v8.html, пакет Desktop/abop-design-v8. Десктоп — отдельно.
- 2026-12-08 — «Собирай дальше + в конце ПОЛНЫЙ МОКАП СИСТЕМЫ; деплой НЕ делаем пока»:
  сессия копит правки в рабочей копии (цена MCP/PINNED/Uses/границы действия уже в бандле),
  без пересборки прода и без релиза — до отдельного слова. Мокап v7 полный — на живых
  токенах, как v6/v7-mcptrack.
- 2026-12-08 — Реализация находок видео Archestra (слово владельца «делай», раздел
  «по видео» в DESIGN_IMPL_2026-12-07.md): первые три — цена подключения «N тулов · ~M
  токенов» (конверт L1–L3/паспорт), шаг «проверка» в мастере MCP-подключения, Test&Create
  для LLM-ключей. Принцип: additive на живых токенах (урок v5). Отвергнуто: перенос
  товарных баннеров/enterprise-концепций — уже отвергнуто аудитом 05.12 §4.
- 2026-12-08 — 600ГБ этап 1 «курсоры» ДОЖАТ (слово владельца «делай пункт 1»): PG-источник
  `dataplane_records.источник` (серверный курсор, чанки 2000, DISTINCT ON, порядок rec_id
  стабилен между проходами) + шов `ape.поток_записей` (файл/CLI — списком); `прогнать_набор`
  без явной выборки методолога идёт потоком — сущность не режется потолком 100 тыс и не
  обязана влезать в память; 6 тестов (эквивалентность, форма курсора, новые проходы).
  Отложено до пушдауна: перевод `audit1c_run_checks` на поток (фильтры организации/системы —
  Python поверх полного набора, буфер собрал бы сущность целиком); SQL-пушдаун — по цифрам
  замера на срезе заказчика. Отвергнуто: обход data_query-стабов тестов новым путём —
  стабы расширены на `поток_записей` (fixture «стенд», test_verticals).

- 2026-12-08 — Направление новой фичи (пересылка слов Димы от 05.12, владелец: «вот с этого
  надо начинать»): банковские выписки → корректное разнесение платежей по статьям ДДС →
  корректный ОДДС; референс — Табиум (`tabium.ru/products/vypiski`, «Чистое закрытие»).
  Старт — «третий пункт» Табиума: аналитика/чат со своими данными на естественном языке;
  Дима: РАГ достаточно, без МСР (двусторонние команды клиентам не нужны) — MCP-шлюз
  остаётся опцией на будущее. PR по фиче напишет Дима → загрузить в Клода и разложить в
  план. База у нас уже есть: ОДДС-движок (рецепты как данные, 0710005), навык
  `ledger_reconciliation` (банк↔ГК, mode=read), `audit1c_graph` (связи 1С по uuid/ИНН).

- 2026-12-08 — P2-6 `skill://` + git-маркетплейс вертикалей ЗАКРЫТ и ВЫКАЧЕН на прод
  (слово владельца «делай дальше», выкат «сейчас», коммит `c61e84b`): tar server →
  deploy-webapi.sh, health-ok, том abop_ape сохранён; ручки `/api/market/*` отвечают
  401 без токена (живые, за auth). `skill://вендор/имя[@версия]` → git clone →
  сверка манифеста → пакет на ревью (pending); установка в систему отказывает до
  явного approve; источники — настройка установки; склад в томе abop_ape + подсев при
  старте (деплой не снимает вертикаль); 6 тестов с честным git-транспортом (file://),
  сюита 3298, DEPLOY §6т. Отвергнуто: установка внешнего пакета без ревью-гейта
  (анти-бэклог «маркетплейс без ревью» — поставка вне контура размывает
  ответственность); подмена вендорского пакета из сборки (два пакета одного id —
  почва для тихой подмены); БД-таблица ревью (статус живёт в пакете — .review.json
  едет вместе с ним и в склад, и в каталог).

- 2026-12-08 — P2-5 миграционный онбординг клиента + ранбук «2 клика» ЗАКРЫТЫ и
  ВЫКАЧЕНЫ на прод (слово владельца «P2-5 плюс доработка документации и ранбук в
  2 клика», выкат «сейчас», коммит `30a3f79`): tar server → deploy-webapi.sh,
  health-ok, том abop_ape сохранён; ручки `/api/onboarding/*` отвечают 401 без
  токена (живые, за auth). Контур инвентарь-хелпер → redaction → суждения
  моделью (`onboarding_store`, `redaction`, `routes/onboarding.py`, 4 ручки
  manager, 7 тестов), DEPLOY §6с; `deploy/quickstart.sh` — .env+ядро+health
  одной командой, README и deploy/README переведены на «2 клика». Отвергнуто:
  обезличивание ФИО эвристикой (калечит
  названия фирм; жёсткое правило — когда будет словарь имён); хранение карты
  redaction на сервере (оригиналы идентификаторов остаются у оператора, сервер
  хранит только плейсхолдеры); UI онбординга в этом срезе (контур работает
  ручками, интерфейс — этап дизайна, как у P2-9).

- 2026-12-08 — P2-7 пул учёток провайдера ЗАКРЫТ и ВЫКАЧЕН на прод (слово владельца
  «сейчас», коммит `4bf72ba`): tar server → deploy-webapi.sh, health-ok, том abop_ape
  сохранён; ручка `/api/admin/providers/{pid}/accounts` отвечает 401 без токена (живая,
  за auth). Провайдер держит N учёток (`llm_accounts`), отказ ключа/квоты переключает
  запрос на следующую учётку прозрачно для агента (chat и стрим — стрим только до
  первого токена), ротация round-robin, cooldown учётки по типу ошибки (FR-7/FR-12),
  ручки manager + UI в карточке провайдера; 12 тестов, сюита 3285 зелёная, DEPLOY §6р.
  Отвергнуто: провайдерный ключ как «резерв» при живых учётках (человек выключил бы
  учётку, а она продолжала работать — сюрприз); ключ учётки в JSONB провайдера (строка =
  учётка: вкл/выкл и cooldown по отдельной учётке, vault-ссылка на ключ); смена учётки
  по таймауту (не ключ, FR-7).

- 2026-12-08 — P2-1 гибирнация сессий агентов ЗАКРЫТА и ВЫКАЧЕНА на прод (слово владельца
  «выкатывай»): tar server → deploy-webapi.sh, health-ok, том abop_ape сохранён; ручки
  `/api/runs/jobs/{id}/hibernate|resume` на проду отвечают 401 без токена (живые, за auth).
  Статус `hibernated` + `resume_store.гибернация/возобновление` поверх `run_queue.hibernate/wake`,
  eligibility (active Dispatch/субагенты/HITL) на обоих переходах, 9 тестов (сюита 3273 зелёная),
  DEPLOY §6п. Отвергнуто: отдельная таблица сессий (сессия = задание очереди, слой правды один —
  run_jobs); гибернация running-заданий (убийство чужой попытки — против FR-5, живое снимается
  только завершением или отменой); admin-обход eligibility (право владения ≠ право ломать чужую
  работу группы).

- 2026-12-08 — Тестовые SSH-доступы для ChatGPT (аудит живой поверхности, окно 3 ч с
  момента настройки, по слову владельца): server-1 — юзер `cgaudit` + restrict-ключ
  (`command=/usr/local/bin/cgaudit-shell`, белый список read-only: docker ps/stats/logs/top,
  journalctl, systemctl status, curl GET 127.0.0.1) + systemd-таймер `cgaudit-expire`
  (гасит сессии, userdel, снимает враппер); server-2 (Архестра) — restrict-строка в
  authorized_keys slava с враппером `~/.cgaudit-shell` (docker read-only + curl
  127.0.0.1:3100/9105) и cron-отзыв в 11:31 UTC. Врапперы сами проверяют DEADLINE (epoch)
  — двойной пояс. Ключи/конфиг для внешнего аудита: `C:/Users/Public/cgaudit/` (ssh -F config
  abop|archestra; чужие ключи на этих хостах полные — только через этот конфиг).
  Отвергнуто: docker inspect (утечка env контейнеров), sudo/pty/интерактив, выдача
  ключа slava/root напрямую. Лог попыток: server-1 `/var/log/cgaudit-audit.log`,
  server-2 `~slava/.cgaudit-audit.log`.
  Эволюция (разведка среды ChatGPT: фильтр порт-ориентированный — 22 закрыт, 8091/9091/3300
  доступны): по явному слову владельца на server-1 добавлены iptables nat PREROUTING
  REDIRECT 8443/2222→22 (sshd-конфиг не расширялся портами) и `permitopen="201.51.5.24:22"`
  на ключе cgaudit — Архестра достижима из среды только релеем server-1:8443 (ProxyCommand
  в конфиге); `-R` закрыт sshd `Match user cgaudit → AllowTcpForwarding local`. Таймер
  cgaudit-expire сносит iptables и Match-блок. ГРАБЛИ OpenSSH 10.2: `restrict` и
  `no-port-forwarding` глушат permitopen-каналы («administratively prohibited»), рабочая
  строка — явные `no-pty,no-agent-forwarding,no-X11-forwarding,no-user-rc,permitopen=...`;
  значение permitopen строго в кавычках — без них sshd отвергает всю строку ключа.
  Финал (среда ChatGPT оказалась прокси-эгрессом, прямой TCP и CONNECT из неё недоступны
  и не проверялись — по слову владельца «делай как говорят»): поднят HTTP-мост аудита
  `cgaudit-bridge.service` (systemd transient, юзер cgaudit, python stdlib) на публичном
  8799: `/exec` с `X-Token` исполняет команды теми же врапперами (abop локально, Архестра —
  ssh-релеем ключом cgaudit_arch из /home/cgaudit/.ssh-relay) — тип трафика тот же, что у
  уже сработавшего GET :8091; дедлайн общий, таймер глушит мост и сносит /opt/cgaudit-bridge.
  Живой аудит шёл через мост. Для браузерного UX-аудита Архестры (по слову владельца)
  аудитному ключу на server-2 добавлен `permitopen="127.0.0.1:3100"` (локальный -L только
  к вебу Архестры, остальные направления — administratively prohibited, проверено);
  права команд и интерактив не менялись. Грабля тестов: `cd X && ssh ... &` уносит цепочку
  в фон, относительный `-i` падает и ssh молча берёт основной ключ slava (полный доступ) —
  в тестах аудитного ключа путь к ключу только абсолютный.

- 2026-12-08 — Хвосты 4б закрыты (слово владельца «доделывай 4б полностью»): карточка
  «Внешний движок ACP» в Настройках → Модели — ТОЛЬКО ЧТЕНИЕ через `GET /api/admin/acp`
  (manager+); отклонён автосейв в env из плана: контейнер .env хоста на запись не видит,
  API-запись была бы новой поверхностью мимо ops. SCIM-строка «IdP · SCIM — подключён»
  живёт на вкладке «Пользователи» (вкладки «Доступы» нет до этапа 6): статус — живой
  запрос `/scim/v2/ServiceProviderConfig` (401 = токен задан, endpoint ждёт Bearer IdP;
  503 = не включён; на проде SCIM_TOKEN уже стоит → «подключён»).
  Выкат 4б на прод подтверждён DOM-дымом с прод-токеном; наблюдение: паспорт агента на
  проде до 31 с (plan-portfolio с историей прогонов, один воркер) — кандидат на оптимизацию.

- 2026-12-08 — Этап 4б «движки агентов» в UI (выбор владельца из развилки): секция
  «движок исполнения» в паспорте веба (пилюля-переключатель → `POST /api/agents/{id}/engine`,
  manager+, тост «агент пересобран vN → vN+1», паспорт перечитывается) + метка «движок ACP»
  в карточке портфеля (`list_for` отдаёт `engine` из `graph->>'engine'`, без графа) + строка
  «движок: ACP · внешний процесс» в паспорте десктопа (только чтение). Осталось из 4б:
  env-строки в Настройках → Модели и строка SCIM в Админ-панели. DOM-дым playwright:
  переключение, перечитка паспорта, метка карточки — 0 JS-ошибок; сюита 3263. Грабля:
  `text-transform: uppercase` меняет `innerText` (искали строчными — строка «была» в DOM);
  компоненты бандла лежат gzip+base64 — grep по index.html их не видит, bare
  `python webapp/build.py` = check, не build.

- 2026-12-08 — Витрина настроек коннекторов ВЫКАЧЕНА на прод (слово владельца «выкатывай»):
  `16cfe7c`, сюита 3262 зелёных, `_deploy.tar` → server-1 → `health-ok`, том `abop_ape`
  сохранён. Живая проверка DOM-дымом playwright с прод-токеном (временный manager-юзер,
  удалён за собой): строка лент с живым конфигом (svod-battle/prj-2451/pm@demo.local),
  реестр поручений из Redmine на столе, график и портфель из OpenProject, диалог с
  предзаполненными значениями, Esc закрывает — 0 ошибок продукта (единственный 401 —
  артефакт скрипта: первая загрузка без токена). Грабля проверки: `python -c` с
  кириллическими ключами через консоль Windows мутирует байты — «права: None» был
  враньём кодировки, не ответа; проверять скриптом-файлом. Профиль management не тронут.

- 2026-12-08 — Витрина настроек коннекторов (выбор владельца из развилки): настройка лент
  живёт НА экране отдела — строка «ленты» словами + кнопка «настроить» для manager+,
  диалог трёх полей, PUT профиля места целиком (витрина меняет только `коннекторы`);
  экран несёт `коннекторы`/`профиль_места`/`права.ленты` одним ответом — вторая ручка
  GET не заводилась. Отвергнуто: отдельный экран «Настройки коннекторов» (данные и их
  настройка живут там, где их видят) и мерж-семантика PUT (профиль = одна ноша, как
  формат вертикали). DOM-дым playwright: диалог/Esc/сохранение/reload — 0 JS-ошибок.

- 2026-12-08 — Выкат на прод по слову владельца: `9b02281` (срез после `c8aafe2`), сюита 3261 зелёных, бандл check-ok, `_deploy.tar` → server-1 → `health-ok`. Едут: курсоры правил + UI параллельности/таймзоны, десктоп-фикс boot, проекция 600ГБ, cron-зона, коннекторы ADR-104. Живое: md5 `app.js`/`index.html` совпали (путь А и веб свежие), `/api/departments/management/screen` без токена 401. Коннекторы management привязаны PUT через временного manager-юзера (удалён за собой): **svod-battle** / prj-2451 / pm@demo.local — все ленты живые (48 поручений Redmine, вехи + портфель OpenProject, Mailpit «0 писем» честно). `rek-2026` из старого примера §6н не существует — заменён живым svod-battle. Отвергнуто: оставить трекер-секцию «молчит».

- 2026-12-07 — По выбору владельца сессия идёт в «читающие коннекторы для экранов» (Redmine/OpenProject/почта): чтение с ABAC и кэшем, без записи; календарь остаётся честным «не подключено» (системы на стенде нет). Альтернативы на развилке (экран «Финансы», выкат на прод, P2-хвост) — отложены, выкат копится и ждёт отдельного слова. ADR-104.

- 2026-12-07 — Владелец согласен с планом: следующий шаг — курсоры в `checks.py` (этап 1 плана 600ГБ, критический путь) с параллельными UI-этапами DESIGN_IMPL («Одновременных прогонов», «Таймзона», tz в панели); ZAPROS_DANNYH_600GB_ZAMER.md владельцу — отправляет заказчику сам; ADR-103 оформлен. Отвергнуто: начинать приёмник батчей до ответов заказчика (формат/канал неизвестны).

- 2026-12-07 — По выбору владельца «продолжаем» после закрытия P2-3: хвосты P2-8/P2-9/P2-3 закоммичены в main (c8aafe2, всё уже на проде); следующим P2-11 (S, до P2-10); работа по НОВОМУ ЗАКАЗЧИКУ (база 600 ГБ, OData не тянет) начата с плана `docs/PLAN_VYCHITKA_600GB_2026-12-07.md`, первый этап — замер-пилот на реальном объёме. Рабочая гипотеза транспорта — А (батч-выгрузка + дельты в MinIO, как ЭДО-приёмник), Б (реплика СУБД) — по слову владельца ИБ заказчика; отвергнуто: тащить сырьё в модель и ClickHouse с первого дня (решение после замера).

- 2026-12-07 — v6.5 по слову владельца: «Мой отдел» удалён из веба (пульты отделов = десктоп; MCP/База знаний/ЛК/настройки/лимиты уже покрыты) — веб = 15 экранов управления; прототип СДЕЛАН ПОЛНОСТЬЮ КЛИКАБЕЛЬНЫМ: модальная система живой формы веба + 18 форм на наших данных (запуск прогона, разбор письма, провенанс стоимости, паспорта агента/навыка/клиента, назначение рецептов отделам, рецепты/правила/коннекторы/шлюзы/БД, личные базы Obsidian с «сшить с десктопом», права пользователя и персональная выдача), чипы-фильтры переключаются, Esc/фон/модалка→модалка работают — проверено playwright-клик-тестом (18/18 + 11 реальных кнопок). Пройдена сверка с Архестрой, отклонения зафиксированы таблицей в DESIGN_TRANSFER §6 v6.5 (не берём: Guardrails/Plugins/Virtual Keys/Model Pools/Auto Routing/Files/KBs/Logs как разделы — конверт и каскад у нас параметры; всё взятое переводится в нашу кожу).

- 2026-12-07 — Слово владельца «вкладка Решения тоже для десктопа»: раздел «Решения» удалён из веб-мокапа (работа = десктоп); уходы ведут тостом, плитка HITL на Обзоре остаётся статусом. Веб = 16 экранов.

- 2026-12-07 — v6.4 по идеологии владельца «веб = платформа УПРАВЛЕНИЯ, десктоп = платформа РАБОТЫ»: из веб-мокапа УДАЛЁН раздел «Прогоны» (уходы ведут тостом в десктоп); «Данные» — вкладки Рецепты (фильтр/назначение по отделам + опрос реестра семей)/Коннекторы (принят)/Правила (переосмыслены: список + редактор предикатов со строками «поле оператор значение», сухим прогоном и версиями)/Линейдж; «Агенты» — фильтр по отделам; НОВЫЕ разделы из Архестры на наших примитивах: «MCP Gateway» (витрина шлюзов + нумерованные секции Endpoint/Аутентификация/Первый вход + строки настроек: режим инструментов, каталог, сон, runtime-тир) и «База знаний» (Jira/Confluence/Outline + свои источники + БД Postgres/Qdrant с двусторонним обменом по коллекциям ↔/←/→); «Расходы» — разрез ПОЛЬЗОВАТЕЛЕЙ с личными лимитами; «Админ-панель» — вкладки Пользователи/Права (матрица право×роль + персональные надбавки)/Лимиты/Доступы (выдать-отозвать)/MCP/Аудит; «ЛК» — личные базы знаний (Obsidian/Markdown) с нативным сшиванием: подключение и права в десктопе, веб — зеркало, заметки = личный контекст агентов, не источник чисел. 17 экранов, JS-ошибок нет.

- 2026-12-07 — v6.3 по слову владельца «дизайн Клиенты и Отдел не нравятся — примитивы верстака очень сильно выделяются»: экраны «Клиенты» и «Мой отдел» веб-мокапа перерисованы В КОЖЕ ВЕБА, верстак-слой (vk-*, tokens/blocks.css) из мокапа срезан целиком — одноязычный веб. Содержание живых экранов сохранено (реестр клиентов + форма; полоса здоровья, тулбар агентов, сегодня/поручения/график+гейт с лестницей кнопок в коже веба, портфель/письма/связи/справка). При имплементации: верстак-страницы либо пересобираются на коже веба, либо живут вне общего рейла. Отклонено: смешение двух скинов внутри приложения.

- 2026-12-07 — Гриль-раунд v6.2 (skills/grill-me, режим design, само-допрос по слову владельца «прогриль свои мокапы и перепроверь полноту»; протокол docs/DESIGN_REVIEW_2026-12-06.md §10). Поймано и закрыто: (1) противоречие в §9 ревью — «правки v5 живут в живых стилях» было ложью, честная формула «мокап наследует живую кожу включая её AA-провалы, диффы ревью переносятся в живой код при имплементации», светлые полки w42–w55 поправлены в мокапе помеченным блоком-диффом; (2) полнота: 5 живых поверхностей отсутствовали — перенесены ingress (пункт живого рейла был молча выброшен), ЛК, карта процессов/Флот, паспорт, (MCP — уже в v6.1); (3) кожа по цифрам: рейл 244→240 (navW), сворот сломан → живой 92px с .nlbl-скрытием (!important против инлайнов), профиль «admin · все области» (живая логика department='*'); (4) выдумки десктопа убраны: «трейс» в статусбаре, тег в verticalBox; + живой пунктирный слот «Настроить» (qfAdd). Веб = 16 экранов, JS-ошибок нет. Осталось (осознанно): веб-оверлеи, табы админки кроме MCP, палитра Ctrl+K.

- 2026-12-06 — v6.1 по слову владельца «почему не перенёс точно нужные пункты MCP, Connectors, LLM Proxy»: эти экраны живут вне рейла (коннекторы — dataTab «Данных», LLM Proxy — таб «Модели» настроек, MCP — adminTab админ-панели, вход из меню профиля) — перенесены ДОСЛОВНО: плитки коннекторов template.html:1546-1563 + линейдж-карта; профили modelRows + реестр провайдеров ADR-091 + каскад; экран «Админ-панель» с табом MCP template.html:1985-2024. Урок №2: инвентарь поверхностей обязан включать скрытые входы (dataTab/adminTabs/меню профиля), не только navDefs.

- 2026-12-06 — Мокапы v5 отклонены владельцем («нет наследования старого дизайна — нет Эйпа, нет много чего»); собраны v6 с контрактом БУКВАЛЬНОГО наследования: мокапы подключают живые стили репозитория напрямую (десктоп: `../desktop/ui/core/theme.css`+`abop.css`, верстак-экраны веба: `../webapp/verstak/{tokens,fonts,blocks}.css`), экраны = DOM живых панелей, Эйп = `ape.js` 1:1, скрытие экранов — живым атрибутом `hidden`. Причина брака v5: кожа пересочинена самодельным CSS (414 строк) при правильных классах, талисман заменён кружком. Новые паттерны (D1/D2/D5/D8, W1–W7) — добавочным слоем на живых токенах. Отклонено: ещё один самодельный скин. Файлы: `_deck_tmp/mockup_desktop_v6.html`+`mockup6d.css`, `_deck_tmp/mockup_web_v6.html`; проверено playwright-метриками (кожа = живые значения, обе темы, 11 экранов в обоих). Урок: мокап эволюции собирается НА живых файлах продукта, а не в их пересказе.

- 2026-12-06 — Мокапы нового интерфейса прошли пайплайн из 4 скиллов (директива владельца «используй данные аудита и скиллы для формирования мокапов»): ui-scanner → nielsen-ui-review → design-critique → design-taste, отчёт `docs/DESIGN_REVIEW_2026-12-06.md`. v4 → v5 эволюцией, не заменой: 3 FAIL контраста → 0 (primary-градиент #4f46e5→#7c3aed, текстовая полка светлой темы, десктопу `--accent-btn:#7c3aed`), focus-visible и prefers-reduced-motion в оба скина, шкала радиусов 13→7 {4,8,9,12,16,999}, единый класс main-кнопки экрана, пустое состояние «Прогонов» переключается по факту фильтра, действия карточки решения заблокированы до выбора, тревоги рейла десктопа — кнопки с путём. Микрошкала кеглей 10–12.5 и плотность 28/13 сохранены (решение 21.11). Файлы v5: `_deck_tmp/mockup_web_v5.html`+`mockup5.css`, `_deck_tmp/mockup_desktop_v5.html`+`mockup5d.css` (v4 оставлен как «до»). P2 отложены: сведение кож --w*/--vk-*, раскрытие групп потока, вид таблица/плитка.

- 2026-12-06 — Демо-движок ACP ПОДНЯТ на проде и полный цикл проверен живьём (слово владельца «доделывай» / «да, выкатывай» / «да, временный admin» / «да, откат+чистка»). `scripts/acp_demo_engine.py` — детерминированный ACP-сервер v1 без LLM (мысль → fs/write → fs/read-контроль → usage_update 0.15 USD); на проде включён `ABOP_ACP_COMMAND=python /app/scripts/acp_demo_engine.py` (.env; docker `--env-file` парсит строку с пробелами верно, а `source .env` в bash — нет). Живой полный API-цикл: временный юзер `livecheck-acp` (admin, realm abop, клиент `abop-web` password-grant) → контракт `finance-sverka-2026` → агент v5 `engine=acp` → `POST /api/runs` **201**: `engine=acp`, `stop=end_turn`, артефакт `report.txt`, cost USD 0.15, прогон в PG-журнале. Чистка: v5 → rollback (боевая v4 «Сверщик расхождений» deployed), проверочный прогон удалён из runs, юзер удалён из Keycloak; артефакт живёт по своему TTL (7 дней). Живая проверка поймала ТРИ бага, невидимых фейк-тестам: (1) `_Транспорт.__init__` с лишними аргументами — ACP-прогон падал бы на любом старте (80bd281); (2) CRLF-искажение `fs/write_text_file` на Windows (80bd281); (3) результат моста без `agent_id` → 500 в PG-ветке `run_store.save` (89efdd7; память-тесты не видели — в `_MEM` id уже задан). Прогоны в контейнере напрямую (docker exec) не проходят до конца: пулы PG не живут дольше скрипта — полный цикл только через API. Сюита 3208 + 13 ACP.

- 2026-12-06 — ACP-мост `ebb51b3` ВЫКАЧЕН на прод (слово владельца «да, деплой»): `_deploy.tar` из `HEAD` → `/opt/abop`, `ops/deploy-webapi.sh` → `health-ok`, том `abop_ape` сохранён. Живая проверка: `/api/health` **200**; `POST /api/agents/{id}/engine` без токена **401** (рука поднята и закрыта входом); модуль `server.engine_acp` импортируется в контейнере; `ABOP_ACP_COMMAND` не задан — на проде внешнего движка нет, прогон с `engine=acp` откажет честно. Снимок `tests/fixtures/routes.json` дополнен ручкой (инвентарный сторож — единственный fail сюиты до фикса). Сюита 3208 + ACP 9.

- 2026-12-06 — Хвосты аудита 06.12 закрыты и ВЫКАЧЕНЫ на прод (слово владельца «деплой начинай»): `4349406`, `_deploy.tar` → `/opt/abop`, `ops/deploy-webapi.sh` → `health-ok`, том `abop_ape` сохранён. (1) OTel-флаш на shutdown: `otel.stop()` будит воркер, дожидается и досылает хвост очереди (хук `web_api._shutdown`) — спаны < порога пробуждения и спящий воркер больше не умирают вместе с процессом. (2) Формат живого MCP-ответа проверен на настоящем протоколе fastmcp 4.0.11: строка в `.data` (текстовые тулы и наш mcp_server с JSON-строкой) заворачивалась в JSON повторно — двойное кодирование; `_ответ` отдаёт строку как есть. Живая проверка: `/api/health` 200, `otel.stop` есть в контейнере, `mcp_client._ответ` на строке без обёртки. Сторожи: `test_otel_spans` (+2), `test_mcp_client_format` (in-memory протокол). Сюита 3208.

- 2026-12-06 — P1-1 закрыт целиком: ACP-мост внешнего движка (слово владельца «доделывай Р1-1»). Решение: ABOP — ACP-клиент, внешний движок — сервер (Agent Client Protocol v1, JSON-RPC/stdio); контракты прогона не меняются (`execute_agent_run` ветвится по `graph.engine`, возврат `{saved, result}` тот же), разрешение движка — в единый HITL-контур (approve/reject/таймаут-молчания = отказ движку, заявка живёт), файлы — в песочнице с realpath-гейтом и вывозом в артефакты, стоимость — из `usage_update`. Движок один и конфигурирует ops (`ABOP_ACP_COMMAND`), агент выбирает «какой из двух» ручкой `POST /api/agents/{id}/engine` (manager+). Отклонено: вшивание движков в ядро (XL-ловушка из бэклога), параметры чужого рантайма у агента, терминалы и резюм сессий (ширина — не цель). Ограничения честные: данные Data Plane в песочницу не сеются; сбой моста = failed прогона с причиной, сервис жив.

- 2026-12-06 — P1-1, срез «агентская правка кода в worktree» ВЫКАЧЕН на прод + релиз десктопа `desktop-v1.0.61` (слово владельца «выкатывай и ставь новый тег»): `31c43e5`+`231314f`, `_deploy.tar` → `/opt/abop`, `ops/deploy-webapi.sh` → `health-ok`, том `abop_ape` сохранён. Инструменты `worktree_files/read/edit/diff` (адресация своей копии по id из контекста подзадачи, ABAC отдела, realpath-пределы пути, правка = коммит в ветку подзадачи, слияние — только HITL), навык `code-fix`, исполнитель «Инженер правок» в «Архитектуре», санитайз `subtask_id` (хвост аудита 06.12). Живая проверка в контейнере: полный микрозацикл edit→diff→**merge ок**→в базе новая строка→копия «слита»; чужой отдел — «не найдена». Прод-грабля поймана живой проверкой и починена (`231314f`): merge-коммит падал без глобального git-identity и маскировался под «конфликт слияния» (список файлов пуст) — идентичность теперь флагами `-c`, как у коммитов правок; регрессионный тест изолирует git-конфиги целиком. Десктоп-грабля: первый тег `desktop-v1.0.61` поставлен без бампа версии — CI-гейт уронил main; бамп в двух местах (`package.json` + `APP_VERSION`-фолбэк), тег передвинут, сборка перезапущена. Сюита 3205.
- 2026-12-06 — `docs/settings.json` в репо остаётся как есть (слово владельца «он там прихоронен»): не трогать, не коммитить, не флагать в будущих сессиях.

- 2026-12-06 — P1-9 «Верстак как ассемблер рабочих мест» ВЫКАЧЕН на прод (слово владельца «выкатывай»): `7efa629`, `_deploy.tar` из `HEAD` → `/opt/abop`, `ops/deploy-webapi.sh` → `health-ok`, том `abop_ape` сохранён. Раскладка экрана отдела переезжает в ДАННЫЕ — именованные раскладки в `blocks.json` («раскладки»: «менеджмент», «расчётный»), переопределение через `families.профиль_места.раскладка` (имя или своя структура), вид по умолчанию — карта семьи (`server/dept_screen.py:раскладка_отдела`). Один маршрут `?отдел=` рисует любой отдел, копий страницы нет: из `otdel.html` удалены и жёсткие секции, и жёсткая раскладка. Вход из веба — пункт рейла «Мой отдел» (department из JWT); из десктопа — кнопка «экран отдела» на пульте, страница через сайдкар-прокси (статика `/verstak/*` + четыре ручки, токен прикладывает сайдкар; грабля поймана: Starlette не парсит кириллические имена path-параметров — маршрут молча 404). Живая проверка: `/verstak/otdel.html` 200 (стол из раскладки, жёсткой раскладки 0), `blocks.json` 200 с «раскладками», `/api/departments/management/screen` без токена 401, в бандле главной есть «Мой отдел»; в контейнере management = 9 секций, finance = 5, раскладки разные. Отклонено: вторая страница для расчётных отделов (копия — ровно то, от чего уходим) и раскладка в коде семьи. Кнопке пульта нужен десктоп-релиз с новым Python-сайдкаром (текущий тег `desktop-v1.0.60`, следующий — за владельцем). Сюита 3195 зелёных (+11 сторожей).

- 2026-12-06 — Мокапы v4 ПАРКУЮТСЯ (слово владельца «выглядит уже лучше, но явно надо будет точечно делать… пока паркуем»): направление признано верным, точечную доводку по живым экранам делаем позже по запросу — не сейчас. Приоритет — продуктовый бэклог (P1-9 Верстак-ассемблер / P1-1 XL рантаймы). Артефакты живут в `_deck_tmp/mockup_web_v4.html` + `mockup4.css` / `mockup_desktop_v4.html` + `mockup4d.css` (вне гита, как v2), план внедрения — `docs/DESIGN_TRANSFER_2026-12-05.md` §7.

- 2026-12-06 — Аудит доработок 05–06.12 (просьба владельца): единственный дефект — P1-8 конфликтная копия worktree НЕ закрывалась (`закрыть` работал только для «открыта», а merge-заявку для конфликтной создать нельзя 409 → тупик, копия на диске навсегда). Исправлено: `server/worktrees.py` принимает («открыта», «конфликт»), тест `test_конфликтная_копия_закрывается` (DELETE-ручка убирает копию, ничего не сливает). Наблюдения (без правок): otel — нет flush на shutdown, окно потери ≤2 с; `_ответ` MCP-клиента проверит первый живой утверждённый сервер (тесты на фейке); `subtask_id` идёт в путь/ветку без санитайза, но генерится `uuid4().hex` — hardening-кандидат, не дыра.

- 2026-12-06 — Сверка переноса Archestra с живым кодом (веб `template.html`, десктоп `desktop/ui`) + ПЕРЕДЕЛКА мокапов по критике владельца («дизайн кратно отличается от текущего… отсутствуют 90% лучших решений и линзы»). v3 на generic-каркасе удалён; собраны v4 В КОЖЕ ЖИВЫХ ПОВЕРХНОСТЕЙ: 5 саб-агентов сняли/разобрали все экраны Аркестры (флоу, связность, визуальный акцент, действия до результата) и вытащили дословные дизайн-слои ABOP — веб `mockup4.css` (токены `--w*` из template.html:547-614: одна альфа-шкала, фиолетовый градиент, Обзор живыми плитками с волной, канва с ЛИНЗАМИ Строю/Прогон/Эксплуатирую/Конверт, узлы 208px, Эйп и наблюдаемость, глоссарий-пунктиры; «Отделы/Клиенты» в коже `--vk-*` как в жизни) и десктоп `mockup4d.css` (theme.css+abop.css: hdr 48/livestrip 32/rail 186/статусбар 30, пульт v5 по `modules/agents/panel.js` — ИКА-герой 48px, поток находок с sev-edge, лестница кнопок btn-in/run/out/fuse, чат трёхзонный). Архестра-паттерны переведены в эту кожу (строка настройки ~24 слова последствий + контрол справа, callout ДО действия, пустые состояния двух видов). Урок зафиксирован в DESIGN_TRANSFER §6.

- 2026-12-06 — P1-8 ВЫКАЧЕН на прод (слово владельца «деплой»): `ab84faa` в `main`, `_deploy.tar` из `HEAD` → server-1 → `/opt/abop`, `ops/deploy-webapi.sh` → `health-ok`, том `abop_ape` сохранён. Живая проверка: `/api/health` **200**; `GET /api/worktrees` без токена → **401** (ручка поднята и закрыта входом); `git --version` в контейнере = **2.47.3** (слой образа); `worktrees.список("*")` → `[]` без исключения — таблица `worktrees` создана на старте, реестр пуст до первой подзадачи с репо.

- 2026-12-06 — P1-8 «git-worktrees на подзадачу» закрыт ядром: подзадача с предметом `репо` получает **свой worktree** (общий клон на репо в `ABOP_WORKTREES_DIR`, копия на ветке `abop/<подзадача>`); путь и ветка доезжают до исполнителя контекстом, копия не открылась — эскалация с причиной (работа в общем чекауте молча вернула бы конфликт). **Слияние — только через HITL**: DoD-успех создаёт заявку `channel=merge` (kind=worktree) с веткой/базой/diff; `approve` — merge в базу, конфликт — `409` с перечнем файлов, заявка остаётся, человек правит копию и повторяет; `reject` закрывает копию (ветка остаётся в клоне — история не теряется). Ручной merge-запрос — тоже заявка, не слияние. Отклонено: merge без HITL (молча менять историю репо — не наш метод), отдельный воркер для git (webapi-процессу хватает, git добавлен в образ), per-подзадача полный clone (worktree делит объекты — дешевле). Ограничение честно: агентская правка файлов в worktree — срез P1-1; сейчас механизм копий/слияния готов и проверен настоящим git.

- 2026-12-06 — P1-6 ВЫКАЧЕН на прод (слово владельца «выкатывай»): `f796409` в `main`, `_deploy.tar` из `HEAD` → server-1 → `/opt/abop`, `ops/deploy-webapi.sh` → `health-ok`, том `abop_ape` сохранён. Живая проверка: `/api/health` **200**; `GET /api/mcp/servers` без токена → **401** (ручка поднята и закрыта входом); бандл главной содержит `/api/mcp/servers` (вкладка «MCP» развёрнута); `mcp_registry.all()` в контейнере → `[]` без исключения — таблица `mcp_servers` создана на старте, реестр пуст до первой заявки.

- 2026-12-06 — P1-6 «приватный реестр MCP-серверов» закрыт ядром: сервер проходит **заявку → ревью → публикацию** (статусы `draft/review/approved/rejected/revoked`, PG `mcp_servers`), на ревью пускают только с осмотренными тулами (`discover` = `list_tools` до утверждения), решение — только admin с аудитом, отклонение — с обязательной причиной. Правка/удаление утверждённого запрещены: сначала отзыв — иначе подмена URL работающего сервера была бы одним PATCH. Выход к серверу — `fastmcp.Client` (уже в образе ради `/mcp`), только к `approved` и только в `scope` отдела (ABAC; пусто ⇒ всем, как у систем); неутверждённый сервер для агента неотличим от несуществующего, вызов отказывает до сети и пишет `mcp.call_refused`. Guardrails — те же, до сети (письмо контрагента не заказывает внешний вызов). Тулы утверждённых серверов видны в подсказке навыка и в `search_tools`. Отклонено: «просто добавить сервер» без процесса (это новая сетевая поверхность и данные наружу), отдельная база MCP-клиентов (fastmcp уже есть), вызов без guardrails. Ограничение: stdio-серверы не поддерживаются — только URL (streamable-http/sse).

- 2026-12-06 — P1-7 ВЫКАЧЕН на прод (слово владельца «деплой»): `5ddd48c` в `main`, `_deploy.tar` из `HEAD` → server-1 → `/opt/abop`, `tempo` запущен в `ops/docker-compose.observability.yml` (`abop-tempo`, OTLP `127.0.0.1:4318`), `ABOP_OTEL_URL=http://127.0.0.1:4318` добавлен в `/opt/abop/.env`, `ops/deploy-webapi.sh` → `health-ok`, том `abop_ape` сохранён. Живая проверка: `/api/health` **200**; `printenv ABOP_OTEL_URL` в контейнере = `http://127.0.0.1:4318`; контрольный спан из контейнера (`abop.probe`, trace_id `0123456789abcdef`) найден в Tempo: `GET /api/traces/0123456789abcdef0000000000000000` вернул span с `abop.trace_id=0123456789abcdef` — цепочка webapi → OTLP/HTTP → Tempo работает. Реальные трейсы прогонов — после первого прогона. Grafana подхватывает новый datasource `Tempo` при рестарте (`docker restart abop-grafana`).

- 2026-12-06 — P1-7 «OTel-спаны gen_ai» закрыт ядром: три типа спанов — `abop.run` (ход: агент, отдел, триггер, итог `abop.cost_rub_total`/`abop.tokens_total` из `RunMetrics.cost`), `gen_ai.chat` (инференс: модель, провайдер, токены, `abop.cost_rub` через `pricing.cost_rub`), `abop.tool` (исход `ok/dry_run/blocked/denied/error`). Стек — **без SDK**: OTLP/HTTP JSON собирается `server/otel.py` (как метрики Prometheus — hand-rolled), отправка фоновой очередью с батчем и таймаутом, ошибка экспорта не роняет прогон. TraceId OTel = лог-`trace_id` (16 hex) + 16 нулей; атрибут `abop.trace_id` хранит короткий — один ключ сшивает Loki и Tempo, ссылка «OpenTelemetry» в рейле делает то же дополнение. Tempo добавлен в оба стека: профиль `obs` (`deploy/`) и прод (`ops/docker-compose.observability.yml`, OTLP на `127.0.0.1:4318`), datasource `Tempo` провижинится. Отклонено: `opentelemetry-sdk` (новая зависимость + пересборка образа ради того, что тут — 200 строк), отдельный OTel Collector (Tempo принимает OTLP сам), спаны только в Loki (нет waterfall и TraceQL). Ограничение честное: `chat_stream` не спанится — SSE не отдаёт usage, стоимость по нему не посчитать.
 (слово владельца «деплой»): `7b1572d` в `main`, `_deploy.tar` из `HEAD` → server-1 → `ops/deploy-webapi.sh`, том `abop_ape` сохранён, `health-ok`. Живая проверка: `/api/health` 200; `GET /api/billing/export.csv` → **401** (ручка зарегистрирована и закрыта уровнем manager+); `md5sum /opt/abop/webapp/index.html` = `c482464c3233076753dbe2fd63612c65` — совпадает с блобом коммита (бандл с кнопкой FinOps развёрнут). Поиск кириллицы по тексту главной не показателен: компоненты бандла лежат gzip+base64.

- 2026-12-06 — P1-5 «FinOps-экспорт» закрыт: `GET /api/billing/export.csv` считает отчёт из **`RunMetrics.cost` прогонов за период**, а не из метрики `abop_run_cost_rub_total`: метрика хранит сумму с начала жизни процесса и не знает разреза по агенту/отделу. Разрезы — отдел (ABAC), агент, провайдер (ключ из реестра `llm_providers`), модель + строка «итого», сумма строк обязана сходиться с итогом. Формат — UTF-8 **BOM + `;`**: русский Excel иначе ломает кириллицу и колонки. Права — `manager+` (скачивание — действие), видимость — ABAC: не-вендор получает только свой отдел. Отклонено: отчёт из Prometheus (нет истории после рестарта и разрезов), XLSX (тянет зависимость ради формата), выгрузка без периода (CFO нужен месяц). Экран — «Настройки → Биллинг → Скачать CSV».

- 2026-12-06 — P1-4 ВЫКАЧЕН на прод (слово владельца «гит пуш и деплой на прод»): `e1b58cb` запушен в `main`, `_deploy.tar` из `HEAD` → server-1 → `ops/deploy-webapi.sh`, том `abop_ape` сохранён, `health-ok`. Живая проверка: `/api/health` 200; `/scim/v2/ServiceProviderConfig` → **503** (SCIM выключен до `SCIM_TOKEN` — честный отказ, поверхность не открыта); `/api/admin/users` → 401 (закрыто); бандл главной содержит форму «Завести пользователя». Включение SCIM = задать `SCIM_TOKEN` в `/opt/abop/.env` и направить IdP на `/scim/v2`.

- 2026-12-06 — P1-4 «SCIM + enterprise-админка» закрыт ядром: SCIM 2.0 (`/scim/v2/*`) поверх **Keycloak Admin REST** — своей базы учёток ABOP не заводит, Keycloak остаётся единственным источником личности. **Группа = уровень роли** (`analyst/manager/support/admin`): IdP только меняет членство, `POST/DELETE /Groups` → 501/403, потому что новая роль из IdP всё равно не открыла бы гейты кода (`rbac_map`). Отдел — enterprise-расширение `urn:…:enterprise:2.0:User.department` → атрибут Keycloak `department` (та же ABAC-область, что в JWT). `externalId` хранится атрибутом. Авторизация IdP — Bearer `SCIM_TOKEN` (несколько через запятую для ротации). Онбординг до подключения IdP — `POST/PATCH /api/admin/users` (только `admin`, аудит). Отклонено: отдельный SCIM-стор в ABOP (вторая база учёток), плагин SCIM-for-Keycloak (внешняя зависимость ради 5 ручек), создание ролей из IdP (расходится с гейтами кода). Сторож — `tests/test_scim.py`.

- 2026-12-06 — P1-3 «однокомандная упаковка» закрыт ядром на **Docker Compose**, Helm отложен (решение в работе по бэклогу): кластера Kubernetes нет ни на проде, ни у заказчика — непроверенный чарт хуже отсутствующего, а приёмка «стенд поднимается одной процедурой» закрывается `deploy/docker-compose.yml` + `deploy/README.md`. Обязательных env — **два** (`PG_PASSWORD`, `ROUTEAI_API_KEY`), `POSTGRES_DSN` собирается из пароля; профили `auth`/`obs`/`bus` включаются явно, порты по умолчанию только на 127.0.0.1. Том `abop_ape` назван явно, чтобы пересоздание стека не теряло Data Plane. Сторож — `tests/test_deploy_package.py`.

- 2026-12-06 — P1-2 и ссылки Loki/OpenTelemetry ВЫКАЧЕНЫ на прод (слово владельца «сам коммить и тег десктопа + провер обновление десктопа по пути А»): `_deploy.tar` из `195522f` → server-1 → `ops/deploy-webapi.sh`, том `abop_ape` сохранён, `health-ok`. Живая проверка: `/api/health` 200; `/desktop-ui-bundle` содержит маркер P0-5 (свежий `desktop/ui` — путь А работает без пересборки .exe); главная веба содержит `explore?orgId=1` (ссылки Loki и OTel в рейле «наблюдаемость»). Релиз десктопа `v1.0.60` собран CI по тегу `desktop-v1.0.60` (Windows, 3m30s, success). macOS — не собирался (Windows-only тег).

- 2026-12-06 — P1-2 Resume закрыт в коде: eligibility (нет HITL/живых братьев/чужих Dispatch) проверяется в рантайме перед взятием готовых частей; своя текущая попытка Dispatch исключается; точка паузы пишется и при таймауте/сбое воркера (`run_queue.fail`), а не только по протухшему heartbeat. Прогоны по триггерам теперь идут **через очередь заданий** (приоритет 7 «отдел»), а не прямым вызовом исполнителя — только так они переживают рестарт webapi и получают resume-счёт. В цепочках части ключуются `job_id#шаг`: параллельные ветви одного задания больше не затирают кэш друг друга. Отклонено: флаг «включить resume» — поведение default-on, как и было в ADR-096; прямой вызов триггеров (теряет прогон вместе с процессом).

- 2026-12-06 — Секреты коннектора server-2 идут в OpenBao по **обратному SSH-туннелю** server-1 → server-2 (слово владельца в ответ на выбор «SSH-туннель / TLS-листенер / оставить env»). На server-2 открывается только `127.0.0.1:8200`; коннектор живёт с `--network host`, наружу OpenBao не смотрит. Отклонено: второй TLS-листенер на доступном снаружи адресе (шире поверхность, нужен сертификат) и сохранение секретов в env (продолжает расходиться с «источник правды — менеджер»). Токен коннектора — отдельная policy `connector`, только read на `secret/data/abop/connectors`.

- 2026-12-05 — P0 (кроме P0-3) ВЫКАЧЕН на прод (слово владельца «разворачивай»): пересборка `abop-webapi` из рабочего дерева (коммит `eff0f6d` сделан сразу после выкатки, код тот же), `health-ok`, том `abop_ape` сохранён. Живая проверка: `/api/health` 200; `/api/admin/secrets`, `/api/runs/jobs/{id}/explain`, `/api/runs/{id}/explain` — 401 (есть, закрыты); в контейнере `run_queue.FENCING=True`, `sandbox.ENABLED=True`, `secrets.здоровье→db/готов`; `.env` прода уже содержал `ABOP_DISPATCH_FENCING=1` и `ABOP_SANDBOX=1`. Коннектор на server-2 пересобран из `/tmp` (каталог `/opt/abop-connector/src` root-only, у `slava` нет sudo) и пересоздан через `ops/recreate-connector.sh` (env живого контейнера — во временный файл 600, удаляется trap'ом): `healthz-ok`, подписан на 18 топиков команд. Vault НЕ включался: `ABOP_SECRETS_BACKEND`/`VAULT_*` в проде не заданы, поведение секретов осталось `db` до решения владельца.

- 2026-12-05 — Взят весь P0, КРОМЕ P0-3 (слово владельца «фронт пока в сторону, начинаем с бека — делаем всё кроме P0-3»): P0-1 фенсинг и P0-2 песочница переведены в default-on, P0-4 — внешний менеджер секретов (Vault KV v2, в PG только ссылка `vault:`), P0-5 — объяснение прогона двумя ручками (`/api/runs/jobs/{id}/explain`, `/api/runs/{id}/explain`). P0-3 (bus factor) отложен как организационный. Фронтовые экраны отделов не трогались.

- 2026-12-05 — Перенос дизайна Archestra → веб/десктоп ОТЛОЖЕН (слово владельца «нет дизайн не меняем пока, возвращаемся к бэклогу»): сравнительный разбор и оба кликабельных мокапа остаются готовыми (`docs/DESIGN_TRANSFER_2026-12-05.md`, `_deck_tmp/mockup_web_v2.html`, `mockup_desktop_v2.html`), разбор Archestra не коммитится. Приоритет — продуктовый бэклог, начиная с P0.

- 2026-12-05 — Основной профиль ABOP ПЕРЕКЛЮЧЁН на DeepSeek (выбор владельца «переключить + UI»): провайдер `https://api.deepseek.com` уже был в реестре и здоров (`/models` 200: deepseek-flash, deepseek-v4-pro; прямой chat 200), но прогоны агентов и чат идут `profile="standard"` (`server/runner.py:889`), а в «Настройках → Модели» строки standard не было — выбрать DeepSeek было негде. Пишем `modelCfg.standard = deepseek-v4-pro` (каскад: DeepSeek первым, локальный Qwen вторым), в UI добавляем строку «Основной профиль — прогоны агентов и чат». Отвергнуто: оставить local Qwen первым (владелец хочет DeepSeek) и кнопка «сделать основным» — `defaultProfile` сервером не читается, декоративна.

- 2026-12-05 — Экран «Менеджмент» переведён на ЖИВОЙ эндпоинт и ВЫКАЧЕН (слово владельца «выкатывай менеджмент»): `GET /api/departments/{fid}/screen` отдаёт ИКА, поручения из `dept_tasks`, черновики писем из очереди HITL, роли семьи × агентов и связи из `systems_store` (ABAC семьи). Блоки без источника не выдумываются — сервер называет их в `не_подключено` (трекер/OpenProject, календарь, портфель, справка); экран при отказе API честно говорит «на экране образец». Отправка письма — только после превью черновика (`GET /api/hitl/{id}` → `approve`), не выстрелом вслепую. Тесты 47 зелёных (5 новых).

- 2026-12-03 — 36 pending-заявок HITL audit (25–28.11, агент audit1c-holding-2026.v13: 30 «Задача Redmine», 4 «Отчёт → почта главбуху», 2 «рейтинг») ЗАКРЫТЫ ПАКЕТОМ по выбору владельца: state=rejected, причина «агент v13 устарел (текущая v100), находки живут в реестре "Решения"». Отвергнуто исполнение: внешние действия по данным 5–8-дневной давности (почта главбуху). Проверка: audit 0 pending (117 approved / 81 rejected). APR-fc67a280 (правка ростера audit) не тронута — истечёт сама 04.12 07:45 либо решается владельцем в UI.

- 2026-12-03 — Экран отдела «Менеджмент» ВЫКАЧЕН (ef265ff, слово владельца «выкатывай»): deploy-webapi.sh health-ok; живьём проверено — `/verstak/otdel.html` 200 (раскладка из реестра), `blocks.json` отдаёт 9 новых блоков, `render.js` — сборщики (ветки_решения, полоса_отдела), `blocks.css` — стили отдела. Дальше: живые эндпоинты данных отдела (ИКА, трекер, почта) и те же экраны для остальных пяти отделов.

- 2026-12-03 — «Менеджмент» ПЕРЕНЕСЁН из мокапа в реестр (директива «стартуй с менеджмента»): 9 блоков в blocks.json/render.js/blocks.css — 8 кандидатов мокапа + новый `ветки_решения` (обе ветки бинарного вопроса гейта; переиспользует существующие сборщики кнопок, ветка без класса лестницы НЕ рисуется — guard в render.js). Рабочий экран `webapp/verstak/otdel.html` собирается раскладкой из реестра (разметкой блоки не рисуются), инлайны мокапа → именованные классы, списочные блоки с `почему_пусто`, ИКА только в полосе отдела. Данные — образец серверной формы (замена на живой эндпоинт не меняет раскладку); тесты верстака 62 зелёных (+3 сторожа). Выкатка на прод — по слову владельца.

- 2026-12-03 — Полировка верстака ВЫКАЧЕНА (098d027, слово владельца «выкатывай полировку»): deploy-webapi.sh health-ok; проверено на живом — `/verstak/fonts.css` и `fonts/*.woff2` 200 (гарнитуры локально, упоминаний Google Fonts в страницах 0), тулбар реестра и ghost/`--vk-accent-fill` в отдаваемом CSS на месте. Дальше по плану: перенос 8 блоков мокапа «Менеджмент» в blocks.json/render.js (чек-лист готовности — пустые состояния `почему_пусто`, инлайны → именованные классы), затем экраны остальных отделов.

- 2026-12-03 — Полировка UI/UX верстака применена (директива владельца «запускаем полировку»; три параллельных аудита: образцовый экран, клиенты+мокап, WCAG-контрасты). КРИТИЧНОЕ: ссылка Google Fonts была склеена из трёх URL и отбивалась целиком — пара Manrope/IBM Plex Mono не грузилась вовсе; шрифты перенесены ЛОКАЛЬНО (webapp/verstak/fonts.css + fonts/, woff2 из бандла десктопа) + сторож-тест. Реестр клиентов переведён с карт ~100px на строки в одной панели (полоса состояния слева, поиск/фильтр/счётчик, «читаю реестр…» до ответа, счётчик «N из M»); выключенность — приглушённым текстом, не opacity (глушила кнопки до 2.5:1). Кнопки: общие :disabled/:active/переходы; «Включить/Выключить» переклассифицированы b-calc→b-do ghost (обратимое «внутри», не расчёт); ghost-вариант b-do для строковых действий; заливка b-do — новый токен --vk-accent-fill #6d28d9 (белым по #8b5cf6 было 4.23:1, ниже AA); hover темнеет, как btn-primary. Семантика пере-снята с текстовых ролей десктопа: --vk-bad #fca5a5, --vk-ok #6ee7b7 (светлая ok #065f46). Панель плоская (живая .card: каскад theme.css:909 снимает градиент/тень, радиус 12). Стадии: пройденная гаснет, текущая — полоса акцента; пустые находки говорят словами; th scope, role=list/status, aria-live. Мокап «Менеджмент»: убран дубль ИКА и счётчиков, гейт получил вторую ветку («Держать 29.12»), роли — ghost-кожа с точкой вместо ▶, поручения не ломаются <860px, портфель обёрнут панелью. Новые токены: --vk-accent-fill, --vk-paper-accent (акцент на листе; прежний рамочный в светлой = 1.41:1 — невидим), --vk-t-h3/plus/name; сняты мёртвые --vk-ring/--vk-panel-grad. Тесты верстака 47 зелёных (+2 сторожа: необъявленные var(--vk-*) в страницах, внешние шрифты). Выкатка полировки — по слову владельца.

- 2026-12-03 — Синхронизированный верстак ВЫКАЧЕН (ae1d1e0): deploy-webapi.sh health-ok, `/verstak/tokens.css` и `/verstak/blocks.css` отдают новые значения (Manrope, стеклянные панели), index/clients — 200. Запущена полировка UI/UX живых экранов верстака тремя параллельными агентами (образцовый экран / клиенты+мокап / доступность и контраст); правки — после разбора находок, выкатка полировки — по слову владельца.

- 2026-12-03 — Мокап «Менеджмент» УТВЕРЖДЁН как стартовый набор (слово владельца: «мокап утверждён как стартовый набор; выкатываем верстак и запускаем полировку по UI/UX»). Стартовый набор = 8 блоков-кандидатов (полоса_отдела, тулбар_отдела, утро_отдела, реестр_поручений, график_вех, карточки_портфеля, очередь_писем, связи_отдела) с ядром «реестр поручений»; перенос в blocks.json/render.js — после полировки UI/UX, не раньше. Синхронизированный верстак (4a6bd3e) выкатывается на прод; полировка идёт на живых экранах верстака в этой же дизайн-системе.
- 2026-12-03 — Синхронизация дизайн-системы верстака с десктопной (слово владельца: «синхронизируй дизайн-систему на верстаке с десктопной, чтобы потом не было расхождений»; итог разбора двух мокапов: структура первого + дизайн второго). Десктоп — ЭТАЛОН ВИДА, верстак — тот же вид в веб-слое: значения `--vk-*` в `webapp/verstak/tokens.css` сняты с `desktop/ui/core/theme.css` (обе темы: поверхности #060a12/#101726/#16203a, чернила, акцент #8b5cf6, пара Manrope + IBM Plex Mono — Golos/PT Sans Narrow выведены из употребления, плотность 12.5/28, радиусы 9/11, кромка света + градиент панелей). `blocks.css`: панель собирается как .card, гейт — тон «ждёт» (warn-подложка+рамка, не dashed), b-do — заливка акцентом (btn-primary), b-calc — стекло с внутренним контуром, b-irr — штриховка btn-fuse; семантика лестницы не менялась. Лист бумаги и namespace --vk- не тронуты; тесты верстака (39) зелёные. Эталон правки — STYLE_APP.md (дополнен разделом о синхронизации). Итоговый мокап «Менеджмент» — `_deck_tmp/mokap_menedzhment.html` (структура v1, кожа десктопа), `_deck_tmp/mokap_menedzhment_ui.html` — отладочная версия на живых классах desktop/ui. Выкатка на прод — по слову владельца.
- 2026-12-03 — Экраны сборки отделов (директива владельца: «пройтись по экранам отделов и разработать для каждого отдела отдельные экраны сборки, начнём с Менеджмент»; уточнение в работе: «экран должен отражать логику работы менеджера и отдела, а не дублировать другие экраны»): мокап `_deck_tmp/mokap_menedzhment.html` на РЕАЛЬНЫХ примитивах/токенах Верстака (webapp/verstak, без цветовых литералов). Ядро экрана «Менеджмент» — РЕЕСТР ПОРУЧЕНИЙ (единица работы менеджера — обязательство: разговор → поручение → трекер → исполнение → отчёт), вокруг — «сегодня» (встречи/протоколы/дайджест), график вех с одним гейтом, письма наружу, портфель, связи отдела. Отвергнуто: калька расчётных экранов (стадии прогона, плитки находок, паспорт расчёта) — это логика «Сверки»/«Прогонов». Новые блоки-кандидаты для blocks.json: полоса_отдела, тулбар_отдела, утро_отдела, реестр_поручений, график_вех, карточки_портфеля, очередь_писем, связи_отдела. Дальше: разбор мокапа владельцем → те же экраны для остальных отделов.
- 2026-12-03 — Автохилл пропуска моста «роль не объявлена в ростере своей семьи» (вопрос владельца «правила автоматизации и автохилла?»): правка не графа, а РОСТЕРА отдела — навыки объявляемой роли = навыки живого графа агента (машинный факт: граф прошёл врата); копию похожей чужой роли не берём («как у соседа» — суждение методолога). Применение — через HITL kind=instruction (заявка_тип=«ростер»), молча не применяем: состав отдела — решение методолога (ADR-084). Применить = families_store.save (реестр сильнее сида кода, агент и его версия не тронуты, семья уходит в ручной режим состава). Тупик «правка не строится» исчез: следующая сверка видит объявленную роль. Выкачено 3c61097 (health-ok, сюита 3091): живой прогон моста превратил пропуск audit1c-holding-2026.v13 в правку ins-0b388602c5 (auditor-1c = 7 навыков audit1c-* из графа), HITL APR-fc67a280 ждёт подтверждения.
- 2026-12-03 — Крон моста методолог→супервайзер (слово владельца «крон моста ставь», после живой проверки «Решений»): `scripts/methodology_bridge.py` — путь патруля (`docker exec`, мимо HTTP/auth): `методолог_агент` → `мост(actor=крон)` → запись audit «methodology.bridge» + снимок `methodology_bridge` в Data Plane; расписание `30 6 * * *`, лог `/tmp/bridge.log`. Патруль `0 6 * * *` остаётся: он пишет снимок заявок для чипа пульта, мост его не дублирует (в его итоге заявок нет). Отвергнуто: заменить крон патруля мостом. Выкачено 3fe78b1 (health-ok, сюита 3088); контрольный прогон: 0 правок, единственный «назначение» пропущен честно — роль auditor-1c не в ростере кода (долг методолога).
- 2026-12-02 — Мост методолог→супервайзер (саморекурсия, шаги 5–8) реализован: `POST /api/methodology/bridge` гонит патруль, заявки «назначение» становятся правками инструкций агентов (`server/instruction.py`: дифф из вердикта аудита назначения — warn добавляет недостающие навыки, crit приводит граф к роли; HITL-заявка kind=instruction; применение = новая версия через врата назначения, прежняя в Лимб; guard: две применённые правки без роста ИКА → правка-эскалация). Ответ на заявку в `/api/approvals/{aid}/answer` для kind=instruction теперь действие. Заявки методологии/качества/способов инструкций не меняют — машинного перевода в граф нет, LLM-свобода методолога = v2. Тесты tests/test_instruction_bridge.py (7). Выкачено 02.12 (health-ok, бандл 1164f898d723): живой прогон моста — патруль 32 заявки, созданы 2 правки (audit1c v99 +5 навыков роли, fin-analyst v1 +2), одна пропущена честно (роль auditor-1c не в ростере), 2 HITL-заявки kind=instruction; применение — за человеком.
- 2026-12-02 — Кнопка «Открыть» PDF (репорт Димы): код-цепочка кнопка→openFile→IPC→shell.openPath на проде уже целая (b505e28), бандл прода = кэш моего сайдкара (669eaa283f44); вероятная причина у Димы — старый кэш бандла сайдкара (правки доезжают только после перезапуска приложения/клика по баннеру «обновить интерфейс»). Дополнительно закрыт последний мёртвый путь: IPC-invoke без таймаута → race 6 с (desktop/ui/core/app.js `_ipcС`), зависший обработчик больше не выглядит неподключённой кнопкой.

- 2026-12-02 — Релиз 1.0.58: владелец разово делегировал тег («тег ставь сам и пуш») — бамп двух мест версии (desktop/package.json + sidecar/config.py APP_VERSION), пуш main (10 коммитов), тег `desktop-v1.0.58`, CI зелёный (windows 4m1s), релиз `v1.0.58` опубликован (Setup.exe 175 МБ + blockmap + latest.yml — канал electron-updater). Правило «тег релиза — только владелец» действует для следующих релизов без изменений.
- 2026-12-02 — Сверка двух актов ПО ВЛОЖЕНИЯМ ЧАТА — разовый путь, минующий слот «Чьи данные считаем?» (директива владельца: «кидает два акта в чат, говорит „проведи сверку“, агент разовый, ответ в чате»). Новый навык `sverka-acts` (вход `from: context` — файлы уже в прогоне блоком «ПРИЛОЖЕННЫЕ ДОКУМЕНТЫ», слотов нет), агент-черновик сидом `scripts/seed_sverka_acts.py` (audit_id `sverka-acts-2026`, семья finance, роль svershik-acts; граф: навык A1 → out `chat` — локальный канал, без egress), бланк `reports/sverka-acts.html`. Подбор видит вложения: имена файлов уходят в /orchestrate и /match (`задачаСВложениями`), чтобы агент вложений опережал «Сверщика расхождений» (диагностику 1С). Диагностика по клиенту не убрана — это другой путь (sverka-report). Отвергнуто: убирать слот у sverka-report.
- 2026-12-02 — Шторка тулов не запирается таймаутом (репорт 1.0.57 «инструменты не подгружаются»): сбой `/api/modules/chat/abop-tools` (воркер голодал 30 с) оставлял текст ошибки без кнопок. Теперь последняя живая копия каталога (`_tlCache`) остаётся на экране с пометкой, из тупика выводит «Повторить»/«Обновить каталог»; в кэш пишется только успех.
- 2026-12-02 — Очередь HITL (чат + «Решения») режется рабочим местом (ADR-99): отдел из доступа, у админа с полным рейлом — «форма отдела» из шапки (ape_dept_sel, переживает перезапуск); пустое место = все цепочки (руководитель/дежурный), «все отделы» в полосе возвращает полный список. Отвергнуто: убрать полосу из чата совсем — против идеологии HITL (репорт Димы 02.12: полэкрана чужих заявок у админа).
- 2026-12-02 — Аудит «Решений» (просьба владельца «разобраться с кашей, одним заходом»): контракт чисел = «что получишь по клику» — чипы/плитки/счётчик вкладки показывают ЖДУЩИХ решения («найдено»), полное «открытых» остаётся для пульта отдела; принадлежность отдела — поле «отдел» в записи находки (пишет run_exec из family агента, следующий прогон не стирает), фолбэк «прогон» сохранён; фирмы в разрезах по «организация ИЛИ проект»; pollHitl ядра считает место, как полоса чата. Коммит 89c8633, сюита 3088 passed.
- 2026-12-02 — Выкатка 88e67bd (health-ok) + бэкфилл по слову «бекфилль»: 94 ждущие находки получили «отдел» по следу самой записи (28 — семья прогона, 66 — семья агента: management 66, finance 28); 196 МАЙ ДЕНТАЛ без следа оставлены без отдела сознательно — угаданная принадлежность хуже слепого фильтра, их видит место «все отделы». Провенанс записей `backfill:отдел-02.12`, состояния/решения не тронуты. Контроль: 290 ждут = ждут_всего разрезов, хвост бэкфилла пуст.
- 2026-12-02 — `/api/resolve/{entity}` принимает кириллические сущности: чистка `[a-zA-Z0-9_\-]` стирала «клиент» (слот сверки) в пустоту → 422 «нужна сущность» → карточка сбоя вместо списка клиентов. Теперь `[^\w\-]` (unicode); слэши/пробелы по-прежнему вычищаются.
- 2026-12-01 — Песочница `sandbox_python` на проде — через HTTP-раннер (ADR-090): API без docker-сокета, раннер слушает 127.0.0.1:8790, исполнение в образе `abop-sandbox` (--network none, лимиты). Отвергнуто: docker-сокет в API-контейнере (лишняя RCE-поверхность). Раннер доведён до живого состояния (точка входа uvicorn, deploy-скрипт) — до этого контейнер молча выходил.
- 2026-12-01 — Раннер — ЕДИНЫЙ исполнитель контейнеров (ADR-101): тулы отделов (были мертвы на проде — docker-CLI из процесса API без сокета) переведены на POST /run раннера; файлы контрактом base64 (вход — аргументом, выход — /work/out); образ только из записи реестра `тул`, модель образ не выбирает. Отвергнуто: запуск произвольного образа из args модели.
- 2026-12-01 — Срез 2 механики тулов (ADR-101): одно ядро исполнения `skill_tools.run_tool` для всех; тулы отделов видны фасаду (search_tools) и наружу через MCP (`dept_tools`/`dept_tool_run`/`artifact_get`) под теми же Bearer+analyst+ABAC отдела. Файлы результатов — записи сущности `артефакт` в Data Plane (в наблюдении id, байты — GET /api/artifacts/{id}); base64 в контексте больше не ездит. Отвергнуто: второй путь исполнения для внешних агентов и байты в наблюдении (не переживают лимиты).
- 2026-12-01 — Деплой среза 2 + фиксов репетиции одним образом (решение владельца): пересборка abop-webapi доставляет механику тулов/артефактов/MCP и багфиксы апдейтера/отчётов; сид Елены перезапускается с самоверификацией 6/6. Отвергнуто: раскатывать по частям (две пересборки вместо одной без выигрыша).
- 2026-12-01 — Контракт тулов каталога: входные файлы раннер кладёт в /work, в stdin их НЕТ — тул сканирует /work (грабля: тул ждал `файлы` из stdin и молча возвращал пустоту); сборщик выходных файлов ходит и в подпапки out/ (распаковка отдаёт байты, не только имена); пустой файл — законный артефакт (b64 "" ≠ None «превысил кап»). Отвергнуто: дублировать base64 в stdin.
- 2026-12-01 — Тулы из чата (срез 2 UI): GET /api/tools + POST /api/tools/{id}/run — ядро то же (найти → вызвать_эфемерно → артефакты), уровней не вводим (доступ = отдел из JWT, как у чтений Data Plane; квоты — срез 3); сайдкар пробрасывает (tools/tool_run/artifact_file → «Загрузки»), шторка «Инструменты» запускает тулы карточками (Путь А). Каталог: 4 образа abop-toolbox-{science,ocr,arch,docs}:1 + сид scripts/seed_tools.py.
- 2026-12-01 — Срез 3 (ADR-101): сессии песочницы sandbox_open/exec/close — /work живёт между шагами (том на раннере / папка локально), TTL скользящий, два жнеца (API — урожай в артефакты, раннер — жатва на диск 7 дней + чистка томов), квоты — слоты ABOP_SANDBOX_PARALLEL=4 на все исполнения + лимиты сессий (отдел 4 / установка 16 / раннер 64); имена файлов с «..» отклоняются (раннер писал их на свой диск). MCP и чат сессий не получили (агентная фича; наружу — по спросу). Отвергнуто: персистентный контейнер на сессию (ждать docker exec × 1000 сессий) и врать «нет обновлений» вместо честных отказов квот.
- 2026-12-01 — Релиз 1.0.55 с маками (решение владельца «лепи тег сам»): desktop-v1.0.55 + workflow mac=true/publish=true — win + arm64 + x64 (dmg+zip) + склеенный latest-mac.yml; mac-канал авто-обновления ожил (1.0.53/54 его выключили). Сайдкар-ручки /abop-tools доезжают этим же релизом.
- 2026-12-01 — Срез 4 (решения владельца, все три пункта): (1) секреты тулов — файл-хранилище у раннера (`/opt/abop-runner-secrets/`, root:600, монтируется read-only), API передаёт только имена из записи тулa, раннер кладёт значения в env контейнера через `--env-file` (мимо argv/ps/журнала/модели; файла нет = отказ fail-closed); (2) сеть — per-call squid в изолированной сети abop-egress, домены только из записи тулa, прямой egress режется в DOCKER-USER; `сеть:true` без доменов = отказ, полный доступ остаётся осознанным исключением `сеть:"bridge"` для внутренних образов; (3) CPU-сек — честный учёт по cgroup v2 (`cpu.stat` нитью-наблюдателем, пока контейнер жив), поле `цпу_сек` в наблюдении, бюджет на прогон (отказ данными при исчерпании, текущий вызов не прерывается). Отвергнуто: секреты через PG/Keycloak (лишний путь через процесс API), общий allowlist всех тулов одним squid (расширяет периметр сверх записи), прерывание по CPU (нужен runc-уровень).
- 2026-12-01 — Шторка «Инструменты»: «Internal Server Error» в каталоге ABOP лечится на сайдкаре — любая ошибка ABOP (вход/сеть) отдаётся данными с внятным текстом, а не FastAPI-500; каталог рендерится чипами (как экспорт-чипы) с прокруткой при разрастании, а не карточками-строками. Владелец: «у нас уже есть нормальная вкладка Инструменты — новые добавлять туда же».
- 2026-12-01 — Живая проверка egress среза 4 вскрыла две грабли squid (обе в сторожах тестов): кавычки у `acl dstdomain` squid читает как путь к файлу-списку — ACL пустел и 403 всем (фикс: домены без кавычек, инъекция исключена РЕ_ДОМЕН); docker отдаёт контейнеру default gw последней подключённой user-defined сети — squid вышел бы src из egress-подсети, которую сам же DOCKER-USER режет (фикс: после connect раннер возвращает default через gw default bridge, `--cap-add NET_ADMIN` — маршрут в netns контейнера, до хоста прав нет). Отвергнуто: ACCEPT по IP squid в DOCKER-USER (раннер в контейнере, iptables недоступны) и squid в host-сети (порт-коллизии параллельных вызовов).
- 2026-12-01 — Релиз 1.0.56 (тег desktop-v1.0.56 на e3b07b0, версия поднята ДО тега — грабля первого отменённого run): win + mac arm64/x64 (dmg+zip) + latest-mac.yml, все 12 активов, run 46737115997 зелёный; публикует фикс «Internal Server Error» каталога тулов (ошибки ABOP данными сайдкара) и чипы каталога с прокруткой.
- 2026-12-02 — Откат чипов каталога тулов (решение владельца «сделай новые инструменты визуально как старые»): тулы ABOP в шторке рендерятся теми же карточками, что фиксированные инструменты (иконка по id из сида, незнакомым — шестерёнка, кнопка «Запустить»); `.tl-chips/.tl-chip/.tl-card` убраны из CSS как мёртвые. Доехало Путём А (7279b36), версии не требует.
- 2026-12-02 — Шторка тулов: заголовок-подсекция «ИНСТРУМЕНТЫ ABOP» убран (владелец: «всё под Инструментами»), дубль OCR разрешён — тул «ocr-скан» скрыт из каталога шторки, единственная точка для человека = карточка «Распознать» (вход в модуль конвейера первички; тул остаётся агентам в реестре). Доехало Путём А.
- 2026-12-02 — Баннер состояния модели (№1 очереди §9): полоса оболочки молчит, пока модель здорова; говорит только когда ухудшилось — свой бокс не отвечает (следующий вызов уйдёт в откат), свежий откат каскада (<30 мин), GPU-кредит <4 ч. Источник — готовый `/api/llm/status` (26.09) через новый прокси сайдкара `/api/llm-status` (отказ — данными). UI на проду Путём А; сайдкар-роут ждёт ближайшего релиза десктопа — до него полоса честно спит (404 → скрыта). Сторож tests/test_desktop_model_banner.py.
- 2026-12-02 — Приоритетные классы очереди + лимиты отделам (№4 очереди §9): лестница классов фиксирована `PRIORITY_CLASSES` (1 интерактив / 3 hitl / 5 ручной / 7 отдел), произвольный int из запроса — 400; постановщики разведены по классам (HITL-продолжение 3, групповая ветка и супервайзер отдела 7). Лимит `ABOP_FAMILY_CONCURRENT=4` на семью в claim (PG + mem), задания без семьи (цепочки) не считаются. Колонка `run_jobs.family` (миграция ADD COLUMN IF NOT EXISTS). Отвергнуто: нормализация чужого int в ближайший класс (тихая подмена политики). Тесты tests/test_run_queue_classes.py (6), полный прогон 3028 passed.
- 2026-12-02 — Каталог 7 тулов (+3 по приоритету владельца «начинай»): «таблицы-сводка» (декларативная группировка/меры duckdb — ступень ниже «Расчёта Python», без кода от модели), «веб-запрос» (httpx к доменам записи — единственный тул с сетью, периметр у раннера ADR-102), «pdf-таблицы» (pdfplumber по текстовому слою, скан честно «пусто» → это OCR-тул). Сырой SQL в фильтре сводки запрещён (без скобок/;) — контракт декларативности. Отвергнуто: парсер произвольных WHERE и OCR-угадывание в pdf-туле.
- 2026-12-02 — Директива владельца: полный аудит десктоп- и веб-версий (код, функции, дизайн, вычистка мусорного кода) инструментом deslop-please (github.com/deterministic-machines/deslop-please) + собственное ревью по модулям. До конца аудита бэклог §9 не двигаем.
- 2026-12-02 — Вид отчёта в карточке прогона — по умолчанию «авто · форма прогона» (репорт Димы 01.12): пустой template даёт серверу сшить бланк навыков прогона (`_template_for_run`), первый шаблон списка молча подставлял ADR-форму. Отвергнуто: сортировка списка шаблонов (правильный вид зависит от прогона, а не от порядка списка). Печать отчётов (журнал, пульт) — скрытый iframe (`desktop/ui/core/print.js`), не window.open: оболочка блокирует всплывающие. Прод: бандл dc79ed1ba0cd, коммит 3b4538a.
- 2026-12-02 — Аудит deslop-please выполнен (docs/AUDIT_2026-12-02.md, коммит e116ba2): три module-cycle + tangle закрыты, CSS/JS-мусор вычищен, долг принят в `.deslop-please.allow`. Инструмент принят в регламент (линтер структурный, без LLM; бинарник musl на server-1 `/tmp/deslop/`). РАСКАТАНО по слову владельца: полный набор 3035 зелёный → deploy-webapi.sh (health-ok), бандл fbd1919d508c, в образе закреплены и патчи 3b4538a. Хвост tar-оверлея: удалённый файл не исчезает с /opt/abop сам — tool_facade.py снят руками перед пересборкой (при следующих удалениях помнить).
- 2026-12-02 — Авто-память прогона выкачена (598bfb7, health-ok, функция в контейнере проверена): удачный итог живого прогона сам ложится на блекборд отдела — по факту на навык (structured), автор «агент · навык», происхождение run_id; put_fact — upsert, повторный прогон уточняет, провалы и кэш-хиты не пишут. Явная кнопка «На доску» осталась. Заодно: инлайны черновика вложений вынесены классами (бюджет инлайнов под потолком), запись 1.0.58 добавлена в RELEASE_DISCIPLINE.md.
- 2026-12-02 — HITL-полоса чата сокращена и выкачена (8e6b3af, health-ok): «🛡 Требуют подтверждения · N», цифра жирной — голова гарантированно в одну строку даже с кнопками «все».
- 2026-12-02 — Направление владельца (саморекурсия, шаги 5–8 «Отделов агентов»): методолог работает автономно — даёт задачи оркестратору (супервайзеру) отдела, тот правит инструкции агентов заявкой через HITL. Сегодня есть: детерминированный патруль (шаг 6) и супервайзер (декомпозиция/подзадачи/проверка); пробел — мост «методолог→супервайзер» и рука «супервайзер→инструкция агента» (версия в agent_store с диффом, подтверждение человеком, guard осцилляции: две правки без роста ИКА — эскалация). Ночной фид 1С закрытия закоммичен (fe0517e).
- 2026-12-02 — Мост методолог→супервайзер реализован и выкачен по слову владельца «выкатывай» (бандл 1164f898d723, live-прогон: патруль 32 заявки → 2 правки, 2 HITL kind=instruction): `server/instruction.py` (стор правок, дифф назначений, guard осцилляции по ИКА, применить через врата назначения как новую версию агента), `methodology.мост()`, ручки `/api/methodology/bridge`, `/api/instruction/edits` + apply/deny, продолжение kind=instruction в approvals answer. v1 детерминированный: только заявки «назначение»; LLM-свобода методолога = v2 (по аналогии с ADR-083).
- 2026-12-02 — КОРЕНЬ «кнопка Открыть не работает» — CSS, не код: `#apeToasts{pointer-events:none}` (theme.css, a935268) терял возврат `auto` карточке при переименовании `.ape-toast`→`.toast` — кнопка в любом тосте была некликабельной во всех версиях UI. Доказано Electron-стендом elementFromPoint на живом кэше (клик уходил в BODY). Фикс 5671c3d (`#apeToasts .toast{pointer-events:auto}` + обрезка имени по обоим слэшам), выкачен по слову владельца: бандл a3b9ac3cf57c, кэш живого сайдкара синкнут сразу (1164f898d723→a3b9ac3cf57c), контрольный стенд на новом кэше — кнопка ловит клики. Окно подхватит само (полл раз в 10 мин → баннер «обновить интерфейс») либо перезапуском.
- 2026-12-02 — Первый живой цикл моста методолог→супервайзер ЗАВЕРШЁН человеком по слову «делай сейчас»: обе правки применены (`fin-analyst-2026.v2`, `audit1c-holding-2026.v100` deployed через врата назначения, прежние версии в Лимбе, заявки патруля закрыты approve, атрибуция «супервайзер · подтвердил: Михаил Соколенко»). Guard осцилляции теперь считает от этих двух применённых.
- 2026-12-02 — Релиз 1.0.59 по слову владельца («собери под мак ос под арм чип»): mac-канал лечится новой версией — 1.0.58 вышла Windows-only, окно долива 2 часа истекло. Кода десктопа нет: бамп в двух местах, финальные UI-фиксы дня и так едут «Путём А» и попадают в asar-фолбэк. Windows по тегу, macOS arm64 — dispatch mac=true/publish=true по тегу.

## 6н. Читающие коннекторы экрана отдела (ADR-104, 07.12)

Экран отдела (`/verstak/otdel.html?отдел=…`, `GET /api/departments/{fid}/screen`) умеет
читать внешние системы: **трекер Redmine** (открытые задачи проекта — сроки и просрочка в
реестре поручений и полосе), **OpenProject** (ближайшие вехи графика + портфель проектов
с дедлайнами), **почта Mailpit** (дайджест писем ящика отдела за сутки в «сегодня»).
Только GET, записи нет: действия по-прежнему через HITL и коннектор-воркер.

Адрес и имя ключа — из реестра систем (`systems_store`: карточки `redmine`,
`openproject`, `mailpit`). Значение ключа — лестницей, как у коннектор-воркера:
env webapi (сильнее, локальная отладка) → KV `abop/connectors` менеджера секретов
(прод: там уже лежат `REDMINE_API_KEY` и `OPENPROJECT_TOKEN`) → «нет ключа» словами.
На проде ничего добавлять не надо; новой установке без Vault — env в compose.

Привязка отдела к системам — профиль места (`коннекторы`, ADR-104), manager+:

```bash
curl -sk -X PUT -H "Authorization: Bearer <manager>" -H 'Content-Type: application/json' \
  -d '{"профиль":{"коннекторы":{"redmine":{"проект":"svod-battle"},
       "openproject":{"проект":"prj-2451"},"почта":{"ящик":"pm@demo.local"}}}}' \
  https://abop.local/api/families/management/workspace     # мусор → 422
```

**На проде 08.12 уже привязано** (management): `svod-battle` / `prj-2451` / `pm@demo.local` —
Redmine-проект обязан существовать (несуществующий идентификатор = лента молчит «HTTPStatusError»);
живые проекты стенда: `svod-battle` (48 открытых), `flow-demo`, `oddc-close`, `goyda`.

Нет конфига — секции, как раньше, честно висят в `не_подключено` (календаря в лентах
нет вообще: системы на стенде нет). ABAC двойной: маршрут экрана проверяет семью,
лента — scope системы (отдел вне scope не ходит в сеть). Отказ системы не валит экран:
секция получает причину словами (нет ключа / недоступна / вне области), трекер молчит —
заголовок реестра поручений «· трекер молчит». Кэш 30 с на (отдел, источник): рефреш
экрана не долбит чужой сервис.

**Витрина настроек (08.12):** PUT-ручка больше не единственный путь — экран отдела сам
носит строку «ленты» (что настроено, словами) и кнопку «настроить ленты» для manager+
(`права.ленты` в ответе экрана): диалог из трёх полей (redmine/openproject «проект»,
почта «ящик»), Esc/фон закрывают, сохранение шлёт профиль места целиком (как прочитан —
витрина меняет только `коннекторы`, остальное место возвращается тем же), все поля
пусты — лент нет, пустой профиль = полный рейл. Проверено DOM-дымом playwright.
Тесты: `tests/test_dept_feeds.py`.

## 6п. Спячка заданий (P2-1, 08.12)

Снятие задания в спячку — освобождение очереди без потери работы: статус `hibernated`
(queued → hibernated → queued). Снятое **не берётся воркером, не держит дедюп**, но видно
в «моих заданиях» и списке admin (список без фильтра статусов). Чекпоинт сохраняется,
resume-маркер пишется (`resume_store.сохранить`, note «гибернация»); готовые части и токен
подберёт исполнитель при следующем взятии (P1-2, `run_parts_store`).

**Eligibility на обоих переходах** (`resume_store.eligible`): нет active Dispatch (FR-5 —
даже свой текущий: снятие внешнее, живых попыток быть не должно), нет живых субагентов
группы, нет `awaiting_hitl`. Отказ несёт причины словами (`почему`), статус не меняется.
`run_queue.hibernate/wake` дополнительно отказывают для running/awaiting_hitl/финальных
статусов и проверяют владельца (автор или admin/support).

Ручки: `POST /api/runs/jobs/{id}/hibernate`, `POST /api/runs/jobs/{id}/resume` — ответ
`{снято|разбужено, статус, почему[]}`. Метрики: `abop_run_jobs_total{status=hibernated|woken}`.

Снятие гонку воркера переживает: UPDATE под guard `AND status='queued'`, а ответ
перечитывается — если воркер успел взять, человек получит «статус стал running», а не
тихую порчу. Тесты: `tests/test_hibernate.py` (9: снятие/будёж, дедюп, живое, HITL,
субагенты, чужой диспатч, чужой actor, ручки HTTP).

## 6р. Пул учёток провайдера (P2-7, 08.12)

Провайдер реестра (ADR-091) держит N учёток (`llm_accounts`, PG) — и переключает запросы
прозрачно для агента: отказ ключа/квоты одной учётки (`provider_auth`/`provider_overloaded`
по FR-7) не рвёт вызов, та же модель пробует следующую учётку. Ротация round-robin
(`providers_store._RR`) размазывает нагрузку по вызовам; отказавшая учётка уходит в
cooldown по типу ошибки (квота — короткий, ключ отвергнут — ×6, как у моделей FR-12).
Учёток нет — ключ провайдера единственным участником пула (мир до P2-7, данные не
мигрируют).

Данные: `llm_accounts(id, provider_id, api_key, enabled, note)`; ключи в vault — ссылкой
(P0-4), в API — маской. Удаление провайдера сносит его учётки и их секреты.

Ручки (manager, `server/routes/admin.py`): `POST /api/admin/providers/{pid}/accounts`
(добавить: `{api_key, note?}`), `POST …/accounts/{aid}` (обновить: вкл/выкл, замена
ключа — «продление входа» без деплоя), `DELETE …/accounts/{aid}`. UI: карточка провайдера
в Настройках → Модели — строки учёток + поле «+ учётка».

Границы: стрим переключает учётку **только до первого токена** (дельты у клиента, ADR-097
— посреди ответа лицо не меняют); таймаут/сеть сменой учётки не лечатся (FR-7); пул —
только для моделей реестра, `local/` и RouteAI живут прежним маршрутом `_route`. Учётка в
cooldown невидима только для пула — ручками остаётся управляемой. Тесты:
`tests/test_provider_pool.py` (12: состав пула, round-robin, cooldown, 401→switch в chat
и стриме, середина стрима не переключается, ручки, маски).

## 6с. Миграционный онбординг клиента (P2-5, 08.12)

Онбординг нового клиента — воспроизводимый контур, а не память оператора. Три шага:

1. **Инвентаризация хелпером**: черновик инвентаря собирается КОДОМ из живого ABOP —
   реестр систем (`systems_store`) и отделы (`families_store`); оператор дополняет
   выдержками документов и заметками, а не вспоминает.
2. **Redaction ДО модели** (`server/redaction.py`): ИНН/КПП/ОГРН/СНИЛС/счёт/карта/
   email/телефон → плейсхолдеры `[ИНН-1]`…; правила — данные (словарь `ПРАВИЛА`,
   пополнение без деплоя). Карта обратного соответствия возвращается оператору
   ОТДЕЛЬНО и в LLM/БД не попадает. ФИО v1 не трогаем: эвристика «Слово Слово»
   калечит названия фирм — станет правилом, когда появится словарь имён.
3. **Суждение моделью** (`server/onboarding_store.py`): обезличенный инвентарь →
   `clients.chat` (профиль standard) → JSON {вертикали, навыки, коннекторы, риски,
   следующее_действие}; сохраняется ВЕРСИЕЙ к инвентарю. Тот же инвентарь — тот же
   вход модели (redaction детерминирован): суждения сравнимы между прогонами.

Данные: `onboarding_inventory(id, client, version, inventory)` — версии не
затираются; `onboarding_judgements(inventory_id, model, judgements, raw)`. Мем-фолбэк
без PG — как у очереди. Ручки (manager): `POST /api/onboarding/inventory`
(сохранить; без инвентаря — черновик хелпером), `GET /api/onboarding/inventory?клиент=`
(последняя версия + суждения), `POST /api/onboarding/assess` (судить по клиенту или
`inventory_id`), `POST /api/onboarding/redact` (обезличить произвольный текст —
карта уходит оператору, не дальше). UI — этап дизайна (как у P2-9); контур работает
ручками. Тесты: `tests/test_onboarding.py` (7).

**Ранбук «2 клика»** (`deploy/quickstart.sh`): `bash deploy/quickstart.sh` — .env
с генерированным паролем PG (существующий .env не трогает), ядро compose, ожидание
health; второй клик — <http://127.0.0.1:8091/>. `ROUTEAI_API_KEY` остаётся пустым
честно: прогоны откажут «модель не настроена», а не притворятся.

## 6т. `skill://` + git-маркетплейс вертикалей (P2-6, 08.12)

Вертикаль ставится из ВНЕШНЕГО git-источника одной командой: адрес
`skill://вендор/имя[@версия]` (версия — тег/ветка, без неё — HEAD). Вендор → git-URL —
реестр источников, настройка установки (`skillSources` в admin_store): правится без
деплоя ручками `GET/POST /api/market/sources`, `DELETE /api/market/sources/{vendor}`.

`POST /api/market/install {адрес}` (manager): git clone --depth 1 → пакет ищется в
корне или до двух уровней вложенности (`verticals/<имя>`, `packages/<имя>`) по
`vertical.json` с совпадающим id → **сверка манифеста** (та же `_сверить`, что у
установки: манифест не имеет права врать) → пакет ложится в каталог рантайма И в
склад `~/.ape/verticals/` (том `abop_ape`) со статусом **pending** (`.review.json`
в пакете: источник, commit, кем принесён).

**Публикация — только через ревью** (анти-бэклог «маркетплейс без ревью»): обычный
`POST /api/verticals/{vid}/install` отказывает, пока `.review.json` не approved.
Ревьюер смотрит состав: `GET /api/verticals/{vid}/review` (манифест, требует,
источник, commit, статус) → `POST /api/verticals/{vid}/approve`. Вендорские пакеты
сборки маркера не имеют — их ревью прошло в репозитории; подмена вендорского id
внешним пакетом отвергается. Отметка ревью пишется в склад и каталог — одобрение
переживает деплой; при старте `skill_market.init()` подсевает внешние пакеты из
склада в каталог (пересоздание контейнера не снимает вертикаль).

Транспорт — git из образа (уже стоит для P1-8 worktrees); источники `https://`,
`git@`, `file://` (локальная проверка контура). Имя path-параметра роутов — латиница:
кириллическое имя regex-группы тихо ломает матчинг Starlette (404). Тесты:
`tests/test_skill_market.py` (6: адрес, установка на ревью, install-гейт до/после
approve, подсев после «деплоя», источники/подмена, ручки) — транспорт честный, через
локальный git-репо, без моков.

## 6у. Воркспейсы Codex — демо-контур R-05 (16.12, к вторнику 22.12)

Демо-холдингу «1 подписка ChatGPT → много сотрудников»: изолированный воркспейс — **оболочка
VS Code в браузере (code-server) с выбором ИИ-инструмента** (Terminal → Run Task: Codex —
коммунальная подписка ChatGPT, Claude Code — свой ключ), вход коммунальным аккаунтом подписки.
Код фабрики — **отдельный репо github.com/mkhlsokolenko-ai/fabric-gateway** (слово владельца
16.12: «делай сразу в новом проекте не клади в абоп»); рунбук там — DEPLOY.md. В ABOP только интеграция:

- **Платформа Coder (coder.com, self-host) с 16.12**: дашборд `http://5.129.192.63:7080/`
  (контейнеры `coder` + `coder-db` на проде, сеть `coder`, шаблон `ai-factory` на том же
  образе `abop-codex-ws:1` + opencode в npm) — воркспейс создаётся из UI, code-server
  открывается через apps без пароля (прокси Coder); тот же коммунальный Codex + меню
  инструментов (Codex / Claude Code / opencode). `~/work` — **git-репозиторий**
  (авто-инициализация при старте, идентичность из владельца воркспейса — коммиты
  агентов видны в Source Control). Вход —
  **SSO-мост `abop-coder-sso`** `http://5.129.192.63:7081/`: учётка ABOP (Keycloak realm
  abop, password-grant на 127.0.0.1 — наружу не публикуется, issuer не менялся) → мост
  сам находит/создаёт юзера Coder и кидает в дашборд (гейт — allowed.txt по почте).
  Apps воркспейса (иконки на странице воркспейса, 16.12): code-server + **«Codex
  (подписка ChatGPT)»** (command-app: клик открывает терминал в дашборде с уже
  запущенным codex) + **«opencode — чат с выбором моделей»** (`opencode web` на
  127.0.0.1:8090, url-app; сервер живёт после startup_script через setsid — агент
  Coder гасит группу процессов, прогрев ~10с) + **«ABOP тонкий клиент»** (external →
  `http://5.129.192.63:8091/desktop-ui/` — вход уже пройден: мост кладёт `abop113.atok/rtok`
  в cookie хоста, `wire113.js` тонкого клиента подхватывает их при загрузке и переклаывает
  в localStorage; хот-файл правится docker cp в КОНТЕЙНЕР abop-webapi, `/opt/abop` на диске —
  другая копия). **Модели для opencode — через шлюз платформы** (R-04): коммунальный
  вирт-ключ `vk-c0a3f6c5` «coder-workspace» (владелец bot.onboarding, без лимита) лежит
  `/opt/fabric-gateway/auth/abop.key` (600, 1000:1000) → RO-том `/communal` рядом с
  auth.json; генератор `abop-opencode-conf.sh` в образе при старте тянет
  `GET /api/llm/v1/models` и пишет `~/.config/opencode/opencode.json` (провайдер `abop`,
  живой список моделей, 600 — внутри ключ); нет ключа/шлюза — тихо, opencode остаётся
  со своими настройками. Код и рунбук — fabric-gateway/coder-sso, fabric-gateway/coder-template.
  Бот↔Coder (создание воркспейса из карточки) — по слову, пока бот ходит в фабрику (91xx).
  **GitHub/GitLab по роли + persist (18.12):** образ `abop-codex-ws:2` (`:1` + gh, glab, jq и
  скрипты инициализации), PAT — файл на хосте (`/opt/fabric-gateway/git-secrets`, RO-том в
  воркспейс, не в образе), политика «роль KC → репозитории» (`git-policy.json`) применяется
  SSO-мостом при каждом входе → `~/persist/gitaccess.json`; при первом старте пустой `~/work`
  получает клон первого репозитория (демо — `mkhlsokolenko-ai/Test`); `~/persist` =
  `/opt/fabric-gateway/homes/<юзер>` (симлинки сессий и истории Codex/Claude Code/opencode,
  квота 500 МБ) переживает удаление воркспейса. На проде (19.12 09:2x МСК) выкачено целиком:
  образ `:3` (`:2` + страница-хаб), мост `abop-coder-sso:2`, PAT-файл (ровно на Test), политика,
  шаблон `ai-factory` (активная версия `calm_barrows12`), `owner/demo` пересоздан (клон Test в
  `~/work`, gh по PAT, persist с квотой); в дашборде Coder иконки **GitHub** и **GitLab** —
  страница в контейнере (`abop-git-hub.py`, 127.0.0.1:8093): вход по PAT, репозитории по роли,
  ветка/коммиты, переход в VS Code и на сайт (path-app кодера живёт по
  `/@<owner>/<воркспейс>.<агент>/apps/<слаг>/`). Админ-токен Coder (браузерная сессия `owner`, истекала 17.12) продлевается
  сам: systemd-таймер `coder-admin-refresh` (при загрузке + каждые 6 ч) входит учётными
  данными моста из `users.json` и пишет токен на место — пароль `owner` не менялся,
  коммунальный доступ сохранён. PAT — ровно на Test (запись в другие репо 403; 4 остальных
  публичные, читать их может кто угодно). **Ждёт владельца**: перевод фабрики на `:2`.
  Подробности — fabric-gateway/DEPLOY.md «GitHub/GitLab и persist».

- Ручки платформы: `POST /api/admin/workspaces {uid}` (support+, идемпотентно — ответ
  `{url, login, password, port, exists}`), `GET /api/admin/workspaces`, `DELETE
  /api/admin/workspaces/{uid}` — `server/routes/workspaces.py`, действия в аудит.
  Без env `ABOP_WS_FACTORY` + `ABOP_WS_FACTORY_TOKEN` GET честно отвечает
  `{configured: false, reason}`, мутации — 501 (как SCIM-паттерн).
- ТГ-бот (карточка юзера): кнопка «⌨ Воркспейс (Codex)» `uw:<uid>` → POST → админу
  ссылкой+паролем для передачи юзеру.
- На проде: контейнер `abop-ws-factory` (127.0.0.1:8795, docker.sock, секрет
  FACTORY_TOKEN = ABOP_WS_FACTORY_TOKEN из `.env`), воркспейсы `fg-ws-<uid>` наружу
  9100–9199. auth.json коммунального аккаунта — на проде с 16.12 (`codex login` владельца
  → scp → `chown 1000:1000`; root:600 = рестарт-петля entrypoint от ws), codex в
  воркспейсе отвечает (живой `codex exec`, 16.12). Egress — squid на ams (контейнер
  `abop-squid`, 185.11.135.98:3128, ACL только src 5.129.192.63; проверено с прода:
  chatgpt.com 200 через прокси, напрямую 403, чужие src — 403). В factory.env —
  `EGRESS_PROXY=http://185.11.135.98:3128`.

Ограничения контура осознанные («без обвязки»): http без TLS, вход паролем code-server
(логин не нужен), нет
квот/TTL/шлюза, WS_MAX=20. Подписка ≠ API — ToS-риск OpenAI, банку не обещать (R-05).

- 2026-12-15 (09:5x, решения владельца по чату) — **схема диалога чата**: размышление — строка с Эйпом и сегментной шкалой (не карточка), ответ стримится текстом, поле ввода не блокируется на время работы агента; каркас карточки прогона сохраняется, но падает в ленту СЛЕДОМ после завершения работы агента — по умолчанию свёрнут в строку «Прогон № · агент · бейдж», клик разворачивает полный каркас. Под ответом — иконки: скопировать (отметка на кнопке), регенерировать, на доску, скачать md/docx/pdf (модалка выбора). Демо: _deck_tmp/chat-dialog-demo.html. Уточнения дизайна (там же): строка состояния — текст без обводки, подпись шага под баром полусерая; карточка прогона — каркас текущей версии (msg12 → шапка Эйп+агент+бейдж → report10 → ручки link «Как получено/Отчёт PDF/На доску/Реестр находок»); модалка формата — продовский вид (заголовок+крестик+список+футер). Отвергнуто: текущий вид «карточка на каждый запрос» (msg12/report10 вокруг каждого сообщения). Перенос в boot113/wire113 — по отдельному слову.
- 2026-12-15 (11:1x, слово владельца «переноси в прод») — **перенос схемы диалога чата в прод** (boot113/wire113/v113.css/index.html, мокап _deck_tmp/chat-dialog-demo.html принят): тонкая строка размышления (Эйп+фаза+таймер tm13+сегментная шкала+шаг) вместо карточки на бегущем; композер НЕ блокируется (гвард живойОтправка снят); фоновая строка bgBar13 над композером (кит running + «✓ N ⏵ M», тает 1.6с); тулбар иконок под ответом (копировать/регенерировать/в базу/скачать) + модалка формата md/docx/pdf (docx=Word-HTML, pdf=print.js); в карточку прогона — время и токены (fmtT13, K-формат). Отвергнуто: дублирование протекавшего Map-таймера по m.id — message_id из стрима меняет id, таймер живёт в m.tmTimer13.
- 2026-12-15 (11:1x, решение владельца) — **цепочки на стартовую чата**: пользовательские цепочки (сейчас живут в «Автоматизациях», в чат не попадают — мёртвая функциональность) выводятся чипом на стартовую / быстрый старт с пометкой «пользовательская цепочка». Реализация — следующая сессия (после чекпоинта).
- 2026-12-15 (10:2x, слово владельца) — **композер чата: чипы → иконки**: чип исполнителя («Автовыбор/имя агента ⌄», boot113.js:116 pick) и тогл режима «Обычный/Усиленный» (modeBtn13, :115) занимают много места в форме — сократить до иконок с tooltip (title/aria-label), паттерн уже есть: file/send — иконки без текста. Реализация после чекпойнта.
- 2026-12-15 (10:3x, слово владельца) — **поле ввода чата повыше**: окно было узким для внесения текста — стартовая подросла до ~5 строк (rows=5, min-height 120px), док нити — min 48/max 168px; поле по-прежнему растёт по мере набора (resize по scrollHeight).
- 2026-12-15 (11:5x, выкат по слову владельца «коммить и деплой») — **выкат eef6b26** (путь А, §2):
  схема диалога чата на проде — тонкая строка размышления (таймер m.tmTimer13, чистится
  liveThinkStop13), неблокируемый композер, фоновая строка «✓ N ⏵ M», тулбар иконок,
  модалка md/docx/pdf (pdf=print.js), время+токены в карточке прогона. Перед выкатом
  полный pytest: сторож периодики поймал третий setInterval — это одноразовый таймер
  размышления, тест обновлён (исключение + проверка clearInterval). Бандл f2ad39eee711
  (36 файлов, все маркеры), /desktop-ui/index.html → 200, health-ok (families 11, skills 70).
- 2026-12-15 (10:5x, выкат по слову владельца «коммит и деплой») — **выкат ac050df** (путь А, §2):
  чипы композера иконками (pick/mode13 без текста, состояние в title «Исполнитель: …»),
  поле ввода выше (стартовая rows=5/120px, док 48–168px), «Ваши цепочки» на стартовой
  чата (#pipes13, клик → /pipelines/{id}/run с черновиком контекстом). Смоук-проверено
  до выката: spy1512pipes 13/13, spy1512dialog 22/22, полный pytest 3657. Бандл 92a5d7ee813a
  (36 файлов, маркеры pipes13/patchPipes13/pipeGo13/mode13-иконка/rows=5 на месте),
  /desktop-ui/index.html → 200, health-ok.
- 2026-12-15 (11:2x, слово владельца «сначала остатки, потом новая функциональность») — **порядок работ**: до «цифрового сотрудника» закрыть остатки: баг входа, хвосты диф-аудита v11, фикс дубля кнопок. Решение о скилле-формирователе отчётов + викторине в чате (переход к цифровому сотруднику) — вторым этапом, после остатков.
- 2026-12-15 (11:4x, выкат по слову владельца «коммит и деплой») — **выкат 484c981** (путь А, §2): баг входа «выход → вход → остаётся „Войти“» закрыт в три слоя — полл loginModal стартует до ответа PKCE-ручки (таймаут оживляет кнопку с причиной), main.js делает до 3 ретраев /ui/ перед откатом на asar-копию (окно застревало в старой оболочке app.js с «Войти в ABOP»), сайдкар _sync_ui меняет кэш двумя rename вместо rmtree живого каталога (микро-окно 404). Хвосты паритета: мёртвый case 'back13' (viewHist13) убран, «Скачать PDF» в строке живого журнала прогонов + починен матчинг a === "pdf13" (кнопка «Отчёт PDF» в карточке молчала), чип перезагрузки окна — иконка repeat (дубль кнопок обновлений в рейле). Остатки с серверной стороной: fOrg живого реестра (нет клиента в карточке находки), hero бегущего прогона (нет статуса в сводке /api/runs). Смоук spy1512login 5/5, полный pytest зелёный. Бандл bcbbb7883aef, все маркеры на месте, health-ok. main.js и сайдкар доедут релизом десктопа.
- 2026-12-15 (12:0x, слово владельца) — **уточнение решения про цепочки на стартовой** (смещение от записи 11:1x): не секцией на лендинге, а чипом «Ваши цепочки» в строке действий чата (Навыки/Инструменты/Шаблоны/…) с модалкой той же группы (display8) и подстановкой в композер: выбранная цепочка — чип с крестиком перед файлами, отправка уходит в /pipelines/{id}/run с текстом контекстом, крестик снимает без отправки. Секция #pipes13 и patchPipes13 из выката ac050df удалены как более узкий вход. Проверено смоуком spy1512pipes (вторая редакция, 20/20: чип → модалка → подстановка → запуск → сброс → обычная отправка) и сторожем test_цепочки_чипом_и_модалкой_в_чате; полный pytest 3658 passed. Выкат — по слову.
- 2026-12-15 (12:4x, выкат по слову владельца «коммит и деплой») — **выкат fe9fc7f** (путь А, §2): чип «Ваши цепочки» на проде — маркеры pipePick13/pipeSet13/pipeOff13/livePipePick13 в /desktop-ui/core (boot 2, wire 6), старых patchPipes13/#pipes13 нет (0/0), /desktop-ui/index.html → 200, health-ok. Бандл cdaadf12ed74 (65 файлов — в подсчёт вошёл и _deck_tmp мокапов, поэтому число больше прежних журнальных 36; хэш по всему desktop/ui в контейнере).
- 2026-12-15 (13:0x, слово владельца «доделывай и ставь тег релиза») — **остатки диф-аудита v11 закрыты и выкачены** (275a23b, путь А, §2): fOrg — карточки находок/расследований несут клиента/организацию/период из audit_scope сверки (строка реестра + карточка + поиск сайдкара по клиенту); hero — GET /api/runs отдаёт `running` (активные задания очереди, ABAC по семье, чекпоинт-прогресс), фронт рисует секцию «Выполняется» над журналом с шагом/позицией/длительностью и остановкой через /jobs/{id}/cancel. Смоук spy1512running 14/14, сторож, ruff, полный pytest 3661. Бандл 5b77ceed7117, health-ok. С этого коммита — релиз десктопа 1.0.66 (тег desktop-v1.0.66, Windows публикацией тега + маки workflow_dispatch mac=true publish=true в 2-часовое окно релиза).
- 2026-12-15 (12:5x, слово владельца по скриншоту) — **чипы строки действий в одну линию** (выкат 2652c6d): перенос «Контекста» на вторую строку был из-за repeat(5) при шести чипах — сетка расширена до repeat(6), чипы компактнее (высота 43→38, шрифт 13→12, иконка 17→15, зазоры поджаты), подпись nowrap+ellipsis («Ваши цепочки» не переносится внутри чипа). Узкие ветки (<760 вертикальные, <550 «Тулы»/«MCP») не тронуты. Бандл 3ca5e463482d, repeat(6) в файле и HTTP-отдаче, health-ok.
- 2026-12-15 (13:4x, слово владельца «иконка одна и та же + цветовой бейдж из дизайн-кита») — **иконка трея/панели задач: единая и информативная** (desktop/electron/main.js, доедет релизом десктопа): трей собирается в рантайме из icon.png — кэш иконок Панели задач Windows подсовывал старый кадр из .ico, заодно на ready-to-show окно переставляет иконку через WM_SETICON (кэш не ловит); размер под масштаб монитора (слоты 16/20/24/32). Бейдж — цвета дизайн-кита (v113.css): фиолетовый «ждут вашего решения» важнее, мята — «готово обновление»; Windows сверх того получает нативный оверлей на иконке Панели задач (setOverlayIcon), macOS — счётчик дока. Ассеты build/tray-badge-violet.png / tray-badge-mint.png (тёмное кольцо + диск, проверено на превью 7px из 20).
- 2026-12-15 (13:5x, слово владельца «убирай демо — переезд на боевые данные») — **имя и периоды чата — боевые** (wire113.js, выкат — по слову): приветствие было захардкожено «С чем помочь, Михаил?» (boot113.js home111) — теперь первое слово имени из /api/auth/me, гость видит «С чем помочь?»; демо-периоды «Ноябрь/Декабрь/Октябрь 2026» заменены живым календарём (текущий месяц + пять назад, последним «Любой») — история тредов не ломается, база toMessages кладёт «Любой». Проверено probe1512live 7/7, смоуки spy1512chat3 20/20 и spy1512dialog 31/31.
- 2026-12-15 (14:xx) — **реестр источников чата — живой (вариант 2 владельца)** (wire113.js + sidecar chat/module.py, выкат — по слову): демо 1С/Outline/Redmine/ЭДО в панели «Источники» заменены живым реестром — «КБ · личная база» (N документов, поиск по тексту поручения) + активные клиенты реестра (выключенные — не источники), чекбоксы с подписями (система·схема·вычитка). Отправка уезжает в контекст строкой «Источники: …» и в теле send-stream как id ("kb"/клиент); сайдкар по "kb" делает kb_search и подмешивает куски в промпт с той же оговоркой, что у агентных прогонов (личное формулировать можно, считать нельзя), число кусков — в meta.kb_chunks и подписью на карточке ответа. Смоук probe1512src 22/22.
- 2026-12-15 (14:xx) — **значки систем/ИИ — белая плитка**: половина брендов монохромно-чёрные (OpenAI, GitHub, Outline) — на тёмной теме без подложки не видны, поэтому .lg13 = белая плитка 19px с рамкой; deepseek/qwen/mistral затонированы брендом (#4D6BFE/#6F4AF2/#FF7000), grok чинен (fill=none глушил путь), huggingface 67→18KB и redmine 25→3.8KB заменены лёгкими цветными, yandex добавлен; bitrix24/yougile/сбис в репах нет — добирать с сайтов брендов. Реестр имя→файл (logo13) вставлен в «Системы» Кабинета, чекбоксы «Источников», карточку клиента и «Подключённые системы» ЭДО.
- 2026-12-15 (14:3x МСК, слово владельца «делай новый релиз что бы выкатить все изменения») — **релиз desktop-v1.0.67 + выкат UI волны путём А**: коммиты 9fbe87d (бейдж трея/оверлея из дизайн-кита, ассеты tray-badge-*.png) + 8385ac7 (источники поручения живые, kb-микс сайдкара, значки .lg13, plain13; сторожа волны подведены — прагма /*global*/ линтера, инвариант clients[]/orgs рядом с деградацией, _build_prompt(…, kb) в тесте; 493 десктоп-теста зелёные) + f17151e (бамп 1.0.67, долг записи 1.0.66 в RELEASE_DISCIPLINE закрыт). Прод: deploy-webapi.sh health-ok, бандл 0bb4c7ea43db (73 файла, 37 значков, liveSrcIds13 в wire, .lg13 в css). Windows-сборка по тегу — success 4m31s; macOS — dispatch mac=true/publish=true сразу за тегом (образец 1.0.66). Попутно закрыт красный с утра main-CI: smoke-джоба не ставила fastmcp, тест живого MCP-протокола падал ModuleNotFoundError — fastmcp добавлен в pip-список CI как в Dockerfile.webapi (fd7efde).
- 2026-12-15 (14:5x МСК, вопрос владельца «сам сделать SCIM и ACP можешь?») — **сверка живого состояния: оба уже включены** (строки бэклога отставали от ранбуков): SCIM — без токена честный 401, `SCIM_TOKEN` в `.env` (включено 09.12, push-тест прошёл); ACP — `ABOP_ACP_COMMAND` в `.env` ведёт на движок в контейнере (закрыто 07.12), сегодняшний tar-деплой 1.0.67 состояние сохранил (`.env` и `scripts/` пережили выкат). Остатки переописаны в бэклоге честно: SCIM — только внешний IdP, ACP — UI-этап 4б (движок в интерфейсе, ручка `POST /api/agents/{id}/engine` уже есть).
- 2026-12-15 (15:0x МСК, слово владельца «ну делай сейчас») — **UI-этап 4б ACP: делать было нечего — закрыт ещё 08.12 и живой**. Сверка шва целиком: веб — переключатель движка в паспорте (`setAgentEngine` → `POST /api/agents/{id}/engine`, manager+, `_canMutate`-гвард), мета «· движок ACP» в карточке портфеля, карточка «Внешний движок ACP» в Настройках→Моделях (`GET /api/admin/acp`); десктоп — строка «движок: ACP · внешний процесс» в паспорте (panel.js, только чтение — работа не настраивает рантайм); сервер отдаёт `engine` в паспорте/списке, сайдкар прокидывает. Прод-бандл содержит, маршрут в образе. Устаревший футер §6и (писан 07.12, до волны 08.12) и строка бэклога приведены к правде — P1-1 закрыт целиком, хвостов нет.
- 2026-12-16 (01:2x, слово владельца «коммит и деплоц») — **выкат 6b2f7e2 путём А: R-04 — модельная политика шлюза + атомарные квоты вирт-ключей** (FR-EF-03, спека карточки ROADMAP_2027). Сервер: новый `server/llm_policy.py` (слои глобал∩роль∩отдел∩ключ, пересечение непустых, пустые не ограничивают, все пустые = политики нет), `llm_keys.allowed_models` JSONB (ALTER на месте), `QuotaExceeded` с атомарным резервом `занять()` в advisory-lock транзакции (проверка+бронь неразделимы, отказ ДО upstream, 402 + Retry-After), `довыполнить()` фактом с отрицательной компенсацией при отказе провайдера (анти-R11); `PUT /api/llm/model-policy` (admin, admin_config llmModelPolicy), `POST /api/llm/keys/{id}/models` (владелец/админ); enforcement в v1_chat/v1_models: пул ключа снят → 403 всегда, явная модель вне allowlist → 403 «вне модельной политики», fail-closed — аноним 401 / ключ без приписки 403 (анти-R02), каскад сужается пересечением в порядке каскада (анти-R01); чат/стрим платформы — политика роли до первого токена, allow-параметр clients.chat/chat_stream. Веб: карточка «Модельная политика · R-04» на вкладке «Маршрутизация» (fail-closed тумблер + чипы-слои глобал/роли/отделы, admin), allowlist ключа — чипы на карточке + модалка «модели ▾» + выбор при выдаче; `policy` в ответе GET /api/llm/pools; бандл пересобран (build+lint+check ok). Сторожа: новый tests/test_llm_policy.py — 17 негативных сценариев спеки (поддельный ключ, снятый пул, каскад/явная модель вне allowlist, квота до провайдера, возврат резерва, fail-closed ветки, сужение v1/models, политика роли); test_llm_pools переписан под семантику «резерв до вызова»; полный парк 3701 passed. Доки: ABOP_API.md (enforcement/квоты/политика), routes.json (+2 ручки), гайд — РАЗДЕЛ 6-ТЕР «LLM Proxy: пулы, виртуальные ключи и модельная политика» + строка в содержании (заодно и 6-БИС, потерянный из TOC), PDF пересобран. Прод: deploy-webapi.sh health-ok, смоук — бандл содержит карточку и ручку llm/model-policy, гайд живой по HTTP (РАЗДЕЛ 6-ТЕР, PDF 200/4.9 МБ), v1/models отвечает. Политика на проде не задана = разрешено всё, как до R-04 (мягкая посадка выката). Алерты 80% — событие llm.key.quota80 в журнале наблюдаемости.
- 2026-12-16 (02:5x МСК, слово владельца «нужно связать назначение прав из веб… + доступы мы будем управлять созданием воркспейсов для будущих ии фабрик и набором сервисов для ролей» + «пользовательские JWT и креденшенлс не в открытом виде, а в ОпенБао») — **единый источник прав = веб-платформа; секреты — OpenBao** (направление принято, код в рабочей копии, выкат — по слову): экран «Пользователи» достроен до полного цикла онбординга — при создании пароль сервер генерирует сам и возвращает ОДИН раз (в БД/аудит не попадает; НЕ временный — password grant с required action не пускает, смена живёт в /api/me/password); перевод между группами — селект из живого реестра семей (перевод = пулы+модельная политика+ABAC разом, всё смотрит на department из токена); «применить сразу» гасит живые сессии (PATCH {"logout":true}, ответ честно говорит rights_changed/sessions_killed); сброс пароля — новая ручка POST /api/admin/users/{uid}/password (значение только в Keycloak). KC-админ-кред: env KC_ADMIN_PASS — переходный канал, канон — секрет keycloak/admin-pass в OpenBao (контракт secrets.py, кэш на процесс). ТГ-бот онбординга (админ апрувит роль/отдел/доступы в боте → автополитики+KC → воркспейсы → письмо с инструкциями; после входа: агенты, результаты, дейли-рутина, запуск цепочек с ответом в бот) — зарегистрирован как отдельная проектная деятельность (следующий шаг после выката связки); воркспейсы ИИ-фабрик и наборы сервисов ролей — надстройка над той же моделью (роль×отдел×пул×политика), в ROADMAP_2027.
- 2026-12-16 (10:1x МСК, слово владельца «выкатывай и коммить») — **выкат 97be0e3 + 15f99e5 (kc_admin): единый вход организации открыт, секрет KC — в OpenBao**. Прод-операции перехода: (1) секрет `keycloak/admin-pass` посеян в OpenBao из env контейнера (docker exec python, значение мимо командной строки/логов), KC_ADMIN_PASS убран из .env; (2) ABOP_ORG_LOGIN=abop в .env + пересоздание контейнера deploy-webapi.sh — /api/auth/login больше не 501 (гейт 5904c7b снят, webapp doLogin и webLogin13 org-ветка живые); (3) юзеры с почтами владельца и Димы уже существовали в realm abop (mkhlsokolenko@gmail.com / dmitry.sokolov1000@gmail.com, оба admin) — пароли выданы через POST /api/admin/users/{uid}/password, имя владельца дописано PATCH; (4) тестовый gpt.qa в realm abop удалён по слову (SCIM DELETE 204, курсовой gpt.qa жив — канал extra-JWTS для входа админом при переходе); (5) попутный фикс: kc_admin.configured()/_token() переведены на env-или-OpenBao (раньше только env — SCIM и access-ручки падали 503 после снятия KC_ADMIN_PASS). Смоук: автовход владельца /api/auth/login 200, токен realm abop, name/roles верные; dizork в realm abop заведён с паролем (запасной вход Димы, дубль dmitry.sokolov1000@gmail.com — судьба за владельцем). Десктоп .exe — PKCE остаётся на курсовом KC до релиза сайдкара.
- 2026-12-16 (11:2x МСК, слово владельца «добавь изменение Имени и Фамилии… почтовый сервер поднимаем…») — **выкат 9900d4d: профиль-имя + почтовый релей server-1**. (1) `POST /api/me/profile {firstName, lastName}` — своё имя/фамилия в KC по своему sub (Account REST не годится: требует полный профиль с email; на экранах — со следующего входа, JWT кэшируется сессией); кабинет «Доступ» — блок «профиль · имя», модалка «права ▾» — поля над «уровнем», PATCH при заведении несёт имя. (2) Почта: `ops/mailrelay` на server-1 — postfix relay-only + opendkim (selector `abop`, 2048 бит, ключ в volume `abop_mailrelay_keys`), host-network `127.0.0.1:25`, приём извне закрыт (`mydestination` пуст, mynetworks only); `server/mail.py` — отправка с единым каркасом «платформенного оформления» (хедер ABOP #17142b, акцент #6366f1), релей недоступен = `{ok:false, diag}`, не 500; `POST /api/admin/mail/test {to}` — проверка доставки из платформы. Грабли выката: `opendkim-genkey -n` в alpine требует аргумент (рестарт-петля) — флаг снят; DNS у engineer-ai.pro пока НЕ проставлены (SPF/DKIM/DMARC/PTR) — Gmail 550-5.7.26 «unauthenticated» до записей владельца (список в ops/mailrelay/README.md), PTR и обратной зоны нет (NXDOMAIN). Смоук: send из контейнера платформы → релей ok, очередь живёт; парк 3707 passed. Фронт бандл пересобран.
- 2026-12-16 (11:0x МСК, слово владельца «выпускай новые релизы на виндовс и макос со всеми исправлениями авторизации») — **релиз desktop-v1.0.69 (org-вход) + выкат d7b4401 путём А**. (1) Сайдкар: `POST /api/auth/org-login` — логин/пароль через платформу (realm abop, Keycloak наружу не торчит), пароль не сохраняется (конфиг = токены, 600, «не запоминать» = без refresh); обновление — `/api/auth/refresh`, выход — отзыв refresh на сервере (новая ручка `POST /api/auth/logout` платформы, KC revoke, client abop-web); PKCE остался запасной веткой. (2) UI: модалка входа (почта+пароль+Enter) доехала Путём А (org-login/loginDialog в /desktop-ui-bundle), маршруты сайдкара — только переустановкой. Тесты: test_desktop_org_login.py 10 поведенческих; парк 3717 passed. Windows — по тегу success 4m12s; macOS — dispatch mac=true/publish=true success 10m42s, обе арки в манифесте (12 ассетов). (3) Почтовый бот онбординга — каркас в ops/onboarding_bot (не коммитится до слова): заявка ФИО→почта→код 6 цифр на почту→телефон→отдел, админ /pend + /grant <id> <роль> [отдел] → POST /api/admin/users (платформа генерит пароль) → пароль в личку ТГ, письмо без пароля; секреты bot/telegram-token и bot/onboarding-pass в Bao; тесты test_onboarding_bot.py 5 поведенческих (пароль не в письме). Поднятие — после токена и сервисной учётки (ждём слова: создание bot.onboarding с admin отклонено авто-классификатором). (4) Пропавшие чаты: ДИАГНОСТИКА готова — chat_threads.user_sub в PG держит СТАРЫЕ sub курсового realm (владелец 2488b86b…, Дима f611492d… = dizork), новые sub realm abop (408f875f…/23b1808d…) пусты; перенос 53 тредов + 10 usage_events ожидает явного слова (UPDATE прода отклонён классификатором).
- 2026-12-16 (12:0x МСК, слово владельца «даю право на админ учетку бота» + «выкатывай и поднимай») — **выкат 65add76: ТГ-бот онбординга поднят на пилоте**. Прод-релея `POST /api/admin/mail/send {to, subject, body_html}` (admin, 422-валидация, `admin.mail.send` в аудите БЕЗ тела) — единая точка отправки писем для сервисов: DKIM и оформление платформы, бот не держит SMTP; смоук под Bearer bot.onboarding: login 200, пустое тело → 422. Секреты переданы без прохода через открытый текст: `docker exec` webapi (env Bao) собрал `bot.env` в контейнере → `docker cp` → scp по abop-tunnel на пилот → `chmod 600`, на проде файл удалён. Контейнер `abop-onboarding-bot` на server-2 (docker build из `ops/onboarding_bot/`, том `abop_bot_db`, `--restart unless-stopped`) — старт: платформа=http://5.129.192.63:8091, админов 0 (telegram-id владельца появится с его /start @Qwovadis → допишем ABOP_BOT_ADMINS в env и пересоздадим контейнер). PTR-ответ владельцу: 5.129.192.0/24 = Timeweb (TW-Cloud), PTR в панели/тикету — mail.engineer-ai.pro (равен HELO postfix).
- 2026-12-16 (12:4x МСК, слово владельца «сделай бот визуально стильным с кнопками…») — **бот v2 (кнопочный) на пилоте, 05db985**. Шаги заявки: inline-кнопки (⏭ пропустить, ❌ отмена, 🔁 код заново, отделы кнопками из `/api/families`), ввод полей — force-reply («модальное поле» ТГ), карточка-сводка перед отправкой с ✏️ правкой полей (правка почты снова требует код), админ: `/start` → панель → очередь карточками с кнопками ролей (🔍/🧭/🛠/👑) и отклонением; текстовые /pend /grant — запасной канал. HTML-ввод экранирован (esc), пароль по-прежнему только в личку. Грабля подъёма v1: bridge-сеть пилота без egress (Errno 101 к api.telegram.org) → контейнер `--network host`. Тесты test_onboarding_bot.py переписаны под кнопки (6), полный круг: /start → go → поля → код → submit → queue → grant — пароль в личку, в доступ-письме нет. Владелец в админах (tg 233658187); его PTR-заявка в Timeweb отправлена им самим.
- 2026-12-16 (13:0x МСК, слово владельца «переноси права даю») — **перенос персистентности на новые sub после перехода realm abop** (починка «исчезнувших» чатов): UPDATE user_sub транзакцией по двум парам — владелец 2488b86b→408f875f (24 треда + 7 usage), Дима f611492d→23b1808d (29 тредов + 3 usage); user_scenarios/personal_docs/plan_choices на старых sub пусты. Проверка живым входом: у владельца 26 тредов (24 старых + 2 новых), агенты 25, семьи 11. Диагноз закреплён: чаты платформы (chat_threads.user_sub) привязаны к sub, смена realm = смена sub. Попутно починен бот (dae9a55): say без клавиатуры слал reply_markup=null → Telegram 400 «object expected as reply markup» — бот молчал на сообщения без кнопок; None-параметры выкидываются в tg(). Разовый Errno 101 к api.telegram.org не воспроизводится (IPv4 первым в getaddrinfo), —network host уже стоял.
- 2026-12-16 (13:3x МСК, слово владельца «Амстердам есть — ssh root@185.11.135.98») — **почтовый релей переехал на ams (Timeweb, Амстердам)**: в Нск PTR недоступен платформой, перенос прода в Мск (9 920 ₽/мес, смена IP) отклонён как дорогой размен. ams: docker установлен, `abop-mailrelay` (--network host, MAIL_TRUSTED=5.129.192.63, volume ключей), новый DKIM-ключ 2048; ufw: 25/tcp только от 5.129.192.63 (прод наружу 25 умеет — gmail:25 доступен, резался именно вход ams). Платформа: `.env` ABOP_SMTP_HOST=185.11.135.98 + пересоздание webapi (deploy-webapi.sh health-ok); смоук mail/test 200, письмо на ams принято и подписано, стоит в очереди — Gmail до записей его держит. Владельцу: SPF ip4:185.11.135.98, DKIM TXT (из логов релея), DMARC, PTR в панели Timeweb (Amsterdam — доступен). Релей на проде оставлен запасным.
- 2026-12-16 (14:xx МСК, слово владельца «внеси дополнения в бот команды /list …» + «Да, коммит и пилот») — **бот v3 на пилоте, 421cf9a: оперативное управление пользователями из чата**. `/list`/`/users` (кнопка 👥): постраничный список (6/стр, кнопки-строки юзеров), ◀/▶, фильтры роль/отдел листаются кнопкой (stateless — `l:<стр>:<роль>:<отл>` в callback_data); карточка юзера: смена роли/отдела (PATCH users), ⏸/▶ enabled, 🔑 новый пароль (20 симв., печатается ОДИН раз в чат админа), 🚪 отзыв сессий (POST logout) — всё существующими ручками платформы, новых не добавлялось; `/stats` (📊): сводка по уровням/отделам + заявки в ожидании; `/start` админа → панель. Лимит callback_data 64 байта учтён (длинные отделы не рендерятся). Тесты: 11 поведенческих (пагинация/фильтры, карточка/PATCH, пароль, сводка, гейт не-админа). Вычистен дубль старой queue-ветки из v2. Перегон: scp локально→прод→abop-tunnel на пилот, docker build + rm -f + run --network host. Почта: владелец проставил SPF (одной записью, ip6:2a03:6f02::1:96b5), DKIM, PTR v4 и PTR v6 (→ mail.engineer-ai.pro) — Gmail всё ещё 550-5.7.1 IPv6AuthError: НЕ ХВАТАЕТ AAAA `mail.engineer-ai.pro → 2a03:6f02::1:96b5` (Google требует forward-confirmed reverse DNS; у mail сейчас нет A/AAAA вообще).
- 2026-12-16 (15:1x МСК, слово владельца: «dmitry.sokolov1000@gmail.com») — **решение по дублю Димы: канонический вход = почтовая учётка, dizork в realm abop удаляется**. Чаты (29 тредов) и usage уже лежат на sub 23b1808d почтового входа — переносов не нужно; dizork-вход (sub a08fbbd2, 0 данных) ликвидируется SCIM DELETE; курсовой dizork (pilot, realm курса) не трогаем. Дима входит через модалку org-входа (логин+пароль), PKCE-кнопкой он попадает в курсовой realm — оттуда «ни роли, ни чатов». ABOP_EXTRA_JWKS снимаем после живого подтверждения входа Димы email-учёткой.
- 2026-12-16 (15:4x МСК, слово владельца «коммит и деплой и дальше по плану») — **выкат d5d4ca2: 2FA в боте + /find; PATCH users понимает totp**. Сервер: `PATCH /api/admin/users/{uid}` `{"totp": true|false}` → required-action CONFIGURE_TOTP (существующие requiredActions сохраняются, PUT несёт полный список), ответ и `GET /api/admin/users` — поле `totp` на каждого. Бот (v3.1, пилот, пересборка): карточка юзера — статус «🔐 2FA требуется/нет» + кнопка требовать/снять (ut:<uid>:<0|1>); `/find <строка>` — поиск по ФИО/логину/почте (одно совпадение → карточка, много → список кнопками). Выкат: полный парк 3730 passed + бандл check → tar-архив → deploy-webapi.sh health-ok (образ пересобран), смоук — GET users несёт totp у всех 8, Дима totp=false; бот перегнан scp→пилот, Up, поллит чисто. Дока: ABOP_API.md контракт totp. Попутно закрыты хвосты: dizork в realm abop удалён SCIM (канон-вход Димы — dmitry.sokolov1000@gmail.com, чаты уже на его sub), Vast-кредит проверен (0, инстанс ape-qwen30b stopped — не капает; пополнение картой владельца), слайд 03 инвестор-деки дополнен по W0-аудиту (дека в docs/deck/ABOP_Investor_Deck.pptx), _pdf_tmp/_masterplan_tmp удалены.
- 2026-12-16 (16:2x МСК, слово владельца «проверь почту и начинай 1») — **egress воркспейсов Codex: squid на ams поднят, проверен с прода**. ams: контейнер `abop-squid` (ubuntu/squid, --restart unless-stopped, конфиг /opt/abop-squid/squid.conf: acl src 5.129.192.63 → allow, deny all, кэш off), 185.11.135.98:3128. Смоук с прода: chatgpt.com напрямую 403 (RU-IP), через прокси 200, auth.openai.com 200; чужой src — 403 (TCP_DENIED, ufw-правило 3128 от прода декоративно — docker публикует мимо ufw, страж = ACL). Для фабрики: `EGRESS_PROXY=http://185.11.135.98:3128`. Грабля: `access_log stdio:/dev/stdout` ронял squid (Cannot open) — строка убрана, лог в /var/log/squid/access.log контейнера. Почта: AAAA `mail.engineer-ai.pro` всё ещё не проставлена (NXDOMAIN) — Gmail продолжает 550 (27 отказов за 12ч), 4 письма в defer; bounce на engineer-ai.pro:25 истечёт сам.
- 2026-12-16 (17:0x МСК, слово владельца «деплой то что накопилось») — **выкат b316ab9: воркспейсы Codex (R-05) развёрнуты целиком**. (1) Парк 3740 passed / 1 xfailed; коммит: роут /api/admin/workspaces (support+, идемпотентный POST) + кнопка бота «⌨ Воркспейс» + доки (DEMO_2026-12-22, ABOP_API). (2) Фабрика fabric-gateway на проде: /opt/fabric-gateway, контейнер abop-ws-factory (127.0.0.1:8795, docker.sock, --network host), FACTORY_TOKEN=ABOP_WS_FACTORY_TOKEN в .env (общий секрет, генерён на сервере), EGRESS_PROXY=http://185.11.135.98:3128, ufw 9100:9199/tcp. (3) Смоук под сервисной учёткой бота: GET workspaces → configured (пусто), POST → fg-ws-<uid владельца> на порту 9100; ttyd 401 (BasicAuth) изнутри и снаружи, codex-cli 0.178.0, в контейнере HTTPS_PROXY, chatgpt.com 200 изнутри воркспейса. (4) Бот перегнан на пилот (v3.2, кнопка uw). Осталось до демо: auth.json коммунального Codex (владелец: codex login → scp /opt/fabric-gateway/auth/) — без него терминал жив, Codex не авторизуется. Грабля: COPY --chmod требует BuildKit (buildx на проде не установлен) — workspace/Dockerfile фабрики переписан под legacy-билдер (chmod до USER).
- 2026-12-16 (17:2x МСК, владелец «в кодекс зашел») — **auth.json коммунального Codex на проде — воркспейсы полностью живые**. scp auth.json → /opt/fabric-gateway/auth/; грабля: root:600 entrypoint от ws (uid 1000) не читал — воркспейс рестартил петлёй, канон `chown 1000:1000` (рунбук фабрики поправлен). Воркспейс владельца пересоздан (DELETE+POST: пароль ttyd меняется при каждом создании), смоук изнутри: `codex login status` = Logged in using ChatGPT, живой `codex exec` ответил (2 186 токенов) через egress ams. Демо-цепочка R-05 доказана до конца: бот → платформа → фабрика → воркспейс → терминал → Codex.
- 2026-12-16 (18:0x МСК, требование владельца «оболочка кодер воркспейс с возможностью выбрать инструмент, а не тупо вход в один инструмент») — **воркспейс = VS Code в браузере (code-server) с меню ИИ-инструментов** (fabric-gateway: образ пересобран, воркспейс владельца пересоздан). Образ: code-server (Coder) + Codex (коммунальный, вход настроен) + Claude Code через npm (claude.ai/install.sh с RU-IP отдаёт HTML-сайт — потому npm; вход своим ключом). Выбор инструмента: стартовый README (`workbench.startupEditor: readme`) + задачи Terminal → Run Task (tasks.json генерит entrypoint из установленных бинарей — отсутствующий не показывается); ttyd убран. Вход паролем (логин не нужен), API-поле login оставлено для совместимости; бот v3.3 (пароль без логина) перегонен на пилот, тесты 14+8 зелёные. Смоук: 302→/login внутри и снаружи, codex login status ok, claude 2.1.348. Грабли: кириллица в именах sh-переменных (dash), новые code-server без --bind (только --bind-addr), scp entrypoint не меняет образ. Мультидоступ к одному ключу: auth.json RO-томом во все воркспейсы (личные сессии, общий rate-limit).
- 2026-12-16 (16:5x МСК, слово владельца «НЕТ https://coder.com/ вот этот кодер») — **развёрнута сама платформа Coder** (self-host, то что на coder.com): контейнеры `coder` (ghcr.io/coder/coder, 0.0.0.0:7080→8080, docker.sock --group-add docker, сеть `coder`) + `coder-db` (postgres:16-alpine, volume coder_pgdata), первый юзер owner, шаблон `ai-factory` (адаптация официального examples/templates/docker — coder/templates файлы больше не отдаёт; репо coder/coder/main/examples/templates/docker) на образе abop-codex-ws:1: entrypoint образа переопределён init_script-ом агента, том→/home/ws/work (не /home/ws — вшит claude), /communal RO, egress squid ams, NO_PROXY с 5.129.192.63 (агент ходит к серверу напрямую), code-server `--auth none` 127.0.0.1:8080 + coder_app. Смоук: workspace owner/demo Started+HEALTHY, `codex exec` из Coder-воркспейса ответил (2 184 токена). Грабли: registry.terraform.io с RU отдаёт мусор → HTTPS_PROXY контейнеру coder (terraform-провайдеры через squid ams); docker.sock permission denied → --group-add; ENTRYPOINT образа уже `coder server` (аргумент не передавать); default-bind 127.0.0.1:3000 → CODER_HTTP_ADDRESS=0.0.0.0:8080; том в /home/ws/work создавался root (точки не было в образе) → вшита mkdir+chown 1000:1000 (иначе set -e startup-script падает на записи, HEALTHY false); code-server с `&` гасится агентом — только `exec` в конце startup_script. fabric-gateway f0a5eaa запушен (шаблон + образ + рунбук). Бот пока ходит в фабрику (91xx), интеграция бот↔Coder — по слову.
- 2026-12-16 (18:3x МСК, слово владельца «для входа требуеться почта — делай сразу кнопку вход через SSO или по моей же учетке которая автоматом прокидывается» / «скрипт подставляет данные из кейлока текущие в поля входа») — **SSO-вход в Coder учёткой ABOP: мост abop-coder-sso** (fabric-gateway, :7081, network host, python-stdlib). Форма → password-grant в Keycloak realm abop (127.0.0.1:8811, клиент abop-web — тот же путь, что /api/auth/login webapi) → гейт-лист allowed.txt (живой, без рестарта) → юзер Coder берётся/создаётся мостом (пароль юзер не знает, POST /api/v2/users c organization_ids) → серверный login → проброс Set-Cookie coder_session_token (порты не входят в область cookie, хост один) → 302 в дашборд. Отвергнут путь настоящего OIDC: требует публиковать Keycloak наружу и менять KC_HOSTNAME — issuer токенов ABOP/LUDA бы поехал, плюс контейнер kc без data-тома (H2 в слое). Пароль owner Coder ротирован (печатанный в чате умер); ротация ревокает сессии — админ-токен перелогинен. Воркспейс фабрики владельца на 9100 погашен и зачищен (слово владельца); фабрика жива для кнопки бота (91xx). Смоук e2e на выбрасываемом kc-юзере: 302+cookie, авто-юзер, me 200, чужие креды 401. fabric-gateway — коммит с мостом и рунбуком.
- 2026-12-16 (21:0x МСК, слово владельца «запустить оттуда кодекс \ опенкоде и подключить гит в этом же контейнере… почти не осталось памяти — проведи чистку… и можно сделать кнопку запуска тонкого клиента абоп») — **воркспейс Coder: opencode + git-репо + кнопка тонкого клиента; чистка server-1**. Образ abop-codex-ws:1 пересобран (+opencode-ai в npm); шаблон ai-factory: git init/config при старте (GIT_AUTHOR_NAME/EMAIL из владельца воркспейса, fallback ABOP Workspace), tasks.json 4 записи, coder_app «ABOP тонкий клиент» (external → :8091/desktop-ui). Тонкий клиент: ссоПодхват13 в wire113.js подхватывает cookie abop113.atok/rtok (их кладёт SSO-мост при входе: Path=/, Max-Age=7200, хост общий 5.129.192.63 — порты в cookie не входят) → tokSave13 в localStorage → checkMe без модалки; cookie после подхвата чистятся. Хот-файл — docker cp В КОНТЕЙНЕР abop-webapi (/app/desktop/ui; /opt/abop на диске — другая копия, webapi отдаёт из образа). Чистка server-1: 99%→83% (927M→14G free) — stopped-контейнеры twenty-*/elastic (red-team НЕ тронут), 205 dangling-образов, build-cache, /tmp; список «образы без контейнеров» по тэг-матчингу ненадёжен — не использовался. ГЛАВНАЯ грабля дня: `coder templates push` читает копию `coder:/tmp/coder-template` (scp на сервер её не обновляет) — стэил-копия тихо запушила старый startup_script, воркспейсы на «новой» версии запускали старый скрипт; `coder update` не лечит. Канон: docker cp → push → templates pull + grep маркера → delete + volume rm + create. Смоук: e2e моста 302 + coder_session_token + abop113.atok/rtok; воркспейс: .git авто-создан, git user = Владелец/owner@engineer-ai.pro, codex 0.178.0 / opencode 1.19.6 / claude 2.1.348, tasks 4, code-server 302, apps = code-server + «ABOP тонкий клиент»; HTTP-отдача wire113 содержит ссоПодхват13. Правки ABOP (wire113) — в рабочей копии до слова; fabric-gateway — коммит по слову деплоя.
- 2026-12-16 (18:1x–18:2x МСК, слово владельца «вынести иконкой кодекс + опенчамбер с выбором доступных моделей?») — **иконки Codex и opencode-чата в дашборде Coder + модели коммунально через шлюз R-04 + SSE-стрим** (fabric-gateway запушен; правки ABOP — в рабочей копии до слова). (1) Apps: `codex` (command-app, строка не список — провайдер требует string) и `opencode-web` (url-app → opencode web 8090, setsid-выживание). (2) Коммунальный вирт-ключ vk-c0a3f6c5 «coder-workspace» (bot.onboarding, без лимита ₽/день; чеканен login+POST /api/llm/keys, значение на прод не печаталось) → /opt/fabric-gateway/auth/abop.key 600 1000:1000 → /communal; генератор abop-opencode-conf.sh в образе: /models → opencode.json (провайдер abop, openai-compatible, 600). (3) Шлюз: v1_chat при stream=true — SSE OpenAI-чанками (opencode стримит ВСЕГДА, 422 его ломал): префлайт (гейт/квота/политика) ДО заголовков — 401/403/422/402 честные, не внутри потока; первый чанк role+content, дельты, финал usage+cost_rub+[DONE]; отказ upstream — возврат резерва + error-чанк; clients.chat_stream — каскад-параметр (сужение allowlist как в чате платформы). (4) Фикс ПРОД-бага: llm_keys._КОЛОНКИ была СТРОКОЙ (склейка строк в питоне) — .index('allowed_models') давал позицию СИМВОЛА 85, r[85] → IndexError на ВСЕХ keyed-чтениях (GET /models под ключом = 500 с утра); стал кортеж имён. Сторожа: SSE-чанки/usage, 401 до потока, тип-тест кортежа; 39 passed. Прод: llm_keys+llm_pools+clients задеплоены deploy-webapi.sh (health-ok). Воркспейс owner/demo пересоздан (версия cooperative_butler83, образ 30fff834db3e): apps 4, конфиг 600 с провайдером abop, opencode web 200, `opencode models abop` — 9 моделей шлюза, живой прогон `opencode run --model abop/standard` → ответ «Да» (SSE-цепь доказана). Подписка ChatGPT ≠ API: в чат-UI её не заводим — только Codex CLI (OAuth); роутинг по ролям = вирт-ключи с политикой на шлюзе (R-04), не в чате.
- 2026-12-16 (22:xx МСК, слово владельца «коммит и деплой» + репорт из браузера «codex — no complete local package… opencode — тёмный экран») — **выкат 5a839f6 (SSE-стрим + фикс llm_keys) + обе иконки починены; ИНЦИДЕНТ: tar-деплой затёр продовый .env**. ABOP 5a839f6 (11 файлов: llm_keys, llm_pools, clients, tests ×2, wire113, docs ×3, devlog ×2) запушен и выкачен deploy-webapi.sh, health-ok. Codex: standalone musl-бинарь без npm-пакета не умеет background-server → обёртка codex-shim.sh (--no-daemon; бинарь→codex-bin), TUI чист, `codex exec` → «Жив!». opencode-чат: тёмный экран = клиент зовёт API по абсолютным путям под path-префиксом кодера → иконка external на новый прокси SSO-моста :7082 (cookie abop113.atok → me-валидация + email из клеймов JWT → users.json → docker.sock по метке coder.owner → контейнер:8090, Host: localhost:8090 — opencode вешает запросы с чужим Host; SSE стримятся); opencode web → --hostname 0.0.0.0. E2E на выбрасываемом юзере: логин 302 → чат → «Да», полный клинап. ИНЦИДЕНТ: мой tar из рабочей копии включил локальный dev .env и затёр продовый (SCIM_TOKEN, ORG_LOGIN, WS_FACTORY(+TOKEN), SMTP_HOST, BOT_SECRET молча пропали; health-ok их не проверяет — увидел по SCIM 503). Восстановлен из /opt/abop/.env.bak-20261216 + ключи из factory.env; webapi перезапущен, SCIM/org-login проверены. Канон: tar-деплой ВСЕГДА `--exclude '.env*' --exclude claude-sessions --exclude .git`; после деплоя сверять `docker exec abop-webapi env | grep -oE '^[A-Z_]+='`. Грабли: воркспейс-конфиг opencode, сгенерённый в окно сломанного env, терял модели → перегенерация abop-opencode-conf.sh + рестарт opencode web; `pkill -f "opencode web"` в том же sh -c убивает сам shell — разносить по docker exec. fabric-gateway 7ce4228 (шаблон 7082-external, мост с docker.sock, рунбук с граблями). Списание Codex — квоты подписки ChatGPT (OAuth auth.json, коммунальный RO-том /communal), НЕ API-токены; opencode-чат — вирт-ключ шлюза (₽ платформы).
- 2026-12-17 (10:0x–11:3x МСК, слово владельца: «chatgpt-auth.json завести в пул LLM Proxy» + «есть такой прокси надо переиспользовать в нашем LLM Proxy с ротацией ключей») — **LLM Proxy: подписка ChatGPT и GLM-5.4 в реестре и пуле standard**. Адаптер = прокси glm-proxy-kit с добавленным OpenAI-фронтом (fabric-gateway/llm-proxy, контейнер abop-llm-adapter на server-1: node:20-alpine, host-сеть, 127.0.0.1:3456, egress CONNECT через squid ams, auth.json = копия коммунального аккаунта; рунбук и топология — fabric-gateway/DEPLOY.md «LLM-адаптер подписки»). Версия codex_cli_rs поднята 0.55.0 → 0.178.0 — каталог моделей тарифа гейтится версией: на 0.55.0 все слаги «not supported», на 0.178.0 живы gpt-6.2-sol и gpt-5.6-luna (живые вызовы). Регистрация (exec providers_store+admin_store, editor owner-17.12-kit-proxy): провайдер chatgpt-sub (base http://127.0.0.1:3456, front_key в vault; модели gpt-6.2-sol + gpt-5.6-luna, цены None — подписка), GLM +glm-5.4 + учётка zai-kit (ключ кита — ротация ключей = llm_accounts P2-7, round-robin + cooldown; vault-ключ провайдера в резерве), пул standard = deepseek/deepseek-v4-pro → GLM/glm-5.4 → local/qwen3-30b-a3b → chatgpt-sub/gpt-6.2-sol (подписка — последний рубеж, квоту щадим; deepseek первым по решению 15.12 — сохранено). Смоук: clients.chat GLM/glm-5.4 → «Жив», chatgpt-sub/gpt-5.6-luna → «жив», каскад печатан. Решение 17.12: подписка в пуле через адаптер — переопределяет «в чат-UI не заводим» 16.12 (то было про прямое подключение без адаптера). Грабли exec-скриптов: кэш providers_store грузится в lifespan — в голом exec нужен await перезагрузить() (симптом: улет в RouteAI); GLM-5.4 reasoning — max_tokens 16 съедается мышлением → «пустой content» (брать ≥256). Проверка: opencode models abop; abop/standard — каскад; model=chatgpt-sub/gpt-5.6-luna — прямой вызов подписки. Не закоммичено: fabric-gateway llm-proxy/ (до слова), docs/DEPLOY.md журнал.
- 2026-12-18 (16:2x–17:3x МСК, слово владельца: «проверь переданные abop-98 правки … исправь если надо и кати сами и выпускай новый релиз после») — **релиз desktop-v1.0.70 = карточка доказательств F09 + выкат `9493bee` на прод**. F09 собран изолированно от опубликованного v1.0.69 (`release/f09-only-1.0.70`, `5ba8a6e`) и смержен в main (`--no-ff`, `9493bee` = origin/main); тег и коммит — по этому слову, macOS — dispatch `mac=true, publish=true` на тег через 8 минут после Windows. Перед коммитом исправлено: дубль записи в RELEASE_DISCIPLINE и нечестный счётчик пакетной разметки (тост «Размечено: N» при нуле решённых — `wire113.js liveMarkGo13` считает по `решено` сервера, тест `test_разметка_пакетом_считает_решённые`). Перед выкатом дрейф прода сверен с HEAD по md5 с нормализацией CR: контейнер == дерево, прод == `4015ed8` по всему коду, чужих незакоммиченных правок на проде нет → катил полный `git archive` коммита; отклонил оверлей только F09-файлов — он не даёт «прод = коммит». `.env` не тронут (md5 до/после равен, 79 переменных), файлы F09 в контейнере байт-в-байт с коммитом, бандл `7ad110e24a72` (75 файлов, `core/evidence09.js` в бандле), health-ok. Открыто (не F09): `/openapi.json` падает с `PydanticUserError` ForwardRef('StreamingResponse') с 15.12 (`desktop_compat.py:211` + `from __future__ import annotations`; воспроизводится на `d7b4401` без F09) — чинится снятием строковой аннотации, по слову; G11 (`decide-batch` без проверки отдела) остаётся вратами плана прав.
- 2026-12-19 (20:2x МСК, слово владельца «коммит релиз деплой») — **релиз desktop-v1.0.73 + выкат `4839a8f` на прод**. Повод: сайдкар 1.0.72 вешал весь десктоп после истечения access-токена (`org_refresh` → `_заголовки` → `auth.token` → `refresh` под нерекурсивным замком — дедлок пула потоков; «не открывается после перезагрузки», реестр клиентов не приходил), тонкий клиент вместо реестра клиентов получал 501 (`desktop_compat` без маппингов `/api/modules/clients/*`), а без `ok:true` оболочка `loadClients13` молча оставляла демо-клиентов. Фикс: `b32ffea` (сайдкар: вход/продление/выход без Bearer + повторный вход в `refresh()` из того же потока = отказ; compat: 5 маппингов клиентов + обёртка `{ok:true}`), регрессии в `test_desktop_org_login.py` и `test_desktop_web_compat.py`; бандл UI не менялся. Прод-данные: 3 активных клиента в PG, ручка отдаёт 3. Выкат: дрейф [3] 0, архив без `ops/`, образ-отката `abop-webapi:prev-9d916c8`, health-ok, md5 `desktop_compat.py` = `ba8cacd8…`, клиентские маршруты анонимно 401 (не 501), `.env` не тронут (md5 совпал), tracebacks 0, `.deployed-commit` = 4839a8f. Релиз: тег `desktop-v1.0.73` на `4839a8f`, Windows — `v1.0.73` (Setup 177 МБ, blockmap, latest.yml); macOS — dispatch `mac=true, publish=true` (run 50517209019).
