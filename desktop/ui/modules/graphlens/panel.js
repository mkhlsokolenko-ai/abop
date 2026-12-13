// Модуль «Граф» (GraphLens) — интерактивный редактор: палитра→холст→связи→инспектор→проверка→запуск.
// Вёрстка в рецептах ДС. Узлы двигаются мышью, связи тянутся от правого порта к левому.
// Условие на ребре — исполняемая развилка (Д2): при запуске становится предикатом шага цепочки,
// а состояние задания возвращается на холст — статусы, причины пропуска, короткие значения.
import { LBL, esc } from "../../core/cards.js";
// Значки — из общего набора ядра: панель не заводит своих символов.
import { icon } from "../../core/icons.js";
// Стили — из ядра: шесть разных карточек и пять разных подписей в панелях были
// расхождением, а не выбором (DIZAJN, раздел 2).
const G = "/api/modules/graphlens";

const NW = 150, NH = 52;

// Слова статусов шагов — как их называет сайдкар в /job/{id}.
const ST = {
  готово:   { glyph: "✓", cls: "ok" },
  пропущен: { glyph: "⏭", cls: "warn" },
  ошибка:   { glyph: "✗", cls: "danger" },
  идёт:     { glyph: "▶", cls: "go" },
  ждёт:     { glyph: "⏳", cls: "" }
};
const stCls = (s) => (ST[s] || ST["ждёт"]).cls;
const stGlyph = (s) => (ST[s] || ST["ждёт"]).glyph;

