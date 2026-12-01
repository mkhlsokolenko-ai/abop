# -*- coding: utf-8 -*-
"""HTTP-runner песочниц: единый исполнитель контейнеров (ADR-090/ADR-101).

POST /exec {код, файлы, таймаут}          — песочница python (server/sandbox.py)
POST /run  {образ, команда, вход, файлы…} — эфемерный тул отдела (department_tools):
    аргументы JSON в stdin, файлы base64 в /work, выходные — из /work/out.
Границы одни: --network none (сеть — осознанное исключение записи реестра), лимиты,
код/файлы — в рабочей папке, не в argv. Секрет: X-Runner-Key = ABOP_RUNNER_KEY.
"""
import base64, json, os, subprocess, tempfile, shutil, time
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

app = FastAPI()
KEY = os.getenv("ABOP_RUNNER_KEY", "")
IMAGE = os.getenv("ABOP_SANDBOX_IMAGE", "abop-sandbox:latest")
MEM = os.getenv("ABOP_SANDBOX_MEM", "512m"); CPUS = os.getenv("ABOP_SANDBOX_CPUS", "1")
PIDS = os.getenv("ABOP_SANDBOX_PIDS", "128"); TIMEOUT = int(os.getenv("ABOP_SANDBOX_TIMEOUT", "60"))
ВЫХ_КАП_ФАЙЛ = 5 * 1024 * 1024; ВЫХ_КАП_ВСЕГО = 8 * 1024 * 1024

class Req(BaseModel):
    код: str = ""
    файлы: dict = {}
    таймаут: int | None = None

class RunReq(BaseModel):
    образ: str = ""
    команда: list = []
    вход: dict = {}
    файлы: dict = {}       # имя → base64
    сеть: bool = False
    память: str = "256m"
    цпу: str = "0.5"
    таймаут: int | None = None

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
    tmp = tempfile.mkdtemp(prefix="sbx-")
    try:
        with open(os.path.join(tmp, "main.py"), "w", encoding="utf-8") as f:
            f.write((r.файлы or {}).get("__main__") or r.код or "")
        for имя, текст in (r.файлы or {}).items():
            if имя != "__main__":
                open(os.path.join(tmp, имя), "w", encoding="utf-8").write(str(текст))
        t0 = time.monotonic()
        cmd = ["docker", "run", "--rm", "--network", "none", "--memory", MEM, "--cpus", CPUS,
               "--pids-limit", PIDS, "-v", f"{tmp}:/work", "-w", "/work", IMAGE,
               "python", "-I", "/work/main.py"]
        try:
            p = subprocess.run(cmd, capture_output=True, timeout=max(5, min(r.таймаут or TIMEOUT, 300)))
        except subprocess.TimeoutExpired:
            return {"error_class": "SandboxTimeout", "traceback": "тайм-аут runner",
                    "exit_code": 511, "секунд": round(time.monotonic() - t0, 1)}
        сек = round(time.monotonic() - t0, 1)
        out, err = p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")
        if p.returncode == 0:
            return {"stdout": out[:16000], "stderr": err[:2000], "exit_code": 0, "секунд": сек}
        return {"error_class": _класс_ошибки(err), "traceback": err[:4000],
                "exit_code": p.returncode, "секунд": сек, "stdout": out[:4000]}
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
    tmp = tempfile.mkdtemp(prefix="tool-")
    try:
        for имя, b64 in (r.файлы or {}).items():
            open(os.path.join(tmp, str(имя)), "wb").write(base64.b64decode(b64 or ""))
        os.makedirs(os.path.join(tmp, "out"), exist_ok=True)
        t0 = time.monotonic()
        cmd = ["docker", "run", "--rm", "--interactive",
               "--network", "bridge" if r.сеть else "none",
               "--memory", str(r.память), "--cpus", str(r.цпу), "--pids-limit", PIDS,
               "-v", f"{tmp}:/work", "-w", "/work", r.образ] + [str(c) for c in (r.команда or [])]
        try:
            p = subprocess.run(cmd, input=json.dumps(r.вход or {}, ensure_ascii=False).encode("utf-8"),
                               capture_output=True, timeout=max(5, min(r.таймаут or TIMEOUT, 300)))
        except subprocess.TimeoutExpired:
            return {"error_class": "SandboxTimeout",
                    "traceback": f"тул не ответил за {r.таймаут or TIMEOUT} с",
                    "exit_code": 511, "секунд": round(time.monotonic() - t0, 1)}
        сек = round(time.monotonic() - t0, 1)
        out, err = p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")
        файлы = _выход_файлы(tmp)
        if p.returncode == 0:
            return {"stdout": out[:16000], "stderr": err[:2000] if err.strip() else "",
                    "exit_code": 0, "секунд": сек, "файлы": файлы}
        return {"error_class": _класс_ошибки(err), "traceback": err[:4000],
                "exit_code": p.returncode, "секунд": сек, "stdout": out[:4000]}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    # Слушаем 127.0.0.1 (host-сеть): API рядом, наружу раннер не торчит;
    # X-Runner-Key — второй слой, а не единственная граница.
    import uvicorn
    uvicorn.run(app, host=os.getenv("ABOP_RUNNER_HOST", "127.0.0.1"),
                port=int(os.getenv("ABOP_RUNNER_PORT", "8790")))
