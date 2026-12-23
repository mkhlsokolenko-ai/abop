# ABOP · проверка на стенде

База mkhlsokolenko-ai/abop, b1603ee2dc223dfa0f5e42d12cf750fa9e5a533b. Патч не содержит сборочного index.html. В отдельной чистой рабочей копии с зависимостями проекта из корня выполнить команды ниже. Указать фактический путь к распакованному пакету.

~~~bash
PKG=/path/to/package
git apply --check "$PKG/ABOP.patch"
git apply "$PKG/ABOP.patch"
python webapp/build.py lint
python webapp/build.py build
python webapp/build.py check
python tests/test_kb_family_access.py
python tests/test_finance_coverage_offline.py
node tests/kb_gateway_ui.cjs
python -m pytest -q tests/test_mcpgw_web_screen.py tests/test_knowledge_corpora.py
~~~

Последняя команда рекомендована в полной копии проекта. Локально четыре теста экрана вызваны напрямую без pytest. Полный набор тестов проекта не запускался. Изолированные тесты Python извлекают тела обработчиков через AST. Тест Node проверяет логику компонента без DOM. Они не проверяют авторизацию реального API.

Для сверки использовать три JSON-ответа списка документов sLAVA с полями collection и documents, в каждом документе doc_id, chunks и bytes. Сверка использует байты локальных файлов, поэтому проверить окончания строк и кодировку. inventory.json содержит результат на срезе аудита, без тел документов. В режиме bundle пример формата показан в тесте Pilot.setUp. Только синтетическая проверка, без публикации результата.

~~~bash
python ops/finance_coverage.py fam_finance.json fam_audit.json audit1c_norms.json > current.json
python ops/finance_coverage.py --bundle approved-test.json
~~~

Перед испытанием сохранить конфигурацию, тестировать только на изолированном контуре. Порядок приёмки описан в ABOP_Knowledge_Finance.md. Если исходники изменились и git apply --check сообщает о конфликте, требуется сверка изменений с новой версией. В production ничего не выкатывалось.
