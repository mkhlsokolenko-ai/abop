# Devlog — abop


> (Записи старше перенесены в devlog-archive.md)

- Валидация бота владельцем (кнопочный флоу); очередь ams-релея после ретрая Gmail
- ТГ-бот v2: 2FA при выдаче, заявка от данных сотрудника, воркспейсы фабрик (ROADMAP_2027)
- Хвосты: dizork-дубль в realm abop, ABOP_EXTRA_JWKS снять после переезда всех, R-05 пилот, Vast-кредит

## 2026-12-16 15:50 · session-20261216-1550.md

### Решения
- Канон-вход Димы = dmitry.sokolov1000@gmail.com (владелец): ноль UPDATE в БД, dizork удаляем; PKCE-кнопка = курсовой realm — источник «ни роли, ни чатов»
- 2FA — кнопкой на карточке юзера (не при выдаче): юзер уже создан, админ решает точечно; requiredActions передаются полным списком (PUT KC перезаписывает)
- Серверные PATCH-ручки users тестами фейка KC не покрыты (канон проекта — смоук на проде); бот покрыт

### Исправления
- `ops/onboarding_bot/bot.py:485` — вычищен дубль старой queue/grant/deny-блока после вставки админ-гейта v3
- up:-ветка бота: юзеры_платформы() после успешной смены пароля обёрнут в try (падение не глотало пароль)
- тест 2FA: журнал посланных чистится перед не-админ-шагом (старые админские сообщения ловились фильтром)

### Саммери
# Сессия 16.12 (3-я часть): бот v3 → хвосты → 2FA+/find → выкат

## Goal
Дописать бот v3 (/list, управление юзерами), закрыть хвосты (dizork, Vast, слайд 03, tmp-каталоги), дать 2FA и /find; выкат на прод и пилот.

## Done
- Бот v3 (421cf9a, пилот): /list по 6/стр с ◀/▶ и фильтрами роль/отдел (stateless `l:<стр>:<роль>:<отл>`), карточка юзера (роль/отдел/enable/пароль/сессии существующими ручками), /stats; вычищен дубль старой queue-ветки; лимит callback_data 64 байт учтён (длинные отделы не рендерятся)
- Тесты бота 11 → 12 поведенческих (пагинация/фильтры, карточка/PATCH, пароль, сводка, гейт, 2FA, /find)
- Дима (по слову «dmitry.sokolov1000@gmail.com»): dizork в realm abop удалён SCIM DELETE 204 (у него 0 данных; курсовой не тронут); чаты 29 тредов уже на sub почтового входа — переносов не нужно; ABOP_EXTRA_JWKS снимем после живого входа Димы
- Хвосты: Vast-кредит 0 (инстанс ape-qwen30b stopped, не капает; пополнение — карта владельца, потом `vast_schedule.sh start`); слайд 03 инвестор-деки дополнен по W0-аудиту (дека в `docs/deck/ABOP_Investor_Deck.pptx`, c239edd); `_pdf_tmp`/`_masterplan_tmp` удалены
- Выкат d5d4ca2 (по слову «коммит и деплой и дальше по плану»): PATCH /api/admin/users `{"totp":bool}` → required-action CONFIGURE_TOTP; ответ и GET users несут `totp`; бот v3.1 — кнопка 🔐 2FA на карточке + `/find <строка>`; полный парк 3730 passed, tar-деплой health-ok, смоук totp у всех 8 юзеров, бот на пилоте Up

## In progress
- Ждём владельца: AAAA `mail.engineer-ai.pro → 2a03:6f02::1:96b5` (последняя DNS-запись для Gmail, SPF/DKIM/PTR уже стоят); вход Димы email-учёткой → снятие ABOP_EXTRA_JWKS; пополнение Vast

## Next steps
- По слову: AAAA → тест письма (ждём 250 sent в логе ams); живой вход Димы → выкат снятия extra-JWKS; заявка от данных сотрудника (спонсор recommends); 2FA-галка в карточке заявки
- Почта-мелочь: bounce-очередь ams (deferred на engineer-ai.pro:25, истекут сами; при желании — MX/null-route)

## 2026-12-16 15:00 · session-20261216-1500.md

