# -*- coding: utf-8 -*-
"""HTTP-runner песочниц: единый исполнитель контейнеров (ADR-090/ADR-101, срез 3 — сессии).

POST /exec {код, файлы, таймаут}          — песочница python (server/sandbox.py)
POST /run  {образ, команда, вход, файлы…} — эфемерный тул отдела (department_tools):
    аргументы JSON в stdin, файлы base64 в /work, выходные — из /work/out.
СЕССИИ (срез 3): /work живёт между шагами — docker-том abop-sbx-<id> на раннере:
POST /session/open  {session, ttl_sec}   — создать том сессии
POST /session/exec  {session, код, файлы, таймаут} — шаг в томе (загрузчик пишет файлы
    и main.py, затем os.execv на python -I — код в argv не попадает, контракт /exec)
POST /session/close {session}            — жатва /work/out (капы те же) + удалить том
GET  /session/list                       — живые сессии (для отладки и сверки с API)
Жнец: фон-нить, протухшие тома жнёт сама (жатва на диск, 7 дней — забрать можно и
после), иначе забытая сессия лила бы диск томами навсегда. Рестарт раннера реестр
восстанавливает из docker volume ls — тома переживают процесс.
Границы одни: --network none (сеть — осознанное исключение записи реестра), лимиты,
код/файлы — в рабочей папке/томе, не в argv. Секрет: X-Runner-Key = ABOP_RUNNER_KEY.

Срез 4: секреты тулов — запись несёт только ИМЕНА, значения подкладывает раннер
(--env-file: мимо argv/ps/журнала/модели; нет файла = отказ fail-closed); сеть=true —
per-call squid в сети abop-egress (ACL = домены записи тулa, прямой egress режет
DOCKER-USER); цпу-сек — честный учёт cgroup v2 (--cidfile + нить читает cpu.stat
живого контейнера), поле `цпу_сек` в каждом ответе.
"""
import base64, json, os, re, subprocess, tempfile, shutil, threading, time, uuid
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

app = FastAPI()
KEY = os.getenv("ABOP_RUNNER_KEY", "")
IMAGE = os.getenv("ABOP_SANDBOX_IMAGE", "abop-sandbox:latest")
MEM = os.getenv("ABOP_SANDBOX_MEM", "512m"); CPUS = os.getenv("ABOP_SANDBOX_CPUS", "1")
PIDS = os.getenv("ABOP_SANDBOX_PIDS", "128"); TIMEOUT = int(os.getenv("ABOP_SANDBOX_TIMEOUT", "60"))
ВЫХ_КАП_ФАЙЛ = 5 * 1024 * 1024; ВЫХ_КАП_ВСЕГО = 8 * 1024 * 1024

# ── сессии: реестр на раннере, том = истина ───────────────────────────────────────────────────────
СЕСС_ПРЕФИКС = "abop-sbx-"
СЕСС_МАКС = max(1, int(os.getenv("ABOP_SESSION_MAX", "64") or 64))
СЕСС_ЖЁСТКИЙ_TTL = max(600, int(os.getenv("ABOP_SESSION_HARD_TTL", str(24 * 3600)) or 24 * 3600))
ЖАТВА_КАТ = os.getenv("ABOP_SESSION_HARVEST_DIR", "") or os.path.join(
    tempfile.gettempdir(), "abop-sbx-harvest")
ЖАТВА_ХРАНИТЬ = 7 * 86400
_СЕСС: dict[str, dict] = {}          # id → {создано, last, ttl} — переживших рестарт восстанавливаем
_ЗАМОК = threading.Lock()

# ── срез 4: секреты, egress, учёт цпу ──────────────────────────────────────────────────────────────
СЕКРЕТЫ_КАТ = os.getenv("ABOP_RUNNER_SECRETS_DIR", "/secrets")  # root:600, монтируется read-only
РЕ_ИМЕНИ_СЕКРЕТА = re.compile(r"^[A-Za-zА-Яа-яЁё0-9._-]{1,64}$")   # имя файла, не путь
SQUID_ОБРАЗ = os.getenv("ABOP_SQUID_IMAGE", "abop-squid:latest")
СЕТЬ_EGRESS = "abop-egress"
РЕ_ДОМЕН = re.compile(r"^[A-Za-z0-9*.-]{1,253}$")
_ЭГРЕСС: dict[str, str] = {}         # имя squid-контейнера → файл конфига (убрать после вызова)

