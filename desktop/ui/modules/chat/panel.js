// Модуль «Чат» — вёрстка по ДС APE Desktop, логика привязана к сайдкару: чаты, стриминг,
// вложения → контекст, агенты ABOP (карточки прогонов, HITL), цепочки, расписания, экспорт, навыки.
//
// UX-аудит 25.09 (docs/UX_AUDIT_2026-09-25.md, Desktop). Закрыто здесь:
//  D-H1  первый экран: чат создаётся лениво по первому Enter/шаблону, композер живой сразу; «тред» → «чат»
//  D-C3  HITL: превью содержимого перед подтверждением, approve строго по hitl_id, «все» — за подтверждением
//  D-H3  карточки цепочек/решений/уведомлений сохраняются в историю (note) и рендерятся из данных
//  D-H4  busy-стейт: Enter во время ответа не запускает второй стрим; агент/цепочка — без дублей
//  D-H5  BookStack в доставке цепочек и в дереве решений
//  D-H6  «Мои агенты → Запустить» и «Источники/OCR → В чат» приходят сюда намерениями (ctx.open)
//  D-H9  удаление чатов/цепочек/расписаний/файлов — через подтверждение; цели ≥ 28px
//  D-H14 цвета статусов — только токены темы
//  D-H16 один док-ряд чипов над композером вместо пяти баров; профили ответа по-русски
//  средние: esc() с кавычками, md() с таблицами/списками, автоскролл не мешает читать, alert() → тосты
const M = "/api/modules/chat";
const A_AG = "/api/modules/agents";
const A_CAB = "/api/modules/cabinet";

