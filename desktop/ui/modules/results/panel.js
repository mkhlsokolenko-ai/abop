// Раздел «Результаты» (v11.3, мокап results/filterBlock) — витрина готовых расчётов.
//
// Живое наполнение: результат = прогон с итогом. Журнал прогонов уже отвечает на «как шла
// работа» (фильтры агентов, дат, глубины) — этот экран отвечает на другое: «что готово и где
// артефакт». Поэтому карточка здесь — entry мокапа (значок документа, итог, отчёт), а не строка
// журнала, и действие первое — «Отчёт PDF», а не «открыть прогон».
import { icon } from "../../core/icons.js";
import { esc } from "../../core/cards.js";
import { звёзды } from "../../core/store.js";

const R = "/api/modules/runs";

export async function mount(root, ctx) {
  const { api, toast, humanError, fileToast } = ctx;
  let runs = [], total = 0, err = "", loading = true, q = "", verdict = "", _t = null;

  async function load() {
    loading = true; err = ""; render();
    const p = new URLSearchParams();
    if (q) p.set("q", q);
    // «Избранное» — локальный фильтр (звёзды на этой машине), на сервер не уходит
    if (verdict && verdict !== "star") p.set("verdict", verdict);
    p.set("limit", "60");
    try {
      const r = await api(R + "/list?" + p.toString());
      runs = r.runs || []; total = r.total || 0;
    } catch (e) { err = humanError(e); runs = []; }
    if (verdict === "star") runs = runs.filter((r) => звёзды.есть(r.id));
    loading = false; render();
  }

  const fmtDate = (s) => { try { return new Date(s).toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", year: "2-digit", hour: "2-digit", minute: "2-digit" }); } catch { return String(s || ""); } };
  const fmtCost = (c) => (c == null ? "—" : (Number(c) >= 1 ? Math.round(Number(c)) : Number(c)).toLocaleString("ru-RU") + " ₽");

  async function отчёт(id, btn) {
    btn.disabled = true; const t = btn.textContent; btn.textContent = "…";
    try {
      const r = await api(R + "/report/" + encodeURIComponent(id), { method: "POST", body: JSON.stringify({}) });
      if (r && r.ok) fileToast("Отчёт сохранён", r.path);
      else toast(humanError(r), "danger");
    } catch (e) { toast(humanError(e), "danger"); }
    btn.disabled = false; btn.textContent = t;
  }

  // Карточка-результат (entry мокапа): документ слева, итог справа, отчёт — первое действие.
  function карточка(r) {
    const ok = r.verdict_ok;
    const ид = String(r.id || "");
    const мета = [r.agent_name || r.agent_id, r.family, fmtDate(r.created_at), fmtCost(r.cost)].filter(Boolean).join(" · ");
    return `<div class="entry" data-run="${esc(ид)}" style="cursor:pointer" title="Карточка прогона в журнале">
      ${icon("doc")}
      <span class="col"><b style="font-size:13.5px">${esc(r.agent_name || r.agent_id || "Прогон")}</b><small>${esc(мета)}</small></span>
      <span class="tag${ok ? " ok" : " mid"}">${ok ? "пройден" : "замечания"}</span>
      <button type="button" class="outline" data-report="${esc(ид)}" title="Отчёт прогона — печатный документ">${icon("download")}Отчёт PDF</button>
      ${icon("right")}
    </div>`;
  }

  function render() {
    const таб = (v, t) => `<button type="button" class="${verdict === v ? "on" : ""}" data-verdict="${v}">${t}</button>`;
    const пусто = `<div class="note10">${verdict === "star"
      ? "Избранного нет: звезда — на карточке прогона в журнале (кнопка «В избранное»)."
      : q || verdict
        ? "По этим условиям готовых результатов нет — всего в журнале: " + total + "."
        : "Готовых результатов пока нет. Запустите агента в чате — итог появится здесь и в журнале прогонов."}</div>`;
    root.innerHTML = `<div class="page13">
      <div class="row wrap intro">
        <h1 class="title-screen">Результаты</h1>
        <span class="space"></span>
        <div class="head-links"><span class="tag">готово · ${runs.length}${total > runs.length ? " из " + total : ""}</span></div>
      </div>
      <div class="origin">Готовые расчёты агентов: итог, отчёт и путь к прогону. Живые данные — журнал прогонов; карточка разговора остаётся в чате.</div>
      ${err ? `<div class="empty"><p style="color:var(--danger)">${esc(err)}</p><button class="btn sm" id="rRetry">Повторить</button></div>` : ""}
      <div class="tabs">
        ${таб("", "Все")}
        ${таб("issues", "С замечаниями")}
        ${таб("ok", "Чисто")}
        ${таб("star", "Избранное")}
      </div>
      <div class="pills row wrap">
        <input id="rq" value="${esc(q)}" placeholder="Поиск: агент, отдел, прогон" aria-label="Поиск результатов" style="flex:1;min-width:220px;max-width:340px"/>
        <button type="button" class="ico" id="rReload" title="Обновить" aria-label="Обновить">${icon("refresh")}</button>
      </div>
      ${loading ? `<div class="skel" style="height:52px;margin:8px 0"></div>` : `<section class="block10">${runs.map(карточка).join("") || пусто}</section>`}
    </div>`;
    const рт = root.querySelector("#rRetry"); if (рт) рт.onclick = () => load();
    const поле = root.querySelector("#rq");
    if (поле) {
      поле.onkeydown = (e) => { if (e.key === "Enter") { q = поле.value.trim(); load(); } };
      поле.oninput = () => { clearTimeout(_t); _t = setTimeout(() => { q = поле.value.trim(); load(); }, 400); };
    }
    const рл = root.querySelector("#rReload"); if (рл) рл.onclick = () => load();
    root.querySelectorAll("[data-verdict]").forEach((b) => b.onclick = () => { verdict = b.dataset.verdict; load(); });
    root.querySelectorAll("[data-report]").forEach((b) => b.onclick = (e) => { e.stopPropagation(); отчёт(b.dataset.report, b); });
    root.querySelectorAll("[data-run]").forEach((строка) => строка.onclick = (e) => {
      if (e.target.closest("[data-report]")) return;
      ctx.open("runs", { run: строка.dataset.run });
    });
  }

  await load();
  return { refresh: load };
}