# Загрузчик шага сессии: принимает {код, файлы} в stdin, раскладывает файлы в /work,
# пишет main.py и передаёт управление изолированному python (код в argv не попадает).
_ЗАГРУЗЧИК = (
    "import sys, json, base64, os\n"
    "d = json.loads(sys.stdin.read() or '{}')\n"
    "for k, v in (d.get('файлы') or {}).items():\n"
    "    p = os.path.join('/work', k)\n"
    "    os.makedirs(os.path.dirname(p) or '/work', exist_ok=True)\n"
    "    open(p, 'wb').write(base64.b64decode(v or ''))\n"
    "main = (d.get('файлы') or {}).get('__main__') or d.get('код') or ''\n"
    "open('/work/main.py', 'w', encoding='utf-8').write(main)\n"
    "sys.stdout.flush(); sys.stderr.flush()\n"
    "os.execv(sys.executable, [sys.executable, '-I', '/work/main.py'])\n"
)

# Жатва /work/out изнутри контейнера: {имя: base64} одной строкой JSON. Имена
# чистит API до отправки — здесь только чтение; подпапки — как у эфемерных тулов.
_ЖАТВА = (
    "import sys, json, base64, os\n"
    "out = {}\n"
    "root = '/work/out'\n"
    "if os.path.isdir(root):\n"
    "    for д, _, фс in os.walk(root):\n"
    "        for ф in фс:\n"
    "            p = os.path.join(д, ф)\n"
    "            out[os.path.relpath(p, root).replace(os.sep, '/')] = "
    "base64.b64encode(open(p, 'rb').read()).decode()\n"
    "sys.stdout.write(json.dumps(out))\n"
)


def _чистое_имя(имя) -> str | None:
    """Имя файла от модели без выхода из /work: раннер пишет имена на СВОЙ диск —
    '..'-сегмент или абсолютный путь это запись за пределами рабочей папки."""
    н = str(имя or "").replace("\\", "/").strip("/")
    if not н or ".." in н.split("/"):
        return None
    return н


def _секреты_в_env(имена: list) -> str | dict:
    """Имена секретов записи тулa → временный env-файл для --env-file: значения не
    попадают в argv (их видно в ps) и никуда не логируются. API присылает ИМЕНА,
    значения живут только у раннера (файлы KEY=VALUE кладёт владелец на server-1).
    Нет файла или плохое имя = отказ fail-closed, тул не поднимается."""
    строки: list[str] = []
    for имя in (имена or []):
        if not РЕ_ИМЕНИ_СЕКРЕТА.match(str(имя or "")) or ".." in str(имя):
            return {"error_class": "SecretMissing", "traceback": f"плохое имя секрета «{имя}»",
                    "exit_code": 511, "секунд": 0}
        путь = os.path.join(СЕКРЕТЫ_КАТ, str(имя))
        if not os.path.isfile(путь):
            return {"error_class": "SecretMissing",
                    "traceback": f"у раннера нет секрета «{имя}» (файл KEY=VALUE кладёт владелец на server-1)",
                    "exit_code": 511, "секунд": 0}
        with open(путь, encoding="utf-8") as f:
            строки += [л.strip() for л in f if л.strip() and not л.lstrip().startswith("#")]
    fd, env_файл = tempfile.mkstemp(prefix="tool-env-", suffix=".env")
    os.write(fd, "\n".join(строки).encode("utf-8"))
    os.close(fd)
    os.chmod(env_файл, 0o600)
    return env_файл