// ── markdown → HTML (заголовки, жирный/курсив, код, ссылки, списки, таблицы) ──
function mdInline(t) {
  let h = t;
  h = h.replace(/`([^`\n]+)`/g, '<code style="background:var(--hover);padding:1px 5px;border-radius:5px;font-family:var(--mono);font-size:.92em">$1</code>');
  h = h.replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>");
  h = h.replace(/(^|[^*\w])\*([^*\n]+)\*(?!\w)/g, "$1<i>$2</i>");
  h = h.replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>');
  return h;
}
function md(t) {
  const src = esc(t || "");
  const blocks = [];
  let h = src.replace(/```(\w+)?\n?([\s\S]*?)```/g, (_m, lang, c) => {
    blocks.push(`<span style="display:flex;flex-direction:column;border-radius:10px;overflow:hidden;border:1px solid var(--line-2);margin:6px 0"><span style="display:flex;align-items:center;gap:8px;padding:7px 11px;background:var(--code)"><span style="flex:1;font-family:var(--mono);font-size:11px;color:rgba(255,255,255,.55)">${esc(lang || "code")}</span><button type="button" class="codecopy" style="padding:3px 9px;border:1px solid rgba(255,255,255,.16);border-radius:7px;background:rgba(255,255,255,.06);color:rgba(255,255,255,.8);font-size:11px;cursor:pointer">${icon("copy")} копировать</button></span><span class="codebody" style="padding:12px;background:var(--code);font-family:var(--mono);font-size:11.5px;line-height:1.65;color:#c7d2fe;white-space:pre-wrap">${c.replace(/^\n/, "")}</span></span>`);
    return `\u0000${blocks.length - 1}\u0000`;
  });
  const lines = h.split("\n"); const out = []; let i = 0;
  const isTableRow = (l) => /^\s*\|.*\|\s*$/.test(l);
  const isSep = (l) => /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/.test(l);
  while (i < lines.length) {
    const l = lines[i];
    if (isTableRow(l) && i + 1 < lines.length && isSep(lines[i + 1])) {
      const cells = (r) => r.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => mdInline(c.trim()));
      const head = cells(l); i += 2; const rows = [];
      while (i < lines.length && isTableRow(lines[i])) { rows.push(cells(lines[i])); i++; }
      out.push(`<table class="md-table"><thead><tr>${head.map((c) => `<th>${c}</th>`).join("")}</tr></thead><tbody>${rows.map((r) => `<tr>${r.map((c) => `<td>${c}</td>`).join("")}</tr>`).join("")}</tbody></table>`);
      continue;
    }
    if (/^\s*[-*•]\s+/.test(l)) { const items = []; while (i < lines.length && /^\s*[-*•]\s+/.test(lines[i])) { items.push(mdInline(lines[i].replace(/^\s*[-*•]\s+/, ""))); i++; } out.push(`<ul class="md-list">${items.map((x) => `<li>${x}</li>`).join("")}</ul>`); continue; }
    if (/^\s*\d+[.)]\s+/.test(l)) { const items = []; while (i < lines.length && /^\s*\d+[.)]\s+/.test(lines[i])) { items.push(mdInline(lines[i].replace(/^\s*\d+[.)]\s+/, ""))); i++; } out.push(`<ol class="md-list">${items.map((x) => `<li>${x}</li>`).join("")}</ol>`); continue; }
    const hm = /^\s*(#{1,4})\s+(.*)$/.exec(l);
    if (hm) { out.push(`<b style="display:block;margin:${out.length ? "8px" : "0"} 0 2px">${mdInline(hm[2])}</b>`); i++; continue; }
    out.push(mdInline(l)); i++;
  }
  // список/таблица уже блочные — не добавляем к ним переносы; текстовые строки соединяем \n (white-space:pre-wrap)
  let res = ""; for (let k = 0; k < out.length; k++) { const b = out[k]; const block = /^<(ul|ol|table|b style)/.test(b); res += b; if (k < out.length - 1 && !block && !/^<(ul|ol|table)/.test(out[k + 1])) res += "\n"; }
  return res.replace(/\u0000(\d+)\u0000/g, (_m, n) => blocks[+n]);
}

// 1:1 из эталона APE Desktop: глифы/заголовки/подписи/промпты дословно.
const TEMPLATES = [
  ["mail", "Письмо клиенту", "Черновик по короткой вводной, тон на выбор", "Напиши письмо клиенту: переносим срок поставки на две недели, нужно сохранить отношения.", "email-draft"],
  ["doc", "Саммари встречи", "Из расшифровки — решения и задачи", "Сделай саммари встречи: решения, ответственные, сроки.", ""],
  ["star", "Разбор отзывов", "Кластеры боли и частота", "Разбери отзывы клиентов за квартал: кластеры проблем и частота.", ""],
  ["alert", "Проверка идеи", "Экономика, риски, что проверить первым", "Оцени идею внутреннего маркетплейса подрядчиков: экономика и риски.", "devils-advocate"],
  ["repeat", "Сравнение вариантов", "Таблица критериев и вывод", "Сравни два варианта подрядчика по стоимости, срокам и рискам.", ""],
  ["clock", "План на неделю", "Приоритеты из списка задач", "Собери план на неделю из списка задач с приоритетами.", ""],
];
const PROFILES = [["standard", "Обычный ответ"], ["code", "Код и таблицы"], ["research", "Исследование"]];
const DELIVER_LABEL = { chat: "в чат", email: "на почту", redmine: "в Redmine", bookstack: "в BookStack", system: "в систему" };
const FIRE_STATUS = { fired: "запущен", pending_hitl: "ждёт подтверждения", skipped: "пропущен", error: "ошибка" };
// Значки — из общего набора ядра (`core/icons.js`): одна линия на всё приложение.
import { esc } from "../../core/cards.js";
import { icon } from "../../core/icons.js";
import { apeHero } from "../../core/ape.js";
import { шаблоны } from "../../core/store.js";

// Канал доставки значком из общего набора. Таблица эмодзи («🎫», «📚», «✉») жила здесь
// с первых дней: в светлой теме они оставались цветными, а рядом с текстом строки
// выглядели крупнее подписи и ломали её базовую линию.
// Имя значка канала отдельно от его разметки: в окно подтверждения уходит ИМЯ (окно рисует
// значок само), в строку чата — готовая разметка.
const CH_NAME = (ch) => {
  const c = (ch || "").toLowerCase();
  const имя = c.includes("redmine") ? "ticket"
    : (c.includes("book") || c.includes("вики")) ? "doc"
      : (c.includes("почт") || c.includes("mail") || c.includes("email")) ? "mail"
        : c.includes("pdf") ? "doc"
          : c.includes("yougile") ? "board"
            : c === "chat" ? "chat" : "ext";
  return имя;
};
const CH_ICON = (ch) => icon(CH_NAME(ch));
const NEW_TITLE = "Новый чат";

export async function mount(root, ctx) {
  const { api, mascot, modal, confirm: confirmDialog, toast, humanError } = ctx;
  let threads = [], cur = null, messages = [], skills = [], roles = [], search = "", curAbort = null, abopAgents = [];
  let schedules = [], _schedSeen = {}, pipelines = [], hitlQueue = [], quota = null, kbFiles = [], _tlCache = null;
  // Черновик вложений (репорт 02.12): файлы, приложенные К СООБЩЕНИЮ — как в обычных чатах.
  // Лежат чипами у строки ввода и уходят в контекст только при отправке; kbFiles — уже
  // отправленные (они и только они видны подборе и конвейеру первички).
  let staged = [];
  // Общая доска — не чат: это долгая память человека и его отдела. Держим её состояние отдельно от
  // переписки, чтобы открытие доски не трогало открытый разговор и набранный текст.
  let boardMode = false, boardKind = "user", boardRows = [], boardErr = "", boardAt = "";
  let busy = false;          // идёт стрим/прогон — композер и запуски блокируются (D-H4)
  let curJob = null;         // задание очереди ABOP (async-прогон): можно отменить
  const persona = () => { try { return localStorage.getItem("ape_persona") || ""; } catch { return ""; } };

  // Каталоги грузим ПАРАЛЛЕЛЬНО и не блокируем ими первый экран (D-H11: раньше чат ждал 3 запроса подряд).
  const catalogs = Promise.all([
    api(M + "/skills").then((r) => { skills = Array.isArray(r) ? r : []; }).catch(() => { skills = []; }),
    api(M + "/agent-roles").then((r) => { roles = Array.isArray(r) ? r : []; }).catch(() => { roles = []; }),
    api(M + "/abop-agents").then((r) => { abopAgents = Array.isArray(r) ? r : []; }).catch(() => { abopAgents = []; }),
  ]);

  root.innerHTML = `
    <!-- v11.3 (мокап conversation/home111): сайдбар нитей снесён — «Недавние чаты» живут в рейле
         (#chBlockSlot, chBlock13), полный список — в панели «Все чаты» (#chats13). Экран = поток
         .thread + .dock9 (липкий низ прокрутки); в пустом разговоре .dock9 переезжает в лендинг. -->
    <section id="chatSec" style="flex:1;display:flex;flex-direction:column;min-width:0;min-height:0;position:relative">
      <div id="dropHint" style="display:none;position:absolute;inset:14px;z-index:8;flex-direction:column;align-items:center;justify-content:center;gap:12px;border:2px dashed var(--accent-2);border-radius:18px;background:var(--accent-bg);backdrop-filter:blur(6px);pointer-events:none">
        ${mascot("scan", 52)}<span style="font-size:15px;font-weight:600;color:var(--accent-ink)">Отпустите файлы — приложу их к сообщению</span>
      </div>
      <div id="scroll" style="flex:1;overflow-y:auto;min-height:0;display:flex;flex-direction:column">
        <div id="col" role="log" aria-live="polite" style="flex:1;display:flex;flex-direction:column;min-height:0"></div>
        <div id="dock9" class="dock9" style="flex:none">
          <div id="hitlBar"></div>
          <div id="dock" style="display:flex;flex-wrap:wrap;gap:6px"></div>
          <div class="compose">
            <div class="row wrap" style="gap:6px"><div id="staged" class="staged-row" style="display:flex;flex-wrap:wrap;gap:6px"></div></div>
            <textarea id="inp" rows="2" aria-label="Сообщение" placeholder="Опишите задачу…  (Enter — отправить, Shift+Enter — перенос)" style="width:100%;min-width:0"></textarea>
            <div class="row wrap">
              <button id="attBtn" class="outline" title="Прикрепить файлы — уйдут в контекст вместе с сообщением" aria-label="Прикрепить файлы">${icon("clip")}</button>
              <div id="tools" style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;min-width:0"></div>
              <span id="modePair" class="modePair" role="group" aria-label="Режим ответа: обычный или усиленный">
                <button type="button" id="mode13flash" class="modeBtn13" title="Обычный ответ · встроенный лимит ответа и рассуждения">${icon("flash")}Обычный</button>
                <button type="button" id="mode13deep" class="modeBtn13" title="Усиленный ответ · лимит ответа и рассуждения втрое больше">${icon("deep")}Усиленный</button>
              </span>
              <span class="space"></span>
              <button id="sendBtn" class="primary" title="Отправить · Enter" aria-label="Отправить">${icon("send")}</button>
            </div>
          </div>
        </div>
      </div>
    </section>
    <!-- Ящик инструментов и агентов. На широком окне — колонка рядом с разговором, на узком
         шторка поверх него: три колонки на 1280 превращают чат в колодец. -->
    <div id="drawer" role="complementary" aria-label="Инструменты и агенты" inert aria-hidden="true" style="position:absolute;top:0;right:0;bottom:0;width:386px;max-width:88%;transform:translateX(100%);transition:transform .28s cubic-bezier(.4,0,.2,1);background:var(--rail);backdrop-filter:blur(20px);border-left:1px solid var(--line-2);z-index:41;display:flex;flex-direction:column;box-shadow:-20px 0 50px rgba(0,0,0,.32)">
      <div style="flex:none;display:flex;align-items:center;gap:8px;padding:14px 16px;border-bottom:1px solid var(--line)">
        <div style="flex:1;display:flex;gap:4px;padding:4px;border-radius:11px;background:var(--hover);border:1px solid var(--line)">
          <button id="drTabTools" style="flex:1;padding:8px 10px;border:none;border-radius:8px;font-size:12.5px;font-weight:600">Инструменты</button>
          <button id="drTabAgents" style="flex:1;padding:8px 10px;border:none;border-radius:8px;font-size:12.5px;font-weight:600">Агенты</button>
        </div>
        <button id="drClose" class="ico" title="Убрать панель · Esc" aria-label="Убрать панель инструментов">${icon("right", "lg")}</button>
      </div>
      <div id="drBody" style="flex:1;overflow-y:auto;padding:14px 16px;display:flex;flex-direction:column;gap:11px"></div>
    </div>`;
  // Шторка позиционируется от корня раздела, а не от секции разговора: в прикреплённом виде она
  // стоит рядом с ним, а не поверх.
  root.style.position = "relative";
  const $ = (id) => root.querySelector("#" + id);
  // ── ящик инструментов: колонка или шторка ──────────────────────────────────────────────────
  //
  // Ширину окна решает ОДНО число, и оно здесь: ниже 1180 px разговор становится у́же 640 и
  // читается как колонка новостей. Выбор человека («убрал панель») переживает перезапуск —
  // иначе каждое открытие чата возвращало бы ящик, который он закрыл.
  const ЯЩИК_ШИРИНА = 1180;
  const ЯЩИК_LS = "ape_chat_drawer";
  const широкоеОкно = () => window.innerWidth >= ЯЩИК_ШИРИНА;
  const ящикНужен = () => { try { return localStorage.getItem(ЯЩИК_LS) !== "0"; } catch { return true; } };
  const запомнитьЯщик = (нужен) => { try { localStorage.setItem(ЯЩИК_LS, нужен ? "1" : "0"); } catch { /* приватный режим */ } };
  let прикреплён = false;

  function применитьЯщик() {
    const d = $("drawer"); if (!d) return;
    const надо = широкоеОкно() && ящикНужен();
    прикреплён = надо;
    if (надо) {
      // Колонка: место своё, тень и перекрытие не нужны — она ничего не закрывает.
      d.style.cssText = "position:static;width:320px;flex:none;transform:none;background:var(--rail);"
        + "border-left:1px solid var(--line);display:flex;flex-direction:column;min-height:0";
      d.inert = false; d.removeAttribute("aria-hidden");
      const t = $("tAgents"); if (t) t.classList.add("on");
    } else {
      d.style.cssText = "position:absolute;top:0;right:0;bottom:0;width:386px;max-width:88%;"
        + "transform:translateX(100%);transition:transform .28s cubic-bezier(.4,0,.2,1);background:var(--rail);"
        + "backdrop-filter:blur(20px);border-left:1px solid var(--line-2);z-index:41;display:flex;"
        + "flex-direction:column;box-shadow:-20px 0 50px rgba(0,0,0,.32)";
      d.inert = true; d.setAttribute("aria-hidden", "true");
      const t = $("tAgents"); if (t) t.classList.remove("on");
    }
    renderDrawer();
  }
  // Окно меняют редко, но когда меняют — вид обязан догнать: иначе на развёрнутом окне ящик
  // остаётся шторкой, а на суженном закрывает разговор.
  if (window.__apeChatResize) window.removeEventListener("resize", window.__apeChatResize);
  window.__apeChatResize = () => { if (root.isConnected) применитьЯщик(); };
  window.addEventListener("resize", window.__apeChatResize);

  const drawerOpen = () => прикреплён || $("drawer").style.transform === "translateX(0px)";
  // inert снимает закрытую шторку с обхода Tab и прячет её от диктора; фокус возвращается тому
  // элементу, который шторку открыл, — иначе после закрытия он улетал в начало страницы.
  let drawerOpener = null;
  const closeDrawer = () => {
    const d = $("drawer");
    // Прикреплённую колонку «закрыть» — значит убрать её совсем, и это запоминается.
    if (прикреплён) { запомнитьЯщик(false); применитьЯщик(); return; }
    d.style.transform = "translateX(100%)";
    d.inert = true; d.setAttribute("aria-hidden", "true");
    if (drawerOpener && drawerOpener.isConnected) drawerOpener.focus();
    drawerOpener = null;
  };
  const showDrawer = () => {
    const d = $("drawer");
    // На широком окне кнопка «Агенты» не выдвигает шторку, а возвращает колонку на место.
    if (широкоеОкно()) { запомнитьЯщик(true); применитьЯщик(); return; }
    drawerOpener = document.activeElement;
    d.style.transform = "translateX(0)";
    d.inert = false; d.removeAttribute("aria-hidden");
  };

  $("drClose").onclick = closeDrawer;

  const sec = $("chatSec");
  sec.addEventListener("dragover", (e) => { e.preventDefault(); $("dropHint").style.display = "flex"; });
  sec.addEventListener("dragleave", (e) => { if (!sec.contains(e.relatedTarget)) $("dropHint").style.display = "none"; });
  sec.addEventListener("drop", (e) => {
    e.preventDefault(); $("dropHint").style.display = "none";
    // Брошенное — в ЧЕРНОВИК сообщения, как в обычных чатах (репорт 02.12): файл уходит
    // в контекст только вместе с отправкой, а не в момент броска. Лимита на число файлов нет.
    const fs = [...(e.dataTransfer.files || [])].filter((f) => /\.(txt|md|csv|json|pdf|docx|xlsx)$/i.test(f.name));
    if (fs.length) stageFiles(fs);
  });

  if (window.__apeChatKey) document.removeEventListener("keydown", window.__apeChatKey);
  window.__apeChatKey = (e) => {
    if (!root.isConnected || root.hidden) return;
    if (e.key === "Escape") { if (чатыПанельОткрыта()) чатыПанель(false); else if (drawerOpen()) closeDrawer(); else if (curAbort) curAbort.abort(); }
  };
  document.addEventListener("keydown", window.__apeChatKey);

  // ── скролл: автопрокрутка только если читатель у низа (иначе не мешаем читать) ──
  function nearBottom() { const s = $("scroll"); return s.scrollHeight - s.scrollTop - s.clientHeight < 90; }
  function scrollDown(force) { const s = $("scroll"); if (force || nearBottom()) s.scrollTop = s.scrollHeight; }

  // ── чаты v11.3: «Недавние чаты» в рейле (chBlock13 мокапа) + панель «Все чаты» (#chats13) ──
  // Сайдбар нитей внутри экрана снесён: список виден из любого раздела, как в мокапе. Ряды те же
  // данные и контракты — открыть (клик), переименовать (двойной клик / значок), отметить, удалить.
  const чатСлот = () => document.getElementById("chBlockSlot");
  let чатыРаскрыты = false, чатыПанельОткр = false, чатыЗапрос = "";
  const чатыРанжир = () => [...threads].sort((a, b) => (b.favorite ? 1 : 0) - (a.favorite ? 1 : 0));
  const чатМетка = (t) => {
    const п = PROFILES.find((p) => p[0] === t.profile);
    return esc((п || [0, t.profile])[1]) + (t.skills && t.skills.length ? " · навыков: " + t.skills.length : "");
  };
  function чатРяд(t) {
    const on = cur && t.id === cur.id;
    return `<div class="history${on ? " on" : ""}" data-id="${t.id}" title="${esc(титулПанели(t))}">
      <button type="button" class="chOpen" data-id="${t.id}" style="flex:1;min-width:0;border:none;background:transparent;text-align:left;padding:0;color:inherit;display:flex;align-items:center;gap:0">
        <span class="col">${esc(t.title)}</span>
      </button>
      <span class="mark">
        <button type="button" data-star="${t.id}" class="star13${t.favorite ? " on" : ""}" title="${t.favorite ? "Снять отметку" : "Отметить чат"}" aria-label="${t.favorite ? "Снять отметку" : "Отметить чат"}">${icon("star")}</button>
        <button type="button" data-ren="${t.id}" title="Переименовать чат" aria-label="Переименовать чат">${icon("pencil")}</button>
        <button type="button" data-del="${t.id}" title="Удалить чат" aria-label="Удалить чат">${icon("close")}</button>
      </span>
    </div>`;
  }
  const титулПанели = (t) => чатМетка(t);
  function навеситьЧатРяды(конт) {
    конт.querySelectorAll(".chOpen").forEach((b) => {
      const т = () => threads.find((x) => x.id == b.dataset.id);
      b.onclick = () => { const t = т(); if (t) { чатыПанель(false); openThread(t); } };
      b.ondblclick = () => renameThread(т());
    });
    конт.querySelectorAll("[data-star]").forEach((b) => b.onclick = async (e) => {
      e.stopPropagation();
      const t = threads.find((x) => x.id == b.dataset.star); if (!t) return;
      t.favorite = t.favorite ? 0 : 1; await saveThread(t); await loadThreads();
    });
    конт.querySelectorAll("[data-ren]").forEach((b) => b.onclick = (e) => { e.stopPropagation(); renameThread(threads.find((x) => x.id == b.dataset.ren)); });
    конт.querySelectorAll("[data-del]").forEach((b) => b.onclick = async (e) => { e.stopPropagation(); await удалитьЧат(b.dataset.del); });
  }
  async function удалитьЧат(id) {
    const t = threads.find((x) => x.id == id);
    if (!(await confirmDialog({ title: "Удалить чат?", text: `«${esc(t ? t.title : "")}» — история, вложения и карточки прогонов будут удалены безвозвратно.`, okLabel: "Удалить чат" }))) return;
    try { await api(M + "/threads/" + id, { method: "DELETE" }); } catch (e) { toast(humanError(e), "danger"); return; }
    if (cur && cur.id == id) { cur = null; messages = []; }
    await loadThreads(); render(); renderTools(); renderDock();
  }
  function renderThreads() {
    const слот = чатСлот(); if (!слот) return;
    const ряды = чатыРанжир();
    const head = `<button type="button" id="chToggle" class="chHead" title="${чатыРаскрыты ? "Свернуть" : "Развернуть"} список чатов" aria-expanded="${чатыРаскрыты}">Недавние чаты${чатыРаскрыты ? "" : " · " + threads.length}<small>⌄</small></button>`;
    слот.innerHTML = threadsError
      ? `<div class="chLine"></div><div class="chBlock"><div class="label" style="color:var(--warn)">чаты не загрузились</div>
         <button type="button" class="chMore thRetry">Повторить</button></div>`
      : `<div class="chLine"></div><div class="chBlock${чатыРаскрыты ? " chOpen13" : ""}">${head}
         <div class="chDrop">${ряды.slice(0, 10).map(чатРяд).join("")}${threads.length > 3 ? `<button type="button" class="chMore" id="chPanel">Показать ещё</button>` : ""}</div></div>`;
    const тог = слот.querySelector("#chToggle");
    if (тог) тог.onclick = () => { чатыРаскрыты = !чатыРаскрыты; renderThreads(); };
    const ртр = слот.querySelector(".thRetry"); if (ртр) ртр.onclick = () => loadThreads();
    const пнл = слот.querySelector("#chPanel"); if (пнл) пнл.onclick = () => чатыПанель(true);
    навеситьЧатРяды(слот);
    if (чатыПанельОткр) чатыПанельРисовать();
  }
  // Панель «Все чаты» (мокап #chats13): поиск по названию и текстам, отмеченные сверху.
  const чатыПанельОткрыта = () => чатыПанельОткр;
  let чаты13 = null;
  function чатыПанельРисовать() {
    if (!чаты13) return;
    const q = чатыЗапрос.trim().toLowerCase();
    const годен = (t) => !q || String(t.title || "").toLowerCase().includes(q) || (t.draft || "").toLowerCase().includes(q);
    const всё = чатыРанжир().filter(годен);
    const секция = (имя, список) => список.length ? `<div class="label">${имя} · ${список.length}</div>${список.map(чатРяд).join("")}` : "";
    чаты13.querySelector("#chList13").innerHTML = секция("Отмеченные", всё.filter((t) => t.favorite))
      + секция("Другие", всё.filter((t) => !t.favorite))
      || `<div style="padding:14px 6px;font-size:12px;color:var(--ink-3)">${q ? "Совпадений нет. Измените запрос." : "Чатов пока нет — напишите задачу, чат создастся сам."}</div>`;
    навеситьЧатРяды(чаты13.querySelector("#chList13"));
  }
  function чатыПанель(on) {
    чатыПанельОткр = !!on;
    if (!чаты13) return;
    чаты13.inert = !on;
    чаты13.classList.toggle("shown14", on);
    if (on) { чатыЗапрос = ""; чатыПанельРисовать(); const f = чаты13.querySelector("#chFind"); if (f) f.focus(); }
  }
  function чатыПанельСоздать() {
    // Пересборка раздела (reloadModule) не должна плодить вторую панель на body.
    const есть = document.getElementById("chats13");
    if (есть) { чаты13 = есть; return; }
    чаты13 = document.createElement("aside");
    чаты13.id = "chats13"; чаты13.inert = true;
    чаты13.setAttribute("aria-label", "Все чаты");
    чаты13.innerHTML = `<div class="liveTop row"><h3>Все чаты</h3><span class="space"></span>
      <button type="button" id="chHide13" class="ico" title="Закрыть панель" aria-label="Закрыть панель">${icon("close")}</button></div>
      <div class="find13"><input id="chFind" aria-label="Поиск по чатам" placeholder="Текст или название"></div>
      <div id="chList13" style="flex:1;overflow-y:auto;padding:6px 9px 12px"></div>`;
    document.body.appendChild(чаты13);
    чаты13.querySelector("#chHide13").onclick = () => чатыПанель(false);
    чаты13.querySelector("#chFind").oninput = (e) => {
      const p = e.target.selectionStart;
      чатыЗапрос = e.target.value; чатыПанельРисовать();
      const f = чаты13.querySelector("#chFind"); f.focus(); f.setSelectionRange(p, p);
    };
  }
  чатыПанельСоздать();
  function renameThread(t) {
    if (!t) return;
    const ov = modal("Название чата", `<input id="tt" value="${esc(t.title)}" style="width:100%" autofocus/>
      <button class="btn sm" id="autoT" style="margin-top:8px;align-self:flex-start">✨ Подобрать по содержанию</button>`, async (b) => {
      const v = b.querySelector("#tt").value.trim(); if (!v) return false; t.title = v; if (cur && cur.id === t.id) cur.title = v; await saveThread(t); await loadThreads();
    }, "Сохранить");
    ov.querySelector("#autoT").onclick = async (e) => { e.preventDefault(); try { const r = await api(M + "/threads/" + t.id + "/autotitle", { method: "POST" }); if (r.ok) ov.querySelector("#tt").value = r.title; } catch (er) { toast(humanError(er), "danger"); } };
    ov.querySelector("#tt").onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); ov.querySelector("#mOk").click(); } };
  }
  async function saveThread(t) { await api(M + "/threads/" + t.id, { method: "PATCH", body: JSON.stringify({ title: t.title, profile: t.profile, skills: t.skills, favorite: t.favorite || 0 }) }); }
  // Сбой сети - это не «чатов нет»: человек с сотней чатов не должен читать «история пуста».
  // Где человек был и что набрал: пережить пересборку раздела (возврат связи, смена темы, вход).
  // Без этого после любого обрыва опроса открывался самый свежий чат — обычно тот, где шла цепочка,
  // потому что прогон поднимает его наверх списка.
  const LS_OPEN = "ape_chat_open", LS_DRAFT = "ape_chat_draft", NEW_MARK = "__new__";
  function remember(k, v) { try { if (v === null) localStorage.removeItem(k); else localStorage.setItem(k, v); } catch { /* приватное окно — переживём */ } }
  function recall(k) { try { return localStorage.getItem(k) || ""; } catch { return ""; } }

  let threadsError = "";
  async function loadThreads() {
    try { threads = await api(M + "/threads"); if (!Array.isArray(threads)) threads = []; threadsError = ""; }
    catch (e) { threadsError = humanError(e); }
    renderThreads();
  }
  async function openThread(t) {
    boardMode = false;
    if (!t) return;
    cur = { ...t, skills: t.skills || [] }; remember(LS_OPEN, String(t.id)); renderThreads(); renderTools();
    // Открытый чат — тот, что открыт СЕЙЧАС. Пока грузится история, человек мог уйти в другой чат
    // или уже написать в этот: поздний ответ подменял разговор, и отправленное исчезало с экрана.
    const открытый = cur, было = messages.length;
    // догоняем прогоны, чей опрос оборвался: их карточки дописываются в историю до чтения сообщений
    let caught = null;
    try { caught = await api(M + "/threads/" + t.id + "/catchup"); } catch { /* сервер недоступен — покажем что есть */ }
    if (cur !== открытый) return;          // открыт другой чат — эта история уже никому не нужна
    let история = null;
    try { история = await api(M + "/threads/" + t.id + "/messages"); } catch (e) { история = []; toast(humanError(e), "danger"); }
    if (cur !== открытый) return;
    // Написанное во время загрузки остаётся в разговоре: история встаёт ПЕРЕД ним.
    messages = [...(Array.isArray(история) ? история : []), ...messages.slice(было)];
    if (caught && caught.added) {
      toast(`Дописан результат прогона: ${caught.added}`, "ok");
      // Прогон закончился, пока приложение было закрыто: тост увидят только если смотрят в экран,
      // поэтому извещаем и системой — за этим человек и уходил из окна.
      ctx.notify?.({ title: "Прогон закончился, пока вас не было",
                     body: `Результатов дописано: ${caught.added}. Открыть чат.`,
                     куда: "chat", ключ: "catchup:" + t.id });
    }
    if (caught && (caught.running || []).length) toast(`Ещё выполняется прогонов: ${caught.running.length}`, "");
    render(); scrollDown(true); loadKb();
  }
  // Ленивое создание чата (D-H1): первый Enter/шаблон/вложение сами заводят чат.
  let pendingProfile = "standard", pendingSkills = [];
  async function ensureThread(title) {
    if (cur) return cur;
    const t = await api(M + "/threads", { method: "POST", body: JSON.stringify({ title: title || NEW_TITLE, profile: pendingProfile, skills: pendingSkills }) });
    cur = { ...t, skills: t.skills || pendingSkills }; messages = []; kbFiles = []; staged = []; renderStaged();
    remember(LS_OPEN, String(t.id));
    await loadThreads(); renderTools();
    return cur;
  }
  async function newChat() { boardMode = false; cur = null; messages = []; kbFiles = []; staged = []; renderStaged(); pendingProfile = "standard"; pendingSkills = []; remember(LS_OPEN, NEW_MARK); renderThreads(); render(); renderTools(); renderDock(); $("inp").focus(); }
  // Служебное сообщение ассистента с meta → в историю (D-H3)
  async function note(content, meta) {
    const m = { role: "assistant", content: content || "", meta: meta || {} };
    messages.push(m);
    if (cur) { try { await api(M + "/threads/" + cur.id + "/note", { method: "POST", body: JSON.stringify({ content: m.content, meta: m.meta }) }); } catch { /* история — best effort */ } }
    return m;
  }

  // ── находки → читаемый текст ──
  function fmtObjFinding(x) {
    if (typeof x === "string") return x;
    if (!x || typeof x !== "object") return String(x == null ? "" : x);
    const obs = x["наблюдение"] || x.observation || x["запись"] || x["описание"] || "";
    if (obs) { const extra = [x["сумма"] && ("— " + x["сумма"]), x["норма"] && ("· норма: " + x["норма"]), x["класс"] && ("[" + x["класс"] + "]")].filter(Boolean).join(" "); return obs + (extra ? " " + extra : ""); }
    if (typeof x.text === "string" && x.text.trim()) return cleanFinding(x.text);
    const s = x.structured;
    if (s && typeof s === "object") { const arr = Array.isArray(s) ? s : (s["находки"] || s.findings || null); if (Array.isArray(arr) && arr.length) return arr.map(fmtObjFinding).join("; "); }
    return JSON.stringify(x);
  }
  function cleanFinding(t) {
    if (t && typeof t === "object") return fmtObjFinding(t);
    t = (t == null ? "" : String(t)).trim();
    const i = t.indexOf("{"), j = t.lastIndexOf("}");
    if (i >= 0 && j > i) { try { const o = JSON.parse(t.slice(i, j + 1)); const arr = Array.isArray(o) ? o : (o["находки"] || o.findings || []); if (Array.isArray(arr) && arr.length) return arr.map(fmtObjFinding).join("; "); } catch { /* не JSON */ } }
    return t.replace(/^[•\s]+/, "");
  }
  const agentName = (id, fallback) => (abopAgents.find((a) => a.id === id) || {}).name || fallback || id || "";
  // Навыки показывались внутренними идентификаторами (audit1c-explain), хотя каталог отдаёт
  // человеческие названия. Одна сущность не должна выглядеть в интерфейсе двумя способами.
  const skillName = (id) => (skills.find((s) => s.id === id) || {}).title || String(id || "");

  // ── карточка прогона реального агента ABOP (находки / доставка / HITL) ──
  function runCard(s) {
    const fndAll = s.findings || [];
    const fnd = fndAll.map((t) => `<div style="font-size:12.5px;color:var(--ink);border-left:2px solid var(--accent);padding-left:10px;margin:4px 0">${esc(cleanFinding(t).slice(0, 400))}</div>`).join("")
      + (s.findings_total && s.findings_total > fndAll.length ? `<div style="font-size:11.5px;color:var(--ink-3);margin:6px 0 2px">Показаны ${fndAll.length} из ${s.findings_total} — остальные в разделе «Прогоны».</div>` : "");
    const dl = (s.delivery || []).map((d) => { const wait = d.mode === "awaiting_hitl"; const mode = wait ? "ожидает вашего подтверждения" : d.mode === "real" ? "отправлено" : d.mode === "dry_run" ? "черновик (без отправки)" : d.mode === "denied" ? "доступ закрыт" : esc(d.mode || ""); return `<div style="font-size:12px;line-height:1.5;font-weight:${wait ? 600 : 400};color:${wait ? "var(--warn-ink)" : d.mode === "denied" ? "var(--danger-ink)" : "var(--ink-2)"}">${CH_ICON(d.channel)} ${esc(d.channel)}${d.to ? " → " + esc(d.to) : ""}${d.subject ? " · «" + esc(String(d.subject).slice(0, 80)) + "»" : ""} · ${mode}${d.hitl_id && s.cmd_results && s.cmd_results[d.hitl_id] ? (() => { const cr = s.cmd_results[d.hitl_id]; const body = cr.url ? `<a href="${esc(cr.url)}" target="_blank" rel="noopener" style="color:inherit;text-decoration:underline">${esc(cr.text)}</a>` : esc(cr.text); return ` <span style="color:${cr.ok ? "var(--ok-ink)" : "var(--danger-ink)"}">${body}</span>`; })() : ""}${d.result && d.mode === "real" ? ` <span style="color:var(--ink-3)">${esc(String(d.result).slice(0, 90))}</span>` : ""}</div>`; }).join("");
    const waits = (s.delivery || []).filter((d) => d.mode === "awaiting_hitl");
    const hitlIds = waits.map((d) => d.hitl_id).filter(Boolean);
    const verd = s.verdict && s.verdict.within_envelope != null ? `<span style="font-family:var(--mono);font-size:11px;color:${s.verdict.within_envelope ? "var(--ok-ink)" : "var(--danger-ink)"}">конверт: ${s.verdict.within_envelope ? "в рамках" : "превышен"}${s.verdict.autonomy_used ? " · " + esc(s.verdict.autonomy_used) : ""}</span>` : "";
    const name = s.agent_name || agentName(s.agent_id, s.agent_id);
    return `<div style="display:flex;flex-direction:column;gap:8px">
      <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap"><span class="lbl">агент · ${esc(name)}</span>${s.cached ? '<span style="font-size:11px;color:var(--ink-3)">· из кэша</span>' : ""}${s.trace_id ? `<span style="font-size:11px;color:var(--ink-3)" title="идентификатор трассы прогона">· ${esc((s.trace_id || "").slice(0, 8))}</span>` : ""}${s.model ? `<span style="font-family:var(--mono);font-size:11px;color:${String(s.model).startsWith("local/") ? "var(--ok-ink)" : "var(--warn-ink)"}" title="${String(s.model).startsWith("local/") ? "свой бокс — данные не уходили к облачному провайдеру" : "облачный роутер: свой бокс был недоступен"}">· ${esc(s.model)}${s.cost_rub != null ? ` · ${s.cost_rub} ₽` : ""}</span>` : ""}</div>
      ${(() => {
        // Итог в числах — ОДНОЙ сборкой на все поверхности: числа и происхождение считает сервер
        // (`server/run_card.итог_в_числах`), рисует общий примитив ядра. Своя строка счётчиков
        // здесь уже расходилась с журналом: там показывали стоимость и время, тут — токены.
        const и = s["итог"];
        if (и && (и["числа"] || []).length) {
          return `<div style="display:flex;gap:var(--gap-group);flex-wrap:wrap;align-items:flex-end">
            ${и["числа"].map(([з, п]) => ctx.tile(з, п)).join("")}
            ${verd ? `<span style="margin-left:auto">${verd}</span>` : ""}</div>
            ${ctx.origin(и["происхождение"] || "")}`;
        }
        // Итога нет (старый прогон из истории чата, сервер прежней версии) — показываем то, что
        // есть, и не делаем вид, что чисел не было вовсе.
        return `<div style="font-size:12.5px;color:var(--ink-2)">находок: <b>${esc(String(s.findings_total ?? 0))}</b>${s.investigations_total != null ? ` · расследований: <b>${esc(String(s.investigations_total))}</b>` : ""} ${verd}</div>`;
      })()}
      ${(() => { const a = s.arbitration; if (!a) return ""; const open = a.open || [];
        return `<div style="font-size:12px;color:${open.length ? "var(--warn-ink)" : "var(--ink-2)"};background:var(--surface-2);border:1px solid var(--line);border-radius:8px;padding:8px 10px;line-height:1.5">⚖ ${esc(a.note || "")}${open.length ? `<div style="margin-top:4px;color:var(--ink-2)">Ждут вашего решения: ${esc(open.map((o) => [o.item, o.field].filter(Boolean).join(" · ")).join("; ").slice(0, 300))}</div>` : ""}</div>`; })()}
      ${(s.budget_stopped || []).length ? `<div style="font-size:12px;color:var(--warn-ink);background:var(--warn-bg);border:1px solid var(--warn-line);border-radius:8px;padding:8px 10px;line-height:1.5">⚠ Прогон остановлен бюджетом: не запускались навыки ${esc((s.budget_stopped || []).map(skillName).join(", "))}. Результат неполный — поднимите лимит при запуске или сузьте предмет.</div>` : ""}
      ${(() => {
        // Что прогон СКАЗАЛ. Для навыка, отдающего документ или оценку, счётчик находок равен нулю —
        // и карточка выглядела как «результата нет», хотя результат был, просто в прогоне.
        const sum = s.summary || [];
        if (!sum.length) return "";
        return `<div style="display:flex;flex-direction:column;gap:5px">${sum.map((t) => `<div style="font-size:12.5px;color:var(--ink);background:var(--surface-2);border-left:2px solid var(--ok-line);border-radius:0 8px 8px 0;padding:7px 10px;line-height:1.5">${esc(String(t).slice(0, 400))}</div>`).join("")}</div>`;
      })()}
      ${(() => {
        // Источники ШАГА: на чём стоял каждый навык. Без этого непонятно, дошли ли до него
        // приложенный файл и ссылка — а это первое, что спрашивают про результат.
        const st = s.steps_sources || [];
        if (!st.length) return "";
        const row = (x) => {
          const sr = x.sources || {};
          const bits = [];
          if ((sr["сущности"] || []).length) bits.push("данные: " + esc((sr["сущности"] || []).join(", ")));
          if (sr["документы"]) bits.push("документ по ссылке");
          if (sr["вложение_или_задача"]) bits.push("вложение/задача");
          if (sr["нормы"]) bits.push("нормы");
          if ((sr["вход_от_навыков"] || []).length) bits.push("вход от: " + esc((sr["вход_от_навыков"] || []).map((y) => skillName(y) || y).join(", ")));
          if (sr["доска"]) bits.push("доска");
          const знания = x.mode === "knowledge";
          return `<div style="font-size:11.5px;color:${знания ? "var(--warn-ink)" : "var(--ink-3)"};line-height:1.5">
            ${esc(skillName(x.skill) || x.skill)} — ${bits.join(" · ") || (знания ? "источников не было, работал по знаниям модели" : "—")}</div>`;
        };
        return `<details style="margin-top:2px"><summary style="font-size:11.5px;color:var(--ink-3);cursor:pointer">источники шагов (${st.length})</summary>
          <div style="display:flex;flex-direction:column;gap:3px;margin-top:5px">${st.map(row).join("")}</div></details>`;
      })()}
      ${fnd || ((s.summary || []).length ? "" : '<div style="font-size:12px;color:var(--ink-3)">Находок не выявлено.</div>')}
      ${dl ? `<div class="lbl" style="margin-top:4px">доставка</div>${dl}` : ""}
      ${waits.length ? (s.hitl_done ? `<div style="font-size:12px;font-weight:600;color:${s.hitl_done === "approve" ? "var(--ok-ink)" : "var(--ink-3)"}">${s.hitl_done === "approve" ? "✓ Действие подтверждено" : "⃠ Действие отклонено"}${s.hitl_result ? `<div style="font-size:11px;color:var(--ink-3);font-weight:400;margin-top:3px">${esc(String(s.hitl_result).slice(0, 140))}</div>` : ""}</div>`
        : `<div class="hitl-panel" data-hitl="${esc(hitlIds.join(","))}" data-agent="${esc(s.agent_id || "")}" style="margin-top:4px">
        <span class="hitl-head">${icon("shield")}Агент подготовил внешнее действие — нужно ваше решение</span>
        <span style="font-size:11.5px;color:var(--ink-2)">${waits.map((d) => `${CH_ICON(d.channel)} ${esc(d.title || d.channel)}${d.to ? " → " + esc(d.to) : ""}`).join(" · ")}</span>
        <span style="display:flex;gap:8px;flex-wrap:wrap"><button type="button" class="btn ok hitlOk">Посмотреть и подтвердить</button><button type="button" class="btn hitlNo">Отклонить</button></span></div>`) : ""}
      <span style="display:flex;gap:8px;flex-wrap:wrap;margin-top:2px"><button type="button" class="btn sm mkRecurring" data-agent="${esc(s.agent_id || "")}" data-name="${esc(name)}">${icon("repeat")}Сделать регулярной</button>${s.run_id ? `<button type="button" class="btn sm runOpen" data-run="${esc(s.run_id)}" title="Все находки, доставка и затраты прогона">Открыть прогон</button><button type="button" class="btn sm runPdf" data-run="${esc(s.run_id)}" title="Отчёт прогона по шаблону — PDF в «Загрузки»">${icon("doc")}Отчёт PDF</button><button type="button" class="btn sm toBoard" data-run="${esc(s.run_id)}" title="Вынести итоги прогона на общую доску: их увидят ваши следующие разговоры и агенты, которые объявили эти ключи">${icon("board")}На доску</button>` : ""}</span></div>`;
  }
  // карточка результата цепочки — из данных (D-H3), legacy-строка HTML тоже поддерживается
  function pipelineHTML(pr) {
    if (typeof pr === "string") return pr;
    const steps = pr.steps || [];
    const totTok = steps.reduce((a, s) => a + (s.tokens || 0), 0), totFnd = steps.reduce((a, s) => a + (s.findings_total || 0), 0);
    const cards = steps.map((s, i) => `<div style="border-top:1px solid var(--line);padding-top:8px;margin-top:8px">
      <div class="lbl" style="margin-bottom:4px">шаг ${i + 1}/${steps.length}${s.deliver ? " · результат " + esc(DELIVER_LABEL[s.deliver] || s.deliver) : " · только в чат"}</div>
      ${s.error ? `<span class="danger-ink" style="font-size:12px">ошибка: ${esc(humanError(s.error))}</span>` : runCard(s)}</div>`).join("");
    return `<div style="font-weight:600;margin-bottom:2px">🔗 Цепочка «${esc(pr.name || pr.pid)}» — шагов: ${steps.length} · находок: ${totFnd}${totTok ? ` · 🎫 ${totTok >= 1000 ? Math.round(totTok / 1000) + "k" : totTok} токенов` : ""}</div>${pr.task ? `<div style="font-size:12px;color:var(--ink-3)">задача: ${esc(pr.task.slice(0, 200))}</div>` : ""}${cards}`;
  }

  // ── сообщения ──
  // v11.3 (мокап chatCard): реплика человека — пузырь справа (.reply), ответ — карточка
  // (.report10) с лицом Эйпа и подписью. Внутри карточки прежние живые карточки
  // (прогон/решение/уточнение) без изменений: data-контракты сохранены, стриминг ищет
  // .msg-text.bub как раньше (класс стоит только на простом тексте — цель однозначна).
  const лицо = (meta) => {
    if (meta.notice) return "done";
    const r = meta.run_agent;
    if (!r) return "idle";
    if ((r.delivery || []).some((d) => d.mode === "awaiting_hitl")) return "hitl";
    if ((r.findings || []).length || (r.summary || []).length) return "done";
    return "scan";
  };
  function bubble(m, idx) {
    const mine = m.role === "user";
    const meta = m.meta || {};
    if (mine) return `<div class="msg12"><div class="reply"><span>${esc(m.content)}</span>
      <button type="button" data-edit="${idx}" class="msgact" title="Вернуть текст в поле ввода">${icon("pencil")}изменить</button></div></div>`;
    const inner = meta.cancelled ? cancelledHTML(meta.cancelled)
        : (meta.run_agent ? runCard(meta.run_agent)
        : (meta.pipeline_result ? pipelineHTML(meta.pipeline_result)
          : (meta.assemble ? assembleHTML(meta.assemble)
            : (meta.chain_suggest ? chainSuggestHTML(meta.chain_suggest)
            : (meta.clarify ? clarifyHTML(meta.clarify)
            : (meta.decision ? decisionHTML(meta.decision)
            : (meta.noexec ? noexecHTML(meta.noexec, idx)
            : (meta.slot_fail ? slotFailHTML(meta.slot_fail)
            : (meta.slot_ask ? slotCardHTML(meta.slot_ask)
            : (meta.slot_picked ? slotPickedHTML(meta.slot_picked)
            : (meta.work_hint ? workHintHTML(meta.work_hint, m.content, idx)
            : (meta.notice ? noticeHTML(meta.notice, m.content) : md(m.content)))))))))))));
    const isCard = !!(meta.cancelled || meta.run_agent || meta.pipeline_result || meta.chain_suggest || meta.assemble || meta.decision || meta.clarify || meta.notice || meta.work_hint || meta.slot_fail || meta.slot_ask || meta.slot_picked || meta.noexec);
    const подпись = esc((meta.model || "ABOP").split("/").pop());
    const строка0 = meta.model ? `<small>${esc(meta.model)}${meta.cost_rub != null ? " · " + esc(String(meta.cost_rub)) + " ₽" : ""}</small>` : "";
    const acts = `<button type="button" data-copy="${idx}" class="link">${icon("copy")}копировать</button>`
      + (meta.decision || meta.chain_suggest || meta.assemble || meta.notice || meta.cancelled || meta.work_hint || meta.slot_fail ? "" : `<button type="button" data-regen="${idx}" class="link">${icon("refresh")}ещё раз</button>`);
    return `<div class="msg12"><div class="stack">
      <div class="row wrap"><span class="apeFace" role="img" aria-label="Эйп">${mascot(лицо(meta), 31)}</span><b>${подпись}</b></div>
      <div class="report10 stack">
        ${строка0}
        <div class="msg-text${isCard ? "" : " bub"}"${isCard ? "" : ` style="white-space:pre-wrap"`}>${inner}</div>
        ${meta.cut ? `<div class="msg-meta" style="color:var(--warn)">ответ оборван по лимиту длины — попросите продолжить с места обрыва</div>` : ""}
        <div class="row wrap" style="gap:5px">${acts}</div>
      </div>
    </div></div>`;
  }
  // Отказ от запуска: предложение остаётся в истории отметкой, а не исчезает и не предлагается
  // заново при перечитывании чата. Текст задачи возвращается в поле ввода — он не должен теряться
  // из-за того, что человек передумал запускать.
  function cancelledHTML(c) {
    return `<div class="dcard" style="opacity:.75">
      <div class="dcard-top"><span class="dcard-kicker">запуск отменён</span></div>
      <div class="dcard-title" style="font-size:13.5px">${esc(c.what || "Предложение отклонено")}</div>
      ${c.task ? `<div class="dcard-quote">${esc(String(c.task).slice(0, 200))}</div>` : ""}
      <div class="dcard-note">Ничего не запущено и не отправлено. Текст задачи вернулся в поле ввода.</div></div>`;
  }
  // Модель вернула команду вместо ответа: рамка чата просит направлять к «/work», и модель выдавала
  // строку «/work "вся задача человека"» — со стороны это выглядит как возврат собственного запроса.
  // Команду из текста убираем, а намерение превращаем в кнопку: задачу человек уже написал, набирать
  // её заново он не должен. Запуск по-прежнему делает человек — сборка сама не начинается.
  const workCmdRe = () => /^[ \t>*_#-]*\/[ \t]*(?:work|задача|агент|report|отчёт|отчет)\b.*$/gim;
  function takeWorkCmd(m, task) {
    const t = m.content || "";
    const hit = t.match(workCmdRe());
    if (!hit) return false;
    const kind = /\/(report|отчёт|отчет)/i.test(hit[0]) ? "report" : "work";
    m.content = t.replace(workCmdRe(), "").replace(/\n{3,}/g, "\n\n").trim();
    m.meta = Object.assign({}, m.meta || {}, { work_hint: { task: String(task || "").trim(), kind } });
    return true;
  }
  function workHintHTML(wh, content, i) {
    const body = (content || "").trim();
    const rep = wh.kind === "report";
    const note = rep
      ? "Отчёт собирает сервер из последнего прогона этого разговора — в переписке я его не соберу и путь к файлу выдумывать не буду."
      : "Это работа для агента — в переписке я отвечаю только текстом. Нажмите, и ABOP подберёт исполнителя или соберёт его из навыков по этой же задаче.";
    // Текст модели ПОД свёрткой, а не первым абзацем. 13.11.2026 владелец показал карточку, где
    // сверху стоял разбор двух актов с «Вывод: расхождений нет», а внизу мелким — «это работа для
    // агента». Читается это как результат сверки: человек видит заключение, подпись под ним
    // пропускает. Расчёта там не было — ни правил, ни проверки источников, ни документа.
    // Поэтому порядок обратный: сначала что это и кнопка, и только потом, по желанию, реплика.
    return `<div class="dcard">
      <div class="dcard-top"><span class="dcard-kicker">${rep ? "нужен отчёт прогона" : "нужен исполнитель"}</span>${cardCloseHTML(i, rep ? "сборка отчёта" : "подбор исполнителя")}</div>
      <div class="dcard-note">${note}</div>
      ${!rep && wh.task ? `<div class="dcard-quote">${esc(String(wh.task).slice(0, 220))}</div>` : ""}
      <button type="button" class="btn primary whRun" data-i="${i}">${rep ? icon("doc") + " Собрать отчёт прогона" : icon("play") + " Подобрать исполнителя"}</button>
      ${body ? `<details style="margin-top:10px">
        <summary style="cursor:pointer;font-size:12px;color:var(--ink-3);list-style:none">Что ответила модель в переписке — это не расчёт</summary>
        <div class="dcard-note" style="margin:6px 0 2px">Без правил, без проверки источников и без документа. Числа и выводы отсюда в работу не берут.</div>
        <div style="font-size:13.5px;line-height:1.6;opacity:.85">${md(body)}</div>
      </details>` : ""}</div>`;
  }
  // Крестик на карточке предложения: отказаться было нечем — оставался только уход со страницы.
  function cardCloseHTML(i, label) {
    return `<button type="button" class="ico ghost cardNo" data-i="${i}" title="Отменить: ${esc(label)}" aria-label="Отменить: ${esc(label)}" style="margin-left:auto;width:24px;height:24px;font-size:12px">${icon("close")}</button>`;
  }
  async function cancelCard(i, what) {
    const m = messages[i]; if (!m) return;
    const mt = m.meta || {};
    // Отказ — самый ценный сигнал для подбора: его делают осознанно, в отличие от согласия, которое
    // часто случается по инерции. Раньше он оставался только в этой вкладке.
    if (mt.assemble) {
      const a = mt.assemble;
      api(M + "/plan/feedback", { method: "POST", body: JSON.stringify({
        task: a.task || "", offered: a.offered || (a.steps || []).map((s) => s.skill).filter(Boolean),
        taken: [], outcome: "cancelled" }) }).catch(() => { /* учёба не обязана мешать отказу */ });
    }
    const task = (mt.chain_suggest || {}).task || (mt.decision || {}).text || (mt.assemble || {}).task
      || (mt.slot_ask || {}).task || (mt.clarify || {}).text || (mt.work_hint || {}).task || "";
    m.meta = { cancelled: { what: what || "Предложение отклонено", task } };
    if (task && $("inp") && !$("inp").value) { $("inp").value = task; remember(LS_DRAFT, task); }
    if (cur && m.id) {
      try { await api(M + "/threads/" + cur.id + "/messages/" + m.id + "/meta", { method: "PATCH", body: JSON.stringify({ meta: m.meta }) }); }
      catch { /* история — best effort, на экране уже отменено */ }
    }
    render(); toast("Запуск отменён", "");
  }

  function noticeHTML(n, content) { return `<div style="display:flex;gap:10px;align-items:flex-start"><span style="font-size:15px">${n.icon || "🔔"}</span><span style="font-size:13px;line-height:1.55">${md(content)}</span></div>`; }
  // Плитки из СВОИХ цепочек: шесть общих шаблонов одинаковы у всех и ни о чём не говорят человеку,
  // который третью неделю гоняет свои задачи. Берём то, что у него РЕАЛЬНО работало: собранных им
  // агентов и прогоны, которые он запускал. Общие шаблоны остаются ниже — для первого дня.
  let myTiles = [];
  async function loadMyTiles() {
    try {
      const rs = await api(A_AG + "/runs?limit=24");
      const rows = Array.isArray(rs) ? rs : (rs && rs.runs) || [];
      const seen = new Map();
      for (const r of rows) {
        const aid = String(r.agent_id || "");
        if (!aid || seen.has(aid)) continue;
        const nm = agentName(aid, aid.replace(/^authored-[^-]+-/, "").replace(/\.v\d+$/, ""));
        seen.set(aid, { agent_id: aid, name: nm, when: r.created_at || "" });
      }
      myTiles = [...seen.values()].slice(0, 6);
    } catch { myTiles = []; }
    if (!messages.length) render();
  }
  function myTilesHTML() {
    if (!myTiles.length) return "";
    // Плитки v11.3 (мокап scenarios111): та же сетка, что у шаблонов, — одна система карточек.
    return `<div class="row under"><b>Ваши цепочки · запускались раньше</b></div>
      <div class="grid scenarios111">${myTiles.map((t, i) => `<button type="button" data-mine="${i}" class="quick">
        <span class="row">${icon("play")}<span class="space"></span>${icon("send")}</span><b>${esc(t.name)}</b><small>запустить ещё раз по вашей задаче</small></button>`).join("")}
      </div>`;
  }

  // Лендинг v11.3 (мокап home111): герой → «С чем помочь?» → композер (переезжает сюда из дока)
  // → ярлыки действий → свои цепочки → «Быстрый старт» (шаблоны). Данные живые: шаблоны и цепочки
  // прежние (data-tpl / data-mine), вход подсказан, если человек ещё не вошёл.
  const ЯРЛЫКИ = [
    ["skills", "Навыки", "play"],
    ["agents", "Агенты", "agents"],
    ["tpls", "Шаблоны", "doc"],
    ["board", "Доска", "board"],
    ["sched", "Расписания", "repeat"],
    ["pipes", "Цепочки", "chain"],
  ];
  function emptyState() {
    const имя = (ctx.userName || "").split(/\s+/)[0] || "";
    return `<div class="landing start111">
      <div class="hero"><div class="apeHero" role="img" aria-label="Эйп готов к работе">${apeHero()}</div></div>
      <h1>С чем помочь${имя ? ", " + esc(имя) : ""}?</h1>
      <p>Опишите задачу словами — исполнитель подберётся сам${ctx.authed ? "" : ", а вход в ABOP — плашка профиля внизу рейла"}. Файлы можно просто перетащить в окно.</p>
      <div id="dockSlot"></div>
      <div class="actions111">${ЯРЛЫКИ.map(([k, t, g]) => `<button type="button" data-act="${k}"><span>${t}</span>${icon(g)}</button>`).join("")}</div>
      ${myTilesHTML()}
      <div class="row under"><b>Быстрый старт</b><span class="space"></span><button type="button" data-act="agents" class="link">Все агенты</button></div>
      <div class="grid scenarios111">${TEMPLATES.map((t, i) => `<button type="button" data-tpl="${i}" class="quick">
        <span class="row">${icon(t[0])}<span class="space"></span>${icon("send")}</span><b>${t[1]}</b><small>${t[2]}</small></button>`).join("")}
      </div>
    </div>`;
  }
  function render() {
    // Композер — один живой узел (.dock9): в разговоре он липнет к низу прокрутки (мокап
    // conversation), в лендинге переезжает внутрь (мокап home111). Вынуть его надо ДО любой
    // перезаписи col — лендинг и доска пишут в col целиком, вместе с ним погибнут привязки поля.
    const док = $("dock9"), скролл = $("scroll");
    if (док && док.parentElement !== скролл) скролл.appendChild(док);
    if (boardMode) { renderBoard(); return; }
    if (messages.length) {
      $("col").innerHTML = `<div class="thread stack">
        <div class="row wrap"><h2>${esc((cur && cur.title) || "Разговор")}</h2>
          <button type="button" id="boardBtn" class="link" title="Общая доска: факты, которые вы вынесли из прогонов. Их читают следующие разговоры и агенты, объявившие эти ключи.">${icon("board")}Доска<span id="boardCnt" style="margin-left:4px"></span></button>
          <span class="space"></span>
          <button type="button" id="thNew" class="link">${icon("plus")}Новый чат</button>
        </div>${messages.map(bubble).join("")}</div>`;
      const бб = $("boardBtn"); if (бб) бб.onclick = () => openBoard();
      const нч = $("thNew"); if (нч) нч.onclick = () => newChat();
      const сч = $("boardCnt"); if (сч) сч.textContent = boardErr ? "—" : String(boardRows.length || "");
    } else {
      $("col").innerHTML = emptyState();
      const слот = $("dockSlot"); if (слот) слот.appendChild($("dock9"));
    }
    // Ярлыки лендинга (мокап actions111): живые двери — каталоги и память, а не декор.
    $("col").querySelectorAll("[data-act]").forEach((e) => e.onclick = () => {
      const k = e.dataset.act;
      if (k === "skills") openSkillPicker();
      else if (k === "agents") openAgents("agents");
      else if (k === "tpls") openМоиШаблоны();
      else if (k === "board") openBoard();
      else if (k === "sched") openSchedules();
      else if (k === "pipes") openPipelines();
    });
    $("col").querySelectorAll("[data-mine]").forEach((e) => e.onclick = () => {
      const t = myTiles[+e.dataset.mine]; if (!t) return;
      const task = ($("inp").value || "").trim();
      if (!task) { $("inp").focus(); toast("Опишите задачу — и запущу эту цепочку по ней", "warn"); return; }
      runAbopAgentDeliver(t.agent_id, t.name, task, "");
    });
    $("col").querySelectorAll("[data-tpl]").forEach((e) => e.onclick = async () => {
      const [, , , prompt, skill] = TEMPLATES[+e.dataset.tpl];
      if (skill) { if (cur) { if (!cur.skills.includes(skill)) { cur.skills.push(skill); await saveThread(cur); } } else if (!pendingSkills.includes(skill)) pendingSkills.push(skill); renderTools(); }
      $("inp").value = prompt; $("inp").focus();
    });
    $("col").querySelectorAll("[data-copy]").forEach((e) => e.onclick = () => {
      const m = messages[+e.dataset.copy]; const meta = m.meta || {};
      const text = meta.run_agent ? (meta.run_agent.findings || []).map(cleanFinding).join("\n") || m.content : (meta.pipeline_result && typeof meta.pipeline_result === "object" ? (meta.pipeline_result.steps || []).flatMap((s) => (s.findings || []).map(cleanFinding)).join("\n") : m.content);
      ctx.copy(text || "", e, "ответ");
    });
    $("col").querySelectorAll("[data-regen]").forEach((e) => e.onclick = () => {
      const idx = +e.dataset.regen; const m = messages[idx]; const meta = (m && m.meta) || {};
      if (meta._rerun && meta._rerun.pid) { runPipeline(meta._rerun.pid, meta._rerun.task); return; }
      if (meta.pipeline_result && typeof meta.pipeline_result === "object" && meta.pipeline_result.pid) { runPipeline(meta.pipeline_result.pid, meta.pipeline_result.task); return; }
      if (meta.run_agent) { runAbopAgentDeliver(meta.run_agent.agent_id, meta.run_agent.agent_name || agentName(meta.run_agent.agent_id), meta.run_agent.task || "", meta.run_agent.deliver || "", true, false, meta.run_agent.scope || {}); return; }
      const p = messages[idx - 1]; if (p && p.role === "user") sendPrompt(p.content);
    });
    $("col").querySelectorAll("[data-edit]").forEach((e) => e.onclick = () => { $("inp").value = messages[+e.dataset.edit].content; $("inp").focus(); });
    $("col").querySelectorAll(".codecopy").forEach((b) => b.onclick = () => { const code = b.closest("span").parentElement.querySelector(".codebody"); ctx.copy(code ? code.textContent : "", b, "код"); });
    // карточка показывает первые находки — за полным прогоном уходим в журнал
    $("col").querySelectorAll(".toBoard").forEach((b) => b.onclick = async () => {
      // Факты на доску выносит ЧЕЛОВЕК — и автором становится он: это его утверждение, даже если
      // значение взято из прогона. Автоматически туда ничего не попадает.
      b.disabled = true; const t = b.textContent; b.textContent = "…";
      try {
        const r = await api(A_AG + "/board/from-run/" + encodeURIComponent(b.dataset.run), { method: "POST", body: JSON.stringify({ kind: "user" }) });
        if (r && r.ok) { toast(r.note || "Вынесено на доску", "ok"); await note(r.note || "Итоги вынесены на общую доску.", { notice: { icon: "🧷" } }); render(); }
        else toast(humanError(r), "danger");
      } catch (e) { toast(humanError(e), "danger"); }
      b.disabled = false; b.textContent = t;
    });
    // Правка цепочки до запуска: человек видит подбор и может его исправить, а не только отменить.
    // Исправленный план помечается как ручной — в трассе решения это должно быть видно, иначе
    // непонятно, почему запустилось не то, что подобрал оркестратор.
    function asmOf(btn) { const m = messages[+btn.dataset.i]; return (m && m.meta && m.meta.assemble) || null; }
    async function asmSave(a, i) {
      a.manual = true;
      const m = messages[i];
      if (m && m.id && cur) {
        try { await api(M + "/threads/" + cur.id + "/messages/" + m.id + "/meta", { method: "PATCH", body: JSON.stringify({ meta: { assemble: a } }) }); }
        catch { /* история — best effort, карточка уже исправлена на экране */ }
      }
      render();
    }
    $("col").querySelectorAll(".asmEdit").forEach((b) => b.onclick = () => {
      const a = asmOf(b); if (!a) return;
      const n = +b.dataset.n, cu = (a.steps[n] || {}).skill;
      const rows = skills.map((sk) => `<label style="display:flex;align-items:flex-start;gap:9px;padding:7px 9px;border-radius:9px;border:1px solid ${sk.id === cu ? "var(--accent)" : "var(--line)"};background:${sk.id === cu ? "var(--accent-bg)" : "var(--field)"};cursor:pointer;margin:4px 0">
        <input type="radio" name="asmSk" value="${esc(sk.id)}" ${sk.id === cu ? "checked" : ""} style="accent-color:var(--accent);margin-top:2px"/>
        <span style="display:flex;flex-direction:column;gap:2px;min-width:0"><span style="font-size:12.5px;font-weight:600">${esc(sk.title || sk.id)}</span><span style="font-size:11px;color:var(--ink-3)">${esc(sk.hint || "")}</span></span></label>`).join("");
      const ov = modal(`Шаг ${n + 1}: чем его делать`, `<input id="asmSearch" placeholder="Поиск навыка…" style="width:100%;margin-bottom:8px" autofocus/><div id="asmList" style="max-height:52vh;overflow:auto">${rows || '<span class="faint">Каталог навыков пуст.</span>'}</div>`,
        async (body) => {
          const v = body.querySelector("input[name=asmSk]:checked"); if (!v) return false;
          a.steps[n] = { ...(a.steps[n] || {}), skill: v.value, title: (skills.find((x) => x.id === v.value) || {}).title || v.value, why: "выбрано вручную", score: null };
          await asmSave(a, +b.dataset.i);
        }, "Заменить");
      const srch = ov.querySelector("#asmSearch");
      srch.oninput = () => { const q = srch.value.toLowerCase(); ov.querySelectorAll("#asmList label").forEach((l) => { l.style.display = l.textContent.toLowerCase().includes(q) ? "" : "none"; }); };
    });
    $("col").querySelectorAll(".asmDrop").forEach((b) => b.onclick = async () => {
      const a = asmOf(b); if (!a || (a.steps || []).length < 2) return;
      a.steps.splice(+b.dataset.n, 1);
      await asmSave(a, +b.dataset.i);
    });
    $("col").querySelectorAll(".asmAdd").forEach((b) => b.onclick = () => {
      const a = asmOf(b); if (!a) return;
      const rows = skills.map((sk) => `<label style="display:flex;align-items:flex-start;gap:9px;padding:7px 9px;border-radius:9px;border:1px solid var(--line);background:var(--field);cursor:pointer;margin:4px 0">
        <input type="radio" name="asmNew" value="${esc(sk.id)}" style="accent-color:var(--accent);margin-top:2px"/>
        <span style="display:flex;flex-direction:column;gap:2px;min-width:0"><span style="font-size:12.5px;font-weight:600">${esc(sk.title || sk.id)}</span><span style="font-size:11px;color:var(--ink-3)">${esc(sk.hint || "")}</span></span></label>`).join("");
      const ov = modal("Добавить шаг в конец цепочки", `<input id="asmSearch2" placeholder="Поиск навыка…" style="width:100%;margin-bottom:8px" autofocus/><div id="asmList2" style="max-height:52vh;overflow:auto">${rows}</div>`,
        async (body) => {
          const v = body.querySelector("input[name=asmNew]:checked"); if (!v) return false;
          a.steps.push({ skill: v.value, title: (skills.find((x) => x.id === v.value) || {}).title || v.value, why: "добавлено вручную", score: null });
          await asmSave(a, +b.dataset.i);
        }, "Добавить");
      const srch = ov.querySelector("#asmSearch2");
      srch.oninput = () => { const q = srch.value.toLowerCase(); ov.querySelectorAll("#asmList2 label").forEach((l) => { l.style.display = l.textContent.toLowerCase().includes(q) ? "" : "none"; }); };
    });
    $("col").querySelectorAll(".whRun").forEach((b) => b.onclick = () => {
      const wh = ((messages[+b.dataset.i] || {}).meta || {}).work_hint || {};
      if (wh.kind === "report") { reportLastRun(); return; }
      if (!wh.task) { toast("Не нашёл текста задачи — напишите её и отправьте", "warn"); return; }
      decideAndOffer(wh.task);
    });
    $("col").querySelectorAll(".runOpen").forEach((b) => b.onclick = () => ctx.open("runs", { run: b.dataset.run }));
    $("col").querySelectorAll(".runPdf").forEach((b) => b.onclick = async () => { b.disabled = true; const t = b.textContent; b.textContent = "…"; try { const r = await api(A_AG + "/report/" + encodeURIComponent(b.dataset.run), { method: "POST", body: JSON.stringify({}) }); if (r && r.ok) ctx.fileToast("Отчёт сохранён", r.path); else toast(humanError(r), "danger"); } catch (e) { toast(humanError(e), "danger"); } b.disabled = false; b.textContent = t; });
    $("col").querySelectorAll(".hitlOk").forEach((b) => b.onclick = () => decideDelivery(b, "approve"));
    $("col").querySelectorAll(".hitlNo").forEach((b) => b.onclick = () => decideDelivery(b, "reject"));
    $("col").querySelectorAll(".mkRecurring").forEach((b) => b.onclick = () => recurringModal(b.dataset.agent, b.dataset.name));
    $("col").querySelectorAll(".dcRun").forEach((b) => b.onclick = () => { const dc = _decisionOf(b); runAbopAgentDeliver(b.dataset.id, b.dataset.name, dc ? dc.text : "", b.dataset.deliver || ""); });
    $("col").querySelectorAll(".dcChat").forEach((b) => b.onclick = () => { const dc = _decisionOf(b); if (dc) sendPrompt(dc.text); });
    // «Дописать задачу» возвращает исходную фразу в поле ввода — человек дополняет её, а не набирает заново.
    $("col").querySelectorAll(".clDraft").forEach((b) => b.onclick = () => {
      const t = $("inp"); if (!t) return;
      // Поток нативный: любое сообщение само идёт к оркестратору — команду дописывать не нужно.
      t.value = String(b.dataset.t || "").replace(/^\/[ \t]*(work|задача|агент)\s*/i, "") + " "; t.focus();
      try { t.setSelectionRange(t.value.length, t.value.length); } catch { /* не критично */ }
    });
    $("col").querySelectorAll(".clChat").forEach((b) => b.onclick = () => sendPrompt(b.dataset.t));
    // «Собрать из навыков» на карточке агента — это ТО ЖЕ решение оркестратора, вид «build», а не
    // второй механизм. Прежняя кнопка уходила в подбор цепочки ИЗ АГЕНТОВ: он не знал ни про навыки,
    // ни про решение, и шаги в нём можно было менять только на других агентов. Два механизма
    // подбора, не знающие друг о друге, — это и была дыра.
    // Выбор кандидата прямо из вопроса: человек отвечает действием, а не перепиской.
    $("col").querySelectorAll(".clPick").forEach((b) => b.onclick = async () => {
      await assembleCard(b.dataset.t || "", { steps: [{ skill: b.dataset.skill }],
                                              note: "выбрано человеком из предложенных кандидатов" });
    });
    $("col").querySelectorAll(".dcBuild").forEach((b) => b.onclick = async () => {
      const dc = _decisionOf(b); if (!dc) return;
      const steps = (dc.alt_skills || []).map((sid) => ({ skill: sid }));
      if (!steps.length) { toast("Оркестратор не предложил сборку из навыков для этой задачи", "warn"); return; }
      await assembleCard(dc.text, { steps, note: "та же задача, собранная из навыков",
                                    alt_agent: { id: dc.top && dc.top.id, name: dc.top && dc.top.name,
                                                 score: dc.top && dc.top.score } });
    });
    $("col").querySelectorAll(".asmAgent").forEach((b) => b.onclick = () => {
      const m = messages[+b.dataset.i]; const a = m && m.meta && m.meta.assemble;
      runAbopAgentDeliver(b.dataset.id, b.dataset.name || b.dataset.id, (a && a.task) || "", "");
    });
    // выбор предмета работы: подставляем запись и запускаем агента уже по ней
    $("col").querySelectorAll(".slotPick").forEach((b) => b.onclick = async () => {
      const m = messages[+b.dataset.i]; const sl = m && m.meta && m.meta.slot_ask; if (!sl) return;
      const c = (sl.candidates || [])[+b.dataset.n]; if (!c) return;
      const r = c.record || {}; const d = sl.display || {};
      const picked = { slot: sl.name, entity: sl.entity, record: r,
                       title: r[d.title] || r.name || r.id,
                       sub: [r[d.badge] || r.id, r[d.subtitle], r[d.note] ? "ввод " + r[d.note] : ""].filter(Boolean).join(" · ") };
      m.meta.slot_ask = null; m.meta.slot_picked = picked; m.content = "предмет определён";
      saveRunMeta(m, {});
      render();
      runAbopAgentDeliver(sl.agent_id, agentName(sl.agent_id), (sl.task || "") + "\n\n" + slotContext(picked), "", false, true, slotScope(picked));
    });
    $("col").querySelectorAll(".slotSkip").forEach((b) => b.onclick = () => {
      const m = messages[+b.dataset.i]; const sl = m && m.meta && m.meta.slot_ask; if (!sl) return;
      // «Без уточнения» — не пропуск предмета, а ЯВНОЕ «по всем данным»: платформа
      // отказывается считать агента с обязательным слотом молча, и звёздочка —
      // то самое осознанное решение человека.
      toast("Запускаю по всем данным установки — не по одной записи", "warn");
      runAbopAgentDeliver(sl.agent_id, agentName(sl.agent_id), sl.task || "", "", false,
                          true, { [sl.name]: "*" });
    });
    $("col").querySelectorAll(".slotRetry").forEach((b) => b.onclick = () => {
      const m = messages[+b.dataset.i]; const sf = m && m.meta && m.meta.slot_fail; if (!sf) return;
      m.meta.slot_fail = null; m.content = "повторяю подбор предмета"; saveRunMeta(m, {}); render();
      runAbopAgentDeliver(sf.agent_id, agentName(sf.agent_id), sf.task || "", "");
    });
    $("col").querySelectorAll(".slotAllData").forEach((b) => b.onclick = () => {
      const m = messages[+b.dataset.i]; const sf = m && m.meta && m.meta.slot_fail; if (!sf) return;
      // Имя слота известно не всегда (сорваться мог первый же запрос). Когда известно — ставим
      // звёздочку ему, иначе отдаём общую: сервер назовёт слот сам, если угадали не тот.
      const всё = sf.слот ? { [sf.слот]: "*" } : { "*": "*" };
      toast("Запускаю по всем данным установки — не по одной записи", "warn");
      runAbopAgentDeliver(sf.agent_id, agentName(sf.agent_id), sf.task || "", "", false, true, всё);
    });
    $("col").querySelectorAll(".slotChange").forEach((b) => b.onclick = async () => {
      const m = messages[+b.dataset.i]; const sp = m && m.meta && m.meta.slot_picked; if (!sp) return;
      let res = null;
      try { res = await api(A_AG + "/resolve/" + encodeURIComponent(sp.entity) + "?limit=8"); } catch (e) { toast(humanError(e), "danger"); return; }
      await note("уточните предмет", { slot_ask: { name: sp.slot, entity: sp.entity, label: "Какой проект берём?",
        display: { title: "name", subtitle: "customer", badge: "id", note: "commissioning" },
        candidates: (res && res.candidates) || [], mode: (res && res.mode) || "choose", total: (res && res.total) || 0,
        task: "", agent_id: (m.meta.slot_picked && m.meta.slot_picked.agent_id) || "" } });
      render(); scrollDown(true);
    });
    $("col").querySelectorAll(".chainRun").forEach((b) => b.onclick = () => { const i = +b.dataset.i; const m = messages[i]; if (m && m.meta && m.meta.chain_suggest) saveAndRunChain(m.meta.chain_suggest); });
    $("col").querySelectorAll(".asmRun").forEach((b) => b.onclick = () => { const m = messages[+b.dataset.i]; if (m && m.meta && m.meta.assemble) buildAndRunPlan(m.meta.assemble); });
    $("col").querySelectorAll(".asmChat").forEach((b) => b.onclick = () => { const m = messages[+b.dataset.i]; if (m && m.meta && m.meta.assemble) sendPrompt(m.meta.assemble.task); });
    // Карточка «исполнителя нет»: три честных выхода — запустить похожего, провести документы
    // в первичку (вложения не доходят до расчёта) или продолжить переписку текстом.
    $("col").querySelectorAll(".nxAgent").forEach((b) => b.onclick = () => { const m = messages[+b.dataset.i]; const nx = m && m.meta && m.meta.noexec; runAbopAgentDeliver(b.dataset.id, b.dataset.name || b.dataset.id, (nx && nx.text) || "", ""); });
    $("col").querySelectorAll(".nxChat").forEach((b) => b.onclick = () => { const m = messages[+b.dataset.i]; const nx = m && m.meta && m.meta.noexec; if (nx) sendPrompt(nx.text); });
    // FR-15: вложения треда → конвейер первички. Файл берем из вложений (kbFiles);
    // содержимое тянем через сайдкар: у него уже есть base64 из attach-file.
    $("col").querySelectorAll(".nxOcr").forEach((b) => b.onclick = async () => {
      b.disabled = true; const t = b.textContent; b.textContent = "…";
      let принято = 0, отказ = "";
      try {
        const файлы = await api(M + "/threads/" + cur.id + "/files");
        for (const ф of (файлы || [])) {
          try {
            const сод = await api(M + "/threads/" + cur.id + "/files/" + encodeURIComponent(ф.id) + "/raw");
            if (!сод || !сод.data_b64) { отказ = (ф.name || "файл") + ": нет содержимого"; continue; }
            const р = await api(M + "/threads/" + cur.id + "/intake-pervichka",
              { method: "POST", body: JSON.stringify({ name: ф.name || "вложение", data_b64: сод.data_b64 }) });
            if (р && (р.принято || р.ok)) принято++;
            else отказ = (р && (р.error || р.почему)) || "конвейер не принял";
          } catch (e) { отказ = (ф.name || "файл") + ": " + humanError(e); }
        }
      } catch (e) { отказ = humanError(e); }
      b.disabled = false; b.textContent = t;
      if (принято) {
        toast("В первичку проведено: " + принято,
              "Тип определят правила, поля — якоря; сверка увидит данные ближайшим прогоном", "fr15");
        b.closest(".dcard-warn") && (b.closest(".dcard").querySelector(".dcard-warn").textContent =
          "Вложения проведены в первичку — данные дойдут до расчёта; запускайте сверку заново.");
      } else toast("Не проведено", отказ || "вложения не найдены", "fr15");
    });
    $("col").querySelectorAll(".cardNo").forEach((b) => b.onclick = () => {
      const i = +b.dataset.i, m = messages[i], mt = (m && m.meta) || {};
      cancelCard(i, mt.chain_suggest ? "Сборка цепочки отменена" : mt.assemble ? "Сборка агента отменена"
        : mt.slot_ask ? "Уточнение предмета отменено" : mt.clarify ? "Уточнение задачи отменено" : "Запуск агента отменён");
    });
    // правка предложенной цепочки: замена агента на шаге и удаление шага
    $("col").querySelectorAll(".chStep").forEach((sel) => sel.onchange = () => {
      const m = messages[+sel.dataset.i]; const cs = m && m.meta && m.meta.chain_suggest; if (!cs) return;
      const st = cs.steps[+sel.dataset.n]; if (!st) return;
      st.agent_id = sel.value;
      st.agent_name = (abopAgents.find((a) => String(a.id) === String(sel.value)) || {}).name || sel.value;
      st.edited = true;
      render();
    });
    $("col").querySelectorAll(".chDel").forEach((b) => b.onclick = () => {
      const m = messages[+b.dataset.i]; const cs = m && m.meta && m.meta.chain_suggest; if (!cs) return;
      if (cs.steps.length < 2) { toast("В цепочке должен остаться хотя бы один шаг", "warn"); return; }
      cs.steps.splice(+b.dataset.n, 1);
      cs.stages = (cs.stages || []).filter((_, n) => n !== +b.dataset.n);
      render();
    });
    // Вид действий под сообщением объявлен в теме (`.msgact`). Раньше он дописывался отсюда
    // стилями в каждый элемент: класс в разметке был, а в теме его не было вовсе — и значок
    // внутри кнопки вставал не по базовой линии с подписью.
  }
  // ── общая доска ──
  // Факты живут на сервере (областями «личная» и «отдела»), а не в этой вкладке: человек должен
  // видеть их с любой машины, и агенты читают ровно эти же записи по контракту. Здесь — только
  // показ и две операции человека: снять факт и начать по нему работу.
  function boardVal(v) {
    if (v == null) return "";
    if (typeof v !== "object") return String(v);
    const line = (x) => (typeof x === "object" ? JSON.stringify(x) : String(x)).slice(0, 180);
    if (Array.isArray(v)) return v.slice(0, 6).map((x) => "\u2022 " + line(x)).join("\n");
    return Object.entries(v).slice(0, 8).map(([k, x]) => k + ": " + line(x)).join("\n");
  }
  function boardTaskText(r) {
    const head = skillName(r.key);
    return "по факту \u00ab" + head + "\u00bb \u2014 " + String(boardVal(r.value) || "").replace(/\s+/g, " ").slice(0, 300);
  }
  async function loadBoard(silent) {
    try {
      const r = await api(A_AG + "/board?kind=" + boardKind);
      boardRows = (r && r.facts) || []; boardErr = (r && r.error) ? humanError(r) : "";
      boardAt = new Date().toLocaleTimeString("ru-RU").slice(0, 5);
    } catch (e) { boardErr = humanError(e); if (!silent) boardRows = []; }
    const c = $("boardCnt"); if (c) c.textContent = boardErr ? "\u2014" : String(boardRows.length || "");
    if (boardMode && !silent) renderBoard();
  }
  function renderBoard() {
    const tab = (k, l) => `<button type="button" class="bKind" data-k="${k}" style="padding:6px 12px;border:1px solid ${boardKind === k ? "var(--warn-line)" : "var(--line)"};border-radius:9999px;background:${boardKind === k ? "var(--warn-bg)" : "transparent"};color:${boardKind === k ? "var(--warn-ink)" : "var(--ink-2)"};font-size:11.5px;font-weight:600">${l}</button>`;
    const rows = boardRows.map((r, i) => `<div style="display:flex;flex-direction:column;gap:6px;padding:11px 12px;border:1px solid var(--line);border-radius:12px;background:var(--surface-2)">
      <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
        <span style="font-size:12.5px;font-weight:700;color:var(--ink)">${esc(skillName(r.key))}</span>
        <span style="font-size:11px;color:var(--ink-3)">${esc(r.author || "\u2014")}${r.at ? " \u00b7 " + esc(String(r.at).slice(0, 16).replace("T", " ")) : ""}${r.ttl_sec ? " \u00b7 срок " + Math.round(r.ttl_sec / 86400) + " дн." : ""}</span>
        <span style="margin-left:auto;display:flex;gap:6px">${r.run_id ? `<button type="button" class="btn sm bRun" data-run="${esc(r.run_id)}" title="Прогон, из которого взят факт">Прогон</button>` : ""}<button type="button" class="btn sm bTask" data-i="${i}" title="Начать работу по этому факту">\u25b6 В задачу</button><button type="button" class="ico ghost danger bDrop" data-key="${esc(r.key)}" title="Снять факт с доски" aria-label="Снять факт" style="width:26px;height:26px;font-size:11px">\u2715</button></span>
      </div>
      ${r.note ? `<div style="font-size:11.5px;color:var(--ink-3)">${esc(r.note)}</div>` : ""}
      <div style="font-size:12.5px;color:var(--ink-2);line-height:1.5;white-space:pre-wrap;font-family:var(--mono);max-height:168px;overflow:auto">${esc(boardVal(r.value))}</div>
    </div>`).join("");
    const empty = `<div style="padding:18px 4px;font-size:12.5px;color:var(--ink-3);line-height:1.6">Доска пуста. На карточке прогона нажмите «\u{1F9F3} На доску» — итог станет общим фактом: его увидят следующие разговоры и агенты, которые объявили этот ключ во входах.</div>`;
    $("col").innerHTML = `<div style="display:flex;flex-direction:column;gap:12px;padding:14px;border:2px solid var(--warn-line);border-radius:16px;background:var(--warn-bg)">
      <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap">
        <span style="font-size:16px" aria-hidden="true">\u{1F9F3}</span>
        <span style="font-size:15px;font-weight:800;color:var(--warn-ink)">Общая доска</span>
        ${tab("user", "личная")}${tab("family", "отдела")}
        <span style="margin-left:auto;display:flex;gap:6px;align-items:center">${boardAt ? `<span style="font-size:11px;color:var(--ink-3)">обновлено ${esc(boardAt)}</span>` : ""}<button type="button" class="ico ghost" id="bRefresh" title="Обновить" aria-label="Обновить доску" style="width:26px;height:26px;font-size:12px">\u27f3</button><button type="button" class="ico ghost" id="bExit" title="Вернуться к чату" aria-label="Закрыть доску" style="width:26px;height:26px;font-size:12px">\u2715</button></span>
      </div>
      <div style="font-size:12px;color:var(--ink-2);line-height:1.55">Это долгая память, а не переписка: факты сюда выносит человек, автором остаётся он. Агент видит факт только если объявил его ключ во входах — доска не подмешивается в прогоны сама.</div>
      ${boardErr ? `<div style="font-size:12px;color:var(--danger-ink)">Доска не загрузилась: ${esc(boardErr)}</div>` : ""}
      ${rows || (boardErr ? "" : empty)}
    </div>`;
    $("col").querySelectorAll(".bKind").forEach((b) => b.onclick = () => { boardKind = b.dataset.k; boardRows = []; renderBoard(); loadBoard(); });
    const _r = $("col").querySelector("#bRefresh"); if (_r) _r.onclick = () => loadBoard();
    const _x = $("col").querySelector("#bExit"); if (_x) _x.onclick = () => closeBoard();
    $("col").querySelectorAll(".bRun").forEach((b) => b.onclick = () => ctx.open("runs", { run: b.dataset.run }));
    $("col").querySelectorAll(".bTask").forEach((b) => b.onclick = () => {
      const r = boardRows[+b.dataset.i]; if (!r) return;
      closeBoard(); $("inp").value = boardTaskText(r); $("inp").focus(); remember(LS_DRAFT, $("inp").value);
    });
    $("col").querySelectorAll(".bDrop").forEach((b) => b.onclick = async () => {
      if (!(await confirmDialog({ title: "Снять факт с доски?", text: `«${esc(skillName(b.dataset.key))}» перестанет быть общим фактом — агенты и следующие разговоры его больше не увидят.`, okLabel: "Снять" }))) return;
      try { await api(A_AG + "/board/facts/" + encodeURIComponent(b.dataset.key) + "?kind=" + boardKind, { method: "DELETE" }); }
      catch (e) { toast(humanError(e), "danger"); return; }
      await loadBoard();
    });
  }
  // v11.3: кнопка доски живёт в шапке разговора (render), а не в сайдбаре нитей.
  function openBoard() { boardMode = true; render(); loadBoard(); $("scroll").scrollTop = 0; }
  function closeBoard() { boardMode = false; render(); }

  function _decisionOf(btn) { const idx = +btn.closest("[data-di]").dataset.di; const m = messages[idx]; return m && m.meta && m.meta.decision; }

  // «Сделать регулярной»: периодичность + куда доставлять → крон-триггер (новая версия агента на «Строю»)
  function recurringModal(agentId, agentNm) {
    const body = `<div style="display:flex;flex-direction:column;gap:12px">
      <label style="display:flex;flex-direction:column;gap:4px"><span style="font-size:11.5px;color:var(--ink-3)">Когда запускать</span>
        <select id="rcCron" style="width:100%"><option value="09:00">Ежедневно в 09:00</option><option value="18:00">Ежедневно в 18:00</option><option value="*/60">Каждый час</option><option value="*/30">Каждые 30 минут</option><option value="*/15">Каждые 15 минут (тест)</option></select></label>
      <div><div style="font-size:11.5px;color:var(--ink-3);margin-bottom:4px">Куда результат</div>
        <div style="display:flex;gap:8px"><button type="button" data-d="chat" class="rcd chip on" style="flex:1;padding:8px;font-family:var(--ui);font-size:12px">💬 В чат (уведомить)</button><button type="button" data-d="system" class="rcd chip" style="flex:1;padding:8px;font-family:var(--ui);font-size:12px">↗ В систему (почта/трекер)</button></div></div>
      <div style="font-size:11.5px;color:var(--ink-3);line-height:1.5">Задача станет узлом-расписанием в графе агента (виден на «Строю»), запуск на сервере ABOP. Внешняя доставка — под вашим подтверждением.</div></div>`;
    let deliver = "chat";
    const ov = modal(`🔁 Регулярный запуск «${agentNm}»`, body, async () => {
      const cron = ov.querySelector("#rcCron").value;
      const r = await api(A_AG + "/trigger", { method: "POST", body: JSON.stringify({ agent_id: agentId, cron, deliver, title: agentNm }) });
      const res = (r && r.result) || {};
      await note(`Расписание создано: «${agentNm}» — ${cron}, результат ${DELIVER_LABEL[deliver]}. Новая версия ${res.agent_id || ""} на «Строю».`, { notice: { icon: "🔁" } });
      render(); scrollDown(true); loadSchedules(false); toast("Расписание создано", "ok");
    }, "Создать расписание");
    ov.querySelectorAll(".rcd").forEach((b) => b.onclick = () => { deliver = b.dataset.d; ov.querySelectorAll(".rcd").forEach((x) => x.classList.toggle("on", x.dataset.d === deliver)); });
  }

  // ── док статуса над композером: расписания · цепочки · токены · знания чата (D-H16) ──
  async function loadSchedules(notify) {
    const prev = _schedSeen;
    try { schedules = await api(A_AG + "/schedules"); if (!Array.isArray(schedules)) schedules = []; } catch { schedules = []; }
    for (const s of schedules) {
      const key = s.agent_id + "/" + s.trigger_id, at = s.last_run && s.last_run.at;
      if (notify && at && prev[key] && prev[key] !== at) {
        const f = s.last_run && s.last_run.findings;
        await note(`Регулярная задача «${s.agent}» (${s.cron}) выполнена${f != null ? ` — находок: ${f}` : ""}.`, { notice: { icon: "🔔" } });
        render(); scrollDown(false); toast(`🔔 «${s.agent}» выполнена`, "ok");
      }
      _schedSeen[key] = at || prev[key];
    }
    renderDock();
  }
  async function loadPipelines() { try { const r = await api(A_AG + "/pipelines"); pipelines = (r && r.pipelines) || []; } catch { pipelines = []; } renderDock(); }
  async function loadQuota() { try { const b = await api(A_CAB + "/billing"); quota = (b && !b.error && b.tokens != null) ? b : null; } catch { quota = null; } renderDock(); if (window.__apeRefreshCost) window.__apeRefreshCost(); }
  async function loadKb() { kbFiles = []; if (cur) { try { kbFiles = await api(M + "/threads/" + cur.id + "/files"); if (!Array.isArray(kbFiles)) kbFiles = []; } catch { kbFiles = []; } } renderDock(); }
  const fmtK = (n) => (n >= 1e6 ? (n / 1e6).toFixed(2) + "M" : n >= 1e3 ? Math.round(n / 1e3) + "k" : String(n));
  function renderDock() {
    const d = $("dock"); if (!d) return;
    const chips = [];
    if (schedules.length) chips.push(`<button type="button" class="dock-chip" id="dkSched" title="Мои расписания">${icon("repeat")}Расписания <b>${schedules.length}</b></button>`);
    chips.push(`<button type="button" class="dock-chip" id="dkPipes" title="Цепочки агентов">${icon("chain")}Цепочки <b>${pipelines.length}</b></button>`);
    if (quota) { const pct = Math.round(quota.tokens_pct || 0); chips.push(`<button type="button" class="dock-chip${pct >= 90 ? " danger" : pct >= 70 ? " warn" : ""}" id="dkQuota" title="Реальные токены из прогонов. Остаток ${fmtK(quota.tokens_remaining)}">${icon("ticket")}<b>${fmtK(quota.tokens)}</b> / ${fmtK(quota.token_quota)}<span class="meter"><span style="width:${Math.min(100, pct)}%"></span></span></button>`); }
    kbFiles.forEach((f) => chips.push(`<span class="dock-chip" title="${esc(f.name)} · в контексте чата">${icon("clip")}${esc(String(f.name).length > 22 ? String(f.name).slice(0, 20) + "…" : f.name)}<button type="button" class="kbrm" data-id="${f.id}" aria-label="Убрать файл ${esc(f.name)}" style="display:inline-flex;align-items:center;justify-content:center;width:20px;height:20px;border:none;border-radius:9999px;background:var(--hover);color:var(--ink-3);margin:-4px -6px -4px 0">${icon("close", "sm")}</button></span>`));
    d.innerHTML = chips.join("");
    const sc = d.querySelector("#dkSched"); if (sc) sc.onclick = openSchedules;
    const pp = d.querySelector("#dkPipes"); if (pp) pp.onclick = openPipelines;
    const qq = d.querySelector("#dkQuota"); if (qq) qq.onclick = () => modal("Токены и квота", `<div style="font-size:13px;line-height:1.7;color:var(--ink-2)">Использовано: <b style="color:var(--ink)">${fmtK(quota.tokens)}</b> из ${fmtK(quota.token_quota)} (${Math.round(quota.tokens_pct || 0)}%)<br>Остаток: <b style="color:var(--ink)">${fmtK(quota.tokens_remaining)}</b><br>Стоимость: ${quota.spent_rub ? quota.spent_rub + " ₽" : "≈0 ₽ (собственная модель)"}<br><span style="font-size:12px;color:var(--ink-3)">Токены — реальные из прогонов агентов и чата. Тот же счётчик в шапке.</span></div>`, null, null, { width: "420px" });
    d.querySelectorAll(".kbrm").forEach((x) => x.onclick = async () => { if (!cur) return; try { await api(M + "/threads/" + cur.id + "/files/" + x.dataset.id, { method: "DELETE" }); } catch (e) { toast(humanError(e), "danger"); } loadKb(); });
  }
  // «Мои шаблоны» (мокап saveTpl → ярлык «Шаблоны» лендинга): сохранённые задачи прогонов —
  // клик кладёт задачу в поле ввода, агент подберётся сам. Хранение на машине (store.js).
  function openМоиШаблоны() {
    const строки = шаблоны.все().map((ш, i) => `<div class="hitl-row" style="background:var(--field)">
      <span style="font-size:15px">${icon("doc")}</span>
      <span style="flex:1;min-width:0;display:flex;flex-direction:column;gap:2px;cursor:pointer" data-tpl-go="${i}" title="Положить задачу в поле ввода">
        <span style="font-size:12.5px;font-weight:600">${esc(ш["имя"])}</span>
        <span style="font-size:11.5px;color:var(--ink-3);overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(String(ш["задача"] || "").slice(0, 90))}</span>
      </span>
      <button type="button" class="ico danger" data-tpl-del="${i}" title="Убрать шаблон" aria-label="Убрать шаблон">${icon("close")}</button>
    </div>`).join("");
    const ov = modal("Мои шаблоны", `<div style="display:flex;flex-direction:column;gap:6px">${строки
      || '<span style="font-size:12.5px;color:var(--ink-3)">Шаблонов нет: «Сохранить шаблон» есть на карточке прогона в журнале — сохранит его исходную задачу.</span>'}</div>`, null, null, { width: "560px" });
    ov.querySelectorAll("[data-tpl-go]").forEach((б) => б.onclick = () => {
      const ш = шаблоны.все()[+б.dataset.tplGo]; if (!ш) return;
      ov.close();
      const inp = $("inp");
      inp.value = String(ш["задача"] || "");
      renderAgentSuggest(inp.value);
      remember(LS_DRAFT, inp.value);
      inp.focus();
    });
    ov.querySelectorAll("[data-tpl-del]").forEach((б) => б.onclick = () => {
      шаблоны.убрать(+б.dataset.tplDel);
      ov.close();
      openМоиШаблоны();
    });
  }

  function openSchedules() {
    const rows = schedules.map((s) => `<div class="hitl-row" style="background:var(--field)"><span style="font-size:15px">🔁</span><span style="flex:1;min-width:0;display:flex;flex-direction:column;gap:2px"><span style="font-size:12.5px;font-weight:600">${esc(s.agent)}</span><span style="font-size:11.5px;color:var(--ink-3)">${esc(s.cron)}${s.tz ? " · " + esc(s.tz) : ""} · ${DELIVER_LABEL[s.deliver] || esc(s.deliver)}${s.enabled === false ? " · выключено" : ""}${s.last_run && s.last_run.at ? ` · последний фаер: ${esc(String(s.last_run.at).slice(0, 16).replace("T", " "))}${s.last_run.status ? " · " + (FIRE_STATUS[s.last_run.status] || esc(s.last_run.status)) : ""}${s.last_run.findings != null ? " (" + s.last_run.findings + " нах.)" : ""}` : ""}</span></span>
      <button type="button" class="ico danger schDel" data-a="${esc(s.agent_id)}" data-t="${esc(s.trigger_id)}" data-n="${esc(s.agent)}" title="Убрать расписание" aria-label="Убрать расписание">${icon("close")}</button></div>`).join("");
    const ov = modal("Мои расписания", `<div style="display:flex;flex-direction:column;gap:6px">${rows || '<span style="font-size:12.5px;color:var(--ink-3)">Расписаний нет. Кнопка «🔁 Сделать регулярной» есть на карточке прогона агента.</span>'}</div>`, null, null, { width: "560px" });
    ov.querySelectorAll(".schDel").forEach((b) => b.onclick = async () => {
      if (!(await confirmDialog({ title: "Убрать расписание?", text: `«${esc(b.dataset.n)}» перестанет запускаться автоматически. Будет создана новая версия агента без триггера.`, okLabel: "Убрать" }))) return;
      try { await api(A_AG + "/trigger/" + encodeURIComponent(b.dataset.a) + "/" + encodeURIComponent(b.dataset.t), { method: "DELETE" }); toast("Расписание убрано", "ok"); } catch (e) { toast(humanError(e), "danger"); }
      ov.close(); await loadSchedules(false);
    });
  }
  function openPipelines() {
    const rows = pipelines.map((p) => `<div class="hitl-row" style="background:var(--field)"><span style="font-size:15px">🔗</span><span style="flex:1;min-width:0;display:flex;flex-direction:column;gap:2px"><span style="font-size:12.5px;font-weight:600">${esc(p.name)}</span><span style="font-size:11.5px;color:var(--ink-3)">${(p.steps || []).map((s) => esc(s.agent_name || agentName(s.agent_id))).join(" → ")}</span></span>
      <button type="button" class="ico go plRun" data-id="${esc(p.id)}" title="Запустить цепочку «${esc(p.name)}»" aria-label="Запустить цепочку ${esc(p.name)}">${icon("play")}</button><button type="button" class="ico danger plDel" data-id="${esc(p.id)}" data-n="${esc(p.name)}" title="Удалить цепочку" aria-label="Удалить цепочку">${icon("close")}</button></div>`).join("");
    const ov = modal("Цепочки агентов", `<div style="font-size:12px;color:var(--ink-2);margin-bottom:4px">Выход одного агента идёт в контекст следующего; последний шаг доставляет результат.</div><div style="display:flex;flex-direction:column;gap:6px">${rows || '<span style="font-size:12.5px;color:var(--ink-3)">Пока нет цепочек — соберите из двух и более агентов.</span>'}</div>`,
      () => { ov.close(); openPipeBuilder(); return false; }, icon("plus") + " Собрать цепочку", { width: "600px", cancelLabel: "Закрыть" });
    // Подбор цепочки ИЗ ГОТОВЫХ АГЕНТОВ остаётся здесь — в инструменте цепочек, где человек этого
    // и ждёт. Из решения по задаче он убран: там работает оркестратор, и два механизма подбора,
    // не знающие друг о друге, расходились (владелец: «это прямо UX-дыра»).
    const sg = document.createElement("button");
    sg.type = "button"; sg.className = "btn sm"; sg.textContent = "✨ Подобрать цепочку по задаче";
    sg.style.cssText = "margin-top:10px";
    sg.onclick = () => { const t = ($("inp").value || "").trim(); if (!t) { toast("Напишите задачу в поле ввода — по ней подберу цепочку", "warn"); return; } ov.close(); suggestChain(t); };
    ov.querySelector("#mBody").appendChild(sg);
    ov.querySelectorAll(".plRun").forEach((b) => b.onclick = () => { ov.close(); runPipeline(b.dataset.id, ($("inp").value || "").trim()); });
    ov.querySelectorAll(".plDel").forEach((b) => b.onclick = async () => {
      if (!(await confirmDialog({ title: "Удалить цепочку?", text: `«${esc(b.dataset.n)}» будет удалена. Прогоны в истории чата останутся.`, okLabel: "Удалить" }))) return;
      try { await api(A_AG + "/pipelines/" + encodeURIComponent(b.dataset.id), { method: "DELETE" }); toast("Цепочка удалена", "ok"); } catch (e) { toast(humanError(e), "danger"); }
      ov.close(); await loadPipelines();
    });
  }
  function openPipeBuilder() {
    let chosen = [];
    const opts = abopAgents.map((a) => `<option value="${esc(a.id)}">${esc(a.name)}${a.family ? " · " + esc(a.family) : ""}</option>`).join("");
    let finalDeliver = "chat";
    const dOpt = (d, label) => `<button type="button" data-d="${d}" class="pld chip${d === finalDeliver ? " on" : ""}" style="flex:1;padding:7px;font-family:var(--ui);font-size:11.5px">${label}</button>`;
    const body = `<input id="plName" placeholder="Название цепочки (напр. Почта → Менеджер)" style="width:100%;margin-bottom:10px" autofocus/>
      <div style="font-size:12px;color:var(--ink-2);margin-bottom:6px">Шаги по порядку — выход агента идёт в контекст следующего:</div>
      <div id="plSteps" style="display:flex;flex-direction:column;gap:6px;margin-bottom:8px"></div>
      <div style="display:flex;gap:8px;margin-bottom:12px"><select id="plPick" style="flex:1">${opts}</select><button type="button" id="plAdd" class="btn">${icon("plus")} Шаг</button></div>
      <div style="font-size:12px;color:var(--ink-2);margin-bottom:6px">Куда результат цепочки (последний шаг):</div>
      <div id="plDeliver" style="display:flex;gap:6px;flex-wrap:wrap">${dOpt("chat", "💬 В чат")}${dOpt("email", "✉ Почта")}${dOpt("redmine", "🎫 Redmine")}${dOpt("bookstack", "📚 BookStack")}</div>
      <div style="font-size:11.5px;color:var(--ink-3);margin-top:8px">Ничего не уходит наружу без вашего подтверждения, если оно включено у агента.</div>`;
    const ov = modal("Собрать цепочку агентов", body, async (b) => {
      const name = (b.querySelector("#plName").value || "").trim();
      if (!name || chosen.length < 2) { toast("Нужно имя и минимум 2 шага", "warn"); return false; }
      const steps = chosen.map((id, i) => ({ agent_id: id, deliver: i < chosen.length - 1 ? "chat" : finalDeliver }));
      await api(A_AG + "/pipelines", { method: "POST", body: JSON.stringify({ name, steps }) }); await loadPipelines(); toast("Цепочка сохранена", "ok");
    }, "Сохранить цепочку", { width: "600px" });
    ov.querySelectorAll(".pld").forEach((b) => b.onclick = () => { finalDeliver = b.dataset.d; ov.querySelectorAll(".pld").forEach((x) => x.classList.toggle("on", x.dataset.d === finalDeliver)); });
    const stepsEl = ov.querySelector("#plSteps");
    const drawSteps = () => { stepsEl.innerHTML = chosen.map((id, i) => `<div style="display:flex;align-items:center;gap:8px;font-size:12px;padding:6px 9px;border-radius:9px;background:var(--field);border:1px solid var(--line)"><span style="color:var(--ink-3)">${i + 1}.</span><span style="flex:1">${esc(agentName(id))}</span><button type="button" data-i="${i}" class="ico ghost plX" title="Убрать шаг из цепочки" aria-label="Убрать шаг" style="width:26px;height:26px">${icon("close")}</button></div>`).join("") || `<span style="font-size:11.5px;color:var(--ink-3)">Добавьте шаги ниже.</span>`; stepsEl.querySelectorAll(".plX").forEach((x) => x.onclick = () => { chosen.splice(+x.dataset.i, 1); drawSteps(); }); };
    ov.querySelector("#plAdd").onclick = () => { const v = ov.querySelector("#plPick").value; if (v) { chosen.push(v); drawSteps(); } };
    drawSteps();
  }
  async function runPipeline(pid, task) {
    if (busy) { toast("Дождитесь завершения текущего ответа", "warn"); return; }
    const p = pipelines.find((x) => x.id === pid) || {};
    await ensureThread(task ? task.slice(0, 50) : `Цепочка «${p.name || pid}»`);
    if (task) messages.push({ role: "user", content: `🔗 запустить цепочку «${p.name || pid}»: ${task}`, meta: {} });
    const run = { role: "assistant", content: "", meta: { _rerun: { pid, task: task || "" } } }; messages.push(run); render(); scrollDown(true);
    const bubs = $("col").querySelectorAll(".bub"); const el = bubs[bubs.length - 1];
    if (el) el.innerHTML = `<span style="display:inline-flex;gap:12px;align-items:center">${mascot("thinking", 26)}<span style="color:var(--ink-2)">цепочка «${esc(p.name || pid)}» работает… шагов: ${(p.steps || []).length}</span></span>`;
    setBusy(true, "цепочка");
    try {
      // через очередь ABOP: 202 job_id → поллинг; между шагами цепочка может ждать вашего «да» (awaiting_hitl)
      let r = await api(A_AG + "/pipelines/" + encodeURIComponent(pid) + "/run", { method: "POST", body: JSON.stringify({ context: task || "" }) });
      if (r && r.job_id && !r.done) {
        curJob = { id: r.job_id, agent: pid }; setBusy(true, "цепочка");
        const jobId = r.job_id, t0 = Date.now(); let fin = null, _cmiss = 0;
        const stat = (txt) => { if (el && el.isConnected) el.innerHTML = `<span style="display:inline-flex;gap:12px;align-items:center">${mascot("thinking", 26)}<span style="color:var(--ink-2)">${txt}</span></span>`; };
        while (Date.now() - t0 < 30 * 60 * 1000) {
          await new Promise((ok) => setTimeout(ok, 3000));
          if (!root.isConnected) return;
          let j;
          try { j = await api(A_AG + "/jobs/" + encodeURIComponent(jobId)); _cmiss = 0; }
          catch (e) { _cmiss++; stat(`сервер не отвечает ${_cmiss * 3} с — цепочка идёт на сервере, результат догоним`); continue; }
          const pr = j.progress || {}; const sec = Math.round((Date.now() - t0) / 1000);
          if (j.status === "done" || j.status === "failed" || j.status === "cancelled") { fin = j; break; }
          if (j.status === "awaiting_hitl") { stat(`цепочка «${esc(p.name || pid)}» ждёт вашего подтверждения после шага ${pr.steps_done || "?"} из ${pr.steps_total || "?"} — панель «Требуют подтверждения»`); loadHitlQueue(); }
          else if (j.status === "queued") stat(`цепочка «${esc(p.name || pid)}» в очереди · впереди ${Math.max(0, (j.position || 1) - 1)} · ${sec} с`);
          else stat(`цепочка «${esc(p.name || pid)}» · шаг ${(pr.steps_done || 0) + 1} из ${pr.steps_total || (p.steps || []).length} · ${sec} с`);
        }
        curJob = null;
        // Прогон кончился, пока окно могло быть закрыто: извещаем ОС. Ключ по заданию — чтобы
        // повторный доклад того же прогона не показал второе окно.
        if (fin) {
          const ок = fin.status === "done";
          ctx.notify?.({
            title: ок ? `Готово: ${p.name || pid}` : `Не вышло: ${p.name || pid}`,
            body: ок ? "Результат в чате." : (fin.error || "цепочка не выполнена"),
            куда: "chat", ключ: "job:" + jobId,
          });
        }
        if (!fin) throw new Error("цепочка не завершилась за 30 минут — результат появится в карточке прогона в этом чате");
        if (fin.status !== "done") throw new Error(fin.status === "cancelled" ? "цепочка отменена" : (fin.error || "цепочка не выполнена"));
        r = { steps: fin.steps || [] };
      }
      const steps = (r && r.steps) || [];
      messages.pop();
      await note(`цепочка «${p.name || pid}» выполнена`, { pipeline_result: { pid, name: p.name || pid, task: task || "", steps } });
      const waits = steps.some((s) => (s.delivery || []).some((d) => d.mode === "awaiting_hitl"));
      toast(waits ? "Цепочка выполнена — есть действия на ваше подтверждение" : "Цепочка выполнена", waits ? "warn" : "ok");
    } catch (e) { run.content = "Сбой цепочки: " + humanError(e); run.meta = { _rerun: { pid, task: task || "" }, notice: { icon: "⚠" } }; toast(humanError(e), "danger"); }
    curJob = null; setBusy(false);
    render(); scrollDown(true); loadQuota(); loadThreads(); loadHitlQueue();
  }

  // #5 авто-цепочка: семантика + LLM собирают цепочку под задачу → карточка «собрать и запустить».
  // Подбор цепочки занимает до полутора минут: на это время ввод блокируется, иначе второе
  // сообщение снималось из ленты вместе со служебным и человек терял свой текст.
  async function suggestChain(task) {
    if (!task) return;
    await ensureThread(task.slice(0, 50));
    const run = { role: "assistant", content: "", meta: {} }; messages.push(run); render(); scrollDown(true);
    const bubs = $("col").querySelectorAll(".bub"); const el = bubs[bubs.length - 1];
    if (el) el.innerHTML = `<span style="display:inline-flex;gap:12px;align-items:center">${mascot("thinking", 26)}<span style="color:var(--ink-2)">подбираю цепочку под задачу…</span></span>`;
    setBusy(true);
    let r = null; try { r = await api(A_AG + "/pipelines/suggest", { method: "POST", body: JSON.stringify({ q: task }) }); } catch (e) { toast(humanError(e), "danger"); }
    setBusy(false);
    const _i = messages.indexOf(run); if (_i >= 0) messages.splice(_i, 1);   // снимаем именно служебное сообщение
    const steps = (r && r.steps) || [];
    if (steps.length < 2) { await note("Под эту задачу цепочка не нужна — хватит одного агента (кнопки выше).", { notice: { icon: "💡" } }); render(); return; }
    await note("предложена цепочка", { chain_suggest: { steps, name: (r && r.name) || "Авто-цепочка", deliver: (r && r.deliver) || "chat", reason: (r && r.reason) || "", task,
      stages: (r && r.stages) || [], confidence: (r && r.confidence), low: !!(r && r.low_confidence), warning: (r && r.warning) || "", reranked: !!(r && r.reranked) } });
    render(); scrollDown(true);
  }
  function chainSuggestHTML(cs) {
    const i = messages.findIndex((m) => m.meta && m.meta.chain_suggest === cs);
    const stages = cs.stages || [];
    const rows = cs.steps.map((st, n) => {
      const stage = stages[n] || {};
      return `<div class="drow">
        <span class="drow-num">${n + 1}</span>
        <span class="drow-main">
          <span class="drow-name">${esc(st.agent_name || agentName(st.agent_id))}</span>
          <span class="drow-sub">${esc(stage.kind || "шаг")}${stage.text ? " · «" + esc(String(stage.text).slice(0, 64)) + "»" : ""}</span>
        </span>
        ${stage.score != null ? meterHTML(stage.score, { short: true }) : ""}</div>`;
    }).join("");
    return `<div class="dcard">
      <div class="dcard-top"><span class="dcard-kicker">цепочка из ${cs.steps.length} шагов</span>${cardCloseHTML(i, "сборка цепочки")}</div>
      ${cs.task ? `<div class="dcard-quote">${esc(String(cs.task).slice(0, 200))}</div>` : ""}
      <div class="dcard-title">${esc(cs.steps.map((st) => st.agent_name || agentName(st.agent_id)).join(" → "))}</div>
      <div class="dcard-body">${rows}</div>
      ${cs.confidence != null ? `<div class="dcard-why">${meterHTML(cs.confidence)}${cs.reranked ? `<span>уточнено моделью</span>` : ""}<span>результат → ${esc(DELIVER_LABEL[cs.deliver] || cs.deliver)}</span></div>` : ""}
      ${cs.warning ? `<div class="dcard-warn">${esc(cs.warning)}</div>` : ""}
      ${cs.reason ? `<div class="dcard-note">${esc(cs.reason)}</div>` : ""}
      ${chainEditHTML(cs, i)}
      <div class="dcard-acts"><button type="button" class="btn primary chainRun" data-i="${i}">Собрать и запустить</button>
        <button type="button" class="btn sm cardNo" data-i="${i}">Не запускать</button></div></div>`;
  }

  function chainEditHTML(cs, i) {
    const opts = (id) => abopAgents.map((a) => `<option value="${esc(a.id)}"${String(a.id) === String(id) ? " selected" : ""}>${esc(a.name)}</option>`).join("");
    const rows = cs.steps.map((st, n) => `<div style="display:flex;gap:7px;align-items:center">
        <span style="font-family:var(--mono);font-size:11px;color:var(--ink-3);min-width:14px">${n + 1}.</span>
        <select class="chStep" data-i="${i}" data-n="${n}" style="flex:1;min-width:0;padding:5px 8px;border-radius:8px;border:1px solid var(--line-field);background:var(--field);color:var(--ink);font-size:12px">${opts(st.agent_id)}</select>
        <button type="button" class="ico ghost chDel" data-i="${i}" data-n="${n}" title="Убрать шаг" aria-label="Убрать шаг ${n + 1}" style="width:24px;height:24px;font-size:11px"${cs.steps.length < 2 ? " disabled" : ""}>${icon("close")}</button>
      </div>`).join("");
    return `<details style="border:1px solid var(--line);border-radius:10px;padding:8px 10px">
      <summary style="font-size:11.5px;color:var(--ink-2);cursor:pointer">Поправить цепочку</summary>
      <div style="display:flex;flex-direction:column;gap:6px;margin-top:8px">${rows}</div></details>`;
  }
  async function saveAndRunChain(cs) {
    const steps = cs.steps.map((s, i) => ({ agent_id: s.agent_id, deliver: i < cs.steps.length - 1 ? "chat" : cs.deliver }));
    let saved = null;
    try { saved = await api(A_AG + "/pipelines", { method: "POST", body: JSON.stringify({ name: cs.name, steps }) }); } catch (e) { toast(humanError(e), "danger"); }
    await loadPipelines();
    const pid = (saved && (saved.id || (saved.pipeline && saved.pipeline.id))) || (pipelines.find((p) => p.name === cs.name) || {}).id;
    if (pid) runPipeline(pid, cs.task);
    else { await note("Не удалось сохранить цепочку — попробуйте собрать вручную («🔗 Цепочки» под полем ввода).", { notice: { icon: "⚠" } }); render(); }
  }

  // прогресс прогона (очередь → статус задания): фаза + навыки «3/7 · сейчас: audit1c-explain (42 с)»
  // Что навык СКАЗАЛ, первой строкой — прямо в ленте ожидания. Прогон молчал по 40–60 секунд на
  // шаг: человек видел «агент работает» и не знал, движется ли дело.
  function skillSaid(pr) {
    const sk = (pr || {}).skills || {};
    const готовые = Object.entries(sk).filter(([, v]) => (v || {}).said);
    if (!готовые.length) return "";
    const [sid, v] = готовые[готовые.length - 1];
    return `${skillName(sid) || sid}: ${String(v.said).slice(0, 110)}`;
  }
  function progressText(pr) {
    if (!pr) return "работает";
    const sk = pr.skills || {}; const ids = Object.keys(sk);
    const done = ids.filter((k) => ["done", "error", "skipped"].includes(sk[k].state)).length;
    const skipped = ids.filter((k) => sk[k].state === "skipped").length;
    const now = ids.filter((k) => sk[k].state === "running");
    const tot = pr.total || ids.length;
    let t = esc(pr.phase || "работает");
    if (tot) t += ` · навыки ${done}/${tot}`;
    if (now.length) t += ` · сейчас: ${now.map((x) => esc(skillName(x))).join(", ")}`;
    if (skipped) t += ` · пропущено: ${skipped}`;
    return t;
  }

  // ── HITL: очередь над композером + карточки прогонов. Превью → решение строго по hitl_id (D-C3) ──
  // Очередь нельзя молча обнулять: «ничего не ждёт подтверждения» вместо реально висящих
  // писем и задач - самая дорогая ложь в приложении. При сбое показываем это прямо.
  let hitlError = "";
  // Очередь режется по рабочему месту (ADR-99): админ видит все семьи, и полэкрана чужих
  // цепочек — шум, а не помощь (просьба владельца 02.12). Фильтр НЕ прячет работу: «все отделы»
  // возвращает полный список, а смена места в шапке меняет срез.
  let hitlAllDepts = false;
  // Полоса свёрнута до ОДНОЙ строки (репорт 02.12: оранжевая полоса не должна отжимать
  // разговор). Список — по кнопке раскрытия; решения — и по одному, и сразу всем.
  let hitlOpen = false;
  async function loadHitlQueue() {
    try { const q = await api(A_AG + "/hitl"); hitlQueue = Array.isArray(q) ? q : []; hitlError = ""; }
    catch (e) { hitlError = humanError(e); }
    renderHitlBar();
  }
  function renderHitlBar() {
    const bar = $("hitlBar"); if (!bar) return;
    const место = (ctx.отдел_места ? ctx.отдел_места() : "") || "";
    const видно = (!место || hitlAllDepts) ? hitlQueue
      : hitlQueue.filter((h) => String(h.family || "") === место);
    const скрыто = hitlQueue.length - видно.length;
    if (ctx.setHitlCount) ctx.setHitlCount(hitlError ? 0 : видно.length);   // видно из любого раздела
    if (hitlError) {
      bar.innerHTML = `<div class="hitl-row" style="justify-content:space-between"><span style="font-size:12px;color:var(--danger-ink)">Очередь подтверждений не загрузилась: ${esc(hitlError)}</span><button type="button" class="btn sm hqRetry">Повторить</button></div>`;
      const rb = bar.querySelector(".hqRetry"); if (rb) rb.onclick = () => loadHitlQueue();
      return;
    }
    if (!hitlQueue.length) { bar.innerHTML = ""; return; }
    const клавишаОтдела = (метка, все) => `<button type="button" id="${все ? "hqDeptAll" : "hqDeptMine"}" class="btn sm">${метка}</button>`;
    const фильтрАктивен = !!место && !hitlAllDepts;
    const отделКнопка = фильтрАктивен && скрыто
      ? клавишаОтдела(`все отделы · ${hitlQueue.length}`, true)
      : (hitlAllDepts && место ? клавишаОтдела(`только отдел «${esc(место)}»`, false) : "");
    if (!видно.length) {
      bar.innerHTML = `<div class="hitl-panel"><div class="hitl-head">🛡 Отдел «${esc(место)}»: ваших подтверждений нет${скрыто ? ` · чужих отделов ${скрыто}` : ""}
        <span class="hitl-tools">${отделКнопка}</span></div></div>`;
      const да = bar.querySelector("#hqDeptAll"); if (да) да.onclick = () => { hitlAllDepts = true; renderHitlBar(); };
      const нет = bar.querySelector("#hqDeptMine"); if (нет) нет.onclick = () => { hitlAllDepts = false; renderHitlBar(); };
      return;
    }
    const rows = видно.map((h) => `<div class="hitl-row">
      <span style="font-size:15px;flex:none" aria-hidden="true">${CH_ICON(h.channel)}</span>
      <span style="flex:1;min-width:0;display:flex;flex-direction:column;gap:2px">
        <span style="font-size:12.5px;font-weight:600;color:var(--ink);overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(h.title || h.channel || "Внешнее действие")}</span>
        <span style="font-size:11px;color:var(--ink-3);overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(agentName(h.agent_id, h.agent_id))} · ${esc(h.channel || "")}${h.to_addr ? " → " + esc(h.to_addr) : ""}</span></span>
      ${ctx.canApprove === false
        ? `<span style="font-size:11px;color:var(--ink-3)" title="Подтверждать внешние действия может сотрудник с правами менеджера">только просмотр</span><button type="button" class="btn sm hqView" data-id="${esc(h.id)}">Посмотреть</button>`
        : `<button type="button" class="btn sm ok hqOk" data-id="${esc(h.id)}">Посмотреть и подтвердить</button>`}
      <button type="button" class="ico hqNo" data-id="${esc(h.id)}" title="Отклонить" aria-label="Отклонить">${icon("close")}</button></div>`).join("");
    // Свёрнутая полоса — ровно одна строка: счётчик, отдел, «подтвердить все», «отменить все»
    // и раскрытие списка. Развёрнутая — та же голова плюс список с прокруткой.
    bar.innerHTML = `<div class="hitl-panel">
      <div class="hitl-head">🛡 Требуют подтверждения · <b>${видно.length}</b>${фильтрАктивен ? ` · отдел «${esc(место)}»` : ""}
        <span class="hitl-tools">${отделКнопка}${ctx.canApprove === false ? "" :
          `${видно.length > 1 ? `<button type="button" id="hqAllOk" class="btn sm">Подтвердить все…</button><button type="button" id="hqAllNo" class="btn sm">Отменить все…</button>` : ""}`}<button type="button" id="hqFold" class="btn sm" title="${hitlOpen ? "Свернуть до одной строки" : "Показать список"}" aria-label="${hitlOpen ? "Свернуть очередь" : "Развернуть очередь"}">${hitlOpen ? "▴" : "▾"} ${hitlOpen ? "свернуть" : "раскрыть"}</button></span></div>
      ${hitlOpen ? `<div style="display:flex;flex-direction:column;gap:6px;max-height:236px;overflow-y:auto">${rows}</div>` : ""}</div>`;
    const да = bar.querySelector("#hqDeptAll"); if (да) да.onclick = () => { hitlAllDepts = true; renderHitlBar(); };
    const нет = bar.querySelector("#hqDeptMine"); if (нет) нет.onclick = () => { hitlAllDepts = false; renderHitlBar(); };
    const fold = bar.querySelector("#hqFold"); if (fold) fold.onclick = () => { hitlOpen = !hitlOpen; renderHitlBar(); };
    bar.querySelectorAll(".hqOk").forEach((b) => b.onclick = () => previewAndDecide([b.dataset.id], b));
    bar.querySelectorAll(".hqView").forEach((b) => b.onclick = () => previewOnly(b.dataset.id));
    bar.querySelectorAll(".hqNo").forEach((b) => b.onclick = () => decideHitl([b.dataset.id], "reject", b));
    const all = bar.querySelector("#hqAllOk"); if (all) all.onclick = async () => {
      const list = видно.map((h) => `• ${CH_ICON(h.channel)} ${esc(h.title || h.channel)}${h.to_addr ? " → " + esc(h.to_addr) : ""}`).join("<br>");
      if (await confirmDialog({ title: `Подтвердить все действия (${видно.length})?`, kicker: "действия наружу", text: `Отправятся наружу без просмотра каждого:<br><br>${list}`, okLabel: "Подтвердить все", danger: false })) decideHitl(видно.map((h) => h.id), "approve", all);
    };
    const none = bar.querySelector("#hqAllNo"); if (none) none.onclick = async () => {
      if (await confirmDialog({ title: `Отменить все действия (${видно.length})?`, kicker: "действия наружу", text: `Все заявки очереди будут отклонены — агенты получат отказ и пойдут пересматривать шаг.`, okLabel: "Отменить все" })) decideHitl(видно.map((h) => h.id), "reject", none);
    };
  }
  async function previewOnly(id) {
    let it = null;
    try { it = await api(A_AG + "/hitl/" + encodeURIComponent(id)); } catch (e) { toast(humanError(e), "danger"); return; }
    const rows = [["Агент", it.agent_name || agentName(it.agent_id, it.agent_id)], ["Канал", it.channel || ""], ["Адресат", it.to || "—"]]
      .concat((it.command_fields || []).map(([k, v]) => [String(k), String(v)]));
    modal(it.title || "Внешнее действие",
      `<div style="display:grid;grid-template-columns:auto 1fr;gap:6px 14px;font-size:12.5px;margin-bottom:10px">`
      + rows.map(([k, v]) => `<div style="color:var(--ink-3)">${esc(k)}</div><div>${esc(v)}</div>`).join("") + `</div>`
      + `<div style="font-size:12.5px;white-space:pre-wrap;max-height:46vh;overflow:auto">${esc(it.body || "Содержимое не приложено.")}</div>`
      + `<div style="margin-top:10px;font-size:12px;color:var(--ink-3)">Подтвердить это действие может сотрудник с правами менеджера.</div>`,
      null, "", { kicker: "просмотр", width: "680px" });
  }
  async function previewAndDecide(ids, btn) {
    const id = ids[0];
    let it = null, legacy = false;
    try { it = await api(A_AG + "/hitl/" + encodeURIComponent(id)); }
    catch (e) {
      // старый сайдкар (≤ 1.0.5) не умеет превью — подтверждаем по данным очереди, честно предупредив
      const q = hitlQueue.find((h) => h.id === id);
      if ((e.status === 404 || e.status === 405) && q) { it = { ...q, to: q.to_addr }; legacy = true; }
      else { toast(humanError(e), "danger"); return; }
    }
    if (!it || it.ok === false) { toast("Заявка уже обработана или недоступна", "warn"); loadHitlQueue(); return; }
    if (legacy) it.body = "Предпросмотр содержимого недоступен в этой версии ABOP Desktop — обновите приложение. Подтверждение отправит отчёт агента в указанный канал.";
    const fields = [["Агент", it.agent_name || agentName(it.agent_id, it.agent_id)],
                    ["Канал", it.channel || "—", CH_NAME(it.channel)], ["Адресат", it.to || "—"]];
    if (it.kind === "command") {
      fields[1] = ["Действие", `${it.system || ""} · ${it.type || ""}`];
      fields[2] = ["Куда", it.to || it.system || "—"];
      if (it.source && it.source.skill) fields.push(["Навык", skillName(it.source.skill) + (it.source.item ? " · " + it.source.item : "")]);
      // поля самой команды: что именно создастся в системе
      (it.command_fields || []).forEach(([k, v]) => fields.push([String(k), String(v)]));
    }
    if (it.subject) fields.push(["Тема", it.subject]);
    if (it.format && it.kind !== "command") fields.push(["Формат", it.format]);
    // Укороченный предпросмотр ОБЪЯВЛЕН. Молчание читалось бы как «это всё письмо», и человек
    // подтверждал бы то, чего не видел целиком.
    if (it.html_обрезан) fields.push(["Предпросмотр", it.html_почему || "показано начало документа"]);
    const ok = await ctx.gate({ title: it.title || "Внешнее действие", kicker: "требуется ваше решение", fields, html: it.html ? sanitize(it.html) : "", body: it.html ? "" : (it.body || "Содержимое не приложено."), allowLabel: "Подтвердить", denyLabel: "Отклонить", note: it.kind === "command" ? "Действие выполнится в вашей системе. Ссылка на созданный объект вернётся в карточку прогона." : "Отправится только после вашего подтверждения. Персональные данные замаскированы." });
    let reason = "";
    if (!ok) {
      // причина отклонения поддержана сервером и пишется в журнал — спрашиваем её, но не требуем
      reason = await askReason(it.title || "Внешнее действие");
      if (reason === null) return;             // передумал отклонять
    }
    await decideHitl(ids, ok ? "approve" : "reject", btn, reason);
  }
  function askReason(title) {
    return new Promise((resolve) => {
      let done = false;
      const ov = modal("Почему отклоняете?", `<div style="font-size:12.5px;color:var(--ink-2);line-height:1.55;margin-bottom:10px">«${esc(title)}» не уйдёт. Причина попадёт в журнал и поможет автору агента.</div>
        <input id="hrReason" placeholder="Например: неверный адресат" style="width:100%;padding:9px 11px;border-radius:10px;border:1px solid var(--line-field);background:var(--field);color:var(--ink);font-size:13px"/>`,
        () => { done = true; resolve(String((document.getElementById("hrReason") || {}).value || "").trim()); },
        "Отклонить", { danger: true, kicker: "решение", onClose: (v) => { if (v !== true && !done) resolve(null); } });
      setTimeout(() => { const i = document.getElementById("hrReason"); if (i) { i.focus(); i.onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); const b = ov.querySelector("#mOk"); if (b) b.click(); } }; } }, 30);
    });
  }
  const sanitize = (html) => ctx.sanitizeHtml(html);   // общий санитайзер ядра (был свой, см. core/app.js)
  async function decideHitl(ids, decision, btn, reason) {
    if (btn) { btn.disabled = true; btn.textContent = "…"; }
    let n = 0, last = "", err = "";
    const commands = [];
    for (const id of ids) {
      try { const r = await api(A_AG + "/hitl/" + encodeURIComponent(id) + "/approve", { method: "POST", body: JSON.stringify(reason ? { decision, reason } : { decision }) }); n++; const rr = (r && r.result) || r || {}; const d = rr.delivery; if (d) last = d; if (decision === "approve" && rr.command_id) commands.push(id); }
      catch (e) { err = humanError(e); }
    }
    if (commands.length) watchCommandResults(commands);
    if (n) toast(decision === "approve" ? `✓ Подтверждено: ${n}${last ? " · " + String(last).slice(0, 80) : ""}` : `⃠ Отклонено: ${n}`, decision === "approve" ? "ok" : "");
    if (err) toast(err, "danger");
    // отметить карточки прогонов в чате
    messages.forEach((m) => {
      const ra = m.meta && m.meta.run_agent;
      if (ra && (ra.delivery || []).some((d) => ids.includes(d.hitl_id))) {
        ra.hitl_done = decision; ra.hitl_result = last;
        saveRunMeta(m, { hitl_done: decision, hitl_result: last });
      }
    });
    render(); await loadHitlQueue();
  }
  // Карточка прогона живёт в истории чата: решения и результаты команд дописываем в неё,
  // иначе после переоткрытия чата всё выглядит так, будто ничего не подтверждали.
  async function saveRunMeta(m, patch) {
    if (!cur || !m || !m.id) return;
    try { await api(M + "/threads/" + cur.id + "/messages/" + m.id + "/meta", { method: "PATCH", body: JSON.stringify({ meta: { run_agent: patch } }) }); }
    catch { /* история не обновилась — на экране решение уже отражено */ }
  }

  // результат коннектора по команде: опрашиваем заявку до 90 с (command.done/failed приходит из шины)
  async function watchCommandResults(ids) {
    const started = Date.now();
    const pending = new Set(ids);
    while (pending.size && Date.now() - started < 90000) {
      await new Promise((r) => setTimeout(r, 4000));
      for (const id of Array.from(pending)) {
        let it = null; try { it = await api(A_AG + "/hitl/" + encodeURIComponent(id)); } catch { continue; }
        if (!it || !it.result_state) continue;
        pending.delete(id);
        const res = it.result || {};
        const ok = it.result_state === "done";
        const ref = res.url || (res.issue_id ? "#" + res.issue_id : "") || (res.page_id ? "стр. " + res.page_id : "") || "";
        const text = ok ? `✓ выполнено${ref ? ": " + ref : ""}` : `✗ ошибка коннектора: ${String(res.error || "").slice(0, 120)}`;
        messages.forEach((m) => {
          const ra = m.meta && m.meta.run_agent;
          if (ra && (ra.delivery || []).some((d) => d.hitl_id === id)) {
            ra.cmd_results = ra.cmd_results || {};
            ra.cmd_results[id] = { ok, text, url: res.url || "" };
            saveRunMeta(m, { cmd_results: ra.cmd_results });   // номер задачи переживает перезапуск
          }
        });
        toast(text, ok ? "ok" : "danger");
        render();
      }
    }
    // Ожидание кончилось, а ответа нет: раньше на этом месте наступала тишина и человек не знал,
    // выполнилась команда или нет. Говорим прямо и оставляем след в карточке.
    if (pending.size) {
      const text = "⏳ система пока не ответила — проверьте результат в самой системе или в разделе «Прогоны»";
      pending.forEach((id) => {
        messages.forEach((m) => {
          const ra = m.meta && m.meta.run_agent;
          if (ra && (ra.delivery || []).some((d) => d.hitl_id === id)) {
            ra.cmd_results = ra.cmd_results || {};
            ra.cmd_results[id] = { ok: false, text, url: "" };
            saveRunMeta(m, { cmd_results: ra.cmd_results });
          }
        });
      });
      toast(`Ответ системы не пришёл за полторы минуты: ${pending.size}. Команда могла выполниться — проверьте в системе.`, "warn", { ttl: 8000 });
      render();
    }
  }
  async function decideDelivery(btn, decision) {
    const wrap = btn.closest("[data-hitl]");
    const ids = ((wrap && wrap.getAttribute("data-hitl")) || "").split(",").filter(Boolean);
    if (!ids.length) { toast("Заявка без идентификатора — подтвердите её в панели «Требуют подтверждения» над полем ввода", "warn"); loadHitlQueue(); return; }
    if (decision === "approve") previewAndDecide(ids, btn); else decideHitl(ids, "reject", btn);
  }

  // ── композер: профиль/навыки/инструменты ──
  function renderTools() {
    const prof = cur ? cur.profile : pendingProfile, sk = cur ? cur.skills : pendingSkills;
    const profSel = `<select id="prof" title="Профиль ответа" aria-label="Профиль ответа" style="padding:6px 10px;border-radius:9999px;color:var(--ink-2);font-size:11.5px">${PROFILES.map(([v, l]) => `<option value="${v}"${prof === v ? " selected" : ""}>${l}</option>`).join("")}</select>`;
    const onChips = sk.map((sid) => { const s = skills.find((x) => x.id === sid) || { id: sid }; return `<button type="button" class="skc chip on" data-id="${esc(sid)}" title="${esc(s.hint || "")} · снять" style="padding:6px 11px;font-family:var(--ui);font-size:11.5px;font-weight:600;display:inline-flex;align-items:center;gap:6px">${esc(s.title || sid)}${icon("close", "sm")}</button>`; }).join("");
    const moreBtn = `<button type="button" id="skMore" title="Каталог навыков" style="display:inline-flex;align-items:center;gap:6px;padding:6px 11px;border:1px dashed var(--line-2);border-radius:9999px;background:transparent;color:var(--ink-2);font-size:11.5px;font-weight:600">${icon("plus", "sm")}навыки</button>`;
    const ic = (id, зн, ti) => `<button type="button" id="${id}" class="ico" title="${ti}" aria-label="${ti}">${icon(зн, "lg")}</button>`;
    $("tools").innerHTML = profSel + onChips + moreBtn + `<span id="agentSug" style="display:flex;gap:6px;flex-wrap:wrap"></span>` + `<span style="margin-left:auto;display:flex;align-items:center;gap:6px">${ic("tRag", "clip", "Прикрепить файлы")}${ic("tAgents", "agents", "Агенты ABOP")}${ic("tExport", "export", "Экспорт чата")}</span><input type="file" id="fileIn" accept=".txt,.md,.csv,.json,.pdf,.docx,.xlsx" multiple style="display:none"/>`;
    $("prof").onchange = async (e) => { if (cur) { cur.profile = e.target.value; await saveThread(cur); renderThreads(); } else pendingProfile = e.target.value; };
    $("tools").querySelectorAll(".skc").forEach((c) => c.onclick = async () => { const arr = cur ? cur.skills : pendingSkills; const i = arr.indexOf(c.dataset.id); if (i >= 0) arr.splice(i, 1); if (cur) await saveThread(cur); renderTools(); });
    $("skMore").onclick = openSkillPicker;
    $("tRag").onclick = () => $("fileIn").click();
    $("fileIn").onchange = (e) => { stageFiles([...e.target.files]); e.target.value = ""; };
    const ab = $("attBtn"); if (ab) ab.onclick = () => { const fi = $("fileIn"); if (fi) fi.click(); };
    $("tAgents").onclick = () => openAgents("agents");
    $("tExport").onclick = openExport;
    renderAgentSuggest($("inp") ? $("inp").value : "");
  }
  function openSkillPicker() {
    const sk = cur ? cur.skills : pendingSkills;
    const rows = skills.map((s) => { const on = sk.includes(s.id); return `<label style="display:flex;align-items:flex-start;gap:9px;padding:7px 9px;border-radius:9px;border:1px solid ${on ? "var(--accent)" : "var(--line)"};background:${on ? "var(--accent-bg)" : "var(--field)"};cursor:pointer;margin:4px 0">
      <input type="checkbox" class="skp" value="${esc(s.id)}" ${on ? "checked" : ""} style="accent-color:var(--accent);margin-top:2px"/>
      <span style="display:flex;flex-direction:column;gap:2px;min-width:0"><span style="font-size:12.5px;font-weight:600">${esc(s.title || s.id)}</span><span style="font-size:11px;color:var(--ink-3)">${esc(s.hint || "")}</span></span></label>`; }).join("");
    const ov = modal(`Каталог навыков · ${skills.length}`, `<input id="skSearch" placeholder="Поиск навыка…" style="width:100%;margin-bottom:8px" autofocus/><div id="skList" style="max-height:52vh;overflow:auto">${rows || '<span class="faint">Каталог навыков пуст или недоступен.</span>'}</div>`,
      async (b) => { const v = [...b.querySelectorAll(".skp:checked")].map((x) => x.value); if (cur) { cur.skills = v; await saveThread(cur); } else pendingSkills = v; renderTools(); }, "Применить");
    const srch = ov.querySelector("#skSearch");
    srch.oninput = () => { const q = srch.value.toLowerCase(); ov.querySelectorAll("#skList label").forEach((l) => { l.style.display = l.textContent.toLowerCase().includes(q) ? "" : "none"; }); };
  }
  // авто-подсказка агентов по тексту задачи (семантика через /match) → зелёные хештеги
  let _sugTimer = null, _sugSeq = 0, _pasteBefore = "";
  async function renderAgentSuggest(text) {
    const box = $("agentSug"); if (!box) return;
    const t = (text || "").trim();
    if (t.length < 5) { box.innerHTML = ""; return; }
    const seq = ++_sugSeq;
    let matched = [];
    try { const r = await api(M + "/match", { method: "POST", body: JSON.stringify({ q: задачаСВложениями(t) }) }); matched = ((r && r.matches) || []).filter((m) => (m.score || 0) >= 0.3).slice(0, 3); } catch { /* подсказка не критична */ }
    if (seq !== _sugSeq || !box.isConnected) return;
    box.innerHTML = matched.map((a) => `<button type="button" class="agSug chip" data-id="${esc(a.id)}" data-name="${esc(a.name)}" title="Запустить агента «${esc(a.name)}» по этой задаче (совпадение ${Math.round((a.score || 0) * 100)}%)" style="padding:6px 11px;border-color:var(--ok-line);background:var(--ok-bg);color:var(--ok-ink);font-family:var(--ui);font-size:11.5px;font-weight:600">${icon("play")} #${esc(a.name)}</button>`).join("");
    box.querySelectorAll(".agSug").forEach((b) => b.onclick = () => runAbopAgentDeliver(b.dataset.id, b.dataset.name || b.dataset.id, $("inp").value.trim(), ""));
  }

  const BINARY_RE = /\.(pdf|docx|xlsx)$/i;
  function _b64(buf) { let s = ""; const b = new Uint8Array(buf); for (let i = 0; i < b.length; i++) s += String.fromCharCode(b[i]); return btoa(s); }
  // ── черновик вложений: чипы у строки ввода, отправка уносит их в контекст ──
  function renderStaged() {
    const box = $("staged"); if (!box) return;
    box.innerHTML = staged.map((f, i) => `<span class="staged-chip" title="${esc(f.name)} · уйдёт в контекст вместе с сообщением">${icon("clip")}<span style="max-width:190px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(f.name)}</span><button type="button" class="stgrm" data-i="${i}" aria-label="Убрать ${esc(f.name)}" title="Убрать из сообщения" style="display:inline-flex;align-items:center;justify-content:center;width:18px;height:18px;border:none;border-radius:9999px;background:var(--hover);color:var(--ink-3)">${icon("close", "sm")}</button></span>`).join("");
    box.querySelectorAll(".stgrm").forEach((b) => b.onclick = () => { staged.splice(+b.dataset.i, 1); renderStaged(); });
  }
  function stageFiles(fs) {
    for (const f of (fs || [])) {
      if (!f || staged.some((x) => x.name === f.name && x.size === f.size)) continue;
      staged.push(f);   // лимита на число файлов нет — человек сам решает, сколько приложить
    }
    renderStaged();
    const t = $("inp"); if (t) t.focus();
  }
  async function flushStaged() {
    // Отправка: сначала все файлы черновика — в контекст, потом текст. Не приложился хоть
    // один — сообщение не уходит: подбор и навыки работали бы без обещанных документов.
    const остаток = [];
    for (const f of [...staged]) {
      if (await attachFile(f)) continue;
      остаток.push(f);
    }
    staged = остаток; renderStaged();
    await loadKb();   // kbFiles кормит подбор (задачаСВложениями) — он обязан увидеть свежие
    return !остаток.length;
  }
  async function attachFile(f) {
    if (!f) return false;
    await ensureThread("Документ: " + f.name.slice(0, 40));
    const wait = { role: "assistant", content: `📎 прикрепляю «${f.name}»…`, meta: {} }; messages.push(wait); render(); scrollDown(true);
    let r;
    try {
      if (BINARY_RE.test(f.name)) { const data_b64 = _b64(await f.arrayBuffer()); r = await api(M + "/threads/" + cur.id + "/attach-file", { method: "POST", body: JSON.stringify({ name: f.name, data_b64 }) }); }
      else { const text = await f.text(); r = await api(M + "/threads/" + cur.id + "/attach", { method: "POST", body: JSON.stringify({ name: f.name, documents: [text] }) }); }
    } catch (e) { r = { ok: false, error: humanError(e) }; }
    messages.splice(messages.indexOf(wait), 1);
    const sz = r.chars ? ` · ${r.chars} симв.` : "";
    const okMsg = r.chars ? `Файл «${f.name}» распознан${sz} и добавлен в контекст чата — задайте вопрос по нему.` : `Файл «${f.name}» приложен, но текст не извлечён (возможно скан — используйте раздел «Распознать»).`;
    await note(r.ok ? okMsg : "Не удалось приложить файл: " + (r.error || ""), { notice: { icon: r.ok ? "📎" : "⚠" } });
    if (!r.ok) toast("Не удалось приложить файл: " + (r.error || ""), "danger");
    render(); scrollDown(true); loadKb();
    return !!(r && r.ok);
  }
  // текст из «Источников»/«Распознать» приходит намерением (D-H8)
  async function attachText(name, text) {
    if (!text) return;
    await ensureThread("Документ: " + (name || "текст").slice(0, 40));
    let r; try { r = await api(M + "/threads/" + cur.id + "/attach", { method: "POST", body: JSON.stringify({ name: name || "текст", documents: [text] }) }); } catch (e) { r = { ok: false, error: humanError(e) }; }
    await note(r.ok ? `«${name || "Текст"}» добавлен в контекст чата (${r.chars || text.length} симв.) — задайте вопрос по нему.` : "Не удалось добавить: " + (r.error || ""), { notice: { icon: r.ok ? "📎" : "⚠" } });
    render(); scrollDown(true); loadKb(); $("inp").focus();
  }

  // ── отправка со стримингом; busy-стейт (D-H4) ──
  function setBusy(on, what) {
    busy = !!on;
    const b = $("sendBtn"), inp = $("inp");
    b.removeAttribute("style");   // вид кнопки решает дизайн-слой v11.3 (.compose .primary)
    if (on) {
      if (curAbort) { b.innerHTML = icon("close"); b.title = "Остановить"; b.setAttribute("aria-label", "Остановить"); b.className = "outline"; b.style.color = "var(--danger)"; b.onclick = () => curAbort && curAbort.abort(); }
      else if (curJob) { b.innerHTML = icon("close"); b.title = "Отменить прогон"; b.setAttribute("aria-label", "Отменить прогон"); b.className = "outline"; b.style.color = "var(--danger)"; b.disabled = false; b.onclick = async () => { const j = curJob; if (!j) return; try { await api(M + "/threads/" + cur.id + "/run-job/" + encodeURIComponent(j.id) + "/cancel", { method: "POST" }); toast("Запросил отмену прогона", "warn"); } catch (e) { toast(humanError(e), "danger"); } }; }
      else { b.textContent = "…"; b.title = (what || "агент") + " работает"; b.className = "outline"; b.disabled = true; }
      inp.placeholder = what ? `${what} работает… Enter отправит сообщение после завершения` : "Ответ печатается… Esc — остановить";
    } else { b.disabled = false; b.innerHTML = icon("send"); b.title = "Отправить · Enter"; b.setAttribute("aria-label", "Отправить"); b.className = "primary"; b.onclick = sendFromInput; inp.placeholder = "Опишите задачу…  (Enter — отправить, Shift+Enter — перенос)"; }
  }
  async function sendFromInput() {
    if (busy) { toast(curAbort ? "Ответ ещё печатается — дождитесь или остановите (Esc)" : "Дождитесь завершения запуска", "warn"); return; }
    const v = ($("inp") ? $("inp").value : "").trim();
    if (!v && !staged.length) return;
    if (!v) { toast("Опишите задачу — приложенные файлы уйдут в контекст вместе с сообщением", "warn"); $("inp").focus(); return; }
    if (boardMode) closeBoard();   // работа идёт в разговоре, доска — только память
    // Поле чистится только тем путём, где текст уже принят (команда ушла, переписка взяла сообщение);
    // если человек успел подправить набранное — его правка не трогается.
    const очистить = () => { if ($("inp") && $("inp").value.trim() === v) { $("inp").value = ""; remember(LS_DRAFT, null); renderAgentSuggest(""); } };
    // Раньше подбор отключался на формулировках длиннее 240 знаков — то есть ровно там, где человек
    // подробно описал задачу. Длина больше не отменяет подбор; вставленный по хоткею фрагмент —
    // по-прежнему работа в чате, а не команда агенту.
    // ПОТОК НАТИВНЫЙ (28.11): каждое сообщение сначала спрашивает оркестратора — карточка
    // (готовый агент / сборка / уточнение / «исполнителя нет») появляется сама, запуск всегда
    // остаётся за человеком. Прежде поток делила команда /work: без неё просьба «сверь акты»
    // уходила в свободный ответ, и модель «сличала суммы глазами» (13.11) — теперь карточка
    // показывается вместо молчаливого угадывания, а переписка остаётся перепиской, когда
    // оркестратор не уверен. Пороги уверенности — на сервере (orchestrator.decide).
    // «Отдай отчёт» — это действие, а не вопрос модели: берём последний прогон этого разговора и
    // отдаём его отчёт. Прежде такая просьба уходила в переписку, и модель выдумывала путь к файлу.
    try {
      if (/^\/[ \t]*(report|отчёт|отчет)\b/i.test(v)) { очистить(); await reportLastRun(); return; }
      // Легаси: /work когда-то было единственной дверью к подбору — просто снимаем префикс,
      // сообщение дальше идёт общим нативным путём.
      const задача = v.replace(/^\/[ \t]*(work|задача|агент)\b\s*/i, "").trim();
      if (!задача) { await note("Опишите задачу сразу в сообщении — исполнитель подберётся сам, карточкой.", { notice: { icon: "🛠" } }); render(); return; }
      // Черновик вложений уходит ВМЕСТЕ с сообщением (репорт 02.12): сначала файлы в контекст,
      // потом текст — подбор уже видит их имена (задачаСВложениями). Не приложился хоть один —
      // сообщение не уходит, текст остаётся в поле.
      if (staged.length && !(await flushStaged())) { toast("Файл не приложился — сообщение не отправлено", "warn"); return; }
      await routeMessage(задача, очистить);
    } catch (e) {
      // Не ушло — набранное остаётся у человека, а на экране называется причина. Раньше поле
      // очищалось до запроса, и при сбое текст пропадал молча.
      if ($("inp") && !$("inp").value.trim()) { $("inp").value = v; remember(LS_DRAFT, v); }
      toast("Не отправлено: " + humanError(e), "danger");
      $("inp").focus();
    }
  }
  // Отчёт последнего прогона этого разговора: ищем номер прогона в карточках истории.
  async function reportLastRun() {
    let rid = "", who = "";
    for (let i = messages.length - 1; i >= 0 && !rid; i--) {
      const mt = messages[i].meta || {};
      const cards = mt.run_agent ? [mt.run_agent] : ((mt.pipeline_result || {}).steps || []);
      for (let k = cards.length - 1; k >= 0; k--) {
        if (cards[k] && cards[k].run_id) { rid = cards[k].run_id; who = cards[k].agent_name || cards[k].agent_id || ""; break; }
      }
    }
    if (!rid) {
      await note("В этом разговоре ещё не было прогонов — отчёт собирать не из чего. Опишите задачу сообщением: карточка запуска появится сама.", { notice: { icon: "📄" } });
      render(); return;
    }
    await note(`Собираю отчёт прогона ${rid}${who ? " · агент «" + who + "»" : ""}…`, { notice: { icon: "📄" } });
    render(); scrollDown(true);
    try {
      const r = await api(A_AG + "/report/" + encodeURIComponent(rid), { method: "POST", body: JSON.stringify({}) });
      if (r && r.ok) { ctx.fileToast("Отчёт сохранён", r.path); await note(`Отчёт готов: ${r.path}`, { notice: { icon: "✓" } }); }
      else await note("Отчёт не собрался: " + humanError(r), { notice: { icon: "⚠" } });
    } catch (e) { await note("Отчёт не собрался: " + humanError(e), { notice: { icon: "⚠" } }); }
    render(); scrollDown(true);
  }

  // ── нативный маршрут сообщения (28.11): оркестратор решает ДО свободного ответа ──────────
  // Карточка показывается, только когда он уверен (готовый агент с покрытием плана / сборка),
  // когда задача первая и не хватает предметов (карточка уточнения), или когда задача-действие
  // упёрлась в «исполнителя нет». Всё остальное — потоковая переписка: уточнения в разговоре
  // не должны превращаться в карточки (беда 04.10, из-за которой родилась команда /work).
  // Запуск — всегда кнопка на карточке, автоматического запуска нет.
  // 29.11, живая проверка прода: ВОПРОС «что такое акт сверки?» лексически совпадает со
  // навыком сверки — и оркестратор уверенно собирает карточку там, где человек ждёт ответа.
  // Вопрос об определении — не работа: детерминированный признак (вопросительное слово или
  // «?» БЕЗ глагола действия) отправляет его в поток. Это код, не угадывание модели.
  const ЭТО_ВОПРОС = /(что такое|что за|зачем|почему|отчего|как работает|как устроен|в ч[ёе]м разница|расскажи|объясни|поясни|какой бывает|чем отлича)/i;
  const ЭТО_ДЕЙСТВИЕ = /(сверь|свери|провер|посчит|рассчит|запусти|провед|собер|разбер|отдай|подготов|состав|найди|выгруз|отправ|сделай|исправ|закрой|завед)/i;
  const выглядитВопросом = (t) => ЭТО_ВОПРОС.test(t) || (/\?\s*$/.test(t.trim()) && !ЭТО_ДЕЙСТВИЕ.test(t));
  // Вложения — часть задачи для ПОДБОРА (02.12): «сверь акты» с приложенными файлами — работа
  // ПО ДОКУМЕНТАМ, а не диагностика 1С выбранного клиента. Имена файлов уходят в запрос
  // оркестратору и /match, чтобы агент сверки по вложениям опережал «Сверщика расхождений»;
  // сам прогон файлы уже получил целиком — сайдкар кладёт их в контекст («ПРИЛОЖЕННЫЕ
  // ДОКУМЕНТЫ»). В карточках и переписке остаётся исходный текст человека: метка — только
  // сигнал подбору, а не новое сообщение.
  const задачаСВложениями = (t) => kbFiles.length
    ? t + "\n[к сообщению приложены файлы: " + kbFiles.map((f) => f.name).join("; ") + "]"
    : t;
  async function routeMessage(text, очистить) {
    if (выглядитВопросом(text)) { await sendPrompt(text, очистить); return; }
    const d = await decide(задачаСВложениями(text));
    if (d) {
      if (d.kind === "agent" && d.agent_id) {
        const top = { id: d.agent_id, name: d.agent_name, score: (d.facts || {})["подбор_агента"] };
        await decisionCard(text, [top].concat(d.alternatives || []), d);
        очистить(); return;
      }
      if (d.kind === "build" && (d.skills || []).length) { await assembleCard(text, decisionToPlan(d)); очистить(); return; }
      const why = (d.why || []).join(" · ");
      const уже_был_разговор = messages.some((m) => m.role === "user");
      if (d.kind === "ask" && (d.questions || []).length && !уже_был_разговор) {
        await clarifyCard(text, { "вопросы": d.questions, "почему": d["итог"] || "",
                                  "кандидаты": (d.facts || {})["догадка"] || [] });
        очистить(); return;
      }
      if (/исполнителя под такую задачу в каталоге нет/i.test(why)) {
        await noExecutorCard(text, why, d); очистить(); return;
      }
    }
    await sendPrompt(text, очистить);   // не уверен или оркестратора нет — переписка не блокируется
  }

  // Карточка «исполнителя нет»: прежде задача-действие молча проваливалась в свободный ответ
  // (модель отвечала «расхождений нет», не проверяя чисел — разбор 27.11). Теперь честная
  // карточка: почему нет, кто был рядом, что делать с вложениями — и выход в переписку.
  async function noExecutorCard(text, why, d) {
    await ensureThread(text.slice(0, 50));
    await note("исполнителя под задачу нет", { noexec: { text, why, alt: (d && d.alt_agent) || {} } });
    render(); scrollDown(true);
  }
  function noexecHTML(nx, i) {
    return `<div class="dcard">
      <div class="dcard-top"><span class="dcard-kicker">исполнителя под задачу нет</span>${cardCloseHTML(i, "карточка подбора")}</div>
      <div class="dcard-quote">${esc(String(nx.text).slice(0, 200))}</div>
      <div class="dcard-why"><span>${esc(String(nx.why || "").slice(0, 400))}</span></div>
      ${(nx.alt && nx.alt.id) ? `<div class="dcard-note">рядом был агент «${esc(nx.alt.name)}» (${Math.round((nx.alt.score || 0) * 100)}%) — закрывает задачу не целиком: ${esc((nx.alt.covers || []).map((x) => skillName(x) || x).join(", ")) || "пересекается по словам"}</div>` : ""}
      ${kbFiles.length ? `<div class="dcard-warn">Вложения доходят только до переписки: чтобы расчёт шёл по документам, проведите их в первичку (Распознать).</div>` : ""}
      <div class="dcard-acts">
        ${(nx.alt && nx.alt.id) ? `<button type="button" class="btn sm nxAgent" data-i="${i}" data-id="${esc(nx.alt.id)}" data-name="${esc(nx.alt.name)}">Запустить «${esc(nx.alt.name)}»</button>` : ""}
        ${kbFiles.length ? `<button type="button" class="btn sm nxOcr" data-i="${i}">Провести вложения в первичку (${kbFiles.length})</button>` : ""}
        <button type="button" class="btn sm nxChat" data-i="${i}">Ответить в чате текстом</button>
      </div></div>`;
  }

  // Подбор исполнителя по задаче: решение оркестратора, а при его отсутствии — прежний путь.
  // Легаси-вход: карточка «модель предложила команду» и старые ответы с /work.
  async function decideAndOffer(task) {
    const d = await decide(task);
    if (d) {
      if (d.kind === "ask" && (d.questions || []).length) {
        // Кандидаты, на которых подбор остановился, — это выбор, который человек может сделать за
        // один клик. Раньше они были текстом внутри вопроса: прочитать можно, нажать нельзя.
        await clarifyCard(task, { "вопросы": d.questions, "почему": d["итог"] || "",
                                  "кандидаты": (d.facts || {})["догадка"] || [] });
        return;
      }
      if (d.kind === "agent" && d.agent_id) {
        const top = { id: d.agent_id, name: d.agent_name, score: (d.facts || {})["подбор_агента"] };
        await decisionCard(task, [top].concat(d.alternatives || []), d);
        return;
      }
      if (d.kind === "build" && (d.skills || []).length) { await assembleCard(task, decisionToPlan(d)); return; }
      // Решение «ответить в чате» — это и есть ответ: исполнитель не нужен.
      sendPrompt(task);
      return;
    }
    // Оркестратора нет (старый сайдкар или сервер недоступен) — работаем как прежде.
    let matches = [], need = null;
    try {
      const r = await api(M + "/match", { method: "POST", body: JSON.stringify({ q: задачаСВложениями(task) }) });
      matches = (r && r.matches) || [];
      if (r && r.need_more) need = r.sufficiency || {};
    } catch { /* без подсказки */ }
    if (need) { await clarifyCard(task, need); return; }
    const top = matches[0];
    if (top && top.score >= 0.32) { await decisionCard(task, matches); return; }
    let pl = null;
    try { pl = await api(M + "/plan", { method: "POST", body: JSON.stringify({ q: task }) }); } catch { /* план не обязателен */ }
    if (pl && (pl.steps || []).length) { await assembleCard(task, pl); return; }
    sendPrompt(task);
  }

  // карточка уточнения: описания не хватает, чтобы выбрать исполнителя уверенно
  async function clarifyCard(text, need) {
    await ensureThread(text.slice(0, 50));
    await note("нужно уточнить задачу", { clarify: { text, need } });
    render(); scrollDown(true);
  }
  // карточка выбора: агент + куда положить результат (чат / Redmine / почта / BookStack / просто ответить)
  async function decisionCard(text, matches, d) {
    const top = matches[0];
    const alt = matches.slice(1, 3).filter((m) => m.score >= 0.25);
    await ensureThread(text.slice(0, 50));
    // Вторая возможность и пробелы агента приходят из решения — карточка не должна их терять:
    // человек выбирает между «запустить готового» и «собрать из навыков» в ОДНОМ месте.
    await note("предложен агент", { decision: { text, top, alt,
      alt_skills: (d && d.alt_skills) || [], gaps: (d && d.gaps) || [] } });
    render(); scrollDown(true);
  }
  // Решение по задаче: спрашиваем оркестратор. Пусто — его нет (старый сайдкар), работаем как прежде.
  async function decide(text) {
    try {
      const d = await api(M + "/orchestrate", { method: "POST", body: JSON.stringify({ q: text }) });
      return d && d.kind ? d : null;
    } catch { return null; }
  }
  // Решение «собрать из навыков» → вид, который понимает карточка сборки.
  function decisionToPlan(d) {
    return { steps: (d.skills || []).map((sid) => ({ skill: sid })), missing: (d.facts || {})["не_хватает"] || [],
             note: (d.why || []).join(" · "), report_template: d.form || "", editor: d.editor || "",
             // Близкий готовый агент — не мусор: человек вправе запустить его вместо сборки.
             alt_agent: d.alt_agent || {} };
  }

  // Сборка из навыков: готового агента нет, но план по контрактам есть.
  async function assembleCard(text, pl) {
    await ensureThread(text.slice(0, 50));
    await note("предложена сборка из навыков", { assemble: {
      task: text, steps: pl.steps || [], missing: pl.missing || [], note: pl.note || "",
      // Что подбор ПРЕДЛОЖИЛ изначально: по разнице с тем, что человек запустил, видно, где он
      // правил руками. Без этого подбор не учится на правках — он их просто не видит.
      offered: (pl.steps || []).map((s) => s.skill).filter(Boolean),
      report_template: pl.report_template || "", family: pl.family || "",
      alt_agent: pl.alt_agent || {},
      name: "Под задачу: " + text.slice(0, 40) } });
    render(); scrollDown(true);
  }
  function assembleHTML(a) {
    const i = messages.findIndex((m) => m.meta && m.meta.assemble === a);
    // Подбор может ошибиться — и человек должен иметь возможность поправить ИМЕННО тот шаг, который
    // неверен, а не отменять всю сборку. Карандаш меняет навык шага, крестик убирает шаг.
    const rows = (a.steps || []).map((st, n) => `<div class="drow">
        <span class="drow-num">${n + 1}</span>
        <span class="drow-main">
          <span class="drow-name">${esc(skillName(st.skill) || st.title || st.skill)}</span>
          <span class="drow-sub">${esc(st.why || st.short || "шаг плана")}</span>
        </span>
        ${st.score != null ? meterHTML(st.score, { short: true }) : ""}
        <button type="button" class="ico ghost asmEdit" data-i="${i}" data-n="${n}" title="Заменить навык этого шага" aria-label="Заменить навык шага ${n + 1}" style="width:26px;height:26px">${icon("pencil")}</button>
        ${(a.steps || []).length > 1 ? `<button type="button" class="ico ghost danger asmDrop" data-i="${i}" data-n="${n}" title="Убрать шаг" aria-label="Убрать шаг ${n + 1}" style="width:26px;height:26px;font-size:11px">${icon("close")}</button>` : ""}
        </div>`).join("");
    const chain = (a.steps || []).map((st) => skillName(st.skill) || st.skill).join(" → ");
    return `<div class="dcard">
      <div class="dcard-top"><span class="dcard-kicker">${a.manual ? "цепочка исправлена вручную" : "готового агента нет — соберём из навыков"}</span>${cardCloseHTML(i, "сборка агента")}</div>
      <div class="dcard-quote">${esc(String(a.task).slice(0, 200))}</div>
      <div class="dcard-title">${esc(chain)}</div>
      <div class="dcard-body">${rows}</div>
      <div class="dcard-why"><span>один агент на ${a.steps.length} навык(ов) — передача по контрактам, отчёт один</span>
        ${a.steps.length > 1 ? `<span>+ редактор отчёта: сложит разделы в один документ</span>` : ""}
        ${a.report_template ? `<span>бланк «${esc(a.report_template)}»</span>` : ""}</div>
      ${(a.missing || []).length ? `<div class="dcard-warn">Не хватает: ${esc(a.missing.join("; "))}</div>` : ""}
      ${(a.alt_agent && a.alt_agent.id) ? `<div class="dcard-note">рядом был готовый агент «${esc(a.alt_agent.name)}» (${Math.round((a.alt_agent.score || 0) * 100)}%)${(a.alt_agent.covers || []).length ? `, умеет ${esc((a.alt_agent.covers || []).map((x) => skillName(x) || x).join(", "))}` : ""} — но закрывает задачу не целиком</div>` : ""}
      ${a.note ? `<div class="dcard-note">${esc(a.note)}</div>` : ""}
      <div class="dcard-acts">
        <button type="button" class="btn primary asmRun" data-i="${i}">Собрать агента и запустить</button>
        <button type="button" class="btn sm asmAdd" data-i="${i}" title="Добавить шаг в цепочку">${icon("plus")} навык</button>
        ${(a.alt_agent && a.alt_agent.id) ? `<button type="button" class="btn sm asmAgent" data-i="${i}" data-id="${esc(a.alt_agent.id)}" data-name="${esc(a.alt_agent.name)}" title="Запустить готового агента вместо сборки">Запустить «${esc(a.alt_agent.name)}»</button>` : ""}
        <button type="button" class="btn sm asmChat" data-i="${i}">Агент не нужен, ответь в чате</button>
        <button type="button" class="btn sm cardNo" data-i="${i}">Не запускать</button>
      </div></div>`;
  }
  // Сборка: шаги плана становятся агентами по одному навыку, а сами шаги — цепочкой. Запускаем тем
  // же путём, что и обычную цепочку, — отдельного пути исполнения для собранного агента нет.
  async function buildAndRunPlan(a) {
    setBusy(true);
    // Карточка могла пролежать в чате долго, а подбор за это время поправили. Решение
    // пересчитывается здесь, в момент нажатия: именно на устаревшей карточке владелец запустил план,
    // собранный до правки подбора. Расхождение не прячем — говорим и идём с новым.
    // Но если цепочку правил ЧЕЛОВЕК, пересчёт её не трогает: его выбор важнее свежего подбора,
    // иначе правка молча отменялась бы в момент запуска — и это выглядело бы как потеря данных.
    const fresh = a.manual ? null : await decide(a.task);
    if (fresh && fresh.kind === "build" && (fresh.skills || []).length) {
      const was = (a.steps || []).map((s) => s.skill).join(",");
      const now = (fresh.skills || []).join(",");
      if (was !== now) {
        await note(`Подбор пересчитан перед запуском: было «${was}», стало «${now}».`, { notice: { icon: "↻" } });
        a = Object.assign({}, a, decisionToPlan(fresh), { task: a.task, name: a.name });
        render();
      }
    }
    let r = null;
    try {
      r = await api(M + "/plan/build", { method: "POST", body: JSON.stringify({
        steps: a.steps, name: a.name, task: a.task || "",
        offered: a.offered || (a.steps || []).map((s) => s.skill).filter(Boolean),
        manual: !!a.manual }) });
    }
    catch (e) { setBusy(false); toast(humanError(e), "danger"); return; }
    setBusy(false);
    try { const cat = await api(M + "/abop-agents"); if (Array.isArray(cat) && cat.length) abopAgents = cat; } catch { /* имена подтянутся позже */ }
    await loadPipelines();
    const made = (r && r.agents) || [];
    // Что получилось: ABOP собирает ОДНОГО агента на все навыки плана — тогда передача между
    // навыками идёт по контрактам (доска прогона), и отчёт выходит один, а не по одному на шаг.
    await note(r && r.note ? r.note : "Собрано. Запускаю.", { notice: { icon: "🧩" } });
    render();
    if (r && r.agent_id) runAbopAgentDeliver(r.agent_id, r.name || agentName(r.agent_id), a.task, "");
    else if (r && r.pipeline) runPipeline(r.pipeline, a.task);
    else if (made.length === 1) runAbopAgentDeliver(made[0].agent_id, skillName(made[0].skill) || made[0].skill, a.task, "");
    else { await note("Собрать не удалось: ABOP не вернул ни агента, ни цепочки.", { notice: { icon: "⚠" } }); render(); }
  }

  // Почему выбран этот агент: оценка совпадения и слова, по которым он подобран. Для цепочки это
  // показывалось, для одиночного агента — нет, и выбор выглядел решением наугад.
  // Мера уверенности: слово, полоска и вклад слов/смысла. Одинаково выглядит у агента, шага
  // цепочки и кандидата-предмета, чтобы человек читал её одним и тем же движением глаз.
  function meterHTML(score, opts = {}) {
    const sc = Math.max(0, Math.min(1, Number(score) || 0));
    const cls = sc >= 0.6 ? "sure" : sc >= 0.45 ? "" : "weak";
    const word = sc >= 0.6 ? "уверенно" : sc >= 0.45 ? "похоже" : "неточно";
    return `<span class="dmeter ${cls}" title="Оценка совпадения запроса с агентом: ${sc.toFixed(2)}">
      <span class="dmeter-track"><span class="dmeter-fill" style="width:${Math.round(sc * 100)}%"></span></span>
      <span>${opts.short ? "" : "совпадение "}${word}</span></span>`;
  }
  function matchWhy(t) {
    const sc = Number(t.score || 0);
    const bits = [];
    if (t.lex != null) bits.push("по словам " + Number(t.lex).toFixed(2));
    if (t.sem != null) bits.push("по смыслу " + Number(t.sem).toFixed(2));
    return `<div class="dcard-why">${meterHTML(sc)}
      ${bits.length ? `<span>${esc(bits.join(" · "))}</span>` : ""}
      ${sc < 0.45 ? `<span style="color:var(--warn-ink)">проверьте выбор перед запуском</span>` : ""}</div>`;
  }
  // ── Предмет работы: какой именно проект, контрагент, договор ────────────────────────────────
  // Подбор агента отвечает «что делать». Без предмета «сравни дорожную карту с фактом» даёт
  // мета-ответ, поэтому недостающий предмет спрашивается до запуска, выбором и не больше одного раза.
  function slotCardHTML(sl) {
    const i = messages.findIndex((m) => m.meta && m.meta.slot_ask === sl);
    const d = sl.display || {};
    const rows = (sl.candidates || []).map((c, n) => {
      const r = c.record || {};
      const title = r[d.title] || r.name || r.id || "";
      const sub = [r[d.subtitle], r[d.note] ? "ввод " + r[d.note] : ""].filter(Boolean).join(" · ");
      return `<button type="button" class="drow pick slotPick" data-i="${i}" data-n="${n}">
        <span class="drow-num">${r[d.badge] || r.id || ""}</span>
        <span class="drow-main"><span class="drow-name">${esc(title)}</span><span class="drow-sub">${esc(sub)}</span></span>
        ${c.score ? meterHTML(c.score, { short: true }) : ""}</button>`;
    }).join("");
    const head = sl.matched === false && sl.query
      ? `По запросу ничего похожего не нашлось. Выберите из своих:`
      : (sl.label || "Что именно берём в работу?");
    return `<div data-si="${i}" class="dcard">
      <div class="dcard-top"><span class="dcard-kicker">предмет работы</span>${cardCloseHTML(i, "уточнение предмета")}</div>
      ${sl.task ? `<div class="dcard-quote">${esc(String(sl.task).slice(0, 200))}</div>` : ""}
      <div class="dcard-title">${esc(head)}</div>
      ${sl.hint ? `<div class="dcard-note">${esc(sl.hint)}</div>` : ""}
      <div class="dcard-body">${rows || `<div class="dcard-note">Подходящих записей нет. Проверьте источники данных.</div>`}</div>
      ${sl.mode === "narrow" ? `<div class="dcard-note">Найдено ${sl.total}. Допишите название или номер, чтобы сузить.</div>` : ""}
      <div class="dcard-acts"><button type="button" class="btn sm slotSkip" data-i="${i}">Запустить без уточнения</button></div></div>`;
  }

  // Спросить предмет не вышло: связь, права или источник данных. Карточка существует, потому что
  // молчаливый запуск «как раньше» теперь кончается отказом сервера, а отказ сервера написан для
  // программы: «передайте scope={"клиент": "*"}» бухгалтеру не говорит ничего.
  function slotFailHTML(sf) {
    const i = messages.findIndex((m) => m.meta && m.meta.slot_fail === sf);
    return `<div data-si="${i}" class="dcard">
      <div class="dcard-top"><span class="dcard-kicker">предмет работы</span>${cardCloseHTML(i, "уточнение предмета")}</div>
      ${sf.task ? `<div class="dcard-quote">${esc(String(sf.task).slice(0, 200))}</div>` : ""}
      <div class="dcard-title">Не удалось узнать, по каким данным считать</div>
      <div class="dcard-note">${esc(sf.причина || "ABOP не ответил")}</div>
      <div class="dcard-note">Прогон не запускался: без выбора клиента он посчитал бы не те данные, а это не видно по результату.</div>
      <div class="dcard-acts">
        <button type="button" class="btn primary sm slotRetry" data-i="${i}">Повторить</button>
        <button type="button" class="btn sm slotAllData" data-i="${i}">Считать по всем данным</button>
      </div></div>`;
  }

  function slotPickedHTML(sp) {
    const i = messages.findIndex((m) => m.meta && m.meta.slot_picked === sp);
    return `<div data-si="${i}" class="dcard">
      <div class="dcard-top"><span class="dcard-kicker">понял так</span></div>
      <div class="dcard-title">${esc(sp.title)}</div>
      ${sp.sub ? `<div class="dcard-note">${esc(sp.sub)}</div>` : ""}
      <div class="dcard-acts"><button type="button" class="btn sm slotChange" data-i="${i}">Поменять</button></div></div>`;
  }

  // Собрать предмет до запуска: вернуть {scope, hint} или null, если человек ушёл в выбор.
  // scope — граница расчёта, по нему делит данные код платформы. hint — та же запись
  // словами, её читает модель. Прежде возвращалась ТОЛЬКО проза, и выбор клиента на
  // расчёт не влиял вообще.
  async function resolveSlots(agentId, task) {
    let slots = [];
    try { const r = await api(A_AG + "/slots/" + encodeURIComponent(agentId)); slots = (r && r.slots) || []; }
    catch (e) {
      // Различаем «слотов нет» и «спросить не вышло». Раньше любая ошибка означала пустой предмет,
      // и прогон всё равно уходил на сервер — а тот с 1.0.38 за пустой обязательный слот
      // ОТКАЗЫВАЕТ. Человек вместо вопроса «чьи данные считаем?» получал технический отказ про
      // scope. Частый повод — занятый прод: ABOP отвечает по 18 секунд, запрос слотов отваливается
      // по таймауту, и выглядит это как поломка агента.
      if (Number(e && e.status) === 404) return { scope: {}, hint: "" };   // у агента слотов нет
      await note("не удалось узнать предмет", { slot_fail: { agent_id: agentId, task: task || "",
                                                             причина: humanError(e) } });
      render(); scrollDown(true);
      return null;
    }
    const required = slots.filter((s) => s.required);
    if (!required.length) return { scope: {}, hint: "" };
    const sl = required[0];                               // не больше одного вопроса за раз
    let res = null;
    try { res = await api(A_AG + "/resolve/" + encodeURIComponent(sl.entity) + "?q=" + encodeURIComponent(task || "") + "&limit=6"); }
    catch (e) {
      // Слот ЕСТЬ и он обязателен, а список записей не пришёл. Запускать в такой ситуации —
      // гарантированный отказ сервера; спрашивать не о чем — выбирать не из чего. Поэтому
      // говорим, что случилось, и даём два честных выхода: повторить или считать по всем данным.
      await note("не удалось узнать предмет", { slot_fail: { agent_id: agentId, task: task || "",
                                                             слот: sl.name, причина: humanError(e) } });
      render(); scrollDown(true);
      return null;
    }
    const cands = (res && res.candidates) || [];
    if (res && res.mode === "exact" && cands.length) {
      const r = cands[0].record || {};
      const d = sl.display || {};
      const picked = { slot: sl.name, entity: sl.entity, record: r,
                       title: r[d.title] || r.name || r.id, sub: [r[d.badge] || r.id, r[d.subtitle], r[d.note] ? "ввод " + r[d.note] : ""].filter(Boolean).join(" · ") };
      await note("предмет определён", { slot_picked: picked });
      render();
      return { scope: slotScope(picked), hint: slotContext(picked) };
    }
    await note("уточните предмет", { slot_ask: { ...sl, ...(res || {}), candidates: cands, task, agent_id: agentId } });
    render(); scrollDown(true);
    return null;                                          // ждём выбора человека
  }

  // Предмет работы структурой: {имя_слота: id записи}. Без id не отправляем ничего —
  // платформа ищет карточку по id или названию, и догадка означала бы чужие данные.
  function slotScope(p) {
    const ид = ((p.record || {}).id || "").toString().trim();
    return ид ? { [p.slot]: ид } : {};
  }

  function slotContext(p) {
    const r = p.record || {};
    const pairs = Object.entries(r).filter(([k, v]) => v !== "" && v != null && typeof v !== "object").slice(0, 10);
    return `=== ПРЕДМЕТ РАБОТЫ (${p.slot}) ===\n` + pairs.map(([k, v]) => `${k}: ${v}`).join("\n")
      + `\nРаботай только по этой записи, другие не бери.`;
  }

  // Описания не хватило: показываем ЧЕГО именно, задаём конкретные вопросы и даём образец фразы.
  // Это честнее, чем выбрать исполнителя по двум словам: под «сделай отчёт» подходит десяток навыков.
  function clarifyHTML(c) {
    const need = c.need || {};
    const qs = (need["вопросы"] || []).map((q) => `<li style="margin:3px 0">${esc(q)}</li>`).join("");
    const ci = messages.findIndex((m) => m.meta && m.meta.clarify === c);
    return `<div style="display:flex;flex-direction:column;gap:9px">
      <div style="display:flex;align-items:center;gap:8px"><span class="lbl">нужно уточнить задачу</span>${cardCloseHTML(ci, "уточнение задачи")}</div>
      <div style="font-size:13px;color:var(--ink-2);line-height:1.5">${esc(need["почему"] || "Описания не хватает, чтобы выбрать исполнителя уверенно.")}</div>
      ${qs ? `<ul style="margin:0;padding-left:18px;font-size:12.5px;color:var(--ink)">${qs}</ul>` : ""}
      <div style="font-size:12px;color:var(--ink-3);line-height:1.5">${esc(need["подсказка"] || "")}</div>
      ${need["пример"] ? `<div style="font-size:12px;color:var(--ink-2);background:var(--surface-2);border:1px solid var(--line);border-radius:9px;padding:8px 10px;line-height:1.5">Например: ${esc(need["пример"])}</div>` : ""}
      ${(need["кандидаты"] || []).length ? `<div style="display:flex;flex-direction:column;gap:5px">
        <span class="lbl">подбор остановился на этом — можно выбрать сразу</span>
        ${(need["кандидаты"] || []).slice(0, 4).map((sid) => `<button type="button" class="drow pick clPick" data-t="${esc(c.text)}" data-skill="${esc(sid)}">
          <span class="drow-main"><span class="drow-name">${esc(skillName(sid) || sid)}</span><span class="drow-sub">собрать исполнителя по этому навыку</span></span></button>`).join("")}
      </div>` : ""}
      <div style="display:flex;gap:8px;flex-wrap:wrap">
        <button type="button" class="btn clDraft" data-t="${esc(c.text)}" style="padding:7px 13px;font-size:12px">Дописать задачу</button>
        <button type="button" class="btn clChat" data-t="${esc(c.text)}" style="padding:7px 13px;font-size:12px">Просто ответь в чате</button>
      </div>
    </div>`;
  }

  function decisionHTML(dc) {
    const i = messages.findIndex((m) => m.meta && m.meta.decision === dc);
    const t = dc.top; const ch = (t.channels || []);
    const chanBtn = (d, label) => ch.includes(d) ? `<button type="button" class="btn sm dcRun" data-id="${esc(t.id)}" data-name="${esc(t.name)}" data-deliver="${d}">${label}</button>` : "";
    const alts = (dc.alt || []).map((a) => `<button type="button" class="drow pick dcRun" data-id="${esc(a.id)}" data-name="${esc(a.name)}" data-deliver="">
        <span class="drow-main"><span class="drow-name">${esc(a.name)}</span><span class="drow-sub">${esc(a.family || "")}</span></span>
        ${meterHTML(a.score, { short: true })}</button>`).join("");
    return `<div data-di="${i}" class="dcard">
      <div class="dcard-top"><span class="dcard-kicker">задача для агента</span>${cardCloseHTML(i, "запуск агента")}</div>
      <div class="dcard-quote">${esc(dc.text.slice(0, 200))}</div>
      <div class="dcard-title">${esc(t.name)}${t.family ? ` <span class="faint" style="font-weight:400;font-size:12px">${esc(t.family)}</span>` : ""}</div>
      ${matchWhy(t)}
      ${ch.length ? `<div class="dcard-note">умеет отправлять: ${ch.map((c) => CH_ICON(c) + " " + esc(c)).join(", ")}</div>` : ""}
      <div class="dcard-sep"></div>
      <div class="dcard-note">Куда положить результат?</div>
      <div class="dcard-acts">
        <button type="button" class="btn primary dcRun" data-id="${esc(t.id)}" data-name="${esc(t.name)}" data-deliver="">Запустить как настроено</button>
        <button type="button" class="btn sm dcRun" data-id="${esc(t.id)}" data-name="${esc(t.name)}" data-deliver="chat">Только в чат</button>
        ${chanBtn("redmine", "В трекер")}${chanBtn("email", "На почту")}${chanBtn("bookstack", "В вики")}
      </div>
      ${alts ? `<div class="dcard-sep"></div><div class="dcard-note">другой агент:</div><div class="dcard-body">${alts}</div>` : ""}
      ${(dc.gaps || []).length ? `<div class="dcard-warn">Из плана он не делает: ${esc(dc.gaps.join(", "))}</div>` : ""}
      ${(dc.alt_skills || []).length ? `<div class="dcard-sep"></div><div class="dcard-note">или собрать исполнителя из навыков: ${esc((dc.alt_skills || []).map((x) => skillName(x) || x).join(" → "))}</div>` : ""}
      <div class="dcard-acts">
        ${(dc.alt_skills || []).length ? `<button type="button" class="btn sm dcBuild" data-i="${i}">Собрать из навыков</button>` : ""}
        <button type="button" class="btn sm dcChat">Агент не нужен, ответь в чате</button>
      </div></div>`;
  }

  // Гейт расписания: если у агента активное расписание — предупреждаем о дубле (Tier 0 #4).
  function _scheduleGuard(agentId, agentNm, proceed) {
    const sch = schedules.find((s) => String(s.agent_id) === String(agentId) && s.enabled !== false);
    if (!sch) { proceed(); return; }
    const last = sch.last_run && sch.last_run.at ? ` · последний прогон ${esc(String(sch.last_run.at).slice(0, 16).replace("T", " "))}` : "";
    modal("Задача уже стоит по расписанию",
      `<div style="font-size:13px;line-height:1.6;color:var(--ink-2)">У агента <b>${esc(agentNm)}</b> настроено расписание <b>${esc(sch.cron)}</b>${last} — он выполнит задачу автоматически.<br><br>Ручной запуск сейчас создаст ещё один прогон (и, возможно, дубль письма/задачи). Всё равно запустить сейчас?</div>`,
      () => { proceed(); }, "Да, запустить сейчас");
  }
  // единая точка запуска агента (D-H6): карточка решения, подсказки, шторка, «Мои агенты», повтор
  function runAbopAgentDeliver(agentId, agentNm, task, deliver, isRerun, slotsDone, scope) {
    if (busy) { toast("Дождитесь завершения текущего ответа", "warn"); return; }
    closeDrawer();
    // Перед запуском выясняем предмет работы, если навык его требует: без конкретного проекта
    // сверка плана и факта возвращает общие слова. Уверенный случай подставляется сам.
    const go = async () => {
      if (!slotsDone && !isRerun) {
        const found = await resolveSlots(agentId, task || "");
        if (found === null) return;                           // ушли в выбор, запустим после него
        if (found.hint) task = (task || "") + "\n\n" + found.hint;
        scope = { ...(scope || {}), ...(found.scope || {}) };
      }
      _scheduleGuard(agentId, agentNm, () => _doRunAbopAgent(agentId, agentNm, task, deliver, isRerun, scope));
    };
    go();
  }
  async function _doRunAbopAgent(agentId, agentNm, task, deliver, isRerun, scope) {
    await ensureThread(task ? task.slice(0, 50) : `Агент «${agentNm}»`);
    if (isRerun || !messages.some((m) => m.role === "user" && m.content === task)) messages.push({ role: "user", content: `▶ запустить агента «${agentNm}»${task ? ": " + task : ""}${deliver ? " · результат " + (DELIVER_LABEL[deliver] || deliver) : ""}`, meta: {} });
    const run = { role: "assistant", content: "", meta: {} }; messages.push(run); render(); scrollDown(true);
    const bubs = $("col").querySelectorAll(".bub"); const el = bubs[bubs.length - 1];
    if (el) el.innerHTML = `<span style="display:inline-flex;gap:12px;align-items:center">${mascot("thinking", 26)}<span style="color:var(--ink-2)">агент «${esc(agentNm)}» работает… это может занять до минуты</span></span>`;
    setBusy(true, "агент");
    // Через очередь ABOP (гейт масштабирования): run-agent → 202 job_id → поллинг run-job. Пока ждём,
    // показываем место в очереди; кнопка ⏹ отменяет задание. Старый ABOP отвечает done сразу.
    const status = (txt) => { if (el && el.isConnected) el.innerHTML = `<span style="display:inline-flex;gap:12px;align-items:center">${mascot("thinking", 26)}<span style="color:var(--ink-2)">${txt}</span></span>`; };
    const finish = (r) => {
      if (r.ok && r.run) {
        // Предмет едет в метаданные: «Повторить» обязано считать того же клиента,
        // иначе повтор отчёта молча посчитал бы другую компанию.
        run.content = "[агент " + agentId + "]"; run.meta = { run_agent: { ...r.run, agent_name: r.run.agent_name || agentNm, task: task || "", deliver: deliver || "", scope: scope || {} } };
        const waits = ((r.run || {}).delivery || []).some((d) => d.mode === "awaiting_hitl");
        toast(waits ? "Агент подготовил внешнее действие — подтвердите в карточке" : `Агент «${agentNm}» завершил: находок ${r.run.findings_total ?? 0}`, waits ? "warn" : "ok");
      } else { const msg = humanError(r.error || "не удалось"); run.content = (r.status === "cancelled" ? "Прогон отменён" : "Не удалось выполнить прогон: " + msg) + (r.объяснение ? " · " + r.объяснение : ""); run.meta = { notice: { icon: r.status === "cancelled" ? "⏹" : "⚠" } }; if (r.status !== "cancelled") toast(msg, "danger"); }
    };
    try {
      const r = await api(M + "/threads/" + cur.id + "/run-agent", { method: "POST", body: JSON.stringify({ agent_id: agentId, context: task || "", deliver: deliver || "", no_cache: !!isRerun, scope: scope || {} }) });
      if (!r.ok) finish(r);
      else if (r.done || r.run || !r.job_id) finish(r);   // старый сайдкар (≤1.0.6) отдаёт результат сразу
      else {
        curJob = { id: r.job_id, agent: agentId }; setBusy(true, "агент");
        if (r.deduped) toast("Такой прогон уже в очереди — присоединяюсь к нему", "warn");
        status(r.position > 1 ? `в очереди · впереди ${r.position - 1} · агент «${esc(agentNm)}»` : `агент «${esc(agentNm)}» запускается…`);
        // Длинная цепочка живёт дольше одной попытки: по таймауту сервер возвращает задание в
        // очередь и продолжает с готовых частей (кэш прогона). Ждать 15 минут и объявлять провал
        // там, где работа идёт, — врать человеку; поэтому ждём до трёх попыток сервера.
        const t0 = Date.now(); let res = null; let _miss = 0, _requeued = 0;
        while (Date.now() - t0 < 40 * 60 * 1000) {
          await new Promise((ok) => setTimeout(ok, 2500));
          if (!root.isConnected) return;
          let j;
          try { j = await api(M + "/threads/" + cur.id + "/run-job/" + encodeURIComponent(r.job_id) + "?agent_id=" + encodeURIComponent(agentId)); _miss = 0; }
          catch (e) {
            // Раньше здесь было бесконечное «повторяю…»: человек не понимал, сервер молчит секунду
            // или десять минут. Считаем неудачные опросы и напоминаем, что прогон идёт на сервере.
            _miss++;
            status(`сервер не отвечает ${_miss * 3} с — прогон продолжается на сервере${_miss >= 20 ? ", можно закрыть ожидание: результат появится в разделе «Прогоны»" : ""} (${humanError(e)})`);
            continue;
          }
          if (j.done) { res = j; break; }
          const sec = Math.round((Date.now() - t0) / 1000);
          // Опрос вернулся без статуса (сервер подвис и сайдкар отдал {ok:false}) — это не «прогон
          // встал», а заминка связи. Раньше в этот момент строка состояния пустела: фаза «—»,
          // навыков 0/0, и человек видел зависший прогон там, где шла работа. Говорим правду и
          // держим последнее известное состояние.
          if (j.ok === false || !j.status) {
            status(`сервер отвечает с задержкой · прогон идёт · ${sec} с${j.error ? " (" + humanError(j.error) + ")" : ""}`);
            continue;
          }
          // Возврат в очередь после таймаута — не сбой: готовые навыки уже в кэше, пересчитываться
          // они не будут. Человек должен видеть именно это, а не «в очереди» без объяснения.
          if (j.status === "queued" && sec > 30) _requeued = 1;
          const _said = skillSaid((j.progress || {}).run);
          if (_said) { status(`${progressText((j.progress || {}).run)} · ${sec} с — ${_said}`); continue; }
          // P0-5: рядом со статусом — правило очереди и попытка, чтобы «стоит» не было без «почему».
          const _why = j.объяснение ? ` · ${esc(j.объяснение)}` : "";
          status(j.status === "queued"
            ? (_requeued ? `попытка прервалась по времени — продолжаю с готовых частей · ${sec} с${_why}`
                         : `в очереди · впереди ${Math.max(0, (j.position || 1) - 1)} · ${sec} с${_why}`)
            : `агент «${esc(agentNm)}» ${progressText((j.progress || {}).run)} · ${sec} с`);
        }
        finish(res || { ok: false, error: "прогон идёт дольше 40 минут — ожидание в чате закрыто, результат появится в карточке прогона и в разделе «Прогоны»" });
      }
    } catch (e) { run.content = "Не удалось запустить агента: " + humanError(e); run.meta = { notice: { icon: "⚠" } }; toast(humanError(e), "danger"); }
    curJob = null; setBusy(false);
    render(); scrollDown(true); loadThreads(); loadQuota(); loadHitlQueue();
  }

  async function sendPrompt(text, принят) {
    text = (text || "").trim(); if (!text) return;
    if (busy) { toast("Дождитесь завершения текущего ответа", "warn"); return; }
    // Поле не очищается «авансом»: пока переписка не приняла сообщение, набранное остаётся на месте.
    // Прежде оно чистилось до запроса, и сбой создания чата терял текст без единого слова на экране.
    setBusy(true);                       // второй Enter, пока создаётся чат, не уходит дублем
    try { await ensureThread(text.slice(0, 50)); }
    catch (e) { setBusy(false); throw e; }    // набранное всё ещё в поле; ошибку покажет отправитель
    setBusy(false);
    const wasNew = messages.length === 0;
    messages.push({ role: "user", content: text, meta: {} });
    if (принят) принят();                // принято — только теперь поле можно освобождать
    const asst = { role: "assistant", content: "", meta: {} }; messages.push(asst); render(); scrollDown(true);
    // Стрим ищет цель ПЕРЕ-ЗАПРОСОМ на каждом дельта-токе: DOM мог перестроиться между
    // токенами (модульный кэш, poll-обновления). Старый захват .bub один раз и навсегда
    // приводил к тому, что текст не появлялся постепенно (мокап chat.tsx: msg-сетка).
    const цель = () => { const bubs = $("col").querySelectorAll(".msg-text.bub"); return bubs[bubs.length - 1]; };
    const el = цель();
    if (el) el.innerHTML = `<span style="display:inline-flex;gap:12px;align-items:center">${mascot("thinking", 26)}<span style="color:var(--ink-2)">думает…</span></span>`;
    curAbort = new AbortController(); setBusy(true);
    try {
      const resp = await fetch(ctx.base + M + "/threads/" + cur.id + "/send-stream", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ prompt: text, persona: persona(), deep: усиленный }), signal: curAbort.signal });
      if (!resp.ok || !resp.body) throw Object.assign(new Error("HTTP " + resp.status), { status: resp.status });
      const reader = resp.body.getReader(); const dec = new TextDecoder(); let buf = "";
      const caret = `<span style="display:inline-block;width:7px;height:15px;background:var(--accent-2);animation:ape-caret 1s steps(1) infinite;vertical-align:text-bottom"></span>`;
      while (true) {
        const { done, value } = await reader.read(); if (done) break;
        buf += dec.decode(value, { stream: true });
        let i;
        while ((i = buf.indexOf("\n\n")) >= 0) {
          const line = buf.slice(0, i).split("\n").find((l) => l.startsWith("data:")); buf = buf.slice(i + 2);
          if (!line) continue; let d; try { d = JSON.parse(line.slice(5).trim()); } catch { continue; }
          if (d.delta) { asst.content += d.delta; const tgt = цель(); if (tgt) { tgt.innerHTML = md(asst.content) + caret; scrollDown(false); } }
          else if (d.error) { const msg = d.error === "auth_required" ? humanError({ status: 401 }) : (d.error === "forbidden" ? "🛡 " + (d.message || "профиль недоступен вашей роли") : humanError(d.message || d.error)); asst.content = asst.content || ("Ошибка: " + msg); asst.meta = { notice: { icon: "⚠" } }; const errEl = цель(); if (errEl) errEl.textContent = asst.content; if (d.error === "auth_required") toast(msg, "warn", { action: { label: "Войти", run: () => ctx.login() } }); }
          else if (d.done && d.meta) asst.meta = d.meta;
        }
      }
    } catch (e) { if (e.name === "AbortError") asst.content += "\n\n⏹ остановлено"; else { asst.content = asst.content || ("Сбой: " + humanError(e)); asst.meta = { notice: { icon: "⚠" } }; } }
    // «length» — модель оборвана по лимиту длины, а не закончила: отметка уходит в meta, и чат
    // подписывает это под ответом вместо того, чтобы читать обрыв как законченную мысль.
    if (asst.meta && asst.meta.finish_reason === "length") asst.meta = { ...asst.meta, cut: true };
    curAbort = null; setBusy(false);
    // Команду, выданную вместо ответа, в переписке не показываем: вместо неё — кнопка запуска.
    takeWorkCmd(asst, text);
    render(); scrollDown(false);
    if (wasNew && cur.title === NEW_TITLE) { try { const a = await api(M + "/threads/" + cur.id + "/autotitle", { method: "POST" }); if (a.ok) cur.title = a.title; } catch { /* noop */ } }
    loadThreads(); loadQuota();
  }

  // ── шторка Инструменты / Агенты (1:1 из макета Overlays) ──
  let drTab = "tools", drAgTab = "mine";
  function openAgents(tab) { drTab = tab || "agents"; showDrawer(); renderDrawer(); const t = $(drTab === "tools" ? "drTabTools" : "drTabAgents"); if (t) t.focus(); }
  function drTabStyle(on) { return on ? "background:var(--panel);color:var(--ink);box-shadow:0 1px 2px rgba(0,0,0,.2)" : "background:transparent;color:var(--ink-2)"; }
  async function runRolesInThread(rl, task) {
    if (busy) { toast("Дождитесь завершения текущего ответа", "warn"); return; }
    closeDrawer(); await ensureThread(task.slice(0, 50));
    messages.push({ role: "user", content: "[роли] " + task, meta: {} });
    const run = { role: "assistant", content: "", meta: {} }; messages.push(run); render(); scrollDown(true);
    const bubs = $("col").querySelectorAll(".bub"); const el = bubs[bubs.length - 1];
    if (el) el.innerHTML = `<span style="display:inline-flex;gap:12px;align-items:center">${mascot("thinking", 26)}<span style="color:var(--ink-2)">роли работают…</span></span>`;
    setBusy(true, "роли");
    try { const r = await api(M + "/threads/" + cur.id + "/agents", { method: "POST", body: JSON.stringify({ task, roles: rl }) }); run.content = r.ok ? r.content : ("Ошибка: " + humanError(r.error)); }
    catch (e) { run.content = "Ошибка: " + humanError(e); }
    setBusy(false); render(); scrollDown(true); loadThreads(); loadQuota();
  }
  // ── Инструменты ABOP в шторке (ADR-101, срез 2): каталог отдела + запуск от человека ──
  function fileB64(f) {
    return new Promise((res, rej) => {
      const r = new FileReader();
      r.onload = () => res(String(r.result).split(",")[1] || "");
      r.onerror = () => rej(new Error("не читается файл"));
      r.readAsDataURL(f);
    });
  }

  // Краткая строка из ответа тула: тулы отвечают РАЗНЫМИ ключами (ответ, конвертировано,
  // строк, статус…), а человек читает строку, не JSON. Репорт 02.12 («влезает какой-то джсон,
  // кнопка пустить ничего не делает»): тул отработал, но файл неподдерживаемого формата ушёл
  // в «пропущены» — ни строки ответа, ни артефактов, и единственное, что видел человек, был
  // свёрнутый JSON. Ошибка тулa ДАННЫМИ (exit 0, ключ «ошибка») — тоже провал, а не «успех
  // с JSON»: фильтр таблиц и лимиты веба отказывают именно так.
  function tlКратко(res) {
    if (res == null) return { текст: "тул отработал — деталей нет, полный ответ под катом", провал: false };
    if (typeof res === "string") return { текст: res, провал: false };
    if (typeof res.ошибка === "string" && res.ошибка.trim()) return { текст: res.ошибка, провал: true };
    if (typeof res.ответ === "string" && res.ответ.trim()) return { текст: res.ответ, провал: false };
    const ч = [];
    const conv = res.конвертировано;
    if (conv && typeof conv === "object" && !Array.isArray(conv)) {
      const имена = Object.keys(conv);
      ч.push(имена.length ? "конвертировано: " + имена.join(", ") : "не конвертировано ни одного файла");
    }
    if (Array.isArray(res.распаковано)) ч.push("распаковано: " + (res.распаковано.join(", ") || "ничего"));
    if (Array.isArray(res.пропущены) && res.пропущены.length) ч.push("пропущены (формат не берёт): " + res.пропущены.join(", "));
    if (Array.isArray(res.ошибки) && res.ошибки.length) ч.push("ошибки: " + res.ошибки.join("; "));
    if (Number.isFinite(res.строк)) ч.push("строк: " + res.строк + (Number.isFinite(res.колонок) ? ", колонок: " + res.колонок : ""));
    if (Number.isFinite(res.страниц)) ч.push("страниц: " + res.страниц);
    if (Number.isFinite(res.статус)) ч.push("HTTP " + res.статус + (Number.isFinite(res.байт) ? ", " + res.байт + " байт" : ""));
    return { текст: ч.join(" · ") || "тул отработал — полный ответ под катом", провал: false };
  }

  function renderToolResult(r) {
    if (!r || r.ok === false) return `<div class="danger-ink tl-err">${esc((r && r.ошибка) || "тул не ответил")}</div>`;
    const arts = (r.артефакты || []).map((a) => `<button type="button" class="btn sm" data-art="${esc(a.id)}">📥 ${esc(a.имя)}${Number.isFinite(a.размер) ? " · " + (a.размер / 1024).toFixed(1) + " КБ" : ""}</button>`).join("");
    const lost = (r.потеряны || []).length ? `<div class="tl-note">Превысили кап и не сохранились: ${esc((r.потеряны || []).join(", "))}</div>` : "";
    // Ответ тулом человеком: короткая строка — крупно, полный JSON — свернут, а не в лицо
    // (репорт 02.12: «кликаешь — страшно становиться»)
    const { текст, провал } = tlКратко(r.результат);
    const head = провал
      ? `<div class="danger-ink tl-err">${esc(текст)}</div>`
      : `<div class="tl-answer">${esc(текст)}</div>`;
    return `<div class="tl-res">${head}
      <details class="tl-contract"><summary>полный ответ тула (JSON)</summary><pre>${esc(JSON.stringify(r.результат, null, 2))}</pre></details>${lost}${arts}</div>`;
  }

  // Поля тулов — понятная форма вместо сырого JSON (репорт владельца 02.12). Ключи = контракту
  // тулов (ops/toolbox/*/tool.py); файлы в карте не объявлены — их выбирают кнопкой, раннер
  // кладёт их в /work. Тул вне карты открывает запасное JSON-поле — контракт не теряется.
  const ТУЛ_ПОЛЯ = {
    "расчёт-python": [
      { k: "код", label: "Код на Python", type: "code", ph: "import json\nprint(json.dumps({'сумма': вход['a'] + вход['b']}))", req: true },
      { k: "вход", label: "Данные для кода (JSON)", type: "json", ph: '{"a": 40, "b": 2}' },
    ],
    "архивы-распаковка": [{ k: "пароль", label: "Пароль архива — если запакован", type: "text" }],
    "документы-конверт": [{ k: "в", label: "Формат результата", type: "choice", opts: ["md", "txt", "html", "docx"] }],
    "таблицы-сводка": [
      { k: "группировки", label: "Группировать по — колонки через запятую", type: "csv", ph: "регион, менеджер" },
      { k: "меры", label: "Меры: имя → колонка (JSON)", type: "json", ph: '{"сумма": "сумма", "количество": "количество"}' },
      { k: "фильтр", label: "Фильтр (без скобок и ;)", type: "text", ph: "регион = 'Москва'" },
      { k: "сортировка", label: "Сортировка", type: "text", ph: "сумма DESC" },
    ],
    "веб-запрос": [
      { k: "url", label: "Адрес", type: "text", ph: "https://www.cbr-xml-daily.ru/daily_json.js", req: true },
      { k: "метод", label: "Метод", type: "choice", opts: ["GET", "POST"] },
      { k: "параметры", label: "Query-параметры (JSON)", type: "json", ph: "{}" },
    ],
    "pdf-таблицы": [{ k: "страницы", label: "Страницы (all или 1-4)", type: "text", ph: "all" }],
  };

  function toolRunDialog(т) {
    const поля = ТУЛ_ПОЛЯ[т.id] || [{ k: "", label: "Вход JSON (у этого тула ещё нет формы)", type: "json", ph: "{}" }];
    // id полей — по индексу: у ключей тулов есть кириллица («в», «код»), она не дружит с id-lookup
    const вид = (f, i) => {
      const общий = `id="tlf_${i}" placeholder="${esc(f.ph || "")}"`;
      if (f.type === "choice")
        return `<select ${общий}>${(f.opts || []).map((o) => `<option value="${esc(o)}">${esc(o)}</option>`).join("")}</select>`;
      if (f.type === "code" || f.type === "json")
        return `<textarea ${общий} rows="${f.type === "code" ? 5 : 2}"></textarea>`;
      return `<input type="text" ${общий}/>`;
    };
    const ov = modal(`${esc(т.название)}`, `<div class="tl-form">
      <div class="tl-desc">${esc(т.описание || "")}</div>
      ${поля.map((f, i) => `<label class="tl-field"><span>${esc(f.label)}${f.req ? " · нужно" : ""}</span>${вид(f, i)}</label>`).join("")}
      <div class="tl-files"><input type="file" id="tlFile" multiple/>
        <button type="button" class="btn sm" id="tlPick">📎 Файлы для тула</button>
        <span class="tl-fnames" id="tlFnames"></span></div>
      ${т.контракт ? `<details class="tl-contract"><summary>контракт тула</summary><code>${esc(т.контракт)}</code></details>` : ""}
      <div id="tlRes"></div></div>`,
      async () => {
        const box = ov.querySelector("#tlRes");
        let вход = {};
        for (const [i, f] of поля.entries()) {
          const el = ov.querySelector("#tlf_" + i);
          const v = (el && el.value || "").trim();
          if (!f.k) {                          // запасной JSON-вход: тул без карты полей
            if (v) { try { вход = JSON.parse(v); } catch (e) { toast("Вход не JSON: " + e.message, "warn"); return false; } }
            continue;
          }
          if (!v) { if (f.req) { toast(`Заполните «${f.label}»`, "warn"); el && el.focus(); return false; } continue; }
          if (f.type === "json") { try { вход[f.k] = JSON.parse(v); } catch (e) { toast(`«${f.label}» не JSON: ${e.message}`, "warn"); el.focus(); return false; } }
          else if (f.type === "csv") вход[f.k] = v.split(",").map((s) => s.trim()).filter(Boolean);
          else вход[f.k] = v;
        }
        const файлы = {};
        for (const f of ov.querySelector("#tlFile").files) файлы[f.name] = await fileB64(f);
        box.innerHTML = `<div class="faint tl-note">Работаю — тул исполняется в песочнице ABOP…</div>`;
        let r;
        try { r = await api(M + "/abop-tools/run", { method: "POST", body: JSON.stringify({ тул: т.id, вход, файлы }) }); }
        catch (e) { box.innerHTML = `<div class="danger-ink tl-err">${esc(humanError(e))}</div>`; return false; }
        box.innerHTML = renderToolResult(r);
        box.querySelectorAll("[data-art]").forEach((x) => x.onclick = async () => {
          x.disabled = true; const t = x.textContent; x.textContent = "…";
          try {
            const s = await api(M + "/abop-artifact/" + encodeURIComponent(x.dataset.art) + "/save", { method: "POST" });
            if (s && s.ok) ctx.fileToast("Сохранено в «Загрузки»", s.path); else toast("Не удалось: " + ((s && s.error) || ""), "danger");
          } catch (e) { toast(humanError(e), "danger"); }
          x.disabled = false; x.textContent = t;
        });
        return false;   // модалку не закрываем: результат и артефакты остаются перед глазами
      }, "Пустить", { width: "560px", cancelLabel: "Закрыть" });
    const pick = ov.querySelector("#tlPick"), fin = ov.querySelector("#tlFile"), fnames = ov.querySelector("#tlFnames");
    if (pick) pick.onclick = () => fin.click();
    if (fin) fin.onchange = () => { fnames.textContent = Array.from(fin.files).map((f) => f.name).join(" · "); };
  }

  async function renderDrawer() {
    $("drTabTools").style.cssText += ";" + drTabStyle(drTab === "tools");
    $("drTabAgents").style.cssText += ";" + drTabStyle(drTab === "agents");
    $("drTabTools").onclick = () => { drTab = "tools"; renderDrawer(); };
    $("drTabAgents").onclick = () => { drTab = "agents"; renderDrawer(); };
    const b = $("drBody");
    if (drTab === "tools") {
      const tool = (glyph, title, note_, inner) => `<div style="padding:14px;border-radius:13px;background:var(--panel);border:1px solid var(--line);display:flex;flex-direction:column;gap:10px">
        <div style="display:flex;align-items:center;gap:10px"><span style="font-size:15px" aria-hidden="true">${glyph}</span>
          <span style="flex:1;display:flex;flex-direction:column;gap:2px"><span style="font-size:13px;font-weight:600">${title}</span><span style="font-size:11.5px;line-height:1.4;color:var(--ink-3)">${note_}</span></span></div>${inner || ""}</div>`;
      const fmts = ["md", "pdf", "docx", "xlsx"].map((f) => `<button type="button" class="expf chip" data-f="${f}" style="padding:6px 11px;font-weight:600">${f}</button>`).join("");
      b.innerHTML =
        tool(icon("clip", "lg"), "Вложения", "файлы → к сообщению, в контекст уходят при отправке", `<button type="button" id="tlRag" class="btn" style="border-color:var(--accent);background:var(--accent-bg);color:var(--accent-ink)">Прикрепить файлы</button>`) +
        tool(icon("ocr", "lg"), "Распознать", "скан или картинка → текст → в контекст чата", `<button type="button" id="tlOcr" class="btn">Открыть «Распознать»</button>`) +
        tool(icon("connectors", "lg"), "Источники", "коннекторы и рецепты ABOP, локальные файлы", `<button type="button" id="tlSrc" class="btn">Открыть «Источники»</button>`) +
        tool("📥", "Экспорт чата", "сохранить в «Загрузки»", `<div style="display:flex;gap:6px;flex-wrap:wrap">${fmts}</div>`);
      const fileIn = document.createElement("input"); fileIn.type = "file"; fileIn.accept = ".txt,.md,.csv,.json,.pdf,.docx,.xlsx"; fileIn.multiple = true; fileIn.style.display = "none"; b.appendChild(fileIn);
      b.querySelector("#tlRag").onclick = () => fileIn.click();
      fileIn.onchange = (e) => { closeDrawer(); stageFiles([...e.target.files]); e.target.value = ""; };
      b.querySelector("#tlOcr").onclick = () => { closeDrawer(); ctx.open("ocr"); };
      b.querySelector("#tlSrc").onclick = () => { closeDrawer(); ctx.open("connectors"); };
      b.querySelectorAll(".expf").forEach((x) => x.onclick = () => { closeDrawer(); exportThread(x.dataset.f); });
      // Каталог тулов ABOP: общие + своего отдела (чужих сервер не показывает — их для
      // пользователя не существует). Тот же реестр и та же песочница, что у агентов.
      const abopBox = document.createElement("div");
      abopBox.style.cssText = "display:flex;flex-direction:column;gap:8px";
      b.appendChild(abopBox);
      // Тулы ABOP — те же карточки, что и фиксированные инструменты выше (решение
      // владельца: единый вид, без заголовка-подсекции), иконка по id из сида,
      // незнакомым — шестерёнка. «ocr-скан» скрыт: дубль карточки «Распознать»
      // (модуль конвейера первички — единственный вход); тул остаётся агентам.
      const ТУЛ_ИКОНКА = { "расчёт-python": "ml", "архивы-распаковка": "download", "документы-конверт": "doc",
                           "таблицы-сводка": "board", "веб-запрос": "search", "pdf-таблицы": "doc" };
      const СКРЫТЫЕ_ТУЛЫ = new Set(["ocr-скан"]);
      // Каталог не должен исчезать из-за таймаута воркера (репорт 1.0.57: «инструменты не
      // подгружаются», сайдкар ждал /api/tools 30 с): последняя живая копия остаётся на
      // экране с пометкой сбоя, а тупика «текст ошибки и ни одной кнопки» больше нет.
      const нарисоватьТулы = (tl, tlErr) => {
        const видимые = tl.filter((t) => !СКРЫТЫЕ_ТУЛЫ.has(t.id));
        abopBox.innerHTML =
          (tlErr ? `<div class="danger-ink tl-err">${esc(tlErr)}</div>` : "") +
          (видимые.length
            ? видимые.map((t) => tool(icon(ТУЛ_ИКОНКА[t.id] || "gear", "lg"), esc(t.название), esc(t.описание || ""),
                `<button type="button" class="btn" data-tl="${esc(t.id)}">Запустить</button>`)).join("")
            : `<div class="faint tl-note">${tlErr ? "Каталог не загрузился — повторите через минуту." : "Каталог пуст: видны общие тулы и тулы вашего отдела."}</div>`) +
          (tlErr ? `<button type="button" class="btn sm tl-retry">${видимые.length ? "Обновить каталог" : "Повторить"}</button>` : "");
        abopBox.querySelectorAll("[data-tl]").forEach((x) => x.onclick = () => toolRunDialog(видимые.find((t) => t.id === x.dataset.tl)));
        const rt = abopBox.querySelector(".tl-retry"); if (rt) rt.onclick = () => загрузитьТулы();
      };
      const загрузитьТулы = async () => {
        if (_tlCache && _tlCache.length) нарисоватьТулы(_tlCache, "");
        else abopBox.innerHTML = `<div class="faint tl-note">Инструменты ABOP…</div>`;
        let tl = []; let tlErr = "";
        try {
          tl = await api(M + "/abop-tools");
          if (!Array.isArray(tl)) { tlErr = String((tl && tl.ошибка) || "каталог недоступен"); tl = []; }
        } catch (e) { tlErr = humanError(e); }
        if (!tlErr) _tlCache = tl;
        нарисоватьТулы(tlErr ? (_tlCache || []) : tl, tlErr);
      };
      await загрузитьТулы();
      return;
    }
    b.innerHTML = `<div class="faint">Загрузка агентов ABOP…</div>`;
    let cat = []; let err = "";
    try { cat = await api(M + "/abop-agents"); if (!Array.isArray(cat)) cat = []; } catch (e) { err = humanError(e); }
    if (cat.length) abopAgents = cat;
    const roleTxt = (ctx.roles && ctx.roles[0]) || "manager";
    const _mine = cat.filter((a) => a.owner), _common = cat.filter((a) => !a.owner);
    const _shown = drAgTab === "mine" ? _mine : _common;
    const _tab = (id, label, n) => `<button type="button" class="drAgTab chip${drAgTab === id ? " on" : ""}" data-t="${id}" style="flex:1;padding:7px;font-family:var(--ui);font-size:11.5px;font-weight:600">${label} · ${n}</button>`;
    const empty = err ? `<div class="danger-ink" style="font-size:12.5px">${esc(err)}</div>${!ctx.authed ? `<button type="button" id="drLogin" class="btn primary sm" style="align-self:flex-start">🔑 Войти в ABOP</button>` : ""}`
      : `<div style="font-size:12.5px;color:var(--ink-3)">${drAgTab === "mine" ? "У вас пока нет своих агентов — соберите в разделе «Мои агенты»." : "Нет общих агентов, доступных вашей роли."}</div>`;
    const catHTML = _shown.map((a) => `<label style="padding:13px;border-radius:13px;background:var(--panel);border:1px solid var(--line);display:flex;align-items:flex-start;gap:9px;cursor:pointer">
      <input type="radio" name="abopAgent" class="da" value="${esc(a.id)}" style="accent-color:var(--accent);margin-top:2px"/>
      <span style="display:flex;flex-direction:column;gap:3px;min-width:0">
        <span style="font-size:13px;font-weight:600">${esc(a.name)}${a.outward ? " 🛡" : ""}</span>
        <span style="font-size:11px;line-height:1.4;color:var(--ink-3)">${esc(a.family || "")}${a.role ? " · " + esc(a.role) : ""}${a.autonomy_max ? " · автономия " + esc(a.autonomy_max) : ""}</span>
        ${a.description ? `<span style="font-size:11px;line-height:1.4;color:var(--ink-2)">${esc(a.description)}</span>` : ""}
        ${(a.systems && a.systems.length) ? `<span style="font-size:11px;color:var(--accent-ink-2)">🔌 ${esc(a.systems.join(", "))}</span>` : ""}
      </span></label>`).join("") || empty;
    b.innerHTML = `<div style="display:flex;gap:6px;margin-bottom:2px">${_tab("mine", "Мои", _mine.length)}${_tab("common", "Общие", _common.length)}</div>
      <div style="display:flex;align-items:center;gap:10px;padding:10px 12px;border-radius:11px;background:var(--hover);border:1px solid var(--line)">
        <span style="font-size:11.5px;color:var(--ink-2)">видно по роли:</span><span style="font-family:var(--mono);font-size:11px;font-weight:600;color:var(--accent-ink-2)">${esc(roleTxt)}</span></div>
      <textarea id="drTask" rows="3" placeholder="Контекст/задача (необязательно): ссылка на документ, выделенный текст, уточнение…"></textarea>
      ${catHTML}
      <div style="display:flex;align-items:center;gap:9px;padding:9px 11px;border-radius:11px;background:var(--hover);border:1px solid var(--line)">
        <span style="flex:1;font-size:12px;color:var(--ink-2);line-height:1.4">Выберите агента — запуск пойдёт в чат</span>
        <button type="button" id="drRun" class="ico go" title="Запустить выбранного агента в чат" aria-label="Запустить выбранного агента в чат">${icon("play")}</button></div>
      <details><summary style="cursor:pointer;font-size:12px;color:var(--ink-3)">Быстрые роли (импровизация без данных)</summary><div style="margin-top:6px">${roles.map((r) => `<label style="display:flex;gap:8px;align-items:flex-start;padding:5px 0;font-size:12.5px"><input type="checkbox" class="rl" value="${esc(r.id)}"/><span><b>${esc(r.name)}</b> <span style="color:var(--ink-3)">${esc(r.brief)}</span></span></label>`).join("")}</div>
        <button type="button" id="drRunRoles" class="ico go" style="margin-top:6px" title="Запустить выбранные роли" aria-label="Запустить выбранные роли">${icon("play")}</button></details>`;
    if ($("inp").value.trim()) b.querySelector("#drTask").value = $("inp").value.trim();
    b.querySelectorAll(".drAgTab").forEach((x) => x.onclick = () => { drAgTab = x.dataset.t; renderDrawer(); });
    const dl = b.querySelector("#drLogin"); if (dl) dl.onclick = () => ctx.login();
    b.querySelector("#drRun").onclick = () => {
      const task = b.querySelector("#drTask").value.trim();
      const sel = b.querySelector(".da:checked");
      if (!sel) { toast("Выберите агента", "warn"); return; }
      runAbopAgentDeliver(sel.value, agentName(sel.value), task, "");
    };
    b.querySelector("#drRunRoles").onclick = () => {
      const task = b.querySelector("#drTask").value.trim();
      const rl = [...b.querySelectorAll(".rl:checked")].map((x) => x.value);
      if (!task || !rl.length) { toast("Укажите задачу и хотя бы одну роль", "warn"); return; }
      runRolesInThread(rl, task);
    };
  }

  // В PDF уходил только текст сообщений, а у карточки прогона текст — строка «[агент X] находок: N».
  // Собираем то же, что видно на экране: находки, доставку и решение.
  function exportText(m) {
    const ra = (m.meta && m.meta.run_agent) || null;
    if (!ra) return m.content;
    const out = [m.content];
    const fnd = ra.findings || [];
    if (fnd.length) {
      out.push(`Находки (${fnd.length}${ra.findings_total && ra.findings_total > fnd.length ? " из " + ra.findings_total : ""}):`);
      fnd.forEach((f) => out.push("  - " + cleanFinding(f)));
    }
    (ra.delivery || []).forEach((d) => out.push(`Доставка: ${d.channel || ""}${d.to ? " → " + d.to : ""} — ${d.mode || ""}`));
    if (ra.hitl_done) out.push("Решение: " + (ra.hitl_done === "approve" ? "подтверждено" : "отклонено"));
    Object.values(ra.cmd_results || {}).forEach((r) => out.push("Результат: " + (r.text || "") + (r.url ? " · " + r.url : "")));
    if (ra.run_id) out.push("Прогон: " + ra.run_id);
    return out.join(String.fromCharCode(10));
  }

  function openExport() {
    if (!cur) { toast("Сначала начните чат", "warn"); return; }
    const ov = modal("Экспорт чата в «Загрузки»", `<div style="display:flex;gap:8px;flex-wrap:wrap">
      <button type="button" class="btn" data-f="md">Markdown</button><button type="button" class="btn" data-f="pdf">PDF</button>
      <button type="button" class="btn" data-f="docx">Word</button><button type="button" class="btn" data-f="xlsx">Excel</button></div>`, null);
    ov.querySelectorAll("[data-f]").forEach((b) => b.onclick = async () => { ov.close(); await exportThread(b.dataset.f); });
  }
  async function exportThread(fmt) {
    if (!cur) { toast("Сначала начните чат", "warn"); return; }
    try {
      let r;
      if (fmt === "pdf") {
        if (!(window.ape && window.ape.exportPdf)) { toast("PDF доступен только в установленном приложении", "warn"); return; }
        const html = `<html><head><meta charset="utf-8"><style>body{font-family:sans-serif;padding:24px;color:#111}h2{margin:16px 0 4px;font-size:14px}</style></head><body><h1>${esc(cur.title)}</h1>${messages.map((m) => `<h2>${m.role === "user" ? "Вы" : "Ассистент"}</h2><div style="white-space:pre-wrap">${esc(exportText(m))}</div>`).join("")}</body></html>`;
        r = await window.ape.exportPdf(html, (cur.title || "chat").replace(/[^\w\-. ]/g, "_").slice(0, 60) + ".pdf");
      } else r = await api(M + "/threads/" + cur.id + "/export", { method: "POST", body: JSON.stringify({ format: fmt }) });
      if (r.ok) ctx.fileToast("Сохранено в «Загрузки»", r.path); else toast("Не удалось: " + (r.error || ""), "danger");
    } catch (e) { toast("Не удалось: " + humanError(e), "danger"); }
  }

  // v11.3: «Новый чат» — кнопка рейла (ядро, #newChat), доска — ссылка в шапке разговора (render).
  // Поле ввода растёт с текстом, как в мокапе (resize): капает 2 строки, максимум задан слоем.
  // Намерения от ядра/других модулей: новый чат, анализ выделенного (Ctrl+Shift+A), текст из
  // «Источников»/«Распознать», запуск агента из «Моих агентов» (D-H6, D-H8).
  async function handleIntent(it) {
    if (!it) return;
    if (it.newChat) { await newChat(); return; }
    if (it.analyze !== undefined) {
      const inp = $("inp"); const text = (it.analyze || "").trim();
      if (!text) { inp.focus(); inp.placeholder = "Выделите текст в Word/Excel/браузере и снова нажмите Ctrl+Shift+A"; toast("Ничего не выделено", "warn"); return; }
      const clip = text.length > 4000 ? text.slice(0, 4000) + "…" : text;
      if (!cur) await newChat();
      inp.value = "Проанализируй этот фрагмент:\n\n" + clip; inp.focus(); inp.scrollTop = inp.scrollHeight; renderAgentSuggest(inp.value); return;
    }
    if (it.attach) { await attachText(it.attach.name, it.attach.text); return; }
    // Запуск цепочки из «Автоматизаций»: визуальная механика прогона живёт здесь (шаги,
    // очередь, подтверждения) — раздел только передаёт цепочку и задачу.
    if (it.pipeline) { runPipeline(String(it.pipeline), String(it.task || "")); return; }
    // Новая задача с готовым текстом (мокап handover/projectChat): «передать агенту» из
    // карточки прогона приносит основание, «начать диалог» проекта — заготовку. Чат
    // открывается чистым, текст — в поле: человек видит, что уйдёт агенту, до отправки.
    if (it.newTask) {
      await newChat();
      const inp = $("inp");
      inp.value = String(it.newTask.text || "");
      renderAgentSuggest(inp.value);
      remember(LS_DRAFT, inp.value);
      inp.focus();
      return;
    }
    // Общая доска (мокап board13): витрина фактов из карточки прогона и разделов — приводим
    // в тот экран, где доска живёт, не открывая пустой разговор. Пульт зовёт область отдела.
    if (it.board) {
      if (it.board === "family" || it.board === "user") { boardKind = it.board; boardRows = []; }
      openBoard();
      return;
    }
    // Открыть НАЗВАННЫЙ чат: присмотр за папкой ведёт свой чат и обязан уметь привести в него.
    // Чат мог ещё не попасть в загруженный список — тогда перечитываем список и ищем снова.
    if (it.thread) {
      let t = threads.find((x) => String(x.id) === String(it.thread));
      if (!t) { await loadThreads(); t = threads.find((x) => String(x.id) === String(it.thread)); }
      if (t) await openThread(t);
      else toast("Этот чат не найден — возможно, он удалён", "warn");
      return;
    }
    if (it.runAgent) { await newChat(); runAbopAgentDeliver(it.runAgent.id, it.runAgent.name || agentName(it.runAgent.id), it.runAgent.task || "", it.runAgent.deliver || ""); return; }
  }
  root.addEventListener("ape:intent", (e) => handleIntent(e.detail));
  // Связь вернулась: перечитываем списки и очередь подтверждений, НЕ меняя открытый чат и набранный
  // текст. Переписку не перезагружаем — поток ответа мог идти в этот момент.
  root.addEventListener("ape:relink", () => { loadThreads(); loadHitlQueue(); loadSchedules(true); loadQuota(); loadBoard(true); });
  window.__apeAnalyze = (text) => handleIntent({ analyze: text });

  $("inp").onkeydown = (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); sendFromInput(); return; }
    // Запасной путь вставки: если сочетание перехватило другое приложение или окно потеряло
    // разрешение на буфер, Ctrl+V в поле ввода всё равно должен работать — читаем буфер сами.
    const paste = (e.ctrlKey || e.metaKey) && (e.key === "v" || e.key === "V" || e.key === "м" || e.key === "М");
    if (paste && window.ape && window.ape.clipboard) {
      const el = $("inp");
      window.ape.clipboard.readText().then((t) => {
        if (!t) return;
        // Вставляем только если браузер этого не сделал сам: иначе текст удвоится.
        if (el.value === _pasteBefore) {
          const a = el.selectionStart || 0, b = el.selectionEnd || 0;
          el.value = el.value.slice(0, a) + t + el.value.slice(b);
          el.selectionStart = el.selectionEnd = a + t.length;
          remember(LS_DRAFT, el.value);
        }
      }).catch(() => {});
      _pasteBefore = el.value;
    }
  };
  // Подсказка там, где человек печатает: поток нативный, команда для подбора не нужна — о ней и не говорим.
  // оно выглядит как «подбор перестал работать».
  try { $("inp").placeholder = "Опишите задачу или спросите · агент подберётся сам · /report — отчёт прогона"; } catch { /* не критично */ }
  // Тогл режима ответа (возврат из ТЗ v11, modeBtn13): «обычный» — встроенный лимит ответа и
  // рассуждения, «усиленный» — втрое больше. Выбор переживает перезапуск и уходит с каждым
  // сообщением; лимит поднимает сервер (ABOP_CHAT_MAX_TOKENS × 3).
  const DEEP_LS = "ape_chat_deep";
  let усиленный = false;
  try { усиленный = localStorage.getItem(DEEP_LS) === "1"; } catch { /* приватное окно */ }
  const modeUI = () => {
    const f = $("mode13flash"), d = $("mode13deep");
    if (f) f.classList.toggle("on", !усиленный);
    if (d) d.classList.toggle("on", усиленный);
  };
  $("mode13flash").onclick = () => { усиленный = false; try { localStorage.setItem(DEEP_LS, "0"); } catch { /* приватное окно */ } modeUI(); };
  $("mode13deep").onclick = () => { усиленный = true; try { localStorage.setItem(DEEP_LS, "1"); } catch { /* приватное окно */ } modeUI(); };
  modeUI();
  $("inp").oninput = () => {
    // рост поля с текстом (мокап resize): высота по содержимому, потолок задаёт дизайн-слой
    const t = $("inp"); t.style.height = "auto"; t.style.height = Math.min(t.scrollHeight, 168) + "px";
    clearTimeout(_sugTimer); _sugTimer = setTimeout(() => { renderAgentSuggest($("inp").value); remember(LS_DRAFT, $("inp").value); }, 280);
  };
  setBusy(false);
  render(); renderTools();            // первый экран сразу: шаблоны + живой композер
  применитьЯщик();                    // ящик инструментов: колонка на широком окне, шторка на узком
  await loadThreads();
  const intent = ctx.takeIntent ? ctx.takeIntent() : null;
  if (!(intent && (intent.newChat || intent.runAgent || intent.newTask))) {
    // Куда вернуться: в тот чат, что был открыт. Пометка «новый» означает, что человек начинал
    // новый чат и ещё ничего не отправил — его и оставляем пустым, а не подменяем свежим из списка.
    const last = recall(LS_OPEN);
    const prev = last && last !== NEW_MARK ? threads.find((x) => String(x.id) === last) : null;
    if (prev) await openThread(prev);
    else if (!last && threads.length) await openThread(threads[0]);
  }
  const draft = recall(LS_DRAFT);
  if (draft && $("inp") && !$("inp").value) $("inp").value = draft;
  loadSchedules(false); loadPipelines(); loadQuota(); loadHitlQueue(); loadBoard(true); loadMyTiles();
  catalogs.then(() => { renderTools(); if (messages.length) render(); });   // подписи навыков/агентов, когда каталоги доехали
  if (intent) handleIntent(intent);
  if (window.__apeSchedTimer) clearInterval(window.__apeSchedTimer);
  window.__apeSchedTimer = setInterval(() => { if (root.isConnected) { loadSchedules(true); loadHitlQueue(); } else clearInterval(window.__apeSchedTimer); }, 60000);
}
