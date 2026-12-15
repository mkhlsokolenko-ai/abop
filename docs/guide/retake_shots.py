# -*- coding: utf-8 -*-
"""Пересъёмка и новые снимки для руководств (процедура — README «Как обновить снимки»).

Стенд: локальный ABOP (ABOP_DEV_AUTH=1) на порту SHOT_PORT, UI — /desktop-ui/.
Демо-учётка вымышленная: ответ /api/auth/me подменяется перехватом (в кадре не должно
быть реальных имён). Стрим для кадра 5.1-бис — локальный SSE-стаб LLM (см. _sse_stub).

Запуск (стенд уже поднят, см. конец файла):
    python docs/guide/retake_shots.py                          # все кадры в docs/guide/img/
    python docs/guide/retake_shots.py d01-chat d10-zadacha     # только названные
"""
from __future__ import annotations

import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

КОРЕНЬ = Path(__file__).resolve().parents[2]
IMG = Path(__file__).resolve().parent / "img"
SHOT_PORT = int(__import__("os").environ.get("SHOT_PORT", "8092"))
# SHOT_BASE — полный адрес (например, прод http://5.129.192.63:8091/desktop-ui/) для кадров,
# которые стабильно снимаются только там (экран входа веб-версии: на стенде без ABOP_DESKTOP_KC
# диалог входа мигает пустым — см. журнал 15.12).
BASE = __import__("os").environ.get("SHOT_BASE") or f"http://127.0.0.1:{SHOT_PORT}/desktop-ui/"

# ── демо-учётка (вымышленная, как требует README) ─────────────────────────────────────────────
ДЕМО_Я = {
    "authed": True, "level": "user", "can_approve": False,
    "user": "demo@abop.local", "email": "demo@abop.local",
    "name": "Алексей Морозов", "department": "Аудит", "roles": ["user"],
}

# ── SSE-стаб LLM: фазы «размышления» с паузами + токены ответа ───────────────────────────────
_SSE_CHUNK = (
    "data: {\"choices\":[{\"delta\":{\"content\":%s}}]}\n\n"
)


def _sse_answer() -> bytes:
    """Ответ стаба: медленный старт (фазы размышления успевают смениться) + текст по словам."""
    слова = ("Готово: расхождений нет — три документа сверены, суммы совпадают до копейки. "
             "Отчёт приложен карточкой ниже.").split(" ")
    части = ["".join("data: {\"choices\":[{\"delta\":{\"content\":\"%s \"}}]}\n\n" % с) for с in слова]
    части.append("data: {\"choices\":[{\"delta\":{},\"finish_reason\":\"stop\"}]}\n\n")
    части.append("data: [DONE]\n\n")
    return "".join(части).encode("utf-8")