### Решения
- (слово владельца «делай сразу в новом проекте не клоди в абоп») демо-контур = отдельный репо fabric-gateway; в ABOP только ручка-мост и кнопка бота
- Фабрик на stdlib-http + docker CLI в образе docker:cli: webapi докера не имеет — фабрик отдельным контуром с docker.sock; FastAPI не тянули (ноль зависимостей, меньше поверхность)
- Вход юзера: ttyd BasicAuth `ws`/<hex-токен>, пароль в env контейнера (виден только фабрику/inspect на хосте); идемпотентность создания по имени fg-ws-<uid>
- auth.json коммунального аккаунта — RO-том /communal, копия в $HOME при старте: общий вход, локальные сессии/refresh, том не перезаписывается
- Контур «без обвязки» осознанно: нет квот/TLS/TTL/шлюза, WS_MAX=20; подписка≠API — ToS-риск, банку не обещать (R-05)
- egress — env-крючок EGRESS_PROXY (RU-IP прода блокируется ChatGPT; кандидат squid на ams 185.11.135.98; без прокси Codex не авторизуется)

### Исправления
- factory.py docker(): FileNotFoundError/TimeoutExpired → RuntimeError (первый смоук ронял запросы необработанным traceback-обрывом); сбои docker → 502, кривой uid → 400
- healthz: docker-недоступность не 5xx-обрыв — ok:false в теле 200

### Саммери
# Сессия 16.12 (4-я часть): демо-контур вторника — fabric-gateway

## Goal
Воркспейс-фабрика Codex для демо холдингу (вт 22.12): «регистрация ботом → веб-платформа →
права → воркспейс в докере с коммунальной подпиской ChatGPT → работа в Codex».

## Done
- **fabric-gateway** (новый проект, Desktop/fabric-gateway → github.com/mkhlsokolenko-ai/fabric-gateway, git init + origin, коммит/пуш — по слову): образ `abop-codex-ws:1` (workspace/Dockerfile: debian-slim + Codex CLI musl-бинарь + ttyd + git, юзер ws; entrypoint.sh копирует RO-том /communal/auth.json в $HOME — общий вход, личные сессии); фабрик factory/factory.py (python-stdlib на docker:cli, без FastAPI — ноль зависимостей): POST /ws {uid} идемпотентно (fg-ws-<uid>, порты 9100+, WS_MAX=20, пароль hex в env WS_PASS), GET /ws, DELETE, healthz; гейт X-Factory-Token; deploy.sh + factory.env.example. Смоук локально: гейт 401, bad-uid 400, docker-сбои 502 JSON без обрывов.
- **ABOP-интеграция**: server/routes/workspaces.py — POST/GET/DELETE /api/admin/workspaces (support+, аудит, 501 без env ABOP_WS_FACTORY — паттерн SCIM; сбои фабрики 502 с её текстом); web_api.py подключение (после admin); tests/fixtures/routes.json +3 ручки (снимок перегенерен, инвентарь 4 passed); docs/ABOP_API.md — контракт.
- **Бот**: карточка юзера — кнопка «⌨ Воркспейс (Codex)» uw:{uid} (bot.py карточка + ветка uw в обработчике + гейт-список); тесты tests/test_onboarding_bot.py +2 (кнопка→POST→ссылка+пароль; отказ фабрики сообщается).
- Полный парк: **3740 passed + 1 xfailed** (было 3730; +8 workspaces, +2 бота).
- Доки: DEPLOY.md (ABOP) — раздел 6у + запись журнала 14:2x; docs/DEMO_2026-12-22.md — сценарий 5 шагов с готовностью, чек-лист блокеров, рамки честности.

## In progress
- Ждём слово владельца: коммит+деплой ABOP-интеграции, развёртывание фабрика на проде (bash factory/deploy.sh), пуш fabric-gateway; от владельца: auth.json коммунального ChatGPT (codex login → scp) и решение по egress

## Next steps
- По слову: выкат ABOP (роут+бот) путём А + перегон бота на пилот; scp fabric-gateway на /opt/ проде, deploy.sh, factory.env (FACTORY_TOKEN=ABOP_WS_FACTORY_TOKEN в .env ABOP)
- Живой тест до вторника: кнопка бота → воркспейс → `codex` в терминале отвечает; если egress не успеть — демо пункта 4 в усечённом виде (контейнер+терминал живы, вход Codex честно «блокировка RU-IP»)
- Хвосты прошлой сессии: вход Димы живой → снять ABOP_EXTRA_JWKS; AAAA mail → тест письма; Vast-пополнение

