# -*- coding: utf-8 -*-
"""Скриншоты веба для README (P2-11): Обзор, Агенты, Канва (Строю/Эксплуатирую).
Запуск: сервер на 127.0.0.1:8091 (ABOP_DEV_AUTH=1) → python tests/shots_web.py
Кладёт PNG в docs/img/readme-*.png. Список снятого — в docs/img/shots.json."""
import asyncio
import json
import os
import sys

from playwright.async_api import async_playwright

BASE = os.getenv("ABOP_SMOKE_URL", "http://127.0.0.1:8091/")
OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "docs", "img")


async def main() -> int:
    os.makedirs(OUT, exist_ok=True)
    снято: list[dict] = []
    async with async_playwright() as p:
        b = await p.chromium.launch()
        pg = await b.new_page(viewport={"width": 1600, "height": 900}, device_scale_factor=2)

        async def снимок(имя: str, хэш: str | None = None, клик: str | None = None,
                         ждать: int = 3500) -> None:
            if хэш:
                await pg.evaluate(f"location.hash='{хэш}'")
            await pg.wait_for_timeout(ждать)
            if клик:
                # force: тост «граф открыт» может перекрыть линзу; DOM-клик надёжнее
                await pg.click(f"button:has-text('{клик}')", force=True)
                await pg.wait_for_timeout(2500)
            файл = f"readme-{имя}.png"
            await pg.screenshot(path=os.path.join(OUT, файл), full_page=True)
            снято.append({"имя": имя, "файл": файл, "хэш": хэш, "клик": клик})
            print("OK", имя)

        await pg.goto(BASE, wait_until="domcontentloaded", timeout=120000)
        await pg.wait_for_timeout(6000)
        await снимок("overview")
        await снимок("agents", "#agents")
        # карточка на «Агентах» открывает паспорт-модалку; на канву ведёт выбор агента
        # в списке сохранённых (карточка агента на канве = openAgentOnCanvas)
        await pg.evaluate("location.hash='#canvas'")
        await pg.wait_for_timeout(3000)
        await pg.get_by_text("Следователь 1С").first.click()
        await pg.wait_for_timeout(4000)
        await снимок("canvas-stroyu", None)
        await снимок("canvas-expluatatsiya", None, клик="Эксплуатирую")
        await b.close()
    with open(os.path.join(OUT, "shots.json"), "w", encoding="utf-8") as f:
        json.dump(снято, f, ensure_ascii=False, indent=1)
    return 0 if len(снято) == 4 else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
