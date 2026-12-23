# Office · исторический срез

## A01 · Матрица AS-IS: маршруты, права, тесты, GAP

Для каждого компонента есть ссылка на код, smoke и владелец; нет ложного Done

Связи с планом — G01, V01

## A02 · CJM сотрудника и инженера; профиль роли

Кликабельный путь: SSO → профиль → доступы → старт workspace → результат

Связи с планом — U01

## A03 · Матрица ролей, отделов и прав; критерии пилота

Согласована матрица двух профилей с позитивными и запретными кейсами

Связи с планом — G02, K01

## A04 · Связать SSO, tenant, department, employee profile

Логин автоматически создаёт/восстанавливает правильный профиль; смена отдела проверяется

Связи с планом — K01

## A05 · Админка назначения модели, скиллов, агентов, инструментов

Админ меняет желаемую конфигурацию; пользователь видит только своё; UI показывает ошибки

Связи с планом — U01, U02

## A06 · Отзыв, offboarding, синхронизация desired/observed

Отзыв роли блокирует новые вызовы и запуск по расписанию; аудит фиксирует причину

Связи с планом — K03

## A07 · Нормализовать сценарные пулы, роль → разрешённые модели

Профили Analyst и Data Analyst получают разные разрешённые модели одного сценария; deny неизвестной модели

Связи с планом — K01

## A08 · Закрыть fail-open и атомарно ограничить квоты

Отказ политики fail closed; конкурентные запросы не перерасходуют hard quota; identity не из payload

Связи с планом — K03

## A09 · Provider adapters, fallback, метрики, smoke CLI

Работают согласованные провайдеры/допустимые fallback (Kimi/GLM); обе модели под теми же ACL/лимитами

Связи с планом — V01

## A10 · Уточнить каталог REST-инструментов и контракт gateway

Один логический gateway на отдел; реестр tool/resource scopes; не MCP на каждую БД

Связи с планом — S01, K02

## A11 · Agent identity и RBAC tools/list, tools/call

Agent A видит и вызывает только свой subset; попытка вызвать tool вручную через ID запрещена

Связи с планом — K01, K02

## A12 · REST-коннекторы: read-only тестовая БД и рабочая система

Два разных инструмента за одним gateway; secret vault, таймаут, schema, ACL строк/объектов

Связи с планом — S01, S03

## A13 · UI галочек, версия политик и scoped credentials

Разрешение и отзыв действуют в runtime; не требуются перенастройка контейнера или новая сессия

Связи с планом — U02, K02

## A14 · Coder API lifecycle, SSO/SSH, профили контейнеров

Профиль пользователя создаёт workspace; повторное provisioning idempotent; чужой SSH deny

Связи с планом — D01

## A15 · Базовый образ Codex/Claude/OpenCode и model gateway

CLI стартует без ручного ввода provider API key; модели доступны только по policy; egress ограничен

Связи с планом — D01

## A16 · MCP gateway в образе, привязка агентного контекста

Клиент видит доступные инструменты отдела; agent identity не подменяется из контейнера

Связи с планом — D01, K02

## A17 · Профили ресурсов и хранение веток 90+ дней

1 vCPU / 2 GB RAM / 20 GB volume по умолчанию; stop/rebuild сохраняет данные; quota тест

Связи с планом — D02

## A18 · Workspace Studio: provisioning, статус, лимиты, журнал

Инженер управляет профилями и lifecycle из одного API; сотрудник видит launch/status/errors

Связи с планом — D01

## A19 · Личная/отдельская/проектная память: namespaces, ACL, TTL

Персональный 500 MB и отдел 2 GB настраиваются; отзыв источника исключает его; TTL отдел согласован

Связи с планом — K01, M01, D02

## A20 · Context pack в workspace и разрешённые ссылки на KB

Два профиля получают разные контексты; department memory не копируется в личный container

Связи с планом — K02, D02

## A21 · Engineering Memory: checkpoint, devlog, граф, hooks

Hook единственный писатель devlog; grep, backlinks, archive; graph/cache не в git

Связи с планом — D02

## A22 · Инвентарь событий run/skill/feedback и trace ID

Run, шаг, версия, результат, стоимость, acceptance и trace привязаны к tenant; raw не собирается по умолчанию

Связи с планом — C01, Z01

## A23 · Негативные проверки всех границ + Red-Team baseline

Нет unauthorized effects при injection, IDOR, revoke, replay, quota race; ошибки закрыты или gate заблокирован

Связи с планом — V01, K03

## A24 · Два профиля, 5–10 пилотных сотрудников, smoke и обратная связь

SSO → workspace → task → accepted output → повторный запуск; измерены TTFV, cost, failures

Связи с планом — V08, Z01, X02

## B01 · Выбрать 3–5 задач PM и 10–15 стандартных skills

CJM и baseline по реальным задачам; утверждены profile pack и критерии результата

Связи с планом — P01, P02

## B02 · Инвентаризация MIRA/pmhucks: адаптеры и права

Список reusable REST функций, лицензий, доступности API, provenance; решение reuse vs build

Связи с планом — P02

## B03 · Интегрировать MIRA research endpoints в MCP отдела

Поиск, библиография и рыночные данные через разрешённые REST инструменты; источник/дата/ошибка видны

Связи с планом — P02, S01

## B04 · Интегрировать deterministic tools: canvas, scoring, unit economics

Расчёты валидируются тестовыми примерами; допущения подписаны; шаблон output без галлюцинаций чисел

Связи с планом — P02

## B05 · Доработка 10–15 skills, версии, тесты и data contracts

Каждый skill имеет вход/выход, scope, examples, no-data behaviour и acceptance тест