export async function mount(root, ctx) {
  const { api, toast, humanError, confirm: confirmDialog } = ctx;
  let palette = [], graphId = null, name = "Новый граф", nodes = [], edges = [], sel = null, nextId = 1, dirty = false;
  let linkFrom = null; // id узла, из которого тянем связь
  let selEdge = null;  // [a, b] выбранной связи — на ней редактируется условие запуска
  let runMap = null;   // узел холста → шаг цепочки ("n2" | "run") из ответа запуска
  let nodeStatus = {}; // узел → {статус, причина?, прогон?, значения?} с задания очереди
  let pollTimer = null;

  function resetRun() { clearTimeout(pollTimer); pollTimer = null; runMap = null; nodeStatus = {}; }

  // Условие на ребре хранится третьим элементом пары: [a, b] или [a, b, {has: "находки"}].
  const edgeWhen = (e) => (e && e.length > 2 && e[2] && typeof e[2] === "object") ? e[2] : null;
  function whenSummary(w) {
    if (!w) return "";
    if (w.has) return `непусто «${w.has}»`;
    if (w.empty) return `пусто «${w.empty}»`;
    if (w.min_count) return `«${(w.min_count || {}).path}» ≥ ${(w.min_count || {}).n}`;
    if (w.eq) return `«${(w.eq || {}).path}» = «${(w.eq || {}).value}»`;
    return "условие";
  }
  function buildWhen(kind, path, n, val) {
    if (kind === "has") return { has: path };
    if (kind === "empty") return { empty: path };
    if (kind === "min_count") return { min_count: { path, n: Math.max(1, +n || 1) } };
    if (kind === "eq") return { eq: { path, value: val } };
    return null;
  }
  // Три молчаливых catch подряд оставляли пустой холст без единого объяснения: палитра не
  // пришла - кликать не по чему, а подсказка «клик добавит блок» продолжала висеть.
  let loadError = "";
  const keep = (e) => { if (!loadError) loadError = humanError(e); };
  try { palette = await api(G + "/palette"); } catch (e) { keep(e); }
  let agentsCat = []; try { agentsCat = await api("/api/modules/agents/catalog"); } catch (e) { keep(e); }
  let saved = []; try { saved = await api(G + "/graphs"); } catch (e) { keep(e); }

  root.innerHTML = `<div style="flex:1;min-width:0;display:flex;flex-direction:column;animation:ape-in .3s ease-out">
    <div style="display:flex;align-items:center;gap:12px;padding:14px 20px;border-bottom:1px solid var(--line);flex-wrap:wrap">
      <div style="display:flex;flex-direction:column;gap:4px">
        <span style="${LBL}">граф агента</span>
        <input id="gName" style="width:220px;padding:6px 10px;border-radius:9px;border:1px solid var(--line-field);background:var(--field);color:var(--ink);font-size:14px;font-weight:700"/>
      </div>
      <select id="gPick" title="Сохранённые графы" style="padding:8px 10px;border-radius:9px;border:1px solid var(--line-field);background:var(--field);color:var(--ink-2);font-size:12px"></select>
      <span id="gDirty" class="chip"></span>
      <div style="margin-left:auto;display:flex;gap:8px;flex-wrap:wrap;align-items:center">
        <input id="gTask" placeholder="Задача для графа…" style="width:210px;padding:9px 12px;border-radius:10px;border:1px solid var(--line-field);background:var(--field);color:var(--ink);font-size:12.5px"/>
        <button id="gNew" class="ico" title="Новый граф" aria-label="Новый граф">${icon("plus")}</button>
        <button id="gCheck" class="ico" title="Проверить граф: связи, права, автономия" aria-label="Проверить граф">✓</button>
        <button id="gSave" class="ico" title="Сохранить граф" aria-label="Сохранить граф">💾</button>
        <button id="gRun" class="ico go" title="Запустить граф движком ABOP" aria-label="Запустить граф">${icon("play")}</button>
        <button id="gDel" class="ico danger" style="display:none" title="Удалить сохранённый граф" aria-label="Удалить сохранённый граф">${icon("trash")}</button>
      </div>
    </div>
    <div style="flex:1;display:flex;min-height:0">
      <div style="width:172px;flex:none;border-right:1px solid var(--line);padding:14px;display:flex;flex-direction:column;gap:8px;overflow:auto">
        <span style="${LBL}">палитра · клик добавит блок</span>
        <div id="gPal" style="display:flex;flex-direction:column;gap:8px"></div>
        <div style="font-size:11.5px;line-height:1.5;color:var(--ink-3);margin-top:6px">Связь: клик на правый порт «→», затем на левый «▸» другого блока. Клик по связи — её условие запуска.</div>
        <div style="font-size:11.5px;line-height:1.5;color:var(--ink-3);margin-top:6px">С клавиатуры: <b>Tab</b> — по узлам и связям, <b>стрелки</b> — двигать (с Shift точнее), <b>Enter</b> — связать два узла (на связи — условие), <b>Delete</b> — удалить, <b>Esc</b> — отменить.</div>
        <div id="gSay" role="status" aria-live="polite" class="sr-only"></div>
      </div>
      <div id="gCanvas" role="application" aria-label="Холст графа. Tab — по узлам, стрелки двигают узел, Enter связывает два узла, Delete удаляет узел, Escape отменяет связывание." style="flex:1;position:relative;overflow:hidden;background:radial-gradient(circle at center, rgba(255,255,255,.05) 1px, transparent 1px) 0 0/22px 22px;cursor:default">
        <svg id="gWires" style="position:absolute;inset:0;width:100%;height:100%;pointer-events:none;overflow:visible"></svg>
      </div>
      <div style="width:264px;flex:none;border-left:1px solid var(--line);padding:14px;overflow:auto">
        <span style="${LBL}">инспектор узла</span>
        <div id="gInsp" style="margin-top:10px"></div>
        <span style="${LBL};display:block;margin-top:18px">проверка исполнимости</span>
        <div id="gChk" style="margin-top:8px;font-size:12px;color:var(--ink-3)">Нажмите «Проверить».</div>
      </div>
    </div></div>`;
  const $ = (id) => root.querySelector("#" + id);

  function setDirty(v) { dirty = v; $("gDirty").textContent = v ? "● не сохранено" : (graphId ? "сохранён" : "черновик"); $("gDirty").style.color = v ? "var(--warn-ink)" : "var(--ink-3)"; }
  function paintPalette() {
    $("gPal").innerHTML = palette.map((p) => `<button class="pal" data-k="${p.kind}" style="display:flex;align-items:center;gap:8px;padding:10px 12px;border:1px solid var(--line);border-radius:11px;background:var(--panel);color:var(--ink);font-size:12.5px;font-weight:600;text-align:left;cursor:pointer"><span>${p.glyph}</span>${esc(p.label)}</button>`).join("");
    $("gPal").querySelectorAll(".pal").forEach((b) => b.onclick = () => addNode(b.dataset.k));
  }
  function paintPick() {
    $("gPick").innerHTML = `<option value="">— графы (${saved.length}) —</option>` + saved.map((g) => `<option value="${g.id}" ${g.id === graphId ? "selected" : ""}>${esc(g.name)}</option>`).join("");
    $("gPick").onchange = (e) => { const g = saved.find((x) => x.id == e.target.value); if (g) loadGraph(g); };
  }
  function addNode(kind) {
    const p = palette.find((x) => x.kind === kind) || { label: kind, glyph: "▦" };
    nodes.push({ id: nextId++, kind, label: p.label, glyph: p.glyph, x: 60 + (nodes.length % 4) * 40, y: 60 + nodes.length * 30, agent_id: null });
    setDirty(true); paint();
  }
  // Подпись узла для экранного диктора: без неё диктор читал только название, и было не понять ни
  // рода узла, ни того, с чем он связан.
  function nodeAria(n) {
    const inc = edges.filter(([, b]) => b === n.id).map(([a]) => (nodes.find((x) => x.id === a) || {}).label).filter(Boolean);
    const out = edges.filter(([a]) => a === n.id).map(([, b]) => (nodes.find((x) => x.id === b) || {}).label).filter(Boolean);
    const kind = (palette.find((p) => p.kind === n.kind) || {}).label || n.kind;
    // У только что добавленного узла название совпадает с родом — не читаем «входящие: входящие».
    const head = String(kind).toLowerCase() === String(n.label).toLowerCase() ? String(n.label) : `${kind}: ${n.label}`;
    const st = nodeStatus[n.id];
    const tail = (n.kind !== "agent" ? ". разметка: не исполняется" : "")
      + (st ? `. статус: ${st.статус}${st.причина ? `, причина: ${st.причина}` : ""}` : "");
    return [head,
            inc.length ? `вход от: ${inc.join(", ")}` : "входящих связей нет",
            out.length ? `выход в: ${out.join(", ")}` : "исходящих связей нет",
            linkFrom === n.id ? "выбран как источник связи" : ""].filter(Boolean).join(". ") + tail;
  }
  function nodeEl(n) {
    const acc = n.kind === "agent" ? "var(--node-line-agent)" : "var(--line)";
    const st = nodeStatus[n.id];
    const decor = n.kind !== "agent";
    // Статус шага — уголковой меткой: ✓/⏭/✗/▶; декоративные узлы — пунктир и метка «разметка»,
    // чтобы холст не обещал исполнения там, где его не будет.
    const statChip = st ? `<span class="gnstat ${stCls(st.статус)}" aria-hidden="true">${stGlyph(st.статус)}</span>` : "";
    const decorChip = decor ? `<span class="gndecor" aria-hidden="true">разметка</span>` : "";
    return `<div class="gn" data-id="${n.id}" tabindex="0" role="button" aria-label="${esc(nodeAria(n))}" aria-pressed="${sel === n.id}" style="position:absolute;left:${n.x}px;top:${n.y}px;width:${NW}px;height:${NH}px;border:1px ${decor ? "dashed" : "solid"} ${sel === n.id ? "var(--node-sel)" : acc};border-radius:12px;background:var(--panel);backdrop-filter:blur(16px);display:flex;align-items:center;gap:8px;padding:0 12px;cursor:grab;user-select:none;box-shadow:var(--node-shadow)">
      <span class="gport gl" data-id="${n.id}" title="вход ▸" aria-hidden="true" style="position:absolute;left:-7px;top:50%;transform:translateY(-50%);width:14px;height:14px;border-radius:9999px;background:var(--rail);border:1px solid var(--line-2);cursor:crosshair"></span>
      <span aria-hidden="true" style="font-size:15px;color:${edgeColor(n.kind)}">${n.glyph || "▦"}</span>
      <span style="flex:1;min-width:0;font-size:12.5px;font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(n.label)}</span>
      <span class="gport gr" data-id="${n.id}" title="выход → (клик, затем вход другого)" aria-hidden="true" style="position:absolute;right:-7px;top:50%;transform:translateY(-50%);width:14px;height:14px;border-radius:9999px;background:${linkFrom === n.id ? "var(--accent)" : "var(--rail)"};border:1px solid var(--line-2);cursor:crosshair"></span>
      ${statChip}${decorChip}
    </div>`;
  }
  // Семантика рёбер (перенос из webapp): цвет + пунктир-поток по КИНДУ узла-источника —
  // видно, что течёт по графу (триггер→, данные→, навык→, агент→, решение→, выход→).
  const KIND_COL = { trigger: "var(--node-trigger)", source: "var(--node-data)", data: "var(--node-data)",
                   skill: "var(--node-skill)", agent: "var(--node-agent)", decision: "var(--node-decision)",
                   output: "var(--node-output)" };
  function edgeColor(kind) { return KIND_COL[kind] || "var(--accent-2)"; }
  function paintWires() {
    const svg = $("gWires");
    const center = (id, side) => { const n = nodes.find((x) => x.id === id); if (!n) return null; return { x: n.x + (side === "r" ? NW : 0), y: n.y + NH / 2 }; };
    svg.innerHTML = edges.map((e) => {
      const [a, b] = e; const w = edgeWhen(e);
      const p = center(a, "r"), q = center(b, "l"); if (!p || !q) return "";
      const src = nodes.find((n) => n.id === a) || {}; const col = w ? "var(--accent)" : edgeColor(src.kind);
      const mx = (p.x + q.x) / 2;
      const d = `M${p.x} ${p.y} C ${mx} ${p.y} ${mx} ${q.y} ${q.x} ${q.y}`;
      const label = `связь: ${nodeLabel(a)} → ${nodeLabel(b)}${w ? `, условие: ${whenSummary(w)}` : ""}. Enter — открыть условие, Delete — удалить`;
      const badge = w ? `<g class="gbadge"><rect x="${mx - 50}" y="${q.y - 9}" width="100" height="18" rx="9" fill="var(--panel)" stroke="var(--accent)"/><text x="${mx}" y="${q.y + 4}" text-anchor="middle" font-size="10" fill="var(--ink-2)">${esc(("⌥ " + whenSummary(w)).slice(0, 26))}</text></g>` : "";
      return `<path d="${d}" stroke="transparent" stroke-width="14" fill="none" class="gedge" data-a="${a}" data-b="${b}" tabindex="0" role="button" aria-label="${esc(label)}" style="pointer-events:stroke;cursor:pointer"><title>${esc(w ? "Условие: " + whenSummary(w) : "Связь")}</title></path><path d="${d}" stroke="${col}" stroke-width="${w ? 2.5 : 2}" fill="none" opacity=".8" stroke-dasharray="7 6" style="animation:gwire-flow 1.1s linear infinite;pointer-events:none"/>${badge}`;
    }).join("");
    svg.querySelectorAll(".gedge").forEach((e) => {
      e.onclick = (ev) => { ev.stopPropagation(); selectEdge(+e.dataset.a, +e.dataset.b, true); };
      // Tab по связям: фокус выделяет связь без перерисовки — иначе фокус терялся бы сам на себе
      e.onfocus = () => { if (!selEdge || selEdge[0] !== +e.dataset.a || selEdge[1] !== +e.dataset.b) selectEdge(+e.dataset.a, +e.dataset.b, false); };
      e.onkeydown = (ev) => {
        if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); selectEdge(+e.dataset.a, +e.dataset.b, true); }
        else if (ev.key === "Delete" || ev.key === "Backspace") { ev.preventDefault(); deleteEdge(+e.dataset.a, +e.dataset.b); }
        else if (ev.key === "Escape") { ev.preventDefault(); selEdge = null; paintInsp(); }
      };
    });
  }
  function selectEdge(a, b, repaint) {
    sel = null; selEdge = [a, b];
    if (repaint) { paint(); focusEdge(a, b); }
    else { paintInsp(); }
  }
  function focusEdge(a, b) { const el = $("gWires").querySelector(`.gedge[data-a="${a}"][data-b="${b}"]`); if (el) el.focus(); }
  async function deleteEdge(a, b) {
    const e = edges.find((x) => x[0] === a && x[1] === b); const w = e ? edgeWhen(e) : null;
    if (!(await confirmDialog({ title: "Удалить связь?", text: `${esc(nodeLabel(a))} → ${esc(nodeLabel(b))}${w ? ` — условие: ${esc(whenSummary(w))}` : ""}`, okLabel: "Удалить связь" }))) return;
    edges = edges.filter((x) => !(x[0] === a && x[1] === b)); selEdge = null; setDirty(true); paint();
    say(`Связь ${nodeLabel(a)} → ${nodeLabel(b)} удалена`);
  }
  function paint() {
    const cv = $("gCanvas");
    cv.querySelectorAll(".gn").forEach((e) => e.remove());
    if (!nodes.length) {
      if (!cv.querySelector("#gEmpty")) cv.insertAdjacentHTML("beforeend", `<div id="gEmpty" style="position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:8px;text-align:center;color:var(--ink-3);pointer-events:none"><div style="font-size:15px;font-weight:600;color:var(--ink-2)">Холст пуст — три шага до результата</div><div style="font-size:13px;max-width:360px">1. Клик по блоку в палитре · 2. Свяжите порты · 3. «Проверить»</div></div>`);
    } else { const e = cv.querySelector("#gEmpty"); if (e) e.remove(); }
    nodes.forEach((n) => cv.insertAdjacentHTML("beforeend", nodeEl(n)));
    paintWires(); wireNodes(); paintInsp();
  }
  function say(t) { const el = $("gSay"); if (el) el.textContent = t; }
  // Связывание с клавиатуры повторяет мышиный сценарий «источник → приёмник», но одной клавишей:
  // первый Enter помечает источник, второй на другом узле создаёт связь.
  function linkStep(id) {
    if (linkFrom === null) { linkFrom = id; paint(); focusNode(id); say(`Источник связи: ${nodeLabel(id)}. Перейдите к другому узлу и нажмите Enter.`); return; }
    if (linkFrom === id) { linkFrom = null; paint(); focusNode(id); say("Связывание отменено"); return; }
    if (!edges.some(([a, b]) => a === linkFrom && b === id)) { edges.push([linkFrom, id]); setDirty(true); say(`Связь: ${nodeLabel(linkFrom)} → ${nodeLabel(id)}`); }
    else say("Такая связь уже есть");
    linkFrom = null; paint(); focusNode(id);
  }
  function nodeLabel(id) { return ((nodes.find((x) => x.id === id) || {}).label) || String(id); }
  function focusNode(id) { const el = $("gCanvas").querySelector(`.gn[data-id="${id}"]`); if (el) el.focus(); }
  const ARROWS = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] };
  function wireNodes() {
    const cv = $("gCanvas");
    cv.querySelectorAll(".gn").forEach((el) => {
      const id = +el.dataset.id;
      el.onfocus = () => { if (sel !== id) { sel = id; paintInsp(); highlightSel(); } };
      el.onkeydown = async (e) => {
        const n = nodes.find((x) => x.id === id); if (!n) return;
        if (ARROWS[e.key]) {
          e.preventDefault();
          const step = e.shiftKey ? 1 : 10;
          n.x = Math.max(0, n.x + ARROWS[e.key][0] * step); n.y = Math.max(0, n.y + ARROWS[e.key][1] * step);
          el.style.left = n.x + "px"; el.style.top = n.y + "px"; paintWires(); setDirty(true);
          say(`${n.label}: ${n.x} на ${n.y}`);
          return;
        }
        if (e.key === "Enter" || e.key === " ") { e.preventDefault(); linkStep(id); return; }
        if (e.key === "Escape" && linkFrom !== null) { e.preventDefault(); linkFrom = null; paint(); focusNode(id); say("Связывание отменено"); return; }
        if (e.key === "Delete" || e.key === "Backspace") {
          e.preventDefault(); sel = id; paintInsp();
          const btn = $("iDel"); if (btn) btn.click();
        }
      };
      el.onmousedown = (e) => {
        if (e.target.classList.contains("gport")) return;
        sel = id; paintInsp(); highlightSel();
        const n = nodes.find((x) => x.id === id); const sx = e.clientX, sy = e.clientY, ox = n.x, oy = n.y;
        const mv = (ev) => { n.x = Math.max(0, ox + ev.clientX - sx); n.y = Math.max(0, oy + ev.clientY - sy); el.style.left = n.x + "px"; el.style.top = n.y + "px"; paintWires(); };
        const up = () => { document.removeEventListener("mousemove", mv); document.removeEventListener("mouseup", up); setDirty(true); };
        document.addEventListener("mousemove", mv); document.addEventListener("mouseup", up);
      };
    });
    cv.querySelectorAll(".gr").forEach((p) => p.onclick = (e) => { e.stopPropagation(); linkFrom = +p.dataset.id; paint(); });
    cv.querySelectorAll(".gl").forEach((p) => p.onclick = (e) => {
      e.stopPropagation(); const to = +p.dataset.id;
      if (linkFrom && linkFrom !== to && !edges.some(([a, b]) => a === linkFrom && b === to)) { edges.push([linkFrom, to]); setDirty(true); }
      linkFrom = null; paint();
    });
  }
  function highlightSel() {
    $("gCanvas").querySelectorAll(".gn").forEach((el) => {
      const on = +el.dataset.id === sel;
      el.style.borderColor = on ? "var(--node-sel)" : (nodes.find((x) => x.id == el.dataset.id).kind === "agent" ? "var(--node-line-agent)" : "var(--line)");
      el.setAttribute("aria-pressed", String(on));
    });
  }
  $("gCanvas").onclick = (e) => { if (e.target.id === "gCanvas" || e.target.id === "gWires") { sel = null; selEdge = null; linkFrom = null; paint(); } };

  // ── Инспектор связи: условие запуска редактируется здесь (Д2, «поля на рёбрах») ──
  function paintEdgeInsp() {
    const e = edges.find((x) => x[0] === selEdge[0] && x[1] === selEdge[1]);
    if (!e) { selEdge = null; return paintInsp(); }
    const w = edgeWhen(e) || {};
    const вид = w.has ? "has" : w.empty ? "empty" : w.min_count ? "min_count" : w.eq ? "eq" : "";
    const path = String(w.has || w.empty || (w.min_count || {}).path || (w.eq || {}).path || "");
    const n = (w.min_count || {}).n ?? 3;
    const val = String((w.eq || {}).value ?? "");
    const target = nodeLabel(e[1]), from = nodeLabel(e[0]);
    const поле = (id, label, value, ph, type) => `<label class="fld"><span style="${LBL}">${label}</span>
      <input id="${id}" ${type ? `type="${type}"` : ""} placeholder="${ph}" value="${esc(value)}"/></label>`;
    $("gInsp").innerHTML = `<span style="${LBL}">связь</span>
      <div class="insp-line">${esc(from)} → ${esc(target)}</div>
      <label class="fld"><span style="${LBL}">условие запуска «${esc(target)}»</span>
        <select id="wKind">
          <option value="">— запускать всегда —</option>
          <option value="has" ${вид === "has" ? "selected" : ""}>непусто: поле есть и не пустое</option>
          <option value="empty" ${вид === "empty" ? "selected" : ""}>пусто: поля нет или пусто</option>
          <option value="min_count" ${вид === "min_count" ? "selected" : ""}>записей не меньше N</option>
          <option value="eq" ${вид === "eq" ? "selected" : ""}>поле равно значению</option>
        </select></label>
      ${вид ? поле("wPath", `поле в результате «${esc(from)}»`, path, "например: находки") : ""}
      ${вид === "min_count" ? поле("wN", "записей, не меньше", n, "3", "number") : ""}
      ${вид === "eq" ? поле("wVal", "значение", val, "") : ""}
      <div id="wHuman" class="st-note mt10">${esc(whenHuman(вид, path, n, val, from, target))}</div>
      <button id="wDel" class="btn-del">Удалить связь</button>`;
    const field = (id) => { const el = $(id); return el ? el.value : ""; };
    const applyFields = (rebuild) => {
      const k = field("wKind");
      if (!k) return;
      setWhen(e, buildWhen(k, field("wPath").trim(), field("wN"), field("wVal")), rebuild);
    };
    $("wKind").onchange = () => {
      const k = field("wKind");
      if (!k) { setWhen(e, null, true); say(`Связь ${from} → ${target}: условие снято, шаг запускается всегда`); return; }
      setWhen(e, buildWhen(k, field("wPath").trim(), field("wN"), field("wVal")), true);
      say(`Условие: ${whenSummary(edgeWhen(e))}`);
      const p = $("wPath"); if (p) p.focus();
    };
    if ($("wPath")) $("wPath").oninput = () => applyFields(false);
    if ($("wN")) $("wN").oninput = () => applyFields(false);
    if ($("wVal")) $("wVal").oninput = () => applyFields(false);
    $("wDel").onclick = () => deleteEdge(e[0], e[1]);
  }
  function whenHuman(вид, path, n, val, from, target) {
    if (!вид) return `«${target}» запустится всегда. Поставьте условие — и ветвь станет исполняемой развилкой: при невыполнении шаг будет пропущен с причиной.`;
    if (вид === "has") return `«${target}» запустится, только если у «${from}» поле «${path}» непустое. Иначе — пропуск, причина вернётся на холст.`;
    if (вид === "empty") return `«${target}» запустится, только если поля «${path}» у «${from}» нет или оно пустое.`;
    if (вид === "min_count") return `«${target}» запустится, только если в «${path}» у «${from}» не меньше ${n} записей.`;
    if (вид === "eq") return `«${target}» запустится, только если «${path}» у «${from}» равно «${val}».`;
    return "";
  }
  function setWhen(e, w, rebuild) {
    if (w) { if (e.length < 3) e.push(w); else e[2] = w; }
    else if (e.length > 2) e.splice(2, 1);
    setDirty(true);
    paintWires();     // бейдж условия на ребре — сразу, инспектор не трогаем: фокус в поле
    if (rebuild) paintInsp();
  }

  function paintInsp() {
    if (selEdge) return paintEdgeInsp();
    if (!sel) { $("gInsp").innerHTML = `<div style="padding:20px 4px;text-align:center;font-size:12.5px;color:var(--ink-3)">Выберите узел или связь на холсте.</div>`; return; }
    const n = nodes.find((x) => x.id === sel); if (!n) { sel = null; return paintInsp(); }
    const agOpts = n.kind === "agent" ? `<label style="display:flex;flex-direction:column;gap:6px;margin-top:10px"><span style="${LBL}">агент из каталога</span>
      <select id="iAgent" style="padding:8px 10px;border-radius:9px;border:1px solid var(--line-field);background:var(--field);color:var(--ink);font-size:12px"><option value="">— выбрать —</option>${agentsCat.map((a) => `<option value="${esc(a.id)}" ${String(n.agent_id) === String(a.id) ? "selected" : ""}>${esc(a.name)}</option>`).join("")}</select></label>` : "";
    const st = nodeStatus[n.id];
    const statusBlk = st ? `<div class="insp-box">
      <span style="${LBL}">последний запуск</span>
      <div class="st-row ${stCls(st.статус)}">${stGlyph(st.статус)} ${esc(st.статус)}</div>
      ${st.причина ? `<div class="st-note">причина: ${esc(st.причина)}</div>` : ""}
      ${st.слияние ? `<div class="st-note">${esc(st.слияние)}</div>` : ""}
      ${st.значения ? `<div class="st-vals">${Object.entries(st.значения).map(([k, v]) => `${esc(k)}: ${esc(v)}`).join("<br/>")}</div>` : ""}
      ${st.прогон ? `<button type="button" id="iRun" class="btn st-btn">Открыть прогон</button>` : ""}
    </div>` : "";
    const decorNote = n.kind !== "agent" ? `<div class="st-note mt8">разметка: узел не исполняется — запуск проходит только по узлам «агент»</div>` : "";
    $("gInsp").innerHTML = `<label class="fld first"><span style="${LBL}">название</span>
      <input id="iLabel" value="${esc(n.label)}"/></label>
      <div class="st-note mt8">тип: ${esc(n.kind)}</div>${decorNote}${agOpts}${statusBlk}
      <button id="iDel" class="btn-del">Удалить узел</button>`;
    $("iLabel").oninput = (e) => { n.label = e.target.value; setDirty(true); const el = $("gCanvas").querySelector(`.gn[data-id="${n.id}"] span:nth-child(3)`); if (el) el.textContent = n.label; };
    if ($("iAgent")) $("iAgent").onchange = (e) => { n.agent_id = e.target.value ? String(e.target.value) : null; const a = agentsCat.find((x) => String(x.id) === String(e.target.value)); if (a) n.label = a.name; setDirty(true); paint(); };
    if ($("iRun")) $("iRun").onclick = () => ctx.open && ctx.open("runs");
    // Удаление узла уносит и все его связи - спрашиваем, как и при удалении одной связи
    $("iDel").onclick = async () => {
      const bound = edges.filter(([a, b]) => a === sel || b === sel).length;
      const ok = await confirmDialog({ title: "Удалить узел?",
        text: `«${esc(n.label)}»${bound ? ` и ${bound} связ${bound === 1 ? "ь" : "и"} с ним` : ""} будут удалены из графа.`,
        okLabel: "Удалить узел" });
      if (!ok) return;
      const gone = n.label;
      nodes = nodes.filter((x) => x.id !== sel); edges = edges.filter(([a, b]) => a !== sel && b !== sel);
      sel = null; setDirty(true); paint();
      say(`Узел «${gone}» удалён`);
      const first = $("gCanvas").querySelector(".gn"); if (first) first.focus();
    };
  }
  function syncDel() { $("gDel").style.display = graphId ? "" : "none"; }
  async function askDiscard(what) {
    // Несохранённый граф пропадал молча, хотя чип «не сохранено» о нём честно сообщал
    if (!dirty) return true;
    return await confirmDialog({ title: "Работа не сохранена",
      text: `Изменения в графе «${esc(name)}» будут потеряны, если ${what}.`,
      okLabel: "Продолжить без сохранения", danger: false });
  }
  function loadGraph(g) { graphId = g.id; name = g.name; nodes = (g.nodes || []).map((n) => ({ ...n })); edges = (g.edges || []).map((e) => [...e]); nextId = Math.max(0, ...nodes.map((n) => n.id)) + 1; sel = null; selEdge = null; linkFrom = null; resetRun(); $("gName").value = name; setDirty(false); paint(); paintPick(); syncDel(); }

  $("gName").value = name;
  $("gName").oninput = (e) => { name = e.target.value; setDirty(true); };
  $("gNew").onclick = async () => { if (!(await askDiscard("начать новый граф"))) return; graphId = null; name = "Новый граф"; nodes = []; edges = []; nextId = 1; sel = null; selEdge = null; resetRun(); $("gName").value = name; setDirty(false); paint(); paintPick(); syncDel(); };
  $("gDel").onclick = async () => {
    if (!graphId) return;
    if (!(await confirmDialog({ title: "Удалить граф?", text: `«${esc(name)}» будет удалён без возможности восстановления.`, okLabel: "Удалить граф" }))) return;
    try { await api(G + "/graphs/" + graphId, { method: "DELETE" }); toast("Граф удалён", "ok"); } catch (e) { toast(humanError(e), "danger"); return; }
    try { saved = await api(G + "/graphs"); } catch { saved = []; }
    $("gNew").onclick();
  };
  $("gSave").onclick = async () => {
    const payload = { name, nodes, edges };
    try {
      if (graphId) await api(G + "/graphs/" + graphId, { method: "PATCH", body: JSON.stringify(payload) });
      else { const r = await api(G + "/graphs", { method: "POST", body: JSON.stringify(payload) }); graphId = r.id; }
      saved = await api(G + "/graphs"); setDirty(false); paintPick(); syncDel(); toast("Граф сохранён", "ok");
    } catch (e) { toast("Не удалось сохранить: " + humanError(e), "danger"); throw e; }
  };
  // Условия на рёбрах понимает только новая оболочка (Python-сайдкар .exe); UI приезжает с
  // сервера раньше. Пока оболочка не обновлена, старый /check и /run падают на тройке [a,b,условие] —
  // говорим словами, что делать, а не сыпем 500-й.
  const seamHint = () => edges.some((e) => edgeWhen(e))
    ? `<div class="st-note" style="margin-top:6px">Условия на рёбрах требует новой версии приложения — обновите десктоп (оболочка отстала от холста: UI приезжает с сервера, Python — только релизом).</div>` : "";
  $("gCheck").onclick = async () => {
    let r; try { r = await api(G + "/check", { method: "POST", body: JSON.stringify({ name, nodes, edges }) }); } catch (e) { $("gChk").innerHTML = `<span class="danger-ink">${esc(humanError(e))}</span>${seamHint()}`; return; }
    const warns = (r.warnings || []).map((w) => `<div style="color:var(--ink-3);margin-top:4px;font-size:11.5px">ⓘ ${esc(w)}</div>`).join("");
    $("gChk").innerHTML = (r.ok
      ? `<span class="ok-ink">✓ Исполнимо · агентов к запуску: ${r.runnable ?? "—"} · связей: ${r.edges}</span>`
      : (r.issues || []).map((i) => `<div class="warn-ink" style="margin-bottom:4px">• ${esc(i)}</div>`).join("")) + warns;
  };
  $("gTask").onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); $("gRun").onclick(); } };
  let running = false;
  $("gRun").onclick = async () => {
    if (running) return;
    const task = ($("gTask").value || "").trim();
    if (!task) { const t = $("gTask"); t.focus(); t.style.borderColor = "var(--warn-ink)"; setTimeout(() => (t.style.borderColor = "var(--line)"), 1400); toast("Опишите задачу для графа", "warn"); return; }
    try { if (dirty || !graphId) await $("gSave").onclick(); } catch { return; }
    running = true; $("gRun").disabled = true; $("gRun").textContent = "⏳"; $("gRun").title = "Граф выполняется…";
    $("gChk").innerHTML = `<span class="faint">▍ граф выполняется…</span>`;
    try {
      const r = await api(G + "/run", { method: "POST", body: JSON.stringify({ id: graphId, task, name }) });
      if (!r.ok) { $("gChk").innerHTML = `<span class="danger-ink">${esc(humanError(r.message || r.error))}</span>${seamHint()}`; }
      else {
        // Граф исполняется настоящим движком ABOP: полный результат — в прогонах, а сюда
        // возвращаются статусы/причины/значения по шагам (карта узел→шаг — из ответа запуска).
        resetRun();
        runMap = {}; for (const [k, v] of Object.entries(r.map || {})) runMap[+k] = v;
        paint();
        const skipped = (r.skipped || []).length
          ? `<div class="st-note w2">Пропущены узлы без агента: ${esc((r.skipped || []).join(", "))}</div>` : "";
        $("gChk").innerHTML = `<div class="insp-box flat">
          <b class="st-row ok">${icon("check")} ${esc(r.message || "Запущено")}</b>
          <div class="st-note i2 mono">${esc(r.kind === "pipeline" ? ("цепочка " + (r.pipeline_id || "") + " · шагов " + (r.steps_total || 0)) : ("задание " + (r.job_id || "")))}</div>
          ${skipped}
          <button type="button" id="gGoRuns" class="btn st-btn">Открыть «Прогоны»</button>
        </div>`;
        const gb = $("gGoRuns"); if (gb) gb.onclick = () => ctx.open && ctx.open("runs");
        if (r.job_id) startPoll(r.job_id, r.kind);
      }
    } catch (e) { $("gChk").innerHTML = `<span class="danger-ink">${esc(humanError(e))}</span>${seamHint()}`; }
    running = false; $("gRun").disabled = false; $("gRun").innerHTML = icon("play"); $("gRun").title = "Запустить граф движком ABOP";
  };

  // ── Обратная связь с движком: опрос задания, статусы шагов — на узлы холста ──
  function startPoll(jobId, kind) {
    clearTimeout(pollTimer);
    const tick = async () => {
      if (!root.isConnected) return;   // модуль закрыли — опрос умирает вместе с холстом
      let j;
      try { j = await api(G + "/job/" + encodeURIComponent(jobId)); }
      catch (e) { pollTimer = setTimeout(tick, 6000); return; }
      if (!j || !j.ok) { $("gChk").innerHTML = `<span class="danger-ink">${esc(humanError((j || {}).error || "задание недоступно"))}</span>`; return; }
      nodeStatus = {};
      if (runMap) {
        for (const nd of Object.keys(runMap)) {
          const id = +nd;
          if (kind === "run") {
            nodeStatus[id] = j.status === "done" ? { "статус": "готово", "прогон": j.run_id }
                          : (j.status === "failed" ? { "статус": "ошибка", "причина": j.error } : { "статус": "идёт" });
          } else {
            const st = (j.steps || []).find((s) => s.step === runMap[nd]);
            nodeStatus[id] = st ? { "статус": st.статус, "причина": st.причина, "прогон": st.прогон,
                                    "значения": st.значения, "слияние": st.слияние }
                              : { "статус": "ждёт" };
          }
        }
      }
      paint();
      const fin = ["done", "failed", "cancelled"].includes(j.status);
      if (!fin) {
        const pr = j.progress || {};
        const doneN = pr.steps_done ?? (j.steps || []).length;
        $("gChk").innerHTML = `<span class="faint">▍ граф выполняется… шагов решено: ${doneN}${pr.steps_total ? " из " + pr.steps_total : ""}</span>`;
        pollTimer = setTimeout(tick, 2500);
      } else {
        const rows = Object.values(nodeStatus);
        const пропущено = rows.filter((s) => s && s["статус"] === "пропущен").length;
        const ошибки = rows.filter((s) => s && s["статус"] === "ошибка").length;
        $("gChk").innerHTML = `<div class="insp-box flat">
          <b class="st-row ${j.status === "done" ? "ok" : "danger"}">${icon("check")} ${j.status === "done" ? "Граф выполнен" : "Задание: " + esc(j.status)}</b>
          <div class="st-note i2">Статусы и причины — на узлах холста${пропущено ? `, пропущено шагов: ${пропущено}` : ""}${ошибки ? `, ошибок: ${ошибки}` : ""}.</div>
          <button type="button" id="gGoRuns" class="btn st-btn">Открыть «Прогоны»</button>
        </div>`;
        const gb = $("gGoRuns"); if (gb) gb.onclick = () => ctx.open && ctx.open("runs");
        say(`Граф ${j.status === "done" ? "выполнен" : "остановлен: " + j.status}${пропущено ? `, пропущено шагов: ${пропущено}` : ""}`);
      }
    };
    tick();
  }

  paintPalette(); paintPick(); setDirty(false); paint(); syncDel();
}