def _читатель_цпу(cid_файл: str, стоп: threading.Event, ящик: dict) -> None:
    """Нить-наблюдатель: читает cgroup v2 cpu.stat ПОКА контейнер жив — после смерти
    cgroup удаляется демоном, берём последнее прочитанное usage_usec."""
    ид = ""
    while not ид and not стоп.is_set():
        try:
            with open(cid_файл) as f:
                ид = f.read().strip()
        except OSError:
            time.sleep(0.05)
    if not ид:
        return
    пути = (f"/sys/fs/cgroup/system.slice/docker-{ид}.scope/cpu.stat",
            f"/sys/fs/cgroup/docker/{ид}/cpu.stat")
    while not стоп.is_set():
        for путь in пути:
            try:
                with open(путь) as f:
                    for линия in f:
                        if линия.startswith("usage_usec"):
                            ящик["usec"] = int(линия.split()[1])
                            break
                break
            except (OSError, ValueError):
                continue
        time.sleep(0.2)


def _запустить(cmd: list, вход: bytes | None, тайм: int):
    """docker run с честным учётом цпу: --cidfile отдаёт id сразу после старта,
    параллельная нить мерит cpu-сек живого контейнера. Точность = период опроса;
    мгновенная смерть без чтений → 0.0. Возвращает (proc | None, истёк: bool, цпу_сек)."""
    fd, cid_файл = tempfile.mkstemp(prefix="sbx-cid-", suffix=".txt")
    os.close(fd)
    os.remove(cid_файл)   # docker отказывается писать cid в СУЩЕСТВУЮЩИЙ файл (exit 125);
                          # читатель-нить ждёт, пока docker создаст его сам
    ящик: dict = {}
    стоп = threading.Event()
    нить = threading.Thread(target=_читатель_цпу, args=(cid_файл, стоп, ящик), daemon=True)
    нить.start()
    try:
        пр = subprocess.run(cmd[:2] + ["--cidfile", cid_файл] + cmd[2:],
                           input=вход, capture_output=True, timeout=тайм)
    except subprocess.TimeoutExpired:
        стоп.set(); нить.join(0.5)
        try:
            os.remove(cid_файл)
        except OSError:
            pass
        return None, True, round(ящик.get("usec", 0) / 1e6, 2)
    стоп.set(); нить.join(0.5)
    try:
        os.remove(cid_файл)
    except OSError:
        pass
    return пр, False, round(ящик.get("usec", 0) / 1e6, 2)


def _squid_конфиг(домены: list) -> str:
    """ACL только по доменам записи тулa: '*.site.ru' → суффикс (поддомены и сам
    домен), голое имя — точное совпадение. Кэш и access_log выключены."""
    части = []
    for д in домены:
        д = str(д).strip().lower()
        части.append("." + д[2:] if д.startswith("*.") else д)
    # без кавычек: в squid.conf "..." у acl-значения = путь к файлу-списку (ACL пустеет)
    acl = " ".join(части)
    return ("http_port 3128\n"
            f"acl egress dstdomain {acl}\n"
            "http_access allow egress\n"
            "http_access deny all\n"
            "cache deny all\n"
            "access_log none\n")


