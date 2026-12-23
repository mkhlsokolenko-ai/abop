# TDD · Техническое проектирование сценариев

**0.1 · проект · 23.12.2026.** По структуре [docs/ABOP_TDR.md](https://github.com/mkhlsokolenko-ai/abop/blob/b1603ee2dc223dfa0f5e42d12cf750fa9e5a533b/docs/ABOP_TDR.md). TDD означает Technical Design Document. Новые поля, состояния и ручки ниже предлагаются к реализации. Существующие точки интеграции указаны отдельно.

## 1. Карта реализации на b1603ee

| Компонент | Существующая опора | Изменение |
|---|---|---|
| Семья и место | [cli/ape.py:1358](https://github.com/mkhlsokolenko-ai/abop/blob/b1603ee2dc223dfa0f5e42d12cf750fa9e5a533b/cli/ape.py#L1358), [server/routes/verticals.py:544](https://github.com/mkhlsokolenko-ai/abop/blob/b1603ee2dc223dfa0f5e42d12cf750fa9e5a533b/server/routes/verticals.py#L544), [server/dept_feeds.py](https://github.com/mkhlsokolenko-ai/abop/blob/b1603ee2dc223dfa0f5e42d12cf750fa9e5a533b/server/dept_feeds.py) | Разрешать роли нового пакета через реестр, проверять существующие назначения. Профиль рабочего места из JWT остаётся единым. |
| Агент | [webapp/src/template.html:3923](https://github.com/mkhlsokolenko-ai/abop/blob/b1603ee2dc223dfa0f5e42d12cf750fa9e5a533b/webapp/src/template.html#L3923), [server/assembly.py](https://github.com/mkhlsokolenko-ai/abop/blob/b1603ee2dc223dfa0f5e42d12cf750fa9e5a533b/server/assembly.py), [server/skill_contract.py](https://github.com/mkhlsokolenko-ai/abop/blob/b1603ee2dc223dfa0f5e42d12cf750fa9e5a533b/server/skill_contract.py) | Сохранить канву и проверку контрактов. Добавить обзор межагентских входов и результатов. |
| Планирование | [server/supervisor.py:89](https://github.com/mkhlsokolenko-ai/abop/blob/b1603ee2dc223dfa0f5e42d12cf750fa9e5a533b/server/supervisor.py#L89), [server/routes/departments.py:24](https://github.com/mkhlsokolenko-ai/abop/blob/b1603ee2dc223dfa0f5e42d12cf750fa9e5a533b/server/routes/departments.py#L24) | Сейчас inputs пусты, produces=None, entities=set(), max_steps=4. Загрузить реальные контракты, выбирать совместимый граф и запускать только готовые шаги. |
| Исполнение | [server/pipeline_graph.py](https://github.com/mkhlsokolenko-ai/abop/blob/b1603ee2dc223dfa0f5e42d12cf750fa9e5a533b/server/pipeline_graph.py), [server/run_exec.py:2954](https://github.com/mkhlsokolenko-ai/abop/blob/b1603ee2dc223dfa0f5e42d12cf750fa9e5a533b/server/run_exec.py#L2954), [server/skill_records.py](https://github.com/mkhlsokolenko-ai/abop/blob/b1603ee2dc223dfa0f5e42d12cf750fa9e5a533b/server/skill_records.py) | Повторно использовать проверку циклов, волны, запись результата. Сложные преобразования pm_* сохранить как зарегистрированные функции. |
| Вход | [server/triggers.py:254](https://github.com/mkhlsokolenko-ai/abop/blob/b1603ee2dc223dfa0f5e42d12cf750fa9e5a533b/server/triggers.py#L254), [server/routes/data.py:446](https://github.com/mkhlsokolenko-ai/abop/blob/b1603ee2dc223dfa0f5e42d12cf750fa9e5a533b/server/routes/data.py#L446), [server/chat_tools.py](https://github.com/mkhlsokolenko-ai/abop/blob/b1603ee2dc223dfa0f5e42d12cf750fa9e5a533b/server/chat_tools.py) | Принять поручение отдельно от загрузки данных. Поддержать событие готовности среза. Чат для свободных вопросов остаётся доступен. |
| Память | [server/blackboard.py](https://github.com/mkhlsokolenko-ai/abop/blob/b1603ee2dc223dfa0f5e42d12cf750fa9e5a533b/server/blackboard.py), [server/choice_store.py](https://github.com/mkhlsokolenko-ai/abop/blob/b1603ee2dc223dfa0f5e42d12cf750fa9e5a533b/server/choice_store.py), [server/prefs_store.py](https://github.com/mkhlsokolenko-ai/abop/blob/b1603ee2dc223dfa0f5e42d12cf750fa9e5a533b/server/prefs_store.py) | Добавить личные предпочтения действий. Хранить авторство, происхождение и область отдельно от чата. |
| Действия | [server/skill_tools.py:542](https://github.com/mkhlsokolenko-ai/abop/blob/b1603ee2dc223dfa0f5e42d12cf750fa9e5a533b/server/skill_tools.py#L542), [server/delivery.py](https://github.com/mkhlsokolenko-ai/abop/blob/b1603ee2dc223dfa0f5e42d12cf750fa9e5a533b/server/delivery.py), [connector/worker.py:409](https://github.com/mkhlsokolenko-ai/abop/blob/b1603ee2dc223dfa0f5e42d12cf750fa9e5a533b/connector/worker.py#L409) | Учитывать правила доступа и обязательное подтверждение каждой внешней записи в пилотах. Нормализовать ответы. |
| Прямой выход | [server/run_exec.py:654](https://github.com/mkhlsokolenko-ai/abop/blob/b1603ee2dc223dfa0f5e42d12cf750fa9e5a533b/server/run_exec.py#L654) | При управляемом запуске не дублировать отправку через OUT и worker. Прямой канал Yandex требует своих настроек. Mailpit остаётся тестовым. |

## 2. Предметная модель и инварианты

Предлагаются добавочные таблицы PostgreSQL. У всех строк есть tenant_id, временные отметки, автор и версия для конкурентной правки. Составные внешние ключи должны включать арендатора. Чужие объекты при поиске не раскрываются.

| Запись | Основные поля | Инвариант |
|---|---|---|
| workflow_version | family, workflow_id, version, manifest_hash, status | Опубликованная версия неизменяема |
| operation_binding | workspace, operation, provider, system_id, version, field_map, secret_ref | Одна активная привязка на область и операцию. Секреты остаются в хранилище |
| case_record | workflow_version, subject_ref, scope, revision, owner, principal, status, trace_id | Дубликат входа указывает на то же дело |
| case_input | case_id, channel, event_id, payload_hash, snapshot_id, origin, observed_at | Повтор одного события с другим хешем вызывает конфликт |
| case_step | case_id, step_id, input_hash, graph_version, job_id, attempt, dispatch_id | Один логический шаг на набор входов. Принимается только текущая попытка |
| result_ref | case_id, type, schema_version, record_id, revision, sources, verified | Передача только при совпадении области и критериев |
| question | case_id, step_id, options, allowed_responder, answer, expires_at | Один ответ к текущей редакции. Просроченный вопрос переоткрывается |
| action_preference | user, family, scope_id, workflow_major, result_class, action_ids, expires_at | Только выбор операций. Отзыв и истечение срока обязательны |
| action_request | case_id, result_revision, operation, binding_version, payload_hash, approval_id, key, state | Уникальность ключа внутри арендатора. Точный адресат входит в хеш |
| action_receipt | action_id, external_id, url, status, checked_at | Квитанция и бизнес-исход фиксируются раздельно |

Для повторного сообщения ключ приёма — tenant + система + event_id. Для совпадения между каналами — tenant + отдел + сценарий + канонический ID предмета + версия + область. Из сообщения без ID автоматически не объединять похожие дела. Показать возможное совпадение. Команда «Пересчитать» создаёт новую ревизию со ссылкой на предыдущую.

## 3. API и события

Существующий POST /api/departments/{fid}/tasks требует manager. Для сотрудника ввести отдельное право workflow.run в рамках отдела. Старую ручку не ослаблять. Новые маршруты ниже имеют префикс /api.

| Метод и путь | Назначение | Результат |
|---|---|---|
| GET /departments/{fid}/workflows | Готовность в профиле субъекта | Доступные версии и причины блокировок |
| POST /departments/{fid}/cases | Авторизованный вход из чата или адаптера | 202 с case_id, 200 для повтора |
| GET /cases/{id} | Состояние, источники, ожидаемый ответ, действия | Карточка с revision |
| POST /cases/{id}/answers | question_id, revision, option_ids или text | Продолжение либо 409 при старой версии |
| POST /cases/{id}/previews | action_ids, адресаты и параметры | Черновики с версией привязки и хешем |
| POST /cases/{id}/confirm | preview_id, revision, выбранные элементы | 202 и идентификаторы действий |
| PUT или DELETE /me/workflow-preferences/{id} | Сохранение либо отзыв личного выбора | Только владелец, без выполнения действия |
| POST /cases/{id}/reconcile | Проверить внешний статус по квитанции | Новая запись проверки без повторной записи в систему |

Пример нормализованного входа для E2E-01. Инициатора, отдел и разрешения сервер проверяет по аутентифицированному контексту. Присланная ссылка не открывает доступ.

~~~json
{"workflow":"initiative.review","channel":"system","event_id":"evt-42-3",
 "subject":{"type":"pm_intake","ref":"redmine:pilot:42","revision":"3"},
 "scope":{"project_id":"pilot"},"snapshot_id":"snap-42-3"}
~~~

События case.accepted, input.ready, question.opened, result.verified, approval.requested, action.queued и case.closed добавляются в журнал с case_id, trace_id и revision. Для внешних эффектов использовать существующие abop.<system>.commands и abop.<system>.events. Продвижение состояния и запись исходящего события выполнять в одной транзакции через outbox. Входящие события дедуплицировать. Проверка 403 при отсутствии полномочий, 409 при конфликте, 422 при несовместимых данных. Повторный запрос с тем же ключом и тем же телом возвращает прежний ответ.

## 4. Исполнение и продолжение

1. Разрешить профиль и версию workflow. Проверить права как пересечение доступа инициатора, агента, отдела, операции и области данных. Системное событие имеет назначенного владельца либо ожидает разбора.
2. Зафиксировать срез. Рецепт нормализует источник в сущность. Для данного шага проверить наличие, полноту, допустимую давность, происхождение и область каждого обязательного входа. Для первички из чата переиспользовать ADR-093.
3. Сверить граф зависимостей. Отобрать исполнителей по выходу, схеме, разрешённым инструментам и доступным входам. Утверждённая привязка предпочтительнее автоматического выбора. Если нужен один результат из нескольких навыков одного графа, запустить граф целиком один раз.
4. Независимые узлы направить в run_queue. Работать через существующий диспетчер и fencing из ADR-089. Сохранить внешнюю ссылку на результат и фактически использованные источники. Провести проверку структуры и предметных правил. Конфликт выводов направить арбитру либо владельцу.
5. Если не хватает факта, перейти в waiting_input. После ответа пересчитать только затронутые узлы и потомков. Технический повтор вычисления ограничить двумя попытками в соответствии с логикой dept_tasks. Человеческое ожидание не расходует попытку.
6. В review собрать решение. Отказ с причиной является полным исходом. После подтверждённых действий оставить дело в verifying, если требуется повторная проверка. Статусы completed, rejected, cancelled и escalated различимы. Частичное выполнение отражается на уровне действий.

![Результат, согласование и внешние действия](diagrams/02.svg)

## 5. Выходные действия

Список предложений строится пересечением правил сценария, класса результата, возможностей адаптера, прав и доступности системы. Предпочтение меняет порядок. Пользовательский текст и вывод модели не могут добавлять команды в реестр.

Ключ действия образуют tenant, case_id, версия результата, операция, версия привязки, получатель, идентификатор элемента и хеш нормализованного содержимого. При смене привязки старый черновик аннулируется. Уже подтверждённый результат не переносится в новый трекер автоматически. До выдачи нового ключа проверить завершённые и неопределённые эффекты того же логического элемента.

| Операция | Реальный обработчик | Преобразование |
|---|---|---|
| tracker.issue.create | redmine / issue.create | project, subject, description → issue_id, url |
| tracker.issue.create | openproject / task.create | project, subject, description → work_package_id, url |
| knowledge.publish | bookstack / page.publish | Заголовок, тело и разрешённая книга по схеме поставщика |
| mail.send | mailpit / email.send | Тестовый транспорт. В рабочем профиле отключён |
| erp.export.request | 1c / export.request | Создаёт файл запроса. Готовность выгрузки подтверждается отдельно |

Общий результат трекера — provider, external_id, url, project, operation_id, state. Ограничения длины и обязательные поля проверять до показа черновика. Для отсутствующего сопоставления не подставлять демонстрационный проект.

При неизвестном внешнем исходе установить unknown и остановить повтор. Запросить статус по внешнему ключу или направить на ручную сверку. При частичном успехе сохранить все квитанции. Повторять только элемент с доказанным отсутствием записи. Попадание команды в очередь не подтверждает бизнес-результат.

## 6. Ввод в эксплуатацию

Миграция добавляет таблицы и индексы без перезаписи текущих рецептов. Разрешать новые сценарии по отделам флагом. Сначала выполнить чтение и построение черновиков с отключёнными отправками. Затем включить отдельные тестовые назначения. Для отката запретить новые запуски, остановить неподтверждённые операции, сверить уже отправленные, вернуть профиль предыдущей версии. Сохранить квитанции. Внешние записи автоматически не удалять.

Минимальная телеметрия — длительность шага, источник и давность, версия графа, причина отказа, стоимость, число повторов и неопределённых действий. Содержимое первички и секреты в технические журналы не передавать. Нагрузочный профиль определить по фактической очереди пилота. Сроки ожидания и хранения задаёт политика заказчика.

Обязательные регрессии — прежняя установка без workflows.yaml, восстановление после падения между отправкой и квитанцией, два конкурентных ответа, потеря прав, конфликт клиентов, дубли событий, независимая смена адаптера и границы расчёта ОДДС.

## 7. Специализация finance

FINANCE.md, разделы 2–4, определяет обязательные схемы входных снимков, версии норм и функций, состояния публикации, блокировки и десять регрессий. Расчёт FIN-05 исполняет зарегистрированный обработчик с ограниченным входом. При отказе проверки FIN-07 возможен выпуск диагностического списка без финальных финансовых значений. Отправка запроса недостающих документов проходит отдельное подтверждение.
