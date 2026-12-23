"""Per-task progress records. No runtime imports from application code or fetched branches."""
import argparse
import csv
import io
import json
import os
import subprocess
import tempfile
import time
from graphlib import TopologicalSorter
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
FIELDS = ("owner", "revision", "reviewer", "evidence", "blocker", "permit_ref")
STATES = ("TODO", "ACTIVE", "BLOCKED", "REVIEW", "DONE")


def program(root=ROOT):
    extra = root / "office/work.json"
    base = json.loads((root / "tasks.json").read_text(encoding="utf-8"))
    return base + (json.loads(extra.read_text(encoding="utf-8")) if extra.exists() else [])


def records(root, extended):
    folder = root / "progress"
    paths = list(folder.glob("*.json"))
    if extended:
        paths += list((folder / "office").glob("*.json"))
    result = {}
    for p in paths:
        if p.stem.startswith("OFF-") != (p.parent.name == "office"):
            raise ValueError(f"{p.stem} — неверный каталог")
        result[p.stem] = json.loads(p.read_text(encoding="utf-8"))
    return result


def snapshot(root=ROOT, changes=None, *, extended=False):
    tasks = program(root) if extended else json.loads((root / "tasks.json").read_text(encoding="utf-8"))
    index = {t["id"]: t for t in tasks}
    with (root / "board.csv").open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f, delimiter=";"))
    if extended:
        for t in tasks:
            if "office" in t:
                row = {key: t.get(key, "") for key in rows[0]}
                row.update(status="TODO", depends_on=" ".join(t["depends_on"]))
                rows.append(row)
    board = {r["id"]: r for r in rows}
    if set(index) != set(board) or len(board) != len(rows) or len(index) != len(tasks):
        raise ValueError("ID задач и доски не совпадают")
    if changes is None:
        changes = records(root, extended)
    for k, values in changes.items():
        if (k not in board or not isinstance(values, dict) or "status" not in values
                or set(values) - {"status", *FIELDS}
                or not all(isinstance(v, str) for v in values.values())):
            raise ValueError(f"{k} — неверная запись")
        board[k].update(values)
    graph = {k: t["depends_on"] for k, t in index.items()}
    accepted, locks = set(), set()
    for k in TopologicalSorter(graph).static_order():
        if k not in board:
            raise ValueError(f"нет задачи {k}")
        row = board[k]
        state = row["status"]
        if state not in STATES or set(row["depends_on"].split()) != set(graph[k]):
            raise ValueError(f"{k} — неверный статус или зависимости")
        if state == "BLOCKED" and not row["blocker"].strip():
            raise ValueError(f"{k} — нужна причина блокировки")
        if state in ("ACTIVE", "REVIEW", "DONE"):
            if not row["owner"].strip() or set(graph[k]) - accepted:
                raise ValueError(f"{k} — нужен исполнитель и приёмка предшественников")
            if k in ("W03", "W04") and not row["permit_ref"].strip():
                raise ValueError(f"{k} — нужен permit_ref")
            if state == "DONE":
                if not all(row[f].strip() for f in ("reviewer", "revision", "evidence")):
                    raise ValueError(f"{k} — нужны reviewer, revision, evidence")
                if row["reviewer"].strip().casefold() == row["owner"].strip().casefold():
                    raise ValueError(f"{k} — нужна независимая проверка")
                accepted.add(k)
            else:
                lock = index[k]["lock"]
                if lock in locks:
                    raise ValueError(f"{k} — участок занят")
                locks.add(lock)
    return rows


def csv_text(rows):
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=list(rows[0]), delimiter=";")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()


def atomic(path, text):
    path.parent.mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, encoding="utf-8",
                                     delete=False, suffix=".tmp") as f:
        f.write(text)
    os.replace(f.name, path)