def _поднять_egress(домены: list) -> str | dict:
    """Per-call squid: тул получает сеть abop-egress и HTTP(S)_PROXY на этот контейнер;
    домены — только из записи тулa. Прямой egress из сети режет DOCKER-USER (ops/
    deploy-egress.sh), squid сам выходит через default bridge. Отказ среды = данные."""
    for д in домены:
        if not РЕ_ДОМЕН.match(str(д)):
            return {"error_class": "NetworkPolicy",
                    "traceback": f"домен «{д}» не годится для ACL", "exit_code": 511, "секунд": 0}
    subprocess.run(["docker", "network", "create", СЕТЬ_EGRESS], capture_output=True, timeout=30)
    имя = "abop-squid-" + uuid.uuid4().hex[:8]
    fd, конф = tempfile.mkstemp(prefix="squid-", suffix=".conf")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(_squid_конфиг(домены))
    пр = subprocess.run(["docker", "run", "-d", "--name", имя, "--network", "bridge",
                         "--cap-add", "NET_ADMIN",
                         "-v", f"{конф}:/etc/squid/squid.conf:ro", SQUID_ОБРАЗ],
                        capture_output=True, timeout=60)
    if пр.returncode != 0:
        try:
            os.remove(конф)
        except OSError:
            pass
        return {"error_class": "SandboxUnavailable",
                "traceback": "squid не поднялся: " + пр.stderr.decode("utf-8", "replace")[:200],
                "exit_code": 511, "секунд": 0}
    _ЭГРЕСС[имя] = конф
    subprocess.run(["docker", "network", "connect", СЕТЬ_EGRESS, имя],
                   capture_output=True, timeout=30)
    # docker отдаёт default gw сети egress (user-defined) — squid вышел бы src из её
    # подсети, а её DOCKER-USER режет целиком. Возвращаем default через мост bridge
    # (NET_ADMIN: маршрут в netns контейнера, до хоста прав нет).
    гв = subprocess.run(["docker", "network", "inspect", "bridge",
                         "-f", "{{(index .IPAM.Config 0).Gateway}}"],
                        capture_output=True, timeout=30)
    гв_адрес = гв.stdout.decode("utf-8", "replace").strip()
    мш = subprocess.run(["docker", "exec", имя, "ip", "route", "replace", "default",
                         "via", гв_адрес or "172.17.0.1"], capture_output=True, timeout=30)
    if мш.returncode != 0:
        _убрать_egress(имя)
        return {"error_class": "SandboxUnavailable",
                "traceback": "маршрут squid (default via " + (гв_адрес or "172.17.0.1") + "): "
                             + мш.stderr.decode("utf-8", "replace")[:200],
                "exit_code": 511, "секунд": 0}
    for _ in range(20):          # exec проходит = контейнер жив; squid стартует мгновенно
        if subprocess.run(["docker", "exec", имя, "true"], capture_output=True, timeout=10).returncode == 0:
            return имя
        time.sleep(0.25)
    _убрать_egress(имя)
    return {"error_class": "SandboxUnavailable", "traceback": "squid не открылся вовремя",
            "exit_code": 511, "секунд": 0}


def _убрать_egress(имя: str) -> None:
    конф = _ЭГРЕСС.pop(имя, None)
    subprocess.run(["docker", "rm", "-f", имя], capture_output=True, timeout=30)
    if конф:
        try:
            os.remove(конф)
        except OSError:
            pass


class Req(BaseModel):
    код: str = ""
    файлы: dict = {}
    таймаут: int | None = None

class RunReq(BaseModel):
    образ: str = ""
    команда: list = []
    вход: dict = {}
    файлы: dict = {}       # имя → base64
    сеть: bool | str = False   # False/True (egress по `доменам`) | "bridge" (полный, осознанно)
    домены: list = []          # whitelist egress для сеть=true — из записи тулa
    секреты: list = []         # ИМЕНА секретов из записи тулa — значения у раннера
    память: str = "256m"
    цпу: str = "0.5"
    таймаут: int | None = None

class SessionOpenReq(BaseModel):
    session: str = ""
    ttl_sec: int | None = None

class SessionExecReq(BaseModel):
    session: str = ""
    код: str = ""
    файлы: dict = {}
    таймаут: int | None = None

class SessionCloseReq(BaseModel):
    session: str = ""

@app.get("/health")
def health(): return {"ok": True, "образ": IMAGE}

def _класс_ошибки(err: str) -> str:
    класс = "ExecutionError"
    for line in err.splitlines():
        for токен in line.replace(":", " ").split():
            if токен.endswith("Error") or токен.endswith("Exception"):
                класс = токен; break
    return класс

def _выход_файлы(tmp: str) -> dict:
    """Файлы результата из /work/out (включая подпапки — так распаковка отдаёт
    содержимое архивов): {имя: base64}; превысившие кап — имя: None."""
    out = {}; всего = 0
    корень = os.path.join(tmp, "out")
    if not os.path.isdir(корень):
        return out
    плоско = sorted(os.path.relpath(os.path.join(дир, имя), корень).replace(os.sep, "/")
                    for дир, _, имена in os.walk(корень) for имя in имена)
    for отн in плоско:
        путь = os.path.join(корень, отн)
        размер = os.path.getsize(путь)
        if размер > ВЫХ_КАП_ФАЙЛ or всего + размер > ВЫХ_КАП_ВСЕГО:
            out[отн] = None; continue
        всего += размер
        out[отн] = base64.b64encode(open(путь, "rb").read()).decode("ascii")
    return out