Связи с планом — P02, P03

## B06 · Источники контекста отдела, 2–3 read-only business connectors

Данные доступны только по department/agent/task ACL и размечены provenance

Связи с планом — P01, K01, S02

## B07 · Чат-уточнения после анализа + UX редактирования

Вопросы только по существенным пробелам; default/skip; повторный запуск без анкеты

Связи с планом — Q01, U01

## B08 · Версионированный Output Contract, templates, renderer preview

Схема, pinned templates, required fields, partial rerender; unsafe template rejected

Связи с планом — R03, U03

## B09 · Принятие и сохранение chain + output contract + schedule

Повтор на свежих данных; отсутствие прав или обязательных данных → stop/clarify

Связи с планом — Q02, T02, X01

## B10 · Cat Factory adapter: контейнер, события задач, dev agents

Один ограниченный developer workflow; Cat adapter не обходит ABOP policy; имеющиеся агенты переиспользованы

Связи с планом — D01, D03

## B11 · GitLab/GitHub scoped access, ветка, MR/PR, CI

Ветка/PR под identity сотрудника; write/merge approval; токен scoped; нет прямой записи в main

Связи с планом — D03, V07

## B12 · Semantic Diff: метаданные, натуральный язык, evidence

Diff привязан к commit/task/timestamp и тестам; неверное резюме не публикуется

Связи с планом — D03

## B13 · Red-Team и security gate для MR, smoke Cat

Approved MR с CI, scan, human review; запрещённые побочные эффекты блокируются

Связи с планом — V07, Z02

## B14 · Собрать 3–5 цепочек PM; проверка профиля, отчётов и эффекта

Каждая задача проверена ≥3 раза на свежих данных; baseline vs human time и acceptance задокументированы

Связи с планом — P02, P03, V02, V03

## B15 · Gate: офис PM, эксплуатация, стоимость результата

Принятые повторяемые результаты, cost per accepted output, отказоустойчивость и backlog defects reviewed

Связи с планом — Z01

## C01 · Персональный ассистент: доступные чаты, skills, личные KB

Lexical retrieval по ACL пользователя; удаление чата удаляет индекс/cache; чужой контекст deny

Связи с планом — M01

## C02 · Toggle Personal/Corporate и раздельные сессии

Два независимых логина и namespace; переключатель не повышает права

Связи с планом — 

## C03 · NGINX/PEP, scoped bearer, service identity, task delegation

Личный агент передаёт ограниченное поручение корпоративному; только разрешённый ответ; revoke/audience enforced

Связи с планом — K01, M02

## C04 · Red-Team benchmark: prompt/chunk injection и scope abuse

Проверены наблюдаемые эффекты, нарушения ACL/экспорта, приоритет политики; критичных нарушений нет

Связи с планом — K03

## C05 · Procedural memory: события, acceptance, correction, pattern mining

Кандидат с evidence повторов и корректировок, доверие к принятым версиям; raw отдельно

Связи с планом — Z01

## C06 · Рекомендации сохранить сценарий и Output Contract

Пользователь принимает/отклоняет паттерн; без авто-публикации и авто-повышения полномочий

Связи с планом — Q02, U03

## C07 · Планировщик: политика на каждый run, аудит и контроль затрат

Revoked scope не выполняется; идемпотентность, timeout, retry reconciliation

Связи с планом — T02, C01

## C08 · Supervisor + department blackboard: типизированный handoff

Внутри отдела direct handoff; между отделами только supervisor; новый task scope, результат без делегирования прав

Связи с планом — M02

## C09 · Контракты результата, approvals, очередь и provenance

Проверены data classification, sender/recipient ACL, дедупликация, статус передачи и human decision

Связи с планом — A02, A03, M02

## C10 · Sandbox: intake, preview и approved publish (ограниченный PoC)

Одно малорисковое приложение; sandbox egress, scan, approval, rollback; не платформа low-code целиком

Связи с планом — X01, A02

## C12 · Archestra: контракт совместимости и ограниченный адаптер

Только при необходимости клиента: один адаптер, без второго источника политики, контрактные тесты и оценка поддержки

Связи с планом — D01

## C11 · Пилот PIE/Bridge/передачи задач; решение scale/hold

Есть достаточная статистика и negative tests; user approve; нет auto authority expansion

Связи с планом — V08

## D01 · Role pack digital role: обязанности, SLA, actions, human approval

Одна цифровая функция из проверенных сценариев; границы ответственности, owner, escalation и критерии

Связи с планом — X01, A01

## D02 · Event-driven execution и promotion gates L3→L4→L5

Автономность только по approval/evidence/exact policy version; kill switch, revoke, rollback

Связи с планом — T02, V08

## D03 · Multi-role expansion: каталог 2-й роли только после gate

Вторая роль создаётся конфигурацией, без fork и новой системы авторизации

Связи с планом — X03

## D04 · License entitlements, квоты продукта, границы открытого/закрытого

Подписанный entitlement; ограничения атомарны; expiry не ломает экспорт, безопасность и данные

Связи с планом — 

## D05 · HA/DR, backup restore, audit export, load & capacity

Тест восстановления в согласованный RPO/RTO, isolation и нагрузка; измеренный SLO

Связи с планом — R02, X03

## D06 · Поставка, support tiers, документация и FinOps

Deployment runbook, bill of materials, ownership, model/infrastructure costs separate; handover acceptance

Связи с планом — Z01

## D07 · Независимый security review, пилот и коммерческая приёмка

Проверены scope, recovery, SLA, repeatability, экономический baseline; go/hold/fold

Связи с планом — Z01

