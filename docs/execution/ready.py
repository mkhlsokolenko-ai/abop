"""Read board.csv and tasks.json, validate the work queue and show assignable tasks."""
import json, sys
from pathlib import Path
from graphlib import TopologicalSorter
root = Path(__file__).resolve().parent
from progress import program, snapshot
tasks = program(root)
assigned = {t["id"]: t["assigned"] for t in tasks if "assigned" in t}
if (root / "office/gaps.json").exists():
    assigned.update({g["id"]: g["owner"] for g in json.loads((root / "office/gaps.json").read_text(encoding="utf-8"))})
by_id = {t["id"]: t for t in tasks}
rows = snapshot(root, extended=True)
board = {r["id"]: r for r in rows}
if len(rows) != len(board) or set(board) != set(by_id) or len(tasks) != len(by_id):
    sys.exit("Проверьте состав ID и повторы")
order = list(TopologicalSorter({k: v["depends_on"] for k, v in by_id.items()}).static_order())
if set(order) != set(board):
    sys.exit("Неизвестная зависимость")
occupied, done, ready, blocked = {}, set(), [], []
for k in order:
    r = board[k]
    state = r["status"].strip()
    if set((r.get("depends_on") or "").split()) != set(by_id[k]["depends_on"]):
        sys.exit(f"{k} — зависимости отличаются от tasks.json")
    permit_missing = k in {"W03", "W04"} and not (r.get("permit_ref") or "").strip()
    if permit_missing and state in {"ACTIVE", "REVIEW", "DONE"}:
        sys.exit(f"{k} — укажите ссылку на разрешение для стенда в permit_ref")
    if state not in {"DONE","TODO","ACTIVE","REVIEW","BLOCKED"}:
        sys.exit(f"{k} — неизвестное состояние")
    waiting = set(by_id[k]["depends_on"]) - done
    if state in {"DONE","ACTIVE","REVIEW"} and waiting:
        sys.exit(f"{k} — нет принятых результатов {sorted(waiting)}")
    if state == "DONE":
        if not (r["owner"].strip() and r["evidence"].strip() and r["reviewer"].strip() and r["revision"].strip()):
            sys.exit(f"{k} — нужны owner, revision, evidence и reviewer")
        done.add(k)
    elif state in {"ACTIVE","REVIEW"}:
        lane = by_id[k]["lock"]
        if not r["owner"].strip() or lane in occupied:
            sys.exit(f"{k} — проверьте владельца или занятый участок {lane}")
        occupied[lane] = k
    elif state == "BLOCKED":
        blocked.append(k+" "+(r["blocker"] or "укажите причину"))
    elif not waiting and permit_missing:
        blocked.append(k+" отсутствует permit_ref для стенда")
    elif not waiting:
        ready.append(k)
ready = sorted((k for k in ready if by_id[k]["lock"] not in occupied),key=lambda k: by_id[k]["rank"])
print("Принято",len(done),"из",len(tasks),"· Можно выдать",len(ready))
for k in order:
    if board[k]["status"] in {"REVIEW", "ACTIVE"}:
        print(board[k]["status"], k, board[k]["owner"], board[k]["evidence"])
for k in ready:
    t = by_id[k]
    print(k,t["priority"],t["urgency"],"·",t["title"], assigned.get(k,t["role"]))
for k in blocked:
    print("BLOCKED",k)
