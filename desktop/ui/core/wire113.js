// core/wire113.js — живой слой мокап-оболочки v11.3 (разворот 14.12, слово владельца:
// «взять мокап полностью и прикрутить ручки там, где они есть»).
import { intake, intakeQuestion } from "./documentIntake.js";
import { printDocument } from "./print.js";
import { evidence09, evidenceSections09, evidenceText09, safeSource09 } from "./evidence09.js";
//
// Глобальная лексика boot113 (классический скрипт) — объявлена линтеру: модуль её
// читает и подменяет, ESLint по умолчанию её не видит (sourceType: module).
/*global chRow13:writable, history111, pinIcon */
/*global A, act, action13, agent13, all, anchor12, automations, b, badge, box, box10, c, cabinet13, cards, chOpen13, chRender13, chatCard, chatDeep13, choose, chrome, client13, clients, d, dayCounts, decisions13, dept, deptNames, display8, doc13, download10, draft8, draft14, empty, entry, esc, fav, filterRows, findings, flash13, focusChat, fresh, glyph, group13, health14, help8, ic, id, incoming13, inspect13, issues, lastCase13, layers111, ln, log13, modal, money, note, notify12, nums, orgs, origin12, out, page13, periods, primary, projectNames, ready, ready12, refreshChBlock13, render, reset13, resumeBar13, route12, row10, rows, rquery, rtype, runsList13, saved, sel, send, show13, sort10, source111, sourceSet, sources, sourcesPanel, sp, status111, stepView, systems13, tab, tabs, tag, threads, urls13, view, warn, select, apeIcon, fmtT13, kitAssets*/
// Разделение труда: boot113.js (мокап) — ВСЯ вёрстка, примитивы, состояния, навигация;
// этот модуль — только данные и действия: вход, чаты, отправка (стрим), агенты, очередь
// решений, расход. Глобалы мокапа (threads, A, c, act, send, chrome, count) видны отсюда
// по имени (глобальная лексика классического скрипта) — их и подменяем.
//
// Правило слоя: не рисовать ничего своего, кроме живых чисел в мокаповские узлы.
// Чего в мокапе нет — не добавляем; чего нет на сервере — остаётся мокапом с пометкой.
// Веб-версия десктопа (вход из браузера, 15.12): UI без ?api= и не с локальной машины ходит
// в ТОТ ЖЕ origin — платформа держит контракт /api/modules/* (server/routes/desktop_compat.py).
// Приложение всегда передаёт ?api= (electron/main.js), без сети — сайдкар на 127.0.0.1:8799:
// режимы не смешиваются, ветка определяется один раз при старте.
const API_PARAM13 = new URLSearchParams(location.search).get("api");
const WEB = !API_PARAM13 && location.protocol.startsWith("http")
  && !["localhost", "127.0.0.1"].includes(location.hostname);
const API = API_PARAM13 || (WEB ? "" : "http://127.0.0.1:8799");
const M = "/api/modules/chat";
// ── тексты ответов: маркдаун модели → аккуратный HTML без звёздочек ──────────────────────────────
// Слово владельца 21.12: «исправь отображение вывода, убрав * знаки — уж сильно бесят».
// Модель пишет **жирный**, *курсив*, `код`, «### заголовок» и списки «* пункт» — в чате это
// показывалось сырым текстом (esc). Здесь только безопасная разметка поверх уже экранированного
// текста: html из ответа не исполняется, одиночные маркеры на экране не остаются.
function md13(t) {
  let h = esc(String(t == null ? "" : t));
  const коды = [];
  h = h.replace(/```[\w+-]*\n?([\s\S]*?)```/g, (_m, c) => { коды.push(c.replace(/\n$/, "")); return "\uE000" + (коды.length - 1) + "\uE000"; });
  h = h.replace(/`([^`\n]+)`/g, "<code>$1</code>");
  h = h.replace(/^[ \t]{0,3}#{1,6}[ \t]+(.+)$/gm, "<b>$1</b>");
  h = h.replace(/^([ \t]*)[*•][ \t]+/gm, "$1• ");
  h = h.replace(/\*\*([^*\n]+?)\*\*/g, "<b>$1</b>");
  h = h.replace(/(^|[^\w*])\*([^\s*][^*\n]*?[^\s*]|[^\s*])\*(?![\w*])/g, "$1<i>$2</i>");
  h = h.replace(/\*\*/g, "");                                // непарные маркеры (середина стрима)
  return h.replace(/\uE000(\d+)\uE000/g, (_m, n) => '<span style="white-space:pre-wrap;font-family:var(--mono)">' + коды[+n] + "</span>");
}
window.md13 = md13;

// ── вход веб-версии: пароль → токены (access живёт ~5 минут, продлеваем refresh-ом) ────────────
function tok13() { return { a: localStorage.getItem("abop113.atok") || "", r: localStorage.getItem("abop113.rtok") || "" }; }
function tokSave13(a, r) {
  localStorage.setItem("abop113.atok", a || "");
  localStorage.setItem("abop113.rtok", r || "");
}
async function webLogin13(un, pw) {
  // Порядок входа — не гадание, а договорённость установки (перевёрнута 16.12 с заведением
  // организации, до этого каноном был аккаунт приложения): сначала УЧЁТНАЯ ЗАПИСЬ ОРГАНИЗАЦИИ
  // (/api/auth/login, realm abop) — в ней с 16.12 живут учётки ABOP и их история чатов; затем,
  // только если организации нет (501), — аккаунт приложения (ABOP_DESKTOP_KC: тот же Keycloak,
  // что у сайдкара). Контур без организации решает одна ветка — вход остаётся идемпотентным.
  const пост13 = (путь) => fetch(API + путь, { method: "POST",
    headers: { "Content-Type": "application/json" }, body: JSON.stringify({ username: un, password: pw }) });
  const слить13 = async (р, путь) => {
    const d = await р.json().catch(() => null);
    if (!р.ok) throw Object.assign(new Error((d && (d.detail || d.error)) || "неверный логин или пароль"), { status: р.status, путь: путь });
    tokSave13(d.access_token, d.refresh_token);
    localStorage.setItem("abop113.kc", путь);      // где живёт refresh: организация или приложение
    return d;
  };
  let отказ13 = null;
  try { return await слить13(await пост13("/api/auth/login"), "local"); }
  catch (е) { отказ13 = е; }
  // Отказ организации, кроме «не заведена» (501), — честный: неверный пароль (401) или
  // недоступный сервер входа (502) НЕ подменяются аккаунтом приложения — подмена делала
  // «залогинился — стал другим человеком, истории нет» (случай Димы 15.12).
  if (отказ13.status !== 501) throw отказ13;
  try {
    const d = await слить13(await пост13("/api/modules/auth/login"), "desktop");
    d.приложение13 = true;   // вошли без организации — экран входа скажет об этом словами
    return d;
  } catch (е) {
    if (е.status === 501 && отказ13) throw отказ13;   // обе ветки не заведены — отказ организации
    throw е;
  }
}
async function webRefresh13() {
  const { r } = tok13();
  if (!r) return false;
  // refresh продлевает ту пару, которой вошли: токен приложения — в Keycloak приложения,
  // локальный — в /api/auth/refresh. Смешение не молчит: refresh-грант чужого realm даёт 400.
  const путь = localStorage.getItem("abop113.kc") === "desktop" ? "/api/modules/auth/refresh" : "/api/auth/refresh";
  try {
    const resp = await fetch(API + путь, { method: "POST",
      headers: { "Content-Type": "application/json" }, body: JSON.stringify({ refresh_token: r }) });
    if (!resp.ok) return false;
    const d = await resp.json();
    tokSave13(d.access_token, d.refresh_token || r);
    return !!d.access_token;
  } catch { return false; }
}

// ── API-клиент ──────────────────────────────────────────────────────────────────────────────────
export async function api(path, opts = {}) {
  const { _retry13, ...чистые } = opts;
  const заголовки = { "Content-Type": "application/json", ...(opts.headers || {}) };
  if (WEB) { const { a } = tok13(); if (a) заголовки.Authorization = "Bearer " + a; }
  let r;
  try { r = await fetch(API + path, { ...чистые, headers: заголовки }); }
  catch { throw Object.assign(new Error("движок недоступен"), { status: 0 }); }
  // access живёт ~5 минут: первый 401 — тихо продлеваем и пробуем ещё раз; экран входа
  // покажет ветка ниже, только когда и refresh не спас (та же логика, что в send-stream)
  if (r.status === 401 && WEB && !_retry13 && !path.startsWith("/api/auth/")) {
    if (await webRefresh13()) return api(path, { ...opts, _retry13: true });
  }
  const txt = await r.text();
  let data = null;
  try { data = txt ? JSON.parse(txt) : null; } catch { data = null; }
  if (!r.ok) {
    // 401 посреди работы = сессия умерла: тихо перепроверяем и возвращаем экран входа,
    // не молотя модалкой на каждый запрос (флажок + «/api/auth/» не трогаем — там сам вход)
    if (r.status === 401 && !path.startsWith("/api/auth/") && !auth40113) {
      auth40113 = true;
      setTimeout(async () => { await authRecover13(); auth40113 = false; }, 400);
    }
    const detail = (data && (data.error || data.detail || data.message)) || txt.slice(0, 200) || r.statusText;
    throw Object.assign(new Error(String(detail)), { status: r.status });
  }
  return data;
}

// 401 посреди работы: тихо перепроверяем и возвращаем экран входа, не молотя модалкой на каждый
// запрос (флажок + «/api/auth/» не трогаем — там сам вход)
async function authRecover13() {
  await checkMe();
  if (ME && !ME.authed) { gate13(true); if (!modal.open) loginModal(); return; }
  if (ME && ME.authed && !WEB && !legacyOut13) {
    // Сайдкар держит сессию, которую платформа не признаёт: старый вход аккаунтом приложения
    // (курсовой Keycloak) при живом организационном. Сайдкар 1.0.71 этого не различает — «вошёл»,
    // а каждая ручка отказывает, и человек не видит свои чаты (жалоба 19.12). Забываем сессию
    // сами и просим войти учёткой организации (слово 19.12 «перевести всех на кейлок АБОП»)
    legacyOut13 = true;
    await api("/api/auth/logout", { method: "POST" }).catch(() => null);
    ME = { authed: false };
    gate13(true);
    loginModal("Старый вход (аккаунт приложения) больше не действует: вход — только учётной записью "
      + "организации ABOP. Войдите почтой и паролем ABOP — чаты и прогоны будут ваши.");
  }
}

// ── состояние живого слоя ────────────────────────────────────────────────────────────────────────
let ME = null;
let auth40113 = false;                 // 401-восстановление входа уже взведено
let legacyOut13 = false;               // чужую (курсовую) сессию сайдкара уже погасили
const liveIds = new WeakMap();      // мокаповский тред → живой id
const liveAIds13 = [];              // A[j] → agent_id (живые агенты; для запуска из чата)
// Быстрый старт чата (слово владельца 14.12): недавние агенты + избранные звёздочкой.
// Живут в localStorage по agent_id — индексы A меняются при каждой загрузке.
const liveAStars13 = new Set(ls13("abop113.astars", []));
let liveARecent13 = ls13("abop113.arecent", []);
function liveARemember13(agent_id) {
  if (agent_id == null) return;
  liveARecent13 = [agent_id, ...liveARecent13.filter((x) => x !== agent_id)].slice(0, 8);
  prefSave13("abop113.arecent", liveARecent13);
}
const liveMsgRun13 = new Map();     // id сообщения → {run_id, agent_id, agent_name} (карточка прогона)
const liveJob13 = new Map();        // id сообщения → {job_id, agent_id, thread_id} (идущий прогон)
const preparing13 = new WeakSet();
const pendFiles13 = new Map();      // черновик без нити → [{name, file}] (загрузятся с первым поручением)
let deleteTarget13 = null;

// Конверсия живых сущностей в форму мокапа. Мокап рисует как умеет — наша задача,
// чтобы поля совпали, а не чтобы рисовалось по-своему.
function toThread(t) {
  const th = { agent: -1, org: liveNoOrg13, per: liveAnyPer13, title: t.title || "Новый чат",
    src: [], draft: "", files: [], messages: [] };
  const ф = liveChFlags13[t.id];            // звезда/булавка — личные, живут в localStorage
  if (ф) { th.star = !!ф.star; th.pin = !!ф.pin; }
  liveIds.set(th, t.id);
  return th;
}
function toMessages(list) {
  const out = [];
  for (const m of (list || [])) {
    // i: 0 — Ассистент (мокаповский glyph()/chatCard() читают A[i][1], индекса -1 нет);
    // org/per — «Без клиента · Любой»: контекста у живого чата в этих сообщениях нет
    const база = { i: 0, org: liveNoOrg13, per: liveAnyPer13, src: [], files: [], model: 0, status: "done", q: "", answer: "" };
    // карточка прогона (meta.run_agent): ответ агента становится ответом на поручение,
    // сообщение получает поля прогона — бейдж, цену и ручки (detail/schedule/export)
    const ra = (m.meta || {}).run_agent;
    const ap = (m.meta || {}).auto_pick13;
    if (ap) {                       // карточка автоподбора — служебная заметка нити, не текст модели
      if (ap.вид && !ap.закрыта)
        out.push({ ...база, id: m.id, q: String(ap.текст || ""), plain13: 0, pick13: ap, pickNote13: m.id });
      continue;                     // закрытая карточка в историю не возвращается
    }
    if (m.role === "user") out.push({ ...база, id: m.id, q: String(m.content || ""), plain13: 1 });
    else if (ra) {
      const пр = { oddcReview: ra.oddc_review, tools13: журналПрогона13(ra), runState: ra.verdict && ra.verdict.ok === true ? "clean" : ra.verdict && ra.verdict.ok === false ? "partial" : null,
        cost: +(ra.cost_rub || 0), i: Math.max(aIndexOf(ra.agent_name || ra.agent_id), 0) };
      const цель = out.length && !out.at(-1).answer ? out.at(-1) : null;   // ответ на своё поручение
      const idСообщ = цель ? цель.id : m.id;
      liveMsgRun13.set(idСообщ, { run_id: ra.run_id, agent_id: ra.agent_id, agent_name: ra.agent_name });
      if (цель) { цель.answer = String(m.content || ""); цель.aid = m.id; цель.plain13 = 0; Object.assign(цель, пр); }
      else out.push({ ...база, id: m.id, answer: String(m.content || ""), ...пр });
    }
    else {
      // kb_chunks в meta: сколько кусков личной базы влилось в этот ответ (подпись на карточке);
      // meta.tools — журнал инструментов ответа (tool_done из /api/chat/stream): карточки перед текстом
      const kb = +((m.meta || {}).kb_chunks || 0);
      const тулы = Array.isArray((m.meta || {}).tools) && m.meta.tools.length ? m.meta.tools : undefined;
      if (out.length && !out.at(-1).answer) { out.at(-1).answer = String(m.content || ""); out.at(-1).aid = m.id; out.at(-1).plain13 = 1; if (kb) out.at(-1).kb13 = kb; if (тулы) out.at(-1).tools13 = тулы; }
      else out.push({ ...база, id: m.id, answer: String(m.content || ""), plain13: 1, kb13: kb || undefined, tools13: тулы });
    }
  }
  return out;
}

// Живое сообщение БЕЗ прогона — это просто текст ассистента. Мокаповские ручки под таким
// ответом («Как получено?», «Сделать регулярным», «Ещё ⌄») ведут в демо-карточку прогона —
// в обычной работе чата открывалась демо-модалка «проверки документов» (жалоба 15.12).
// У живого текста ручки другие (15.12, слово владельца): иконки-действия под ответом —
// скопировать / регенерировать / в личную базу / скачать (md · docx · pdf). Отметка
// «скопировано» — прямо на кнопке, тост не нужен.
const superReady12 = ready12;
ready12 = (m) => m.plain13
  ? (quiz13(m.answer) ? викторинаКарточка13(m) : "<p class='details'>" + md13(String(m.answer || "")) + "</p>")
    // личная база повлияла на ответ — говорим это прямо, а не оставляем догадываться
    + (m.kb13 ? '<div class="thin" style="padding:1px 0 8px">Личная база · в контексте '
      + m.kb13 + " " + скл13(m.kb13, "кусок", "куска", "кусков") + " поиска</div>" : "")
    + (!m.column13 && !m.intake13 && !m.intakeBlocked13 && String(m.answer || "").trim().length
      ? '<div class="acts13">'
        + b("copyMsg13:" + m.id, "", "copy", "", "Скопировать ответ")
        + b("regen13:" + m.id, "", "refresh", "", "Регенерировать: отправить поручение заново")
        + b("kbMsg13:" + m.id, "", "doc", "", "Сохранить в личную базу")
        + b("dlMsg13:" + m.id, "", "download", "", "Скачать: md / docx / pdf")
        + "</div>"
      : "")
  : superReady12(m);

// ── карточка живого сообщения (15.12, слово владельца, две правки) ─────────────────────────────
// (1) ответ БЕЗ агента — простым стримом: текст растёт под строкой размышления (курсор, как в
// мокапе диалога), без каркаса карточки прогона и шапки «клиент · период · источники»;
// (2) строка размышления и ход выполнения — bleed13 по ширине КОЛОНКИ ОТВЕТОВ (вечер 15.12,
// слово владельца: «растянуто на весь экран — плохо, ширина как у ответа модели»; прежде было
// на всю ширину окна). Каркас карточки остаётся у прогонов агентов.
const superChatCard = chatCard;
chatCard = (m) => (m.intakeNotes13?.length ? '<div class="msg12"><div class="details"><b>Данные и ограничения</b><br>'
  + m.intakeNotes13.map(esc).join("<br>") + "</div></div>" : "") + (m.pick13 ? (m.pick13.закрыта ? "" : livePickCard13(m))
  : m.plain13 ? livePlainCard13(m)
  : m.status === "running" ? liveRunCard13(m)
  : superChatCard(m)) + (m.oddcReview ? reviewCard13(m) : "");

function reviewCard13(m) {
  const q = m.oddcQuestion;
  const button = (action, label) => b(action + ":" + m.id, label, "", "link", label);
  let html = "";
  if (m.oddcBusy) html = "Проверяю решения…";
  else if (!q) html = button("oddcOpen", "Разобрать спорные операции ОДДС");
  else {
    const d = q.conditions;
    html = `<b>${esc(q.date)} · ${esc(q.document)} · ${esc(q.amount)} руб.</b><br>`
      + [d.организация, d.направление, d.статья, d.контрагент, d.назначение,
        `Счёт ${d.счёт}, корр. ${d.счёт_контрагента}`, d.банк_счёт, d.банк || "Без вида операции банка"].map(esc).join(" · ");
    if (!m.oddcCode) {
      html += "<p>К какой строке формы отнести операцию?</p>" + Object.entries(q.options).map(([code, name], i) =>
        b(`oddcPick:${m.id}:${i}`, esc(code + " — " + name), "", "link", "Выбрать строку")).join("<br>");
    } else {
      html += `<p>Запомнить для меня строку ${esc(m.oddcCode)} — ${esc(q.options[m.oddcCode])}? `
        + "В следующих расчётах должны совпасть все показанные условия, кроме даты, документа и суммы. Готовый отчёт не изменится.</p>"
        + button("oddcSave", "Подтвердить и запомнить") + button("oddcBack", "Назад");
    }
    html += button("oddcSkip", "Оставить спорной");
  }
  return '<div class="msg12"><div class="details">' + esc(m.oddcNote || "") + "<br>" + html + "</div></div>";
}

async function reviewAction13(m, action, index) {
  if (!m || m.oddcBusy) return;
  const run_id = liveMsgRun13.get(m.id)?.run_id;
  if (!run_id) return;
  const q = m.oddcQuestion;
  if (action === "oddcPick") m.oddcCode = Object.keys(q.options)[index];
  else if (action === "oddcBack") m.oddcCode = null;
  else {
    m.oddcBusy = true;
    render("chat");
    try {
      if (action !== "oddcSkip") {
        const save = action === "oddcSave";
        const data = await api(M + "/oddc-review", { method: "POST", body: JSON.stringify({ run_id,
          ...(save ? { key: q.key, code: m.oddcCode, remember: true } : {}) }) });
        if (save && data?.version) m.oddcNote = `Сохранена версия №${data.version}. Для применения запустите расчёт заново.`;
        else if (!save && Array.isArray(data?.questions)) m.oddcQueue = data.questions;
        else throw Error(data?.error || "Проверьте доступ и актуальность решения.");
      }
      m.oddcCode = null;
      m.oddcQuestion = m.oddcQueue.shift();
      if (!m.oddcQuestion) {
        m.oddcReview = false;
        notify12(m.oddcNote || "Нет новых решений. Отчёт не изменён.");
      }
    } catch (e) { m.oddcNote = "Не удалось завершить действие. " + e.message; }
    finally { m.oddcBusy = false; }
  }
  render("chat");
}
function liveRunCard13(m) {        // агент работает: запрос-плашка + строка размышления во всю ширину
  return '<div class="msg12" id="msg12-' + m.id + '"><div class="reply">' + esc(m.q) + "</div>"
    + '<div class="bleed13">' + stepView(m) + "</div></div>";
}
function livePlainCard13(m) {      // без агента: стрим текстом, каркас карточки не рисуем
  const основа = '<div class="msg12" id="msg12-' + m.id + '"><div class="reply">' + esc(m.q) + "</div>";
  if (m.status === "running")
    return основа + тулЖурнал13(m) + '<div class="bleed13">' + stepView(m) + "</div>"
      + '<div class="plain13"><p class="details">' + md13(String(m.answer || ""))
      + '<span class="cursor13"></span></p></div></div>';
  return основа + тулЖурнал13(m) + '<div class="plain13">' + ready12(m) + "</div></div>";
}
// ── журнал инструментов ответа (server/chat_tools.py): человек подключил к вопросу инструмент —
// модель вызывает его ДО текста, и в карточке этот вызов виден строкой выше ответа: что звали,
// с какими входом, чем кончилось, что за данные принёс (свёрнуто) и какие артефакты остались.
// Пока инструмент работает — строка «работает…»; событие tool_done превращает её в итог.
const ИСХОД_ТУЛА13 = { ok: "готово", dry_run: "подготовлено, не выполнено", blocked: "заблокировано", denied: "не разрешён", error: "ошибка" };
// png_base64 тира 2 (QR): тул отдаёт картинку рядом с текстом — событие tool_done несёт её
// ОТДЕЛЬНЫМ полем, в текст ответа она не попадает. В src уходит только валидный base64
// (алфавит и потолок длины) — чужая строка не рвёт разметку и не раздувает карточку.
function qrImg13(б64) {
  if (typeof б64 !== "string" || !б64) return "";
  const д = б64.replace(/\s+/g, "");
  return (д.length >= 64 && д.length <= 2e6 && /^[A-Za-z0-9+/]+={0,2}$/.test(д))
    ? '<img class="qrImg13" alt="QR-код" loading="lazy" src="data:image/png;base64,' + д + '">' : "";
}
function тулСтрока13(з) {
  const args = Object.entries(з.args || {}).map(([k, v]) => k + ": " + (typeof v === "string" ? v : JSON.stringify(v))).join(" · ").slice(0, 140);
  const bad = !з.идёт && ["error", "blocked", "denied"].includes(з.исход);
  const png = qrImg13(з.png_base64);
  const рез = (!з.идёт && з.результат)
    ? '<details class="tlDet13"><summary>данные инструмента</summary><pre class="v8box">' + esc(String(з.результат).slice(0, 1200)) + "</pre></details>" : "";
  const арты = (з.артефакты || []).map((а) => entry("toolSave13:" + encodeURIComponent(а.id) + ":" + encodeURIComponent(String(а.имя || а.id)),
    String(а.имя || а.id), "артефакт · в «Загрузки»", "download")).join("");
  return '<div class="tlRow13' + (bad ? " bad13" : "") + '">' + ic(з.иконка || "gear") + '<span class="col"><b>' + esc(з.название || з.tool || "")
    + "</b><small>" + esc(з.идёт ? "работает…" : (ИСХОД_ТУЛА13[з.исход] || з.исход || "")) + (args ? " · " + esc(args) : "")
    + "</small></span></div>" + (png ? '<div class="tlImg13">' + png + "</div>" : "") + рез + арты;
}
function журналПрогона13(run) {
  const шаги = (run.tool_usage || []).filter(x => x.инструмент && !x.инструмент.startsWith('остановка:'));
  return шаги.map(x => ({ название: `${thrToolCard13(x.инструмент)?.title || x.инструмент} · ${x.вызовов}`,
    исход: x.ошибок ? 'error' : 'ok' }));
}

function тулЖурнал13(m) {
  return (m.tools13 && m.tools13.length) ? '<div class="toolLog13">' + m.tools13.map(тулСтрока13).join("") + "</div>" : "";
}

// ── вопрос викториной (слово владельца 20.12: «допрос в чате — вопросами викторины, как в других
// чатах, дизайн на примитивах ABOP»). Навык допроса пишет ход строго (skills/grill-me/SKILL.md):
// «Вопрос N из M · тема», текст вопроса, варианты «А) …» — один вопрос за ход. Чат узнаёт форму
// в готовом ответе и рисует варианты кнопками: клик отправляет вариант текстом следующим
// сообщением, модели не надо разгадывать «б». Форму задаёт навык и передаёт модели; чат её только
// показывает. Пока ответ идёт стримом — текст как есть: кнопки по обрывку ложные.
const QUIZ_HEAD13 = /^Вопрос\s+(\d+)\s+из\s+(\d+)(?:\s*[·:.—–-]\s*(.*))?$/;   // тема может отсутствовать
const QUIZ_OPT13 = /^([А-ЯЁA-Zа-яё])[.)]\s*(\S.*)$/;                           // строчная «а)» — тоже вариант
function quiz13(текст) {
  const строки = String(текст || "").replace(/\r\n?/g, "\n").split("\n");
  const чистая = (л) => л.replace(/\*\*(.+?)\*\*/g, "$1").replace(/^[\s*_>]+/, "").replace(/[*_]+$/, "").trim();   // обломки маркдауна модель всё же пишет
  const от = строки.findIndex((л) => QUIZ_HEAD13.test(чистая(л)));
  if (от < 0) return null;
  const [, n, всего, тема] = чистая(строки[от]).match(QUIZ_HEAD13);
  const вопрос = [];
  let i = от + 1;
  for (; i < строки.length && !QUIZ_OPT13.test(чистая(строки[i])); i++) if (строки[i].trim()) вопрос.push(чистая(строки[i]));
  const варианты = [];
  for (; i < строки.length; i++) {
    const м = чистая(строки[i]).match(QUIZ_OPT13);
    if (!м) break;
    варианты.push({ буква: м[1].toUpperCase(), текст: м[2].trim() });
  }
  if (варианты.length < 2) return null;                       // одинокий «А)» — не викторина, а перечень
  const хвост = [];
  for (; i < строки.length; i++) {
    const л = чистая(строки[i]);
    if (л && !/^Свой вариант(\s|$|—|-)/.test(л)) хвост.push(л);   // «свой вариант» у карточки свой, под кнопками
  }
  return { n: +n, всего: +всего, тема: тема.trim(), вопрос: вопрос.join("\n"), варианты, хвост: хвост.join("\n"),
    до: строки.slice(0, от).map(чистая).filter(Boolean).join("\n") };
}
// кнопки живы, только пока это последний ответ нити и ничего не идёт: ответ на старый вопрос — новый ход
function quizАктивен13(m) {
  return !!m && m.status === "done" && c.messages.at(-1) === m && !c.messages.some((x) => x.status === "running");
}
function викторинаКарточка13(m) {
  const вид = quiz13(m.answer);
  const активен = quizАктивен13(m);
  const ход = Math.min(100, Math.round(вид.n / Math.max(вид.всего, вид.n) * 100));
  return (вид.до ? "<p class='details'>" + md13(вид.до) + "</p>" : "")
    + '<div class="quiz13' + (активен ? "" : " was13") + '">'
    + '<div class="qHead13"><b>Вопрос ' + вид.n + " из " + вид.всего + "</b>"
    + (вид.тема ? "<span>" + md13(вид.тема) + "</span>" : "") + "</div>"
    + '<div class="roll" aria-hidden="true"><i style="width:' + ход + '%"></i></div>'
    + (вид.вопрос ? '<p class="details qText13">' + md13(вид.вопрос) + "</p>" : "")
    + '<div class="qOpts13">' + вид.варианты.map((в, i) =>
      b("quiz13:" + i + ":" + m.id, "<b>" + esc(в.буква) + ")</b><span>" + md13(в.текст) + "</span>", "", "qOpt13",
        "Ответить: " + в.текст)).join("") + "</div>"
    + (вид.хвост ? '<p class="details qTail13">' + md13(вид.хвост) + "</p>" : "")
    + (активен && m.column13 ? b("columnCancel13:" + m.id, "Отменить расчёт", "", "link", "Отменить") : "")
    + (активен && !m.column13 ? '<div class="qOwn13">'
      + b("quizOwn13:" + m.id, "Свой вариант — написать в поле ответа", "", "link", "Написать свой ответ") + "</div>" : "")
    + "</div>";
}
// ширина bleed13 задаёт сама колонка .thread (v113.css) — обвязка --pane13 изъята за ненадобностью

// ── скачивание ответа: модалка формата (md · docx · pdf), продовский вид ────────────────────────
// md — Blob с исходным текстом; docx — Word-HTML (.doc открывается Word'ем как документ);
// pdf — печать через скрытый iframe (print.js): в диалоге «Сохранить как PDF». Серверных
// ручек под это нет — генерация честная, клиентская.
let liveFmt13 = "md", liveDlText13 = "";
function liveDlMsg13(id) {
  const т = all().find((x) => x.id === +id);
  const текст = т && String(т.answer || "");
  if (!текст || !текст.trim()) { notify12("Текста нет — нечего скачивать"); return; }
  liveDlText13 = текст;
  const база = String((т && т.title) || "ответ").slice(0, 40).replace(/[\\/:*?"<>|]+/g, " ").trim() || "ответ";
  liveDlMsg13.файл = база;
  display8("Скачать ответ",
    '<div class="list10">'
    + [["md", "doc", "Markdown", ".md · исходный текст"],
       ["docx", "doc", "Word", ".docx · документ для правок"],
       ["pdf", "export", "PDF", "печать → «Сохранить как PDF»"]]
      .map(([f, g, t, s]) => b("fmtPick13:" + f, '<span class="col"><b>' + t + "</b><small>" + s + "</small></span>", g,
        "entry fmt13" + (f === liveFmt13 ? " on" : ""), ""))
      .join("") + "</div>",
    row10(primary("fmtGo13", "Скачать", "download") + out("close", "Отмена")));
}
function liveDlFmt13() {
  const т = liveDlText13, ф = liveFmt13 || "md";
  if (!т) return;
  const имя = liveDlMsg13.файл || "ответ";
  if (ф === "pdf") {
    printDocument('<!DOCTYPE html><html><head><meta charset="utf-8"><title>ABOP · ' + esc(имя) + "</title>"
      + '<style>body{font:13px/1.7 system-ui,sans-serif;max-width:680px;margin:36px auto;color:#111;white-space:pre-wrap}</style></head><body>'
      + esc(т) + "</body></html>");
    notify12("Печать — в диалоге выберите «Сохранить как PDF»");
  } else if (ф === "docx") {
    dlBlob13(имя + ".doc", '<html xmlns:o="urn:schemas-microsoft-com:office:office" xmlns:w="urn:schemas-microsoft-com:office:word">'
      + '<head><meta charset="utf-8"><!--[if gte mso 9]><xml><w:WordDocument><w:View>Print</w:View></w:WordDocument></xml><![endif]-->'
      + '<style>@page{margin:2cm}body{font-family:Calibri,Arial,sans-serif;font-size:12pt;white-space:pre-wrap}</style></head><body>'
      + esc(т) + "</body></html>", "application/msword");
    notify12("Word-документ скачан");
  } else {
    dlBlob13(имя + ".md", т, "text/markdown;charset=utf-8");
    notify12("Markdown скачан");
  }
  modal.close();
}
function dlBlob13(file, body, type) {
  const a = document.createElement("a");
  a.download = file;
  a.href = URL.createObjectURL(new Blob(["﻿" + body], { type }));
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 3000);
}

// ── вход ────────────────────────────────────────────────────────────────────────────────────────
async function checkMe() {
  try { ME = await api("/api/auth/me"); } catch { ME = { authed: false }; }
  return ME;
}
// Токены из cookie abop113.* — их кладёт SSO-мост воркспейсов Coder (:7081) на этом
// же хосте (порты в область cookie не входят): вошли там → тонкий клиент подхватывает
// сессию без повторного логина. Cookie — только переносчик: сразу перебираем в
// localStorage и прибираем за собой.
function ссоПодхват13() {
  try {
    const к = {};
    document.cookie.split(";").forEach((s) => {
      const i = s.indexOf("="); if (i < 1) return;
      к[s.slice(0, i).trim()] = s.slice(i + 1).trim();
    });
    const at = к["abop113.atok"], rt = к["abop113.rtok"];
    if (!at) return;
    tokSave13(at, rt || "");
    localStorage.setItem("abop113.kc", "local");
    document.cookie = "abop113.atok=; Path=/; Max-Age=0; SameSite=Lax";
    document.cookie = "abop113.rtok=; Path=/; Max-Age=0; SameSite=Lax";
  } catch { /* приватный режим — просто покажем экран входа */ }
}
// Вход — одна форма в вебе и в десктопе: логин и пароль учётной записи организации (realm abop;
// обмен делает платформа, Keycloak наружу не торчит). В вебе токены — в localStorage, в
// десктопе их держит сайдкар (/api/auth/org-login, с запоминанием — иначе сессия живёт минуты).
// Слово владельца 19.12 — «перевести всех на кейлок АБОП»: прежде десктоп входил PKCE-окном
// сайдкара на курсовом Keycloak (GitHub), и кнопка «Войти через ABOP» вела не туда.
// Ошибка — словами в диалоге, а не молчаливым закрытием: человек должен понять, что не так.
function loginModal(почему) {
  display8("Вход в ABOP", (почему ? '<div class="note10" style="color:#c33">' + esc(почему) + '</div>' : "")
    + '<div class="note10">Ваш аккаунт живёт на сервере ABOP — те же чаты'
    + ' и прогоны будут на любой машине.</div>'
    + '<label>Логин<input id="lwUn13" autocomplete="username" autocapitalize="none"></label>'
    + '<label>Пароль<input id="lwPw13" type="password" autocomplete="current-password"></label>'
    + '<div id="lwErr13" class="note10" style="display:none;color:#c33"></div>',
    b("loginGo13", "Войти", "key", "primary"));
  loginDlg13 = true;
  const go = document.querySelector('[data-a="loginGo13"]');
  if (!go) return;
  const поEnter = (e) => { if (e.key === "Enter") go.click(); };
  document.querySelector("#lwUn13")?.addEventListener("keydown", поEnter);
  document.querySelector("#lwPw13")?.addEventListener("keydown", поEnter);
  go.onclick = async () => {
    const un = document.querySelector("#lwUn13"), pw = document.querySelector("#lwPw13"),
      err = document.querySelector("#lwErr13");
    if (!un || !pw || !String(un.value).trim() || !pw.value) return;
    go.disabled = true;
    if (err) err.style.display = "none";
    let аккаунт_приложения = false;
    try {
      const имя = String(un.value).trim();
      if (WEB) {
        аккаунт_приложения = !!(await webLogin13(имя, pw.value) || {}).приложение13;
      } else {
        // Сайдкар отвечает 200 и {ok:false, error} словами: неверный пароль — не сбой
        // транспорта, и текст причины обязан дойти до диалога.
        const r = await api("/api/auth/org-login", { method: "POST",
          body: JSON.stringify({ username: имя, password: pw.value, запомнить: true }) });
        if (!r || !r.ok) throw new Error((r && r.error) || "не вышло войти — попробуйте ещё раз");
      }
      pw.value = "";
      const me = await checkMe();
      if (me.authed) {
        document.querySelector("#dlg")?.close();
        await initLive();
        // организация не заведена — вошли аккаунтом приложения: говорим сразу, а не
        // оставляем догадываться, чья это учётка и почему своя история не видна
        if (аккаунт_приложения)
          notify12("Вошли аккаунтом приложения — организационный вход не заведён "
            + "(заводит администратор, руководство 5.5).");
        return;
      }
      throw new Error("вход не подтвердился — попробуйте ещё раз");
    } catch (e) {
      go.disabled = false;
      if (err) { err.textContent = (e && e.message) || "не вышло"; err.style.display = "block"; }
    }
  };
}

// ── врата входа (слово владельца 17.12): без входа оболочку не листать ────────────────────────
// Гость раньше видел демо-слой мокапа во всех вкладках. Теперь без входа оболочка размыта и
// не кликается (inert), поверх — плашка «Вы не авторизованы» и «Войти». Диалог входа живёт в
// top layer и открывается над вратами. Закрыли его, не войдя, — в вебе уходит и вкладка
// (тонкий клиент открывается из воркспейса ссылкой): браузер позволяет закрыть только вкладку
// с одной страницей в истории, иначе остаются врата. Только по действию человека: программное
// закрытие диалога (render() зовёт modal.close()) вкладку не трогает.
let loginDlg13 = false;
let dlgTouch13 = -1e9;
function gate13(on) {
  ["app", "edge14"].forEach((ключ) => { const э = document.getElementById(ключ); if (э) э.inert = !!on; });
  document.body.classList.toggle("gate13", !!on);
  if (!on || document.getElementById("gate13")) return;
  const g = document.createElement("div");
  g.id = "gate13";
  g.setAttribute("role", "status");
  g.innerHTML = '<div class="plate13"><b>Вы не авторизованы</b>'
    + '<span>Чаты, прогоны и решения открываются после входа учётной записью организации.</span>'
    + '<button class="primary" id="gateLogin13" type="button">Войти</button></div>';
  document.body.appendChild(g);
  g.querySelector("#gateLogin13").onclick = () => loginModal();
}
modal.addEventListener("pointerdown", () => { dlgTouch13 = performance.now(); });
modal.addEventListener("keydown", (e) => { if (e.key === "Escape") dlgTouch13 = performance.now(); });
modal.addEventListener("close", () => {
  if (!loginDlg13) return;
  loginDlg13 = false;
  if (WEB && !(ME && ME.authed) && performance.now() - dlgTouch13 < 700) window.close();
});
document.addEventListener("keydown", (e) => {
  // горячие клавиши мокапа (Ctrl K, Alt N…) за вратами не работают; открытый диалог — как раньше
  if (document.body.classList.contains("gate13") && !modal.open) e.stopPropagation();
}, true);

// ── подмена данных ──────────────────────────────────────────────────────────────────────────────
async function loadThreads() {
  const р = await api(M + "/threads").catch(() => []);
  const список = Array.isArray(р) ? р : ((р || {})["threads"] || []);
  threads = список.map(toThread);        // мокаповский рендер «Недавних» и списка — сам
  refreshChBlock13();
}
let liveAgents13 = false;              // A живая → меню исполнителя строим по семьям
// Слот 0 — «Ассистент»: просто ответ модели (send-stream), без прогона и контекста.
// Мокап рисует автора карточки как A[i][0], а сообщения без агента имеют i=0 — раньше
// слот 0 занимал первый агент каталога, и ВСЕ ответы (и старая история) подписывались
// его именем («Методолог НСИ»). Теперь i=0 — честный «Ассистент», живые агенты — с 1.
const АССИСТЕНТ13 = ["Ассистент", "chat", "Ответ модели без прогона", "Просто спросить — стрим ответа, лимит по режиму композера", [], "", ""];
let liveNoOrg13 = 0;                   // orgs: «Без клиента» (контекст живого чата пуст)
let liveAnyPer13 = 0;                  // periods: «Любой»
// Роль агента приходит с сервера латиницей (methodology, ops…) — карточка «Агентов»
// показывает её человеку, переводим известные, неизвестные оставляем как есть.
const РОЛЬ_RU13 = { methodology: "методология", ops: "операции", audit: "аудит", finance: "финансы",
  analysis: "анализ", data: "данные", delivery: "доставка", review: "проверка", support: "поддержка",
  management: "управление", hr: "кадры", legal: "право", compliance: "комплаенс",
  planner: "планирование", writer: "тексты", architect: "архитектура", guard: "контроль" };
async function loadAgents() {
  const р = await api(M + "/abop-agents").catch(() => []);
  const cards = Array.isArray(р) ? р : [];
  if (!cards.length) return;
  A.length = 0;
  A.push(АССИСТЕНТ13);
  // 7-й слот — ключ семьи (management/audit/finance…): мокап его не читает, а меню
  // исполнителя режет список по отделу (слово владельца 14.12: «по отделу/семье»).
  // Описание: серверного поля нет — сайдкар собирает из навыков; без навыков честный
  // фолбэк «работает с …» по системам, а не пустая строка (жалоба 15.12 «не заполнено»)
  A.push(...cards.map((a) => {
    const роль = String(a.role || "").trim();
    const описание = String(a.description || "").trim()
      || ((a.systems || []).length ? "Работает с: " + a.systems.slice(0, 4).join(", ") : "");
    return [a.name || "Агент", "agents", РОЛЬ_RU13[роль] || роль || a.family || "", описание, [], "", a.family || ""];
  }));
  liveAIds13.length = 0;
  liveAIds13.push(undefined);          // 0 = Ассистент: liveAIds13[0] != null → false → send-stream
  liveAIds13.push(...cards.map((a) => a.id));
  // избранное каталога (★ мокапа — Set индексов): подтягиваем сохранённые звёзды,
  // фильтр «Избранные» и вид карточки остаются мокаповскими
  fav.clear();
  liveAIds13.forEach((id, j) => { if (id != null && liveAStars13.has(id)) fav.add(j); });
  // контекст без клиента: мокаповские orgs/periods всегда рисуют строку карточки —
  // «Без клиента»/«Любой» уже могли добавить живые клиенты (loadClients13) или initLive
  if (!orgs.includes("Без клиента")) { orgs.push("Без клиента"); liveNoOrg13 = orgs.length - 1; }
  if (!periods.includes("Любой")) { periods.push("Любой"); liveAnyPer13 = periods.length - 1; }
  liveAgents13 = true;
}

// ── меню исполнителя (живой 'pick'): список по семье отдела, сброс контекста, вопрос без агента ──
// Мокаповское меню катало́г всех A без разбора. Здесь: «Спросить без агента» (ответ модели,
// прогон не запускается — как в прежнем чате), супервайзер отдела, агенты СВОЕЙ семьи сверху,
// чужие — под «Другие отделы». Иконка сверху сбрасывает контекст поручения не выходя из меню.
const ДЕПТ_СЕМЬЯ = ["management", "audit", "finance"];   // порядок deptNames мокапа
function livePick13() {
  const семья = семьяМеста13();
  const ряд = (j) => entry("use:" + j, A[j][0], A[j][2] || A[j][3] || "", A[j][1], "", !c.team && c.agent === j ? "on" : "");
  const свои = [], чужие = [];
  A.forEach((t, j) => { if (j) ((t[6] || "") === семья ? свои : чужие).push(j); });   // 0 — Ассистент, он выше
  display8("Исполнитель",
    row10(b("ctxReset13", "Сбросить контекст", "refresh", "outline",
      "Исполнитель, клиент, период и источники — к начальным значениям"))
    + entry("auto13", "Автовыбор", "Сервер подберёт агента по тексту поручения", "chain", "", !c.team && c.agent < 0 ? "on" : "")
    + entry("use:-1", "Спросить без агента", "Чистый ответ модели · клиент, период и источники сбросятся", "chat", "", !c.team && c.agent === 0 ? "on" : "")
    + entry("teamLive13:" + dept, "Супервайзер · " + (местоНазвание13() || deptNames[dept]), "Поручение отдела — распределит супервайзер", "agents", "", c.team ? "on" : "")
    + "<b>Агенты отдела · " + esc(местоНазвание13() || deptNames[dept]) + " · " + свои.length + "</b>"
    + (свои.map(ряд).join("") || empty("В этом отделе доступных агентов нет — загляните в «Другие отделы»."))
    + (чужие.length ? '<details style="margin-top:10px"><summary style="cursor:pointer;font-size:12.5px;color:var(--text-2)">Другие отделы · ' + чужие.length + "</summary>"
      + чужие.map(ряд).join("") + "</details>" : ""),
    ln("go:agents", "Все агенты") + ln("departments", "Сменить отдел"));
}

async function loadSpend() {
  const р = await api("/api/modules/runs/spend").catch(() => null);
  if (!р) return;
  const сутки = (р && (р["за_сутки"] || {})) || {};
  spend = { "всего_руб": сутки["всего_руб"] || 0, "уход_руб": сутки["уход_руб"] || 0 };
  patchCounts();
}
// Бюджет в шапке: живые числа в мокаповский meter10. Квоты в spend нет — показываем
// факт за сутки; модал «Расходы» мокапа остаётся демо-слоем до живой квоты.
let spend = null;
let liveCount = 0;
// Живые числа поверх мокаповского рендера: render перерисовывает шапку/рейл демо-значениями
// (count — локальная переменная shell(), снаружи её не подменить) — поэтому обёртка.
const superRender = render;
render = (v) => { superRender(v); patchCounts(); patchProfile(); patchLanding13(); patchContextRow13(); patchSkillsChips13(); patchDept13(); patchHeader13(); patchBg13(); patchToolButton13(); };
// Шапку пересобирает не только render(): мокап зовёт chrome() напрямую (тема, модель,
// «Входящие», тики бегущего прогона) — и живые кнопки (#head: обновление, чип UI) исчезали
// до следующего полного рендера: «рейл мигает, кнопка проверки обновления то есть, то нет»
// (жалоба 15.12). Оборачиваем chrome так же, как render.
const superChrome13 = chrome;
chrome = () => { superChrome13(); patchHeader13(); };
// Профиль в рейле мокапа захардкожен («Михаил Соколенко · Менеджмент») — вставляем живое имя;
// гостю вместо демо-имени — чип «Войти» (клик открывает экран входа, не демо-«Настройки»)
// Как звать человека: имя из токена (name / given_name), иначе логин без «@домена». Логин вида
// «pm.manager» именем не считаем — лучше без имени, чем «С чем помочь, pm?»
function liveFirstName13() {
  if (!ME || !ME.authed) return "";
  const имя = String(ME.name || ME.user || "").trim().split(/\s+/)[0].split("@")[0];
  return /[.@]/.test(имя) ? "" : имя;
}
// Подпись человека: отдел, а у вендора (department «*») — уровень доступа словами
const РОЛЬ_СЛОВАМИ13 = { admin: "администратор", support: "поддержка", manager: "менеджер", analyst: "аналитик" };
function liveDeptName13(я) {
  const d = String((я && я.department) || "");
  return d && d !== "*" ? d : "";
}
function liveDeptLabel13(я) {
  return liveDeptName13(я) || (РОЛЬ_СЛОВАМИ13[String((я && я.level) || "")] || "");
}
// ── рабочее место = отдел (ADR-099): список мест и личный выбор ──────────────────────────────
// Слово владельца 21.12 «переключение»: мест у человека может быть несколько — отдел из JWT и
// отделы личных строк прав с dept (доп роль из другого отдела), администратору открыты все.
// Мокап знал три отдела по индексу (deptNames/dept → ДЕПТ_СЕМЬЯ); здесь место приходит с сервера
// (GET /api/me/workspace), текущее — личный выбор (prefs, переживает устройство). Мокаповский
// индекс остаётся запасным ходом для живых ручек, пока сервер места не ответил.
let МЕСТО13 = null;                    // ответ /api/me/workspace: {отделы, отдел, название, профиль, …}
async function loadМесто13() {
  const р = await api("/api/me/workspace").catch((e) => e);
  МЕСТО13 = р && !(р instanceof Error) && Array.isArray(р["отделы"]) ? р : null;
}
function места13() { return (МЕСТО13 && МЕСТО13["отделы"]) || []; }
function местоСемья13() { return (МЕСТО13 && String(МЕСТО13["отдел"] || "")) || ""; }
function местоНазвание13() { return местоСемья13() && МЕСТО13 && String(МЕСТО13["название"] || местоСемья13()) || ""; }
// семья текущего места для живых ручек отдела (ИКА, задачи, супервайзер, исполнитель, доска)
function семьяМеста13() { return местоСемья13() || ДЕПТ_СЕМЬЯ[dept] || ""; }
function liveМеста13() {
  // экран «Рабочее место»: чей пульт открыт; выбор — личный, переживает перезагрузку
  const текущее = местоСемья13();
  const строки = места13().map((м) => entry("место13:" + м.id, м.title || м.id,
    String(м.id) === текущее ? "открыто сейчас" : "пульт, ИКА и поручения отдела", "agents",
    "", String(м.id) === текущее ? "on" : "")).join("");
  display8("Рабочее место",
    help8("Чей пульт открыт. Очереди чата и «Решений», ИКА и поручения следуют месту; выбор переживает перезагрузку.")
    + (строки || empty("Мест не назначено — отдел задаёт администратор учётной записи."))
    + ln("go:agents", "Все агенты"),
    out("close", "Закрыть"));
}
async function переключитьМесто13(fid) {
  // смена места пересобирает оболочку на месте: шапка, пульт, ИКА и задачи — того отдела
  const р = await api("/api/me/workspace", { method: "POST", body: JSON.stringify({ отдел: fid }) }).catch((e) => e);
  if (р instanceof Error) { notify12("Место не переключилось: " + (р.message || "сервер отказал")); return; }
  МЕСТО13 = р;
  const j = ДЕПТ_СЕМЬЯ.indexOf(fid);
  if (j >= 0) dept = j;                // мокаповские экраны, читающие индекс, — в то же место
  document.querySelector("#dlg")?.close();
  void loadIka13(); void loadDeptTasks13();
  render(view);
  notify12("Рабочее место — " + (местоНазвание13() || "не назначено"));
}
function patchProfile() {
  const btn = document.querySelector('#nav [data-a="profile"]');
  if (!btn || !ME) return;
  if (!ME.authed) {
    btn.innerHTML = '<span class="avatar">AB</span><span class="col">Войти<small>учётная запись ABOP</small></span>';
    return;
  }
  const имя = ME.name || ME.user || "Вы";
  const инициалы = имя.split(/\s+/).filter((w) => /[A-Za-zА-Яа-яЁё0-9]/.test(w[0])).map((w) => w[0]).slice(0, 2).join("").toUpperCase();
  const подпись = liveDeptLabel13(ME) || ME.roles?.[0] || "";
  btn.innerHTML = '<span class="avatar">' + esc(инициалы) + "</span><span class=\"col\">"
    + esc(имя) + (подпись ? "<small>" + esc(подпись) + "</small>" : "") + "</span>";
}
function patchCounts() {
  const btn = document.querySelector('#head [data-a="budget"]');
  if (btn && spend) btn.innerHTML = `<span class="meter10">₽ ${Math.round(spend["всего_руб"])} · сутки<i></i></span>`;
  const пункт = document.querySelector('#nav [data-a="go:decisions"]');
  if (пункт) {
    let бейдж = пункт.querySelector(".num");
    if (liveCount > 0) {
      if (!бейдж) { бейдж = document.createElement("span"); бейдж.className = "num"; пункт.appendChild(бейдж); }
      бейдж.textContent = String(liveCount);
    } else if (бейдж) бейдж.remove();
  }
  // тот же счётчик, что у трея приложения: favicon, заголовок вкладки, значок ОС
  if (liveTab13.n !== (liveCount || 0)) { liveTab13.n = liveCount || 0; заголовок13(); favicon13(); }
  try {
    const ос = window.ape && window.ape.os;
    if (ос && typeof ос.badge === "function") void ос.badge(liveCount || 0);
  } catch { /* не electron */ }
}
// лендинг «Быстрый старт»: карточки рисуются мокапом с демо-заголовками/подписями —
// подменяем тексты в тех же узлах на имя и описание живого агента
function patchLanding13() {
  if (view !== "chat" || c.messages.length) return;
  // приветствие: имя живого пользователя вместо демо-«Михаила» (в мокапе был захардкожен).
  // Не завязано на каталог агентов: в веб-версии его ручка отвечает 501, а человека звать по имени
  // надо и там (жалоба 19.12 «чат меня не приветствует»)
  const h1 = document.querySelector(".landing.start111 h1");
  if (h1) {
    const имя = liveFirstName13();
    h1.textContent = имя ? "С чем помочь, " + имя + "?" : "С чем помочь?";
  }
  if (!liveAgents13) return;           // быстрые карточки — только при живом каталоге агентов
  // «Быстрый старт» = использованные последними + отмеченные звёздочкой, дальше —
  // остальные живые (слово владельца 14.12). Узлы и облик — мокаповские quick-карточки;
  // клик ведёт на scenario111:j — живой выбор исполнителя (см. liveAct)
  const порядок = [];
  for (const id of liveARecent13) { const j = liveAIds13.indexOf(id); if (j > 0 && !порядок.includes(j)) порядок.push(j); }
  for (const id of liveAStars13) { const j = liveAIds13.indexOf(id); if (j > 0 && !порядок.includes(j)) порядок.push(j); }
  for (let j = 1; j < A.length; j++) if (!порядок.includes(j)) порядок.push(j);
  document.querySelectorAll(".scenarios111 .quick").forEach((el, k) => {
    const j = порядок[k];
    if (j == null || !A[j]) { el.style.display = "none"; return; }
    el.style.display = "";
    el.setAttribute("data-a", "scenario111:" + j);
    // выбранный исполнитель виден прямо на карточке (жалоба 15.12: «Быстрый старт ничего
    // не делает» — выбор происходил, но подсветки не было)
    el.classList.toggle("on", j === c.agent);
    el.innerHTML = '<span class="row">' + glyph(j) + ic("send") + '</span><b>' + esc(A[j][0]) + '</b>'
      + '<small>' + esc(String(A[j][3] || A[j][2] || "").slice(0, 90)) + '</small>';
  });
}
// «Ваши цепочки» (слово владельца 15.12): живые цепочки были только в «Автоматизациях» —
// из чата не запускались, мёртвая функциональность. Теперь чипом в строке действий лендинга
// (Навыки/Инструменты/Шаблоны/…) и той же группой модалок: выбор подставляет цепочку в чат
// (чип в композере), отправка уходит в /pipelines/{id}/run с текстом как контекстом.
function livePipePick13() {
  display8("Ваши цепочки",
    (livePipelines13 || []).map((цеп, j) =>
      entry("pipeSet13:" + j, String(цеп["name"] || "цепочка"),
        "пользовательская цепочка · " + pipeПодпись13(цеп), "chain", "",
        c.pipe13 === j ? "on" : "")).join("")
    || empty("Цепочек нет — соберите свою в «Автоматизациях»."),
    ln("go:auto", "Все автоматизации", "right"), "tools");
}
function pipeПодпись13(цеп) {
  const s = (цеп["steps"] || []).map(pipeШаг13);
  return s.length > 3 ? s.slice(0, 3).join(" → ") + " → …" : s.join(" → ");
}
// Строка контекста композера: мокап рисует её всегда (демо «Ромашка · Ноябрь 2026»).
// Слово владельца 14.12: контекст реально не выбран — скрываем, врать нельзя.
// Выбрать контекст можно из «Контекст» в действиях лендинга или карточки клиента.
function patchContextRow13() {
  if (view !== "chat") return;
  const пусто = c.org === liveNoOrg13 && c.per === liveAnyPer13 && !source111().length;
  document.querySelectorAll('.compose [data-a="context"]').forEach((el) => {
    const row = el.closest(".row");
    // класс вместо nth-child(4): чипы инструментов под полем сдвигали нумерацию детей композера
    if (row) { row.classList.add("ctxRow13"); row.style.display = пусто ? "none" : ""; }
  });
  // «Сбросить контекст» — дублируем иконкой в тулбар композера (рядом с источниками): кнопка
  // жила только в меню «Исполнителя» — ради сброса приходилось открывать меню (слово владельца 15.12)
  document.querySelectorAll('.compose [data-a="sources"]').forEach((el) => {
    if (el.parentElement && !el.parentElement.querySelector('[data-a="ctxReset13"]'))
      el.insertAdjacentHTML("afterend", b("ctxReset13", "", "refresh", "outline",
        "Сбросить контекст: исполнитель, клиент, период и источники — к начальным значениям"));
  });
}

// ── журнал прогонов (мокаповская вёрстка, живые записи) ────────────────────────────────────────
// runsList13 — глобальная функция мокапа: журнал «Прогонов» строит по all() (сообщениям чатов).
// Подменяем её на живую: записи сервера конвертируем в форму мокапа, строки и фильтры
// (agent13/client13/state13/поиск q13) остаются мокаповскими. Индекс агента в A считаем
// лениво — при рендере A уже загружена (initLive).
let liveRuns = null;                     // null — не грузили; [] — на сервере пусто
let liveRunsRunning = [];                // задания в очереди/в работе (сводка /runs/list, running)
async function loadRuns() {
  const р = await api("/api/modules/runs/list?limit=60").catch(() => null);
  if (!Array.isArray(р) && !Array.isArray(р?.runs)) return false;
  if (Array.isArray(р["running"])) liveRunsRunning = р["running"];
  const список = (р && (Array.isArray(р) ? р : р["runs"])) || [];
  liveRuns = список.map((r) => ({
    _live: true, id: r.id, aid: r.agent_name || r.agent_id || "агент",
    title: r.agent_name || r.agent_id || "Прогон", q: r.agent_name || "",
    answer: "", status: "done",
    // verdict сервера → лексика мокапа: бейдж badge() по runState («Проверено»/«Неполные данные»)
    runState: r.verdict_ok === true ? "clean" : r.verdict_ok === false ? "partial" : null,
    // cost приходит объектом {rub} (сводный /api/runs через сайдкар)
    cost: +(typeof r.cost === "object" ? (r.cost || {}).rub : r.cost) || 0,
    org: 0, per: 0, src: [], files: [], model: 0,
    created: r.created_at || "",
  }));
  return true;
}
const superRunsList13 = runsList13;
runsList13 = () => {
  if (liveRuns) {
    // Бегущие задания — над журналом: без них «сейчас» было не видно, и карточка бегущего
    // прогона показывала последнюю СТАРУЮ запись (журнал хранит только завершённое)
    const бег = (liveRunsRunning || []).map(бегущая13).join("");
    for (const m of liveRuns) m.i = aIndexOf(m.aid);
    // те же условия, что у мокапа, но по живым записям; карточка живого прогона и
    // PDF-экспорт — следующие шаги, кнопки под них пока не рисуем
    const ф = liveRuns.filter((m) => (agent13 < 0 || m.i === agent13)
      && (client13 < 0 || m.org === client13)
      && (!rtype || [false, false, ready(m), m.status === "stopped", m.status === "review"][rtype])
      && [m.q, m.id, m.aid].join(" ").toLowerCase().includes(rquery.toLowerCase()));
    // № — хвост-хеш живого id («run-…-3561df» → «3561df»): у мокапа номер короткий
    const но = (id) => { const s = String(id).split("-"); return s.length > 2 ? s.at(-1) : s[0]; };
    return (бег ? '<b class="row">Выполняется</b>' + бег : "")
      + (ф.map((m) => log13("detail:" + m.id, m.title,
      "№" + но(m.id) + " · " + m.aid + (дата(m.created) ? " · " + дата(m.created) : ""),
      m.runState === "clean" ? "green13" : "gold13",
      badge(m) + '<span class="currency">' + money(m.cost) + "</span>"
      // хвост паритета 15.12: у строки мокапа было действие справа («Скачать PDF» готовому) —
      // живой журнал рисовал строки без действий, PDF прятался в карточке
      + action13("pdf13:" + m.id, "download", "Скачать PDF"))).join("")
      || empty("По этим условиям прогонов нет."));
  }
  return superRunsList13();             // живых нет — демо-журнал мокапа (гость)
};
// строка бегущего задания: статус из очереди (в очереди/выполняется/ждёт решения), шаг и
// длительность — из чекпоинта воркера и started_at; клик по строке обновляет журнал, отмена —
// отдельной иконкой, чтобы случайный клик не останавливал чужую работу
function бегущая13(j) {
  const п = j["progress"] || {};
  const статус = j["status"] === "running" ? "выполняется"
    : j["status"] === "awaiting_hitl" ? "ждёт решения" : "в очереди";
  const шаг = п["step"] ? " · шаг " + п["step"] + (п["steps_total"] ? "/" + п["steps_total"] : "") : "";
  const оч = j["status"] === "queued" && j["position"] ? " · позиция " + (+j["position"] + 1) : "";
  const t = j["started_at"] ? new Date(j["started_at"]).getTime() : 0;
  const сек = t ? Math.max(0, Math.round((Date.now() - t) / 1000)) : 0;
  const дл = сек ? " · " + (сек < 60 ? сек + " с" : Math.floor(сек / 60) + " м") : "";
  return log13("runsLive13", String(j["agent_name"] || j["agent_id"] || "агент"),
    статус + шаг + оч + дл, j["status"] === "queued" ? "" : "gold13",
    tag(статус) + action13("runCancel13:" + esc(String(j["job_id"])), "close", "Остановить"));
}
function aIndexOf(имя) { for (let i = 0; i < A.length; i++) if (A[i][0] === имя) return i; return 0; }
async function liveRunCancel13(jobId) {
  const р = await api("/api/modules/runs/jobs/" + encodeURIComponent(jobId) + "/cancel",
    { method: "POST" }).catch((e) => e);
  if (р instanceof Error || !р || р["ok"] === false)
    return notify12("Не остановилось: " + (р && р["error"]) || "сеть");
  notify12("Остановка запрошена — задание завершится на текущем шаге");
  await loadRuns();
  render(view);
}
function дата(s) { const d = new Date(s); return isNaN(d) ? "" : d.toLocaleDateString("ru-RU", { day: "2-digit", month: "2-digit" }); }

// ── решения (внешние действия): живая очередь в мокаповской вёрстке «ворот» ────────────────────
// decisions13 — страница мокапа: первая вкладка «Внешние действия» рисовалась по pending()
// (демо-сообщения чатов). Подменяем страницу: вкладка 0 — живая очередь (gate12-карточки
// из мокаповских примитивов), остальные вкладки остаются мокапом (реестр находок, первичка).
let liveQueue = null;                    // null — не грузили (гость); [] — пусто у этого человека
const liveBodies = new Map();            // id решения → предмет (письмо/команда целиком)
let liveOpen = null;                     // id раскрытой карточки
async function loadQueue() {
  const р = await api("/api/modules/decisions/queue?mine=1").catch(() => null);
  if (!р) {
    // вошедшему человеку отказ ручки (веб-версия: очередь решений живёт только в приложении) —
    // пустая очередь, а не «гость»: признак гостя null возвращал на лендинг демо-дело F-28,
    // а после подмены реестра находок это ронило render — человек оставался на демо-слое
    if (ME && ME.authed) { liveQueue = []; liveCount = 0; patchCounts(); }
    return;
  }
  liveQueue = Array.isArray(р) ? р : (р["queue"] || []);
  liveCount = liveQueue.length;
  patchCounts();
}
function gateCard(з) {
  const команда = String(з.channel || "") === "command";
  const id = String(з.id);
  const предмет = liveBodies.get(id);
  return '<article class="gate12" id="r13-' + esc(id) + '">'
    + row10(ic(команда ? "control" : "mail") + "<b>" + (команда ? "Команда в систему" : "Письмо наружу")
      + " · У" + esc(String(з["уровень"] || 2)) + "</b>" + sp + tag(з["не_отправлено"] === false ? "отправлено" : "не отправлено"))
    + "<h3>" + esc(з["черновик"] ? з["черновик"] + " готов" : (з.title || з.channel || "решение")) + "</h3>"
    + help8((з.to_addr ? "уйдёт " + з.to_addr : "адресат не указан") + ". "
      + (з["основание"] || "решение в рамках ваших обязанностей"))
    + (предмет ? '<div class="mail12"><b>' + esc(предмет.subject || "") + "</b><p>"
      + esc(String(предмет.html || предмет.body || "текст не пришёл").replace(/<[^>]*>/g, " ").trim()) + "</p>"
      + '<small>кому: ' + esc(предмет.to || з.to_addr || "—") + "</small></div>"
      : '<div class="mail12"><p>' + esc(з.to_addr ? "Кому: " + з.to_addr : "") + "</p><small>"
      + (команда ? "команда исполняется — адресату не уходит" : "текст письма — по «Показать целиком»") + "</small></div>")
    + row10(primary("yes13:" + esc(id), "Подтвердить", "check")
      + ln("open13:" + esc(id), liveOpen === id ? "Свернуть" : "Показать целиком")
      + out("draft13:" + esc(id), "Оставить черновиком"))
    + "</article>";
}
const superDecisions13 = decisions13;
decisions13 = () => {
  if (!liveQueue) return superDecisions13();       // гость — демо-решения мокапа
  page13("Решения", out("journal111", "Журнал решений", "clock") + ln("go:runs", "Прогоны", "runs"),
    '<div class="tabs">' + ["Внешние действия · " + liveCount, "Реестр находок · " + issues.length,
      "Первичка · " + incoming13().length, "История"]
      .map((t, j) => b("tab10:" + j, t, "", tab === j ? "on" : "")).join("") + "</div>"
    + (tab === 0
      ? liveQueue.map(gateCard).join("") || empty("Все действия рассмотрены.")
      : tab === 1
        ? findings()
        : tab === 2
          ? box10("Входящие документы", incoming13().map(doc13).join("") || empty("Выгрузка пуста"), out("edo", "Загрузить JSON", "plus"))
          : rows(all().filter((m) => ["approved", "returned", "draft"].includes(m.status)))));
};
async function liveDecide(з, решение) {
  try {
    await api("/api/modules/decisions/item/" + encodeURIComponent(з.id) + "/decide",
      { method: "POST", body: JSON.stringify({ decision: решение, reason: "" }) });
    notify12(решение === "approve" ? "Отправлено" : "Осталось черновиком");
  } catch (e) { notify12("Не вышло: " + (e && e.message || "сеть")); return; }
  await loadQueue();
  if (view === "decisions") render("decisions");
}
async function liveOpenItem(з) {
  const id = String(з.id);
  liveOpen = liveOpen === id ? null : id;
  if (view === "decisions") render("decisions");
  if (liveOpen !== id) return;
  const предмет = await api("/api/modules/decisions/item/" + encodeURIComponent(id)).catch(() => null);
  liveBodies.set(id, предмет);
  if (view === "decisions") render("decisions");
}

// ── лендинг чата: «ПРОДОЛЖИТЬ РАБОТУ» — живая нить, а не демо-дело F-28 ────────────────────────
// Демо-бар ссылался на демо-сообщения (get(1842)); после подмены нитей на живые их нет —
// клик по бару ронял inspect13 (lastCase13().id) и «ничего не делал» (жалоба 15.12).
// Живой бар ведёт в последнюю нить; нитей нет — бара нет.
const superResumeBar13 = resumeBar13;
resumeBar13 = () => {
  if (liveQueue === null) return superResumeBar13();            // гость — демо-бар мокапа
  const t = threads[0];
  if (!t || !liveIds.has(t)) return "";
  return b("thread:0", '<span class="caseIcon">' + ic("chat") + '</span><span class="caseInfo"><small>ПРОДОЛЖИТЬ РАБОТУ</small><b>'
    + esc(t.title || "Последний чат") + "</b></span>" + sp + '<span class="caseLink">Открыть</span>' + ic("right"), "", "caseBar");
};
const superInspect13 = inspect13;
inspect13 = (x, proof, buttons, good) => {
  // демо-дело ищем сами, без lastCase13(): тот читает issueF().latest, а после подмены реестра
  // находок дела F-28 в issues нет — и обращение к нему роняло вызов
  if (liveQueue !== null && !issues.some((з) => з.f28)) return notify12("Демо-дело недоступно в живом режиме");
  return superInspect13(x, proof, buttons, good);
};

// ── кабинет: живые расписания в мокаповской вёрстке ────────────────────────────────────────────
// Ручки вкл/выкл расписания на сервере нет (только создать/удалить) — строка живая, а переключение
// остаётся за веб-платформой: клик по строке говорит это словами. Остальные боксы кабинета
// (системы, личная база) — мокап: живых ручек у сайдкара для них нет.
let liveSchedules = null;               // null — не грузили; [] — расписаний нет
async function loadSchedules() {
  const р = await api("/api/modules/agents/schedules").catch(() => null);
  if (!Array.isArray(р)) return;
  liveSchedules = р;
  liveAutoTabs13();
}
// Живые вкладки «Автоматизаций»: «Папки/События/История» мокапа — демо-понятия без живых
// ручек; вместо них честные «Все / Расписания / Цепочки», и контент режется по вкладке
// (жалоба 15.12: «вкладки не переключаются» — пять вкладок показывали один и тот же список).
function liveAutoTabs13() {
  if (tabs.auto && tabs.auto.length !== 3) tabs.auto = ["Все", "Расписания", "Цепочки"];
}
const DELIVER = { chat: "в чат", email: "на почту", redmine: "в Redmine", bookstack: "в BookStack", system: "в систему" };
const FIRE = { fired: "запущен", pending_hitl: "ждёт подтверждения", skipped: "пропущен", error: "ошибка" };
function schedDesc(s) {
  let d = String(s.cron || "") + " · " + (DELIVER[s.deliver] || s.deliver || "в чат")
    + (s.enabled === false ? " · выключено" : "");
  const lr = s.last_run;
  if (lr && lr.at) d += " · " + String(lr.at).slice(0, 16).replace("T", " ")
    + (lr.status ? " · " + (FIRE[lr.status] || lr.status) : "")
    + (lr.findings != null ? " (" + lr.findings + " нах.)" : "");
  return d;
}
const superCabinet13 = cabinet13;
cabinet13 = () => {
  if (!liveSchedules) return superCabinet13();     // гость — демо-кабинет мокапа
  page13("Кабинет", out("privacy111", "Обработка данных") + ln("profile", "Настройки", "gear"),
    liveSpendRail() + box10("Системы", systems13.map((s, j) => {
      let on = j === 0 ? clients.some((x) => x.live) : j === 1 ? sourceSet : !!urls13[j];
      let note = on ? (j === 1 ? "Выгрузка · " + box.length + " документов"
        : j === 0 ? "Срез · " + clients.find((x) => x.live)?.stamp : "Переход настроен")
        : "Подключениями управляет администратор в вебе";
      return '<div class="client14">' + row10(logo13(s) + "<b>" + esc(s) + "</b>" + sp
        + '<small class="' + (on ? "ok" : "warn") + '">' + (on ? "Подключён" : "Нет связи") + "</small>")
        + help8(note) + "</div>";
    }).join(""), b("sys13", "Переходы", "ext", "link", "Настроить переходы в системы"), "control")
    + box10("Личная база знаний", help8("Заметки и файлы, доступные только вам. Агент использует их, когда вы попросите, — в расчёты они не попадают.")
      + row10(ln("knowledge111", "Мои материалы", "clip") + ln("templates", "Мои шаблоны", "doc")), "")
    + box10("Мои расписания", liveSchedules.map((s, x) =>
      entry("schedInfo:" + x, String(s.agent || "агент"), schedDesc(s), "clock", "", s.enabled !== false ? "on" : ""))
      .join("") || empty("У вас нет расписаний. Создайте правило в «Автоматизациях»."),
      ln("go:auto", "Все автоматизации"), "", "clock")
    + box10("Уведомления",
      entry("sound13", "Звук уведомлений",
        "Короткий сигнал при новых решениях и завершённых прогонах",
        "alert", "", звукВкл13() ? "on" : "")
      // слои 2–3 — только браузер (WEB): в приложении уведомления ОС идут через ape.os
      + (WEB ? entry("notif13", "Уведомления браузера",
        push13.perm === "granted" ? "Всплывающее уведомление ОС, когда вкладка не активна · разрешено"
          : (typeof Notification === "undefined" ? "Браузер не поддерживает уведомления"
            : "Всплывающее уведомление ОС, когда вкладка не активна · нужно разрешение"),
        "alert", "", push13.perm === "granted" ? "on" : "")
      + entry("push13", "Уведомления на устройстве",
        !pushПоддержан13() ? "Web Push: нужен браузер по HTTPS (https://abop.engineer-ai.pro/desktop-ui/)"
          : (!push13.enabled || !push13.key ? "Web Push не настроен на сервере"
            : (push13.mine > 0 ? "Приходят, даже когда браузер закрыт · подписок: " + push13.mine
              : "Приходят, даже когда браузер закрыт — включить на этом устройстве")),
        "clock", "", push13.mine > 0 ? "on" : "")
      + (push13.mine > 0 ? entry("pushtest13", "Проверить уведомление",
        "Отправить тестовое push-уведомление на это устройство", "play", "", "") : "") : ""),
      "", "alert"));
};

// ── карточка прогона: живая запись в мокаповском модале ────────────────────────────────────────
// Мокаповская detail(m) собирает карточку из демо-сообщения (волны, доказательства). Для живого
// прогона собираем её из runs/item: итог, находки, деньги/токены/время, кнопка «К диалогу».
// Волны и доказательства мокапа остаются демо-слоем — живых аналогов в этой форме пока нет.
async function liveRunCard(id) {
  const d = await api("/api/modules/runs/item/" + encodeURIComponent(id)).catch(() => null);
  if (!d || d.error) { notify12("Прогон не читается: " + ((d && d.error) || "сеть")); return; }
  const ok = !!(d.verdict && d.verdict.ok);
  const rm = d.run_metrics || {}, cost = rm.cost || {}, tim = rm.timings || {};
  const замены = rm["замены"] || null;
  const byModel = cost.by_model || {};
  const находки = d.findings || [];
  const сек = tim.total_ms ? Math.round(tim.total_ms / 1000) : null;
  const токены = (cost.input_tokens || 0) + (cost.output_tokens || 0);
  const агент = liveRuns.find((m) => String(m.id) === String(id))?.aid || "агент";
  display8("Прогон №" + String(id).split("-").at(-1),
    row10(ic("runs") + "<b>" + esc(агент) + "</b>" + sp
      + '<small class="status11 ' + (ok ? "done" : "wait") + '">' + (ok ? "Проверено" : "Замечания") + "</small>")
    + nums([["Стоимость", money(+cost.rub || 0)],
      ["Токены", токены ? токены.toLocaleString("ru-RU") : "—"],
      ["Время", сек != null ? сек + " с" : "—"],
      ["Находок", String(находки.length)]])
    // честная строка обработки (14.12): замены были — прямо сколько; не было — и это
    // правда: наружу идёт только обезличенный текст, значит ноль замен = идентификаторы
    // наружу не передавались (свой бокс либо их не было во входе)
    + (замены
      ? row10('<small class="status11 done">' + "Прямые идентификаторы не передавались · замен " + замены["сколько"] + "</small>")
      : row10('<small class="status11 done">' + "Прямые идентификаторы наружу не передавались" + "</small>"))
    // Вывод прогона (мокаповская строка `<p>answer</p>`): сервер собирает summary_lines —
    // «что СКАЗАЛ прогон», по строке на смысловой кусок; живые данные, не демо-текст
    + (Array.isArray(d["summary_lines"]) && d["summary_lines"].length
      ? "<b>Вывод</b>" + d["summary_lines"].map((s) => help8(String(s))).join("") : "")
    + (находки.length ? "<b>Находки</b>" + находки.map((f, x) => log13("findingInfo:" + x,
      String(f["проверка"] || f["наблюдение"] || "находка"),
      String(f["правило"] || "") + (f["поле"] ? " · " + f["поле"] : "") + (f["класс"] ? " · " + f["класс"] : ""),
      ok ? "green13" : "gold13",
      f["сумма"] != null ? '<span class="currency">' + money(+f["сумма"] || 0) + "</span>" : "")).join("")
      : empty("Находок нет — прогон чистый."))
    // «Основания и исполнение» по образцу мокаповской модалки прогона — живыми числами:
    // модели из счёта, стоимость, замены, объём навыков/доставки
    + "<b>Основания и исполнение</b>"
    + help8("Модели · " + (Object.keys(byModel).join(", ") || "—")
      + "\nСтоимость · " + money(+cost.rub || 0)
      + (замены ? "\nЗамен персональных данных · " + String(замены["сколько"] || 0)
        : "\nПрямые идентификаторы наружу не передавались")
      + "\nНавыков · " + ((d.skill_outputs || []).length) + " · доставка · "
      + ((d.delivery || []).length) + " шаг(ов)")
    + entry("privacy13:" + id, "Как обработаны данные", "Замены и адреса моделей", "shield")
    + entry("handover13:" + id, "Передать агенту", "Черновик поручения в чате")
    + entry("linkProject13:" + id, "Проект",
      liveProj13.r[String(id)] != null ? projectNames[liveProj13.r[String(id)]] || "проект" : "Выберите проект")
    + entry("bRun13:" + id, "На доску отдела", "По одному факту на навык прогона", "board"),
    ln("origin13:" + id, "К диалогу", "chat") + out("pdf13:" + id, "Отчёт PDF", "download")
    + out("runDown13", "В конец", "down")     // длинные карточки: прыгнуть к находкам/низу (жалоба 15.12)
    + ln("lstar13:" + id, liveStars13.has(String(id)) ? "★ В избранном" : "☆ В избранное"));
}
async function liveOrigin(id) {
  const р = await api("/api/modules/runs/origin/" + encodeURIComponent(id)).catch(() => null);
  const нить = р && р["найдено"] && р["нить"];
  document.querySelector("#dlg")?.close();
  if (!нить) { notify12("Диалог этого прогона не найден"); return; }
  const j = threads.findIndex((t) => String(liveIds.get(t)) === String(нить["thread_id"]));
  if (j < 0) { notify12("Диалог не в списке — обновите страницу"); return; }
  await openThread(j);
}

// «Как обработаны данные» прогона (мокаповский экран privacy111, 14.12 — теперь с живыми
// числами): что заменялось, на каких моделях, что с этим происходит дальше. Место мокапа
// заменяем честным содержимым: счёт из run_metrics, список моделей из cost, политика —
// словами о реальном контракте (карта не сохраняется, ответ восстанавливается на сервере).
async function liveRunPrivacy13(id) {
  const d = await api("/api/modules/runs/item/" + encodeURIComponent(id)).catch(() => null);
  if (!d || d.error) { notify12("Прогон не читается: " + ((d && d.error) || "сеть")); return; }
  const rm = d.run_metrics || {}, замены = rm["замены"] || null, cost = rm.cost || {};
  const byModel = cost.by_model || {};
  const внешние = new Set((замены && замены["внешние_модели"]) || []);
  const виды = (замены && замены["по_видам"]) || {};
  const агент = liveRuns?.find((m) => String(m.id) === String(id))?.aid || "агент";
  display8("Как обработаны данные",
    row10(ic("shield") + "<b>" + esc(агент) + "</b>" + sp
      + '<small class="status11 done">'
      + (замены ? "замены применены" : "идентификаторы наружу не шли") + "</small>")
    + nums([["Замен персональных данных", String(замены ? замены["сколько"] : 0)],
      ["Внешних моделей", String(внешние.size || 0)],
      ["Моделей всего", String(Object.keys(byModel).length || 0)]])
    + (Object.keys(виды).length ? "<b>Что заменялось</b>"
      + Object.entries(виды).map(([вид, к]) => log13("z" + вид, "Вид " + String(вид), "замен " + к, "green13")).join("") : "")
    + (Object.keys(byModel).length ? "<b>Модели</b>" + Object.entries(byModel).map(([м, в]) =>
      row10("<b>" + esc(м) + "</b>" + sp + tag(внешние.has(м) ? "внешний провайдер" : "свой бокс / реестр"))
      + help8("токены " + ((+в.input_tokens || 0) + (+в.output_tokens || 0)).toLocaleString("ru-RU")
        + " · " + money(+в.rub || 0))).join("") : "")
    + "<b>Политика</b><p>Во внешние модели текст уходит с плейсхолдерами вместо прямых "
    + "идентификаторов (реквизиты, номера счетов и карт, почта, телефоны). Карта "
    + "соответствий нигде не сохраняется — ответ восстанавливается на сервере до показа: "
    + "вы видите свои значения, провайдер — нет. Своему боксу текст уходит как есть.</p>"
    + help8("Счёт v1: внутренние вызовы инструментов навыков (к своим данным) в число замен не входят —"
      + " наружу идёт только обезличенный текст.")
    + entry("detail:" + id, "К карточке прогона", "Итог, находки, стоимость"),
    out("close", "Закрыть"));
}

// ── результаты: готовые живые прогоны вместо демо-отчётов ──────────────────────────────────────
// Мокаповский filterRows() строит «Результаты» по results() (демо-сообщения). Для живого слоя —
// те же записи журнала в вёрстке результатов (entry с иконкой документа). Вкладки: «Отчёты» —
// чистые прогоны, «Сводки» — с замечаниями, «Избранное» — личный список в localStorage
// (звезда в карточке прогона; ручки на сервере нет, данные живут в браузере).
const superFilterRows = filterRows;
filterRows = () => {
  if (view !== "results" || !liveRuns) return superFilterRows();
  let ms = liveRuns.filter((m) => [m.q, m.id, m.aid].join(" ").toLowerCase().includes(rquery.toLowerCase()));
  if (tab === 1) ms = ms.filter((m) => m.runState === "clean");
  if (tab === 2) ms = ms.filter((m) => m.runState === "partial");
  if (tab === 3) ms = ms.filter((m) => liveStars13.has(String(m.id)));
  return ms.map((m) => entry("result:" + m.id, m.title,
    m.aid + " · №" + String(m.id).split("-").at(-1) + (дата(m.created) ? " · " + дата(m.created) : ""),
    "doc", m.runState === "partial" ? tag("Есть замечания") : tag(m.runState === "clean" ? "Проверено" : "Без проверки"))).join("")
    || empty(tab === 3 ? "В избранном пусто — звезда ставится в карточке прогона." : "Результатов нет — запустите агента в чате.");
};

// ── расходы: живые числа вместо демо-квоты ─────────────────────────────────────────────────────
// Личная квота (FR-12, 14.12): лимиты стоимости назначает администратор в вебе (llm_limits,
// скоупы user/dept/global) — теперь их видно и здесь. Квоты нет → факт за сутки из runs/spend
// и честная строка «квоту назначает администратор». Полоса демо-квоты не возвращается.
let liveQuota13 = null;    // {назначено, лимиты: [{скоуп, soft_₽, hard_₽, окно_с, потрачено_₽}], мой_расход_₽}
async function loadQuota13() {
  const р = await api("/api/modules/cabinet/quota").catch(() => null);
  if (р && !р.error) liveQuota13 = р;      // старый сайдкар/отказ — остаёмся на честной строке
}
function liveQuotaScope13(вид) {
  if (!liveQuota13 || !liveQuota13["назначено"]) return null;
  return (liveQuota13["лимиты"] || []).find((x) => x["скоуп"] === вид) || null;
}
function liveSpendRail() {
  const факт = Math.round((spend && spend["всего_руб"]) || 0);
  const уход = Math.round((spend && spend["уход_руб"]) || 0);
  const л = liveQuotaScope13("user") || liveQuotaScope13("dept");
  if (л) {
    // полоса демо-квоты мокапа, но с живыми числами: потрачено берём максимум из
    // серверного счёта и локального (runs/spend), чтобы полоса не врала в чью-то пользу
    const лимит = Math.max(+л["hard_₽"] || 0, +л["soft_₽"] || 0);
    const потрачено = Math.max(факт, Math.round(+л["потрачено_₽"] || 0));
    const доля = лимит ? Math.min(100, Math.round((потрачено / лимит) * 100)) : 0;
    const метка = л["скоуп"] === "user" ? "личная квота" : "квота отдела";
    const жёстко = +л["hard_₽"] && потрачено >= +л["hard_₽"];
    return '<section class="stack rail11"><div class="row"><b>' + метка + "</b>" + sp
      + "<small>" + (окно_строкой(л["окно_с"])) + "</small></div><h2>" + потрачено + " ₽ из " + лимит + " ₽</h2>"
      + '<div class="cost11" role="meter" aria-label="Расход" aria-valuenow="' + потрачено
      + '" aria-valuemax="' + лимит + '"><i style="width:' + доля + '%"></i></div>'
      + help8((жёстко ? "ЛИМИТ ДОСТИГНУТ · " : "") + "Свой бокс · " + уход + " ₽"
        + (+л["soft_₽"] && потрачено >= +л["soft_₽"] ? " · мягкий порог пройден" : "")) + "</section>";
  }
  return '<section class="stack rail11"><div class="row"><b>Расход за сутки</b>' + sp
    + "<small>" + (spend ? "факт" : "…") + "</small></div><h2>" + факт + " ₽</h2>"
    + help8("Свой бокс · " + уход + " ₽ · квоту назначает администратор в вебе") + "</section>";
}
function окно_строкой(с) {
  const ч = Math.round((+с || 0) / 3600);
  return ч === 24 ? "сутки" : ч === 168 ? "неделя" : ч === 720 ? "месяц" : ч ? ч + " ч" : "—";
}
// ── Расходы: столбчатая статистика по суткам (слово владельца 15.12) ─────────────────────────────
// Сверху столбцы по дням (агентные + чат, токены и ₽, окно 1/7/30), под ними перечень прогонов
// с цветовой дифференциацией по типу затрат. Числовой источник — серверный учёт событий
// (usage_store); старый сайдкар ручку не знает — тогда ось дней строится из журнала прогонов
// (только ₽, токенов в сводке нет) с честной пометкой, а не тихим нулём.
let liveSpendDays13 = 7;                 // окно статистики: 1 | 7 | 30 суток
let liveSpendMetric13 = "tok";           // столбцы: tok — токены, rub — рубли
function liveNum13(х) { return (+х || 0).toLocaleString("ru-RU"); }
async function liveBudget() {
  const usage = await api("/api/modules/runs/usage?days=" + liveSpendDays13).catch(() => null);
  const ось = {};
  for (let i = liveSpendDays13 - 1; i >= 0; i--) {
    const d = new Date(Date.now() - i * 86400000).toISOString().slice(0, 10);
    ось[d] = { chat: { токены: 0, руб: 0 }, agents: { токены: 0, руб: 0 } };
  }
  if (usage && usage.days) {
    for (const d of Object.keys(ось)) {
      const я = usage.days[d] || {};
      ось[d] = { chat: { токены: +(я.chat || {}).токены || 0, руб: +(я.chat || {}).руб || 0 },
                 agents: { токены: +(я.agents || {}).токены || 0, руб: +(я.agents || {}).руб || 0 } };
    }
  } else {
    for (const m of liveRuns || []) {
      const я = ось[String(m.created || "").slice(0, 10)];
      if (я) я.agents.руб += +m.cost || 0;
    }
  }
  const мет = liveSpendMetric13 === "rub" ? "руб" : "токены";
  const шкала = 96;                       // высота столбца, px — сегменты считаем пикселями,
  const все = Object.values(ось);          // вложенные %-высоты в flex капризны
  const макс = Math.max(1, ...все.map((я) => (+я.agents[мет] || 0) + (+я.chat[мет] || 0)));
  let колонки = "";
  for (const d of Object.keys(ось)) {
    const я = ось[d], аг = +я.agents[мет] || 0, чт = +я.chat[мет] || 0;
    колонки += '<div class="b13" title="' + d + " · агентные " + liveNum13(аг) + (мет === "токены" ? " ток" : " ₽")
      + " · чат " + liveNum13(чт) + (мет === "токены" ? " ток" : " ₽") + '"><i class="ch13" style="height:'
      + (чт ? Math.max(2, Math.round((чт / макс) * шкала)) : 0) + 'px"></i><i class="ag13" style="height:'
      + (аг ? Math.max(2, Math.round((аг / макс) * шкала)) : 0) + 'px"></i><span>' + d.slice(8) + "</span></div>";
  }
  const сумма = (кто, поле) => все.reduce((с, я) => с + (+я[кто][поле] || 0), 0);
  const строки = [];                       // перечень под статистикой: прогоны + чат одним хронорядом
  for (const m of liveRuns || []) {
    строки.push({ at: String(m.created || ""), html: log13("detail:" + m.id,
      m.aid + " · №" + String(m.id).split("-").at(-1),
      (дата(m.created) ? дата(m.created) + " · " : "") + "агентный сценарий",
      "purple13", "<small>" + money(m.cost) + "</small>") });
  }
  for (const e of (usage && usage.events) || []) {
    if (e.kind !== "chat") continue;      // агентные уже показаны карточками прогонов выше
    строки.push({ at: String(e.at || ""), html: '<div class="log13 gold13"><div class="stream13"><div>'
      + "<span>Запрос в чате" + (e.model ? " · " + esc(e.model) : "") + "</span><small>" + esc(e.at || "")
      + '</small></div></div><small>' + liveNum13(e.tokens) + " ток · " + money(e.rub) + "</small></div>" });
  }
  строки.sort((a, c) => String(c.at).localeCompare(String(a.at)));
  display8("Расходы",
    '<div class="row"><b>Статистика по дням</b>' + sp
      + [1, 7, 30].map((n) => b("bdays13:" + n, n === 1 ? "сутки" : n + " дней", "", n === liveSpendDays13 ? "on" : "")).join("")
      + '<span style="width:10px"></span>'
      + b("bmetric13:tok", "токены", "", liveSpendMetric13 === "tok" ? "on" : "")
      + b("bmetric13:rub", "₽", "", liveSpendMetric13 === "rub" ? "on" : "") + "</div>"
    + '<div class="bars13">' + колонки + "</div>"
    + '<div class="barLeg13"><span><i class="ag13"></i>агентные сценарии</span><span><i class="ch13"></i>запросы чата</span></div>'
    + nums([["Агентные", liveNum13(сумма("agents", "токены")) + " ток · " + money(сумма("agents", "руб"))],
      ["Чат", liveNum13(сумма("chat", "токены")) + " ток · " + money(сумма("chat", "руб"))],
      ["Всего за окно", liveNum13(сумма("agents", "токены") + сумма("chat", "токены")) + " ток · "
        + money(сумма("agents", "руб") + сумма("chat", "руб"))]])
    + (usage ? "" : help8("Учёт токенов и чата появится после обновления приложения — столбцы пока считают прогоны по ₽."))
    + liveSpendRail()
    + (liveQuota13 && liveQuota13["назначено"]
      ? "<b>Лимиты</b>" + (liveQuota13["лимиты"] || []).map((л) =>
        row10("<b>" + ({ user: "Личный", dept: "Отдел", global: "Вся установка" }[л["скоуп"]] || л["скоуп"]) + "</b>"
          + tag(окно_строкой(л["окно_с"])))
        + nums([["Мягкий порог", л["soft_₽"] != null ? money(+л["soft_₽"]) : "—"],
          ["Жёсткий стоп", л["hard_₽"] != null ? money(+л["hard_₽"]) : "—"],
          ["Потрачено", л["потрачено_₽"] != null ? money(+л["потрачено_₽"]) : л["пометка"] || "—"]])).join("")
      : help8("Личные лимиты не назначены — квоту назначает администратор в вебе («Настройки → LLM-лимиты»)."))
    + (строки.length ? "<b>Прогоны и списания</b>" + строки.map((с) => с.html).join("")
      : empty("Списаний пока нет.")),
    out("csv13", "Экспорт CSV", "download"));
  const д13 = document.getElementById("dlg");
  if (д13) д13.classList.add("wide13");   // display8 ставит свой className — расширяем после
}

// ── личные списки: localStorage → PG (слово владельца 14.12) ────────────────────────────────────
// Организация РАБОТЫ человека (избранное, шаблоны, проекты, фильтр) переезжает на сервер:
// переустановка браузера/машины их больше не теряет. localStorage остаётся офлайн-кэшем —
// сервер сильнее локальной копии, пустой сервер миграционно принимает локальную один раз;
// запись при каждом изменении — fire-and-forget, отказ (старый сайдкар, нет сети) локальную
// копию не рушит. Вёрстка и места — мокаповские, как и раньше.
function ls13(ключ, дефолт) { try { const v = JSON.parse(localStorage.getItem(ключ)); return v ?? дефолт; } catch { return дефолт; } }
function lsSave13(ключ, v) { try { localStorage.setItem(ключ, JSON.stringify(v)); } catch {} }
const liveStars13 = new Set(ls13("abop113.stars", []));   // run_id → в избранном
let liveTpl13 = ls13("abop113.tpl", []);                  // [{q, ag, an}] — текст поручения + агент
let liveChFlags13 = ls13("abop113.chflags", {});          // thread_id → {star, pin} — чат в «Недавних»
let liveProj13 = ls13("abop113.projects", null) || { list: [], t: {}, r: {} };
//   list — названия проектов (кормят мокаповский projectNames), t — thread_id → проект, r — run_id → проект
const PREF_KEYS13 = ["abop113.stars", "abop113.tpl", "abop113.chflags", "abop113.projects",
  "abop113.astars", "abop113.arecent", "abop113.filter", "abop113.urls", "abop113.chattools",
  "abop113.sound"];
function prefApply13() {
  // in-memory структуры читают localStorage ДО initLive — серверные значения применяем
  // сюда (после того как loadPrefs13 влил их в localStorage); filter/urls читает сам
  // initLive ниже по ходу — они подхватят обновлённый localStorage без нас.
  liveStars13.clear();
  for (const x of ls13("abop113.stars", [])) liveStars13.add(String(x));
  liveTpl13 = ls13("abop113.tpl", []);
  liveChFlags13 = ls13("abop113.chflags", {});
  liveProj13 = ls13("abop113.projects", null) || { list: [], t: {}, r: {} };
  liveThrTools13 = ls13("abop113.chattools", {}) || {};
  liveAStars13.clear();
  for (const x of ls13("abop113.astars", [])) liveAStars13.add(String(x));
  liveARecent13 = ls13("abop113.arecent", []);
}
function prefSave13(ключ, v) {
  lsSave13(ключ, v);
  // fire-and-forget: ответ не ждём, отказ глушим — локальная копия уже записана
  void api("/api/modules/cabinet/prefs", { method: "PUT", body: JSON.stringify({ key: ключ, value: v }) })
    .catch(() => {});
}
async function loadPrefs13() {
  try {
    const d = await api("/api/modules/cabinet/prefs");
    if (!d || d.error) return;               // старый сайдкар без ручки (до релиза) — живём на localStorage
    const свои = d.prefs || {};
    for (const k of PREF_KEYS13) {
      if (свои[k] != null) lsSave13(k, свои[k]);        // сервер сильнее локальной копии
      else {
        const лок = ls13(k, null);
        if (лок != null) void api("/api/modules/cabinet/prefs",   // миграция: один раз по ключу
          { method: "PUT", body: JSON.stringify({ key: k, value: лок }) }).catch(() => {});
      }
    }
    prefApply13();
  } catch { /* нет связи — остаёмся на localStorage, попробуем при следующем старте */ }
}

// «Шаблоны» из «Возможностей чата»: живой список вместо демо-tpl мокапа
function liveTemplates13() {
  display8("Шаблоны",
    liveTpl13.map((r, x) => entry("tpl13:" + x, r.q, r.an || "агент", "doc")).join("")
    || empty("Шаблонов нет — сохраните поручение из «Ещё ⌄» карточки прогона."),
    "", "tools");
}
// «Передать результат» (мокаповский handover): список живых агентов, выбор → черновик поручения
function liveHandover13(rid) {
  display8("Передать результат",
    A.map((t, j) => liveAIds13[j] == null ? "" : entry("pass13:" + rid + ":" + j, t[0], t[2] || t[3] || "", t[1])).join("")
    || empty("Живых агентов нет."),
    "", "");
}
// меню выбора проекта: цель — «c» (текущий диалог) или run_id (результат)
function liveProjectPick13(цель) {
  display8("Проект",
    projectNames.map((t, x) => entry("assignP13:" + x + ":" + цель, t, "")).join("")
    || empty("Проектов нет — создайте первый."),
    out("addProject:" + цель, "Новый проект", "plus"), "");
}
// карточка проекта: живые диалоги и прогоны этого проекта
function liveProject13(п) {
  const чаты = threads.map((t, j) => (liveIds.has(t) && liveProj13.t[liveIds.get(t)] === п)
    ? entry("thread:" + j, t.title || "Новый чат", "", "chat") : "").join("");
  const прог = (liveRuns || []).filter((m) => liveProj13.r[String(m.id)] === п)
    .map((m) => entry("result:" + m.id, m.title, m.aid + " · №" + String(m.id).split("-").at(-1), "doc")).join("");
  display8(projectNames[п] || "Проект",
    "<b>Диалоги</b>" + (чаты || empty("Диалогов проекта нет — начните из карточки."))
    + "<b>Результаты</b>" + (прог || empty("Результатов проекта нет.")),
    primary("projectChat13:" + п, "Начать диалог", "plus"));
}

// ── облик живых модалок = мокаповский (критичная находка аудита) ─────────────────────────────────
// act12 ставит route12/anchor12 ДО display8, и appearance12 выбирает облик: fast12-сет → поповер,
// center12-список → 520px, иначе лист 640px. liveAct обходит act12 — ставим сами, иначе живая
// модаль получает облик от ПРОШЛОГО действия (лист там, где в мокапе поповер).
function liveRoute13(key) {
  route12 = key;
  if (!modal.open) {
    let el = origin12 && origin12.isConnected ? origin12 : document.activeElement;
    if (!el || el === document.body) el = id("prompt");
    anchor12 = el ? el.getBoundingClientRect() : null;
  } else if (!modal.classList.contains("pop12")) anchor12 = null;
}

// ── клиенты: живой реестр, карточка, перечитка, вкл/выкл, подключение (probe → save) ────────────
// Решение владельца 14.12: «полностью живые». orgs/clients мокапа заполняем живыми названиями —
// строка контекста чата и пульт отдела рисуют их сами. Пароль только проезжает (сайдкар не хранит).
let liveClients13 = null;             // null — не грузили; [] — реестр пуст
let liveClIdx13 = new Map();          // id клиента → индекс в активных (для org: контекста)
async function loadClients13() {
  const р = await api("/api/modules/clients/registry?все=1").catch(() => null);
  if (!р || !р.ok || !Array.isArray(р["клиенты"] ? р["клиенты"] : р.clients)) return;   // сайдкар не ответил — демо остаётся
  const все = (р["клиенты"] || р.clients || []).map((к) => ({
    id: String(к.id || ""), название: String(к["название"] || ""), организация: String(к["организация"] || ""),
    система: String(к["система"] || "1С"), адрес: String(к["адрес"] || ""),
    период_с: String(к["период_с"] || ""), период_по: String(к["период_по"] || ""),
    схема_учёта: String(к["схема_учёта"] || "базовая"), состояние: String(к["состояние"] || "активен"),
    примечание: String(к["примечание"] || ""), ждёт: +(к["ждёт_находок"] || 0),
    инн: String(к["инн"] || ""), выключен_с: String(к["выключен_с"] || ""), обновлён_с: String(к["обновлён_с"] || ""),
  }));
  const актив = все.filter((к) => к["состояние"] !== "выключен");
  liveClients13 = все;
  liveClIdx13 = new Map(актив.map((к, j) => [к.id, j]));
  // orgs мокапа: демо-строки уходят, приходят живые клиенты + «Без клиента» последним.
  // clients[] должен совпадать по длине (dashboard13 читает clients[i].live/stamp)
  orgs.splice(0, orgs.length, ...актив.map((к) => к["название"] || к["организация"] || к.id));
  if (!orgs.includes("Без клиента")) orgs.push("Без клиента");
  liveNoOrg13 = orgs.length - 1;
  clients.splice(0, clients.length, ...актив.map((к) => ({ live: true, stamp: к["обновлён_с"] ? "вычитка " + к["обновлён_с"].slice(11, 16) : "не вычитывался", rev: 0, pause: null, pauseWho: "" })),
    { live: false, stamp: "", rev: 0, pause: null, pauseWho: "" });       // «Без клиента» — не клиент
  loadSrc13();      // источники композера = те же клиенты (+ КБ, если уже загружена)
}
function clSub13(к) {
  const выкл = к["состояние"] === "выключен";
  return [к["организация"] || к["название"], к["система"], к["схема_учёта"] !== "базовая" ? "схема «" + к["схема_учёта"] + "»" : "",
    (к["ждёт"] ? "ждёт находок: " + к["ждёт"] : ""), выкл ? "выключен" + (к["выключен_с"] ? " " + к["выключен_с"].slice(11, 16) : "") : "",
    к["обновлён_с"] ? "вычитка " + к["обновлён_с"].slice(11, 16) : ""].filter(Boolean).join(" · ");
}
function liveClientsModal13() {
  liveRoute13("clients");
  const список = (liveClients13 || []).map((к, j) => entry("client13:" + j, к["название"] || к["организация"] || к.id,
    clSub13(к), "user", "", к["состояние"] === "выключен" ? "quiet" : "")).join("");
  display8("Клиенты",
    (liveClients13 || []).length ? список : empty("В реестре нет ни одного клиента. Заведите первого — нужен адрес базы и пароль служебного пользователя OData."),
    primary("addClient13", "Подключить клиента", "plus"));
}
function liveClientCard13(j) {
  const к = (liveClients13 || [])[j]; if (!к) return;
  const выкл = к["состояние"] === "выключен";
  const пол = (и, з) => з ? "<b>" + и + "</b><p>" + esc(з) + "</p>" : "";
  const jOrg = liveClIdx13.get(к.id);
  liveRoute13("client13");
  display8(к["название"] || к["организация"] || "Клиент",
    row10(tag(выкл ? "выключен" : "активен") + sp + logo13(к["система"]) + sp + tag(к["система"]) + sp + (к["ждёт"] ? tag("ждёт находок · " + к["ждёт"]) : ""))
    + пол("Организация в базе", к["организация"]) + пол("Адрес публикации", к["адрес"]) + пол("Схема учёта", к["схема_учёта"])
    + пол("Период закрыт", [к["период_с"], к["период_по"]].filter(Boolean).join(" — ")) + пол("ИНН", к["инн"])
    + пол("Примечание", к["примечание"])
    + help8("Пароль доступа платформа хранит в своей установке и наружу не отдаёт. Удаления клиента нет намеренно: прогоны и находки — его история."),
    row10((jOrg != null ? b("org:" + jOrg, "В контекст чата", "", "outline", "Клиент уйдёт в контекст следующего поручения") : "") + sp
      + (выкл ? b("clState13:" + j, "Включить", "check") : b("clState13:" + j, "Выключить", "pause"))
      + out("clRef13:" + j, "Перечитать данные")),
    "user");
}
async function liveClientRefresh13(j) {
  const к = (liveClients13 || [])[j]; if (!к) return;
  notify12("Перечитываю «" + (к["название"] || к.id) + "» — до минуты на живой базе");
  document.querySelector("#dlg")?.close();
  const р = await api("/api/modules/clients/refresh/" + encodeURIComponent(к.id), { method: "POST" }).catch((e) => e);
  if (р && р.ok) { notify12("Данные клиента перечитаны его же рецептами"); await loadClients13(); render(view); }
  else notify12("Перечитка не удалась: " + (р && р.message || "сеть"));
}
async function liveClientState13(j) {
  const к = (liveClients13 || [])[j]; if (!к) return;
  const вкл = к["состояние"] === "выключен";
  const р = await api("/api/modules/clients/state/" + encodeURIComponent(к.id), { method: "POST", body: JSON.stringify({ состояние: вкл ? "активен" : "выключен" }) }).catch((e) => e);
  if (р && р.ok) { notify12("Клиент " + (вкл ? "включён — погоны снова ходят" : "выключен — прогоны не ходят")); await loadClients13(); document.querySelector("#dlg")?.close(); render(view); }
  else notify12("Не переключилось: " + (р && р.message || "сеть"));
}
let liveProbe13 = null;               // результат пробы: организации и схемы
function liveClientAdd13() {
  liveRoute13("addClient");
  display8("Подключить клиента",
    "<label>Адрес публикации базы<input id='clA' placeholder='https://server/odata/xx'></label>"
    + "<label>Логин служебного пользователя<input id='clL' value='odata.user'></label>"
    + "<label>Пароль<input id='clP' type='password'></label>"
    + help8("Проверка связи обязательна: организация выбирается ИЗ базы, а не набирается руками — набранное имя разойдётся с данными на символ, и расчёт молча даст ноль документов.")
    + '<div id="clProbeNode13"></div>',
    row10(out("clProbe13", "Проверить связь", "play") + out("close", "Отмена")));
}
async function liveClientProbe13() {
  const адрес = String(id("clA") && id("clA").value || "").trim(), пароль = String(id("clP") && id("clP").value || "");
  if (!адрес || !пароль) { warn("Нужны адрес базы и пароль служебного пользователя"); return; }
  notify12("Проверяю доступ — только чтение, до минуты");
  const р = await api("/api/modules/clients/probe", { method: "POST", body: JSON.stringify({ адрес, пароль, логин: String(id("clL") && id("clL").value || "odata.user") }) }).catch((e) => e);
  const узел = id("clProbeNode13"); if (!узел) return;
  if (!р || !р.ok) { узел.innerHTML = help8("База не ответила: " + (р && р.message || "сеть")); return; }
  liveProbe13 = { адрес, организации: (р["организации"] || []).map((о) => String(о["название"] || о || "")).filter(Boolean) };
  узел.innerHTML = (liveProbe13["организации"].length
    ? "<label>Организация<select id='clO'>" + liveProbe13["организации"].map((о) => "<option>" + esc(о) + "</option>").join("") + "</select></label>" : help8("Организаций в базе не найдено — проверьте адрес."))
    + "<label>Как называем клиента в реестре<input id='clN' maxlength='65'></label>";
  if (liveProbe13["организации"].length) { id("clO").focus(); }
}
async function liveClientSave13() {
  if (!liveProbe13 || !liveProbe13["организации"].length) { warn("Сначала проверьте связь — организация выбирается из базы"); return; }
  const организация = String(id("clO") && id("clO").value || "").trim();
  const название = String(id("clN") && id("clN").value || "").trim() || организация;
  notify12("Сохраняю карточку — платформа перепроверит связь сама");
  const р = await api("/api/modules/clients/save", { method: "POST", body: JSON.stringify({ адрес: liveProbe13["адрес"], пароль: String(id("clP") && id("clP").value || ""), организация, название }) }).catch((e) => e);
  if (р && р.ok) {
    document.querySelector("#dlg")?.close();
    notify12("Клиент «" + название + "» в реестре — можно пускать агентов");
    await loadClients13(); render(view);
  } else warn("Не сохранилось: " + (р && р.message || "сеть"));
}

// ── ИКА отдела (показатели пульта): живые слагаемые вместо «74,8» ───────────────────────────────
let liveIka13 = null;                 // {ика, слагаемые{…{значение,данных,почему}}, факты, почему_пусто}
let liveIkaDept13 = "";                 // семья (id), для которой посчитано — не мокаповский индекс
const liveIkaWarn13 = new Set();      // отделы, где про 403 уже сказали вслух (один тост на отдел)
async function loadIka13() {
  const fam = семьяМеста13();
  if (!fam) return;
  const р = await api("/api/modules/agents/families/ika?family=" + encodeURIComponent(fam)).catch((e) => e);
  if (р instanceof Error) {
    // 403 (семья не ваша / нет права) раньше означал молчаливый откат к демо-ИКА, и «не
    // считается» было не отличить от «посчитано». Говорим вслух; сеть (status 0) — тихо.
    if (р.status === 403 && !liveIkaWarn13.has(fam)) {
      liveIkaWarn13.add(fam);
      notify12("ИКА отдела не считается — нет права на семью «" + fam + "»");
    }
    return;
  }
  if (!р || р.ok === false) return;
  liveIka13 = р; liveIkaDept13 = fam;
  if (view === "dept") render("dept");
}
function икаТекст13(з) { return з == null ? "—" : String(Math.round(з * 100) / 100).replace(".", ","); }
function liveStats13() {
  const д = liveIka13 && liveIkaDept13 === семьяМеста13() ? liveIka13 : null;
  liveRoute13("stats13");
  const сл = (к, имя) => {
    const с = ((д && д["слагаемые"]) || {})[к] || {};
    return "<b>" + имя + "</b><p>" + (с["значение"] != null ? икаТекст13(с["значение"]) + " · данных " + с["данных"] : "не покрыто · " + (с["почему"] || "данных нет")) + "</p>";
  };
  display8("ИКА · " + (местоНазвание13() || deptNames[dept]),
    help8("Индекс качества агентов из машинных фактов: " + (д ? "принятие и доведение — реестр находок, формат — структуры навыков, first-time-right — очередь" : "считается из фактов — данных пока нет"))
    + (д ? "<b>ИКА · 30 дней</b><p style='font-size:22px'>" + икаТекст13(d["ика"]) + "</p>"
      + row10(Object.entries(d["факты"] || {}).map(([к, з]) => tag(к + " · " + з)).join("") || tag("фактов нет"))
      + сл("принятие", "Принятие") + сл("доведение", "Доведение") + сл("формат", "Формат") + сл("ftfr", "Первый раз — сразу верно")
      + (d["почему_пусто"] ? help8(d["почему_пусто"]) : "")
      : help8("Прогонов в окне нет — ИКА считается после первых прогонов отдела.")),
    out("go:runs", "Журнал прогонов", "runs"));
}
// патчи пульта: ИКА в кнопке показателей, живые задачи отдела в блок «Поручения»
function patchDept13() {
  if (view !== "dept") return;
  const span = document.querySelector("#metricsToggle span");
  if (span && liveIka13 && liveIkaDept13 === семьяМеста13() && liveIka13["ика"] != null) span.textContent = "ИКА " + икаТекст13(liveIka13["ика"]);
  const блок = document.querySelector("#w14-jobs");
  if (блок && liveDeptTasks13) {
    [...блок.children].forEach((el) => { if (!el.classList.contains("wh14")) el.remove(); });
    const строки = liveDeptTasks13.slice(0, 4).map((т, x) => entry("dtask13:" + x, String(т["текст"] || "задача").slice(0, 80),
      (т["статус"] || "") + (т["подзадач"] ? " · подзадач: " + т["подзадач"] : ""), "agents")).join("");
    блок.insertAdjacentHTML("beforeend", строки || empty("Задач отделу не давали."));
  }
}

// полоса «Показатели»: мокап рисовал демо-ИКА 74,8 и счётчики демо-находок; здесь —
// живой ИКА отдела (если посчитан) и счётчики живого реестра находок (issues уже подменён)
const superHealth14 = health14;
health14 = () => {
  if (!liveFindings13 && !(liveIka13 && liveIkaDept13 === семьяМеста13())) return superHealth14();
  const { fresh, done, active } = dayCounts();       // dayCounts читает issues — они живые
  const ика = liveIka13 && liveIkaDept13 === семьяМеста13() ? liveIka13 : null;
  const есть = ика && ика["ика"] != null;
  const line = [
    ["ИКА отдела · 30 дн.", есть ? икаТекст13(ика["ика"]) : "—", есть ? "из машинных фактов" : (ика && ика["почему_пусто"]) || "прогонов в окне нет", есть ? "stats13" : "metric:nohistory"],
    ["Обнаружено сегодня", fresh.length, "Новые группы находок", "metric:fresh"],
    ["Решено сегодня", done.length, "по реестру находок", "metric:done"],
    ["Открыто на конец дня", active.length, "Остаётся в работе", "metric:active"],
    ["Отчёты", (liveRuns || []).filter((m) => m.runState === "clean").length, "готовые прогоны", "go:results"],
  ];
  return '<div class="health14" style="--cards:' + line.length + '">'
    + line.map(([l, n, d, k], i) => b(k, "<span>" + l + "</span><strong>" + n + "</strong>" + (i === 0 ? "<i></i>" : "") + "<small>" + d + "</small>")).join("") + "</div>";
};

// ── задачи отдела (супервайзер): POST /departments/{fid}/tasks — «Отдать отделу» ────────────────
// Решение владельца 14.12: задача отдела — живая, супервайзер декомпозирует и ставит подзадачи.
let liveDeptTasks13 = null;           // null — не грузили
async function loadDeptTasks13() {
  const fam = семьяМеста13();
  if (!fam) return;
  const р = await api("/api/modules/agents/departments/" + encodeURIComponent(fam) + "/tasks").catch(() => null);
  if (!р || р.ok === false) return;
  liveDeptTasks13 = (р["задачи"] || []).slice(0, 20);
  if (view === "dept") render("dept");
}
const productPlans13 = {
  decision: "Оценка инициативы", idea: "Проработка идеи", weekly: "Недельный отчёт",
  feature: "Подготовка функции", competition: "Анализ конкурентов", meeting: "Итоги встречи"
};
function liveDeptTask13() {
  liveRoute13("teamLive13");
  const текст = String(id("task14") && id("task14").value || draft14[dept] || "").trim();
  display8("Отдать отделу · " + (местоНазвание13() || deptNames[dept]),
    help8("Супервайзер отдела разложит поручение на подзадачи-результаты и поставит их в очередь. Формулировка целиком уходит в задачу.")
    + (семьяМеста13() === "product" ? "<label>Сценарий<select id='dtPlan'><option value=''>Автовыбор</option>"
      + Object.entries(productPlans13).map(([k, v]) => `<option value="${k}">${v}</option>`).join("")
      + "</select></label><label id='dtSubject' hidden>ID существующей заявки<input id='dtIntake' autocomplete='off'></label>" : "")
    + "<label>Поручение отделу<textarea id='dtT' rows='3'>" + esc(текст) + "</textarea></label>"
    + (liveDeptTasks13 && liveDeptTasks13.length
      ? "<b>Последние задачи отдела</b>" + liveDeptTasks13.slice(0, 4).map((т, x) => entry("dtask13:" + x, String(т["текст"] || "задача").slice(0, 80), (т["статус"] || "") + (т["подзадач"] ? " · подзадач: " + т["подзадач"] : ""), "agents")).join("")
      : ""),
    primary("teamGo13", "Отдать отделу") + out("close", "Отмена"));
  id("dtPlan")?.addEventListener("change", e => { id("dtSubject").hidden = !e.target.value; });
}
async function liveDeptTaskGo13() {
  const текст = String(id("dtT")?.value || "").trim();
  if (!текст) { warn("Напишите поручение — супервайзер декомпозирует его"); return; }
  const fam = семьяМеста13();
  const цепочка = id("dtPlan")?.value;
  const intake_id = id("dtIntake")?.value.trim();
  if (цепочка && (!intake_id || fam !== "product" || !Object.hasOwn(productPlans13, цепочка))) {
    warn("Выберите сценарий продукта и укажите ID существующей заявки"); return;
  }
  await sendDeptTask13(fam, цепочка ? { текст, цепочка, предмет: { intake_id } } : { текст });
}
async function sendDeptTask13(fam, body) {
  notify12("Отдаю отделу — супервайзер раскладывает на подзадачи, это до минуты");
  document.querySelector("#dlg")?.close();
  const р = await api("/api/modules/agents/departments/" + encodeURIComponent(fam) + "/tasks", { method: "POST", body: JSON.stringify(body) }).catch((e) => e);
  if (р?.задача?.id && р.ok !== false) {
    const шаги = р.подзадачи || [];
    const стоп = шаги.find(s => s.статус === "эскалация");
    notify12(стоп ? "Задача сохранена · требуется вмешательство: " + (стоп.причины?.[0] || стоп.навык || "проверьте карточку")
      : шаги.length ? "Задача принята · подзадач: " + шаги.length
      : "Задача сохранена без запуска: " + (р.почему_пусто || "уточните поручение"));
    await loadDeptTasks13(); render(view);
  } else notify12("Проверьте последние задачи перед повтором: " + (р?.message || р?.error || "нет подтверждения"));
}
async function liveDeptTaskCard13(x) {
  const т = (liveDeptTasks13 || [])[x]; if (!т) return;
  const р = await api("/api/modules/agents/departments/" + encodeURIComponent(семьяМеста13()) + "/tasks/" + encodeURIComponent(т.id)).catch(() => null);
  if (!Array.isArray(р?.подзадачи)) { warn("Не удалось загрузить карточку задачи. Обновите список и попробуйте снова."); return; }
  const под = р.подзадачи;
  liveRoute13("dtask13");
  display8("Задача отдела",
    help8(String(т["текст"] || ""))
    + row10(tag(р.задача?.статус || т.статус || "") + sp + tag("подзадач: " + под.length))
    + под.map(s => (s.ошибка_уточнения ? help8("Не удалось загрузить уточнения: " + s.ошибка_уточнения) : "")
      + Object.values(s.уточнения || {}).map(q => help8([q.текст, q.отдел, q.статус].filter(Boolean).join(" · "))).join("")).join("")
    + (р.ответы?.length ? "<b>Ответы отделов</b>" + р.ответы.map(x => help8(String(x.результат))).join("") : "")
    + (р.результаты?.length ? "<b>Отчёты по этапам</b>" + р.результаты.map(x =>
      /^[\w.-]+$/.test(x.run_id || "") ? out("pdf13:" + x.run_id, esc(x.номер + ". " + x.навык + " · PDF"), "download") : "").join("") : "")
    + (под.length ? "<b>Подзадачи</b>" + под.map((s) => help8((s["вид"] || s["навык"] || "подзадача") + " · " + (s["статус"] || "")
      + (s["критерии"] ? " — " + String(s["критерии"]).slice(0, 120) : ""))).join("") : help8("Подзадач нет — супервайзер вернётся с вопросом или человек уточнит предмет.")),
    out("close", "Закрыть"));
}

// ── реестр находок: живые карточки пилота 1С в мокаповских strip10/finding14 ────────────────────
// issues мокапа подменяем живыми (id 1000+, чтобы не слипнуться с демо-ключами issue:0…9):
// flow14, реестр и «Сейчас» рисуют их мокаповской вёрсткой, клик ведёт в живую карточку.
let liveFindings13 = null;            // ответ /findings/list {items, total, metrics}
const liveFind13Index = new Map();    // мокаповский id (1000+x) → индекс живой карточки
function liveIssue13(c, x) {
  const л = c.group_status || c.label?.["состояние"] || "";
  const ст = л === "исправлено" ? 3 : л === "подтверждено" ? 1 : л === "отклонено" ? 4 : 0;
  return { title: String(c["check"] || "находка"), org: -1, sum: c["amount"] == null ? null : +c["amount"],
    rest: null, stage: ст, id: 1000 + x, run: String(c["run_id"] || ""), lines: null, f28: false,
    count: defectCount09(c), closed: л === "исправлено", live: x };
}
async function loadFindings13() {
  const р = await api("/api/modules/findings/list").catch(() => null);
  if (!р || !Array.isArray(р.items)) return;
  liveFindings13 = р;
  const xs = р.items.map(liveIssue13);
  issues.splice(0, issues.length, ...xs);
  liveFind13Index.clear(); xs.forEach((з, x) => liveFind13Index.set(з.id, x));
  if (typeof sel !== "undefined") sel.clear();
}
const superFindings = findings;
let findingClient09 = "";
const client09 = c => c["клиент"] || c["организация"] || "";
const defectCount09 = c => c.evidence?.defects?.length || (c.co_defects?.length || 0) + 1;
function findingRows09() {
  const xs = (liveFindings13?.items || []).map((c, x) => ({ c, x }))
    .filter(({ c }) => !findingClient09 || client09(c) === findingClient09);
  return sort10 ? xs.sort((a, b) => (+b.c.amount || 0) - (+a.c.amount || 0)) : xs;
}
findings = () => {
  if (!liveFindings13) return ME?.authed ? empty("Не удалось загрузить реестр находок.") : superFindings();
  const xs = findingRows09();
  const clients = [...new Set(liveFindings13.items.map(client09).filter(Boolean))].sort();
  const filter = '<select id="findingClient09" aria-label="Клиент"><option value="">Все клиенты</option>'
    + clients.map(n => '<option' + (n === findingClient09 ? ' selected' : '') + '>' + esc(n) + '</option>').join('') + '</select>';
  return row10(filter + out("sort", sort10 ? "По порядку" : "По сумме", "filter") + sp
    + (ME?.can_approve ? ln("bulkAll", "Выбрать все") + primary("bulk", "Обработать · " + sel.size) : ""))
    + '<div class="block10">' + xs.map(({ c, x }) => {
      const state = c.group_status || c.label?.["состояние"];
      const id = 1000 + x;
      return '<div class="strip10" data-finding-row>' + (ME?.can_approve && c.group_status
        ? '<input type="checkbox" class="issue" aria-label="' + esc(String(c.check || "Находка")) + '" data-issue="' + id + '" ' + (sel.has(id) ? "checked" : "") + '>' : '<span aria-hidden="true"></span>')
        + b("find13:" + x, '<span class="col">' + esc(String(c.check || "Находка"))
          + " × " + defectCount09(c) + "<small>" + esc([client09(c), c.cls, c.agent_name, state].filter(Boolean).join(" · ")) + "</small></span>")
        + '<span class="currency">' + esc(c.amount_text || (c.amount != null ? money(+c.amount) : "—")) + '</span><small>'
        + esc(String(c.severity || "")) + '</small></div>';
    }).join("") + (xs.length ? "" : empty("Находок нет.")) + '</div>'
    + row10(out("edo", "Очередь первички") + ln("exportIssues", "Выгрузить CSV"));
};
document.addEventListener("click", e => {
  const row = e.target.closest("[data-finding-row]");
  if (row && !e.target.closest("button,input,a")) row.querySelector("button[data-a]")?.click();
});
document.addEventListener("change", e => {
  if (e.target.id !== "findingClient09") return;
  findingClient09 = e.target.value;
  sel.clear();
  render(view);
  id("findingClient09")?.focus({ preventScroll: true });
});
// Сервер шлёт документ находки ОБЪЕКТОМ {тип, Номер, Дата, Контрагент} (+ готовый doc_line);
// конкатенация объекта прямо в строку давала «Документ: [object Object]» (жалоба 15.12).
function docLine13(д) {
  if (д == null) return "";
  if (typeof д === "string") return д;
  const ч = [д["тип"] || "Документ", "№ " + (д["Номер"] || "—"), "от " + (д["Дата"] || "—")];
  return ч.join(" ") + (д["Контрагент"] ? " · " + String(д["Контрагент"]) : "");
}
function evidencePanel09(title, body, foot) {
  liveRoute13("find13");
  display8(title, body, foot);
  modal.classList.remove("rail111");
  modal.classList.add("sheet13");
  modal.setAttribute("aria-labelledby", "heading");
  modal.querySelector('[data-a="close"]').focus({ preventScroll: true });
}
function liveFindingCard13(x) {
  const c = liveFindings13?.items[x]; if (!c) return;
  const m = evidence09({ ...c, doc_line: c.doc_line || docLine13(c.doc) });
  const objects = [...m.objects.values()];
  const openObject = k => {
    const i = objects.findIndex(o => o.id === k);
    return i < 0 ? "" : ln("object09:" + i, esc(objects[i].title || "Реквизиты объекта"), "doc");
  };
  // Короткие «метка — значение» — строками основания, как basis111 инспектора (R01 брифа);
  // длинные пояснения — абзацем. На экране только заполненное: «Нет данных» остаётся в TXT-пакете,
  // а в карточке не занимает первый экран раньше эффекта и «Что проверить первым» (слово 18.12).
  const short = t => t.length <= 80 && !/\S{25,}/.test(t);
  const filled = r => r.text !== "Нет данных";
  const refs = r => r.refs.length ? row10(r.refs.map(openObject).join('')) : "";
  const line = r => (r.text ? (r.label && short(r.text)
    ? '<div class="row basisRow"><small>' + esc(r.label) + '</small>' + sp + '<span>' + esc(r.text) + '</span></div>'
    : help8(r.label ? r.label + ": " + r.text : r.text)) : "") + refs(r);
  const rows = rs => rs.filter(r => r.rows ? r.rows.some(filled) : filled(r))
    .map(r => r.rows ? '<article class="stack"><h3>' + esc(r.title) + '</h3>' + rows(r.rows) + '</article>' : line(r)).join('');
  const all = evidenceSections09(m);
  const take = title => (all.find(s => s.title === title) || {}).rows || [];
  const block = (title, body) => body ? box10(title, body) : "";
  // первый экран — как в мокапе F09: суть → отклонение → эффект → что проверить первым;
  // «Контекст» (id, прогон, организация) дублирует шапку, ссылки и тег — остаётся в TXT
  // строки обзора — живой платёжный ряд (payline, как rowsF13): название, пояснение, сумма справа
  const brief = v => v.length <= 24 && !/\S{17,}/.test(v);
  const payline = (name, extra, tone, value) => '<div class="payline"><div class="col"><b>' + esc(name) + '</b>'
    + (extra ? '<small class="' + tone + '">' + esc(extra) + '</small>' : '') + '</div>'
    + (value ? '<strong>' + esc(value) + '</strong>' : '') + '</div>';
  const расчёт = (take("Отклонение").find(r => r.label === "Расчёт") || {}).text;
  const numbers = m.numbers.map(n => {
    const v = n.value == null || n.value === "" ? "" : String(n.value);
    return brief(v) ? payline(n.label, n.source, "", v) : help8([n.label, [v, n.source].filter(Boolean).join(" · ")].filter(Boolean).join(": "));
  }).join("") + (расчёт && расчёт !== "Нет данных" ? help8("Расчёт: " + расчёт) : "");
  const [статус, тип, величина, основание] = ["Состояние", "Тип", "Величина", "Основание"]
    .map(l => take("Эффект").find(r => r.label === l) || { label: l, text: "", refs: [] });
  const эффект = !m.effect.type
    ? box10("Эффект", help8("Эффект не установлен. Для этой группы доступны сведения исходного прогона."))
    : box10("Эффект", '<div class="paytable">' + payline(тип.text, статус.text, m.effect.status === "Подтверждён" ? "ok" : "warn",
        brief(величина.text) && величина.text !== "Нет данных" ? величина.text : "") + '</div>'
      + (brief(величина.text) || величина.text === "Нет данных" ? "" : help8("Величина: " + величина.text))
      + (основание.text === "Нет данных" ? "" : help8("Основание: " + основание.text) + refs(основание)));
  const first = (take("Что проверить первым")[0] || {}).text;
  const sections = all.filter(s => !["Контекст", "Отклонение", "Эффект", "Что проверить первым"].includes(s.title))
    .map(({ title, rows: rs, key }) => {
      const shown = rs.filter(r => r.rows ? r.rows.some(filled) : filled(r));
      if (!shown.length) return "";
      const heading = key === "deviations" ? "Отклонения" : title;
      const lead = key === "sources" && m.scope ? help8("Объекты и период: " + m.scope) : "";
      if (!key || shown.length <= 2) return box10(heading, '<div class="stack">' + lead + rows(shown) + '</div>');
      const tail = "evidence09-" + key;
      return box10(heading, '<div class="stack">' + lead + rows(shown.slice(0, 2))
        + '<div id="' + tail + '" hidden><div class="stack">' + rows(shown.slice(2)) + '</div></div>'
        + row10('<button type="button" class="outline" aria-expanded="false" aria-controls="' + tail
          + '" data-evidence-more="' + (shown.length - 2) + '">Показать ещё · ' + (shown.length - 2) + '</button>')
        + '</div>', tag("Всего: " + shown.length));
    }).join('');
  const state = c.group_status || c.label?.["состояние"];
  const check = String(c.check || "Находка");
  const intro = '<div class="caseTop"><div><small>' + esc([client09(c), c["период"]].filter(Boolean).join(" · "))
    + '</small>' + (c.amount == null ? "" : '<h2>' + esc(m.deviation) + '</h2>') + '</div>' + sp + (state ? tag(state) : "") + '</div>'
    + (m.symptom && m.symptom !== check ? '<div class="desc13">' + esc(m.symptom) + '</div>' : '');
  // решение — основная кнопка листа (как в inspect13), скачивание пакета — второстепенной;
  // без права решать скачивание остаётся единственным действием карточки (§10 брифа: одна основная)
  const mark = (s, title) => out("markOne13:" + x + ":" + s, title);
  const decide = (s, title) => primary("markOne13:" + x + ":" + s, title, "check");
  const defer = out("defer09:" + x, "Отложить", "clock");
  const download = out("export09", "Скачать пакет доказательств", "download");
  let main = primary("export09", "Скачать пакет доказательств", "download"), side = "";
  if (ME?.can_approve && c.group_status) {
    if (!state || state === "найдено") { main = decide("подтверждено", "Признать группу"); side = mark("отклонено", "Отклонить") + defer; }
    else if (state === "подтверждено") { main = decide("исправлено", "Сообщить об исправлении"); side = out("verify09:" + x, "Проверить повторно") + defer; }
    else if (state === "исправлено") { main = primary("verify09:" + x, "Проверить повторно", "check"); side = mark("подтверждено", "Открыть повторно"); }
    else if (state === "отложено") main = mark("подтверждено", "Вернуть в работу");
    else if (state === "отклонено") main = mark("подтверждено", "Открыть повторно");
    side = download + side;
  }
  const origin = origin12 || document.activeElement;
  // обзор «Отклонение | Эффект» — в две колонки, как в мокапе F09; на узком листе колонка одна
  const обзор = numbers ? '<div class="cols13">' + block("Отклонение", numbers) + эффект + '</div>' : эффект;
  evidencePanel09(check, intro + обзор
    + block("Что проверить первым", first && first !== "Нет данных" ? note(first) : "") + sections
    + row10((c.run_id ? out("findingRun09:" + c.run_id, "Исходный прогон") : "")
      + (c.registry_id ? ln("findingHistory09:" + x, "История решений", "clock") : "") + ln("norms", "Нормативная база")),
    main + side);
  const sheet = modal.firstElementChild;
  sheet.querySelectorAll('[data-evidence-more]').forEach(button => button.addEventListener("click", () => {
    const tail = id(button.getAttribute("aria-controls"));
    const expanded = tail.hidden;
    tail.hidden = !expanded;
    button.setAttribute("aria-expanded", String(expanded));
    button.textContent = expanded ? "Свернуть список" : "Показать ещё · " + button.dataset.evidenceMore;
  }));
  sheet.querySelector('[data-a="export09"]').addEventListener("click", () => {
    try {
      const name = String(c.id || "finding").replace(/[^a-zA-Z0-9_-]/g, "_");
      id("err8").textContent = "";
      download10("ABOP-" + name + "-evidence.txt", evidenceText09(m));
    } catch { warn("Не удалось сформировать пакет. Попробуйте скачать ещё раз."); }
  });
  sheet.querySelectorAll('[data-a^="object09:"]').forEach(button => button.addEventListener("click", e => {
    e.stopPropagation();
    const o = objects[+button.dataset.a.split(":")[1]];
    const url = safeSource09(o.url);
    evidencePanel09(o.title || "Объект 1С", help8([o.meta, o.date, o.details].filter(Boolean).join("\n") || "Дополнительных реквизитов нет.")
      + (url ? '<a class="sys13" target="_blank" rel="noopener noreferrer" href="' + esc(url) + '">Открыть в 1С</a>'
        : help8("Прямая ссылка на объект 1С недоступна.")), out("pop111", "Вернуться в карточку"));
  }));
  modal.addEventListener("close", () => {
    if (!modal.open && origin?.isConnected) origin.focus({ preventScroll: true });
  }, { once: true });
}

// Решение по одной находке: та же серверная ручка /findings/mark, что и пакетная, — одна
// карточка, одно состояние. Бросает Error словами сервера (дата для «отложено», уровень, «нет в реестре»).
async function liveDecideOne13(x, состояние, почему = "", до = "") {
  const c = liveFindings13?.items[x];
  if (!c?.registry_id) throw new Error("запись не найдена в реестре");
  const р = await api("/api/modules/findings/mark", { method: "POST",
    body: JSON.stringify({ ids: [c.registry_id], состояние, почему, до }) }).catch((e) => e);
  if (р instanceof Error || !р?.решено?.includes(c.registry_id)) {
    throw new Error(р?.message || р?.error || "запись не найдена в реестре");
  }
  c.group_status = состояние;
  if (issues[x]?.live === x) Object.assign(issues[x], liveIssue13(c, x));
  return р;
}
// после решения: лист закрывается, список перерисовывается, фокус и скролл — строке находки
function liveDecided13(text) {
  if (modal.open) modal.close();
  notify12(text);
  const active = document.activeElement?.dataset.a;
  const page = id("page"), scroll = page.scrollTop;
  render(view);
  page.scrollTop = scroll;
  if (active && !modal.open) [...page.querySelectorAll("button[data-a]")].find(el => el.dataset.a === active)?.focus({ preventScroll: true });
}
// одиночная разметка находки из карточки — без «почему» (его заполнит «Отложить» или веб)
async function liveMarkOne13(x, состояние) {
  const c = liveFindings13?.items[x]; if (!c) return;
  const panel = modal.firstElementChild;
  const р = await liveDecideOne13(x, состояние).catch((e) => e);
  if (р instanceof Error) {
    const message = "Не разметилось: " + р.message;
    if (modal.open && modal.firstElementChild === panel) warn(message); else notify12(message);
    return;
  }
  liveDecided13("Находка размечена: " + состояние);
}
// «Отложить» (R03 брифа и inspect13): реестр требует дату возврата — срок спрашиваем здесь,
// слой поверх карточки, «Назад» возвращает к ней со скроллом.
function liveDefer13(x) {
  const c = liveFindings13?.items[x]; if (!c) return;
  evidencePanel09("Отложить находку", help8(String(c.check || "находка"))
    + '<label>До какой даты ждать<input id="deferUntil09" type="date"></label>'
    + '<label>Почему<textarea id="deferWhy09" rows="3" placeholder="Например: дождёмся закрывающих документов от контрагента"></textarea></label>'
    + help8("Отложенная находка вернётся в реестр к этой дате. Запись уйдёт в журнал: кто, когда и почему."),
    primary("deferGo09:" + x, "Отложить") + out("pop111", "Отмена"));
}
async function liveDeferGo13(x) {
  const до = String(id("deferUntil09")?.value || "").trim();
  const почему = String(id("deferWhy09")?.value || "").trim();
  if (!до) return warn("Укажите дату — до какого числа находка может ждать");
  const р = await liveDecideOne13(x, "отложено", почему, до).catch((e) => e);
  if (р instanceof Error) return warn("Не отложилось: " + р.message);
  liveDecided13("Находка отложена до " + до.split("-").reverse().join("."));
}
// «Проверить повторно» (петля доведения): сервер перечитывает данные клиента и сверяет
// детерминированно — не воспроизводится → находка «исправлено», воспроизводится → остаётся
// подтверждённой с записью в журнале. Проверяется только подтверждённая находка: закрытую
// перед проверкой возвращаем в работу тем же решением реестра, прежний факт уходит в историю.
async function liveVerify13(x, button) {
  const c = liveFindings13?.items[x]; if (!c?.registry_id) return;
  const was = c.group_status, text = button?.textContent;
  if (button) { button.disabled = true; button.textContent = "Проверяю…"; }
  notify12("Проверяю повторно — вычитка клиента и сверка, до трёх минут");
  const р = await (async () => {
    if (was === "исправлено") await liveDecideOne13(x, "подтверждено", "возвращена в работу для повторной проверки");
    return api("/api/modules/findings/verify/" + encodeURIComponent(c.registry_id), { method: "POST" });
  })().catch((e) => e);
  if (р instanceof Error) {
    const stale = /^not found$/i.test(р.message) ? "нужна новая версия приложения — ручка приедет с обновлением" : р.message;
    if (button?.isConnected) { button.disabled = false; button.textContent = text; }
    if (c.group_status !== was) render(view);
    return warn("Не удалось проверить повторно: " + stale);
  }
  await loadFindings13();              // состояние решил сервер — перечитываем список
  liveDecided13(р.вердикт === "исправлено" ? "Проверено повторно: не воспроизводится — находка исправлена"
    : "Проверено повторно: ещё воспроизводится — проверьте документ в 1С");
}
// «История решений» (R02 брифа): запись реестра по находке — кто, когда и почему решал, факт
// исправления и прежние исправления. Снимка карточки на момент решения реестр не хранит.
async function liveFindingHistory13(x) {
  const c = liveFindings13?.items[x]; if (!c?.registry_id) return;
  const р = await api("/api/modules/findings/history/" + encodeURIComponent(c.registry_id)).catch((e) => e);
  // 404 «Not Found» — сайдкар этой версии ручку не знает (не путать с «нет в реестре»)
  if (р instanceof Error) return notify12("История решений недоступна: "
    + (/^not found$/i.test(р.message) ? "нужна новая версия приложения — ручка приедет с обновлением" : р.message));
  const r = р.finding || {};
  const day = t => String(t || "").replace(/^(\d{4})-(\d\d)-(\d\d)$/, "$3.$2.$1");
  const stamp = t => String(t || "").replace(/^(\d{4})-(\d\d)-(\d\d)T(\d\d:\d\d).*$/, "$3.$2.$1 $4");
  const kv = (l, t) => t ? '<div class="row basisRow"><small>' + l + '</small>' + sp + '<span>' + esc(t) + '</span></div>' : "";
  const fix = f => [f["кем"], stamp(f["когда"]), f["основание"], f["прогон"] ? "прогон " + f["прогон"] : ""].filter(Boolean).join(" · ");
  const fixes = [...(r["прошлые_исправления"] || [])];
  evidencePanel09("История решений",
    r["когда_решение"] || r["исправление"]?.["когда"]
      ? help8("Запись реестра находок: последнее решение и факты исправления.")
        + kv("Состояние", [r["состояние"], r["отложено_до"] ? "до " + day(r["отложено_до"]) : ""].filter(Boolean).join(" "))
        + kv("Кем", [r["кем"], stamp(r["когда_решение"])].filter(Boolean).join(" · "))
        + kv("Почему", r["решение"]) + kv("Исправление", r["исправление"]?.["когда"] ? fix(r["исправление"]) : "")
        + fixes.map(f => kv("Прежнее исправление", fix(f) + (f["вернулась"] ? " · вернулась " + stamp(f["вернулась"]) : ""))).join("")
      : empty("Решений по этой находке в реестре пока нет."),
    out("pop111", "Вернуться в карточку"));
}
// разметка находок пакетом (слово владельца 14.12 «делай что осталось»): состояние, причина и
// срок уходят в реестр через decide-batch — в журнале окажется КАЖДАЯ находка, а не клик
function liveBulkSelect13() {
  if (!liveFindings13) return [];
  return findingRows09().filter(({ c, x }) => c.group_status && sel.has(1000 + x)).map(({ c }) => c);
}
function liveBulk13() {
  const выбр = liveBulkSelect13();
  if (!выбр.length) { notify12("Сначала отметьте находки в списке"); return; }
  liveRoute13("bulk");
  display8("Разметить находки · " + выбр.length,
    выбр.slice(0, 12).map((c) => help8(String(c["check"] || "находка") + " · "
      + (((c["label"] || {})["состояние"]) || "без состояния") + (c["amount_text"] ? " · " + c["amount_text"] : ""))).join("")
    + (выбр.length > 12 ? help8("…и ещё " + (выбр.length - 12)) : "")
    + "<label>Состояние" + select("mark13", ["подтверждено", "отклонено", "исправлено", "отложено"], 0) + "</label>"
    + '<label id="markUntilRow13" hidden>До какой даты ждать<input id="markUntil13" type="date"></label>'
    + '<label>Почему<textarea id="markWhy13" rows="3" placeholder="Например: подтверждено сверкой с оригиналом в 1С"></textarea></label>'
    + help8("Разметка пишется в реестр находок ABOP: каждая находка получает запись в журнал — кто, когда и почему. Состояния «отложено» сервер принимает только со сроком."),
    primary("markGo13", "Разметить · " + выбр.length) + out("close", "Отмена"));
  const selEl = id("mark13");
  if (selEl) selEl.addEventListener("change", () => { id("markUntilRow13").hidden = selEl.value !== "3"; });
}
async function liveMarkGo13() {
  const выбр = liveBulkSelect13();
  const selEl = id("mark13");
  if (!выбр.length || !selEl) { document.querySelector("#dlg")?.close(); return; }
  const состояние = ["подтверждено", "отклонено", "исправлено", "отложено"][+selEl.value] || "";
  const почему = String(id("markWhy13") && id("markWhy13").value || "").trim();
  const до = String(id("markUntil13") && id("markUntil13").value || "").trim();
  if (состояние === "отложено" && !до) { warn("Для «отложено» укажите дату — до какого числа находка может ждать"); return; }
  notify12("Размечаю " + выбр.length + " находок в реестре…");
  const р = await api("/api/modules/findings/mark", { method: "POST",
    body: JSON.stringify({ ids: выбр.map((c) => c.registry_id), состояние, почему, до }) }).catch((e) => e);
  if (р instanceof Error || !р || р["ok"] === false) {
    return warn("Не разметилось: " + (р && р.status === 404
      ? "нужна новая версия приложения — ручка приедет с обновлением" : (р.message || (р && р["error"]) || "сеть")));
  }
  // Сервер отвечает списком решённых: пакет из «не найденных в реестре» не выглядит успехом.
  const сделано = Array.isArray(р["решено"]) ? р["решено"].length
    : (р["обновлено"] != null ? р["обновлено"] : выбр.length);
  if (!сделано) return warn("Не разметилось: записи не найдены в реестре");
  document.querySelector("#dlg")?.close();
  notify12("Размечено: " + сделано + " · реестр обновлён"
    + (сделано < выбр.length ? " · не найдено в реестре: " + (выбр.length - сделано) : ""));
  sel.clear();
  await loadFindings13();              // перечитаем список — состояния уехали на сервер
  render(view);
}
function liveExportIssues13() {
  if (!liveFindings13) return;
  const строки = [["id", "класс", "серьёзность", "проверка", "сумма", "статус", "прогон", "агент"]]
    .concat(liveFindings13.items.map((c) => [c["id"], c["cls"], c["severity"], c["check"], c["amount_text"] || c["amount"] || "", ((c["label"] || {})["состояние"]) || "", c["run_id"], c["agent_name"]]));
  const body = "﻿" + строки.map((r) => r.map((v) => '"' + String(v).replaceAll('"', '""') + '"').join(";")).join("\n");
  download10("abop-находки.csv", body);
}
// ── нормы CANON (§5.14, через сайдкар findings/canon): витрина вместо демо-коллекции ───────────
// Нормы собирает синк БЗ: заголовок документа с ключом НСИ становится нормой. Правило ссылается
// на норму ключом — здесь видно, не писано ли оно под старую редакцию. Витрина manager+.
let liveNorms13 = null, liveNormsErr13 = "";
async function loadNorms13() {
  const р = await api("/api/modules/findings/canon").catch((e) => e);
  if (р instanceof Error) {
    // 404 = сайдкар этой версии ручки не знает: до обновления десктопа честно говорим об этом,
    // а не «норм недоступны» без причины
    liveNormsErr13 = р.status === 404 ? "нормы приедут с обновлением приложения — сайдкар этой версии ручки не знает" : р.message;
    liveNorms13 = []; return;
  }
  if (!р || р["ok"] === false) { liveNormsErr13 = (р && р["error"]) || "пустой ответ"; liveNorms13 = []; return; }
  liveNorms13 = р["нормы"] || []; liveNormsErr13 = "";
}
async function liveNormsModal13() {
  liveRoute13("norms");
  if (!liveNorms13) await loadNorms13();
  display8("Нормы · CANON",
    liveNormsErr13
      ? help8("Нормы недоступны: " + liveNormsErr13 + " — витрина требует уровня менеджера.") + empty("Показать нечего.")
      : (liveNorms13 || []).length
        ? liveNorms13.map((н, i) => entry("norm13:" + i, String(н["title"] || н["ключ"] || "норма"),
          [н["version"] ? "ред. " + н["version"] : "", н["ревизий"] != null ? "ревизий: " + н["ревизий"] : ""]
            .filter(Boolean).join(" · "), "doc")).join("")
        : empty("В каноне норм нет — синк БЗ ещё не видел документов с ключом НСИ в заголовке."),
    out("close", "Закрыть"));
}
async function liveNorm13(i) {
  const н = liveNorms13 && liveNorms13[i]; if (!н) return;
  notify12("Открываю норму — тяну текст и ревизии");
  const р = await api("/api/modules/findings/canon/" + encodeURIComponent(String(н["ключ"]))).catch((e) => e);
  liveRoute13("norm13");
  if (р instanceof Error || !р || р["ok"] === false) {
    return display8("Норма", help8("Не открылась: " + (р.message || (р && р["error"]) || "сеть")), out("close", "Закрыть"));
  }
  const текст = String(р["текст"] || "");
  const рев = р["ревизии"] || [];
  display8("Норма · " + (р["title"] || н["ключ"]),
    row10(tag(р["version"] ? "ред. " + р["version"] : "без версии") + sp + tag("ревизий: " + рев.length))
    + (р["fetched_at"] ? help8("Свежесть: сверено с источником " + String(р["fetched_at"]).slice(0, 16)) : "")
    + (текст ? "<pre class='v8box'>" + esc(текст.slice(0, 2000)) + "</pre>"
      + (текст.length > 2000 ? help8("…срез 2000 знаков. Оригинал — в Outline по ключу " + р["ключ"]) : "")
      : help8("Текста нет — синк сохранил только заголовок."))
    + (р["дифф"] ? "<b>Изменения против прошлой редакции</b><pre class='v8box'>" + esc(String(р["дифф"]).slice(0, 1500)) + "</pre>" : "")
    + (рев.length > 1 ? help8("Ревизии: " + рев.map((r) => (r["version"] || "?") + " · " + String(r["fetched_at"] || "").slice(0, 10)).join(" / ")) : ""),
    out("normDraft13:" + i, "В черновик чата", "", "outline") + out("close", "Закрыть"));
}
function liveNormDraft13(i) {
  const н = liveNorms13 && liveNorms13[i]; if (!н) return;
  document.querySelector("#dlg")?.close();
  draft8("Перепроверь находки по норме «" + (н["title"] || н["ключ"]) + "» (ключ " + н["ключ"] + ")"
    + (н["version"] ? " — редакция " + н["version"] : "") + ": сверь текущие данные с текстом нормы.");
}

// ── патруль методолога (заявки по всей установке, manager+): сверка/способы/NCR/назначение ──────
let liveMeth13 = null;                 // {дата, заявки, счёт, всего} — кэш между открытиями
async function liveMethodology13(пересчитать) {
  if (!liveMeth13) notify12("Собираю заявки — патруль по всей установке, это до минуты");
  const р = liveMeth13 && !пересчитать ? liveMeth13
    : await api("/api/modules/agents/methodology/patrol").catch((e) => e);
  liveRoute13("meth13");
  if (р instanceof Error || !р || р["ok"] === false) {
    return display8("Патруль методолога",
      help8("Патруль не собрался: " + (р.message || (р && р["error"]) || "сеть") + ". Заявки адресованы тому, кто правит конфигурацию — нужен уровень менеджера."),
      out("close", "Закрыть"));
  }
  liveMeth13 = р;
  const заявки = р["заявки"] || [];
  const счёт = Object.entries(р["счёт"] || {}).map(([к, з]) => tag(к + " · " + з)).join("");
  display8("Патруль методолога · " + (р["всего"] || заявки.length),
    help8("Расчёт от " + (р["дата"] || "—") + ". Источники: сверка регламента с матрицей, находки без способа, открытые NCR, аудит назначения агентов.")
    + (счёт ? row10(счёт) : "")
    + (заявки.map((з, i) => help8("[" + (з["тип"] || "?") + "] " + (з["причина"] || "—")
      + (з["отдел"] ? " · отдел: " + з["отдел"] : "") + (з["пункт"] ? " · пункт: " + з["пункт"] : "")
      + (з["агент"] ? " · агент: " + з["агент"] : ""))
      + (з["применимое"] ? primary("methApply13:" + i, "Применить", "check") : "")).join("")
      || empty("Заявок нет — установка в порядке.")),
    out("methRefresh13", "Пересобрать", "refresh") + out("close", "Закрыть"));
}
async function liveMethApply13(i) {
  const з = liveMeth13 && (liveMeth13["заявки"] || [])[i]; if (!з) return;
  const fid = String(з["отдел"] || "");
  if (!fid) { warn("В заявке нет отдела — применять некуда"); return; }
  notify12("Применяю — роль из ростера кода");
  const р = await api("/api/modules/agents/methodology/" + encodeURIComponent(fid) + "/apply", {
    method: "POST", body: JSON.stringify({ расхождение: з }),
  }).catch((e) => e);
  if (р instanceof Error || !р || р["ok"] === false) {
    return warn("Не применилось: " + (р.message || (р && р["error"]) || "сеть"));
  }
  notify12(р["применено"] ? "Применено: " + [р["роль"], р["значение"]].filter(Boolean).join(" ")
    : "Не применилось: " + (р["почему"] || "сервер отказал — причина в журнале"));
  void liveMethodology13(true);        // заявки пересобрать: применённая должна уйти из списка
}

// панель «Сейчас»: живые записи вместо демо-событий. Категории мокапа (kinds13):
// 1 прогоны, 2 находки, 3 ЭДО, 4 отчёты, 5 решения — очередь ждёт человека в «Решениях».
// ФОРМАТ — массив строк: sync13 мокапа делает rows.slice(...).join(''); прежняя версия
// возвращала уже склеенную строку, .join падал TypeError ПРИСЕРЕДИНЕ рендера — панель
// получала класс shown14 (выкатилась), но innerHTML оставался пустым, reset13() не вызывался,
// и шторка висела: без содержимого, без кнопки «Закрыть» и без автоскладывания.
const superGroup13 = group13;
group13 = (i) => {
  if (i === 1 && liveRuns) return liveRuns.slice(0, 8).map((m) => log13("detail:" + m.id, m.title, "№" + String(m.id).split("-").at(-1) + " · " + m.aid, m.runState === "clean" ? "green13" : "gold13"));
  if (i === 2 && liveFindings13) return liveFindings13.items.slice(0, 8).map((c, x) => log13("find13:" + x, String(c["check"] || "находка"), [c["cls"], c["severity"]].filter(Boolean).join(" · "), c["severity"] === "высокая" ? "gold13" : "green13"));
  if (i === 5 && liveQueue) return liveQueue.slice(0, 8).map((з) => gateCard(з));
  if (i === 4 && liveRuns) return liveRuns.filter((m) => m.runState === "clean").slice(0, 8).map((m) => log13("result:" + m.id, m.title, m.aid + " · №" + String(m.id).split("-").at(-1), "green13"));
  return superGroup13(i);
};
// Страховка складывания: даже если будущая правка снова уронит рендер панели, show13 не
// должен умирать до reset13() — иначе автоскладывание (10 с) не взведётся и шторка
// останется висеть единственной непустой коробкой на экране.
const superShow13 = show13;
show13 = (on) => {
  try { superShow13(on); }
  catch (e) {
    console.warn("Сейчас: рендер упал, панель сложится таймером", e);
    try { reset13(); } catch (е) { /* уже ничего — панель закроет клик по «Сейчас» */ }
  }
};

// ── навыки чата: живой каталог + личный состав нити (PATCH /threads/{id} {skills}) ──────────────
let liveSkills13 = null;              // [{id,title,hint}] — каталог ABOP
const liveThrSkills13 = new Map();    // thread_id → [skill_id] (выбор до сохранения)
async function loadSkills13() {
  const р = await api(M + "/skills").catch(() => null);
  if (Array.isArray(р) && р.length) liveSkills13 = р.map((с) => ({ id: String(с.id), title: String(с.title || с.id), hint: String(с.hint || ""),
    triggers: Array.isArray(с.triggers) ? с.triggers.map(String) : [] }));   // слова вызова (frontmatter chat_triggers)
}
// Навык по слову вызова («прожарь меня», «grill me»): вопрос идёт модели с методикой нити, а не в
// подбор агента — «Автовыбор» уводил «оценку идеи» в прогон, и допрос викториной не приходил никогда.
function liveSkillByWord13(q) {
  const низ = String(q || "").toLowerCase();
  return (liveSkills13 || []).find((с) => (с.triggers || []).some((t) => t && низ.includes(String(t).toLowerCase()))) || null;
}
// Допрос идёт: последний ответ нити — вопрос викториной, клик по кнопке («А) …») — ответ на него
async function liveSkillAttach13(с) {
  const idN = liveIds.get(c);
  if (!idN) return;
  const выбор = liveThrSkills13.get(idN) || [];
  if (выбор.includes(с.id)) return;
  liveThrSkills13.set(idN, [с.id, ...выбор]);      // слово вызова — первым: это намерение данного вопроса
  patchSkillsChips13();
  await api(M + "/threads/" + encodeURIComponent(idN), { method: "PATCH", body: JSON.stringify({ skills: [с.id, ...выбор] }) }).catch(() => null);
  notify12("Навык «" + с.title + "» подключён по слову — чат отвечает по его методике");
}
function liveSkillsModal13() {
  if (!liveSkills13) return;
  liveRoute13("skills");
  const idN = liveIds.has(c) ? liveIds.get(c) : null;
  const выбор = idN ? (liveThrSkills13.get(idN) || []) : [];
  const включено = (сид) => выбор.includes(сид);
  const счёт = включено ? " · у чата: " + выбор.length : "";
  display8("Навыки чата" + счёт,
    help8(idN ? "Отмеченные навыки уходят в состав этой нити — агент в чате пользуется ими при ответе. Список — живой каталог ABOP." : "Нить появится с первым поручением — навыки уйдут в её состав.")
    + liveSkills13.map((с, x) => entry("skill13:" + x, с.title, с.hint || с.id, "play", "", включено(с.id) ? "on" : "")).join(""),
    out("close", "Готово"));
}
async function liveSkillToggle13(x, тихо = false) {
  const с = liveSkills13[x]; if (!с) return;
  const idN = liveIds.has(c) ? liveIds.get(c) : null;
  if (idN) {
    const выбор = liveThrSkills13.get(idN) || (liveThrSkills13.set(idN, []) && liveThrSkills13.get(idN));
    const k = выбор.indexOf(с.id);
    if (k >= 0) выбор.splice(k, 1); else выбор.push(с.id);
    const р = await api(M + "/threads/" + encodeURIComponent(idN), { method: "PATCH", body: JSON.stringify({ skills: выбор }) }).catch((e) => e);
    if (р && р.ok === false) { notify12("Состав навыков не сохранился: " + (р.message || "сеть")); return; }
    notify12(k >= 0 ? "Навык убран из чата" : "Навык в составе чата — агент пользуется им при ответе");
  } else {
    const выбор = liveThrSkills13.get(c) || (liveThrSkills13.set(c, []) && liveThrSkills13.get(c));
    const k = выбор.indexOf(с.id);
    if (k >= 0) выбор.splice(k, 1); else выбор.push(с.id);
    notify12(k >= 0 ? "Навык убран — чат ещё не создан" : "Навык прицепится к новому чату с первым поручением");
  }
  if (!тихо) liveSkillsModal13();
  patchSkillsChips13();
}
// Чипы выбранных навыков над рамкой ввода (жалоба 15.12: «не видно выбранный скилл»).
// Клик по чипу снимает навык; пусто — чипов нет.
function patchSkillsChips13() {
  patchToolChips13();                // чипы инструментов — та же зона над рамкой ввода
  document.querySelectorAll(".skillChips13:not(.toolChips13)").forEach((el) => el.remove());
  if (view !== "chat" || !liveSkills13) return;
  const ключ = liveIds.has(c) ? liveIds.get(c) : c;
  const выбор = liveThrSkills13.get(ключ) || [];
  const zone = document.querySelector(".compose");
  if (!zone) return;
  const чипы = выбор
    .map((сид) => liveSkills13.find((с) => с.id === сид))
    .filter(Boolean)
    .map((с) => b("chipSkill13:" + liveSkills13.indexOf(с),
      '<span class="row">' + ic("play") + "<b>" + esc(с.title) + "</b>" + ic("close") + "</span>", "", "chip13"));
  if (!чипы.length) return;
  const div = document.createElement("div");
  div.className = "skillChips13";
  div.innerHTML = "<small>Навыки чата — агент пользуется ими при ответе</small>" + чипы.join("");
  zone.prepend(div);
}

// ── инструменты разговора (слово владельца 20.12: кнопку «+инструмент» убрать — дубль «Инструментов») ──
// Выбор живёт весь разговор, как навыки чата: подключается в «Инструментах» (рейл лендинга) или
// кнопкой у выбора исполнителя в открытом разговоре, а чипы у поля ввода показывают выбранное.
// Показывает их только релей, который умеет передать выбор платформе (GET /capabilities); старый
// сайдкар ручки не знает — чипов нет, и человек не ждёт чуда.
let liveCaps13 = { tools: false };      // что умеет релей чата (сайдкар или веб-релей)
let liveThrTools13 = ls13("abop113.chattools", {}) || {};   // разговор → [id тулов]: на весь разговор
let liveChatTools13 = null, chatToolsKey13 = "";   // каталог чат-тулов (быстрый список и чипы)
function thrToolsKey13() { return liveIds.has(c) ? String(liveIds.get(c)) : "draft"; }
function thrTools13(t = c) { return liveIds.has(t) ? liveThrTools13[String(liveIds.get(t))] || [] : t.draftTools13 || []; }
function thrToolCard13(ид) {
  return (liveTools13 || []).find((x) => x.id === ид) || (liveChatTools13 || []).find((x) => x.id === ид) || null;
}
function thrToolToggle13(ид) {
  const ключ = thrToolsKey13();
  const выбор = liveIds.has(c) ? (liveThrTools13[ключ] ||= []) : (c.draftTools13 ||= []);
  const k = выбор.indexOf(ид);
  if (k >= 0) выбор.splice(k, 1); else выбор.push(ид);
  prefSave13("abop113.chattools", liveThrTools13);
  patchToolChips13();
  patchToolButton13();
  return k < 0;
}
async function loadCaps13() {
  const р = await api(M + "/capabilities").catch(() => null);
  liveCaps13.tools = !!(р && р.tools);
}
async function loadChatTools13() {
  const ключ = (liveThrSkills13.get(liveIds.has(c) ? liveIds.get(c) : c) || []).join(",");
  if (liveChatTools13 && chatToolsKey13 === ключ) return liveChatTools13;
  const р = await api(M + "/abop-tools?чат=1" + (ключ ? "&навыки=" + encodeURIComponent(ключ) : "")).catch(() => null);
  // сайдкар отдаёт массив, веб-релей — {tools}; старый сайдкар параметр теряет — фильтр по «чат» держит подмножество
  const список = Array.isArray(р) ? р : (р && Array.isArray(р.tools) ? р.tools : []);
  // тир 2: карточка несёт external (внешний API) и example — чипам нужен только внешний, пример живёт в шторке
  liveChatTools13 = список.filter((т) => т && т.id && т.чат).map((т) => ({ id: String(т.id), title: String(т.название || т.id),
    desc: String(т.описание || ""), иконка: String(т.иконка || ""), внешний: т.external === true }));
  chatToolsKey13 = ключ;
  return liveChatTools13;
}
function patchToolChips13() {
  document.querySelectorAll(".toolChips13").forEach((el) => el.remove());
  if (view !== "chat" || !liveCaps13.tools) return;
  const zone = document.querySelector(".compose");
  if (!zone) return;
  const выбрано = thrTools13();
  if (!выбрано.length) return;
  const чипы = выбрано.map((ид, i) => {
    const т = thrToolCard13(ид);
    return b("chipTool13:" + i, '<span class="row">' + ic((т && т.иконка) || "gear") + "<b>" + esc((т && т.title) || ид) + "</b>" + ic("close"),
      "", "chip13", "Отключить от разговора");
  });
  // чипы — под полем ввода; самой кнопки «+инструмент» нет — её роль играют «Инструменты» и кнопка у исполнителя
  const div = document.createElement("div");
  div.className = "skillChips13 toolChips13";
  div.innerHTML = "<small>Инструменты чата — модель вызывает их сама, когда нужно</small>" + чипы.join("");
  const поле = zone.querySelector("textarea");
  if (поле) поле.insertAdjacentElement("afterend", div); else zone.append(div);
}
// кнопка у выбора исполнителя (открытый разговор): рейла «Навыки/Инструменты/…» там нет, а
// инструмент нужен под рукой — быстрый список чат-тулов с включением/выключением на ходу
function patchToolButton13() {
  if (view !== "chat") return;
  const pick = document.querySelector('.compose [data-a="pick"]');
  if (!pick) return;
  if (!c.messages.length || !liveCaps13.tools) {
    document.querySelectorAll('.compose [data-a="toolsChat13"]').forEach((el) => el.remove());
    return;
  }
  if (pick.parentElement && pick.parentElement.querySelector('[data-a="toolsChat13"]')) return;
  const n = thrTools13().length;
  pick.insertAdjacentHTML("afterend", b("toolsChat13", "", "control", n ? "on" : "outline",
    "Инструменты разговора" + (n ? " · подключено: " + n : "")));
}
async function liveToolPick13() {
  liveRoute13("toolPick13");
  const список = (await loadChatTools13()) || [];
  const выбрано = thrTools13();
  const on = (idT) => выбрано.includes(idT);
  display8("Инструменты разговора" + (выбрано.length ? " · подключено: " + выбрано.length : ""),
    help8("Подключённый инструмент модель вызывает сама, когда он нужен для ответа: посчитает, прочитает источник, сверит с данными. Выбор действует на весь разговор — снимите отметку, чтобы отключить. Инструмент с меткой «внешний API» передаёт параметры вопроса интернет-сервису: подключая его, вы согласны на эту передачу.")
    + (список.some(x => x.id === "таблицы-сводка")
      ? entry("summary13", "Сделать сводку", "Выбрать одну таблицу и получить CSV", "board") : "")
    + (список.length
      ? список.map((т, i) => entry("toolOn13:" + i, т.title, ((т.desc || "").slice(0, 130) || "инструмент") + (т.внешний ? " · внешний API" : ""), т.иконка || "gear", "", on(т.id) ? "on" : "")).join("")
      : empty("Подключать нечего: у вашего отдела и навыков чата нет инструментов чтения и расчёта.")),
    out("close", "Готово"));
}
function liveToolToggle13(i) {
  const т = liveChatTools13 && liveChatTools13[i]; if (!т) return;
  const вкл = thrToolToggle13(т.id);
  notify12(вкл ? "Инструмент подключён к разговору — модель вызовет его сама" : "Инструмент отключён от разговора");
  void liveToolPick13();
}

// ── сборка агента: живой POST /agents/author — агент появится в каталоге ────────────────────────
// Решение владельца 14.12: «живой author — настоящий агент в каталоге».
function liveBuild13() {
  if (!liveSkills13) return;
  liveRoute13("build");
  const fam = семьяМеста13() || "management";
  // отделы для сборки — места человека с сервера; без них — демо-три мокапа
  const варианты = места13().map((м) => [м.id, м.title || м.id]);
  if (!варианты.length) deptNames.forEach((имя, j) => варианты.push([ДЕПТ_СЕМЬЯ[j], имя]));
  display8("Собрать агента",
    "<label>Имя<input id='an13' maxlength='60' placeholder='Например: Проверяющий НДС'></label>"
    + "<label>Отдел<select id='af13'>" + варианты.map(([fid, имя]) => "<option value='" + esc(fid) + "' " + (fid === fam ? "selected" : "") + ">" + esc(имя) + "</option>").join("") + "</select></label>"
    + "<b>Навыки</b>"
    + liveSkills13.slice(0, 30).map((с, x) => '<label class="row"><input type="checkbox" class="ask13" value="' + esc(с.id) + '">' + esc(с.title) + "</label>").join("")
    + help8("Агент собирается на сервере из выбранных навыков и появляется в каталоге — «Мои агенты». Это цепочка навыков, не одноразовый помощник."),
    primary("auth13", "Собрать агента", "plus"));
}
async function liveAuthor13() {
  const имя = String(id("an13") && id("an13").value || "").trim();
  const семья = String(id("af13") && id("af13").value || семьяМеста13() || "management");
  const навыки = [...document.querySelectorAll(".ask13:checked")].map((el) => el.value);
  if (!имя || !навыки.length) { warn("Нужны имя и хотя бы один навык"); return; }
  notify12("Собираю агента «" + имя + "» на сервере");
  const р = await api("/api/modules/agents/author", { method: "POST", body: JSON.stringify({ family: семья, skills: навыки, name: имя }) }).catch((e) => e);
  if (р && р.ok) {
    document.querySelector("#dlg")?.close();
    await loadAgents();
    const агент = р["agent"] || р;
    const j = liveAIds13.indexOf(агент["id"]);
    if (j > 0) { choose(j); notify12("Агент «" + имя + "» собран и выбран исполнителем — он в каталоге"); }
    else { notify12("Агент «" + имя + "» собран — появится в каталоге после обновления"); if (view === "agents") render("agents"); }
  } else warn("Не собрался: " + (р && р.message || "сеть"));
}

// ── личная база знаний: /api/me/kb — заметки и файлы, доступные только владельцу ────────────────
// Решение владельца 14.12: «да, живая» + вложения чата → «сохранить в личное».
let liveKb13 = null;                  // {документы, коллекция, правило}
let liveKbDocs13 = [];
async function loadKb13() {
  const р = await api("/api/modules/kb/list").catch(() => null);
  if (!р || р.ok === false) return;
  liveKb13 = р; liveKbDocs13 = р["документы"] || р.documents || [];
}
function liveKbModal13() {
  liveRoute13("knowledge111");
  const docs = liveKbDocs13;
  display8("Личная база",
    help8("Заметки и файлы, доступные только вам. Годится, чтобы сформулировать и составить; считать и сверять по нему нельзя — расчёты идут по правилам платформы.")
    + (liveKb13 && (liveKb13["коллекция"] || liveKb13["правило"]) ? row10(tag("коллекция " + (liveKb13["коллекция"] || "—")) + sp + tag(String(liveKb13["правило"] || ""))) : "")
    + (docs.length ? "<b>Документы · " + docs.length + "</b>" + docs.map((д, x) => entry("kb13:" + x, String(д["name"] || д["id"]),
      [д["kind"], д["chars"] ? д["chars"] + " зн." : "", д["source"], д["created_at"]].filter(Boolean).join(" · "), "doc")).join("")
      : empty("Личное пусто. Запишите заметку или приложите файл — они переживут переустановку."))
    + row10(b("kbAdd13", "Записать заметку", "edit", "", "Текст уйдёт в личную базу") + out("kbFile13", "Из файла", "doc") + out("close", "Закрыть")));
}
function liveKbCard13(x) {
  const д = liveKbDocs13[x]; if (!д) return;
  liveRoute13("kb13");
  display8(String(д["name"] || "Документ"),
    row10(tag(д["kind"] || "") + sp + tag(д["source"] || "") + (д["created_at"] ? sp + tag(String(д["created_at"]).slice(0, 16)) : ""))
    + (д["chars"] ? help8("Знаков: " + д["chars"]) : "")
    + help8("Личный документ. В расчёты он не попадает — только в ваши вопросы и заметки."),
    row10(b("kbDel13:" + x, "Удалить", "close", "warnBtn13", "Без возврата") + out("close", "Закрыть")));
}
function liveKbAdd13() {
  liveRoute13("kbAdd13");
  display8("Записать заметку",
    "<label>Название<input id='kbN' maxlength='80'></label><label>Текст<textarea id='kbT' rows='5'></textarea></label>",
    primary("kbSave13", "Сохранить", "check"));
}
async function liveKbSave13(изФайла) {
  const имя = String(id("kbN") && id("kbN").value || "").trim() || "заметка";
  const текст = String(id("kbT") && id("kbT").value || "");
  if (!текст.trim()) { warn("Пустая заметка — нечего сохранять"); return; }
  const р = await api("/api/modules/kb/add", { method: "POST", body: JSON.stringify({ name: имя, text: текст, kind: изФайла ? "file" : "note", source: "desktop" }) }).catch((e) => e);
  if (р && р.ok) { notify12("В личной базе: «" + имя + "»"); await loadKb13(); liveKbModal13(); }
  else warn("Не сохранилось: " + (р && р.message || "сеть"));
}
function liveKbFile13() {
  const вп = document.createElement("input");
  вп.type = "file"; вп.accept = ".txt,.md,.csv,.json,.log,.xml";
  вп.onchange = async () => {
    const ф = вп.files && вп.files[0]; if (!ф) return;
    const текст = await ф.text().catch(() => "");
    if (!текст.trim()) { warn("Файл пустой или не текстовый"); return; }
    notify12("Читаю «" + ф.name + "» — " + текст.length + " знаков");
    liveRoute13("kbAdd13");
    display8("Сохранить в личное",
      "<label>Название<input id='kbN' maxlength='80' value='" + esc(ф.name) + "'></label><label>Текст<textarea id='kbT' rows='5'>" + esc(текст.slice(0, 200000)) + "</textarea></label>",
      primary("kbSave13", "Сохранить", "check"));
  };
  вп.click();
}
function liveKbDelAsk13(x) {
  const д = liveKbDocs13[x]; if (!д) return;
  display8("Удалить из личного?",
    help8("«" + (д["name"] || "документ") + "» удалится без возврата. Расчёты это не затрагивает."),
    b("kbDelSure13:" + x, "Удалить", "close", "warnBtn13") + out("close", "Отмена"));
}
async function liveKbDel13(x) {
  const д = liveKbDocs13[x]; if (!д) return;
  const р = await api("/api/modules/kb/" + encodeURIComponent(д["id"] || ""), { method: "DELETE" }).catch((e) => e);
  if (р && р.ok) { notify12("Удалено из личной базы"); await loadKb13(); document.querySelector("#dlg")?.close(); liveKbModal13(); }
  else warn("Не удалилось: " + (р && р.message || "сеть"));
}

// ── библиотека значков систем/ИИ (desktop/ui/assets/logos, отдельные SVG — годится и вебу) ─────
// Белая плитка под значком: половина брендов монохромно-чёрная (OpenAI, GitHub, Outline) —
// на тёмной теме без подложки их не видно; цветные от этого не страдают.
const LOGOS13 = {
  "1с": "1c", "1c": "1c", диадок: "diadoc", эдо: "diadoc", сбис: "diadoc", saby: "diadoc",
  redmine: "redmine", outline: "outline", jira: "jira", confluence: "confluence",
  gitlab: "gitlab", gitea: "gitea", github: "github", notion: "notion", trello: "trello",
  openai: "openai", claude: "claude", anthropic: "claude", gemini: "gemini",
  deepseek: "deepseek", qwen: "qwen", kimi: "kimi", moonshot: "kimi", grok: "grok",
  mistral: "mistral", llama: "llama", meta: "llama", ollama: "ollama", openrouter: "openrouter",
  huggingface: "huggingface", postgresql: "postgresql", postgres: "postgresql",
  gmail: "gmail", "google диск": "google-drive", "google-таблицы": "google-sheets",
  "google-календарь": "google-calendar", яндекс: "yandex", yandex: "yandex",
  excel: "microsoft-excel", word: "microsoft-word", outlook: "microsoft-outlook",
  telegram: "telegram", slack: "slack", onlyoffice: "onlyoffice",
  bitwarden: "bitwarden", vaultwarden: "vaultwarden",
};
function logo13(имя) {
  const ф = LOGOS13[String(имя || "").toLowerCase().replace(/ё/g, "е").trim()];
  return ф ? '<img class="lg13" src="assets/logos/' + ф + '.svg" alt="" loading="lazy">' : "";
}

// ── источники поручения: живой реестр (КБ + клиенты) вместо демо 1С/Outline/Redmine/ЭДО ────────
// Слово владельца 15.12 (вариант 2): источник — то, что реально есть у человека: личная база и
// подключённые клиенты. КБ сайдкар ищет по тексту поручения и подмешивает куски в промпт;
// клиенты уходят строкой в контекст — по ним работают прогоны агентов.
let liveSrcIds13 = [];                  // sources[j] → "kb" | id клиента; [] = демо-список, ничего не шлём
let liveSrcCaps13 = [];                 // подпись к чекбоксу (система, схема, вычитка)
let liveSrcIcons13 = [];                // значок системы к чекбоксу (КБ — без бренд-логотипа)
const скл13 = (n, один, немн, мног) => {   // 1 документ · 2 документа · 5 документов (беглая гласная: кусок/куска/кусков)
  n = Math.abs(+n || 0) % 100; if (n >= 11 && n <= 14) return мног;
  n %= 10; return n === 1 ? один : n >= 2 && n <= 4 ? немн : мног;
};
function loadSrc13() {
  if (liveClients13 == null) return;    // реестр не ответил — демо остаётся (весь UI в деградации)
  const строки = [], айди = [], подписи = [], значки = [];
  if (liveKb13 != null) {
    строки.push("КБ · личная база");
    айди.push("kb");
    подписи.push(liveKbDocs13.length
      ? liveKbDocs13.length + " " + скл13(liveKbDocs13.length, "документ", "документа", "документов") + " · поиск по тексту поручения"
      : "пусто — записать можно в «Личной базе»");
    значки.push("");
  }
  for (const к of liveClients13) {
    if (к["состояние"] === "выключен") continue;   // выключенный клиент — не источник
    строки.push(к["система"] + " · " + (к["название"] || к["организация"] || к.id));
    айди.push(String(к.id));
    подписи.push(clSub13(к));
    значки.push(logo13(к["система"]));
  }
  sources.splice(0, sources.length, ...строки);   // мокаповские ручки читают sources[i] по индексам
  liveSrcIds13 = айди; liveSrcCaps13 = подписи; liveSrcIcons13 = значки;
}
// Панель «Источники»: чекбоксы с подписями из живого реестра. Ручки saveSources/resetSources
// мокапа не трогаем: они читают .src:checked и кладут индексы в c.src — этого достаточно.
const superSourcesPanel13 = sourcesPanel;
sourcesPanel = (msg) => {
  if (!liveSrcIds13.length) return superSourcesPanel13(msg);
  const sel = source111();
  display8("Источники",
    help8("КБ ищется по тексту поручения, клиенты — их базы из реестра. Выбранное уйдёт в контекст следующего поручения.")
    + sources.map((_, j) => '<label class="row"><input type="checkbox" class="src" value="' + j + '" '
      + (sel.includes(j) ? "checked" : "") + ">" + (liveSrcIcons13[j] || "")
      + '<span class="col">' + esc(sources[j])
      + (liveSrcCaps13[j] ? "<small>" + esc(liveSrcCaps13[j]) + "</small>" : "") + "</span></label>").join(""),
    b("saveSources", "Применить", "", "primary") + b("resetSources", "По агенту", "", "outline"));
};

async function liveKbFromMsg13(id) {       // текст ответа/поручения чата — в личную базу
  const m = all().find((x) => x.id === id); if (!m) return;
  const текст = String(m.answer || m.q || "").trim();
  if (!текст) { notify12("Текста нет — нечего сохранять"); return; }
  document.querySelector("#dlg")?.close();
  const р = await api("/api/modules/kb/add", { method: "POST", body: JSON.stringify({ name: (m.title || "заметка из чата").slice(0, 60), text: текст, kind: "note", source: "chat" }) }).catch(() => null);
  notify12(р && р.ok ? "Сохранено в личную базу" : "Не сохранилось: " + (р && р.message || "сеть"));
}

// ── автоматизации: живые расписания (триггеры) + цепочки (pipelines) ─────────────────────────────
// Решение владельца 14.12: «Добавить» = форма расписания агента; цепочки — отдельным списком с «Запустить».
let livePipelines13 = null;
async function loadPipelines13() {
  const р = await api("/api/modules/agents/pipelines").catch(() => null);
  if (р && Array.isArray(р)) livePipelines13 = р.slice(0, 50);
  else if (р && Array.isArray(р["pipelines"])) livePipelines13 = р["pipelines"].slice(0, 50);
  liveAutoTabs13();
  // цепочки могли приехать, когда модалка выбора уже открыта — освежим её список
  if (document.querySelector('#dlg [data-a^="pipeSet13"]')) livePipePick13();
}
// Имя шага цепочки для подписей «шагов»: шаги на сервере — {agent_id?, join?, title?},
// готового имени нет (жалоба 15.12: в списке светилось «[object Object]»). Резолвим
// agent_id по живому каталогу, слитие веток показываем словом.
function pipeШаг13(ш) {
  if (!ш || typeof ш !== "object") return "шаг";
  if (ш.join) return "слияние";
  if (typeof ш.agent === "string" && ш.agent) return ш.agent;
  if (typeof ш.name === "string" && ш.name) return ш.name;
  if (typeof ш.title === "string" && ш.title) return ш.title;
  const j = liveAIds13.indexOf(String(ш.agent_id ?? ""));
  if (j > 0 && A[j]) return A[j][0];
  const хвост = String(ш.agent_id || "").slice(0, 12);
  return хвост ? "агент " + хвост : "агент";
}
const superAutomations = automations;
automations = () => {
  if (liveSchedules === null && livePipelines13 === null) return superAutomations();
  liveAutoTabs13();                       // вкладки уже могли не успеть обновиться при смене вида
  if (tab > 2) tab = 2;                   // tab глобален и мог остаться от вкладки другого вида
  const t = tab;
  const расписания = (liveSchedules || []).map((s, j) => box10("Расписание · " + (s.agent || s.agent_id),
    help8(schedDesc(s)) + row10(ln("sched13:" + j, "Карточка") + ln("schedDel13:" + j, "Удалить", "close")),
    '<small class="' + (s.enabled ? "ok" : "quiet") + '">' + (s.enabled ? "включено" : "пауза") + " · " + (s.deliver || "chat") + "</small>", ["clock"]))
    .join("");
  const цепочки = (livePipelines13 || []).map((п, j) => box10(String(п["name"] || "цепочка"),
    help8((п["steps"] || []).map(pipeШаг13).join(" → ") || "шагов нет")
    + row10(ln("pipe13:" + j, "Карточка") + ln("pipeRun13:" + j, "Запустить", "play") + ln("pipeDel13:" + j, "Удалить", "close")),
    '<small class="quiet">цепочка · шагов: ' + (п["steps"] || []).length + "</small>", ["chain"]))
    .join("");
  const блоки = t === 0
    ? (расписания || empty("Расписаний нет — «Добавить» соберёт крон-запуск агента."))
      + '<b>Цепочки агентов</b>'
      + (цепочки || empty("Цепочек нет. Цепочка собирается на сервере из навыков — «Собрать агента» в каталоге."))
    : t === 1
      ? (расписания || empty("Расписаний нет — «Добавить» соберёт крон-запуск агента."))
      : (цепочки || empty("Цепочек нет. Цепочка собирается на сервере из навыков — «Собрать агента» в каталоге."));
  return note("Расписания и цепочки — живые на сервере ABOP. Пауза расписания — в веб-платформе; здесь — карточка, удаление и запуск.")
    + блоки
    + primary("newSched13", "Добавить расписание", "clock");
};
function liveSchedForm13() {
  if (!liveAgents13) { notify12("Каталог агентов не загрузился — расписание не на что ставить"); return; }
  liveRoute13("newRule");
  const ряд = (j) => '<option value="' + j + '">' + esc(A[j][0]) + "</option>";
  const агенты = []; for (let j = 1; j < A.length; j++) агенты.push(j);
  display8("Новое расписание",
    "<label>Агент<select id='sc13'>" + агенты.map(ряд).join("") + "</select></label>"
    + "<label>Когда<input id='scC13' placeholder='08:30 или */15'></label>"
    + "<label>Куда доставлять<select id='scD13'><option value='chat'>в чат</option><option value='system'>в систему</option><option value='email'>на почту</option><option value='redmine'>в Redmine</option></select></label>"
    + help8("«08:30» — ежедневно в это время, «*/15» — каждые 15 минут. Прогон уходит в очередь как обычное поручение; результат — по доставке."),
    primary("scGo13", "Создать расписание", "clock"));
}
async function liveSchedFormGo13() {
  const j = +String(id("sc13") && id("sc13").value || 1);
  const cron = String(id("scC13") && id("scC13").value || "").trim();
  const deliver = String(id("scD13") && id("scD13").value || "chat");
  const agent_id = liveAIds13[j];
  if (!agent_id || !/^\d{2}:\d{2}$|^\*\/\d+$/.test(cron)) { warn("Нужны агент и время вида 08:30 или */15"); return; }
  const р = await api("/api/modules/agents/trigger", { method: "POST", body: JSON.stringify({ agent_id, cron, title: A[j][0] + " · расписание", deliver }) }).catch((e) => e);
  if (р && р.ok) {
    document.querySelector("#dlg")?.close();
    notify12("Расписание создано — агент «" + A[j][0] + "» будет ходить по крону");
    await loadSchedules(); if (view === "auto") render("auto"); if (view === "cabinet") render("cabinet");
  } else warn("Не создалось: " + (р && р.message || "сеть"));
}
function liveSchedCard13(j) {
  const s = (liveSchedules || [])[j]; if (!s) return;
  liveRoute13("sched13");
  display8("Расписание",
    row10(tag(cronТекст13(s["cron"])) + sp + tag(s.enabled ? "включено" : "пауза") + sp + tag(DELIVER[s["deliver"]] || s["deliver"] || ""))
    + help8(schedDesc(s))
    + help8((s["last_run"] ? "последний прогон: " + s["last_run"] : "ещё не срабатывало") + (s["last_fire"] ? " · сработка: " + s["last_fire"] : ""))
    + (s["trigger_id"] ? help8("id триггера: " + s["trigger_id"]) : ""),
    row10(b("schedDel13:" + j, "Удалить расписание", "close", "warnBtn13") + out("close", "Закрыть")));
}
function cronТекст13(cron) {
  const c = String(cron || "");
  if (/^\d{2}:\d{2}$/.test(c)) return "ежедневно " + c;
  if (/^\*\/\d+$/.test(c)) return "каждые " + c.slice(2) + " мин";
  return c || "крон";
}
function liveSchedDelAsk13(j) {
  const s = (liveSchedules || [])[j]; if (!s) return;
  display8("Удалить расписание?",
    help8("Агент «" + (s.agent || s.agent_id) + "» перестанет ходить по крону. Прогоны, которые уже сделаны, останутся в журнале."),
    b("schedDelSure13:" + j, "Удалить", "close", "warnBtn13") + out("close", "Отмена"));
}
async function liveSchedDel13(j) {
  const s = (liveSchedules || [])[j]; if (!s) return;
  const р = await api("/api/modules/agents/trigger/" + encodeURIComponent(s.agent_id) + "/" + encodeURIComponent(s.trigger_id), { method: "DELETE" }).catch((e) => e);
  if (р && р.ok) {
    document.querySelector("#dlg")?.close();
    notify12("Расписание удалено");
    await loadSchedules(); render(view);
  } else warn("Не удалилось: " + (р && р.message || "сеть"));
}
function livePipeCard13(j) {
  const п = (livePipelines13 || [])[j]; if (!п) return;
  liveRoute13("pipe13");
  display8(String(п["name"] || "Цепочка"),
    help8((п["steps"] || []).map((ш, н) => String(н + 1) + ". " + pipeШаг13(ш)).join("\n") || "шагов нет")
    + help8("Цепочка — данные навыков одной очередью: результат шага уходит в следующий."),
    row10(b("pipeRun13:" + j, "Запустить цепочку", "play", "primary", "Уйдёт в очередь ABOP")
      + b("pipeDel13:" + j, "Удалить", "close", "warnBtn13") + out("close", "Закрыть")));
}
async function livePipeRun13(j, ctx) {
  const п = (livePipelines13 || [])[j]; if (!п) return;
  notify12("Цепочка «" + (п["name"] || "") + "» уходит в очередь");
  document.querySelector("#dlg")?.close();
  const р = await api("/api/modules/agents/pipelines/" + encodeURIComponent(п["id"]) + "/run", { method: "POST", body: JSON.stringify({ context: String(ctx || "") }) }).catch((e) => e);
  if (р && р.ok) notify12(р.done ? "Цепочка выполнена — шагов: " + (р["steps"] || []).length : "Цепочка в очереди — карточки доедут в чаты");
  else notify12("Запуск не удался: " + (р && р.message || "сеть"));
}
async function livePipeDel13(j) {
  const п = (livePipelines13 || [])[j]; if (!п) return;
  const р = await api("/api/modules/agents/pipelines/" + encodeURIComponent(п["id"]), { method: "DELETE" }).catch((e) => e);
  if (р && р.ok) { document.querySelector("#dlg")?.close(); notify12("Цепочка удалена"); await loadPipelines13(); render(view); }
  else warn("Не удалилось: " + (р && р.message || "сеть"));
}

// ── общая доска: факты отдела (kind=family) — «вынести на доску» из прогона ────────────────────
let liveBoard13 = null;               // {scope, facts}
async function liveBoardModal13() {
  const fam = семьяМеста13();
  const р = await api("/api/modules/agents/board?kind=family&family=" + encodeURIComponent(fam)).catch(() => null);
  if (!р || р.ok === false) return;
  liveBoard13 = р;
  const факты = (р["facts"] || []);
  liveRoute13("board13");
  display8("Общая доска · " + (местоНазвание13() || deptNames[dept]),
    help8("Факты отдела: по одному на навык прогона, со ссылкой на прогон. Просроченные не показываются.")
    + (факты.length ? факты.slice(0, 30).map((ф, x) => entry("bdel13:" + x, String(ф["key"] || "факт"),
      [ф["author"], ф["note"], ф["run_id"] ? "прогон " + String(ф["run_id"]).split("-").at(-1) : "", ф["слой"]].filter(Boolean).join(" · "), "board")).join("")
      : empty("Фактов нет — вынесите итог прогона кнопкой «На доску» в карточке прогона.")),
    out("close", "Закрыть"));
}
async function liveBoardFromRun13(run_id) {
  if (!run_id) return;
  notify12("Выношу итоги прогона на доску отдела");
  const fam = семьяМеста13();
  const р = await api("/api/modules/agents/board/from-run/" + encodeURIComponent(run_id), { method: "POST", body: JSON.stringify({ kind: "family", family: fam }) }).catch((e) => e);
  if (р && р.ok) { notify12("На доске: факты по навыкам прогона №" + String(run_id).split("-").at(-1)); liveBoardModal13(); }
  else notify12("Не вынеслось: " + (р && р.message || "сеть"));
}
async function liveBoardDel13(x) {
  const ф = liveBoard13 && (liveBoard13["facts"] || [])[x]; if (!ф) return;
  const fam = семьяМеста13();
  const р = await api("/api/modules/agents/board/facts/" + encodeURIComponent(ф["key"] || "") + "?kind=family&family=" + encodeURIComponent(fam), { method: "DELETE" }).catch((e) => e);
  if (р && р.ok) { notify12("Факт снят с доски"); liveBoardModal13(); }
  else notify12("Не снялось: " + (р && р.message || "сеть"));
}

// ── входящие ЭДО: коннекторы + недавние файлы (ingest → вложение чата) + OCR ────────────────────
let liveEdo13 = null;                 // {list, recent}
async function liveEdoModal13() {
  const [с, н] = await Promise.all([
    api("/api/modules/connectors/list").catch(() => null),
    api("/api/modules/connectors/recent").catch(() => null),
  ]);
  if (!с && !н) { notify12("Коннекторы недоступны — движок не отвечает"); return; }
  liveEdo13 = { list: (с && (с["connectors"] || с["системы"] || [])) || [], recent: (н && (н["files"] || [])) || [] };
  liveRoute13("edo");
  const системы = (liveEdo13.list || []).map((с2) => {
    const имя = String((с2 && (с2["title"] || с2["название"] || с2["name"] || с2["id"])) || "система");
    const статус = String((с2 && (с2["статус"] || с2["status"] || с2["state"])) || "—");
    return '<div class="row" style="padding:4px 0">' + logo13(имя) + "<b>" + esc(имя) + "</b>" + sp
      + '<small class="quiet">' + esc(статус) + "</small></div>";
  }).join("");
  const файлы = (liveEdo13.recent || []).slice(0, 15).map((ф, x) => entry("cfile13:" + x, String((ф && (ф["name"] || ф["имя"])) || "файл"),
    String((ф && (ф["source"] || ф["источник"])) || "локальная папка"), "mail")).join("");
  display8("Входящие ЭДО",
    (системы ? "<b>Подключённые системы</b>" + системы : help8("Систем не подключено — файлы приходят вручную"))
    + (файлы ? "<b>Недавние файлы</b>" + help8("Клик по файлу — текст уйдёт вложением в этот чат, агент будет им пользоваться при ответе.") + файлы : empty("Свежих файлов нет."))
    + row10(out("ocr13", "Распознать документ", "scan", "outline", "Скан или фото → текст")),
    out("close", "Закрыть"));
}
async function liveIngest13(x) {
  const ф = liveEdo13 && (liveEdo13.recent || [])[x];
  if (!ф) return;
  const путь = String((ф && (ф["path"] || ф["путь"])) || "");
  if (!liveIds.has(c)) { notify12("Отправьте первое поручение — файл уйдёт с ним вложением"); return; }
  notify12("Забираю файл из коннектора — до полуминуты");
  const р = await api("/api/modules/connectors/ingest", { method: "POST", body: JSON.stringify({ path: путь }) }).catch((e) => e);
  if (!р || р.ok === false) { notify12("Файл не забрался: " + (р && р.message || "сеть")); return; }
  const текст = String((р && (р["текст"] || р.text)) || "");
  if (!текст.trim()) { notify12("Файл пришёл пустым — текста нет"); return; }
  const имя = String((ф && (ф["имя"] || ф["name"])) || "файл.txt");
  const влож = await api(M + "/threads/" + encodeURIComponent(liveIds.get(c)) + "/attach", { method: "POST", body: JSON.stringify({ name: имя, documents: [текст] }) }).catch((e) => e);
  if (влож && влож.ok !== false) {
    c.files.push(имя); if (view === "chat") render("chat");
    notify12("«" + имя + "» в контексте чата — агент будет им пользоваться");
    document.querySelector("#dlg")?.close();
  } else notify12("Вложение не прицепилось: " + (влож && влож.message || "сеть"));
}
function liveOcr13() {
  const вп = document.createElement("input");
  вп.type = "file"; вп.accept = "image/*";
  вп.onchange = async () => {
    const ф = вп.files && вп.files[0]; if (!ф) return;
    notify12("Распознаю «" + ф.name + "» — это до минуты");
    const data_url = await new Promise((ok) => { const r = new FileReader(); r.onload = () => ok(String(r.result || "")); r.readAsDataURL(ф); });
    const р = await api("/api/modules/ocr/recognize", { method: "POST", body: JSON.stringify({ data_url }) }).catch((e) => e);
    const текст = String((р && (р["текст"] || р.text)) || "");
    if (!р || р.ok === false || !текст.trim()) { notify12("Не распозналось: " + (р && р.message || "пусто")); return; }
    liveRoute13("kbAdd13");
    display8("Распознанный текст",
      "<label>Сохранить как заметку — название<input id='kbN' maxlength='80' value='" + esc(ф.name.replace(/\.[^.]+$/, "")) + "'></label>"
      + "<label>Текст<textarea id='kbT' rows='8'>" + esc(текст.slice(0, 100000)) + "</textarea></label>",
      row10(primary("kbSave13", "В личную базу", "check") + out("close", "Закрыть")));
    notify12("Текст распознан — сохраните в личное или закройте");
  };
  вп.click();
}

// ── права: security/me + policy — кто я и что могу (модал мокапа был демо-профилем) ────────────
let liveRights13 = null;              // {user, department, roles, level}
async function loadRights13() {
  const р = await api("/api/modules/security/me").catch(() => null);
  if (р && р.ok !== false) { liveRights13 = р; return; }
  // веб-версия: ручки security/me нет — «кто я» уже пришло из /api/auth/me; без этого кабинет
  // вошедшего показывал «— · —» (жалоба 19.12 «модалка не пишет почту и роль»)
  liveRights13 = ME && ME.authed
    ? { ok: true, user: ME.user, name: ME.name, email: ME.email || "", level: ME.level,
        roles: ME.roles || [], department: ME.department || "" }
    : null;
}
async function livePrivacy13() {
  const [я, пол] = await Promise.all([
    liveRights13 ? { ok: true, ...liveRights13 } : api("/api/modules/security/me").catch(() => null),
    api("/api/modules/security/policy").catch(() => null),
  ]);
  if (!я || я.ok === false) return;
  const роли = (я["roles"] || []).join(", ");
  const периметр = пол && пол["perimeter"] ? String(пол["perimeter"]) : "";
  liveRoute13("privacy111");
  display8("Права и доступ",
    row10(tag(я["level"] || "—") + sp + tag(я["department"] || "—"))
    + "<b>Вы</b><p>" + esc(я["user"] || я["name"] || ME && ME.user || "") + "</p>"
    + (роли ? "<b>Роли</b><p>" + esc(роли) + "</p>" : "")
    + (я["department"] ? "<b>Отдел</b><p>" + esc(я["department"]) + "</p>" : "")
    + (периметр ? "<b>Политика доступа</b><p>" + esc(периметр) + "</p>" : "")
    + entry("meth13", "Патруль методолога", "заявки по всей установке · manager+", "play")
    + help8("Права приходят из токена и проверяются на сервере каждой ручкой. Экран в десктопе — только показывает их."),
    out("close", "Закрыть"));
}
// Версия в верхнем рейле: мокап держал здесь «11.3.2» (версию дизайна), а человеку нужна
// настоящая. Источник — /api/health: в приложении это сайдкар (APP_VERSION = app.getVersion()),
// в тонком клиенте в вебе — платформа (desktop/package.json). Пусто — чип скрыт, не врём.
let liveVer13 = "";
function setVer13(v) {
  liveVer13 = v ? String(v) : "";
  const чип = document.querySelector("#head .demo");
  if (чип) {
    if (liveVer13) { чип.textContent = "v" + liveVer13; чип.hidden = false; }
    else { чип.textContent = ""; чип.hidden = true; }
  }
  const марка = document.querySelector("#nav .brand");
  if (марка) марка.title = "АБОП · Desktop" + (liveVer13 ? " v" + liveVer13 : "");
}
async function loadVer13() {
  const h = await api("/api/health").catch(() => null);
  setVer13(h && h.version);
}
function patchHeader13() {
  if (!ME || !ME.authed) return;
  setVer13(liveVer13);
  const п = document.querySelector(".privacy111 span");
  if (п && liveRights13) п.textContent = "Права · " + (liveRights13["level"] || (liveRights13["roles"] || [])[0] || "—");
  // Кнопка проверки обновлений в шапке, рядом с «Правами» (слово владельца 14.12). Прежний
  // анкер «#head [data-a=inbox]» не находил ничего: «Сейчас» (edge14) живёт ВНЕ шапки, кнопка
  // не вставлялась никогда — отсюда «не вижу проверку обновлений в верхнем рейле». Мост есть
  // только в Electron (window.ape) — в браузере кнопки нет; «on» — обновление уже готово/вышло.
  const прайв = document.querySelector("#head [data-a=privacy111]");
  if (window.ape && window.ape.updater && прайв && !document.querySelector("#head [data-a=update13]")) {
    прайв.insertAdjacentHTML("afterend", b("update13", "", "refresh", liveUpd13.ready ? "on" : "", "Проверить обновления"));
  }
  const upd = document.querySelector("#head [data-a=update13]");
  if (upd) upd.classList.toggle("on", !!liveUpd13.ready);
  // Маршрут модели в шапке — активная модель с сервера, а не демо-список models[model]
  const mbtn = document.querySelector("#head [data-a=model]");
  if (mbtn && liveModelState13 && liveModelState13.active) {
    mbtn.innerHTML = '<span class="dot"></span>' + esc(String(liveModelState13.active).split("/").pop());
  }
  // Чип «перезагрузить окно» держится по флагу liveUiDirty13: шапку пересобирает и chrome()
  // (см. обёртку выше), и раньше чип жил только до первого чужого пересбора. Вставка/удаление
  // теперь происходит ЗДЕСЬ, а проверка версии только поднимает/сбрасывает флаг.
  const чип = document.querySelector("#head [data-a=uiLive13]");
  if (!liveUiDirty13) { if (чип) чип.remove(); }
  else if (!чип && document.querySelector("#head [data-a=privacy111]"))
    document.querySelector("#head [data-a=privacy111]").insertAdjacentHTML("afterend",
      b("uiLive13", "", "repeat", "on", "Доступно обновление интерфейса — перезагрузить окно"));
  // Чип отдела шапки — живое место (ADR-099, слово владельца 21.12 «переключение»): кнопка
  // всегда на месте, название — с сервера; при одном месте переключать не на что — без «⌄»
  // и без действия. Мокап рисовал три демо-отдела по индексу — их человек и видел.
  const чипОтдела = document.querySelector("#head .headDept");
  if (чипОтдела && МЕСТО13) {
    const выбор = места13().length >= 2;
    const подпись = выбор ? "Сменить отдел" : "Рабочее место одно — переключать не на что";
    чипОтдела.textContent = (местоНазвание13() || (места13().length ? "Все отделы" : "Без отдела")) + (выбор ? " ⌄" : "");
    чипОтдела.title = подпись;
    чипОтдела.setAttribute("aria-label", подпись);
    if (выбор) чипОтдела.dataset.a = "departments";
    else { delete чипОтдела.dataset.a; чипОтдела.style.cursor = "default"; }
  }
}

// ── маршрут модели: витрина живого состояния вместо демо-переключателя ──────────────────────────
// Мокап рисовал radio из трёх моделей, будто выбор делает клиент. Маршрут выбирает СЕРВЕР
// (каскад в .env + откат на облако); здесь — активная модель, каскад, тариф и остатки.
let liveModelState13 = null;
async function loadModel13() {
  const р = await api("/api/llm-status").catch((e) => e);
  if (р instanceof Error) return;      // витрина недоступна — модал честно скажет при клике
  liveModelState13 = р;
}
async function liveModel13() {
  liveRoute13("model");
  const р = liveModelState13 || await loadModel13();
  if (!р) return display8("Маршрут модели",
    help8("Состояние маршрута недоступно (сайдкар не ответил). Чат продолжает работать — это витрина, а не переключатель."),
    out("close", "Закрыть"));
  const fb = р["fallback"] || {};
  display8("Маршрут модели",
    "<b>Активная модель</b><p>" + esc(String(р["active"] || "не задан")) + (р["self_hosted"] ? " · свой бокс" : "") + "</p>"
    + (Array.isArray(р["cascade"]) && р["cascade"].length
      ? help8("Каскад: " + р["cascade"].join(" → ") + (р["cascade"].length > 1 ? " — при сбое сервер уходит вниз по списку" : ""))
      : "")
    + (р["cost_per_1k_rub"] != null ? row10(tag(р["cost_per_1k_rub"] ? "тариф · " + р["cost_per_1k_rub"] + " ₽ / 1k ток." : "тариф · 0 ₽ — бесплатно")) : "")
    + (fb["total"] ? help8("Откатов на облако всего: " + fb["total"] + (fb["last"] ? " · последний " + fb["last"] : "")) : "")
    + (р["gpu"] && р["gpu"]["credit"] != null ? row10(tag("GPU · $" + р["gpu"]["credit"])) : "")
    + help8("Маршрут выбирает сервер: каскад задан в .env у администратора. Переключателя в десктопе нет — экран показывает, чем вы отвечаете."),
    out("modelRefresh13", "Обновить", "refresh") + out("close", "Закрыть"));
  patchHeader13();
}

// ── личный кабинет (усечённый): слово владельца 15.12 — «клик на имя и фамилию = ЛК,
// а не настройки». Кто вы из токена, расходы, обработка данных, маршрут модели, выход.
// Демо-«Настройки» мокапа остаются гостю.
function liveLK13() {
  liveRoute13("profile");
  const я = liveRights13 || {};
  const уровень = String(я["level"] || (ME && ME.level) || "");
  display8("Личный кабинет",
    row10(tag(РОЛЬ_СЛОВАМИ13[уровень] || уровень || "—") + sp + tag(liveDeptName13(я) || liveDeptName13(ME) || "вся организация"))
    + "<b>" + esc((ME && (ME.name || ME.user)) || "") + "</b>"
    + ((ME && ME.email) ? "<p>" + esc(ME.email) + "</p>" : "")
    + ((я["roles"] || []).length ? help8("Роли: " + (я["roles"] || []).join(", ")) : "")
    + entry("budget", "Расходы", spend ? "₽ " + Math.round(spend["всего_руб"] || 0) + " за сутки · статистика и прогоны"
      : "статистика по дням, токены и прогоны", "ruble")
    + entry("privacy111", "Как обработаны данные", "Замены и адреса моделей", "shield")
    + entry("model", "Маршрут модели", "Каскад и тариф — выбирает сервер", "chain")
    + entry("go:cabinet", "Кабинет", "Расписания, системы, личная база", "cabinet")
    + help8("Подключениями систем управляет администратор в веб-платформе."),
    out("close", "Закрыть") + b("logout13", "Выйти из ABOP", "ext", "warnBtn13"));
}

// ── демопрофиль: кто вы на самом деле (из токена), а не демо-переключатель ролей ────────────────
function liveRole13() {
  liveRoute13("role111");
  const я = liveRights13 || {};
  const роли = (я["roles"] || []).join(", ");
  const уровень = String(я["level"] || (ME && ME.level) || "");
  display8("Профиль",
    row10(tag(РОЛЬ_СЛОВАМИ13[уровень] || уровень || "—") + sp + tag(liveDeptName13(я) || liveDeptName13(ME) || "вся организация"))
    + "<b>Вы</b><p>" + esc(я["user"] || (ME && (ME.name || ME.user)) || "")
    + ((ME && ME.email) ? " · " + esc(ME.email) : "") + "</p>"
    + (роли ? "<b>Роли</b><p>" + esc(роли) + "</p>" : "")
    + (я["department"] ? "<b>Отдел</b><p>" + esc(я["department"]) + "</p>" : "")
    + help8("Профиль приходит из токена ABOP и проверяется сервером на каждой ручке. Демо-переключатель ролей выключен: подмена прав в десктопе ничего не меняет."),
    out("close", "Закрыть")
    + b("logout13", "Выйти из ABOP", "ext", "warnBtn13"));
}
// Выход: сайдкар отзывает локальный токен (и сессию на сервере — насколько может). Перезагрузка
// возвращает оболочку к чистому старту: гостевой чип «Войти» + экран входа, без мёртвых данных.
async function liveLogout13() {
  if (WEB) { tokSave13("", ""); localStorage.removeItem("abop113.kc"); location.reload(); return; }   // веб: токены локальные — убрать и перезагрузиться
  const р = await api("/api/auth/logout", { method: "POST" }).catch((e) => e);
  if (р && р["отозван"] === false) {
    notify12("Сессию на сервере закрыть не удалось — локальный вход всё равно закрыт" + (р["почему"] ? ": " + р["почему"] : ""));
    await new Promise((ok) => setTimeout(ok, 1500));
  }
  location.reload();
}

// ── инструменты отдела (ADR-101): живой каталог и запуск через песочницу ────────────────────────
let liveTools13 = null;                // [{id,title,desc,контракт,иконка,чат,args_schema}] — тулы отдела из токена
async function loadTools13() {
  const р = await api(M + "/abop-tools").catch((e) => e);
  // сайдкар отдаёт массив, веб-релей — {tools}; без второго формата шторка в тонком клиенте была пуста
  const список = Array.isArray(р) ? р : (р && Array.isArray(р.tools) ? р.tools : null);
  if (!список) return;
  // тир 2: карточки каталога добавляют example (dict аргументов — предзаполнение формы) и
  // external (bool — параметры уходят сервису за пределы ABOP, запуск только после согласия)
  liveTools13 = список.map((т) => ({ id: String(т["id"] || ""), title: String(т["название"] || т["id"] || "тул"),
    desc: String(т["описание"] || ""), контракт: String(т["контракт"] || ""), иконка: String(т["иконка"] || ""),
    чат: т["чат"] === true, форма: (т && typeof т["args_schema"] === "object" && т["args_schema"]) || {},
    внешний: !!(т && т["external"] === true),
    пример: (т && typeof т["example"] === "object" && т["example"]) || null }));
}
async function liveToolsModal13() {
  liveRoute13("toolList");
  if (!liveTools13) await loadTools13();
  const список = liveTools13 || [];
  const выбрано = thrTools13();
  display8("Инструменты отдела" + (выбрано.length ? " · в разговоре: " + выбрано.length : ""),
    help8("Клик по инструменту — карточка и запуск в песочнице. У чат-тулов переключатель «В чат» подключает инструмент к этому разговору (как «Навыки»): модель вызывает его сама, когда он нужен; выбор живёт весь разговор.")
    + (список.length
      ? список.map((т, i) => {
        const строка = entry("tool13:" + i, т.title, ((т.desc || "").slice(0, 130) || "тул отдела") + (т.внешний ? " · внешний API" : ""), т.иконка || "control");
        if (!(т.чат && liveCaps13.tools)) return строка;
        const вЧате = выбрано.includes(т.id);
        return '<div class="toolRow13">' + строка
          + b("toolAttach13:" + i, вЧате ? "В чате" : "В чат", вЧате ? "check" : "plus", вЧате ? "chip13" : "outline",
            вЧате ? "Отключить от разговора" : "Подключить к разговору") + "</div>";
      }).join("")
      : empty("Каталог пуст: видимость тулов определяет ваш отдел из входа.")),
    help8("Запуск идёт в той же песочнице и с тем же гейтом, что у агентов: тул работает от вашего отдела, артефакт падает в «Загрузки»."),
    out("close", "Закрыть"));
}
// Файлы тула (жалоба 15.12: «как приложить файл для распознавания — ни путь, ни действие
// указать нельзя»): имя → base64, уезжают с параметрами тем же ToolRunIn, что и агентам.
const liveToolFiles13 = new Map();
const summaryOriginals13 = new WeakMap();
function summaryFile13(name) { return /[.](csv|xlsx|xls)$/i.test(name); }
async function openSummary13() {
  const t = c;
  if (!liveTools13) await loadTools13();
  if (t !== c) return;
  const i = liveTools13?.findIndex(x => x.id === "таблицы-сводка") ?? -1;
  if (i < 0) return notify12("Сводка недоступна в этом отделе");
  await liveToolCard13(i);
}
function summaryFields13() {
  const options = (c.attachments13 || []).map((item, i) => {
    if (!summaryFile13(item.name)) return "";
    const available = !!(item.file || summaryOriginals13.get(item));
    return '<option value="' + i + '"' + (available ? '' : ' disabled') + '>' + esc(item.name)
      + ' · №' + (i + 1) + (available ? '' : ' · выберите оригинал заново') + '</option>';
  }).join('');
  return (options ? '<label>Таблица из текущего чата<select id="summaryFile13"><option value="">Выберите файл</option>' + options + '</select></label>' : '')
    + '<label>Группировать по<input id="summaryGroup13" placeholder="region"></label>'
    + '<label>Суммировать колонку<input id="summaryAmount13" placeholder="amount"></label>'
    + '<label>Порядок сумм<select id="summaryOrder13"><option value="desc">Сначала большие</option><option value="asc">Сначала маленькие</option></select></label>'
    + help8("Итог включает число строк по каждой группе. Один выбранный файл отправится в расчёт целиком.");
}
function summaryInputs13() {
  const группировки = id("summaryGroup13").value.split(",").map(x => x.trim()).filter(Boolean);
  const amount = id("summaryAmount13").value.trim();
  if (!группировки.length || !amount) throw new Error("Укажите колонки группировки и суммы");
  return { группировки, меры: { сумма: "сумма " + amount, количество: "количество" },
    сортировка: "сумма", по_убыванию: id("summaryOrder13").value === "desc" };
}
async function liveToolCard13(i) {
  const т = liveTools13 && liveTools13[i]; if (!т) return;
  liveRoute13("tool13");
  liveToolFiles13.clear();                  // новый запуск — файлы прошлого не тянем
  const вЧате = thrTools13().includes(т.id);
  display8("Тул · " + т.title,
    (т.desc ? help8(т.desc) : "")
    + (т.внешний ? help8("Инструмент обращается к внешнему API: параметры и файлы уйдут сервису за пределы ABOP — перед запуском покажем, что именно передаётся, и спросим согласие.") : "")
    + (т.пример && Object.keys(т.пример).length ? help8("Форма заполнена примером из каталога — поправьте значения под вашу задачу.") : "")
    + ((т.чат && liveCaps13.tools)
      ? row10(b("toolAttach13:" + i, вЧате ? "В чате — отключить" : "Подключить к разговору", вЧате ? "check" : "plus",
        вЧате ? "chip13" : "outline", "Действует на весь текущий разговор"))
      : "")
    + (т.контракт ? "<b>Контракт</b><pre class='v8box'>" + esc(т.контракт) + "</pre>" : "")
    + (т.id === "таблицы-сводка" ? summaryFields13() + "<details><summary>Расширенные параметры вместо простой формы</summary>" + toolFields13(т) + "</details>" : toolFields13(т))
    + entry("toolFile13", "Прикрепить файл", "pdf, docx, xlsx, csv, txt — уйдут в тул", "clip")
    + '<div class="list10" id="toolFiles13"></div>',
    primary("toolGo13:" + i, т.id === "таблицы-сводка" ? "Сделать сводку" : "Пустить") + out("close", "Отмена"));
  const select = id("summaryFile13");
  if (select) {
    select.items13 = [...(c.attachments13 || [])];
    select.onchange = () => { liveToolFiles13.clear(); toolFilesDraw13(); };
  }
}
// Поля тула — форма из контракта каталога (args_schema: {ключ: {тип, название, пример, обязательно,
// варианты}}), его держит платформа: новый тул получает форму без правки клиента. Тул без схемы
// открывает запасное JSON-поле — контракт не теряется. Тир 2: example каталога (dict аргументов)
// предзаполняет поля — человеку видно, как выглядит рабочий вызов, а не пустая форма.
function toolFields13(т) {
  const пример = (т && typeof т.пример === "object" && т.пример) || {};
  const ряд = Object.entries(т.форма || {});
  if (!ряд.length)
    return "<label>Параметры (JSON) — что сделать с данными и файлами"
      + "<textarea id='toolIn13' rows='2' spellcheck='false' placeholder='{&quot;период&quot;: &quot;ноябрь&quot;}'>"
      + esc(Object.keys(пример).length ? JSON.stringify(пример, null, 1) : "{}") + "</textarea></label>";
  return ряд.map(([k, ф], i) => {
    const метка = esc(ф.название || k) + (ф.обязательно ? " · нужно" : "");
    const ph = esc(ф.пример == null ? "" : (typeof ф.пример === "string" ? ф.пример : JSON.stringify(ф.пример)));
    const fid = "toolF13_" + i;
    const зн = пример[k];   // значение примера тира 2 (если каталог его принёс)
    const вл = зн == null ? "" : (ф.тип === "json" || ф.тип === "code" ? JSON.stringify(зн) : String(зн));
    if (ф.тип === "choice")
      return "<label>" + метка + "<select id='" + fid + "'>" + (ф.варианты || []).map((o) => "<option value='" + esc(String(o)) + "'" + (вл && String(o) === вл ? " selected" : "") + ">" + esc(String(o)) + "</option>").join("") + "</select></label>";
    if (ф.тип === "json" || ф.тип === "code")
      return "<label>" + метка + "<textarea id='" + fid + "' rows='2' spellcheck='false' placeholder='" + ph + "'>" + esc(вл) + "</textarea></label>";
    return "<label>" + метка + "<input id='" + fid + "' placeholder='" + ph + "'" + (вл ? " value='" + esc(вл) + "'" : "") + "></label>";
  }).join("");
}
// Вход тула из формы: тип поля из контракта говорит, как читать значение (json — разобрать,
// csv — список, number — число, choice с true/false — булево). Ошибка — текстом для человека.
function toolInputs13(т) {
  const ряд = Object.entries(т.форма || {});
  if (!ряд.length) {
    const el = id("toolIn13");
    return JSON.parse(String(el && el.value || "{}") || "{}");
  }
  const вход = {};
  for (const [i, [k, ф]] of ряд.entries()) {
    const el = id("toolF13_" + i);
    const v = el && el.value != null ? String(el.value).trim() : "";
    if (!v) { if (ф.обязательно) throw new Error("Заполните «" + (ф.название || k) + "»"); continue; }
    if (ф.тип === "json") {
      try { вход[k] = JSON.parse(v); } catch { throw new Error('Параметры — некорректный JSON, например {"период": "ноябрь"}'); }
    } else if (ф.тип === "csv") вход[k] = v.split(",").map((s) => s.trim()).filter(Boolean);
    else if (ф.тип === "number") {
      const ч = Number(v.replace(",", "."));
      if (!Number.isFinite(ч)) throw new Error("«" + (ф.название || k) + "» — нужно число");
      вход[k] = ч;
    } else if (ф.тип === "choice" && (ф.варианты || []).some((o) => typeof o === "boolean")) вход[k] = v === "true";
    else вход[k] = v;
  }
  return вход;
}
function toolFilesDraw13() {
  const box = id("toolFiles13"); if (!box) return;
  box.innerHTML = [...liveToolFiles13.keys()].map((имя) =>
    entry("toolDel13:" + encodeURIComponent(имя), "Файл · " + имя, "уйдёт в тул с параметрами", "doc")).join("");
}
function liveToolFilePick13() {
  const inp = document.createElement("input");
  const box = id("toolFiles13"), summary = !!id("summaryGroup13");
  inp.type = "file"; inp.multiple = !summary;
  if (summary) inp.accept = ".csv,.xlsx,.xls";
  inp.onchange = async () => {
    if (!box || box !== id("toolFiles13")) return;
    for (const f of [...(inp.files || [])]) {
      if (f.size > 25 * 1024 * 1024) { notify12("«" + f.name + "» больше 25 МБ — в тул не уедет"); continue; }
      if (summary) {
        if (!summaryFile13(f.name) || !f.size) return warn("Выберите непустой CSV или Excel-файл");
        liveToolFiles13.clear();
        if (id("summaryFile13")) id("summaryFile13").value = "";
      } else if (liveToolFiles13.has(f.name)) return warn("Файл с таким именем уже выбран");
      liveToolFiles13.set(f.name, f);
    }
    toolFilesDraw13();
  };
  inp.click();
}
async function liveToolRun13(т) {
  if (!т) return;
  let вход = {};
  const box = id("toolFiles13"), t = c;
  if (!box || box.dataset.busy) return;
  const summary = т.id === "таблицы-сводка";
  try { вход = summary && !modal.querySelector("details[open]") ? summaryInputs13() : toolInputs13(т); }
  catch (e) { warn((e && e.message) || 'Параметры — некорректный JSON, например {"период": "ноябрь"}'); return; }
  const chosen = [...liveToolFiles13.values()];
  const selection = id("summaryFile13")?.value;
  if (summary && selection) {
    const item = id("summaryFile13").items13[+selection];
    if (!t.attachments13?.includes(item)) return warn("Вложение изменилось. Откройте сводку заново");
    const file = item?.file || summaryOriginals13.get(item);
    if (!file) return warn("Оригинал недоступен. Выберите файл заново");
    chosen.push(file);
  }
  if (summary && chosen.length !== 1) return warn("Выберите одну таблицу из чата или с компьютера");
  const файлы = Object.create(null);
  box.dataset.busy = "1";
  try {
    for (const file of chosen) {
      if (!file.size || file.size > 25 * 1024 * 1024) throw new Error();
      файлы[file.name] = await b64_13(file);
    }
  } catch {
    delete box.dataset.busy;
    if (box === id("toolFiles13")) warn("Проверьте файлы: они должны читаться и занимать от 1 байта до 25 МБ каждый");
    return;
  }
  if (box !== id("toolFiles13") || !modal.open || t !== c) { delete box.dataset.busy; return; }
  // Тир 2, внешний API: сначала явное согласие — человек видит, КАКИЕ поля уйдут сервису,
  // и только кнопка «Передать» доезжает до POST (в теле — external_confirmed).
  if (т.внешний) {
    liveToolExt13 = { т, вход, файлы, chosen, thread: t };
    delete box.dataset.busy;
    liveToolConfirm13(т, вход, файлы);
    return;
  }
  await liveToolPost13(т, вход, файлы, summary, chosen, box);
}
// Согласие на внешний вызов: перечень полей и файлов, «Передать» — да, «Отмена» — нет.
// Согласие одноразовое: следующий запуск спросит снова.
let liveToolExt13 = null;
function liveToolConfirm13(т, вход, файлы) {
  liveRoute13("toolExt13");
  const поля = Object.entries(вход || {});
  const строки = поля.slice(0, 12).map(([k, v]) =>
    '<div class="extRow13"><span>' + esc(k) + '</span><code>' + esc(String(typeof v === "string" ? v : JSON.stringify(v))) + "</code></div>").join("");
  const имена = Object.keys(файлы || {});
  display8("Тул · " + т.title + " — внешний API",
    help8("Параметры ниже уйдут внешнему сервису за пределы ABOP. Проверьте их: нажатие «Передать» — согласие на эту передачу.")
    + "<b>Поля запроса</b>" + (строки || "<p class='details'>без параметров</p>")
    + (поля.length > 12 ? help8("…и ещё полей: " + (поля.length - 12)) : "")
    + (имена.length ? "<b>Файлы</b>" + имена.map((имя) => "<p class='details'>" + esc(имя) + "</p>").join("") : ""),
    primary("toolExtGo13", "Передать внешнему API") + out("close", "Отмена"));
}
async function liveToolPost13(т, вход, файлы, summary, chosen, box) {
  const t = c;
  notify12("Пускаю тул — песочница и распознавание могут занять десятки секунд");
  const р = await api(M + "/abop-tools/run", {
    method: "POST",
    // external_confirmed — только для внешнего тула и только после согласия (тул.внешний ⇒
    // кнопка «Передать» уже была); внутренние тулы поля не несут
    body: JSON.stringify(Object.assign({ тул: т.id, вход },
      т.внешний ? { external_confirmed: true } : {},
      Object.keys(файлы).length ? { файлы } : {})),
  }).catch((e) => e);
  if (box) delete box.dataset.busy;
  // устаревание: нить сменилась, модалку закрыли или форму перерисовали (внешний путь — без box:
  // страничкой согласия форма уже заменена, её свежесть проверять нечем)
  if (t !== c || !modal.open || (box && box !== id("toolFiles13"))) return;
  if (р instanceof Error || !р || р["ok"] === false) return warn(р?.message || р?.ошибка || "Не удалось выполнить расчёт");
  liveRoute13("toolGo13");
  const арты = р["артефакты"] || [];
  const потеряны = р["потеряны"] || [];
  // png_base64 (QR тира 2) — картинкой, а не простынёй base64 в JSON-выводе
  const рез = р["результат"];
  const словарь = !!рез && typeof рез === "object" && !Array.isArray(рез);
  const png = словарь ? qrImg13(рез["png_base64"]) : "";
  const показ = словарь ? { ...рез } : рез;
  if (словарь && "png_base64" in рез) delete показ["png_base64"];
  display8("Тул · " + т.title + " — результат",
    (summary ? help8("Исходный файл: " + chosen[0].name + (арты.length ? "" : " · CSV недоступен, показано только превью")) : "")
    + (png ? '<div class="tlImg13">' + png + "</div>"
      : (словарь && рез["png_base64"] ? help8("QR не показан: данные не в формате base64-PNG") : ""))
    + "<pre class='v8box'>" + esc(JSON.stringify(показ ?? {}, null, 1).slice(0, 1600)) + "</pre>"
    + (арты.length ? "<b>Артефакты</b>" + арты.map((а) => entry("toolSave13:" + encodeURIComponent(а["id"]) + ":" + encodeURIComponent(String(а["имя"] || а["id"])),
      String(а["имя"] || а["id"]), а["размер"] != null ? (+а["размер"] < 1024 ? +а["размер"] + " Б" : Math.round(+а["размер"] / 1024) + " КБ") + " · в «Загрузки»" : "в «Загрузки»", "download")).join("") : "")
    + (потеряны.length ? help8("Потеряны (превысили кап песочницы): " + потеряны.join(", ")) : ""),
    out("close", "Закрыть"));
}
// Артефакт → «Загрузки». Десктоп пишет файл сайдкар; веб-релей папки пользователя не знает
// (/save → 501) — там качаем байты браузером (GET /abop-artifact/{id} отдает файл платформы).
async function liveToolSave13(art, имя = "") {
  const р = await api(M + "/abop-artifact/" + encodeURIComponent(art) + "/save").catch((e) => e);
  if (!(р instanceof Error) && р && р["ok"] !== false) return notify12("Артефакт в «Загрузках»: " + р["path"]);
  const имяФ = await webDownload13(M + "/abop-artifact/" + encodeURIComponent(art), имя);
  if (!имяФ) return warn("Не сохранилось: " + (р.message || (р && р["error"]) || "сеть"));
  notify12("Скачано: " + имяФ);
}
// Файл платформы → «Загрузки» браузером: тот же Bearer, имя — из Content-Disposition.
// Возвращает имя файла или null (ссылка сгорела / сеть).
async function webDownload13(url, имя = "") {
  const h = {};
  if (WEB) { const { a } = tok13(); if (a) h.Authorization = "Bearer " + a; }
  const r = await fetch(API + url, { headers: h }).catch(() => null);
  if (!r || !r.ok) return null;
  const cd = (r.headers.get("content-disposition") || "").match(/filename\*?=(?:UTF-8'')?"?([^";]+)"?/i);
  const имяФ = имя || (cd && decodeURIComponent(cd[1])) || url.split("/").pop();
  const u = URL.createObjectURL(await r.blob());
  const a = document.createElement("a");
  a.href = u; a.download = имяФ; document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(u), 5000);
  return имяФ;
}

// ── «Итоги дня»: живой композит вместо демо-групп «за сеанс» ─────────────────────────────────────
// Очередь решений, сегодняшние прогоны и расход за сутки — то, что реально случилось у человека.
function liveDay13() {
  liveRoute13("v13:day");
  const сегодня = new Date().toDateString();
  const реш = liveQueue || [];
  const прог = (liveRuns || []).filter((m) => new Date(m.created).toDateString() === сегодня);
  const факт = Math.round((spend && spend["всего_руб"]) || 0);
  const но = (id) => { const ч = String(id).split("-"); return ч.length > 2 ? ч.at(-1) : ч[0]; };
  display8("Итоги дня",
    row10(tag("живое · за сегодня") + sp + tag("решений · " + реш.length))
    + box10("Ждут решения · " + реш.length,
      реш.slice(0, 8).map((з) => log13("open13:" + з.id, з.title || з.channel || "решение",
        (з.to_addr || "адресат не указан") + (з["не_отправлено"] === false ? " · отправлено" : ""), "gold13")).join("")
      || empty("Сегодня тихо — очередь пуста."))
    + box10("Прогоны · " + прог.length,
      прог.slice(0, 8).map((m) => log13("detail:" + m.id, m.title, "№" + но(m.id) + " · " + m.aid,
        m.runState === "clean" ? "green13" : "gold13")).join("")
      || empty("Прогонов сегодня не было."))
    + box10("Расход за сутки",
      help8(spend ? "₽ " + факт + " по вашим прогонам, из них в облако — ₽ " + Math.round(spend["уход_руб"] || 0)
        : "данных о расходе нет — сайдкар не ответил")),
    out("go:decisions", "Очередь решений", "decisions") + out("close", "Закрыть"));
}

// ── обновления десктопа (мост Electron window.ape): check/state/install ─────────────────────────
const liveUpd13 = { ready: false };    // для «on» на кнопке шапки
async function liveUpdateRun13() {
  const up = window.ape && window.ape.updater;
  if (!up) { notify12("Обновления проверяет приложение — в браузере ручки нет"); return; }
  notify12("Проверяю обновления…");
  try { await up.check(); } catch (e) { /* состояние скажет само */ }
  let st = null;
  for (let i = 0; i < 10; i++) {              // проверка асинхронная — ждём вердикт, до ~8 с
    await new Promise((ok) => setTimeout(ok, 800));
    st = await up.state().catch(() => null);
    if (!st || (st.state && st.state !== "checking")) break;
  }
  liveUpd13.ready = !!(st && (st.state === "ready" || st.state === "manual"));
  patchHeader13();
  liveUpdateShow13(st);
}
function liveUpdateShow13(st) {
  liveRoute13("update13");
  const s = (st && st.state) || "";
  const время = st && st.проверено ? new Date(st.проверено).toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" }) : "";
  const текст = !st ? "Состояние недоступно — мост обновлений не ответил."
    : st.поддержано === false ? "Автообновление в этой сборке не поддержано — ставьте установщик вручную."
    : {
      "": "Проверка не дошла — попробуйте ещё раз через минуту.",
      checking: "Проверка ещё идёт — откройте экран снова.",
      none: "У вас последняя версия.",
      available: "Вышло обновление — скачиваю в фоне, кнопка оживёт, когда будет готово.",
      ready: "Обновление скачано и готово к установке.",
      manual: "Вышла новая версия — на macOS ставится вручную (откроется ссылка на загрузку).",
      error: "Проверка не удалась: " + ((st && st.ошибка) || "причина неизвестна"),
    }[s] || "Состояние: " + s;
  display8("Обновление десктопа",
    "<b>" + esc(текст) + "</b>"
    + (st && st.version ? "<p>Новая версия: " + esc(String(st.version)) + "</p>" : "")
    + (st && st.версия ? "<p>Установлена: " + esc(String(st.версия)) + "</p>" : "")
    + (время ? help8("Последняя проверка: сегодня в " + время + (st.канал ? " · канал " + st.канал : "")) : ""),
    (s === "ready" ? primary("updateGo13", "Установить и перезапустить") : "")
    + (s === "manual" ? primary("updateDl13", "Открыть загрузку") : "")
    + out("close", "Закрыть"));
}
async function liveUpdateInstall13() {
  const up = window.ape && window.ape.updater;
  if (!up) return;
  notify12("Ставлю обновление — приложение перезапустится");
  document.querySelector("#dlg")?.close();
  try { await up.install(); } catch (e) { warn("Не удалось поставить: " + (e && e.message || e)); }
}
async function liveUpdateOpen13() {
  const up = window.ape && window.ape.updater;
  if (up) { try { await up.download(); } catch (e) { /* ссылку скажет состояние */ } }
  document.querySelector("#dlg")?.close();
}

// ── обновление интерфейса без перезапуска (путь А) ─────────────────────────────────────────────
// Бандл UI приезжает с сервера, но сайдкар тянет его только при старте, а окно живёт неделями —
// правки до человека не доезжали. Спрашиваем версию (первая проверка ~20 с, далее раз в 10 минут
// и при возврате на окно); разошлась — молча подтягиваем бандл в кэш и ПРЕДЛАГАЕМ перезагрузку:
// в чате может лежать набранный текст, молча ронять окно нельзя. Прежний опрос жил в старом
// слое app.js (в резерве) — в живую оболочку v11.3 не переехал, вернули.
let liveUiVer13 = "";
let liveUiAsked13 = "";
let liveUiDirty13 = false;      // версии разошлись — чип в шапке держит patchHeader13
// Предложение обновления — ТОСТ + чип в шапке, не модалка: самопроизвольный display8
// перехватывал фокус и съедал первый клик человека (жалоба 15.12 «съедание первого клика»).
async function liveUiCheck13() {
  let с = null;
  try { с = await api("/api/ui/version"); } catch { return; }   // офлайн — состояние, не ошибка
  const кэш = String((с && с["кэш"]) || ""), сервер = String((с && с["сервер"]) || "");
  if (кэш) liveUiVer13 = кэш;
  if (!сервер || !кэш || сервер === кэш) {
    liveUiDirty13 = false;                                  // окно уже актуально — чип не нужен
    patchHeader13();
    return;
  }
  try { await api("/api/ui/sync", { method: "POST", body: "{}" }); } catch { /* предложим как есть */ }
  if (сервер !== liveUiAsked13) {                            // тост — один раз на версию
    liveUiAsked13 = сервер;
    flash13("uiReload13", "Интерфейс обновился", "Перезагрузить окно — правки уже на сервере", "blue13");
  }
  liveUiDirty13 = true;                                      // чип вставит/подержит patchHeader13
  patchHeader13();
}
// Перезагрузка с обновлением HTTP-кэша окна: Chromium может отдавать старые boot/wire
// по эвристике свежести — тогда «обновление пришло, но ничего не изменилось». fetch с
// cache:'reload' проходит мимо кэша и затирает его записи свежими файлами сайдкара.
async function liveUiReload13() {
  notify12("Обновляю окно…");
  await Promise.all(["/ui/", "/ui/core/v113.css", "/ui/core/vendor/pdf.js", "/ui/core/boot113.js", "/ui/core/wire113.js"]
    .map((p) => fetch(p, { cache: "reload" }).catch(() => {})));
  location.reload();
}

// ── извещения: единая логика «когда извещать» — десктоп и тонкий клиент ─────────────────────────
// Повод один (новые решения в очереди, завершённый прогон), а канал — по месту: в приложении
// уведомление ОС и трей через window.ape.os, в браузере — аналоги без разрешений и HTTPS:
// звук (Web Audio), число на favicon и в заголовке вкладки, мигание до возврата на вкладку.
// Тост flash13 — общий для обоих. Не чаще раза в минуту: очередь может пополняться пачкой.
const ЗВУК_КЛЮЧ13 = "abop113.sound";
const liveTab13 = { n: 0, mint13: false, blink: false, on: false, timer: null };
const liveSound13 = { ctx: null };
let liveNotifyAt13 = 0;
function звукВкл13() { return ls13(ЗВУК_КЛЮЧ13, true) !== false; }
function звукПодготовить13() {
  if (!звукВкл13()) return null;
  try {
    const К = window.AudioContext || window.webkitAudioContext;
    if (!К) return null;
    if (!liveSound13.ctx) liveSound13.ctx = new К();
    if (liveSound13.ctx.state === "suspended") void liveSound13.ctx.resume();
    return liveSound13.ctx;
  } catch { return null; }
}
// Короткий двухтональный сигнал (осциллятор, без файла). Молчит, пока браузер не разрешил
// звук жестом человека: контекст создаётся/будится на первом клике или клавише.
function звукСигнал13() {
  const к = звукПодготовить13();
  if (!к || к.state !== "running") return;
  try {
    const т0 = к.currentTime + 0.01;
    for (const [частота, сдвиг] of [[880, 0], [1175, 0.12]]) {
      const о = к.createOscillator(), у = к.createGain();
      о.type = "sine"; о.frequency.value = частота;
      у.gain.setValueAtTime(0.0001, т0 + сдвиг);
      у.gain.exponentialRampToValueAtTime(0.16, т0 + сдвиг + 0.02);
      у.gain.exponentialRampToValueAtTime(0.0001, т0 + сдвиг + 0.11);
      о.connect(у); у.connect(к.destination);
      о.start(т0 + сдвиг); о.stop(т0 + сдвиг + 0.13);
    }
  } catch { /* звук — необязательное украшение */ }
}
const звукЖест13 = () => { звукПодготовить13(); };
document.addEventListener("pointerdown", звукЖест13, { once: true, capture: true });
document.addEventListener("keydown", звукЖест13, { once: true, capture: true });
// favicon: число ожидающих решений — фиолетовый кружок (как трей Electron), готовый прогон —
// мятная точка; без событий — нейтральный значок «A»
function favicon13() {
  let link = document.querySelector('link[rel="icon"]');
  if (!link) { link = document.createElement("link"); link.rel = "icon"; document.head.appendChild(link); }
  const n = liveTab13.n, mint = liveTab13.mint13 && n === 0;
  const фон = n > 0 ? "#7c5cff" : mint ? "#34d399" : "";
  const svg = фон
    ? '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><circle cx="16" cy="16" r="16" fill="' + фон + '"/>'
      + (n > 0
        ? '<text x="16" y="22" font-family="Arial,Helvetica,sans-serif" font-size="' + (n > 99 ? 11 : 15) + '" font-weight="700" fill="#ffffff" text-anchor="middle">' + (n > 99 ? "99+" : n) + "</text>"
        : '<circle cx="16" cy="16" r="5" fill="#ffffff"/>') + "</svg>"
    : '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect x="2" y="2" width="28" height="28" rx="7" fill="#15171c"/><text x="16" y="22" font-family="Arial,Helvetica,sans-serif" font-size="14" font-weight="700" fill="#ffffff" text-anchor="middle">A</text></svg>';
  link.href = "data:image/svg+xml," + encodeURIComponent(svg);
}
function заголовок13() {
  const n = liveTab13.n;
  if (liveTab13.blink && (n > 0 || liveTab13.mint13)) {
    liveTab13.on = !liveTab13.on;
    document.title = (liveTab13.on ? "● " : "") + (n > 0 ? "(" + n + ") ABOP" : "ABOP");
  } else document.title = n > 0 ? "(" + n + ") ABOP" : "ABOP Desktop";
}
function мигать13() {
  if (liveTab13.timer || (!liveTab13.n && !liveTab13.mint13)) return;
  liveTab13.blink = true; liveTab13.on = false;
  заголовок13();
  liveTab13.timer = setInterval(заголовок13, 900);
}
function стопМигать13() {
  if (liveTab13.timer) { clearInterval(liveTab13.timer); liveTab13.timer = null; }
  liveTab13.blink = false; liveTab13.on = false;
  liveTab13.mint13 = false;
  заголовок13(); favicon13();
}
window.addEventListener("focus", стопМигать13);
document.addEventListener("visibilitychange", () => { if (!document.hidden && document.hasFocus()) стопМигать13(); });
function известить13(вид, заголовок, тело, куда, тон) {
  flash13(куда, заголовок, тело, тон);
  const сейчас = Date.now();
  if (сейчас - liveNotifyAt13 < 60000) return;       // антидубль 60 с
  liveNotifyAt13 = сейчас;
  if (вид === "решение") { liveTab13.n = liveCount || 0; заголовок13(); }
  else liveTab13.mint13 = true;
  favicon13();
  if (document.hidden || !document.hasFocus()) мигать13();
  звукСигнал13();
  const ос = window.ape && window.ape.os;
  try { if (ос && typeof ос.notify === "function") void ос.notify({ title: заголовок, body: тело, куда: куда }); } catch { /* не electron */ }
  try {
    // браузер: только если человек уже разрешил уведомления (HTTPS) — без спроса не просим
    if (!ос && typeof Notification !== "undefined" && Notification.permission === "granted" && !document.hasFocus()) {
      const n = new Notification(заголовок, { body: тело, tag: "abop-" + вид });
      n.onclick = () => { window.focus(); try { act(куда); } catch { /* раздел не найден */ } n.close(); };
    }
  } catch { /* HTTP или нет Notification — молчим */ }
}

// ── уведомления, слои 2–3: Notification API и Web Push (HTTPS-домен, 20.12) ────────────────────
// Слой 1 (звук, favicon, заголовок) живёт и на http; слой 2 добавляет всплывающее уведомление ОС
// по разрешению браузера; слой 3 — push через service worker /desktop-ui/sw.js: приходит, даже
// когда вкладка закрыта. Push — только в браузере по HTTPS (WEB): в Electron уведомления идут
// через window.ape.os. Подписка — на устройство; выключение снимает её и на сервере.
const push13 = { supported: false, sw: null, key: "", enabled: false, mine: 0, perm: "default",
  слушатель: false };
function pushБайты13(текст) {
  const п = String(текст || "").replace(/-/g, "+").replace(/_/g, "/");
  const s = atob(п + "=".repeat((4 - (п.length % 4)) % 4));
  const б = new Uint8Array(s.length);
  for (let i = 0; i < s.length; i++) б[i] = s.charCodeAt(i);
  return б;
}
function pushПоддержан13() {
  return WEB && window.isSecureContext && typeof Notification !== "undefined"
    && "serviceWorker" in navigator && "PushManager" in window;
}
function pushРазрешение13() {
  push13.perm = typeof Notification !== "undefined" ? Notification.permission : "unsupported";
  return push13.perm;
}
async function pushЗагрузить13() {
  pushРазрешение13();
  push13.supported = pushПоддержан13();
  if (!push13.supported || !ME || !ME.authed) { push13.mine = 0; return; }
  try {
    const с = await api("/api/me/push/key");
    push13.enabled = !!(с && с.enabled);
    push13.key = String((с && с.key) || "");
    push13.mine = +(с && с.subscriptions || 0);
  } catch { /* ручка недоступна — строка кабинета скажет «не настроено» */ }
}
async function pushSW13() {
  if (!push13.supported) return null;
  if (push13.sw) return push13.sw;
  try {
    push13.sw = await navigator.serviceWorker.register("/desktop-ui/sw.js", { scope: "/desktop-ui/" });
    return push13.sw;
  } catch (e) { console.warn("push: service worker не зарегистрирован", e); return null; }
}
async function pushОтправить13(подписка) {
  const j = подписка.toJSON();
  const keys = j.keys || {};
  await api("/api/me/push/subscription", { method: "POST", body: JSON.stringify({
    endpoint: j.endpoint, keys: { p256dh: keys.p256dh || "", auth: keys.auth || "" },
    ua: (navigator.userAgent || "").slice(0, 200) }) });
}
async function pushВключить13() {
  await pushЗагрузить13();
  if (!push13.supported) { notify12("Web Push не поддерживается: нужен браузер по HTTPS"); return; }
  if (!push13.enabled || !push13.key) { notify12("Web Push не настроен на сервере"); return; }
  let разреш = push13.perm;
  try { разреш = await Notification.requestPermission(); } catch { /* старый браузер */ }
  if (разреш !== "granted") {
    notify12("Без разрешения уведомлений push не включить"); pushРазрешение13();
    if (view === "cabinet") render("cabinet");
    return;
  }
  const рег = await pushSW13();
  if (!рег) { notify12("Не удалось подключить обработчик уведомлений"); return; }
  try {
    let п = await рег.pushManager.getSubscription();
    if (!п) п = await рег.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: pushБайты13(push13.key) });
    await pushОтправить13(п);
    await pushЗагрузить13();
    notify12("Уведомления на устройстве включены");
  } catch (e) { notify12("Не включилось: " + (e && e.message || "браузер отказал")); }
  if (view === "cabinet") render("cabinet");
}
async function pushВыключить13() {
  try {
    const рег = await pushSW13();
    const п = рег ? await рег.pushManager.getSubscription() : null;
    if (п) {
      const ep = п.endpoint;
      await п.unsubscribe().catch(() => {});
      await api("/api/me/push/subscription?endpoint=" + encodeURIComponent(ep), { method: "DELETE" }).catch(() => null);
    }
    await pushЗагрузить13();
    notify12("Уведомления на устройстве выключены");
  } catch (e) { notify12("Не выключилось: " + (e && e.message || "сеть")); }
  if (view === "cabinet") render("cabinet");
}
async function pushПроверить13() {
  try {
    const р = await api("/api/me/push/test", { method: "POST", body: "{}" });
    notify12("Тестовое уведомление: отправлено " + (+(р && р["отправлено"]) || 0)
      + (р && р["ошибок"] ? ", ошибок " + р["ошибок"] : ""));
  } catch (e) { notify12("Не отправилось: " + (e && e.message || "сеть")); }
}
function pushПереход13() {
  // клик по push-уведомлению при закрытом окне: sw.js открывает /desktop-ui/?go=<раздел>
  try {
    const п = new URLSearchParams(location.search);
    const ж = String(п.get("go") || "");
    if (!/^go:[a-z0-9_]+$/.test(ж)) return;
    п.delete("go");
    const ост = п.toString();
    history.replaceState(null, "", location.pathname + (ост ? "?" + ост : "") + location.hash);
    setTimeout(() => { try { act(ж); } catch { /* раздел не найден */ } }, 200);
  } catch { /* адрес не трогаем */ }
}
async function pushInit13() {
  pushРазрешение13();
  if (!pushПоддержан13()) return;
  try {
    if (!push13.слушатель) {
      push13.слушатель = true;
      // клик по push при открытом окне: sw.js шлёт abopGo — переходим в раздел
      navigator.serviceWorker.addEventListener("message", (e) => {
        const ж = e.data && e.data.abopGo;
        if (ж && /^go:[a-z0-9_]+$/.test(String(ж))) { try { act(String(ж)); } catch { /* раздел не найден */ } }
      });
    }
    await pushЗагрузить13();
    const рег = await pushSW13();
    const п = рег ? await рег.pushManager.getSubscription() : null;
    // браузер уже подписан, а сервер записи не знает (переустановка/чистка PG) — досылаем
    if (п && push13.mine === 0) { await pushОтправить13(п).catch(() => {}); await pushЗагрузить13(); }
  } catch (e) { console.warn("push: старт не удался", e); }
}

// ── панель «Сейчас»: очередь и прогоны приходят сами (раз в минуту) ─────────────────────────────
let livePollSeen13 = null;             // id очереди, уже показанных человеку
async function livePoll13() {
  if (!ME || !ME.authed || liveQueue == null) return;
  const было = livePollSeen13 || new Set((liveQueue || []).map((з) => String(з.id)));
  await loadQueue();
  const новые = (liveQueue || []).filter((з) => !было.has(String(з.id)));
  livePollSeen13 = new Set((liveQueue || []).map((з) => String(з.id)));
  if (новые.length) известить13("решение", "Нужны решения · +" + новые.length,
    (новые[0]["title"] || новые[0]["channel"] || "очередь пополнилась") + (новые.length > 1 ? " и ещё " + (новые.length - 1) : ""),
    "go:decisions", "gold13");
  await livePollRuns13();
}
// прогон завершился, пока вкладка была открыта: был в «Выполняется» — ушёл из очереди
const watchJobs13 = new Map();
let pollingJobs13 = false;
async function livePollRuns13() {
  if (pollingJobs13) return;
  pollingJobs13 = true;
  try {
    for (const j of liveRunsRunning) if (j.job_id) watchJobs13.set(String(j.job_id), j.agent_name || j.agent_id || "агент");
    if (!await loadRuns()) return;
    const active = new Set(liveRunsRunning.map(j => String(j.job_id)));
    for (const [id, name] of watchJobs13) {
      if (active.has(id)) continue;
      const job = await api("/api/modules/agents/jobs/" + encodeURIComponent(id)).catch(e => ({ok: false, missing: [403, 404].includes(e.status)}));
      if (!job || job.ok === false) {
        if (job?.missing) watchJobs13.delete(id);
        continue;
      }
      if (!["done", "failed", "cancelled"].includes(job.status)) continue;
      watchJobs13.delete(id);
      const ok = job.status === "done" && !job.error;
      const title = ok ? "Прогон завершён" : job.status === "cancelled" ? "Прогон отменён" : "Ошибка прогона";
      известить13("прогон", title + " · " + name, name, job.run_id ? "detail:" + job.run_id : "go:runs", ok ? "green13" : "gold13");
    }
  } finally { pollingJobs13 = false; }
}

// ── живые действия (перехват роутера мокапа) ────────────────────────────────────────────────────
const superAct = act;
let liveFocus13 = null;                 // элемент под ручкой: модалка вернёт ему фокус
let actSeq13 = 0;                       // тик действий человека: поздний async не затирает позднейшую навигацию
act = (key) => {
  actSeq13++;
  // источник — только ВНЕ #dlg: клики внутри модалки не затирают его, иначе
  // кнопка «Закрыть» (она умрёт вместе с вёрсткой) отменит возврат фокуса
  if (document.activeElement instanceof HTMLElement && !document.activeElement.closest("#dlg")) {
    liveFocus13 = document.activeElement;
  }
  if (liveAct(key)) return;
  return superAct(key);
};
modal.addEventListener("close", () => {
  if (liveFocus13 && liveFocus13.isConnected) { try { liveFocus13.focus({ preventScroll: true }); } catch (e) {} }
  try { patchSkillsChips13(); } catch (e) {}     // состав навыков могли поменять в закрывшейся модалке
  try { patchToolButton13(); } catch (e) {}      // инструменты разговора — могли включить в модалке
  modal.classList.remove("wide13");              // расширение «Расходов» — только этой модалке
});
// span[role=button] (булавка/звезда у чатов) теперь в таб-порядке (boot: tabindex=0) —
// Enter/Space жмут ту же ручку, что и клик
document.addEventListener("keydown", (e) => {
  if (e.key !== "Enter" && e.key !== " ") return;
  if (e.target.closest && e.target.closest("button,summary,a,input,textarea,select")) return;
  const el = e.target.closest && e.target.closest("[data-a]");
  if (!el) return;
  e.preventDefault();
  act(el.dataset.a);
});
function liveAct(key) {
  const [a, n, k] = key.split(":");
  if (a === "thread") { const i = +n; const t = threads[i]; if (t && liveIds.has(t)) { void openThread(i); return true; } }
  if (key === "send") { void liveSend(); return true; }
  if (key === "budget" && liveRuns) { liveBudget(); return true; }
  if (key === "sound13") {
    prefSave13(ЗВУК_КЛЮЧ13, !звукВкл13());
    if (звукВкл13()) { звукПодготовить13(); setTimeout(звукСигнал13, 120); }   // включили — пример сигнала
    notify12(звукВкл13() ? "Звук уведомлений включён" : "Звук уведомлений выключен");
    if (view === "cabinet") render("cabinet");
    return true;
  }
  if (key === "notif13") {
    if (typeof Notification === "undefined") { notify12("Браузер не поддерживает уведомления"); return true; }
    if (Notification.permission === "granted") { notify12("Уведомления браузера уже разрешены"); return true; }
    if (Notification.permission === "denied") {
      notify12("Уведомления запрещены в настройках браузера для этого сайта");
      return true;
    }
    void Notification.requestPermission().then((р) => {
      pushРазрешение13();
      notify12(р === "granted" ? "Уведомления браузера разрешены" : "Разрешение не выдано");
      if (view === "cabinet") render("cabinet");
    });
    return true;
  }
  if (key === "push13") { void (push13.mine > 0 ? pushВыключить13() : pushВключить13()); return true; }
  if (key === "pushtest13") { void pushПроверить13(); return true; }
  if (key.startsWith("bdays13:")) { liveSpendDays13 = Math.max(1, Math.min(30, +key.split(":")[1] || 7)); liveBudget(); return true; }
  if (key === "bmetric13:tok" || key === "bmetric13:rub") { liveSpendMetric13 = key.slice(10); liveBudget(); return true; }
  if (key === "csv13" && liveRuns) {
    const строки = [["id", "агент", "дата", "стоимость, ₽", "итог"]]
      .concat(liveRuns.map((m) => [m.id, m.aid, m.created, m.cost,
        m.runState === "partial" ? "замечания" : m.runState === "clean" ? "проверено" : "без проверки"]));
    const csv = "﻿" + строки.map((r) => r.map((v) => '"' + String(v).replaceAll('"', '""') + '"').join(";")).join("\n");
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" }));
    a.download = "abop-прогоны.csv";
    a.click();
    URL.revokeObjectURL(a.href);
    return true;
  }
  if (liveQueue && (a === "yes13" || a === "draft13")) {
    const з = liveQueue.find((x) => String(x.id) === n);
    if (з) { void liveDecide(з, a === "yes13" ? "approve" : "draft"); return true; }
  }
  if (liveQueue && a === "open13") {
    const з = liveQueue.find((x) => String(x.id) === n);
    if (з) { void liveOpenItem(з); return true; }
  }
  if (a === "schedInfo" && liveSchedules && liveSchedules[+n]) { liveSchedCard13(+n); return true; }
  // Меню исполнителя: живое (по семьям, с сбросом контекста), пока A живая
  if (a === "pick" && WEB && !liveAgents13) {
    notify12("Каталог исполнителей пока недоступен. Попробуйте позже или обновите страницу.");
    return true;
  }
  if (a === "pick" && liveAgents13) { livePick13(); return true; }
  if (a === "use" && liveAgents13 && n === "-1") {
    // «Спросить без агента» (слово владельца 14.12: «нужен чистый ллм вызов»):
    // Ассистент без контекста — клиента, периода, источников
    c.team = false; c.agent = 0; c.org = liveNoOrg13; c.per = liveAnyPer13;
    c.src = []; c.manual = false;
    notify12("Без агента и контекста — чистый ответ модели");
    focusChat();
    return true;
  }
  if (a === "use" && liveAgents13 && (A[+n] && A[+n].length > 6)) {
    choose(+n);                     // мокаповский choose: c.agent, источники, фокус в поле
    return true;                    // (демо-RBAC available111 живых агентов не судит)
  }
  // карточки «Быстрый старт» лендинга и «Использовать пример» карточки агента: демо
  // подставляло готовый текст, у живых агентов примера нет — выбираем исполнителя
  if (a === "fav" && liveAIds13[+n] != null) {
    // ★ каталога живых агентов: тогл по agent_id, живёт в localStorage; индексный
    // fav мокапа обновляем для вёрстки и фильтра «Избранные»
    const id = liveAIds13[+n];
    if (liveAStars13.has(id)) { liveAStars13.delete(id); fav.delete(+n); }
    else { liveAStars13.add(id); fav.add(+n); }
    prefSave13("abop113.astars", [...liveAStars13]);
    cards();
    return true;
  }
  if ((a === "scenario111" || a === "start") && liveAgents13 && A[+n] && +n > 0) {
    choose(+n);
    notify12("Исполнитель «" + A[+n][0] + "» — напишите поручение");
    return true;
  }
  if (a === "teamLive13") {
    // супервайзер отдела — живая задача: POST /departments/{fid}/tasks (слово владельца 14.12)
    c.dept = +n;
    if (c.team) { c.team = false; c.agent = -1; }
    liveDeptTask13();
    return true;
  }
  if (key === "auto13") {
    c.team = false; c.agent = -1; c.org = liveNoOrg13; c.per = liveAnyPer13;
    c.src = []; c.manual = false;
    focusChat();
    return true;
  }
  if (a === "apRun13" && n) { void livePickRun13(n, k); return true; }
  if (a === "apClose13" && n) {
    const з = liveMsg13(n);
    if (з && з.m.pick13) {
      livePickNoteЗакрыть13(з.m, з.t);
      з.m.pick13 = Object.assign({}, з.m.pick13, { закрыта: true });
      if (view === "chat") render("chat");
    }
    return true;
  }
  if (a === "apChat13" && n) { void livePickChat13(n); return true; }
  if (a === "apBuild13" && n) { void livePickBuild13(n); return true; }
  if (a === "apDraft13" && n) {
    const з = liveMsg13(n);
    if (з && з.m.pick13) { c.draft = String(з.m.pick13.текст || "") + " "; focusChat(); if (view === "chat") render("chat"); }
    return true;
  }
  if (a === "apSkill13" && n) {
    const з = liveMsg13(n); const p = з && з.m.pick13;
    const sid = p && (p.кандидаты || [])[+k];
    if (sid) {
      з.m.pick13 = { вид: "build", текст: p.текст || "", навыки: [String(sid)], форма: "",
        редактор: "", пробелы: [], рядом_агент: {}, почему: ["выбрано человеком из предложенных кандидатов"] };
      livePickNoteОбновить13(з.m, з.t);
      if (view === "chat") render("chat");
    }
    return true;
  }
  if (key === "ctxReset13") {
    Object.assign(c, { team: false, agent: -1, org: liveNoOrg13, per: liveAnyPer13, src: [], manual: false, basis: null, project: null });
    notify12("Контекст сброшен: исполнитель, клиент, период, источники");
    if (view === "chat") render("chat");
    // из меню «Исполнителя» — переоткрываем меню (показать сброшенное состояние);
    // из тулбара композера — меню не открываем: сброс и так виден в строке контекста
    if (!(origin12 && origin12.closest(".compose"))) livePick13();
    return true;
  }
  // ── вложения: скрепка и снятие чипа (файл уходит из контекста диалога на сервере) ──
  if (a === "file" && ME && ME.authed) { liveAttachPick13(); return true; }
  if (a === "retryFiles13") { if (!preparing13.has(c)) void flushFiles13(c); return true; }
  if (a === "rm") {
    const t = c, item = t.attachments13?.[+n];
    if (!item) return false;
    if (!t.uploading13 && !preparing13.has(t)) void removeFile13(t, item);
    return true;
  }
  // ── остановка живого прогона: подтверждение рисует мокап, отмену задания делаем мы ──
  if (a === "stopSure" && liveJob13.has(+n)) {
    const job = liveJob13.get(+n);
    liveJob13.delete(+n);
    void api(M + "/threads/" + job.thread_id + "/run-job/" + encodeURIComponent(job.job_id) + "/cancel", { method: "POST" }).catch(() => {});
    const m = all().find((x) => x.id === +n);
    if (m) m.status = "stopped";
    notify12("Прогон отменён на сервере");
    if (view === "chat") render("chat");
    return true;
  }
  // «Завершить демо» мокапа на живом прогоне = закрыть ожидание: задание живёт на сервере,
  // карточка доедет в историю при следующем открытии чата (catchup)
  if (a === "finish" && liveJob13.has(+n)) {
    liveJob13.delete(+n);
    const m = all().find((x) => x.id === +n);
    if (m) { m.status = "done"; m.answer = "Ожидание закрыто — прогон продолжается на сервере, карточка приедет в чат."; }
    notify12("Ожидание закрыто · результат доедет в чат");
    if (view === "chat") render("chat");
    return true;
  }
  // ── ручки карточки живого прогона в чате (id сообщения → прогон) ──
  if (["oddcOpen", "oddcPick", "oddcSave", "oddcSkip", "oddcBack"].includes(a)) {
    void reviewAction13(c.messages.find(m => m.id === +n && m.oddcReview), a, +k);
    return true;
  }
  if (liveMsgRun13.has(+n)) {
    if (a === "detail" || a === "result") { void liveRunCard(liveMsgRun13.get(+n).run_id); return true; }
    if (a === "export") { void livePdf13(liveMsgRun13.get(+n).run_id); return true; }
    if (a === "schedule") { liveSchedInfo13 = liveMsgRun13.get(+n); liveSchedule13(); return true; }
    if (a === "more12") {
      const инфо = liveMsgRun13.get(+n);
      display8("Действия с результатом",
        entry("retry:" + n, "Повторить", "Тот же агент · без кэша, свежие данные", "repeat")
        + entry("schedule:" + n, "Сделать регулярным", "Крон-запуск на сервере ABOP", "clock")
        + entry("export:" + n, "Скачать отчёт PDF", "Файл в «Загрузки»", "download")
        + entry("saveTpl13:" + n, "Сохранить шаблон", "Поручение — в «Шаблоны» этого браузера", "doc")
        + entry("lstar13:" + инфо.run_id, liveStars13.has(String(инфо.run_id)) ? "Убрать из избранного" : "В избранное",
          "Вкладка «Избранное» в «Результатах»", "doc")
        + entry("handover13:" + инфо.run_id, "Передать агенту", "Черновик поручения в чате", "agents")
        + entry("bRun13:" + инфо.run_id, "На доску отдела", "По одному факту на навык прогона", "board")
        + entry("kbMsg13:" + n, "Сохранить в личное", "Текст вывода — в личную базу", "doc")
        + entry("linkProject13:" + инфо.run_id, "В проект",
          liveProj13.r[String(инфо.run_id)] != null ? projectNames[liveProj13.r[String(инфо.run_id)]] || "проект" : "Выберите проект")
        + entry("result:" + n, "Карточка прогона", "Находки, деньги, токены"),
        out("close", "Закрыть"));
      return true;
    }
    if (a === "retry") {                        // повтор: новое поручение тому же агенту, без кэша
      const m = all().find((x) => x.id === +n);
      const info = liveMsgRun13.get(+n);
      if (!m || !info) return false;
      c.messages.push({ id: ++_seq, i: Math.max(aIndexOf(info.agent_name || info.agent_id), 0), org: m.org, per: m.per,
        src: [...(m.src || [])], files: [], model: 0, q: m.q, answer: "", status: "running", team: false,
        dept: dept, stage: 0, title: ("Повтор · " + m.q).slice(0, 55), cost: 0 });
      const nm = c.messages.at(-1);
      render("chat");
      void liveRun13(nm, c, { agent_id: info.agent_id, context: m.q, no_cache: true });
      return true;
    }
  }
  if (key === "schedGo13" && liveSchedInfo13) { void liveSchedGo13(); return true; }
  if (key === "lastReport") { modal.close(); liveLastReport13(); return true; }
  if (a === "pdf13") { void livePdf13(n); return true; }   // был key==="pdf13": ключ с идом (pdf13:run-…) не матчился — кнопка молчала
  if (a === "runsLive13") { void loadRuns().then(() => render(view)); return true; }   // клик по бегущей строке — свежие статусы
  if (a === "runCancel13") { void liveRunCancel13(n); return true; }
  // ── личные списки: звезда, «Передать агенту», шаблоны, проекты ──
  if (a === "lstar13") {
    const k = String(n); const был = liveStars13.has(k);
    if (был) liveStars13.delete(k); else liveStars13.add(k);
    prefSave13("abop113.stars", [...liveStars13]);
    document.querySelector("#dlg")?.close();
    notify12(был ? "Убрано из избранного" : "В избранном — вкладка «Избранное» в «Результатах»");
    if (view === "results") render("results");
    return true;
  }
  if (a === "handover13") { liveHandover13(String(n)); return true; }
  if (a === "pass13") {                          // выбран агент — черновик поручения в композере
    const [rid, jj] = String(n).split(":"); const j = +jj;
    if (liveAIds13[j] == null) return false;
    document.querySelector("#dlg")?.close();
    c.team = false; c.agent = j; c.manual = true;
    c.draft = "Проверь результат №" + String(rid).split("-").at(-1) + " и предложи следующий шаг.";
    c.handoverRun13 = String(rid);       // результат этого прогона поедет второму агенту контекстом
    focusChat();
    notify12("Результат прогона уйдёт агенту вместе с этим поручением — отправьте черновик");
    return true;
  }
  if (a === "saveTpl13") {
    const m = all().find((x) => x.id === +n); const инфо = liveMsgRun13.get(+n);
    if (!m || !инфо) return false;
    if (!liveTpl13.some((r) => r.q === m.q)) {
      liveTpl13.push({ q: m.q, ag: инфо.agent_id, an: инфо.agent_name || "" });
      prefSave13("abop113.tpl", liveTpl13);
    }
    document.querySelector("#dlg")?.close();
    notify12("Шаблон сохранён — «Возможности чата → Шаблоны»");
    return true;
  }
  if (a === "templates" && liveAgents13) { liveTemplates13(); return true; }
  if (a === "tpl13") {                           // шаблон → черновик с тем же живым исполнителем
    const r = liveTpl13[+n]; if (!r) return false;
    let j = liveAIds13.indexOf(r.ag); if (j < 0) j = aIndexOf(r.an);
    document.querySelector("#dlg")?.close();
    c.team = false; c.agent = j; c.manual = true; c.draft = r.q;
    focusChat();
    return true;
  }
  if (a === "projectPick" && liveIds.has(c)) { liveProjectPick13("c"); return true; }
  if (a === "linkProject13") { liveProjectPick13(String(n)); return true; }
  if (a === "saveProject" && liveAgents13) {     // форма мокапа, имя — в личный список
    const т = String((document.querySelector("#pt") || {}).value || "").trim();
    if (!т || projectNames.includes(т)) { notify12("Введите уникальное название."); return true; }
    const п = projectNames.push(т) - 1;
    liveProj13.list = [...projectNames]; prefSave13("abop113.projects", liveProj13);
    document.querySelector("#dlg")?.close();
    const безЦели = !n || n === "0";             // «0» — мокаповский id пустой цели
    if (безЦели && view === "projects") render("projects");
    else if (безЦели) notify12("Проект «" + т + "» создан");
    else act("assignP13:" + п + ":" + n);
    return true;
  }
  if (a === "assignP13") {
    const [x, цель] = String(n).split(":"); const п = +x;
    if (цель === "c") {
      if (!liveIds.has(c)) return false;
      liveProj13.t[liveIds.get(c)] = п;
    } else liveProj13.r[цель] = п;
    prefSave13("abop113.projects", liveProj13);
    document.querySelector("#dlg")?.close();
    notify12((цель === "c" ? "Диалог" : "Результат") + " в проекте «" + (projectNames[п] || "проект") + "»");
    return true;
  }
  if (a === "project" && liveRuns) { liveProject13(+n); return true; }
  if (a === "projectChat13") {                   // новый чат проекта: нить родится с первым поручением
    liveAct("new");
    c.projectDraft13 = +n;
    document.querySelector("#dlg")?.close();
    focusChat();
    notify12("Новый чат проекта «" + (projectNames[+n] || "проект") + "» — напишите поручение");
    return true;
  }
  // ── треды: переименование и удаление в панели «Все чаты» ──
  if (a === "renCh" && threads[+n] && liveIds.has(threads[+n])) { liveRenameModal13(+n); return true; }
  if (a === "autotitle13" && threads[+n] && liveIds.has(threads[+n])) { void liveAutotitle13(+n); return true; }
  if (a === "renSave13" && threads[+n] && liveIds.has(threads[+n])) { void liveRename13(+n); return true; }
  if (a === "delCh") {
    const t = threads[+n];
    if (!t) return true;
    deleteTarget13 = t;
    display8("Удалить чат?", help8("«" + (t.title || "Новый чат") + "» и вся переписка будут удалены безвозвратно."),
      b("delSure13", "Удалить", "close", "warnBtn13") + out("close", "Отмена"));
    return true;
  }
  if (a === "delSure13") {
    const t = deleteTarget13;
    if (t && threads.includes(t)) void liveDelete13(t);
    return true;
  }
  // звезда/булавка живого чата — личные, переживают перезагрузку (мокап держал их в памяти)
  if ((a === "starCh" || a === "pinCh") && threads[+n] && liveIds.has(threads[+n])) {
    const t = threads[+n]; const f = liveChFlags13[liveIds.get(t)] || (liveChFlags13[liveIds.get(t)] = {});
    if (a === "starCh") t.star = f.star = !f.star; else t.pin = f.pin = !f.pin;
    prefSave13("abop113.chflags", liveChFlags13);
    refreshChBlock13(); if (chOpen13) chRender13();
    return true;
  }
  // Клик «Чат» в рейле при открытой нити обязан открывать СТАРТОВУЮ страницу чата, а не
  // возвращать в переписку (жалоба 15.12). К нити возвращаются «Недавние чаты» и бар
  // «ПРОДОЛЖИТЬ РАБОТУ» — их клики идут мимо этой ветки.
  if (key === "go:chat" && ME && ME.authed && (c.messages.length || c.step || c.files.length)) {
    return liveAct("new");
  }
  // новый чат: чистый разговор с Ассистентом (без демо-команды и «подключённого» клиента),
  // черновик без нити и его неприкаянные файлы уходят вместе
  if ((a === "new" || a === "clear") && ME && ME.authed) {
    superAct(key);                        // мокап: черновик в threads + fresh()
    c.team = false; c.agent = -1; c.org = liveNoOrg13; c.per = liveAnyPer13;
    c.src = []; c.manual = false;
    return true;
  }
  if (a === "detail" && liveRuns && liveRuns.some((m) => String(m.id) === n)) {
    void liveRunCard(n);
    return true;
  }
  if (a === "result" && liveRuns && liveRuns.some((m) => String(m.id) === n)) {
    void liveRunCard(n);
    return true;
  }
  if (a === "findingRun09") { void liveRunCard(n); return true; }
  if (a === "origin13") { void liveOrigin(n); return true; }
  if (a === "findingInfo") { return true; }        // строка находки: расшифровки пока нет
  // Рабочее место (ADR-099): живой список мест вместо демо-трёх отделов мокапа; выбор —
  // личный, на сервере (переключение пересобирает оболочку на месте)
  if (key === "departments" && ME && ME.authed && МЕСТО13) { liveМеста13(); return true; }
  if (a === "место13" && МЕСТО13 && места13().some((м) => String(м.id) === n)) { void переключитьМесто13(String(n)); return true; }
  if (a === "deptSwitch" && ME && ME.authed) {
    // мокап сам переключит dept и перерисует; живые ИКА/задачи отдела грузим под новый отдел
    setTimeout(() => { void loadIka13(); void loadDeptTasks13(); }, 0);
    return false;
  }
  if (a === "fold") {
    // сворот рейла — выбор человека: сохраняем ПОСЛЕ мокаповского toggle (возвращает false,
    // мокап сам переключает body.closed), при старте применяем обратно
    setTimeout(() => { try { localStorage.setItem("abop113.railClosed", document.body.classList.contains("closed") ? "1" : "0"); } catch {} }, 0);
    return false;
  }
  // ── клиенты: реестр, карточка, перечитка, вкл/выкл, подключение (probe → save) ──
  if (key === "clients" && liveClients13) { liveClientsModal13(); return true; }
  if (a === "client13" && liveClients13 && liveClients13[+n]) { liveClientCard13(+n); return true; }
  if (a === "client" && liveClients13 && liveClients13[+n]) { liveClientCard13(+n); return true; }     // строки пульта отдела
  if (a === "clRef13" && liveClients13 && liveClients13[+n]) { void liveClientRefresh13(+n); return true; }
  if (a === "clState13" && liveClients13 && liveClients13[+n]) { void liveClientState13(+n); return true; }
  if (key === "addClient13") { liveClientAdd13(); return true; }
  if (a === "addClient" && liveClients13) { liveClientAdd13(); return true; }                          // демо-кнопка мокапа — живая форма
  if (key === "clProbe13") { void liveClientProbe13(); return true; }
  if (key === "clSave13") { void liveClientSave13(); return true; }
  if (a === "audit" && liveClients13) {                                                                // «Пересчитать» на пульте
    const j = liveClIdx13.get((liveClients13[+n] || {}).id);
    document.querySelector("#dlg")?.close();
    if (j != null) {
      c.org = j; c.per = liveAnyPer13; c.manual = true;
      superAct("new");
      notify12("Контекст: «" + orgs[j] + "» — выберите агента аудита и напишите поручение");
      livePick13();
    } else notify12("Клиент недоступен для прогонов");
    return true;
  }
  // ── ИКА и задачи отдела на пульте ──
  if (key === "stats13" && (liveIka13 || liveFindings13)) { liveStats13(); return true; }
  if (a === "metric" && liveFindings13 && ["fresh", "done", "active"].includes(String(n))) {
    const { fresh, done, active } = dayCounts();
    const список = { fresh, done, active }[String(n)];
    display8({ fresh: "Обнаружено сегодня", done: "Решено сегодня", active: "Открыто на конец дня" }[String(n)],
      help8((местоНазвание13() || deptNames[dept]) + " · живой реестр находок")
      + (список.map((x) => entry("issue:" + x.id, x.title, status111(x), "doc")).join("") || empty("В этой группе находок нет.")),
      out("go:decisions:1", "Реестр находок", "right"));
    return true;
  }
  if (a === "team" && ME && ME.authed) { liveDeptTask13(); return true; }                              // «Отдать отделу» в taskbox13
  if (key === "teamGo13") { void liveDeptTaskGo13(); return true; }
  if (a === "dtask13" && liveDeptTasks13 && liveDeptTasks13[+n]) { void liveDeptTaskCard13(+n); return true; }
  // ── находки: живая карточка и выгрузка, bulk — честное «в вебе» ──
  if (a === "find13" && liveFindings13) { liveFindingCard13(+n); return true; }
  // одиночная разметка находки из её карточки (markOne13:индекс:состояние)
  if (a === "markOne13" && liveFindings13) { void liveMarkOne13(+n, k || ""); return true; }
  if (a === "defer09" && liveFindings13) { liveDefer13(+n); return true; }
  if (a === "deferGo09" && liveFindings13) { void liveDeferGo13(+n); return true; }
  if (a === "verify09" && liveFindings13) { void liveVerify13(+n, modal.querySelector('button[data-a="verify09:' + n + '"]')); return true; }
  if (a === "findingHistory09" && liveFindings13) { void liveFindingHistory13(+n); return true; }
  if (a === "issue" && liveFind13Index.has(+n)) { liveFindingCard13(liveFind13Index.get(+n)); return true; }
  if (key === "bulkAll" && liveFindings13) {
    sel = new Set(findingRows09().filter(({ c }) => c.group_status).map(({ x }) => 1000 + x));
    render(view);
    return true;
  }
  if (key === "bulk" && liveFindings13) { liveBulk13(); return true; }
  if (key === "exportIssues" && liveFindings13) { liveExportIssues13(); return true; }
  // ── навыки чата ──
  if (key === "skills" && liveSkills13) { liveSkillsModal13(); return true; }
  if (a === "skill13" && liveSkills13 && liveSkills13[+n]) { void liveSkillToggle13(+n); return true; }
  if (a === "chipSkill13" && liveSkills13 && liveSkills13[+n]) { void liveSkillToggle13(+n, true); return true; }
  // ── инструменты разговора (кнопка «+инструмент» убрана 20.12 — дубль «Инструментов») ──
  if (a === "toolsChat13") { void liveToolPick13(); return true; }
  if (a === "toolOn13") { liveToolToggle13(+n); return true; }
  if (a === "chipTool13") { const ид = thrTools13()[+n]; if (ид != null) thrToolToggle13(ид); return true; }
  // ── сборка агента (живой author) ──
  if (key === "build" && liveSkills13) { liveBuild13(); return true; }
  if (key === "auth13") { void liveAuthor13(); return true; }
  // ── личная база знаний ──
  if (key === "knowledge111") { liveKbModal13(); return true; }
  if (a === "kb13" && liveKbDocs13[+n]) { liveKbCard13(+n); return true; }
  if (key === "kbAdd13") { liveKbAdd13(); return true; }
  if (key === "kbSave13") { void liveKbSave13(); return true; }
  if (key === "kbFile13") { liveKbFile13(); return true; }
  if (a === "kbDel13" && liveKbDocs13[+n]) { liveKbDelAsk13(+n); return true; }
  if (a === "kbMsg13") { void liveKbFromMsg13(+n); return true; }
  // регенерация: тот же вопрос уходит заново — новый ответ падает следующим сообщением
  if (a === "regen13") {
    const т = all().find((x) => x.id === +n);
    if (т && String(т.q || "").trim() && !c.messages.some((x) => x.status === "running" && x.q === т.q)) {
      c.draft = String(т.q);
      void liveSend();
    }
    return true;
  }
  // вопрос викториной: выбранный вариант уходит ответом текстом («Б) …») — букву разгадывать не нужно
  if (a === "columnCancel13") {
    const m = c.messages.at(-1);
    if (m?.column13 && m.id === +n && quizАктивен13(m)) {
      delete m.column13;
      m.answer = "Расчёт отменён до запуска. Вложения остались в чате.";
      render("chat");
    }
    return true;
  }
  if (a === "quiz13") {
    const т = c.messages.find((x) => x.id === +k);
    const вид = т && quiz13(т.answer);
    const в = вид && вид.варианты[+n];
    if (в && quizАктивен13(т)) {
      if ((c.draft || "").trim()) notify12("Поле ответа не пустое — отправьте свой текст или очистите поле");
      else if (т.column13) void columnReply13(т, c, +n);
      else if (т.intake13 && т.intake13 !== intake(c.attachments13 || [], "").key)
        notify12("Состав файлов изменился. Нажмите «Отправить» для новой проверки");
      else { c.draft = в.буква + ") " + в.текст; void liveSend(); }
    }
    return true;
  }
  if (a === "quizOwn13") {
    const поле = document.querySelector(".compose textarea");
    if (поле) поле.focus();
    return true;
  }
  if (a === "dlMsg13") { liveDlMsg13(+n); return true; }
  if (a === "fmtPick13") {
    liveFmt13 = n;
    document.querySelectorAll(".fmt13").forEach((e) => e.classList.toggle("on", e.dataset.a === "fmtPick13:" + n));
    return true;
  }
  if (key === "fmtGo13") { liveDlFmt13(); return true; }
  // ручка живого текста-без-прогона (plain13): копировать ответ в буфер
  if (a === "copyMsg13") {
    const т = all().find((x) => x.id === +n);
    const текст = т && String(т.answer || "");
    if (!текст) { notify12("Текста нет — нечего копировать"); return true; }
    try {
      void navigator.clipboard.writeText(текст);
      notify12("Ответ скопирован");
    } catch { warn("Не вышло скопировать — выделите текст мышью"); }
    return true;
  }
  if (a === "kbDelSure13" && liveKbDocs13[+n]) { void liveKbDel13(+n); return true; }
  // ── автоматизации: форма расписания, карточки, удаление, цепочки ──
  if (key === "newRule" && liveAgents13) { liveSchedForm13(); return true; }
  if (key === "newSched13") { liveSchedForm13(); return true; }
  if (key === "scGo13") { void liveSchedFormGo13(); return true; }
  if (a === "sched13" && liveSchedules && liveSchedules[+n]) { liveSchedCard13(+n); return true; }
  if (a === "schedDel13" && liveSchedules && liveSchedules[+n]) { liveSchedDelAsk13(+n); return true; }
  if (a === "schedDelSure13" && liveSchedules && liveSchedules[+n]) { void liveSchedDel13(+n); return true; }
  if (a === "pipe13" && livePipelines13 && livePipelines13[+n]) { livePipeCard13(+n); return true; }
  if (a === "pipeRun13" && livePipelines13 && livePipelines13[+n]) { void livePipeRun13(+n); return true; }
  // карточка цепочки на лендинге чата: запуск с черновиком поручения как контекстом
  // «Ваши цепочки» чипом из строки действий лендинга (слово владельца 15.12): модалка той же
  // группы, выбор подставляет цепочку в композер (чип c.pipeName13), отправка уходит в цепочку
  if (a === "pipePick13") { livePipePick13(); return true; }
  if (a === "pipeSet13" && livePipelines13 && livePipelines13[+n]) {
    document.querySelector("#dlg")?.close();
    c.pipe13 = +n;
    c.pipeName13 = String(livePipelines13[+n]["name"] || "цепочка");
    focusChat();
    return true;
  }
  if (a === "pipeOff13") { c.pipe13 = null; c.pipeName13 = ""; focusChat(); return true; }
  if (a === "pipeDel13" && livePipelines13 && livePipelines13[+n]) {
    display8("Удалить цепочку?", help8("Цепочка «" + (livePipelines13[+n]["name"] || "") + "» удалится на сервере."),
      b("pipeDelSure13:" + n, "Удалить", "close", "warnBtn13") + out("close", "Отмена"));
    return true;
  }
  if (a === "pipeDelSure13" && livePipelines13 && livePipelines13[+n]) { void livePipeDel13(+n); return true; }
  // ── общая доска отдела ──
  if (key === "board13" && ME && ME.authed) { void liveBoardModal13(); return true; }
  if (a === "bRun13") { void liveBoardFromRun13(String(n)); return true; }
  if (a === "bdel13" && liveBoard13) { void liveBoardDel13(+n); return true; }
  // ── входящие ЭДО + OCR ──
  if (key === "edo" && ME && ME.authed) { void liveEdoModal13(); return true; }
  if (a === "cfile13" && liveEdo13) { void liveIngest13(+n); return true; }
  if (key === "ocr13") { liveOcr13(); return true; }
  // ── права (живой security/me вместо демо-профиля) ──
  if (key === "privacy111" && ME && ME.authed) { void livePrivacy13(); return true; }
  if (a === "privacy13" && n) { void liveRunPrivacy13(String(n)); return true; }
  // ── фильтры реестра и переходы: персональный выбор переживает перезапуск ──
  if (key === "saveFilter") {
    prefSave13("abop113.filter", { q: rquery, t: rtype, tab: view === "results" ? tab : 0 });
    notify12("Фильтр сохранён — кнопка «Применить» появится и после перезапуска");
    return false;                      // мокап сам сделает свой saved и перерисует
  }
  if (key === "restoreFilter") {
    const ф = ls13("abop113.filter");
    if (ф) { rquery = String(ф.q || ""); rtype = +ф.t || 0; if (ф.tab && view === "results") tab = +ф.tab; }
    notify12("Фильтр применён");
    render(view);
    return true;
  }
  if (key === "set13") {                // переходы в системы: живой аналог мокаповского case
    const u = {};
    for (let j = 0; j < 3; j++) {
      const el = id("url13" + j); if (!el) continue;
      const v = String(el.value || "").trim();
      if (!v) continue;
      try {
        const p = new URL(v);
        if (p.protocol !== "https:" || p.username || p.password || p.host.includes("{")) throw 0;
        u[j] = v;
      } catch { warn("Проверьте HTTPS-адрес для " + systems13[j]); return true; }
    }
    urls13 = u; prefSave13("abop113.urls", u);
    notify12("Переходы сохранены — переживут перезапуск");
    modal.close(); render(view);
    return true;
  }
  // ── «Итоги дня»: живой композит, если хоть один источник живой (гость — демо-группы) ──
  if (key === "v13:day" && (liveQueue || liveRuns || spend)) { liveDay13(); return true; }
  // ── маршрут модели / профиль / инструменты: живые экраны вместо демо-списков ──
  if (key === "model" && ME && ME.authed) { void liveModel13(); return true; }
  if (key === "modelRefresh13") { liveModelState13 = null; void liveModel13(); return true; }
  if (key === "role111" && ME && ME.authed) { liveRole13(); return true; }
  if (key === "profile" && ME && !ME.authed) { loginModal(); return true; }   // гость: чип рейла = вход, не демо-«Настройки»
  if (key === "profile" && ME && ME.authed) { liveLK13(); return true; }     // вошедший: ЛК, не демо-«Настройки»
  if (key === "logout13") { void liveLogout13(); return true; }
  // «tools» НЕ перехватываем: это «Ещё ⌄» композера («Возможности чата»: навыки, шаблоны,
  // проект, контекст) и пункт «Инструменты» в настройках — оба ведут в меню мокапа.
  // Каталог тулов открываем только по прямому ключу «toolList» из этого меню.
  if (key === "toolList" && ME && ME.authed) { void liveToolsModal13(); return true; }
  if (a === "tool13" && liveTools13 && liveTools13[+n]) { void liveToolCard13(+n); return true; }
  if (a === "summary13") { void openSummary13(); return true; }
  if (a === "toolFile13") { liveToolFilePick13(); return true; }
  if (a === "toolDel13") { liveToolFiles13.delete(decodeURIComponent(n)); toolFilesDraw13(); return true; }
  if (a === "toolGo13" && liveTools13) { void liveToolRun13(liveTools13[+n]); return true; }
  if (a === "toolExtGo13") {   // согласие дано: собранный вход уходит в POST с external_confirmed
    const с = liveToolExt13; liveToolExt13 = null;
    if (с && с.thread === c) void liveToolPost13(с.т, с.вход, с.файлы, false, с.chosen || [], null);
    return true;
  }
  if (a === "toolAttach13" && liveTools13 && liveTools13[+n]) {
    const т = liveTools13[+n];
    const вкл = thrToolToggle13(т.id);
    notify12(вкл ? "Инструмент подключён к разговору — модель вызовет его сама" : "Инструмент отключён от разговора");
    if (modal.dataset.menu === "toolList") void liveToolsModal13();
    else if (modal.dataset.menu === "tool13") void liveToolCard13(+n);
    return true;
  }
  if (a === "toolSave13") { void liveToolSave13(n, k ? decodeURIComponent(k) : ""); return true; }   // k — имя файла (веб качает браузером)
  // ── нормы CANON / разметка / методолог: живые ручки через сайдкар ──
  if (key === "norms" && ME && ME.authed) { void liveNormsModal13(); return true; }
  if (a === "norm13" && liveNorms13) { void liveNorm13(+n); return true; }
  if (a === "normDraft13" && liveNorms13) { liveNormDraft13(+n); return true; }
  if (a === "meth13" && ME && ME.authed) { void liveMethodology13(); return true; }
  if (key === "methRefresh13") { void liveMethodology13(true); return true; }
  if (a === "methApply13") { void liveMethApply13(+n); return true; }
  if (key === "markGo13") { void liveMarkGo13(); return true; }
  // ── обновления десктопа (мост window.ape — только в Electron) ──
  if (key === "update13") { void liveUpdateRun13(); return true; }
  if (key === "uiReload13") { void liveUiReload13(); return true; }
  if (key === "runDown13") {                            // «В конец» карточки прогона: длинный
    try { modal.scrollTo({ top: modal.scrollHeight }); } catch (e) {}   // лист — сразу к низу
    return true;
  }
  if (key === "updateGo13") { void liveUpdateInstall13(); return true; }
  if (key === "updateDl13") { void liveUpdateOpen13(); return true; }
  return false;                        // не наше — мокап разрулит сам
}
async function openThread(i) {
  const t = threads[i];
  if (!t) return;
  const id = liveIds.get(t);
  if (t.messages.at(-1)?.column13 || t.messages.at(-1)?.intake13 || t.messages.at(-1)?.intakeBlocked13) { c = t; render("chat"); return; }
  // переход, начавший открытие: пока нить грузится по сети, человек может уйти в другой
  // экран/чат — поздний render не должен перетирать его выбор (жалоба 14.12 «не всегда
  // открывается то, на что кликнул»)
  const тик = actSeq13;
  // догнать прогоны, чей опрос оборвался (вкладку закрыли до ответа) — карточки доедут в историю
  const дог = await api(M + "/threads/" + id + "/catchup").catch(() => null);
  const [история, файлы] = await Promise.all([
    api(M + "/threads/" + id + "/messages").catch(() => []),
    api(M + "/threads/" + id + "/files").catch(() => null),
  ]);
  if (actSeq13 !== тик || !threads.includes(t)) return;         // человек уже щёлкнул дальше — не затираем его экран
  // сайдкар отдаёт список сообщений, веб-версия (платформенный /api/chat) — конверт {messages}
  t.messages = toMessages(Array.isArray(история) ? история : ((история && история.messages) || []));
  // вложения нити = то, что сейчас в контексте разговора (чипы в композере)
  if (Array.isArray(файлы) && !t.uploading13 && !preparing13.has(t)) {
    const known = new Map((t.attachments13 || []).filter(x => x.id != null).map(x => [x.id, x]));
    t.attachments13 = [...файлы.map(f => known.get(f.id) || { name: f.name, id: f.id, chars: f.chars, state: "Принят" }), ...(pendFiles13.get(t) || [])];
    t.files = t.attachments13.map(x => x.name);
  }
  c = t; render("chat");
}

let _seq = 900000;                     // живые id сообщений — из ответов; временные — отсюда

// ── запуск живого агента из чата (главная возвращённая ручка) ────────────────────────────────────
// Через очередь ABOP: run-agent → 202 job_id → поллинг run-job (место в очереди, отмена),
// готовая карточка дописывается в тред сервером. Старый ABOP отвечает done сразу.
function columnPrompt13(question) {
  const clean = text => String(text).replace(/[\r\n|*_`<>\[\]]/g, " ").trim();
  return [question.can_save ? "Вопрос 1 из 2 · Выбор колонки" : "Вопрос 1 из 1 · Выбор колонки",
    `Файл «${clean(question.file)}». Какую колонку использовать для поля «${clean(question.field)}»?`,
    ...question.options.map((o, i) => `${String.fromCharCode(65 + i)}) Столбец ${o.index} — ${clean(o.label)}`),
    question.can_save ? "Затем выберите, запомнить ли решение." : "Решение действует только для этого вложения в текущем чате."].join("\n");
}
async function columnReply13(m, t, index) {
  const pending = m.column13;
  if (!pending || !quizАктивен13(m)) return;
  if (pending.files !== intake(t.attachments13 || [], "").key || t.uploading13) {
    delete m.column13;
    m.answer = "Состав файлов изменился. Отправьте поручение заново.";
    if (!t.draft) t.draft = m.q;
    render("chat");
    return;
  }
  const option = pending.question.options[index];
  if (!option) return notify12("Выберите один из предложенных столбцов");
  if (pending.question.can_save && !pending.selected) {
    pending.selected = option;
    pending.question = { key: pending.question.key, options: [{index: 1}, {index: 2}] };
    m.answer = ["Вопрос 2 из 2 · Память выбора", `Столбец ${option.index}. Где применять этот выбор?`,
      "A) Только для этих вложений в текущем чате", "B) Запомнить для меня для следующих файлов с такими же заголовками"].join("\n");
    render("chat");
    return;
  }
  delete m.column13;
  const answer = pending.selected ? { index: pending.selected.index, remember: index === 1 } : option.index;
  t.columnMemory13 = { files: pending.files, choices: { ...pending.choices, [pending.question.key]: answer } };
  m.status = "running"; m.started = Date.now(); m.answer = ""; m.plain13 = 0;
  liveThinkStart13(m);
  render("chat");
  try { await liveRun13(m, t, pending.request); }
  catch (e) { failRun13(m, e.message || "сеть"); }
}
async function liveRun13(m, t, { agent_id, context, no_cache, handover_run_id }) {
  liveARemember13(agent_id);         // агент использован — поднимаем в «Быстром старте»
  const thread_id = liveIds.get(t);
  // handover_run_id: «Передать агенту» — сервер кладёт результат этого прогона в контекст поручения
  const files = intake(t.attachments13 || [], "").key;
  const choices = t.columnMemory13?.files === files ? t.columnMemory13.choices : {};
  const r = await api(M + "/threads/" + thread_id + "/run-agent", {
    method: "POST", body: JSON.stringify({ agent_id, context, no_cache: !!no_cache, deliver: "", scope: {},
      ...(t.attachments13?.length ? { column_quiz: true, column_choices: choices } : {}),
      ...(handover_run_id ? { handover_run_id } : {}) }),
  }).catch((e) => ({ ok: false, error: e && e.message }));
  if (r?.column_question) {
    liveThinkStop13(m);
    m.status = "done"; m.plain13 = 1;
    m.column13 = { question: r.column_question, choices, files, request: { agent_id, context, no_cache, handover_run_id } };
    m.answer = columnPrompt13(r.column_question);
    if (view === "chat" && c === t) render("chat");
    return;
  }
  if (r?.job_id || r?.run) {
    // Повтор прогона не должен заново сохранять отозванное правило.
    if (t.columnMemory13?.choices === choices) {
      t.columnMemory13.choices = Object.fromEntries(Object.entries(choices).filter(([, v]) => !v?.remember));
    }
  }
  if (r && r.done && r.run) return finishRun13(m, r.run);
  if (!r || (!r.ok && !r.job_id)) return failRun13(m, (r && r.error) || "сеть");
  if (r.deduped) notify12("Такой прогон уже в очереди — присоединяюсь к нему");
  liveJob13.set(m.id, { job_id: r.job_id, agent_id, thread_id });
  const t0 = Date.now();
  // длинная цепочка живёт дольше одной попытки: заминка связи ≠ «прогон встал» — держим статус
  while (Date.now() - t0 < 40 * 60 * 1000) {
    await new Promise((ok) => setTimeout(ok, 2500));
    if (m.status !== "running") return;               // остановлено человеком (stopSure)
    const j = await api(M + "/threads/" + thread_id + "/run-job/" + encodeURIComponent(r.job_id)
      + "?agent_id=" + encodeURIComponent(agent_id)).catch(() => null);
    if (!j || j.ok === false) { if (view === "chat" && c === t) render("chat"); continue; }
    if (j.done) {
      liveJob13.delete(m.id);
      if (j.run) return finishRun13(m, j.run);
      const почему = String(j.error || "прогон не выполнен") + (j["объяснение"] ? " · " + j["объяснение"] : "");
      return failRun13(m, почему, j.status === "cancelled");
    }
    const шаги = Object.values(j.progress?.skills || {}).filter(s => s?.state === 'running' && s.tool_step);
    if (шаги.length) m.step13 = шаги.map(({tool_step: x}) =>
      `Шаг ${x.n} · ${x.название} · ${x.исход === 'running' ? 'выполняю запрос' : ИСХОД_ТУЛА13[x.исход] || x.исход}`).join(' · ');
    else if (j.progress?.phase) m.step13 = j.progress.phase;
    if (j.position > 1) m.answer = "В очереди · впереди " + (j.position - 1);
    else m.stage = Math.min((m.stage || 0) + 1, 4);
    if (view === "chat" && c === t) render("chat");
  }
  failRun13(m, "Прогон идёт дольше 40 минут — результат появится в «Прогонах»");
}
function finishRun13(m, run) {
  liveJob13.delete(m.id);
  m.status = "done";
  m.runState = run.verdict && run.verdict.ok === true ? "clean" : run.verdict && run.verdict.ok === false ? "partial" : null;
  m.cost = +(run.cost_rub || 0);
  m.tokens = run.tokens ?? null;      // сколько токенов израсходовано — в карточку прогона
  m.длит13 = m.started ? Date.now() - m.started : 0;
  liveThinkStop13(m);
  m.oddcReview = run.oddc_review;
  m.answer = runText13(run);
  m.tools13 = журналПрогона13(run);
  if (run.run_id) liveMsgRun13.set(m.id, { run_id: run.run_id, agent_id: run.agent_id, agent_name: run.agent_name });
  const ждёт = (run.delivery || []).some((d) => d.mode === "awaiting_hitl");
  notify12(ждёт ? "Агент подготовил внешнее действие — подтвердите в «Решениях»"
    : "Агент завершил: находок " + (run.findings_total ?? 0));
  if (view === "chat") render("chat");
}
function failRun13(m, текст, отменено) {
  liveJob13.delete(m.id);
  m.длит13 = m.started ? Date.now() - m.started : 0;
  liveThinkStop13(m);
  if (отменено) { m.status = "stopped"; m.reason = текст; }
  else { m.status = "done"; m.answer = "Не вышло: " + текст; m.plain13 = 1; }
  if (view === "chat") render("chat");
}
function runText13(run) {
  const строки = ["Находок: " + (run.findings_total ?? 0)
    + (run.investigations_total != null ? " · разборов: " + run.investigations_total : "")];
  (run.summary || []).forEach((s) => строки.push(String(s)));
  if (run.cached) строки.push("Ответ из кэша прогона");
  if (run.budget_stopped && run.budget_stopped.length) строки.push("Обрезано лимитом: " + run.budget_stopped.join(", "));
  if ((run.delivery || []).some((d) => d.mode === "awaiting_hitl")) строки.push("Есть внешнее действие — подтвердите в «Решениях».");
  return строки.join("\n");
}

// ── вложения: скрепка композера → attach-file (текст файла уходит в контекст диалога) ────────────
const b64_13 = (blob) => new Promise((ok, fail) => {
  const fr = new FileReader();
  fr.onerror = fr.onabort = () => fail(new Error("Не удалось прочитать файл"));
  fr.onload = () => ok(String(fr.result).split(",")[1] || ""); fr.readAsDataURL(blob);
});
async function removeFile13(t, item) {
  t.uploading13 = true;
  try {
    if (item.id != null) {
      const r = await api(M + "/threads/" + liveIds.get(t) + "/files/" + item.id, { method: "DELETE" });
      if (r?.ok === false) throw new Error("отказ сервера");
    }
    t.attachments13 = t.attachments13.filter(x => x !== item);
    t.files = t.attachments13.map(x => x.name);
    pendFiles13.set(t, (pendFiles13.get(t) || []).filter(x => x !== item));
  } catch { notify12("Не удалось убрать файл. Повторите удаление"); }
  finally { t.uploading13 = false; if (c === t && view === "chat") render("chat"); }
}
async function liveAttachFiles13(files) {
  const t = c;
  if (t.uploading13 || preparing13.has(t)) return notify12("Дождитесь загрузки файлов");
  const items = Array.from(files, file => ({ name: file.name, file, state: "К отправке" }));
  (t.attachments13 ||= []).push(...items);
  t.files = t.attachments13.map(x => x.name);
  pendFiles13.set(t, [...(pendFiles13.get(t) || []), ...items]);
  if (liveIds.has(t)) await flushFiles13(t);
  else if (view === "chat") render("chat");
}
function liveAttachPick13() {
  const inp = document.createElement("input");
  inp.type = "file"; inp.multiple = true;
  inp.onchange = () => void liveAttachFiles13([...(inp.files || [])]);
  inp.click();
}
// Вставка (Ctrl+V) и перетаскивание файла в композер — жалоба 15.12 «файл нельзя взять
// через копировать-вставить». Тем же путём, что скрепка: файл → контекст диалога.
document.addEventListener("paste", (e) => {
  if (!(e.target instanceof HTMLElement) || e.target.id !== "prompt") return;
  const files = e.clipboardData && [...(e.clipboardData.files || [])];
  if (!files || !files.length) return;
  e.preventDefault();
  void liveAttachFiles13(files);
});
document.addEventListener("dragover", (e) => {
  if (!(e.target instanceof HTMLElement) || !e.target.closest(".compose")) return;
  if (!e.dataTransfer) return;
  e.preventDefault();                          // разрешаем дроп и показываем «копирование»
  e.dataTransfer.dropEffect = "copy";
});
document.addEventListener("drop", (e) => {
  if (!(e.target instanceof HTMLElement) || !e.target.closest(".compose")) return;
  const files = e.dataTransfer && [...(e.dataTransfer.files || [])];
  if (!files || !files.length) return;
  e.preventDefault();
  void liveAttachFiles13(files);
});
async function flushFiles13(t) {
  const queue = pendFiles13.get(t) || [];
  if (!queue.length) return !t.uploading13;
  if (t.uploading13) return false;
  t.uploading13 = true;
  try {
    for (const item of queue) {
      item.state = "Загружается";
      if (c === t && view === "chat") render("chat");
      try {
        const r = await api(M + "/threads/" + liveIds.get(t) + "/attach-file", {
          method: "POST", body: JSON.stringify({ name: item.name, data_b64: await b64_13(item.file) }),
        });
        if (!r?.ok || r.id == null) throw new Error((r && r.error) || "нет подтверждения");
        if (summaryFile13(item.name) && item.file) summaryOriginals13.set(item, item.file);
        item.chars = r.chars; item.signals = r.signals;
        item.originalMissing = r.original_missing === true;
        item.id = r.id; item.state = "Принят"; delete item.file; delete item.error;
      } catch (e) { item.state = "Не загрузился"; item.error = (e && e.message) || ""; }
    }
    const failed = queue.filter(x => x.id == null);
    if (!failed.length) { pendFiles13.delete(t); return true; }
    pendFiles13.set(t, failed);
    // причина отказа сервера — словами, а не молчаливым «не загружено» (22.12: .xls не читался)
    const причина = (failed.find(x => x.error) || {}).error || "";
    if (c === t) notify12("Не загружено файлов: " + failed.length
      + (причина ? ": " + String(причина).slice(0, 180) : ". Повторите отправку или уберите их крестиком"));
    return false;
  } finally { t.uploading13 = false; if (c === t && view === "chat") render("chat"); }
}

// ── PDF прогона и «Сделать регулярным» — живые аналоги демо-кнопок мокапа ────────────────────────
async function livePdf13(run_id) {
  notify12("Собираем PDF…");
  const r = await api("/api/modules/agents/report/" + encodeURIComponent(run_id), {
    method: "POST", body: JSON.stringify({}),
  }).catch(() => null);
  if (!r || !r.ok) return notify12("Не вышло: " + ((r && r.error) || "сеть"));
  if (r.url) {                      // веб: PDF ждёт под одноразовой ссылкой (api() разбирает JSON) — качаем браузером
    const имя = await webDownload13(r.url, r["имя"] || "");
    return notify12(имя ? "Скачано: " + имя : "Не вышло: ссылка на отчёт сгорела — соберите отчёт заново");
  }
  notify12("PDF сохранён в «Загрузки»: " + r.path);
  // файл лежит на той же машине, что и окно (сайдкар локальный) — открываем сразу
  // мостом Electron (жалоба 15.12: «ПДФ не открывается сразу после скачивания»)
  try { if (window.ape && window.ape.openFile && r.path) window.ape.openFile(r.path); } catch (e) {}
}
function liveLastReport13() {                   // «$отчёт» и прежний «/отчёт» — по последнему живому прогону чата
  for (let i = c.messages.length - 1; i >= 0; i--) {
    const info = liveMsgRun13.get(c.messages[i].id);
    if (info) { void livePdf13(info.run_id); return; }
  }
  notify12("В этом чате живых прогонов нет — PDF доступен в карточке прогона");
}
let liveSchedInfo13 = null;                     // данные карточки для формы расписания
function liveSchedule13() {
  display8("Регулярный запуск",
    help8("Прогон будет запускаться по расписанию на сервере ABOP. Результат — в чат или в систему; внешняя доставка — под вашим подтверждением.")
    + '<label>Когда запускать<select id="liveCron13">'
    + [["09:00", "Ежедневно в 09:00"], ["18:00", "Ежедневно в 18:00"], ["*/60", "Каждый час"],
       ["*/30", "Каждые 30 минут"], ["*/15", "Каждые 15 минут (тест)"]]
      .map(([v, t]) => '<option value="' + v + '">' + t + "</option>").join("")
    + "</select></label>"
    + '<label>Куда результат<select id="liveDel13"><option value="chat">В чат (уведомить)</option>'
    + '<option value="system">В систему (почта/трекер)</option></select></label>',
    b("schedGo13", "Создать расписание", "clock", "primary"));
}
async function liveSchedGo13() {
  const cron = (document.querySelector("#liveCron13") || {}).value || "09:00";
  const deliver = (document.querySelector("#liveDel13") || {}).value || "chat";
  const info = liveSchedInfo13 || {};
  try {
    await api("/api/modules/agents/trigger", { method: "POST",
      body: JSON.stringify({ agent_id: info.agent_id, cron, deliver, title: info.agent_name || "агент" }) });
    notify12("Расписание создано · «" + (info.agent_name || "агент") + "» · " + cron);
  } catch (e) { notify12("Не вышло: " + (e && e.message || "сеть")); return; }
  document.querySelector("#dlg")?.close();
  await loadSchedules();
  if (view === "cabinet") render("cabinet");
}

// Общая строка «Недавних» и поиска: действия рядом с кнопкой открытия, не внутри неё.
chRow13 = (t) => {
  const j = threads.indexOf(t);
  const name = t.title || "Новый чат";
  return '<div class="history' + (view === 'chat' && t === c ? ' on' : '') + '">'
    + b('thread:' + j, esc(name), '', 'col', name) + '<span class="mark">'
    + (liveIds.has(t) ? b('renCh:' + j, '✎', '', 'rename13', 'Переименовать чат') : '')
    + b('pinCh:' + j, pinIcon, '', t.pin ? 'on' : '', t.pin ? 'Открепить чат' : 'Закрепить чат')
    + b('starCh:' + j, t.star ? '★' : '☆', '', t.star ? 'on' : '', t.star ? 'Снять отметку' : 'Отметить чат')
    + b('delCh:' + j, '✕', '', 'delete13', 'Удалить чат «' + name + '»') + '</span></div>';
};
function liveRenameModal13(j) {
  const t = threads[j];
  if (!t || !liveIds.has(t)) return;
  display8("Название чата", '<label>Название<input id="renT13" maxlength="80" value="' + esc(t.title || "") + '"></label>',
    b("renSave13:" + j, "Сохранить", "", "primary") + out("autotitle13:" + j, "Придумать название", "", "outline"));
}
async function liveRename13(j) {
  const t = threads[j];
  const имя = String((document.querySelector("#renT13") || {}).value || "").trim();
  if (!имя) return notify12("Название пустое");
  try { await api(M + "/threads/" + liveIds.get(t), { method: "PATCH", body: JSON.stringify({ title: имя }) }); }
  catch (e) { return notify12("Не вышло: " + (e && e.message || "сеть")); }
  t.title = имя;
  document.querySelector("#dlg")?.close();
  refreshChBlock13();
  if (chOpen13) chRender13();
  if (view === "chat") render("chat");
  notify12("Название сохранено");
}
async function liveAutotitle13(j) {
  const t = threads[j];
  const r = await api(M + "/threads/" + liveIds.get(t) + "/autotitle", { method: "POST" }).catch(() => null);
  const поле = document.querySelector("#renT13");
  if (r && r.ok && поле) { поле.value = r.title; notify12("Название предложено — можно поправить и сохранить"); }
  else notify12("Не вышло предложить название");
}
async function liveDelete13(t) {
  if (preparing13.has(t) || t.uploading13 || t.messages.some(m => m.status === "running")) {
    return notify12("Дождитесь окончания загрузки или остановите выполнение перед удалением");
  }
  deleteTarget13 = null;
  const tid = liveIds.get(t);
  if (tid != null) {
    try {
      const r = await api(M + "/threads/" + encodeURIComponent(tid), { method: "DELETE" });
      if (!r || r.ok !== true) throw new Error("сервер не подтвердил удаление");
    } catch (e) {
      if (!deleteTarget13) deleteTarget13 = t;
      return notify12("Чат не удалён: " + e.message);
    }
    for (const [key, map] of [["chflags", liveChFlags13], ["chattools", liveThrTools13], ["projects", liveProj13.t]]) {
      if (Object.hasOwn(map, tid)) { delete map[tid]; prefSave13("abop113." + key, key === "projects" ? liveProj13 : map); }
    }
    liveThrSkills13.delete(tid);
  }
  pendFiles13.delete(t);
  if (!deleteTarget13 && document.querySelector('#dlg [data-a="delSure13"]')) document.querySelector("#dlg").close();
  threads = threads.filter(x => x !== t);
  for (let i = history111.length - 1; i >= 0; i--) if (history111[i].thread === t) history111.splice(i, 1);
  if (c === t) {
    c = fresh(); c.team = false; c.org = liveNoOrg13; c.per = liveAnyPer13;
    render(view);
  }
  refreshChBlock13();
  if (chOpen13) chRender13();
  notify12("Чат удалён");
}

// ── контекст поручения: клиент и период из строки контекста чата уходят в прогон/стрим ──────────
// (жалоба владельца: «кнопки сброса не реагируют — контекст не собирается»). Клиент ≠ «Без
// клиента», период ≠ «Любой» → строка «Клиент: X · Период: Y» — сервер кладёт её в промпт.
function liveCtx13(t) {
  const x = t || c;
  const ч = [];
  if (x.org != null && x.org !== liveNoOrg13 && orgs[x.org]) ч.push("Клиент: " + orgs[x.org]);
  if (x.per != null && x.per !== liveAnyPer13 && periods[x.per]) ч.push("Период: " + periods[x.per]);
  // источники живого реестра: демо-индексы (liveSrcIds13 пуст) строкой не отправляем
  const ист = (x === c ? source111() : (x.src || [])).map((i) => liveSrcIds13.length && liveSrcIds13[i] ? sources[i] : null).filter(Boolean);
  if (ист.length) ч.push("Источники: " + ист.join(", "));
  return ч.join(" · ");
}

// ── «Автовыбор»: живой подбор агента по тексту поручения ────────────────────────────────────────
// Мокаповский «Автовыбор» был демо-регулярками по тексту. Здесь — серверная ручка /agents-match
// (лексика nlu + семантика эмбеддингов, ABAC): уверенный матч (score ≥ 0.3 — порог уверенного
// подбора на сервере) → прогон подобранного агента; мало слов или неуверенно — честный ответ
// модели с пояснением, а не угаданный агент.
async function liveMatch13(q) {
  if (!liveAgents13) return null;
  const d = await api(M + "/agents-match", { method: "POST", body: JSON.stringify({ q }) }).catch(() => null);
  if (d && d.need_more) { notify12("Слов маловато для подбора — отвечает модель"); return null; }
  const топ = d && Array.isArray(d.matches) && d.matches[0];
  if (!топ) { notify12("Подбор недоступен — отвечает модель"); return null; }
  const j = liveAIds13.indexOf(топ.id);
  if (j > 0 && +(топ.score || 0) >= 0.3) {
    notify12("Подобран агент «" + (топ.name || A[j][0]) + "» · совпадение " + Math.round(+топ.score * 100) + "%");
    return j;
  }
  notify12("Подбор неуверенный — отвечает модель, исполнителя можно выбрать в списке");
  return null;
}

// ── тонкая строка размышления: живой таймер и строка фоновых задач ─────────────────────────────
// Таймер тикает раз в секунду точечно (data-tm13), без полного рендера; строка фоновых задач
// (кит + «✓ завершено · ⏵ идёт») живёт над полем ввода и тает, когда бегущих не осталось.
const liveBgDone13 = new Set();
let liveBgFade13 = 0;
function liveThinkStart13(m) {
  m.tmTimer13 = setInterval(() => {          // таймер живёт в сообщении: message_id
    if (m.status !== "running") { liveThinkStop13(m); return; }   // из стрима меняет m.id —
    const e = document.querySelector('[data-tm13="' + m.id + '"]');   // Map по id протекала бы
    if (e && m.started) e.textContent = fmtT13(Date.now() - m.started);
  }, 1000);
}
function liveThinkStop13(m) {
  if (m.tmTimer13) { clearInterval(m.tmTimer13); m.tmTimer13 = null; }
  liveBgDone13.add(m.id);
  patchBg13();
}
function patchBg13() {
  if (view !== "chat") return;
  const dock = document.querySelector("#page .dock9");
  if (!dock) return;
  let бар = document.querySelector("#bgBar13");
  const идущие = c.messages.filter((x) => x.status === "running");
  if (!идущие.length) {
    if (!бар) { liveBgDone13.clear(); return; }
    if (!liveBgFade13) {          // все завершены: «✓ N» на полтора секунды — и строка тает
      const n = liveBgDone13.size;
      liveBgFade13 = setTimeout(() => {
        liveBgFade13 = 0; liveBgDone13.clear();
        const б = document.querySelector("#bgBar13"); if (б) б.remove();
      }, 1600);
      бар.innerHTML = '<span class="apeFace">' + kitAssets.done + "</span>" + '<span class="names13">все задачи завершены</span>'
        + '<span class="cnt13"><b class="ok13">✓ ' + n + "</b></span>";
    }
    return;
  }
  if (liveBgFade13) { clearTimeout(liveBgFade13); liveBgFade13 = 0; }
  const готово = liveBgDone13.size;
  if (!бар) { бар = document.createElement("div"); бар.id = "bgBar13"; бар.className = "bgBar13"; dock.before(бар); }
  бар.innerHTML = '<span class="apeFace">' + apeIcon(идущие[0]).replace(/^<span[^>]*>|<\/span>$/g, "") + "</span>"
    + '<span class="names13">' + идущие.map((x) => esc(String(x.step13 || x.title || "").slice(0, 28))).join(", ") + " · выполняется</span>"
    + '<span class="cnt13">' + (готово ? '<b class="ok13">✓ ' + готово + "</b> " : "") + '<b class="go13">⏵ ' + идущие.length + "</b></span>";
}
// Стрим ответа модели без агента (вынесен из liveSend 21.12: карточка автоподбора тоже умеет
// «Ответь в чате» — тот же путь, что у обычного сообщения в «Автовыборе»).
async function liveStream13(m, t, передача) {
  try {
    // ── стрим ответа: токены приходят кусками — ответ растёт, перерисовка по таймеру ──
    m.plain13 = 1;   // без прогона: карточка сообщения — простой стрим текста, без каркаса прогона
    const стримURL13 = API + M + "/threads/" + liveIds.get(t) + "/send-stream";
    // источники реестра: id ("kb" / клиент) — сайдкар по "kb" подмешивает личную базу;
    // tools — инструменты разговора (живут весь разговор, id из каталога?чат=1): решения и исполнение — на платформе
    const тулы13 = thrTools13(t);
    const стримТело13 = JSON.stringify(Object.assign({ prompt: m.q, deep: !!chatDeep13, context: liveCtx13(t),
      sources: (t === c ? source111() : (t.src || [])).map((i) => liveSrcIds13[i]).filter(Boolean) },
      тулы13.length ? { tools: тулы13 } : { auto_tools: true },
      передача ? { handover_run_id: передача } : {}));
    const стримЗапрос13 = () => {
      const h = { "Content-Type": "application/json" };
      if (WEB) { const { a } = tok13(); if (a) h.Authorization = "Bearer " + a; }
      return fetch(стримURL13, { method: "POST", headers: h, body: стримТело13 });
    };
    let resp = await стримЗапрос13();
    // access короткий: первый 401 на стриме — тихо продлеваем и пробуем ещё раз (как в api())
    if (resp.status === 401 && WEB && await webRefresh13()) resp = await стримЗапрос13();
    if (!resp.ok || !resp.body) throw Object.assign(new Error("HTTP " + resp.status), { status: resp.status });
    const reader = resp.body.getReader(); const dec = new TextDecoder(); let buf = "";
    let таймер = null;
    const перерисовать = () => { таймер = null; if (view === "chat") { render("chat"); } };
    // SSE живого чата: события разделены пустой строкой, в data — {delta} (прирост),
    // {error} и финальный {done, meta}. Накопление по delta: content целиком не приходит.
    while (true) {
      const { done, value } = await reader.read(); if (done) break;
      buf += dec.decode(value, { stream: true });
      let i;
      while ((i = buf.indexOf("\n\n")) >= 0) {
        const line = buf.slice(0, i).split("\n").find((l) => l.startsWith("data:"));
        buf = buf.slice(i + 2);
        if (!line) continue;
        let d; try { d = JSON.parse(line.slice(5).trim()); } catch { continue; }
        if (d && d["delta"]) {
          m.answer += d["delta"];
          // фазы тонкой строки: 0 «Думаю…» → 1 «Прогекаю ответы…» (первые токены) →
          // 2 «Пишу ответ…» (набрался первый абзац)
          if (m.phase13 === 0) m.phase13 = 1;
          else if (m.phase13 === 1 && (m.answer.includes("\n\n") || m.answer.length > 600)) m.phase13 = 2;
        }
        if (d && d["message_id"]) m.id = d["message_id"];
        // сколько кусков личной базы влилось в промпт — карточка подпишет это честно
        if (d && d.done && d.meta && d.meta.kb_chunks) m.kb13 = +d.meta.kb_chunks || 0;
        // журнал инструмента: tool_start открывает строку «работает…», tool_done закрывает её итогом
        // (до первого токена ответа; перерисовка — тем же таймером, что и стрим текста)
        if (d && d["tool_start"]) {
          const шаг = d.tool_start;
          (m.tools13 ||= []).push(Object.assign({ идёт: true }, шаг));
          m.step13 = `Шаг ${шаг.n} · ${шаг.название || шаг.tool} · выполняю запрос`;
        }
        if (d && d["tool_done"]) {
          const шаг = d.tool_done;
          m.step13 = `Шаг ${шаг.n} · ${шаг.название || шаг.tool} · ${ИСХОД_ТУЛА13[шаг.исход] || шаг.исход}`;
          const з = (m.tools13 || []).find((x) => x.n === шаг.n && x.tool === шаг.tool);
          if (з) Object.assign(з, d["tool_done"], { идёт: false }); else (m.tools13 ||= []).push(d["tool_done"]);
        }
        if (d && d["error"]) throw Object.assign(new Error(String(d["message"] || d["error"])), { status: 502 });
      }
      if (!таймер) таймер = setTimeout(перерисовать, 180);
    }
    if (таймер) { clearTimeout(таймер); таймер = null; }
    m.status = "done";
    m.длит13 = m.started ? Date.now() - m.started : 0;   // «сколько работал» — в карточку
    liveThinkStop13(m);
    m.plain13 = 1;              // текст ассистента без прогона: ручки прогона не рисуем
    if (view === "chat") render("chat");
  } catch (e) {
    if (m.status === "running") {
      m.status = "done";
      m.answer = "Не вышло: " + (e && e.message || "сеть");
      m.длит13 = m.started ? Date.now() - m.started : 0;
      liveThinkStop13(m);
      m.plain13 = 1;              // без прогона — без демо-ручек «Как получено?»
    }
    if (view === "chat") render("chat");
  }
}

// ── «Автовыбор» по умолчанию — логика старого чата (слово владельца 21.12) ──────────────────────
// Вопрос («что такое…», «?» без глагола действия) — чистый ответ модели, без оркестратора: это
// переписка, а не работа. Действие идёт в /api/modules/chat/orchestrate (он же /api/orchestrate) —
// одно решение, как в старом десктопном чате: готовый агент (карточка подбора с альтернативами и
// счётом — видно, КОГО подобрали), сборка из навыков (карточка цепочки), уточнение (вопросы и
// кандидаты), либо «ответь в чате». Автозапуска нет: запуск — всегда кнопка на карточке.
const АВТО_ВОПРОС13 = /(что такое|что за|зачем|почему|отчего|как работает|как устроен|в ч[ёе]м разница|расскажи|объясни|поясни|какой бывает|чем отлича)/i;
const АВТО_ДЕЙСТВИЕ13 = /(сверь|свери|провер|посчит|рассчит|запусти|провед|собер|разбер|отдай|подготов|состав|найди|выгруз|отправ|сделай|исправ|закрой|завед)/i;
function выглядитВопросом13(t) {
  const простойЗапрос = /^(?:(?:пожалуйста|можешь)[, ]+)?(?:посчитай|вычисли|сколько|конвертируй|переведи\s+\d|проверь\s+(?:инн|кпп|огрн|домен|ip)|(?:создай|сделай|сгенерируй)\s+(?:qr|куар)|(?:узнай|покажи|найди)\s+(?:погод|котиров|курс|координат|новост|стать|репозитори)|погод[ау]|курс\s|\d+\s*[-+*/])/iu;
  return простойЗапрос.test(String(t || '').trim()) || АВТО_ВОПРОС13.test(t) || (/\?\s*$/.test(String(t || "").trim()) && !АВТО_ДЕЙСТВИЕ13.test(t));
}
async function liveOrchestrate13(q, t) {
  // вложения — часть задачи для подбора (как в старом чате): имена файлов уходят меткой, текст
  // человека в карточке остаётся исходным
  const файлы = (t.files || []).filter(Boolean);
  const текст = файлы.length ? q + "\n[к сообщению приложены файлы: " + файлы.join("; ") + "]" : q;
  const d = await api(M + "/orchestrate", { method: "POST", body: JSON.stringify({ q: текст }) }).catch(() => null);
  return d && d.kind ? d : null;
}
function liveСчёт13(оценка) {             // полоска совпадения — «мера уверенности» старого чата
  const sc = Math.max(0, Math.min(1, Number(оценка) || 0));
  const cls = sc >= 0.6 ? "sure" : sc >= 0.45 ? "ok" : "weak";
  const слово = sc >= 0.6 ? "уверенно" : sc >= 0.45 ? "похоже" : "неточно";
  return '<span class="pMeter13 ' + cls + '" title="Оценка совпадения запроса с агентом: ' + sc.toFixed(2) + '">'
    + '<span class="pTrack13"><i style="width:' + Math.round(sc * 100) + '%"></i></span>'
    + "<b>" + Math.round(sc * 100) + "%</b><small>" + слово + "</small></span>";
}
function liveИмяНавыка13(sid) {
  const с = (liveSkills13 || []).find((x) => x.id === String(sid));
  return (с && с.title) || String(sid);
}
function livePickCard13(m) {
  const p = m.pick13 || {};
  const текст = String(p.текст || "");
  const почему = (p.почему || []).filter(Boolean).slice(0, 3).map((x) => esc(String(x))).join("<br>");
  let тело = "";
  if (p.вид === "agent") {
    const а = p.агент || {};
    const альты = (p.альтернативы || []).map((x) =>
      '<button type="button" class="pRow13" data-a="apRun13:' + m.id + ":" + encodeURIComponent(x.id) + '" title="Запустить «' + esc(x.name) + '»">'
      + '<span class="pName13">' + esc(x.name) + "</span>" + liveСчёт13(x.score) + "</button>").join("");
    тело = '<div class="pKick13">Автовыбор · подобран исполнитель</div>'
      + '<div class="pAgentTop13"><span class="pName13">' + esc(а.name || а.id || "") + "</span>" + liveСчёт13(а.score) + "</div>"
      + (альты ? '<div class="pAlt13"><small>другой агент</small>' + альты + "</div>" : "")
      + ((p.пробелы || []).length ? '<div class="pWarn13">Из плана он не делает: ' + esc(p.пробелы.join(", ")) + "</div>" : "")
      + (почему ? '<div class="pWhy13">' + почему + "</div>" : "")
      + '<div class="pActs13">'
      + b("apRun13:" + m.id + ":" + encodeURIComponent(а.id || ""), "Запустить", "play", "primary", "Запустить «" + (а.name || "") + "»")
      + ((p.навыки || []).length ? b("apBuild13:" + m.id, "Собрать из навыков", "chain", "", "Та же задача, собранная из навыков") : "")
      + b("apChat13:" + m.id, "Ответь в чате", "chat", "", "Агент не нужен — ответить моделью")
      + b("apClose13:" + m.id, "Не запускать", "close", "quiet", "Скрыть карточку")
      + "</div>";
  } else if (p.вид === "build") {
    const шаги = (p.навыки || []).map((sid, i) =>
      '<div class="pStep13"><span>' + (i + 1) + "</span><b>" + esc(liveИмяНавыка13(sid)) + "</b></div>").join("");
    тело = '<div class="pKick13">Готового агента нет — соберём из навыков</div>'
      + '<div class="pChain13">' + шаги + "</div>"
      + (p.редактор === "added" ? '<div class="pNote13">+ редактор отчёта: сложит разделы в один документ</div>' : "")
      + (p.форма ? '<div class="pNote13">бланк «' + esc(p.форма) + '»</div>' : "")
      + ((p.пробелы || []).length ? '<div class="pWarn13">Не хватает: ' + esc(p.пробелы.join("; ")) + "</div>" : "")
      + ((p.рядом_агент && p.рядом_агент.id) ? '<div class="pNote13">Рядом был готовый агент «' + esc(p.рядом_агент.name) + "» (" + Math.round(+(p.рядом_агент.score || 0) * 100) + "%) — закрывает задачу не целиком</div>" : "")
      + (почему ? '<div class="pWhy13">' + почему + "</div>" : "")
      + '<div class="pActs13">'
      + b("apBuild13:" + m.id, "Собрать агента и запустить", "play", "primary", "Собрать исполнителя из навыков и запустить")
      + ((p.рядом_агент && p.рядом_агент.id) ? b("apRun13:" + m.id + ":" + encodeURIComponent(p.рядом_агент.id), "Запустить «" + p.рядом_агент.name + "»", "agents", "", "Запустить готового агента вместо сборки") : "")
      + b("apChat13:" + m.id, "Ответь в чате", "chat", "", "Агент не нужен — ответить моделью")
      + b("apClose13:" + m.id, "Не запускать", "close", "quiet", "Скрыть карточку")
      + "</div>";
  } else if (p.вид === "none") {
    const рядом = p.рядом_агент || {};
    тело = '<div class="pKick13">Исполнителя под задачу нет</div>'
      + (рядом.id ? '<div class="pNote13">Рядом был агент «' + esc(рядом.name) + "» (" + Math.round(+(рядом.score || 0) * 100) + "%) — закрывает задачу не целиком"
        + ((рядом.covers || []).length ? ": умеет " + esc(рядом.covers.map(liveИмяНавыка13).join(", ")) : "") + "</div>" : "")
      + (почему ? '<div class="pWhy13">' + почему + "</div>" : "")
      + '<div class="pActs13">'
      + (рядом.id ? b("apRun13:" + m.id + ":" + encodeURIComponent(рядом.id), "Запустить «" + рядом.name + "»", "play", "primary") : "")
      + b("apChat13:" + m.id, "Ответь в чате", "chat", "", "Ответить моделью без исполнителя")
      + b("apClose13:" + m.id, "Не запускать", "close", "quiet", "Скрыть карточку")
      + "</div>";
  } else {
    const вопросы = (p.вопросы || []).map((x) => "<li>" + esc(String(x)) + "</li>").join("");
    const канд = (p.кандидаты || []).map((sid, i) =>
      '<button type="button" class="pRow13" data-a="apSkill13:' + m.id + ":" + i + '" title="Собрать исполнителя по этому навыку">'
      + '<span class="pName13">' + esc(liveИмяНавыка13(sid)) + '</span><small>собрать по навыку</small></button>').join("");
    тело = '<div class="pKick13">Нужно уточнить задачу</div>'
      + (вопросы ? '<ul class="pQs13">' + вопросы + "</ul>" : "")
      + (канд ? '<div class="pAlt13"><small>подбор остановился на этом</small>' + канд + "</div>" : "")
      + (почему ? '<div class="pWhy13">' + почему + "</div>" : "")
      + '<div class="pActs13">'
      + b("apDraft13:" + m.id, "Дописать задачу", "doc", "", "Вернуть текст в поле ввода")
      + b("apChat13:" + m.id, "Просто ответь в чате", "chat", "", "Ответить моделью без исполнителя")
      + b("apClose13:" + m.id, "Не запускать", "close", "quiet", "Скрыть карточку")
      + "</div>";
  }
  return '<div class="msg12" id="msg12-' + m.id + '"><div class="reply">' + esc(String(m.q || текст)) + "</div>"
    + '<div class="pick13">' + тело + "</div></div>";
}
function liveMsg13(id) {
  for (const t of threads) {
    const m = (t.messages || []).find((x) => String(x.id) === String(id));
    if (m) return { m, t };
  }
  return null;
}
function livePickNoteЗакрыть13(m, t) {        // карточка закрыта действием — в истории не всплывает
  if (!m.pickNote13 || !liveIds.has(t)) return;
  const p = Object.assign({}, m.pick13 || {}, { закрыта: true });
  api(M + "/threads/" + encodeURIComponent(liveIds.get(t)) + "/messages/" + m.pickNote13 + "/meta",
    { method: "PATCH", body: JSON.stringify({ meta: { auto_pick13: p } }) }).catch(() => null);
}
function livePickNoteОбновить13(m, t) {       // карточка превратилась (навык из уточнения) — обновляем и в истории
  if (!m.pickNote13 || !liveIds.has(t)) return;
  api(M + "/threads/" + encodeURIComponent(liveIds.get(t)) + "/messages/" + m.pickNote13 + "/meta",
    { method: "PATCH", body: JSON.stringify({ meta: { auto_pick13: m.pick13 } }) }).catch(() => null);
}
function liveПоказатьПодбор13(m, t, q, d) {
  const факты = d.facts || {};
  let карточка = null;
  if (d.kind === "agent" && d.agent_id) {
    карточка = { вид: "agent", текст: q,
      агент: { id: String(d.agent_id), name: String(d.agent_name || d.agent_id), score: +(факты["подбор_агента"] || 0) },
      альтернативы: (d.alternatives || []).filter((x) => x && x.id && +(x.score || 0) >= 0.25).slice(0, 3).map((x) => ({ id: String(x.id), name: String(x.name || x.id), score: +(x.score || 0) })),
      пробелы: (d.gaps || []).map(String), навыки: (d.alt_skills || []).map(String), почему: (d.why || []).map(String) };
  } else if (d.kind === "build" && (d.skills || []).length) {
    карточка = { вид: "build", текст: q, навыки: d.skills.map(String), форма: String(d.form || ""),
      редактор: String(d.editor || ""), пробелы: (факты["не_хватает"] || []).map(String),
      рядом_агент: d.alt_agent || {}, почему: (d.why || []).map(String) };
  } else if (d.kind === "ask" && (d.questions || []).length && t.messages.length === 1) {
    карточка = { вид: "ask", текст: q, вопросы: d.questions.map(String),
      кандидаты: (факты["догадка"] || []).map(String),
      почему: d["итог"] ? [String(d["итог"])] : (d.why || []).map(String), итог: String(d["итог"] || "") };
  } else if (/исполнителя под такую задачу в каталоге нет/i.test((d.why || []).join(" · "))) {
    карточка = { вид: "none", текст: q, почему: (d.why || []).map(String), рядом_агент: d.alt_agent || {} };
  }
  if (!карточка) return false;
  for (const x of (t.messages || [])) if (x !== m && x.pick13 && !x.pick13.закрыта) {
    livePickNoteЗакрыть13(x, t);
    x.pick13 = Object.assign({}, x.pick13, { закрыта: true });
  }
  m.pick13 = карточка;
  m.status = "done";
  m.plain13 = 0;
  liveThinkStop13(m);
  if (view === "chat") render("chat");
  const tid = liveIds.get(t);
  if (tid != null) {            // в историю нити: карточка переживёт перезагрузку
    api(M + "/threads/" + encodeURIComponent(tid) + "/note", { method: "POST", body: JSON.stringify({
      content: "Автовыбор: " + (карточка.вид === "agent" ? "подобран агент «" + карточка.агент.name + "»"
        : карточка.вид === "build" ? "сборка из навыков" : "нужно уточнить задачу"),
      meta: { auto_pick13: карточка } }) })
      .then((r) => { if (r && r.ok && r.id != null) m.pickNote13 = r.id; }).catch(() => null);
  }
  return true;
}
async function livePickRun13(mid, agentId) {
  const з = liveMsg13(mid); if (!з) return;
  const { m, t } = з;
  if (!m.pick13 || m.pick13.закрыта) return;
  const передача = m.handoverRun13 || null;
  const idАгента = decodeURIComponent(String(agentId || ""));
  const j = liveAIds13.indexOf(idАгента);
  if (j < 0) { notify12("Агент «" + idАгента + "» не в вашем каталоге — выберите другого в «Исполнителе»"); return; }
  livePickNoteЗакрыть13(m, t);
  m.i = j; m.pick13 = null; m.plain13 = 0; m.answer = ""; m.status = "running";
  m.started = Date.now(); m.phase13 = 0; m.step13 = String(m.q || "").slice(0, 48);
  liveThinkStart13(m);
  if (view === "chat" && c === t) render("chat");
  await liveRun13(m, t, { agent_id: idАгента, context: [liveCtx13(t), m.q].filter(Boolean).join("\n\n"), no_cache: false, handover_run_id: передача });
}
async function livePickChat13(mid) {
  const з = liveMsg13(mid); if (!з) return;
  const { m, t } = з;
  livePickNoteЗакрыть13(m, t);
  m.pick13 = null; m.answer = ""; m.status = "running"; m.plain13 = 1;
  m.started = Date.now(); m.phase13 = 0; m.step13 = String(m.q || "").slice(0, 48);
  liveThinkStart13(m);
  if (view === "chat" && c === t) render("chat");
  await liveStream13(m, t, m.handoverRun13 || null);
}
async function livePickBuild13(mid) {
  const з = liveMsg13(mid); if (!з) return;
  const { m, t } = з;
  const p = m.pick13 || {};
  const навыки = (p.навыки || []).slice();
  if (!навыки.length) { notify12("Собирать не из чего: оркестратор не назвал навыки"); return; }
  livePickNoteЗакрыть13(m, t);
  const имя = "Под задачу: " + String(p.текст || "").slice(0, 40);
  const r = await api(M + "/plan/build", { method: "POST", body: JSON.stringify({
    steps: навыки.map((skill) => ({ skill })), name: имя, task: p.текст || "",
    offered: навыки, manual: false }) }).catch((e) => ({ ok: false, error: e && e.message }));
  if (!r || r.ok === false || !r.agent_id) {
    notify12("Собрать не удалось: " + ((r && r.error) || "сервер не ответил"));
    return;
  }
  notify12(r.note || ("Собрано" + (r.editor === "added" ? " · добавлен редактор отчёта" : "") + " — запускаю"));
  await loadAgents().catch(() => null);
  const j = liveAIds13.indexOf(String(r.agent_id));
  m.i = Math.max(j, 0); m.pick13 = null; m.plain13 = 0; m.answer = ""; m.status = "running";
  m.started = Date.now(); m.phase13 = 0; m.step13 = String(p.текст || "").slice(0, 48);
  liveThinkStart13(m);
  if (view === "chat" && c === t) render("chat");
  await liveRun13(m, t, { agent_id: String(r.agent_id), context: [liveCtx13(t), p.текст || m.q].filter(Boolean).join("\n\n"), no_cache: false });
}
async function liveSend() {
  const t = c;
  if (preparing13.has(t) || t.uploading13) return notify12("Дождитесь загрузки файлов");
  const draft = (c.draft || "").trim();
  let q = draft;
  if (/^[\/$](report|отчет|отчёт)$/i.test(q)) {    // «$отчёт» — PDF последнего живого прогона
    c.draft = ""; render("chat"); return liveLastReport13();
  }
  const previous = t.messages.at(-1);
  const files = t.attachments13 || [];
  if (previous?.column13 && quizАктивен13(previous)) {
    const i = previous.column13.question.options.findIndex((o, j) => q === String(o.index) || q.toUpperCase() === String.fromCharCode(65 + j));
    if (i < 0) return notify12("Выберите колонку кнопкой или укажите её номер. Для другой задачи отмените расчёт");
    t.draft = "";
    return columnReply13(previous, t, i);
  }
  let intakeNotes, chatOnly = false;
  const plan = files.length ? intake(files, q, A[t.agent]?.[0] || "") : null;
  const answering = plan && previous?.intake13 === plan.key;
  const fresh = plan && (t.intakeKey13 !== plan.key || !q);
  if (answering) {
    if (!q) return notify12("Выберите действие или напишите свой вариант");
    const choice = previous.options13.find((text, i) => q === "АБВГД"[i] + ") " + text || q.toUpperCase() === "АБВГД"[i]);
    if (choice && !choice.startsWith("Подготовь ОДДС")) chatOnly = true;
    q = [choice || q, previous.original13].filter(Boolean).join(". ");
  }
  // выбрана цепочка («Ваши цепочки» чипом): отправка запускает ЕЁ — текст уходит контекстом,
  // чип снимается; параллельные поручения не трогаем (цепочка — режим этого поля)
  if (c.pipe13 != null) {
    const j = c.pipe13, ok = livePipelines13 && livePipelines13[j];
    c.pipe13 = null; c.pipeName13 = "";
    if (ok) { c.draft = ""; render("chat"); return livePipeRun13(j, q); }
    notify12("Цепочка уже недоступна — выберите её заново"); render("chat"); return;
  }
  if (!q && !c.files.length) return;
  // 15.12 · поле ввода НЕ блокируется на время работы агента: сообщения уходят параллельно,
  // каждое со своей строкой размышления (слово владельца «чат не блокируется»)
  preparing13.add(t);
  let sent13;
  try {
    // нить: если живой id ещё нет — создаём (заголовок из первых слов поручения)
    if (!liveIds.has(t)) {
      const т = await api(M + "/threads", { method: "POST", body: JSON.stringify({ title: (q || t.files.join(", ")).slice(0, 48) }) });
      liveIds.set(t, т.id);
      const скиллы = liveThrSkills13.get(t);    // выбранные до создания нити — доезжают с ней
      if (скиллы && скиллы.length) {
        liveThrSkills13.set(т.id, [...скиллы]);
        liveThrSkills13.delete(t);
        await api(M + "/threads/" + encodeURIComponent(т.id), { method: "PATCH", body: JSON.stringify({ skills: скиллы }) }).catch(() => null);
      }
      const тулы = t.draftTools13;      // инструменты разговора, выбранные до создания нити
      if (тулы && тулы.length) {
        liveThrTools13[String(т.id)] = [...тулы];
        delete t.draftTools13;
        prefSave13("abop113.chattools", liveThrTools13);
      }
      if (t.projectDraft13 != null) {               // чат родился внутри проекта — привязываем
        liveProj13.t[т.id] = t.projectDraft13; prefSave13("abop113.projects", liveProj13);
        t.projectDraft13 = null;
      }
    }
    if (!await flushFiles13(t) || c !== t || (t.draft || "").trim() !== draft) {
      if (!threads.includes(t)) { t.title ||= q.slice(0, 48) || "Черновик"; threads.unshift(t); refreshChBlock13(); }
      return;
    }
    preparing13.delete(t);
    if (plan) {
      const checked = intake(files, q, A[t.agent]?.[0] || "");
      if (checked.blocked && !chatOnly) {
        const title = q.slice(0, 48);
        t.messages.push({ id: ++_seq, plain13: 1, status: "done", title, q, files: [...t.files],
          answer: ["Расчёт ОДДС не запущен. Прикрепите карточку и отправьте поручение повторно.", ...checked.notes].join("\n"),
          intakeBlocked13: true });
        if (!threads.includes(t)) { t.title = title; threads.unshift(t); }
        if (view === "chat") render("chat");
        return;
      }
      if (fresh && !answering && checked.ask) {
        if (t.messages.some(x => x.status === "running")) return notify12("Дождитесь ответа или укажите действие с документами");
        const title = q || t.files.join(", ");
        if (!threads.includes(t)) { t.title = title.slice(0, 48); threads.unshift(t); }
        const prompt = { id: ++_seq, plain13: 1, status: "done", title, q: title, files: [...t.files],
          answer: intakeQuestion(checked), intake13: checked.key, original13: q, options13: checked.options };
        t.messages.push(prompt);
        t.draft = "";
        if (view === "chat") render("chat");
        return;
      }
      t.intakeKey13 = checked.key;
      if (fresh || answering || /оддс/i.test(q)) intakeNotes = checked.notes;
    }
    // живой агент выбран → настоящий прогон; «Без агента»/супервайзер → ответ модели стримом
    const jагент = (!c.team && c.agent >= 0 && liveAIds13[c.agent] != null) ? c.agent : -1;
    const m = { id: ++_seq, i: Math.max(jагент, 0), org: c.org, per: c.per, src: [...(c.src || [])],
      files: [...c.files], model: 0, q: q || c.files.join(", "), answer: "", status: "running",
      team: false, dept: dept, stage: 0, title: (q || c.files.join(", ")).slice(0, 55), cost: 0,
      started: Date.now(), phase13: 0, step13: (q || "").slice(0, 48) };
    sent13 = m;
    m.intakeNotes13 = intakeNotes;
    c.messages.push(m);
    liveThinkStart13(m);               // таймер тонкой строки размышления (без полного рендера)
    if (c.messages.length === 1) c.title = m.title;
    threads = [c, ...threads.filter((t) => t !== c)];
    c.draft = "";                       // чипы файлов НЕ чистим: они показывают контекст диалога
    if (view === "chat") render("chat");   // человек мог уйти с экрана за время создания нити — не тянем назад
    refreshChBlock13();

    const контекст = [liveCtx13(), m.q].filter(Boolean).join("\n\n");   // клиент/период — в промпт прогона
    // «Передать агенту»: черновик «Проверь результат №…» — результат этого прогона едет контекстом;
    // черновик стёрли и написали другое — передачи нет
    const передача = (c.handoverRun13 && /Проверь результат/.test(q)) ? c.handoverRun13 : null;
    m.handoverRun13 = передача;
    c.handoverRun13 = null;
    if (chatOnly) return await liveStream13(m, t, передача);
    if (jагент >= 0) {                          // ── прогон агента (очередь ABOP) ──
      await liveRun13(m, c, { agent_id: liveAIds13[jагент], context: контекст, no_cache: false, handover_run_id: передача });
      return;
    }
    // ── «Автовыбор» (-1): логика старого чата — вопрос → модель, действие → /orchestrate → карточка
    // подбора (кто подобран, альтернативы, сборка из навыков, уточнение). Автозапуска нет.
    // Кроме двух случаев, когда вопрос — разговор с методикой нити: слово вызова навыка («прожарь
    // меня») и открытая викторина (клик «А) …» — подбор уводил их в прогон агента.
    const последний = c.messages.at(-2);            // m уже в списке — допросом был предыдущий ответ
    const викторина = !!(последний && !последний.intake13 && последний.status === "done" && последний.answer && quiz13(последний.answer));
    const по_слову = (c.agent < 0 && !c.team && q) ? liveSkillByWord13(q) : null;
    if (по_слову) {
      await liveSkillAttach13(по_слову);
    } else if (c.agent < 0 && !c.team && q && !викторина) {
      // вопрос — переписка, не работа: чистый ответ модели, оркестратор не нужен
      if (!выглядитВопросом13(q)) {
        const d = await liveOrchestrate13(q, t);
        if (d && liveПоказатьПодбор13(m, t, q, d)) return;   // карточка: видно, кто подобран
        if (!d) {            // оркестратора нет — прежний путь /agents-match
          const j = await liveMatch13(q);
          if (j != null) {
            m.i = j;
            liveПоказатьПодбор13(m, t, q, { kind: "agent", agent_id: liveAIds13[j], agent_name: A[j][0] });
            return;
          }
        }
      }
    }

    await liveStream13(m, t, передача);
  } catch (e) {
    const последний = sent13;
    if (!последний) notify12("Не удалось отправить поручение. Повторите попытку");
    if (последний && последний.status === "running") {
      последний.status = "done";
      последний.answer = "Не вышло: " + (e && e.message || "сеть");
      последний.длит13 = последний.started ? Date.now() - последний.started : 0;
      liveThinkStop13(последний);
      последний.plain13 = 1;    // без прогона — без демо-ручек «Как получено?»
    }
    if (view === "chat") render("chat");
  } finally { if (!sent13) preparing13.delete(t); }
}

// ── старт живого слоя ────────────────────────────────────────────────────────────────────────────
// render живого слоя — с страховкой: упавший render (демо-данные мокапа, на которые больше нечего
// опереться) не должен оставлять человека на демо-слое; шапку, профиль и приветствие ставим и так
function liveRender13() {
  try { return render(view || "chat"); }
  catch (о) {
    console.error("старт: render отказал", о);
    try { patchProfile(); patchLanding13(); patchHeader13(); } catch (е) { console.error("старт: патчи отказали", е); }
  }
}

async function initLive() {
  ссоПодхват13();    // вход уже пройден через SSO-мост Coder — токены в cookie
  const me = await checkMe();
  if (!me.authed) { gate13(true); patchProfile(); loginModal(); return; }
  gate13(false);
  // ЛИЧНЫЕ СПИСКИ — ПЕРВЫМИ (localStorage → PG, 14.12): ниже initLive читает filter/urls
  // из localStorage и кормит projectNames из liveProj13 — к этому моменту серверные
  // значения уже должны лежать в localStorage (сервер сильнее, пустой сервер принимает
  // миграцию). Отказ ручки = живём на локальной копии, как раньше.
  await loadPrefs13();
  // рабочее место — ДО загрузчиков отдела (ИКА, задачи, исполнитель): они читают семью места
  await loadМесто13();
  // свёрнутый рейл — выбор человека, переживает перезапуск
  if (localStorage.getItem("abop113.railClosed") === "1") document.body.classList.add("closed");
  // контекст без клиента/периода — ДО загрузки истории: toMessages пишет эти индексы
  if (orgs.length < 3) { orgs.push("Без клиента"); liveNoOrg13 = orgs.length - 1; }
  // инвариант «clients[] той же длины, что orgs» (его держит loadClients13): в деградации
  // без реестра «Без клиента» попадает только в orgs — и clients[m.org] в route111state
  // читал undefined, роняя весь render (экран не открывается). Держим и здесь, сразу за
  // удлинением orgs (календарь ниже clients не трогает, но между ними инвариант не рвём).
  while (clients.length < orgs.length) clients.push({ live: false, stamp: "", rev: 0, pause: null, pauseWho: "" });
  // периоды: демо-месяцы мокапа («Ноябрь 2026»…) → живой календарь: текущий месяц и пять назад,
  // последним — «Любой». История тредов кладётся базой с «Любой» (toMessages), так что замена
  // массива безопасна и для уже загруженных сообщений.
  {
    const МЕС = ["январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь"];
    const календарь = [];
    for (let к = 0; к < 6; к++) { const d = new Date(); d.setMonth(d.getMonth() - к); календарь.push(МЕС[d.getMonth()][0].toUpperCase() + МЕС[d.getMonth()].slice(1) + " " + d.getFullYear()); }
    periods.splice(0, periods.length, ...календарь, "Любой");
    liveAnyPer13 = periods.length - 1;
  }
  // проекты — личный список: мокаповский экран «Проекты» рисует те же имена
  projectNames.length = 0; projectNames.push(...liveProj13.list);
  // переходы в системы и сохранённый фильтр реестра — личный выбор, переживает перезапуск
  const своиУрлы = ls13("abop113.urls", null);
  if (своиУрлы && Object.keys(своиУрлы).length) urls13 = своиУрлы;
  const фильтр = ls13("abop113.filter", null);
  if (фильтр) { saved = фильтр; rquery = String(фильтр.q || ""); rtype = +фильтр.t || 0; }
  // клиенты — ПЕРВЫМИ: их названия становятся строкой контекста чата (orgs) до загрузки
  // истории, иначе toMessages запишет индексы по демо-клиентам
  await loadClients13();
  // стартовый чат без контекста: мокаповский fresh() кладёт org:0 (демо «Ромашка»),
  // из-за чего строка контекста и liveCtx13 врут. Слово владельца 14.12: не выбран —
  // не показывать и не отправлять
  c.org = liveNoOrg13; c.per = liveAnyPer13;
  // демо-данные мокапа уходят: оставляем только то, что живое.
  // Отказ одного загрузчика не должен ронять старт: вошедший человек оставался на демо-слое
  // мокапа (жалоба 19.12 «вижу чужие чаты» — это была демо-лента мокапа поверх живого входа)
  await Promise.all([loadThreads(), loadAgents(), loadQueue(), loadSpend(), loadQuota13(), loadRuns(), loadSchedules(),
    loadFindings13(), loadIka13(), loadDeptTasks13(), loadSkills13(), loadPipelines13(), loadKb13(), loadRights13(),
    loadModel13(), loadTools13(), loadNorms13(), loadCaps13(), loadVer13()]
    .map((з) => Promise.resolve(з).catch((о) => console.warn("старт: загрузчик отказал", о))));
  loadSrc13();          // источники композера: КБ + клиенты (оба уже загружены выше)
  // Реестр уже доступен, пока остальные запросы старта догружаются.
  // Полный render закрыл бы открытую карточку (или её вложенную панель).
  const evidenceOpen = modal.open && (modal.querySelector('[data-a="export09"]')
    || layers111.some(({ node }) => node.querySelector('[data-a="export09"]')));
  if (!evidenceOpen) liveRender13();
  // очередь решений и прогоны приходят сами (раз в минуту) — и в фоне тоже: свёрнутая вкладка
  // ровно тот случай, когда нужны уведомления (звук, favicon, заголовок, уведомление ОС)
  livePollSeen13 = new Set((liveQueue || []).map((з) => String(з.id)));
  favicon13();
  void pushInit13();       // слои 2–3: разрешение браузера, service worker, досылка подписки
  setInterval(() => { void livePoll13(); }, 60000);
  // обновления: готовое/вышедшее подсвечивает кнопку в шапке и без клика
  try {
    window.ape && window.ape.updater && window.ape.updater.onStatus((ст) => {
      liveUpd13.ready = !!(ст && (ст.state === "ready" || ст.state === "manual"));
      patchHeader13();
    });
  } catch (e) { /* моста нет — кнопки тоже нет */ }
  // клик по уведомлению ОС в приложении: окно уже поднято — переходим в раздел
  try {
    window.ape && window.ape.os && window.ape.os.onOpen && window.ape.os.onOpen((куда) => {
      if (куда) act(куда);
    });
  } catch (e) { /* моста нет — некому открывать */ }
  pushПереход13();         // клик по push-уведомлению при закрытом окне: /desktop-ui/?go=…
}

// «Новый чат» мокапа кладёт черновик в threads — живой новый чат создаётся при отправке:
// черновик живёт в c, а тред на сервере появляется с первым поручением.
send = liveSend;

initLive();
// путь А: проверка бандла UI — первая через ~20 с, далее раз в 10 минут и при возврате на окно
setTimeout(liveUiCheck13, 20000);
setInterval(liveUiCheck13, 600000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) { void liveUiCheck13(); void livePoll13(); } });