@app.post("/exec")
def exec_(r: Req, x_runner_key: str = Header("")):
    if KEY and x_runner_key != KEY:
        raise HTTPException(401, "неверный ключ runner")
    отклонено: list = []
    tmp = tempfile.mkdtemp(prefix="sbx-")
    try:
        with open(os.path.join(tmp, "main.py"), "w", encoding="utf-8") as f:
            f.write((r.файлы or {}).get("__main__") or r.код or "")
        for имя, текст in (r.файлы or {}).items():
            if имя != "__main__":
                н = _чистое_имя(имя)
                if н is None:      # имя рвётся из рабочей папки — не пишем и честно сообщаем
                    отклонено.append(str(имя))
                    continue
                open(os.path.join(tmp, н), "w", encoding="utf-8").write(str(текст))
        t0 = time.monotonic()
        cmd = ["docker", "run", "--rm", "--network", "none", "--memory", MEM, "--cpus", CPUS,
               "--pids-limit", PIDS, "-v", f"{tmp}:/work", "-w", "/work", IMAGE,
               "python", "-I", "/work/main.py"]
        p, истёк, цпу = _запустить(cmd, None, max(5, min(r.таймаут or TIMEOUT, 300)))
        if истёк:
            return {"error_class": "SandboxTimeout", "traceback": "тайм-аут runner",
                    "exit_code": 511, "секунд": round(time.monotonic() - t0, 1), "цпу_сек": цпу}
        сек = round(time.monotonic() - t0, 1)
        out, err = p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")
        if p.returncode == 0:
            return {"stdout": out[:16000], "stderr": err[:2000], "exit_code": 0, "секунд": сек,
                    "цпу_сек": цпу, **({"отклонены": отклонено} if отклонено else {})}
        return {"error_class": _класс_ошибки(err), "traceback": err[:4000],
                "exit_code": p.returncode, "секунд": сек, "stdout": out[:4000], "цпу_сек": цпу,
                **({"отклонены": отклонено} if отклонено else {})}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

@app.post("/run")
def run_(r: RunReq, x_runner_key: str = Header("")):
    """Эфемерный тул отдела. Образ и команда — из записи реестра `тул` (их присылает
    API, не модель): раннер доверяет только своему localhost-вызовору с ключом."""
    if KEY and x_runner_key != KEY:
        raise HTTPException(401, "неверный ключ runner")
    if not r.образ:
        return {"error_class": "ToolError", "traceback": "пустой образ", "exit_code": 511, "секунд": 0}
    отклонено: list = []
    сеть = r.сеть
    эгресс = сеть is True or (isinstance(сеть, str) and сеть.strip().lower() == "true")
    домены = [str(д).strip() for д in (r.домены or []) if str(д).strip()]
    if эгресс and not домены:
        return {"error_class": "NetworkPolicy",
                "traceback": "сеть=true без доменов: egress пропускает только домены из записи тулa",
                "exit_code": 511, "секунд": 0}
    env_файл = ""
    if r.секреты:
        от = _секреты_в_env([str(s) for s in r.секреты])
        if not isinstance(от, str):    # fail-closed: секрета нет — тул не поднимается
            return от
        env_файл = от
    прокси = ""
    tmp = tempfile.mkdtemp(prefix="tool-")
    try:
        for имя, b64 in (r.файлы or {}).items():
            н = _чистое_имя(имя)
            if н is None:          # имя рвётся из рабочей папки — не пишем и честно сообщаем
                отклонено.append(str(имя))
                continue
            open(os.path.join(tmp, н), "wb").write(base64.b64decode(b64 or ""))
        os.makedirs(os.path.join(tmp, "out"), exist_ok=True)
        if эгресс:
            от = _поднять_egress(домены)
            if not isinstance(от, str):
                return от
            прокси = от
        t0 = time.monotonic()
        cmd = ["docker", "run", "--rm", "--interactive",
               "--memory", str(r.память), "--cpus", str(r.цпу), "--pids-limit", PIDS,
               "-v", f"{tmp}:/work", "-w", "/work"]
        if env_файл:
            cmd += ["--env-file", env_файл]
        if эгресс:
            cmd += ["--network", СЕТЬ_EGRESS,
                    "-e", f"HTTP_PROXY=http://{прокси}:3128",
                    "-e", f"HTTPS_PROXY=http://{прокси}:3128",
                    "-e", "NO_PROXY=localhost,127.0.0.1"]
        else:
            cmd += ["--network", "bridge" if сеть else "none"]
        cmd += [r.образ] + [str(c) for c in (r.команда or [])]
        p, истёк, цпу = _запустить(
            cmd, json.dumps(r.вход or {}, ensure_ascii=False).encode("utf-8"),
            max(5, min(r.таймаут or TIMEOUT, 300)))
        if истёк:
            return {"error_class": "SandboxTimeout",
                    "traceback": f"тул не ответил за {r.таймаут or TIMEOUT} с",
                    "exit_code": 511, "секунд": round(time.monotonic() - t0, 1), "цпу_сек": цпу}
        сек = round(time.monotonic() - t0, 1)
        out, err = p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")
        файлы = _выход_файлы(tmp)
        if p.returncode == 0:
            return {"stdout": out[:16000], "stderr": err[:2000] if err.strip() else "",
                    "exit_code": 0, "секунд": сек, "файлы": файлы, "цпу_сек": цпу,
                    **({"отклонены": отклонено} if отклонено else {})}
        return {"error_class": _класс_ошибки(err), "traceback": err[:4000],
                "exit_code": p.returncode, "секунд": сек, "stdout": out[:4000], "цпу_сек": цпу,
                **({"отклонены": отклонено} if отклонено else {})}
    finally:
        if прокси:
            _убрать_egress(прокси)
        if env_файл:
            try:
                os.remove(env_файл)
            except OSError:
                pass
        shutil.rmtree(tmp, ignore_errors=True)


