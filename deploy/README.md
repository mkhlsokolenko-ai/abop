# ABOP: установка одной процедурой (P1-3)

Топология стенда — `docker-compose.yml` в этом каталоге. Одна команда поднимает **ядро**
(Postgres + Web API); остальные контуры включаются профилями, чтобы первый запуск не требовал
трёх серверов и десяти паролей.

## Что нужно

- Docker 24+ и Compose v2 (`docker compose version`);
- 4 ГБ RAM и 10 ГБ диска на ядро (Loki/Redpanda — отдельно, см. профили);
- ключ провайдера моделей (RouteAI) **или** свой OpenAI-совместимый LLM.

## 60 секунд до рабочего стенда

**В 2 клика** (ранбук): пароль и `.env` сгенерирует скрипт — редактор не нужен.

```bash
bash deploy/quickstart.sh     # клик 1: .env + ядро + health
# клик 2: открыть http://127.0.0.1:8091/
```

Явная процедура (то же самое по шагам, для понимания):

```bash
cd deploy
cp .env.example .env
# впишите два значения: PG_PASSWORD и ROUTEAI_API_KEY
docker compose up -d --build
curl -s http://127.0.0.1:8091/api/health   # {"ok":true,...}
```

Откройте <http://127.0.0.1:8091/> — это веб-интерфейс ABOP.

**Обязательных значений два.** `PG_PASSWORD` — пароль базы стека (из него собирается
`POSTGRES_DSN`, отдельно его писать не нужно). `ROUTEAI_API_KEY` — без него стенд поднимется,
но прогоны честно скажут «модель не настроена»: пустой ключ не выдаётся за работу.
Всё остальное (очередь, фенсинг, песочница, лимиты) имеет умолчания в `server/config.py`
и меняется в `.env` по мере надобности. Полный список — `docs/DEPLOY.md` §6.

## Вход

По умолчанию `ABOP_DEV_AUTH=1` и порты слушают **только 127.0.0.1**: локальный первый стенд
не должен оказаться в интернете с анонимным администратором. Для общего стенда:

1. поставьте `ABOP_DEV_AUTH=0` и укажите `KEYCLOAK_ISSUER` / `KEYCLOAK_JWKS_URI` /
   `KEYCLOAK_AUDIENCE` (realm — `keycloak/realm-export.json`);
2. поднимите профиль `auth` и смените `KC_ADMIN_PASSWORD` (тот же пароль читают админ-панель
   и SCIM: `KC_ADMIN_PASS` собирается из него в compose);
3. для провизионирования из IdP задайте `SCIM_TOKEN` и направьте IdP на `/scim/v2`
   (`docs/ABOP_API.md` §1.1; группы = уровни ролей, отдел — enterprise-расширение);
4. откройте порты осознанно: `ABOP_PORT=0.0.0.0:8091` (или поставьте TLS-прокси впереди).

## Профили

| Профиль | Что поднимает | Зачем |
|---|---|---|
| — (ядро) | `postgres`, `webapi` | Прогоны, чат, HITL, находки, экраны |
| `auth` | `keycloak` | Прод-вход вместо `ABOP_DEV_AUTH=1` |
| `obs` | `prometheus`, `grafana`, `loki`, `tempo` | Метрики, дашборды, логи и трейсы по `trace_id`; ссылки в рейле «наблюдаемость» оживают |
| `bus` | `redpanda`, `connector` | События систем и команды навыков через шину |

```bash
docker compose --profile obs up -d        # + наблюдаемость
docker compose --profile auth up -d       # + Keycloak
docker compose --profile bus up -d        # + шина и коннектор
```

Grafana — <http://127.0.0.1:3300> (admin / `GF_ADMIN_PASSWORD`, по умолчанию `changeme` —
смените). Datasources `Loki` и `Tempo` провижинятся автоматически: ссылки Loki/OTel в рейле
находят их по имени. Трейсы включаются `ABOP_OTEL_URL=http://tempo:4318` в `.env` — без неё
спаны не рождаются (накладных расходов нет), а Grafana честно скажет, что трейса нет.

## Данные и обновление

- Постоянные тома: `abop_pg` (журналы/настройки), **`abop_ape`** (канонический store Data Plane:
  рецепты, коннекторы, память), `abop_grafana`/`abop_loki`/`abop_redpanda` (профили).
- `abop_ape` назван явно: пересоздание стека и смена проекта Compose его не теряют.
- Обновление кода: `git pull && docker compose up -d --build webapi` — Postgres и том не трогаются.
- Бэкап: `docker run --rm -v abop_ape:/data -v "$PWD":/backup alpine tar czf /backup/ape.tgz -C /data .`
  и `pg_dump` по базе `abop` (см. `docs/DEPLOY.md` §7б).

## Почему Compose, а не Helm сейчас

`P1-3` назывался «Helm / однокомандная упаковка». Кластера Kubernetes у продукта нет ни на проде,
ни у заказчика; непроверенный чарт дороже отсутствующего. Приёмка — «стенд поднимается одной
процедурой по документу» — закрыта этим каталогом. Helm появится вместе с k8s-целью и повторит
ту же раскладку сервисов (`webapi`, `connector`, `obs`, `bus`) с values вместо `.env`.

## Проверка пакета в CI

`tests/test_deploy_package.py` держит обещания этого документа: тома (`abop_ape`), healthcheck,
существование Dockerfile-ов, минимальный набор `.env.example` и то, что каждая переменная
из `.env.example` действительно читается кодом.
