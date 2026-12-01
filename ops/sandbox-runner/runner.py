# -*- coding: utf-8 -*-
"""HTTP-runner песочниц: POST /exec {код, файлы, таймаут} → наблюдение данными.

Границы те же, что в server/sandbox.py: --network none, лимиты, код файлом.
Секрет: заголовок X-Runner-Key = ABOP_RUNNER_KEY env (общий с API-контейнером).
"""
import json, os, subprocess, tempfile, shutil, time
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

app = FastAPI()
KEY = os.getenv("ABOP_RUNNER_KEY", "")
IMAGE = os.getenv("ABOP_SANDBOX_IMAGE", "abop-sandbox:latest")
MEM = os.getenv("ABOP_SANDBOX_MEM", "512m"); CPUS = os.getenv("ABOP_SANDBOX_CPUS", "1")
PIDS = os.getenv("ABOP_SANDBOX_PIDS", "128"); TIMEOUT = int(os.getenv("ABOP_SANDBOX_TIMEOUT", "60"))

class Req(BaseModel):
    код: str = ""
    файлы: dict = {}
    таймаут: int | None = None

@app.get("/health")
def health(): return {"ok": True, "образ": IMAGE}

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
        класс = "ExecutionError"
        for line in err.splitlines():
            for токен in line.replace(":", " ").split():
                if токен.endswith("Error") or токен.endswith("Exception"):
                    класс = токен; break
        return {"error_class": класс, "traceback": err[:4000], "exit_code": p.returncode,
                "секунд": сек, "stdout": out[:4000]}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    # Слушаем 127.0.0.1 (host-сеть): API рядом, наружу раннер не торчит;
    # X-Runner-Key — второй слой, а не единственная граница.
    import uvicorn
    uvicorn.run(app, host=os.getenv("ABOP_RUNNER_HOST", "127.0.0.1"),
                port=int(os.getenv("ABOP_RUNNER_PORT", "8790")))
