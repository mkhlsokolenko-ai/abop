// Раздел «Автоматизации» (v11.3, мокап auto) — расписания и цепочки агентов.
//
// Живое наполнение: расписания (/api/modules/agents/schedules — крон-триггеры агентов,
// включая последний фаер) и цепочки (/pipelines). Управление честное: удалить (с
// подтверждением), запустить цепочку (уводит в чат — там визуальная механика прогона и
// подтверждения шагов). Паузы/папок мокапа нет — ручки не существует, пустышку не рисуем.
// Создание остаётся там, где живёт предмет: расписание — «Сделать регулярным» на карточке
// прогона, цепочка — «Собрать цепочку» в чате.
import { icon } from "../../core/icons.js";
import { esc } from "../../core/cards.js";

const A_AG = "/api/modules/agents";
const DELIVER = { chat: "в чат", email: "на почту", redmine: "в Redmine", bookstack: "в BookStack", system: "в систему" };
const FIRE = { fired: "запущен", pending_hitl: "ждёт подтверждения", skipped: "пропущен", error: "ошибка" };

export async function mount(root, ctx) {
  const { api, toast, humanError, confirm: confirmDialog, modal } = ctx;
  let schedules = [], pipelines = [], err = "", loading = true, вкладка = "все";

  async function load() {
    loading = true; err = ""; render();
    const [s, p] = await Promise.all([
      api(A_AG + "/schedules").catch((e) => { err = humanError(e); return []; }),
      api(A_AG + "/pipelines").catch(() => ({})),
    ]);
    schedules = Array.isArray(s) ? s : [];
    pipelines = (p && p.pipelines) || [];
    loading = false; render();
  }

  async function удалитьРасписание(s) {
    if (!(await confirmDialog({ title: "Убрать расписание?", text: `«${esc(s.agent)}» перестанет запускаться автоматически. Будет создана новая версия агента без триггера.`, okLabel: "Убрать" }))) return;
    try {
      await api(A_AG + "/trigger/" + encodeURIComponent(s.agent_id) + "/" + encodeURIComponent(s.trigger_id), { method: "DELETE" });
      toast("Расписание убрано", "ok");
    } catch (e) { toast(humanError(e), "danger"); }
    await load();
  }

  async function удалитьЦепочку(p) {
    if (!(await confirmDialog({ title: "Удалить цепочку?", text: `«${esc(p.name)}» будет удалена. Прогоны в истории чата останутся.`, okLabel: "Удалить" }))) return;
    try {
      await api(A_AG + "/pipelines/" + encodeURIComponent(p.id), { method: "DELETE" });
      toast("Цепочка удалена", "ok");
    } catch (e) { toast(humanError(e), "danger"); }
    await load();
  }

  function запускЦепочки(p) {
    const ov = modal(`Запустить цепочку «${esc(p.name)}»`, `
      <div style="font-size:12px;color:var(--ink-2);line-height:1.5;margin-bottom:8px">Шаги: ${(p.steps || []).map((s) => esc(s.agent_name || s.agent_id)).join(" → ")}. Выход последнего шага пойдёт в чат.</div>
      <textarea id="auTask" rows="3" placeholder="Задача для цепочки (необязательно): ссылка, документ, уточнение…" style="width:100%"></textarea>`,
      async (b) => {
        const task = (b.querySelector("#auTask") || {}).value || "";
        ctx.open("chat", { pipeline: p.id, task });
        return false;
      }, "Запустить", { width: "520px" });
  }

  const когда = (t) => { try { return new Date(t).toLocaleString("ru-RU", { dateStyle: "short", timeStyle: "short" }); } catch { return String(t || ""); } };

  function расписаниеСтрокой(s) {
    const lr = s.last_run || {};
    return `<div class="block10">
      <div class="row wrap"><h3 class="withIcon">${icon("clock")}${esc(s.agent)}</h3>
        <span class="space"></span>
        <button type="button" class="outline" data-sdel="${esc(s.agent_id)}:${esc(s.trigger_id)}" title="Убрать расписание — агент получит новую версию без триггера">${icon("close")}Убрать</button></div>
      <div class="quiet10">${esc(s.cron)}${s.tz ? " · " + esc(s.tz) : ""} · ${DELIVER[s.deliver] || esc(String(s.deliver || ""))}${s.enabled === false ? " · выключено" : ""}</div>
      ${lr && lr.at
        ? `<div class="thin">последний фаер: ${когда(lr.at)} · ${FIRE[lr.status] || esc(String(lr.status || ""))}${lr.findings != null ? " · находок: " + lr.findings : ""}</div>`
        : `<div class="thin">ещё не запускалось</div>`}
    </div>`;
  }

  function цепочкаСтрокой(p) {
    return `<div class="block10">
      <div class="row wrap"><h3 class="withIcon">${icon("chain")}${esc(p.name)}</h3>
        <span class="space"></span>
        <button type="button" class="primary" data-prun="${esc(p.id)}" title="Запустить цепочку — прогон пойдёт в чат">${icon("play")}Запустить</button>
        <button type="button" class="outline" data-pdel="${esc(p.id)}" title="Удалить цепочку">${icon("close")}Удалить</button></div>
      <div class="quiet10">${(p.steps || []).map((s) => esc(s.agent_name || s.agent_id)).join(" → ")}</div>
    </div>`;
  }

  function историяСтрокой(s) {
    const lr = s.last_run || {};
    if (!lr || !lr.at) return "";
    return `<div class="entry" style="cursor:default">
      ${icon("repeat")}
      <span class="col"><b>${esc(s.agent)}</b><small>${esc(s.cron)} · ${когда(lr.at)}</small></span>
      <span class="tag${lr.status === "error" ? " mid" : lr.status === "fired" ? " ok" : ""}">${FIRE[lr.status] || esc(String(lr.status || ""))}${lr.findings != null ? " · " + lr.findings : ""}</span>
    </div>`;
  }

  function render() {
    const таб = (v, t, n) => `<button type="button" class="${вкладка === v ? "on" : ""}" data-tab="${v}">${t} · ${n}</button>`;
    const показ = вкладка === "расписания" ? schedules.map(расписаниеСтрокой).join("")
      : вкладка === "цепочки" ? pipelines.map(цепочкаСтрокой).join("")
      : вкладка === "история" ? (schedules.map(историяСтрокой).join("") || `<div class="note10">Фаеров ещё не было — история появится после первого запуска расписания.</div>`)
      : schedules.map(расписаниеСтрокой).join("") + pipelines.map(цепочкаСтрокой).join("");
    const пусто = показ ? "" : `<div class="note10">Автоматизаций нет. Расписание создаётся на карточке прогона — «Сделать регулярным»; цепочка собирается в чате — «Цепочки» → «Собрать цепочку».</div>`;
    root.innerHTML = `<div class="page13">
      <div class="row wrap intro">
        <h1 class="title-screen">Автоматизации</h1>
        <span class="space"></span>
        <div class="head-links"><span class="tag">${schedules.length + pipelines.length}</span></div>
      </div>
      <div class="origin">Регулярные запуски агентов и цепочки. Прогон идёт в чате: там результат и подтверждения внешних действий.</div>
      ${err ? `<div class="empty"><p style="color:var(--danger)">${esc(err)}</p><button class="btn sm" id="auRetry">Повторить</button></div>` : ""}
      <div class="tabs">
        ${таб("все", "Все", schedules.length + pipelines.length)}
        ${таб("расписания", "Расписания", schedules.length)}
        ${таб("цепочки", "Цепочки", pipelines.length)}
        ${таб("история", "История", schedules.filter((s) => (s.last_run || {}).at).length)}
      </div>
      ${loading ? `<div class="skel" style="height:52px;margin:8px 0"></div>` : `<div class="stack">${показ || пусто}</div>`}
    </div>`;
    const рт = root.querySelector("#auRetry"); if (рт) рт.onclick = () => load();
    root.querySelectorAll("[data-tab]").forEach((b) => b.onclick = () => { вкладка = b.dataset.tab; render(); });
    root.querySelectorAll("[data-sdel]").forEach((b) => b.onclick = () => {
      const [agent_id, trigger_id] = b.dataset.sdel.split(":");
      удалитьРасписание({ agent_id, trigger_id, agent: (schedules.find((x) => String(x.agent_id) === agent_id && String(x.trigger_id) === trigger_id) || {}).agent });
    });
    root.querySelectorAll("[data-prun]").forEach((b) => b.onclick = () => запускЦепочки(pipelines.find((p) => p.id === b.dataset.prun) || { id: b.dataset.prun, name: b.dataset.prun, steps: [] }));
    root.querySelectorAll("[data-pdel]").forEach((b) => b.onclick = () => удалитьЦепочку(pipelines.find((p) => p.id === b.dataset.pdel) || { id: b.dataset.pdel, name: b.dataset.pdel }));
  }

  await load();
  return { refresh: load };
}