# ── сессии (срез 3): том = /work, живущий между шагами ───────────────────────────────────────────

def _том(ид: str) -> str:
    return СЕСС_ПРЕФИКС + str(ид)


def _том_есть(имя_тома: str) -> bool:
    try:
        пр = subprocess.run(["docker", "volume", "ls", "-q", "--filter", "name=" + имя_тома],
                            capture_output=True, timeout=15)
        return имя_тома in пр.stdout.decode("utf-8", "replace").split()
    except Exception:  # noqa: BLE001 — без docker сессий не будет, и это данные, не падение
        return False


def _жатва(имя_тома: str) -> dict:
    """Файлы /work/out из тома — контейнером-читателем ({имя: base64|None} по тем же капам).
    Том монтируется в разовый контейнер без сети; ничего не исполняется из данных."""
    try:
        пр = subprocess.run(["docker", "run", "--rm", "--network", "none",
                             "-v", f"{имя_тома}:/work", "--entrypoint", "python", IMAGE,
                             "-c", _ЖАТВА], capture_output=True, timeout=60)
    except Exception as ex:  # noqa: BLE001
        return {}
    if пр.returncode != 0:
        return {}
    try:
        сырые = json.loads(пр.stdout.decode("utf-8", "replace") or "{}")
    except Exception:  # noqa: BLE001
        return {}
    файлы, всего = {}, 0
    for имя, b64 in (сырые or {}).items():
        размер = len(base64.b64decode(b64 or "")) if isinstance(b64, str) else 0
        if размер > ВЫХ_КАП_ФАЙЛ or всего + размер > ВЫХ_КАП_ВСЕГО:
            файлы[имя] = None
            continue
        всего += размер
        файлы[имя] = b64
    return файлы


def _жатва_на_диск(ид: str, файлы: dict) -> None:
    """Жнец успел раньше владельца: урожай — в файл, 7 дней его можно забрать закрытием."""
    try:
        os.makedirs(ЖАТВА_КАТ, exist_ok=True)
        with open(os.path.join(ЖАТВА_КАТ, ид + ".json"), "w", encoding="utf-8") as f:
            json.dump({"файлы": файлы, "закрыт": time.time()}, f)
    except OSError:
        pass