## 2026-12-16 15:05 · session-20261216-1505.md

### Решения
- (слово «делай сразу в новом проекте не клади в абоп») контур = отдельный репо fabric-gateway; в ABOP только ручка-мост и кнопка бота
- Фабрик — python-stdlib на docker:cli, без FastAPI (webapi докера не имеет — фабрик отдельным контуром с docker.sock)
- Вход юзера: ttyd BasicAuth ws/<hex>; идемпотентность по fg-ws-<uid>; auth.json — RO-том, копия в $HOME (вход общий, сессии личные)
- Контур «без обвязки»: без квот/TLS/TTL/шлюза, WS_MAX=20; подписка≠API — ToS-риск, банку не обещать (R-05)
- **Демо-план по слову владельца**: юзера заводим живьём на встрече; воркспейс = рабочий стол с иконками → **webtop (KasmVNC/XFCE)** вместо ttyd (кликами: Codex, opencode, VS Code/code-oss, GitHub); device-flow GitHub как «иллюзия 2FA» (токен юзера, наследование прав — что может его токен, может агент); автоклон testing-demo со всеми ветками после device-flow
- **Egress = QwoVPS-пул, без новых аренд**: узлы ams-1/fra-1 живут (Xray/Hysteria, маскировка); на проде sing-box-шлюз-контейнер (http-inbound docker0:3128 → узел), воркспейсы получают HTTPS_PROXY; VPN на машине юзера НЕ нужен — туннель юзер не видит; токены QwoVPS в контейнеры НЕ попадают. KG-аренда — только позже по R-05 (если DC-IP режут)
- SSO-ключ Codex — RO-том /communal → копия в $HOME; GitHub-токен НЕ передаём — device-flow live
- testing-demo — приватный: «наследование прав» честное (без токена репо нет, с токеном — ветки сразу)

### Исправления
- factory.py docker(): FileNotFoundError/TimeoutExpired → RuntimeError (смоук ронял запросы traceback-обрывом); сбои docker → 502, healthz не 5xx
- seed-репо: .gitignore сам себя игнорировал (строка «.gitignore» внутри) — заменён на pyc/venv
- _tmp_repo удалялся «Device busy» (bash держал cwd) — вышел из каталога и удалил

### Саммери
# Сессия 16.12 (4-я часть): демо-контур вторника — fabric-gateway

## Goal
Воркспейс-фабрика Codex для демо холдингу (вт 22.12): «регистрация ботом → веб-платформа →
права → воркспейс в докере с коммунальной подпиской ChatGPT → работа в Codex».

## Done
- **fabric-gateway** (Desktop/fabric-gateway → github.com/mkhlsokolenko-ai/fabric-gateway, git init+origin, коммит/пуш — по слову): workspace/Dockerfile (Codex CLI musl + ttyd + git, юзер ws, entrypoint копирует RO-том /communal/auth.json в $HOME); factory/factory.py — stdlib-HTTP на docker:cli: POST /ws идемпотентно (fg-ws-<uid>, порты 9100+, WS_MAX=20, пароль hex в env), GET/DELETE, healthz, гейт X-Factory-Token; deploy.sh + factory.env.example. Смоук: гейт 401, bad-uid 400, docker-сбои 502 JSON.
- **ABOP**: server/routes/workspaces.py (POST/GET/DELETE /api/admin/workspaces, support+, аудит, 501 без env ABOP_WS_FACTORY); web_api.py подключение; routes.json +3 ручки; ABOP_API.md контракт; бот — кнопка «⌨ Воркспейс (Codex)» uw:{uid} (карточка + ветка + гейт); тесты +8/+2.
- **Полный парк 3740 passed + 1 xfailed** (было 3730).
- Доки: DEPLOY.md (ABOP) §6у + журнал 14:2x; fabric-gateway README/DEPLOY.md; docs/DEMO_2026-12-22.md (сценарий 5 шагов, чек-лист, рамки честности).
- **Репо демо создано**: github.com/mkhlsokolenko-ai/testing-demo (private, main, seed README+src/hello.py).

## In progress
- Ждём: подтверждение узла ams-1; auth.json коммунального ChatGPT (codex login владельца → scp); слово на коммит/деплой/пуш fabric-gateway и ABOP-интеграции

