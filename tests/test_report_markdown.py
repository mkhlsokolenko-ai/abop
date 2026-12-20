"""Текст навыка в отчёте — структурой, а не слипшейся строкой.

Прогон 20.12: модель ответила нумерованным разбором, отчёт экранировал текст как есть — «1. … 2. …»
одной строкой без отступов. Теперь маркдаун модели разбирается в HTML, но только после экранирования.
"""
from __future__ import annotations

import sys
from pathlib import Path

КОРЕНЬ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(КОРЕНЬ))

from server import report_form, report_store  # noqa: E402


def test_списки_заголовки_и_таблица_разбираются_в_структуру():
    text = ("# Разбор\n## Что важно\n"
            "1. **Боль** очевидна — `pm_intake:pm-002`\n"
            "   - заказчик готов платить\n"
            "   - срок — квартал\n"
            "2. Данных нет\n"
            "> цитата заказчика\n\n"
            "| Критерий | Балл |\n|---|---:|\n| Ценность | 3 |\n| Данные | 1 |\n\n"
            "Абзац с *курсивом* и [ссылкой](https://example.com/a?b=1).\n---\n")
    html = report_form.markdown(text)
    assert html.startswith("<h4>Разбор</h4><h5>Что важно</h5>")
    assert ("<ol><li value='1'><b>Боль</b> очевидна — <code>pm_intake:pm-002</code>"
            "<ul><li>заказчик готов платить</li><li>срок — квартал</li></ul></li>"
            "<li value='2'>Данных нет</li></ol>") in html
    assert "<blockquote><p>цитата заказчика</p></blockquote>" in html
    assert ("<table class='tbl'><thead><tr><th>Критерий</th><th style='text-align:right'>Балл</th></tr></thead>"
            "<tbody><tr><td>Ценность</td><td style='text-align:right'>3</td></tr>"
            "<tr><td>Данные</td><td style='text-align:right'>1</td></tr></tbody></table>") in html
    assert ("<p>Абзац с <i>курсивом</i> и "
            "<a href='https://example.com/a?b=1' target='_blank' rel='noopener'>ссылкой</a>.</p><hr>") in html


def test_список_разорванный_абзацем_не_начинает_счёт_заново():
    html = report_form.markdown("1. Первый\nперенос строки пункта\n\n2. Второй\n\n3) Третий")
    assert html == ("<ol><li value='1'>Первый<br>перенос строки пункта</li></ol>"
                    "<ol><li value='2'>Второй</li></ol><ol><li value='3'>Третий</li></ol>")


def test_многострочное_поле_идёт_структурой_под_подписью_короткое_в_строку():
    obj = {"инициатива": "Маркетплейс", "кратко": "однострочное значение",
           "обоснование": "1. Боль очевидна\n2. Данных нет\n3. Команда готова"}
    html = report_store.struct_html(obj)
    assert "<div class='kv'><b>кратко:</b> однострочное значение</div>" in html
    assert ("<div class='kv'><b>обоснование:</b><div class='md'>"
            "<ol><li value='1'>Боль очевидна</li><li value='2'>Данных нет</li>"
            "<li value='3'>Команда готова</li></ol></div></div>") in html
    lead = report_store.struct_html({"вывод": "1. " + "длинный текст " * 12 + "\n2. Второй пункт"})
    assert lead.startswith("<div class='lead'><b>вывод.</b><div class='md'><ol>")


def test_графа_таблицы_хранит_переносы_и_во_фрагментах_жирный():
    html = report_store.struct_html([{"что": "строка 1\n- строка 2", "балл": 3}, {"что": "**важно**", "балл": 1}])
    assert "<table class='tbl'><thead><tr><th>что</th><th class=n>балл</th></tr></thead>" in html
    assert "<td>строка 1<br>• строка 2</td><td class=n>3</td>" in html and "<td><b>важно</b></td>" in html
    assert report_form.клетка("a\nb") == "a<br>b"


def test_блок_прозы_несёт_структуру_и_своего_текста_и_по_ссылке():
    html = report_form._b_prose({"title": "Вывод", "text": "Итог:\n- первый\n- второй\n\n**Строгий** абзац"}, {}, {})
    assert html == ("<h2>Вывод</h2><div class='prose md'><p>Итог:</p><ul><li>первый</li><li>второй</li></ul>"
                    "<p><b>Строгий</b> абзац</p></div>")
    по_ссылке = report_form._b_prose({"title": "План", "src": "план"},
                                     {"skill_outputs": [{"skill": "planner", "structured": {"план": ["шаг 1\n  продолжение", "шаг 2"]}}]},
                                     {})
    assert по_ссылке == "<h2>План</h2><div class='prose md'><p>шаг 1<br>продолжение</p><p>шаг 2</p></div>"


def test_текст_модели_не_приносит_тегов_и_схем():
    html = report_form.markdown("<script>alert(1)</script>\n\n[x](javascript:alert(1)) `a<b` **<img src=x>**")
    assert "<script" not in html and "<img" not in html and "href=" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html and "<code>a&lt;b</code>" in html
    assert "<b>&lt;img src=x&gt;</b>" in html