class _Stub(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802 — BaseHTTPRequestHandler
        n = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(n)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        time.sleep(2.5)                      # «Эйп думает»: успевают пройти фазы Думаю→Прогекаю→Пишу
        for кусок in _sse_answer().split(b"data: "):
            if not кусок.strip():
                continue
            self.wfile.write(b"data: " + кусок)
            self.wfile.flush()
            time.sleep(0.12)
        time.sleep(1.0)                      # хвост: фоновая строка «✓ 1 ⏵ 0» видна в кадре

    def log_message(self, *a):  # noqa: ARG002 — тихий стаб
        pass


def _sse_stub(port: int) -> None:
    ThreadingHTTPServer(("127.0.0.1", port), _Stub).serve_forever()


# ── подсветка полей (оранжевая рамка + номер, как на прежних снимках) ────────────────────────
_РАМКА = """
(номера) => {                       // [[селектор, номер], …] — обводим и ставим бейдж
  for (const [сел, номер] of номера) {
    const el = document.querySelector(сел);
    if (!el) continue;
    const r = el.getBoundingClientRect();
    const d = document.createElement('div');
    d.style.cssText = 'position:fixed;z-index:99999;left:' + (r.left - 4) + 'px;top:' + (r.top - 4) +
      'px;width:' + (r.width + 8) + 'px;height:' + (r.height + 8) +
      'px;border:3px solid #ff8a00;border-radius:6px;pointer-events:none';
    document.body.appendChild(d);
    const n = document.createElement('div');
    n.textContent = String(номер);
    n.style.cssText = 'position:fixed;z-index:100000;left:' + (r.left - 16) + 'px;top:' + (r.top - 16) +
      'px;width:26px;height:26px;border-radius:13px;background:#ff8a00;color:#fff;' +
      'font:700 14px/26px system-ui;text-align:center';
    document.body.appendChild(n);
  }
}
"""


def _снять(pw, имя: str, подготовка, номера=None, wide: int = 1800, high: int = 1100) -> None:
    b = pw.chromium.launch()
    стр = b.new_page(viewport={"width": wide, "height": high})
    стр.route(f"**/api/auth/me", lambda r: r.fulfill(json=ДЕМО_Я))
    подготовка(стр)
    if номера:
        стр.evaluate(_РАМКА, номера)
    time.sleep(0.4)
    стр.screenshot(path=str(IMG / f"{имя}.jpg"), quality=88, type="jpeg")
    b.close()
    print(имя, "снят")


# ── кадры ──────────────────────────────────────────────────────────────────────────────────────
def d01(стр):      # рис. 4.1: главное окно — приветствие, строка действий, быстрый старт
    стр.goto(BASE)
    стр.wait_for_selector(".landing.start111 h1")
    time.sleep(2.8)                   # недавние чаты + «Продолжить работу» успевают дорисоваться


def d10(стр):      # рис. 5.1: задача набрана, значки под полем, строка действий
    стр.goto(BASE)
    стр.wait_for_selector("#prompt")
    стр.fill("#prompt", "Сверь акты и счёт-фактуры по ООО «Вектор» за декабрь: "
                        "комплектность, суммы, контрагенты. Расхождения собери списком.")
    time.sleep(1.2)


def d02(стр):      # рис. 7.1: журнал прогонов + «Выполняется» над журналом
    стр.goto(BASE)
    стр.wait_for_selector('#nav [data-a="go:runs"]')
    стр.click('#nav [data-a="go:runs"]')
    time.sleep(1.5)


def w31(стр):      # новый рис. 4.4: вход в веб-версии (экран пароля)
    стр.route(f"**/api/auth/me", lambda r: r.fulfill(json={"authed": False}))
    стр.goto(BASE)
    стр.wait_for_selector("#dlg [type=password]")
    стр.fill("#lwUn13", "demo@abop.local")   # input без явного type: селектор [type=text] его не матчит
    стр.fill("#dlg [type=password]", "••••••••••")
    time.sleep(0.8)


def d15(стр):      # новый рис. 5.1-бис: строка размышления + фон (нужен SSE-стаб)
    стр.goto(BASE)
    стр.wait_for_selector("#prompt")
    стр.fill("#prompt", "Собери сводку по просроченным платежам за месяц")
    стр.click('#prompt ~ * [data-a="send"], .composer [data-a="send"]')
    time.sleep(3.0)                       # середина стрима: фазы + таймер + шкала в кадре


# ключ = имя файла, которое ждёт RUKOVODSTVO_POLZOVATELYA.html (img/<ключ>.jpg)
КАДРЫ = {"d01-chat": d01, "d10-zadacha": d10, "d02-progony": d02,
         "w31-web-vhod": w31, "d15-razmyshlenie": d15}

if __name__ == "__main__":
    какие = [a for a in sys.argv[1:] if a in КАДРЫ] or list(КАДРЫ)
    if "d15-razmyshlenie" in какие:
        threading.Thread(target=_sse_stub, args=(8093,), daemon=True).start()
        print("SSE-стаб на :8093 — стенду нужен ROUTEAI_STANDARD_CASCADE=local/stub,"
              " LOCAL_LLM_BASE_URL=http://127.0.0.1:8093/v1 (см. комментарий в конце скрипта)")
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        for имя in какие:
            _снять(pw, имя, КАДРЫ[имя])
    print("готово:", ", ".join(какие))

# Стенд для стрима (перезапуск с env, глухой RouteAI-ключ чтобы каскад шёл только в стаб):
#   ABOP_DEV_AUTH=1 ROUTEAI_API_KEY= ROUTEAI_STANDARD_CASCADE=local/stub \
#   LOCAL_LLM_BASE_URL=http://127.0.0.1:8093/v1 LOCAL_LLM_MODEL=stub \
#   python -m uvicorn server.web_api:app --port 8092