def _жатва_с_диска(ид: str) -> dict | None:
    путь = os.path.join(ЖАТВА_КАТ, ид + ".json")
    try:
        with open(путь, encoding="utf-8") as f:
            д = json.load(f)
    except Exception:  # noqa: BLE001 — нет файла или битый: сессии нет, это данные
        return None
    if time.time() - float(д.get("закрыт") or 0) > ЖАТВА_ХРАНИТЬ:
        try:
            os.remove(путь)
        except OSError:
            pass
        return None
    return dict(д.get("файлы") or {})


@app.post("/session/open")
def session_open(r: SessionOpenReq, x_runner_key: str = Header("")):
    """Создать том сессии. id присылает API (сущность `сессия` уже записана), раннер —
    хранитель тома. Предел СЕСС_МАКС — тома живут на диске раннера, без предела
    забытые сессии заливают host."""
    if KEY and x_runner_key != KEY:
        raise HTTPException(401, "неверный ключ runner")
    ид = str(r.session or "").strip()
    if not ид or ".." in ид or "/" in ид:
        return {"error_class": "SessionError", "traceback": "плохой id сессии", "exit_code": 511, "секунд": 0}
    with _ЗАМОК:
        if len(_СЕСС) >= СЕСС_МАКС:
            return {"error_class": "SessionQuota",
                    "traceback": f"на раннере {len(_СЕСС)} сессий (предел {СЕСС_МАКС}) — закройте свободные",
                    "exit_code": 511, "секунд": 0}
    try:
        subprocess.run(["docker", "volume", "create", _том(ид)], capture_output=True, timeout=30, check=True)
    except Exception as ex:  # noqa: BLE001 — docker мёртв = отказ среды, не падение раннера
        return {"error_class": "SandboxUnavailable", "traceback": f"docker volume create: {ex}",
                "exit_code": 511, "секунд": 0}
    with _ЗАМОК:
        _СЕСС[ид] = {"создано": time.time(), "last": time.time(),
                     "ttl": max(600, min(int(r.ttl_sec or 0) or 3600, СЕСС_ЖЁСТКИЙ_TTL))}
    return {"session": ид, "том": _том(ид), "ttl_sec": _СЕСС[ид]["ttl"]}


@app.post("/session/exec")
def session_exec(r: SessionExecReq, x_runner_key: str = Header("")):
    """Шаг сессии: контейнер с томом сессии в /work. Загрузчик кладёт файлы и main.py
    (данные — в stdin, не в argv), затем os.execv на изолированный python — контракт
    наблюдений тот же, что у /exec. out/ — общий для всех шагов, жнётся при закрытии."""
    if KEY and x_runner_key != KEY:
        raise HTTPException(401, "неверный ключ runner")
    ид = str(r.session or "").strip()
    with _ЗАМОК:
        if ид not in _СЕСС:
            return {"error_class": "SessionNotFound", "traceback": f"сессии «{ид}» нет (жнец или рестарт)",
                    "exit_code": 511, "секунд": 0}
    конверт = json.dumps({"код": r.код, "файлы": r.файлы or {}}, ensure_ascii=False).encode("utf-8")
    t0 = time.monotonic()
    cmd = ["docker", "run", "--rm", "--interactive", "--network", "none",
           "--memory", MEM, "--cpus", CPUS, "--pids-limit", PIDS,
           "-v", f"{_том(ид)}:/work", "-w", "/work", IMAGE, "python", "-I", "-c", _ЗАГРУЗЧИК]
    p, истёк, цпу = _запустить(cmd, конверт, max(5, min(r.таймаут or TIMEOUT, 300)))
    if истёк:
        return {"error_class": "SandboxTimeout", "traceback": "шаг сессии не ответил за тайм-аут",
                "exit_code": 511, "секунд": round(time.monotonic() - t0, 1), "цпу_сек": цпу}
    with _ЗАМОК:
        if ид in _СЕСС:          # шаг трогает сессию — TTL скользящий
            _СЕСС[ид]["last"] = time.time()
    сек = round(time.monotonic() - t0, 1)
    out, err = p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")
    if p.returncode == 0:
        return {"stdout": out[:16000], "stderr": err[:2000], "exit_code": 0, "секунд": сек,
                "цпу_сек": цпу}
    return {"error_class": _класс_ошибки(err), "traceback": err[:4000],
            "exit_code": p.returncode, "секунд": сек, "stdout": out[:4000], "цпу_сек": цпу}