## Next steps
- Пересобрать workspace/Dockerfile на webtop: стол+иконки (Codex/opencode/VS Code/«🐙 GitHub»), gh-device-flow-скрипт → git clone --all testing-demo; fra-запас не городить
- fabric-gateway: добавить sing-box-шлюз-контейнер (конфиг узла из secrets/nodes/ams-1.json владельца, в git не класть) в deploy.sh; EGRESS_PROXY=http://<docker0>:3128
- По слову: выкат ABOP (роут+бот) + scp fabric-gateway → deploy.sh на проде; живой тест до вторника
- Хвосты: вход Димы живой → снять ABOP_EXTRA_JWKS; AAAA mail → тест письма; Vast-пополнение

## 2026-12-16 15:13 · session-20261216-1513.md

### Решения
- (слово «делай сразу в новом проекте не клади в абоп») контур = отдельный репо fabric-gateway; в ABOP только мост и кнопка бота
- **(слово владельца) платформа воркспейсов = CODER (self-hosted), не самопис**: скрин = референс стенда Coder — «копировать и продавать быстрее, чем они». factory.py уходит (attic или удалить — при работе)
- **SSO: Coder ↔ OIDC наш Keycloak (realm abop)** — юзер входит тем же входом, что и в платформу (подтверждено «1 - да»)
- **Воркспейс создаёт БОТ под права и роль юзера** (через Coder API; подтверждено «3»), юзеру отдаётся ссылка; device-flow GitHub остаётся («иллюзия 2FA», токен юзера, наследование прав)
- Egress = QwoVPS-пул: узлы ams-1/fra-1 живут; sing-box-шлюз-контейнер на проде (http-inbound docker0:3128 → узел), воркспейсы HTTPS_PROXY; VPN юзер не видит, токены QwoVPS в контейнеры не попадают; KG-аренда не нужна (R-05 на потом)
- SSO-ключ Codex = auth.json RO-томом /communal → копия в $HOME; testing-demo приватный (честное наследование прав)
- Контур «без обвязки»: без квот/TTL, подписка≠API — ToS-риск, банку не обещать (R-05)

### Исправления
- factory.py docker(): FileNotFoundError/TimeoutExpired → RuntimeError (обрывы запросов); сбои docker → 502
- seed-репо: .gitignore сам себя игнорировал — заменён; _tmp_repo удалялся «Device busy» (вышел из cwd, удалил)
- Гравий чтения скрина: принял Coder за Codex → спроектировал самопис-фабрику; владелец поправил — план пересобран на Coder

### Саммери
# Сессия 16.12 (4-я часть): демо-контур вторника — платформа Coder

## Goal
Воркспейсы Codex для демо холдингу (вт 22.12): «регистрация ботом → веб-платформа →
права → воркспейс в докере с коммунальной подпиской ChatGPT → работа в Codex».

## Done
- **fabric-gateway** (Desktop/fabric-gateway → github.com/mkhlsokolenko-ai/fabric-gateway, git init+origin, пуш по слову): workspace/Dockerfile (Codex CLI musl + ttyd + git, юзер ws, RO-том /communal/auth.json → копия в $HOME); factory/factory.py (stdlib-HTTP на docker:cli, идемпотентные fg-ws-<uid>, порты 9100+, гейт X-Factory-Token, смоук прогнан); deploy.sh, factory.env.example, README, DEPLOY.md.
- **ABOP-интеграция**: server/routes/workspaces.py (POST/GET/DELETE /api/admin/workspaces, support+, аудит, 501 без env); web_api.py; routes.json +3; ABOP_API.md; бот-кнопка «⌨ Воркспейс (Codex)» uw:{uid}; тесты +8/+2; полный парк **3740 passed**.
- **Репо демо**: github.com/mkhlsokolenko-ai/testing-demo (private, main, seed README+src/hello.py).
- Доки: DEPLOY.md §6у + журнал; docs/DEMO_2026-12-22.md.

## In progress
- Ждём от владельца: auth.json коммунального ChatGPT; конфиг узла ams-1 (secrets/nodes/ams-1.json); слово на пуш/деплой

