# Коннектор-воркер: команды навыков через шину (2026-09-26)

Место: сервер-2 `201.51.5.24`, контейнер `abop-connector` (образ из `connector/`, том `abop_connector`, env `/opt/abop-connector/systems.env`), рядом с Redpanda. Метрики и здоровье: `http://127.0.0.1:9105/healthz`, `/metrics` (Prometheus).

## Поток

```
навык ──bus_publish──▶ governance (ABAC системы, режим навыка, HITL) ──▶ abop.<система>.commands
                                                                              │
                             abop.<система>.events ◀── command.done / command.failed ◀── коннектор (адаптер)
                                                                              │
                                                                          abop.dlq (после ретраев)
```

1. **Публикация под governance** (`server/skill_tools.publish_command_governed`): система должна быть в реестре и доступна семье агента (`access.can_reach_system`); навык в режиме `action` публикует сразу, в режиме `write` или при `payload.hitl=true` создаётся заявка HITL канала `command`, оператор одобряет в UI → `hitl_approve` публикует команду. Аналитик/навык не держит секретов внешних систем.
2. **Исполнение** (`connector/worker.py`): consumer-group `abop-connectors` на `^abop\..+\.commands$`, at-least-once + дедуп по `id` команды (SQLite в `/data`), ретраи на сеть/5xx (`ABOP_CONNECTOR_RETRIES`, по умолчанию 3), commit после батча.
3. **Ответ**: событие `command.done` (payload `{command_id, command_type, result, actor, ms}`) или `command.failed` (`error`) в `abop.<система>.events`; сбой дополнительно в `abop.dlq` с заголовками `source-topic`, `error`, `x-trace-id`, `command-id`. Служебные `command.*` не будят event-триггеры агентов, если триггер не подписан на этот тип явно (`event_type`).

## Что коннектор умеет писать (19.10.2026)

| Система | Команда | Ключ | Состояние |
|---|---|---|---|
| redmine | `issue.create` | `REDMINE_API_KEY` | работает |
| openproject | `task.create` | файл или `OPENPROJECT_TOKEN` | работает |
| bookstack | `page.publish` | `BOOKSTACK_TOKEN` | работает |
| mailpit | `email.send` | — (SMTP) | работает |
| 1c | `export.request` | — (файл заявки) | работает |
| dolibarr | `invoice.create` | `DOLIBARR_API_KEY` | работает |
| minio | `object.put` | `MINIO_KEY`/`MINIO_SECRET` | работает (проверено по шине) |
| nocodb | `row.create` | `NOCODB_TOKEN` | адаптер есть, ключ не заведён |
| gitea | `issue.create` | `GITEA_TOKEN` | адаптер есть, ключ не заведён |

Правило, которое сторожит `tests/test_systems_wiring.py`: каждая система реестра объявляет роль
(источник / приёмник / оба / сервис / инфраструктура), у приёмника обязан быть адаптер, а у
адаптера — система в реестре. Иначе команда уходит в шину и умирает в DLQ, а снаружи это выглядит
как молчание платформы.

`minio/object.put` подписывает запрос SigV4 своими силами — в образе нужен один PUT, а не SDK.
Грабля: подписывать нужно УЖЕ закодированный путь, иначе имя объекта с кириллицей или пробелом даёт
`SignatureDoesNotMatch` (http-клиент кодирует путь сам, и подпись по сырому не сходится).

## Адаптер проектного сервера (`openproject/task.create`)

Добавлен 19.10.2026 вместе с доставкой поручений из справки о смещении сроков. Создаёт задачу в
бэклоге проектного сервера (аналог Jira на стенде) и возвращает ссылку на неё в заявку.

| Настройка | Значение по умолчанию | Зачем |
|---|---|---|
| `OPENPROJECT_BASE` | `http://5.129.192.63:8096` | адрес проектного сервера |
| `OPENPROJECT_TOKEN_FILE` | `/app/secrets/openproject_token` | ключ API файлом (права 600): его нет ни в `docker inspect`, ни в логах |
| `OPENPROJECT_TOKEN` | — | запасной путь, если файла нет |
| `OPENPROJECT_PROJECT` | — | проект-приёмник, если его не указала команда (на стенде `pr2930`) |

Две грабли, вынесенные в текст ошибки: `403` здесь значит «ключ принят, прав нет» — в проекте
выключен модуль задач либо ключ выписан пользователю без членства. Пишется **только задача**:
даты плана адаптер не трогает, перенос срока утверждает приёмочная комиссия.

Раскатано 19.10.2026: образ пересобран на server-2, ключ и проект-приёмник (`pr2930`) добавлены в
`/opt/abop-connector/systems.env`. Путь проверен целиком — «да» оператора → `abop.openproject.
commands` → задачи `/work_packages/47` и `/48` за 1,6 с и 0,5 с.