@app.post("/session/close")
def session_close(r: SessionCloseReq, x_runner_key: str = Header("")):
    """Жатва /work/out и удаление тома. Жнец мог успеть раньше — урожай отдаём с диска;
    том без записи (рестарт раннера) — собираем и удаляем, не оставляя мусора."""
    if KEY and x_runner_key != KEY:
        raise HTTPException(401, "неверный ключ runner")
    ид = str(r.session or "").strip()
    with _ЗАМОК:
        _СЕСС.pop(ид, None)
    том = _том(ид)
    if _том_есть(том):
        файлы = _жатва(том)
        subprocess.run(["docker", "volume", "rm", том], capture_output=True, timeout=30)
        return {"файлы": файлы, "как": "закрыта"}
    урожай = _жатва_с_диска(ид)
    if урожай is not None:
        return {"файлы": урожай, "как": "жнец_раньше"}
    return {"файлы": {}, "как": "нет_сессии"}


@app.get("/session/list")
def session_list(x_runner_key: str = Header("")):
    """Живые сессии раннера — сверка реестра API с томами (отладка и жнец)."""
    if KEY and x_runner_key != KEY:
        raise HTTPException(401, "неверный ключ runner")
    with _ЗАМОК:
        return [{"session": k, "создано": v["создано"], "last": v["last"], "ttl": v["ttl"]}
                for k, v in sorted(_СЕСС.items())]


def _жнец_проход() -> int:
    """Протухшие сессии: жатва на диск (владелец ещё заберёт) + удалить том."""
    with _ЗАМОК:
        просрочено = [к for к, v in _СЕСС.items() if time.time() - v["last"] > v["ttl"]]
    for ид in просрочено:
        файлы = _жатва(_том(ид))
        _жатва_на_диск(ид, файлы)
        subprocess.run(["docker", "volume", "rm", _том(ид)], capture_output=True, timeout=30)
        with _ЗАМОК:
            _СЕСС.pop(ид, None)
    # урожай старше 7 дней — убрать (забрали или забыли: хранить вечно нечем)
    try:
        for имя in os.listdir(ЖАТВА_КАТ):
            путь = os.path.join(ЖАТВА_КАТ, имя)
            try:
                if time.time() - os.path.getmtime(путь) > ЖАТВА_ХРАНИТЬ:
                    os.remove(путь)
            except OSError:
                pass
    except OSError:
        pass
    return len(просрочено)


def _жнец():  # pragma: no cover — фон-нить
    while True:
        time.sleep(60)
        try:
            _жнец_проход()
        except Exception:  # noqa: BLE001 — жнец не роняет раннер
            pass


def _восстановить_сессии():
    """Рестарт раннера: тома пережили процесс — вернуть их в реестр с жёстким TTL
    (владелец в API живёт в сущности `сессия` и закроет свою по id как ни в чём не бывало)."""
    try:
        пр = subprocess.run(["docker", "volume", "ls", "-q", "--filter", "name=" + СЕСС_ПРЕФИКС],
                            capture_output=True, timeout=15)
    except Exception:  # noqa: BLE001
        return
    with _ЗАМОК:
        for имя in пр.stdout.decode("utf-8", "replace").split():
            _СЕСС[имя[len(СЕСС_ПРЕФИКС):]] = {
                "создано": time.time(), "last": time.time(), "ttl": СЕСС_ЖЁСТКИЙ_TTL}


_восстановить_сессии()
threading.Thread(target=_жнец, daemon=True).start()


if __name__ == "__main__":
    # Слушаем 127.0.0.1 (host-сеть): API рядом, наружу раннер не торчит;
    # X-Runner-Key — второй слой, а не единственная граница.
    import uvicorn
    uvicorn.run(app, host=os.getenv("ABOP_RUNNER_HOST", "127.0.0.1"),
                port=int(os.getenv("ABOP_RUNNER_PORT", "8790")))