## Next steps
- fabric-gateway переупаковать под Coder: docker-compose (coder + его PG + sing-box-шлюз), docker-шаблон Coder (образ abop-codex-ws: codex+opencode+git+code-server, параметр repo → clone --all, env EGRESS_PROXY), OIDC-провайдер в Coder → Keycloak realm abop; factory.py → attic
- Бот-кнопка → Coder API: создание воркспейса юзеру (шаблон+параметры), ответ ссылкой; проверить права/роль → параметры шаблона
- ABOP-роут workspaces.py перепрофилировать на Coder API (или бот напрямую в Coder — решить при работе)
- По слову: выкат; живой тест до вторника (кнопка бота → воркспейс → codex отвечает)
- Хвосты: вход Димы живой → снять ABOP_EXTRA_JWKS; AAAA mail; Vast

## 2026-12-16 16:00 · session-20261216-1600.md

### Решения
- Воркспейсы = тонкий мост к фабрике fabric-gateway (отдельный контур с docker.sock; web_api докера не имеет); пароль ttyd живёт, пока жив контейнер
- Демо-рамки: пилотный вход «без обвязки», подписка ≠ API (ToS-риск) — банковскому контуру не обещать (R-05 ROADMAP)

### Исправления
- (пусто — новых исправлений в этой части не было)

### Саммери
# Сессия 16.12 (4-я часть): воркспейсы Codex + план демо 22.12

## Goal
Демо-контур холдинга вторник 22.12: пункт 4 сценария — воркспейс Codex на коммунальной подписке (мост ABOP → fabric-gateway).

## Done
- docs/DEMO_2026-12-22.md: сценарий 5 шагов (бот→платформа→права→воркспейс→клиенты), чек-лист блокеров, рамки честности
- Сервер: server/routes/workspaces.py (POST/GET/DELETE /api/admin/workspaces, support+, аудит; POST идемпотентен → `exists`; без env ABOP_WS_FACTORY/TOKEN GET даёт `{configured:false}`, мутации 501); подключён server/web_api.py:288; секция в docs/ABOP_API.md
- Бот: кнопка «⌨ Воркспейс (Codex)» на карточке юзера (bot.py:694), callback uw: с гейтом админа (bot.py:411) — POST в платформу, юзеру URL+логин ws+пароль ttyd в личку
- Тесты: tests/test_workspaces.py (10) + бот uw (+1); прогон сейчас: 22 passed; routes.json перегенерирован
- Коммиты fe293bd + baf86a0 (org-first вход тонкого клиента) — в истории, выкачены по журналу deploy

## In progress
- Воркспейс-код в рабочей копии, НЕ закоммичен, НЕ на проде (ждём слово); factory/deploy.sh не запускался

## Next steps
- Блокеры DEMO-чек-листа: 1) egress — squid на ams 185.11.135.98:3128 → EGRESS_PROXY в factory.env; 2) auth.json коммунального Codex (codex login у владельца → scp на прод /opt/fabric-gateway/auth/); 3) по слову — коммит+деплой (factory + выкат ABOP + бот на пилот); 4) живой тест codex в терминале до вторника
- Ждём: AAAA mail.engineer-ai.pro, вход Димы → снятие ABOP_EXTRA_JWKS, пополнение Vast

## 2026-12-16 18:45 · session-20261216-1845.md

### Решения
- SSO = password-grant мост, не настоящий OIDC (Keycloak не публиковать, issuer не трогать).
- Юзер Coder не знает свой пароль — мост хранит маппинг kc-почта→креды (users.json, 600).
- Гейт-лист allowed.txt читается на каждый запрос (правка без рестарта моста).
- Бот↔Coder интеграция — по слову; бот пока ходит в фабрику (91xx, пароль code-server).

### Исправления
- Coder: registry.terraform.io с RU отдаёт мусор → HTTPS_PROXY контейнеру coder (squid ams).
- Coder: docker.sock permission denied → --group-add <гид docker>.
- Coder: ENTRYPOINT образа уже `coder server` (аргумент не передавать); bind по умолчанию
  127.0.0.1:3000 → CODER_HTTP_ADDRESS=0.0.0.0:8080.
- Coder: том /home/ws/work от root (точки не было в образе) → вшита mkdir+chown 1000:1000
  в Dockerfile (workspace/Dockerfile:38-40).
- Coder: code-server с `&` гасится агентом при выходе startup_script → `exec` в конце.
- Мост: POST /api/v2/users требует organization_ids; username только [a-z0-9-];
  ?email= у /users НЕ фильтрует (искать по username). kcadm: --config после подкоманды;
  KC_ADMIN_PASS в .env нет — мастер-пароль в env контейнера kc (bootstrap).

