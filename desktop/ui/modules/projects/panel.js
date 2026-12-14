// Раздел «Проекты» (v11.3, мокап projects) — живые проекты: локальные группы чатов и прогонов.
//
// Проект = одна работа глазами человека: вокруг неё собираются диалоги и результаты
// (мокап: projectNames + project экран с секциями). Хранение локальное (store.js, эта
// машина — как в мокапе); привязка — кнопка «В проект» на карточке прогона и «прикрепить
// чат» на экране проекта. Данные внутри живые: чаты — ручка threads, прогоны — runs/list.
import { icon } from "../../core/icons.js";
import { esc } from "../../core/cards.js";
import { проекты } from "../../core/store.js";

const R = "/api/modules/runs";

export async function mount(root, ctx) {
  const { api, toast, humanError } = ctx;
  let выбор = "";        // id открытого проекта (экран проекта) — пусто = список
  let runs = [], нити = [];
  let загрузка = true, ошибка = "";

  async function load() {
    загрузка = true; ошибка = ""; render();
    const [р, ч] = await Promise.all([
      api(R + "/list?limit=80").catch((e) => { ошибка = humanError(e); return {}; }),
      api("/api/modules/chat/threads").catch(() => []),
    ]);
    runs = (р && р["runs"]) || [];
    нити = Array.isArray(ч) ? ч : ((ч && ч["threads"]) || []);
    загрузка = false; render();
  }

  const прогон = (r) => (id) => String((r || {})["id"] || "");
  const прогоныПроекта = (pid) => runs.filter((r) => проекты.кого("run:" + String(r.id)) === pid);
  const нитиПроекта = (pid) => нити.filter((н) => проекты.кого("thread:" + String(н.id)) === pid);

  const fmtDate = (s) => { try { return new Date(s).toLocaleDateString("ru-RU", { day: "2-digit", month: "2-digit" }); } catch { return ""; } };

  // Список проектов (мокап: grid box stack, «Результаты · N» + «Открыть проект»).
  function списокHTML() {
    const все = проекты.все();
    if (!все.length) {
      return `<section class="block10"><div class="note10">Проектов пока нет. Создайте первый — или кнопкой
        «В проект» на карточке прогона в журнале: она привязывает прогон к проекту и создаёт его на месте.</div></section>`;
    }
    return `<div class="gridP">
      ${все.map((п) => {
        const пР = прогоныПроекта(п["id"]).length, пН = нитиПроекта(п["id"]).length;
        return `<div class="block10" style="cursor:pointer" data-open="${esc(п["id"])}" title="Открыть проект">
          <div class="row wrap"><h3 class="withIcon">${icon("cabinet")}${esc(п["имя"])}</h3></div>
          <div class="note10">Результаты · ${пР} · Диалоги · ${пН}</div>
          <div class="row"><button type="button" class="btn sm" data-open="${esc(п["id"])}">${icon("right")}Открыть проект</button></div>
        </div>`;
      }).join("")}
    </div>`;
  }

  // Экран проекта (мокап project(i)): Диалоги · Результаты · Решения · Источники + «Начать диалог».
  function проектHTML(п) {
    const pid = п["id"];
    const пР = прогоныПроекта(pid), пН = нитиПроекта(pid);
    const решения = пР.filter((r) => !r.verdict_ok);
    const незакреп = нити.filter((н) => !проекты.кого("thread:" + String(н.id)));
    const рядПрогона = (r) => `<div class="entry" style="cursor:pointer" data-run="${esc(String(r.id))}">
      ${icon("doc")}<span class="col"><b>${esc(r.agent_name || r.agent_id || "Прогон")}</b>
      <small>№${esc(String(r.id).slice(0, 18))} · ${esc(fmtDate(r.created_at))} · ${r.verdict_ok ? "пройден" : "замечания"}</small></span>
      ${r.verdict_ok ? '<span class="tag ok">пройден</span>' : '<span class="tag mid">замечания</span>'}
      ${icon("right")}</div>`;
    const рядЧата = (н) => `<div class="entry" style="cursor:pointer" data-thread="${esc(String(н.id))}">
      ${icon("chat")}<span class="col"><b>${esc(н.title || "Новый чат")}</b>
      <small>обновлён ${esc(fmtDate(н.updated_at))}</small></span>${icon("right")}</div>`;
    const прикрепить = незакреп.length
      ? `<select id="pjAttach" aria-label="Прикрепить чат к проекту" style="padding:8px 10px;border-radius:9px;border:1px solid var(--border);background:var(--field);color:var(--text);font-size:12.5px">
          <option value="">прикрепить чат…</option>
          ${незакреп.slice(0, 30).map((н) => `<option value="${esc(String(н.id))}">${esc((н.title || "Новый чат").slice(0, 60))}</option>`).join("")}
        </select>`
      : `<span class="note10">все чаты уже распределены</span>`;
    return `<div class="page13">
      <div class="row wrap intro">
        <button type="button" class="btn sm" id="pjBack">${icon("left")}Проекты</button>
        <h1 class="title-screen">${esc(п["имя"])}</h1>
        <span class="space"></span>
        <button type="button" class="btn sm" id="pjNew" title="Новый чат для этой работы">${icon("plus")}Начать диалог</button>
        <button type="button" class="ico danger" id="pjDel" title="Удалить проект (чаты и прогоны останутся)" aria-label="Удалить проект">${icon("trash")}</button>
      </div>
      <div class="origin">Локальная группа на этой машине: прогон привязывается кнопкой «В проект» в его карточке, чат — выбором ниже. Сами чаты и прогоны живут на сервере ABOP.</div>
      <div class="stack">
        <section class="block10">
          <div class="row wrap"><h3 class="withIcon">${icon("chat")}Диалоги · ${пН.length}</h3><span class="space"></span>${прикрепить}</div>
          <div class="stack">${пН.map(рядЧата).join("") || '<div class="note10">Диалогов в проекте нет — прикрепите чат или начните новый.</div>'}</div>
        </section>
        <section class="block10">
          <div class="row wrap"><h3 class="withIcon">${icon("doc")}Результаты · ${пР.length}</h3></div>
          <div class="stack">${пР.map(рядПрогона).join("") || '<div class="note10">Результатов нет: «В проект» — кнопка на карточке прогона в журнале.</div>'}</div>
        </section>
        ${решения.length ? `<section class="block10">
          <div class="row wrap"><h3 class="withIcon">${icon("decisions")}Ждут решения · ${решения.length}</h3></div>
          <div class="stack">${решения.map(рядПрогона).join("")}</div>
        </section>` : ""}
        <section class="block10">
          <div class="row wrap"><h3 class="withIcon">${icon("link")}Источники</h3></div>
          <div class="note10">Источники каждого расчёта — в карточке прогона («Основания и исполнение» и вкладка «Затраты»): модель, навыки и вызовы. Отдельного реестра источников у проекта нет — так честно.</div>
        </section>
      </div>
    </div>`;
  }

  function render() {
    const п = проекты.все().find((x) => x["id"] === выбор);
    root.innerHTML = `<div class="page13">
      ${загрузка ? `<div class="skel" style="height:52px;margin:8px 0"></div>` : ""}
      ${ошибка ? `<div class="empty"><p style="color:var(--danger)">${esc(ошибка)}</p></div>` : ""}
      ${п ? проектHTML(п) : `
        <div class="row wrap intro">
          <h1 class="title-screen">Проекты</h1>
          <span class="space"></span>
          <button type="button" class="btn sm primary" id="pjCreate">${icon("plus")}Создать проект</button>
        </div>
        <div class="origin">Группы чатов и прогонов вокруг одной работы. Прогоны привязываются кнопкой «В проект» в журнале, чаты — на экране проекта. Хранение локальное.</div>
        ${списокHTML()}`}
      </div>`;
    const сзд = root.querySelector("#pjCreate");
    if (сзд) сзд.onclick = () => ctx.modal("Новый проект", `<div style="display:flex;flex-direction:column;gap:8px">
        <input id="pjName" placeholder="Имя проекта" style="padding:10px 12px;border-radius:9px;border:1px solid var(--border);background:var(--field);color:var(--text);font-size:13px">
        <div class="dcard-note">Проект — локальная группа (эта машина, как в мокапе). Чаты и прогоны в нём живут на сервере.</div>
      </div>`, async (б) => {
      const имя = (б.querySelector("#pjName").value || "").trim();
      if (!имя) { toast("Дайте проекту имя", "warn"); return false; }
      const п2 = проекты.создать(имя);
      if (!п2) { toast("Не создался", "danger"); return false; }
      выбор = п2["id"];
      toast("Проект создан", "ok");
    }, "Создать", { width: "420px" });
    root.querySelectorAll("[data-open]").forEach((б) => (б.onclick = () => { выбор = б.dataset.open; render(); }));
    const наз = root.querySelector("#pjBack"); if (наз) наз.onclick = () => { выбор = ""; render(); };
    const нов = root.querySelector("#pjNew"); if (нов) нов.onclick = () => ctx.open("chat", { newTask: { text: "" } });
    const дел = root.querySelector("#pjDel"); if (дел) дел.onclick = async () => {
      if (!(await ctx.confirm({ title: "Удалить проект?", text: "Чаты и прогоны останутся на месте — исчезнет только группировка.", okLabel: "Удалить" }))) return;
      проекты.удалить(выбор); выбор = ""; toast("Проект удалён"); render();
    };
    root.querySelectorAll("[data-run]").forEach((б) => (б.onclick = () => ctx.open("runs", { run: б.dataset.run })));
    root.querySelectorAll("[data-thread]").forEach((б) => (б.onclick = () => ctx.open("chat", { thread: б.dataset.thread })));
    const прик = root.querySelector("#pjAttach"); if (прик) прик.onchange = () => {
      if (!прик.value) return;
      проекты.связь("thread:" + прик.value, выбор);
      toast("Чат в проекте", "ok");
      render();
    };
  }

  await load();
  return { refresh: load };
}
