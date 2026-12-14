// core/wire113.js — живой слой мокап-оболочки v11.3 (разворот 14.12, слово владельца:
// «взять мокап полностью и прикрутить ручки там, где они есть»).
//
// Разделение труда: boot113.js (мокап) — ВСЯ вёрстка, примитивы, состояния, навигация;
// этот модуль — только данные и действия: вход, чаты, отправка (стрим), агенты, очередь
// решений, расход. Глобалы мокапа (threads, A, c, act, send, chrome, count) видны отсюда
// по имени (глобальная лексика классического скрипта) — их и подменяем.
//
// Правило слоя: не рисовать ничего своего, кроме живых чисел в мокаповские узлы.
// Чего в мокапе нет — не добавляем; чего нет на сервере — остаётся мокапом с пометкой.
const API = new URLSearchParams(location.search).get("api") || "http://127.0.0.1:8799";
const M = "/api/modules/chat";

// ── API-клиент ──────────────────────────────────────────────────────────────────────────────────
export async function api(path, opts = {}) {
  let r;
  try { r = await fetch(API + path, { headers: { "Content-Type": "application/json" }, ...opts }); }
  catch { throw Object.assign(new Error("движок недоступен"), { status: 0 }); }
  const txt = await r.text();
  let data = null;
  try { data = txt ? JSON.parse(txt) : null; } catch { data = null; }
  if (!r.ok) {
    const detail = (data && (data.error || data.detail || data.message)) || txt.slice(0, 200) || r.statusText;
    throw Object.assign(new Error(String(detail)), { status: r.status });
  }
  return data;
}

// ── состояние живого слоя ────────────────────────────────────────────────────────────────────────
let ME = null;
const liveIds = new WeakMap();      // мокаповский тред → живой id

// Конверсия живых сущностей в форму мокапа. Мокап рисует как умеет — наша задача,
// чтобы поля совпали, а не чтобы рисовалось по-своему.
function toThread(t) {
  const th = { agent: -1, title: t.title || "Новый чат", src: [], draft: "", files: [], messages: [] };
  liveIds.set(th, t.id);
  return th;
}
function toMessages(list) {
  const out = [];
  for (const m of (list || [])) {
    // i: 0 — мокаповский glyph()/chatCard() читают A[i][1]: индекса -1 («Автовыбор»)
    // у мокапа нет, рендер падает. Живой агент в сообщении пока не подставляем —
    // значок один на все сообщения, как в мокапе для супервайзера.
    const база = { i: 0, org: 0, per: 0, src: [], files: [], model: 0, status: "done", q: "", answer: "" };
    if (m.role === "user") out.push({ ...база, id: m.id, q: String(m.content || "") });
    else if (out.length && !out.at(-1).answer) { out.at(-1).answer = String(m.content || ""); out.at(-1).aid = m.id; }
    else out.push({ ...база, id: m.id, answer: String(m.content || "") });
  }
  return out;
}

// ── вход ────────────────────────────────────────────────────────────────────────────────────────
async function checkMe() {
  try { ME = await api("/api/auth/me"); } catch { ME = { authed: false }; }
  return ME;
}
function loginModal() {
  display8("Вход в ABOP", '<div class="note10">Ваш аккаунт живёт на сервере ABOP — те же чаты и'
    + ' прогоны будут на любой машине. Нажмите «Войти» и подтвердите вход в открывшемся окне.</div>'
    + '<div id="loginWait" style="display:none" class="note10">Ждём подтверждения входа…</div>',
    b("loginGo", "Войти через ABOP", "key", "primary"));
  const go = document.querySelector('[data-a="loginGo"]');
  if (!go) return;
  go.onclick = async () => {
    const wait = document.querySelector("#loginWait");
    if (wait) wait.style.display = "block";
    go.disabled = true;
    try { await api("/api/auth/login", { method: "POST", body: JSON.stringify({ запомнить: true }) }); }
    catch { /* окно уже могло открыться — поллим */ }
    const t0 = Date.now();
    const полл = setInterval(async () => {
      const me = await checkMe();
      if (me.authed || Date.now() - t0 > 300000) {
        clearInterval(полл);
        if (me.authed) { document.querySelector("#dlg")?.close(); await initLive(); }
      }
    }, 2000);
  };
}