### Саммери
# Сессия 16.12 (продолжение) — платформа Coder + SSO-мост

## Goal
Демо к 22.12: воркспейс-оболочка как платформа Coder (coder.com) с входом учёткой ABOP.

## Done
- **Платформа Coder развёрнута на проде** (слово владельца «НЕТ https://coder.com/ вот этот
  кодер»): контейнеры `coder` (0.0.0.0:7080→8080, docker.sock --group-add, сеть `coder`,
  HTTPS_PROXY=squid ams для terraform-провайдеров) + `coder-db` (postgres:16-alpine,
  volume coder_pgdata); env `/opt/fabric-gateway/coder.env`, админ-токен
  `coder-admin-token`. Шаблон `ai-factory` (fabric-gateway/coder-template/main.tf,
  адаптация examples/templates/docker репо coder/coder — coder/templates файлы не отдаёт):
  образ abop-codex-ws:1, том → /home/ws/work, /communal RO, egress squid ams,
  code-server `--auth none` 127.0.0.1:8080 + coder_app. Смоук: workspace owner/demo
  Started+HEALTHY, `codex exec` ответил (2 184 токена).
- **SSO-мост `abop-coder-sso`** (fabric-gateway/coder-sso/sso.py, :7081, network host):
  форма → KC password-grant (127.0.0.1:8811, abop-web) → allowed.txt (гейт, живой) →
  юзер Coder создаётся/берётся из users.json (пароль юзер не знает) → серверный login →
  проброс Set-Cookie coder_session_token (порты не в cookie) → 302 в дашборд.
  E2E-смоук на выбрасываемом kc-юзере: 302+cookie, авто-юзер, me 200, чужие 401.
  Отвергнут OIDC в лоб: требует публикацию Keycloak + смену KC_HOSTNAME (issuer
  ABOP/LUDA поехал бы; контейнер kc без data-тома — H2 в слое, пересоздание = экспорт).
- Воркспейс фабрики владельца на 9100 погашен и зачищен (DELETE /ws/<uid>).
- Пароль owner Coder ротирован (печатный в чате мёртв; PUT /users/{id}/password ревокает
  сессии — админ-токен перелогинен и перезаписан).
- Коммиты fabric-gateway: f0a5eaa (платформа+шаблон+образ), 774bfc6 (SSO-мост); рунбук
  DEPLOY.md дополнен (топология/процедуры/troubleshooting/журнал). ABOP-доки обновлены
  без коммита (DEMO_2026-12-22 п.4, DEPLOY.md §6у + журнал).

## In progress
— (всё деплойное закрыто; ABOP-доки с правками ждут слова на коммит)

## Next steps
- Владелец: браузерный проход http://5.129.192.63:7081/ (учётка ABOP) → воркспейс demo →
  apps → code-server; финальный визуальный обход демо-сценария.
- Владелец: AAAA mail.engineer-ai.pro → 2a03:6f02::1:96b5 (reg.ru) — Gmail-письма.
- По слову: бот→Coder (кнопка карточки юзера поднимает воркспейс Coder вместо фабрики);
  добавить сотрудников в allowed.txt; третий инструмент в меню (Gemini/aider).

## 2026-12-16 21:16 · session-20261216-2116.md

### Решения
- «Опенчамбер» = opencode web (веб-чат с выбором моделей) — подписка ChatGPT ≠ API: в чат-UI её не заводим, только Codex CLI (OAuth); роутинг по ролям/отделам — вирт-ключи с политикой на шлюзе (R-04), не в чате.
- Коммунальный вирт-ключ (без лимита ₽/день) как «модели платформы для воркспейсов» — лимит/allowlist можно надеть на ключ платформой, не трогая воркспейс.
- fabric-gateway f928d54 — коммит по слову деплоя; ABOP-изменения в рабочей копии до слова владельца.

### Исправления
- llm_keys._КОЛОНКИ строка→кортеж (см. Done) + тип-тест; SSE-тесты: чанки/usage, 401 до потока (нужен `ключ_роут.политика({"allow_no_key": False}, АДМ)`), «Привет» приходит раздельными дельтами (проверять '"content": "При"' / '"вет"').
- coder_app command — только строка; opencode web переживает startup_script только через `setsid sh -c 'exec …' &`.