> Грабля запуска: контейнер коннектора работает в `--network host` — в `systems.env` брокер указан
> как `127.0.0.1:9092`. Если поднять его с `-p 9105:9105` в бридже, loopback внутри контейнера
> перестаёт быть хостом, и воркер падает в цикле с `Unable to bootstrap from [('127.0.0.1', 9092)]`.

Доступ к server-2 — прыжком через server-1 (`ssh -o ProxyCommand=... root@201.51.5.24`): порт 22
там открыт только для server-1, а ключ подходит тот же.

## Адаптеры

| Система | Тип команды | Payload | Результат |
|---|---|---|---|
| redmine | `issue.create` | `subject, description, project?, priority_id?` | `issue_id, url` |
| bookstack | `page.publish` | `title, html \| markdown, book_id?` | `page_id, url` |
| mailpit | `email.send` | `to, subject, body, html?` | `to, via, web` |
| 1c | `export.request` | произвольная заявка на выгрузку | `request_id, path` (JSON в `/data/1c-requests`, читает процесс на стороне 1С) |
| любая | `echo` | любой | эхо (диагностика) |

Секреты только у коннектора: `REDMINE_BASE/REDMINE_API_KEY/REDMINE_PROJECT`, `BOOKSTACK_URL/BOOKSTACK_TOKEN`, `MAILPIT_HOST/MAILPIT_PORT`, `ABOP_KAFKA_*`. Адреса систем для сервера-2 — публичные (`http://5.129.192.63:3000`, `:6875`, `:1025`), не `127.0.0.1` из `.env` сервера-1. `ABOP_CONNECTOR_DRY_RUN=1` — ничего наружу, только события.

Внешний менеджер (P0-4, 05.12): при `ABOP_SECRETS_BACKEND=vault` коннектор при старте читает KV-путь `ABOP_CONNECTOR_VAULT_PATH` (по умолчанию `connectors`) из `VAULT_ADDR` с `VAULT_TOKEN` — плоский словарь «имя env → значение»; `systems.env` тогда хранит только не-секретные адреса. Явно заданный env сильнее менеджера. Недоступный Vault при включённом бэкенде — выход коннектора (fail-closed), а не работа без ключей.

## Проверено на стенде 26.09

`POST /api/bus/publish` → `redmine/echo` — `command.done` за 5 мс; `mailpit/email.send` — письмо в Mailpit; `redmine/nope.do` — `command.failed` + запись в DLQ с текстом ошибки; `redmine/issue.create` и `bookstack/page.publish` — реальные задача и страница (см. ниже в отчёте сессии). Триггеры на `command.*` не сработали (`fired: 0`).

## Эксплуатация

- Логи: `docker logs abop-connector` (JSON-строки `connector.started/done/failed/duplicate`).
- Новый адаптер = функция `async def f(payload) -> dict` + запись в `ADAPTERS[(система, тип)]`; временные ошибки — `raise Transient(...)`.
- Повторная доставка одной команды (ребаланс, рестарт) не создаёт дубля: id хранится в `/data/connector.sqlite`.
- DLQ читается `GET /api/bus/dlq` (support+) с отметками разбора; **страница «Настройки → Шина» в веб-админке**: состояние шины, топики систем с хвостом, DLQ с кнопками «Повторить команду» (`POST /api/bus/dlq/replay` — новый id, коннектор исполнит) и «Списать» (`POST /api/bus/dlq/ack`). Kafka-сообщение не удаляется, отметка живёт в `dlq_acks` (partition:offset).

## Наблюдаемость (Grafana, 27.09)

Prometheus сервера-1 (`ops/prometheus.yml`) собирает три цели: `abop-webapi` (:8091/metrics), `redpanda` (сервер-2 :9644/public_metrics, admin API Redpanda; порт опубликован Docker и открыт в DOCKER-USER только для сервера-1) и `abop-connector` (сервер-2 :9105/metrics; INPUT-правила: только сервер-1 и loopback). Дашборд `abop-overview` получил секцию «Шина (Redpanda · сервер-2) и коннектор-воркер»: брокер/коннектор up, команд исполнено/с ошибкой, DLQ (ABOP + коннектор), максимальный лаг консьюмеров по топикам `abop.*`, сообщения/с по топикам и событиям систем, команды по типам, записи/чтения и p99 брокера, память/диск/недореплицированные партиции. Метрики самого ABOP по шине: `abop_bus_messages_total{topic}`, `abop_bus_events_total{system}`, `abop_bus_errors_total`, `abop_bus_dlq_total{source}`; коннектора: `abop_connector_{consumed,done,failed,dlq,duplicate}`, `abop_connector_commands_total{kind}`.

⚠️ У `redpanda start` этой версии нет флага `--admin-addr` (контейнер уходит в рестарт-цикл) — admin API и так слушает 0.0.0.0:9644 внутри контейнера, достаточно `-p 9644:9644`.
