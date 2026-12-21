import base64
import json
import subprocess
import sys
from pathlib import Path

import pytest

from server import department_tools as dt


@pytest.mark.parametrize('files', [{}, {'a.csv': ''}, {'notes.txt': 'QQ=='}, {'a.csv': 'QQ==', 'b.csv': 'Qg=='}])
def test_summary_requires_one_table(files):
    with pytest.raises(RuntimeError, match='один непустой'):
        dt._параметры_сводки({}, files)


def test_summary_unknown_sort():
    with pytest.raises(RuntimeError, match='Сортировка'):
        dt._параметры_сводки({'группировки': ['region'], 'меры': {'итог': 'сумма amount'},
                              'сортировка': 'missing DESC'}, {'a.csv': 'QQ=='})


@pytest.mark.parametrize('order,desc', [('сумма DESC', True), ('сумма ASC', False), ('сумма', True)])
def test_summary_sandbox_contract(monkeypatch, order, desc):
    from server import sandbox
    monkeypatch.setattr(dt, 'settings', type('Config', (), {'docker_tools_disabled': False}))
    files = {'sales.csv': 'QQ=='}

    def run(image, command, args, **opts):
        assert opts['файлы'] == files
        assert args['сортировка'] == 'сумма' and args['по_убыванию'] is desc
        return {'stdout': '{}'}

    monkeypatch.setattr(sandbox, 'тул_исполнить', run)
    dt.вызвать_эфемерно({'id': 'таблицы-сводка', 'образ': 'tables'}, {
        'группировки': ['region'], 'меры': {'сумма': 'сумма amount'}, 'сортировка': order,
        'по_убыванию': True, 'файлы': files})


def test_summary_csv_control(tmp_path):
    pytest.importorskip('duckdb')
    pytest.importorskip('pandas')
    tool = Path(__file__).parents[1] / 'ops/toolbox/tables/tool.py'
    source = tool.read_text(encoding='utf-8').replace('"/work"', '"."')
    data = b'region,product,amount\nNorth,A,100\nSouth,A,240\nNorth,B,50\nSouth,B,10\nNorth,A,30\n'
    (tmp_path / 'sales.csv').write_bytes(data)
    args = {'группировки': ['region'], 'меры': {'сумма': 'сумма amount', 'количество': 'количество'},
            'сортировка': 'сумма DESC'}
    dt._параметры_сводки(args, {'sales.csv': base64.b64encode(data).decode()})
    result = subprocess.run([sys.executable, '-c', "import sys; sys.stdout.reconfigure(encoding='utf-8')\n" + source],
                            cwd=tmp_path, input=json.dumps(args).encode(), stdout=subprocess.PIPE, check=True)
    assert json.loads(result.stdout)['строк'] == 2
    rows = (tmp_path / 'out/сводка.csv').read_text(encoding='utf-8').splitlines()[1:]
    assert [(r, float(s), int(n)) for r, s, n in (row.split(',') for row in rows)] == [
        ('South', 250, 2), ('North', 180, 3)]