### Саммери
## Goal
Демо холдингу 22.12 (ABOP, прод 5.129.192.63). Волна: «вынести иконкой кодекс + опенчамбер с выбором доступных моделей» в воркспейсе Coder — сделано и проверено живьём.

## Done
- **Иконки в дашборде Coder** (fabric-gateway `f928d54`, запушен): coder_app `codex` (command-app, строка — список не принимает) + `opencode-web` (url-app, `opencode web :8090`, запущен в startup_script через `setsid` — агент гасит группу процессов). При старте воркспейса apps = 4 (code-server, Codex, opencode-чат, ABOP тонкий клиент).
- **Модели коммунально через шлюз ABOP** (R-04): вирт-ключ vk-c0a3f6c5 «coder-workspace» (bot.onboarding, без лимита) → `/opt/fabric-gateway/auth/abop.key` (600, 1000:1000) → RO-том `/communal`; генератор `workspace/abop-opencode-conf.sh` в образе (abop-codex-ws:1, sha256:30fff834db3e): `GET /api/llm/v1/models` → `~/.config/opencode/opencode.json` (провайдер abop, 600; нет ключа — тихо). Список моделей живой — 9 моделей шлюза в выпадающем списке opencode.
- **SSE-стрим в шлюзе** (abop, задеплоено, НЕ закоммичено): `server/routes/llm_pools.py` — v1_chat при stream=true → StreamingResponse SSE OpenAI-чанками; префлайт `_v1_префлайт` ДО заголовков (401/403/422/402 честные), финальный usage-чанк с cost_rub, `[DONE]`, возврат резерва при отказе; `server/clients.py` chat_stream — каскад-параметр.
- **Фикс прод-бага llm_keys** (задеплоено, НЕ закоммичено): `_КОЛОНКИ` была строкой (склейка) → `.index` давал позицию символа 85 → IndexError на всех keyed-чтениях (GET /models под ключом = 500). Стал кортеж имён.
- Воркспейс owner/demo пересоздан (версия cooperative_butler83): `opencode run --model abop/standard` → живой ответ «Да» (SSE-цепь доказана: opencode → шлюз → пул standard).
- Доки: abop/docs/ABOP_API.md (стрим-контракт), DEMO_2026-12-22.md п.4, DEPLOY.md §6у+журнал; fabric-gateway/DEPLOY.md (топология apps, процедура чеканки ключа, troubleshooting opencode-web, журнал).

## In progress
— волна закрыта. ABOP-дифф ждёт слова владельца: llm_keys.py, llm_pools.py, clients.py, tests (39 passed), docs, wire113.js (свой от прошлой волны).

## Next steps
- Владелец: браузерный проход :7081 → demo → иконки (Codex-терминал, opencode-чат → модель abop/standard → ответ, тонкий клиент без логина).
- По слову: лимит ₽/день и allowlist моделей на ключе vk-c0a3f6c5; сотрудники в allowed.txt моста; бот↔Coder; AAAA mail.engineer-ai.pro → 2a03:6f02::1:96b5 (Gmail 550).
- Затем /clear и новое — не тащить этот контекст.

## 2026-12-17 09:54 · session-20261217-0954.md

### Решения
- (пусто — новых решений в этой сессии не было)

### Исправления
- (пусто — новых фиксов не было)

### Саммери
## Goal
Новая сессия сразу после закрытой волны 16.12 (демо холдингу 22.12 готово). Новых задач пока не поставлено; вопрос владельца — про текущую модель Claude Code.

## Done
- Читана прошлая сводка claude-sessions/session-20261216-2116.md — волна закрыта: SSE-стрим 5a839f6 на проде, Codex/opencode-чат починены, инцидент .env закрыт. Не переделывать.
- В рабочей копии abop по-прежнему только docs/DEPLOY.md (журнал выката+инцидента) — не закоммичено, ждёт слова владельца.

## In progress
— ничего; ожидаю постановку задач от владельца.

## Next steps
- Из прошлой сессии: по слову — лимит ₽/день + allowlist моделей на vk-c0a3f6c5; сотрудники в allowed.txt моста; бот↔Coder; коммит abop docs-журнала; AAAA mail.engineer-ai.pro → 2a03:6f02::1:96b5 (Gmail 550).
