# G01 · Основа для параллельной работы

24.12.2026 · Интегратор `codex-office-integration` · `feat/office-map-execution-epics` · **REVIEW**. Объект проверки — снимок [main dfb7d21](https://github.com/mkhlsokolenko-ai/abop/tree/dfb7d2179046e37124edc034899cc3c10d08758f). Зависимостей нет. Результат — этот документ и [реестр 111 путей](office/writers.csv). Решение принимает другой проверяющий по [G01](tasks/G01.md).

### Что изменилось с момента планирования

| База → вершина | Только у вершины / только у базы | Пути от общего предка до вершины |
|---|---:|---:|
| [Старый main → проверенный main](https://github.com/mkhlsokolenko-ai/abop/compare/b1603ee2dc223dfa0f5e42d12cf750fa9e5a533b...dfb7d2179046e37124edc034899cc3c10d08758f) | 24 / 0 | 272 |
| [Старый release → main](https://github.com/mkhlsokolenko-ai/abop/compare/0141091c858b1f2932517e8f59a7a71108695b45...dfb7d2179046e37124edc034899cc3c10d08758f) | 18 / 0 | 227 |
| [main → старый release](https://github.com/mkhlsokolenko-ai/abop/compare/dfb7d2179046e37124edc034899cc3c10d08758f...0141091c858b1f2932517e8f59a7a71108695b45) | 0 / 18 | 0 |
| [main → текущий release](https://github.com/mkhlsokolenko-ai/abop/compare/dfb7d2179046e37124edc034899cc3c10d08758f...3751fc62b3210e387d28355cd16d9e93838bdc6b) | 1 / 18 | 6 |
| [Текущий release → main](https://github.com/mkhlsokolenko-ai/abop/compare/3751fc62b3210e387d28355cd16d9e93838bdc6b...dfb7d2179046e37124edc034899cc3c10d08758f) | 18 / 1 | 227 |

По данным GitHub Compare общий предок текущих веток — `0141091`. Для повторения использовать `git rev-list --left-right --count BASE...HEAD` (сначала база) и `git diff --name-only BASE...HEAD` в обоих направлениях. На B01 сверить вершины заново. Исходный срез 77 уже в истории main. В новом коммите оба направления затрагивают `desktop/sidecar/abop_client.py` и `desktop/sidecar/modules/chat/module.py`. Поток T сопоставляет оба изменения и проверяет вложения и повторную отправку. T отдельно сверяет config.py, X — обе версии пакета и релизную дисциплину. Ветку целиком не переносить.

### Владение и проверка

До приёмки G03 все общие изменения делает G. Затем действует `writer` из [CSV](office/writers.csv), один редактор на путь, включая новые файлы внутри закреплённого каталога. Потребитель передаёт запрос владельцу. Для каждой задачи только её исполнитель меняет запись прогресса по согласованию с проверяющим. Поля 0/1 отражают наличие пути на проверенной базе и изменения по каждому из сравнений. REUSE обозначает существующий путь для доработки. GAP означает отсутствие пути, включая старые имена с заменой ниже. RECONCILE и REVIEW_DELTA требуют сверки B01. Сборочный index.html получает только результат сборки.

| Зона | Основа и владелец | Проверка или пробел |
|---|---|---|
| 61 путь [RELEASE_77](sources/RELEASE_77.csv) | Все пути присутствуют. [Планы](../../server/dept_chain.py), [память](../../server/dept_memory.py), [продукт](../../verticals/product/vertical.json) | test_dept_chain, test_dept_memory, test_skill_records, test_vertical_product, test_chat_tools. Выпуск Desktop остаётся за B и X |
| 12 путей [патча](sources/kb/ABOP.patch) | K — 6, C — 1, U — 3, N — 2. Существуют [гранты](../../server/kb_grants.py), [семьи](../../server/routes/families.py), [проверки при чтении](../../server/run_exec.py) и каталог в [шаблоне](../../webapp/src/template.html) | test_kb_grants и kb_catalog_ui заменяют старые тесты доступа и каталога. В K проверить прямой MCP и права, в U — привязку в редакторе MCP. В N оформить проверку покрытия нормативов и её тест. Патч не применять целиком |
| I, H, W | I владеет импортом банка, H — [периодом](../../server/periods.py), W — подтверждениями операций. Новые каталоги и собственные тесты перечислены в CSV | test_periods, test_oddc_1c_parse и test_dataplane_records дают исходную регрессию. Сверка банка и подтверждённая запись в 1С требуют отдельных проверок. Разрешений W03/W04 нет |
| Общие изменения и миграции | [C](../../server/dept_tasks.py) сохраняет tenant и маршрут подзадач. [K](../../server/families_store.py) использует kb_collection_grants. [R](../../server/chat_attachments_store.py) сохраняет вложения и [записи](../../server/dataplane_records.py). [G](../../server/routes/office_map.py) использует office_map и office_map_log | test_chat_attachments_ingest, test_chat_attachments_web, test_dataplane_records и test_office_map. В этом изменении новых миграций нет. Новые поля согласовать в G02 вместе с записью старого формата и откатом. Для H сохранить хранение периода через Data Plane |

### Проверки на исходном снимке

Python 3.12, изолированное окружение с пустыми DSN, `PYTHONPATH=.:cli` и `ABOP_DEV_AUTH=1`. Подмены интеграций допустимы только для исходной регрессии.

~~~sh
python -m pytest -q tests/test_kb_grants.py tests/test_dept_chain.py tests/test_dept_memory.py tests/test_vertical_product.py tests/test_skill_records.py tests/test_oddc_1c_parse.py tests/test_chat_tools.py
python -m pytest -q tests/test_periods.py tests/test_dataplane_records.py tests/test_chat_attachments_ingest.py tests/test_chat_attachments_web.py
node tests/kb_catalog_ui.cjs
~~~

Получено 120 и 59 успешных тестов, по пять предупреждений окружения и FastAPI в каждом прогоне. JS-проверка прошла. Внешние системы и клиентские данные не использовались.

**Передача.** Независимый проверяющий сверяет SHA, все строки CSV с исходным реестром и патчем, применимость зон I/H/W, повторяет проверки и фиксирует решение по [правилам](WORKING_AGREEMENT.md). При расхождении обновляет сравнение через интегратора. После принятия G01 исполнитель G02 согласует единый API и схемы. Принятие G01 само по себе не закрывает Office A01.