// ── подмена данных ──────────────────────────────────────────────────────────────────────────────
async function loadThreads() {
  const р = await api(M + "/threads").catch(() => []);
  const список = Array.isArray(р) ? р : ((р || {})["threads"] || []);
  threads = список.map(toThread);        // мокаповский рендер «Недавних» и списка — сам
  refreshChBlock13();
}
async function loadAgents() {
  const р = await api(M + "/abop-agents").catch(() => []);
  const cards = Array.isArray(р) ? р : [];
  if (!cards.length) return;
  A.length = 0;
  A.push(...cards.map((a) => [a.name || "Агент", "agents", a.role || a.family || "", a.description || "", [], ""]));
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
render = (v) => { superRender(v); patchCounts(); patchProfile(); };
// Профиль в рейле мокапа захардкожен («Михаил Соколенко · Менеджмент») — вставляем живое имя
function patchProfile() {
  const btn = document.querySelector('#nav [data-a="profile"]');
  if (!btn || !ME || !ME.authed) return;
  const имя = ME.name || ME.user || "Вы";
  const инициалы = имя.split(/\s+/).map((w) => w[0]).slice(0, 2).join("").toUpperCase();
  const подпись = ME.department || ME.roles?.[0] || "";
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
}

// ── журнал прогонов (мокаповская вёрстка, живые записи) ────────────────────────────────────────
// runsList13 — глобальная функция мокапа: журнал «Прогонов» строит по all() (сообщениям чатов).
// Подменяем её на живую: записи сервера конвертируем в форму мокапа, строки и фильтры
// (agent13/client13/state13/поиск q13) остаются мокаповскими. Индекс агента в A считаем
// лениво — при рендере A уже загружена (initLive).
let liveRuns = null;                     // null — не грузили; [] — на сервере пусто
async function loadRuns() {
  const р = await api("/api/modules/runs/list?limit=60").catch(() => null);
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
}
const superRunsList13 = runsList13;
runsList13 = () => {
  if (liveRuns) {
    for (const m of liveRuns) m.i = aIndexOf(m.aid);
    // те же условия, что у мокапа, но по живым записям; карточка живого прогона и
    // PDF-экспорт — следующие шаги, кнопки под них пока не рисуем
    const ф = liveRuns.filter((m) => (agent13 < 0 || m.i === agent13)
      && (client13 < 0 || m.org === client13)
      && (!rtype || [false, false, ready(m), m.status === "stopped", m.status === "review"][rtype])
      && [m.q, m.id, m.aid].join(" ").toLowerCase().includes(rquery.toLowerCase()));
    // № — хвост-хеш живого id («run-…-3561df» → «3561df»): у мокапа номер короткий
    const но = (id) => { const s = String(id).split("-"); return s.length > 2 ? s.at(-1) : s[0]; };
    return ф.map((m) => log13("detail:" + m.id, m.title,
      "№" + но(m.id) + " · " + m.aid + (дата(m.created) ? " · " + дата(m.created) : ""),
      m.runState === "partial" ? "gold13" : "green13",
      badge(m) + '<span class="currency">' + money(m.cost) + "</span>")).join("")
      || empty("По этим условиям прогонов нет.");
  }
  return superRunsList13();             // живых нет — демо-журнал мокапа (гость)
};
function aIndexOf(имя) { for (let i = 0; i < A.length; i++) if (A[i][0] === имя) return i; return 0; }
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
  if (!р) return;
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

// ── кабинет: живые расписания в мокаповской вёрстке ────────────────────────────────────────────
// Ручки вкл/выкл расписания на сервере нет (только создать/удалить) — строка живая, а переключение
// остаётся за веб-платформой: клик по строке говорит это словами. Остальные боксы кабинета
// (системы, личная база) — мокап: живых ручек у сайдкара для них нет.
let liveSchedules = null;               // null — не грузили; [] — расписаний нет
async function loadSchedules() {
  const р = await api("/api/modules/agents/schedules").catch(() => null);
  if (!Array.isArray(р)) return;
  liveSchedules = р;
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
  page13("Кабинет", out("privacy111", "Обработка данных", "shield") + ln("profile", "Настройки", "gear"),
    liveSpendRail() + box10("Системы", systems13.map((s, j) => {
      let on = j === 0 ? clients.some((x) => x.live) : j === 1 ? sourceSet : !!urls13[j];
      let note = on ? (j === 1 ? "Выгрузка · " + box.length + " документов"
        : j === 0 ? "Срез · " + clients.find((x) => x.live)?.stamp : "Переход настроен")
        : "Подключениями управляет администратор в вебе";
      return '<div class="client14">' + row10("<b>" + esc(s) + "</b>" + sp
        + '<small class="' + (on ? "ok" : "warn") + '">' + (on ? "Подключён" : "Нет связи") + "</small>")
        + help8(note) + "</div>";
    }).join(""), b("sys13", "Переходы", "ext", "link", "Настроить переходы в системы"), "control")
    + box10("Личная база знаний", help8("Заметки и файлы, доступные только вам. Агент использует их, когда вы попросите, — в расчёты они не попадают.")
      + row10(ln("knowledge111", "Мои материалы", "clip") + ln("templates", "Мои шаблоны", "doc")), "", "cabinet")
    + box10("Мои расписания", liveSchedules.map((s, x) =>
      entry("schedInfo:" + x, String(s.agent || "агент"), schedDesc(s), "clock", "", s.enabled !== false ? "on" : ""))
      .join("") || empty("У вас нет расписаний. Создайте правило в «Автоматизациях»."),
      ln("go:auto", "Все автоматизации"), "", "clock"));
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
    + (находки.length ? "<b>Находки</b>" + находки.map((f, x) => log13("findingInfo:" + x,
      String(f["проверка"] || f["наблюдение"] || "находка"),
      String(f["правило"] || "") + (f["поле"] ? " · " + f["поле"] : "") + (f["класс"] ? " · " + f["класс"] : ""),
      ok ? "green13" : "gold13",
      f["сумма"] != null ? '<span class="currency">' + money(+f["сумма"] || 0) + "</span>" : "")).join("")
      : empty("Находок нет — прогон чистый."))
    + help8("Навыков: " + ((d.skill_outputs || []).length) + " · доставка: "
      + ((d.delivery || []).length) + " шаг(ов)"),
    ln("origin13:" + id, "К диалогу", "chat"));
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

// ── результаты: готовые живые прогоны вместо демо-отчётов ──────────────────────────────────────
// Мокаповский filterRows() строит «Результаты» по results() (демо-сообщения). Для живого слоя —
// те же записи журнала в вёрстке результатов (entry с иконкой документа). Вкладки: «Отчёты» —
// чистые прогоны, «Сводки» — с замечаниями, «Избранное» — ручки на сервере нет, пусто.
const superFilterRows = filterRows;
filterRows = () => {
  if (view !== "results" || !liveRuns) return superFilterRows();
  let ms = liveRuns.filter((m) => [m.q, m.id, m.aid].join(" ").toLowerCase().includes(rquery.toLowerCase()));
  if (tab === 1) ms = ms.filter((m) => m.runState !== "partial");
  if (tab === 2) ms = ms.filter((m) => m.runState === "partial");
  if (tab === 3) ms = [];
  return ms.map((m) => entry("result:" + m.id, m.title,
    m.aid + " · №" + String(m.id).split("-").at(-1) + (дата(m.created) ? " · " + дата(m.created) : ""),
    "doc", m.runState === "partial" ? tag("Неполные данные") : tag("Проверено"))).join("")
    || empty("Результатов нет — запустите агента в чате.");
};

// ── расходы: живые числа вместо демо-квоты ─────────────────────────────────────────────────────
// Квоты на сервере нет (назначает администратор в вебе) — показываем факт за сутки из runs/spend;
// список списаний — живые прогоны с ценами. Полоса демо-квоты уходит.
function liveSpendRail() {
  const факт = Math.round((spend && spend["всего_руб"]) || 0);
  const уход = Math.round((spend && spend["уход_руб"]) || 0);
  return '<section class="stack rail11"><div class="row"><b>Расход за сутки</b>' + sp
    + "<small>" + (spend ? "факт" : "…") + "</small></div><h2>" + факт + " ₽</h2>"
    + help8("Свой бокс · " + уход + " ₽ · квоту назначает администратор в вебе") + "</section>";
}
function liveBudget() {
  display8("Расходы", liveSpendRail()
    + help8("Списания по вашим прогонам (последние " + liveRuns.length + ")")
    + liveRuns.map((m) => entry("detail:" + m.id, m.aid + " · №" + String(m.id).split("-").at(-1)
      + (дата(m.created) ? " · " + дата(m.created) : ""), money(m.cost), "ruble")).join("")
    || empty("Списаний пока нет."),
    out("csv13", "Экспорт CSV", "download"));
}

// ── живые действия (перехват роутера мокапа) ────────────────────────────────────────────────────
const superAct = act;
act = (key) => { if (liveAct(key)) return; return superAct(key); };
function liveAct(key) {
  const [a, n] = key.split(":");
  if (a === "thread") { const i = +n; const t = threads[i]; if (t && liveIds.has(t)) { void openThread(i); return true; } }
  if (key === "send") { void liveSend(); return true; }
  if (key === "budget" && liveRuns) { liveBudget(); return true; }
  if (key === "csv13" && liveRuns) {
    const строки = [["id", "агент", "дата", "стоимость, ₽", "итог"]]
      .concat(liveRuns.map((m) => [m.id, m.aid, m.created, m.cost,
        m.runState === "partial" ? "замечания" : "проверено"]));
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
  if (a === "schedInfo" && liveSchedules) {
    notify12("Включение и удаление расписания — в веб-платформе ABOP");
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
  if (a === "origin13") { void liveOrigin(n); return true; }
  if (a === "findingInfo") { return true; }        // строка находки: расшифровки пока нет
  if (a === "fold") {
    // сворот рейла — выбор человека: сохраняем ПОСЛЕ мокаповского toggle (возвращает false,
    // мокап сам переключает body.closed), при старте применяем обратно
    setTimeout(() => { try { localStorage.setItem("abop113.railClosed", document.body.classList.contains("closed") ? "1" : "0"); } catch {} }, 0);
    return false;
  }
  return false;                        // не наше — мокап разрулит сам
}
async function openThread(i) {
  const t = threads[i];
  if (!t) return;
  const id = liveIds.get(t);
  const история = await api(M + "/threads/" + id + "/messages").catch(() => []);
  t.messages = toMessages(история);
  c = t; render("chat");
}

let _seq = 900000;                     // живые id сообщений — из ответов; временные — отсюда
async function liveSend() {
  const q = (c.draft || "").trim();
  if (!q || c["живойОтправка"]) return;
  c["живойОтправка"] = true;
  try {
    // нить: если живой id ещё нет — создаём (заголовок из первых слов поручения)
    if (!liveIds.has(c)) {
      const т = await api(M + "/threads", { method: "POST", body: JSON.stringify({ title: q.slice(0, 48) }) });
      liveIds.set(c, т.id);
    }
    const m = { id: ++_seq, i: 0, org: 0, per: 0, src: [], files: [], model: 0, q, answer: "", status: "running" };
    c.messages.push(m);
    if (c.messages.length === 1) c.title = q.slice(0, 55);
    threads = [c, ...threads.filter((t) => t !== c)];
    c.draft = ""; c.files = [];
    render("chat");
    refreshChBlock13();

    // стрим ответа: токены приходят кусками — ответ растёт, перерисовка по таймеру
    const resp = await fetch(API + M + "/threads/" + liveIds.get(c) + "/send-stream", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ prompt: q }),
    });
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
        if (d && d["delta"]) m.answer += d["delta"];
        if (d && d["message_id"]) m.id = d["message_id"];
        if (d && d["error"]) throw Object.assign(new Error(String(d["message"] || d["error"])), { status: 502 });
      }
      if (!таймер) таймер = setTimeout(перерисовать, 180);
    }
    if (таймер) { clearTimeout(таймер); таймер = null; }
    m.status = "done";
    render("chat");
  } catch (e) {
    const последний = c.messages.at(-1);
    if (последний && последний.status === "running") {
      последний.status = "done";
      последний.answer = "Не вышло: " + (e && e.message || "сеть");
    }
    render("chat");
  } finally { c["живойОтправка"] = false; }
}

// ── старт живого слоя ────────────────────────────────────────────────────────────────────────────
async function initLive() {
  const me = await checkMe();
  if (!me.authed) { loginModal(); return; }
  // свёрнутый рейл — выбор человека, переживает перезапуск
  if (localStorage.getItem("abop113.railClosed") === "1") document.body.classList.add("closed");
  // демо-данные мокапа уходят: оставляем только то, что живое
  await Promise.all([loadThreads(), loadAgents(), loadQueue(), loadSpend(), loadRuns(), loadSchedules()]);
  render(view || "chat");
}

// «Новый чат» мокапа кладёт черновик в threads — живой новый чат создаётся при отправке:
// черновик живёт в c, а тред на сервере появляется с первым поручением.
send = liveSend;

initLive();
