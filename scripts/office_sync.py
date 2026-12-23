"""Локальная доставка отмеченных задач и проверяемых свидетельств из worktree."""
import argparse
import ast
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

import httpx

ROOT = Path(__file__).resolve().parents[1]
SECTIONS = ['Goal', 'Done', 'Decisions', 'Fixes', 'In progress', 'Next steps']
MARK = re.compile(r'^- \[(NEW|[A-D]\d{2}|I-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})\] (.+)$')
SECRET = re.compile(r'(?i)bearer\s+|private key|(?:token|secret|password|пароль|api[_-]?key)\s*[:=]|://[^\s/]+@|\bsk-[\w-]{15,}')


def git(root, *args):
    return subprocess.check_output(['git', '-C', str(root), *args], stderr=subprocess.DEVNULL,
                                   timeout=30).decode('utf8', 'replace')


def definitions(text):
    result = {}
    def walk(body, prefix=''):
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                name = prefix + node.name
                if isinstance(node, ast.ClassDef):
                    walk(node.body, name + '.')
                result[name] = ast.dump(node, include_attributes=False)
    walk(ast.parse(text).body)
    return result


def proof(root, sha):
    if not re.fullmatch('[a-f0-9]{7,40}', sha):
        raise ValueError('Неверная ссылка на коммит')
    rev = git(root, 'rev-parse', '--verify', sha + '^{commit}').strip()
    stamp = git(root, 'show', '-s', '--format=%cI', rev).strip()
    yield f'Git {rev} · {stamp}'
    paths = git(root, 'diff-tree', '--root', '-m', '--first-parent', '--no-commit-id', '-r', '--name-only', '-z', rev)
    for path in sorted(set(paths.split('\0')) - {''})[:40]:
        if not path.startswith(('server/', 'cli/', 'desktop/', 'webapp/', 'tests/', 'scripts/')):
            continue
        if not path.endswith(('.py', '.js', '.ts', '.css', '.html')):
            continue
        kind = 'Тест' if 'tests/' in path or '/test_' in path else 'Файл'
        yield f'{kind}: {path}'[:500]
        if not path.endswith('.py'):
            continue
        def load(ref):
            spec = ref + ':' + path
            try:
                size = int(git(root, 'cat-file', '-s', spec))
            except subprocess.CalledProcessError:
                return {}
            if size > 500000:
                raise ValueError
            return definitions(git(root, 'show', spec))
        try:
            before, after = load(rev + '^1'), load(rev)
        except (ValueError, SyntaxError, RecursionError):
            yield f'AST недоступен: {path}'[:500]
            continue
        for name in sorted(before.keys() | after.keys()):
            if before.get(name) != after.get(name):
                op = '+' if name not in before else '-' if name not in after else '~'
                yield f'{kind} AST {op} {path}:{name}'[:500]


def events(root, path):
    text = path.read_text('utf-8-sig')
    if not re.search(r'^- \[(?:NEW|[A-D]\d|I-)', text, re.M):
        return
    if not re.search(r'^- \[(?:NEW|[A-D]\d|I-)', text, re.M):
        return
    parts = re.split(r'^## (.+)$', text, flags=re.M)
    if parts[1::2] != SECTIONS:
        raise ValueError('Ожидались шесть разделов чекпоинта')
    sections = dict(zip(parts[1::2], parts[2::2]))
    stamp = datetime.strptime(path.stem, 'session-%Y%m%d-%H%M').astimezone().isoformat()
    for line in sections['Next steps'].splitlines():
        if not line.startswith('- ['):
            continue
        match = MARK.fullmatch(line)
        if not match:
            raise ValueError('Неверная метка задачи')
        target, raw = match.groups()
        title, _, why = raw.partition(' | ')
        title = title.strip()
        if not 1 <= len(title) <= 350 or len(why) > 4000 or SECRET.search(raw):
            raise ValueError('Проверьте длину и отсутствие секретов')
        evidence = [path.name + ' · сообщение сессии, не приёмка']
        for sha in re.findall(r'\bgit:([a-f0-9]{7,40})\b', raw)[:3]:
            evidence.extend(proof(root, sha))
        key = hashlib.sha256((path.name + '\n' + line).encode()).hexdigest()
        yield dict(key=key, target=target, title=title, why=why, at=stamp, evidence=evidence[:100])


def scan():
    for field in git(ROOT, 'worktree', 'list', '--porcelain', '-z').split('\0'):
        if not field.startswith('worktree '):
            continue
        root = Path(field[9:])
        folder = root / 'claude-sessions'
        if folder.resolve() != root.resolve() / 'claude-sessions':
            continue
        for path in sorted(folder.glob('session-????????-????.md')):
            if path.is_file() and not path.is_symlink() and path.stat().st_size <= 100000:
                yield root, path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--send', action='store_true')
    parser.add_argument('--watch', action='store_true')
    parser.add_argument('--import-html', type=Path)
    args = parser.parse_args()
    origin = os.getenv('ABOP_OFFICE_URL', '').rstrip('/')
    url = urlsplit(origin)
    token = os.getenv('ABOP_OFFICE_TOKEN')
    if args.send and (url.scheme != 'https' or not url.hostname or url.username or url.query or url.fragment or url.path or not token):
        parser.error('Нужны ABOP_OFFICE_URL (HTTPS origin) и ABOP_OFFICE_TOKEN')
    def send(route, data):
        r = httpx.post(origin + '/api/office-map/' + route, json=data, timeout=20,
                       headers={'Authorization': 'Bearer ' + token}, follow_redirects=False)
        r.raise_for_status()
        return r.json()
    if args.import_html:
        blocks = re.findall(r'<script type="application/json" id="roadmap-data">(.*?)</script>',
                            args.import_html.read_text('utf8'), re.S)
        if len(blocks) != 1:
            parser.error('Нет единственного блока карты')
        data = json.loads(blocks[0])
        if args.send:
            data = send('import', data)
        print('Карточек:', len(data['items']))
        return 0
    delivered = set()
    while True:
        failures = count = 0
        for root, path in scan():
            try:
                for event in events(root, path):
                    if event['key'] in delivered:
                        continue
                    target = send('events', event)['id'] if args.send else event['target']
                    print(path.name, event['key'][:12], target, flush=True)
                    delivered.add(event['key'])
                    count += 1
            except (OSError, ValueError, subprocess.SubprocessError, httpx.HTTPError) as exc:
                failures += 1
                print(path.name, type(exc).__name__, getattr(getattr(exc, 'response', None), 'status_code', ''), file=sys.stderr)
        print('Отправлено:' if args.send else 'К отправке:', count, 'Ошибок:', failures, flush=True)
        if not args.watch:
            return int(bool(failures))
        time.sleep(60)


if __name__ == '__main__':
    raise SystemExit(main())