def update(root, key, state, fields):
    current = {row["id"]: row for row in snapshot(root, extended=True)}
    if key not in current or state not in STATES:
        raise ValueError("Неизвестная задача или статус")
    changes = records(root, True)
    old = current[key]
    values = {"status": state}
    for field in FIELDS:
        keep = field == "owner" and state != "TODO" or (
            field in ("revision", "evidence", "permit_ref") and
            state in ("REVIEW", "DONE") and old["status"] in ("ACTIVE", "REVIEW"))
        values[field] = fields.get(field) or (old[field] if keep else "")
    if state != "BLOCKED":
        values["blocker"] = ""
    changes[key] = values
    snapshot(root, changes, extended=True)
    folder = root / "progress" / ("office" if key.startswith("OFF-") else "")
    folder.mkdir(parents=True, exist_ok=True)
    atomic(folder / (key + ".json"),
           json.dumps(values, ensure_ascii=False, indent=2) + "\n")
    return snapshot(root, extended=True)


def remote(branch):
    # Read only status data. Never check out or execute remote code.
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=ROOT, timeout=30,
                                       env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    git("check-ref-format", "refs/heads/" + branch)
    git("fetch", "--quiet", "--no-tags", "--no-write-fetch-head", "origin",
        "refs/heads/" + branch + ":refs/abop/execution/" + branch)
    rev = git("rev-parse", "refs/abop/execution/" + branch).decode().strip()
    prefix = "docs/execution/"
    for name in ("tasks.json", "board.csv"):
        if git("show", rev + ":" + prefix + name).replace(b"\r\n", b"\n") != (ROOT / name).read_bytes().replace(b"\r\n", b"\n"):
            raise ValueError("План изменён. Обновите копию пакета")
    names = git("ls-tree", "-r", "--name-only", rev, "--", "progress/").decode().splitlines()
    changes = {Path(p).stem: json.loads(git("show", rev + ":" + prefix + p))
               for p in names if p.endswith(".json") and "/" not in p}
    return snapshot(changes=changes)


def serve(port, follow):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            path = urlsplit(self.path).path
            if path in ("/", "/ABOP_Mindmap.html"):
                mime, data = "text/html", (ROOT / "ABOP_Mindmap.html").read_bytes()
            elif path == "/progress.csv":
                try:
                    if follow and time.monotonic() >= self.server.next_fetch:
                        self.server.next_fetch = time.monotonic() + 60
                        self.server.rows = None
                        self.server.rows = remote(follow)
                    rows = self.server.rows if follow else snapshot()
                    if not rows:
                        raise ValueError("Источник недоступен")
                    mime, data = "text/csv", csv_text(rows).encode()
                except (OSError, ValueError, subprocess.SubprocessError) as err:
                    self.log_error("%s", err)
                    return self.send_error(503)
            else:
                return self.send_error(404)
            self.send_response(200)
            self.send_header("Content-Type", mime + "; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
    with HTTPServer(("127.0.0.1", port), Handler) as server:
        server.next_fetch = 0
        print(f"http://127.0.0.1:{port}/", flush=True)
        server.serve_forever()


def local_js(rows):
    atomic(ROOT / "progress.local.js", "window.abopSnapshot=" +
           json.dumps(csv_text(rows), ensure_ascii=False) + ";\n")


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    setter = sub.add_parser("set")
    setter.add_argument("id")
    setter.add_argument("status", choices=STATES)
    for field in FIELDS:
        setter.add_argument("--" + field.replace("_", "-"))
    server = sub.add_parser("serve")
    server.add_argument("--port", type=int, default=8765)
    server.add_argument("--follow", help="Branch in origin, read only")
    sub.add_parser("export")
    args = parser.parse_args()
    if args.cmd == "serve":
        return serve(args.port, args.follow)
    if args.cmd == "export":
        rows = snapshot()
        local_js(rows)
        print(csv_text(rows), end="")
        return
    rows = update(ROOT, args.id, args.status, vars(args))
    local_js([r for r in rows if not r["id"].startswith("OFF-")])
    print("progress/" + ("office/" if args.id.startswith("OFF-") else "") + args.id + ".json", args.status,
          "· принято", sum(r["status"] == "DONE" for r in rows))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as exc:
        raise SystemExit(str(exc))

