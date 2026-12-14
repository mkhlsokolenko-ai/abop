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
const liveAIds13 = [];              // A[j] → agent_id (живые агенты; для запуска из чата)
const liveMsgRun13 = new Map();     // id сообщения → {run_id, agent_id, agent_name} (карточка прогона)
const liveJob13 = new Map();        // id сообщения → {job_id, agent_id, thread_id} (идущий прогон)
const liveAttIds13 = new Map();     // имя файла → id вложения (DELETE при снятии чипа)
const pendFiles13 = new Map();      // черновик без нити → [{name, file}] (загрузятся с первым поручением)
let pendProject13 = null;           // проект, прицепленный к будущему чату (найдёт нить при первой отправке)

// Конверсия живых сущностей в форму мокапа. Мокап рисует как умеет — наша задача,
// чтобы поля совпали, а не чтобы рисовалось по-своему.
function toThread(t) {
  const th = { agent: 0, title: t.title || "Новый чат", src: [], draft: "", files: [], messages: [] };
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
    if (m.role === "user") out.push({ ...база, id: m.id, q: String(m.content || "") });
    else if (ra) {
      const пр = { runState: ra.verdict && ra.verdict.ok === true ? "clean" : ra.verdict && ra.verdict.ok === false ? "partial" : null,
        cost: +(ra.cost_rub || 0), i: Math.max(aIndexOf(ra.agent_name || ra.agent_id), 0) };
      const цель = out.length && !out.at(-1).answer ? out.at(-1) : null;   // ответ на своё поручение
      const idСообщ = цель ? цель.id : m.id;
      liveMsgRun13.set(idСообщ, { run_id: ra.run_id, agent_id: ra.agent_id, agent_name: ra.agent_name });
      if (цель) { цель.answer = String(m.content || ""); цель.aid = m.id; Object.assign(цель, пр); }
      else out.push({ ...база, id: m.id, answer: String(m.content || ""), ...пр });
    }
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
let liveAgents13 = false;              // A живая → меню исполнителя строим по семьям
// Слот 0 — «Ассистент»: просто ответ модели (send-stream), без прогона и контекста.
// Мокап рисует автора карточки как A[i][0], а сообщения без агента имеют i=0 — раньше
// слот 0 занимал первый агент каталога, и ВСЕ ответы (и старая история) подписывались
// его именем («Методолог НСИ»). Теперь i=0 — честный «Ассистент», живые агенты — с 1.
const АССИСТЕНТ13 = ["Ассистент", "chat", "Ответ модели без прогона", "Просто спросить — стрим ответа, лимит по режиму композера", [], "", ""];
let liveNoOrg13 = 0;                   // orgs: «Без клиента» (контекст живого чата пуст)
let liveAnyPer13 = 0;                  // periods: «Любой»
async function loadAgents() {
  const р = await api(M + "/abop-agents").catch(() => []);
  const cards = Array.isArray(р) ? р : [];
  if (!cards.length) return;
  A.length = 0;
  A.push(АССИСТЕНТ13);
  // 7-й слот — ключ семьи (management/audit/finance…): мокап его не читает, а меню
  // исполнителя режет список по отделу (слово владельца 14.12: «по отделу/семье»)
  A.push(...cards.map((a) => [a.name || "Агент", "agents", a.role || a.family || "", a.description || "", [], "", a.family || ""]));
  liveAIds13.length = 0;
  liveAIds13.push(undefined);          // 0 = Ассистент: liveAIds13[0] != null → false → send-stream
  liveAIds13.push(...cards.map((a) => a.id));
  // контекст без клиента: мокаповские orgs/periods всегда рисуют строку карточки —
  // добавляем честные «Без клиента» и «Любой» (массивы const — расширяем содержимое)
  if (orgs.length < 3) { orgs.push("Без клиента"); liveNoOrg13 = orgs.length - 1; }
  if (periods.length < 4) { periods.push("Любой"); liveAnyPer13 = periods.length - 1; }
  liveAgents13 = true;
}

// ── меню исполнителя (живой 'pick'): список по семье отдела, сброс контекста, вопрос без агента ──
// Мокаповское меню катало́г всех A без разбора. Здесь: «Спросить без агента» (ответ модели,
// прогон не запускается — как в прежнем чате), супервайзер отдела, агенты СВОЕЙ семьи сверху,
// чужие — под «Другие отделы». Иконка сверху сбрасывает контекст поручения не выходя из меню.
const ДЕПТ_СЕМЬЯ = ["management", "audit", "finance"];   // порядок deptNames мокапа
function livePick13() {
  const семья = ДЕПТ_СЕМЬЯ[dept] || "";
  const ряд = (j) => entry("use:" + j, A[j][0], A[j][2] || A[j][3] || "", A[j][1], "", !c.team && c.agent === j ? "on" : "");
  const свои = [], чужие = [];
  A.forEach((t, j) => { if (j) ((t[6] || "") === семья ? свои : чужие).push(j); });   // 0 — Ассистент, он выше
  display8("Исполнитель",
    row10(b("ctxReset13", "Сбросить контекст", "refresh", "outline",
      "Исполнитель, клиент, период и источники — к начальным значениям"))
    + entry("use:-1", "Спросить без агента", "Чистый ответ модели · клиент, период и источники сбросятся", "chat", "", !c.team && c.agent <= 0 ? "on" : "")
    + entry("teamLive13:" + dept, "Супервайзер · " + deptNames[dept], "Поручение отдела — распределит супервайзер", "agents", "", c.team ? "on" : "")
    + "<b>Агенты отдела · " + esc(deptNames[dept]) + " · " + свои.length + "</b>"
    + (свои.map(ряд).join("") || empty("В этом отделе доступных агентов нет — загляните в «Другие отделы»."))
    + (чужие.length ? '<details style="margin-top:10px"><summary style="cursor:pointer;font-size:12.5px;color:var(--text-2)">Другие отделы · ' + чужие.length + "</summary>"
      + чужие.map(ряд).join("") + "</details>" : ""),
    ln("go:agents", "Все агенты") + ln("departments", "Сменить отдел", "board"));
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
render = (v) => { superRender(v); patchCounts(); patchProfile(); patchLanding13(); };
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
// лендинг «Быстрый старт»: карточки рисуются мокапом с демо-заголовками/подписями —
// подменяем тексты в тех же узлах на имя и описание живого агента
function patchLanding13() {
  if (!liveAgents13 || view !== "chat" || c.messages.length) return;
  document.querySelectorAll(".scenarios111 .quick").forEach((el) => {
    const i = +((el.getAttribute("data-a") || "").split(":")[1] || 0);
    if (!(i > 0) || !A[i]) return;
    const з = el.querySelector("b"), п = el.querySelector("small");
    if (з) з.textContent = A[i][0];
    if (п) п.textContent = String(A[i][3] || A[i][2] || "").slice(0, 90);
  });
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
      + ((d.delivery || []).length) + " шаг(ов)")
    + entry("handover13:" + id, "Передать агенту", "Черновик поручения в чате", "agents")
    + entry("linkProject13:" + id, "Проект",
      liveProj13.r[String(id)] != null ? projectNames[liveProj13.r[String(id)]] || "проект" : "Выберите проект", "cabinet"),
    ln("origin13:" + id, "К диалогу", "chat") + out("pdf13:" + id, "Отчёт PDF", "download")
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

// ── результаты: готовые живые прогоны вместо демо-отчётов ──────────────────────────────────────
// Мокаповский filterRows() строит «Результаты» по results() (демо-сообщения). Для живого слоя —
// те же записи журнала в вёрстке результатов (entry с иконкой документа). Вкладки: «Отчёты» —
// чистые прогоны, «Сводки» — с замечаниями, «Избранное» — личный список в localStorage
// (звезда в карточке прогона; ручки на сервере нет, данные живут в браузере).
const superFilterRows = filterRows;
filterRows = () => {
  if (view !== "results" || !liveRuns) return superFilterRows();
  let ms = liveRuns.filter((m) => [m.q, m.id, m.aid].join(" ").toLowerCase().includes(rquery.toLowerCase()));
  if (tab === 1) ms = ms.filter((m) => m.runState !== "partial");
  if (tab === 2) ms = ms.filter((m) => m.runState === "partial");
  if (tab === 3) ms = ms.filter((m) => liveStars13.has(String(m.id)));
  return ms.map((m) => entry("result:" + m.id, m.title,
    m.aid + " · №" + String(m.id).split("-").at(-1) + (дата(m.created) ? " · " + дата(m.created) : ""),
    "doc", m.runState === "partial" ? tag("Неполные данные") : tag("Проверено"))).join("")
    || empty(tab === 3 ? "В избранном пусто — звезда ставится в карточке прогона." : "Результатов нет — запустите агента в чате.");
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

// ── личные списки (localStorage): избранное прогонов, шаблоны, проекты ─────────────────────────
// Ручек под них на сервере нет — это организация человека в его браузере (как свёрнутый рейл
// и режим ×3). Вёрстка и места — мокаповские: экран «Проекты», меню «Шаблоны», вкладка
// «Избранное» в «Результатах», карточка прогона («☆ В избранное», «Передать агенту», «Проект»).
function ls13(ключ, дефолт) { try { const v = JSON.parse(localStorage.getItem(ключ)); return v ?? дефолт; } catch { return дефолт; } }
function lsSave13(ключ, v) { try { localStorage.setItem(ключ, JSON.stringify(v)); } catch {} }
const liveStars13 = new Set(ls13("abop113.stars", []));   // run_id → в избранном
let liveTpl13 = ls13("abop113.tpl", []);                  // [{q, ag, an}] — текст поручения + агент
let liveChFlags13 = ls13("abop113.chflags", {});          // thread_id → {star, pin} — чат в «Недавних»
let liveProj13 = ls13("abop113.projects", null) || { list: [], t: {}, r: {} };
//   list — названия проектов (кормят мокаповский projectNames), t — thread_id → проект, r — run_id → проект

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
    projectNames.map((t, x) => entry("assignP13:" + x + ":" + цель, t, "", "cabinet")).join("")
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
  // Меню исполнителя: живое (по семьям, с сбросом контекста), пока A живая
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
  if ((a === "scenario111" || a === "start") && liveAgents13 && A[+n] && +n > 0) {
    choose(+n);
    notify12("Исполнитель «" + A[+n][0] + "» — напишите поручение");
    return true;
  }
  if (a === "teamLive13") {
    c.team = !(c.team && c.dept === +n);
    c.dept = +n;
    if (c.team) c.agent = -1;
    focusChat();
    return true;
  }
  if (key === "ctxReset13") {
    Object.assign(c, { team: false, agent: 0, org: liveNoOrg13, per: liveAnyPer13, src: [], manual: false, basis: null, project: null });
    notify12("Контекст сброшен: исполнитель, клиент, период, источники");
    if (view === "chat") render("chat");
    livePick13();
    return true;
  }
  // ── вложения: скрепка и снятие чипа (файл уходит из контекста диалога на сервере) ──
  if (a === "file" && ME && ME.authed) { liveAttachPick13(); return true; }
  if (a === "rm") {
    const имя = c.files && c.files[+n];
    const id = имя != null ? liveAttIds13.get(имя) : undefined;
    if (id === undefined && !(pendFiles13.get(c) || []).some((x) => x.name === имя)) return false;  // демо-чип — мокап сам
    if (id != null) void api(M + "/threads/" + liveIds.get(c) + "/files/" + id, { method: "DELETE" }).catch(() => {});
    else { const q = pendFiles13.get(c); const k = q.findIndex((x) => x.name === имя); if (k >= 0) q.splice(k, 1); }
    c.files.splice(+n, 1);
    if (view === "chat") render("chat");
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
        + entry("linkProject13:" + инфо.run_id, "В проект",
          liveProj13.r[String(инфо.run_id)] != null ? projectNames[liveProj13.r[String(инфо.run_id)]] || "проект" : "Выберите проект", "cabinet")
        + entry("result:" + n, "Карточка прогона", "Находки, деньги, токены", "board"),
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
  if (key === "lastReport" && liveMsgRun13.size) { liveLastReport13(); return true; }
  if (key === "pdf13") { void livePdf13(n); return true; }
  // ── личные списки: звезда, «Передать агенту», шаблоны, проекты ──
  if (a === "lstar13") {
    const k = String(n); const был = liveStars13.has(k);
    if (был) liveStars13.delete(k); else liveStars13.add(k);
    lsSave13("abop113.stars", [...liveStars13]);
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
    focusChat();
    return true;
  }
  if (a === "saveTpl13") {
    const m = all().find((x) => x.id === +n); const инфо = liveMsgRun13.get(+n);
    if (!m || !инфо) return false;
    if (!liveTpl13.some((r) => r.q === m.q)) {
      liveTpl13.push({ q: m.q, ag: инфо.agent_id, an: инфо.agent_name || "" });
      lsSave13("abop113.tpl", liveTpl13);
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
    liveProj13.list = [...projectNames]; lsSave13("abop113.projects", liveProj13);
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
    lsSave13("abop113.projects", liveProj13);
    document.querySelector("#dlg")?.close();
    notify12((цель === "c" ? "Диалог" : "Результат") + " в проекте «" + (projectNames[п] || "проект") + "»");
    return true;
  }
  if (a === "project" && liveRuns) { liveProject13(+n); return true; }
  if (a === "projectChat13") {                   // новый чат проекта: нить родится с первым поручением
    pendFiles13.delete(c);
    superAct("new");
    pendProject13 = +n;
    document.querySelector("#dlg")?.close();
    focusChat();
    notify12("Новый чат проекта «" + (projectNames[+n] || "проект") + "» — напишите поручение");
    return true;
  }
  // ── треды: переименование и удаление в панели «Все чаты» ──
  if (a === "renCh" && threads[+n] && liveIds.has(threads[+n])) { liveRenameModal13(+n); return true; }
  if (a === "autotitle13" && threads[+n] && liveIds.has(threads[+n])) { void liveAutotitle13(+n); return true; }
  if (a === "renSave13" && threads[+n] && liveIds.has(threads[+n])) { void liveRename13(+n); return true; }
  if (a === "delCh" && threads[+n] && liveIds.has(threads[+n])) {
    display8("Удалить чат?",
      help8("«" + (threads[+n].title || "Новый чат") + "» и вся переписка будут удалены безвозвратно."),
      b("delSure13:" + n, "Удалить", "close", "warnBtn13") + out("close", "Отмена"));
    return true;
  }
  if (a === "delSure13" && threads[+n] && liveIds.has(threads[+n])) { void liveDelete13(+n); return true; }
  // звезда/булавка живого чата — личные, переживают перезагрузку (мокап держал их в памяти)
  if ((a === "starCh" || a === "pinCh") && threads[+n] && liveIds.has(threads[+n])) {
    const t = threads[+n]; const f = liveChFlags13[liveIds.get(t)] || (liveChFlags13[liveIds.get(t)] = {});
    if (a === "starCh") t.star = f.star = !f.star; else t.pin = f.pin = !f.pin;
    lsSave13("abop113.chflags", liveChFlags13);
    refreshChBlock13(); if (chOpen13) chRender13();
    return true;
  }
  // новый чат: чистый разговор с Ассистентом (без демо-команды и «подключённого» клиента),
  // черновик без нити и его неприкаянные файлы уходят вместе
  if ((a === "new" || a === "clear") && ME && ME.authed) {
    pendFiles13.delete(c);
    superAct(key);                        // мокап: черновик в threads + fresh()
    c.team = false; c.agent = 0; c.org = liveNoOrg13; c.per = liveAnyPer13;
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
  // догнать прогоны, чей опрос оборвался (вкладку закрыли до ответа) — карточки доедут в историю
  const дог = await api(M + "/threads/" + id + "/catchup").catch(() => null);
  const [история, файлы] = await Promise.all([
    api(M + "/threads/" + id + "/messages").catch(() => []),
    api(M + "/threads/" + id + "/files").catch(() => []),
  ]);
  t.messages = toMessages(история);
  // вложения нити = то, что сейчас в контексте разговора (чипы в композере)
  t.files = (файлы || []).map((f) => f.name);
  liveAttIds13.clear();
  (файлы || []).forEach((f) => liveAttIds13.set(f.name, f.id));
  c = t; render("chat");
}

let _seq = 900000;                     // живые id сообщений — из ответов; временные — отсюда

// ── запуск живого агента из чата (главная возвращённая ручка) ────────────────────────────────────
// Через очередь ABOP: run-agent → 202 job_id → поллинг run-job (место в очереди, отмена),
// готовая карточка дописывается в тред сервером. Старый ABOP отвечает done сразу.
async function liveRun13(m, t, { agent_id, context, no_cache }) {
  const thread_id = liveIds.get(t);
  const r = await api(M + "/threads/" + thread_id + "/run-agent", {
    method: "POST", body: JSON.stringify({ agent_id, context, no_cache: !!no_cache, deliver: "", scope: {} }),
  }).catch((e) => ({ ok: false, error: e && e.message }));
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
  m.answer = runText13(run);
  if (run.run_id) liveMsgRun13.set(m.id, { run_id: run.run_id, agent_id: run.agent_id, agent_name: run.agent_name });
  const ждёт = (run.delivery || []).some((d) => d.mode === "awaiting_hitl");
  notify12(ждёт ? "Агент подготовил внешнее действие — подтвердите в «Решениях»"
    : "Агент завершил: находок " + (run.findings_total ?? 0));
  if (view === "chat") render("chat");
}
function failRun13(m, текст, отменено) {
  liveJob13.delete(m.id);
  if (отменено) { m.status = "stopped"; m.reason = текст; }
  else { m.status = "done"; m.answer = "Не вышло: " + текст; }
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
const b64_13 = (blob) => new Promise((ok) => {
  const fr = new FileReader(); fr.onload = () => ok(String(fr.result).split(",")[1] || ""); fr.readAsDataURL(blob);
});
function liveAttachPick13() {
  const inp = document.createElement("input");
  inp.type = "file"; inp.multiple = true;
  inp.onchange = async () => {
    const files = [...(inp.files || [])];
    let счёт = 0;
    for (const f of files) {
      if (liveIds.has(c)) {
        const r = await api(M + "/threads/" + liveIds.get(c) + "/attach-file", {
          method: "POST", body: JSON.stringify({ name: f.name, data_b64: await b64_13(f) }),
        }).catch(() => null);
        if (!r || !r.ok) { notify12("Файл «" + f.name + "» не прикрепился: " + ((r && r.error) || "сеть")); continue; }
        liveAttIds13.set(f.name, r.id);
      } else {                                  // нити ещё нет — файлы доедут с первым поручением
        if (!pendFiles13.has(c)) pendFiles13.set(c, []);
        pendFiles13.get(c).push({ name: f.name, file: f });
      }
      c.files.push(f.name); счёт++;
    }
    if (счёт) notify12(счёт > 1 ? "Прикреплено файлов: " + счёт : "Файл в контексте диалога");
    if (view === "chat") render("chat");
  };
  inp.click();
}
async function flushFiles13(id) {
  const очередь = pendFiles13.get(c) || [];
  pendFiles13.delete(c);
  for (const { name, file } of очередь) {
    const r = await api(M + "/threads/" + id + "/attach-file", {
      method: "POST", body: JSON.stringify({ name, data_b64: await b64_13(file) }),
    }).catch(() => null);
    if (r && r.ok) liveAttIds13.set(name, r.id);
    else notify12("Файл «" + name + "» не прикрепился: " + ((r && r.error) || "сеть"));
  }
}

// ── PDF прогона и «Сделать регулярным» — живые аналоги демо-кнопок мокапа ────────────────────────
async function livePdf13(run_id) {
  notify12("Собираем PDF…");
  const r = await api("/api/modules/agents/report/" + encodeURIComponent(run_id), {
    method: "POST", body: JSON.stringify({}),
  }).catch(() => null);
  if (!r || !r.ok) return notify12("Не вышло: " + ((r && r.error) || "сеть"));
  notify12("PDF сохранён в «Загрузки»: " + r.path);
}
function liveLastReport13() {                   // «/отчёт» и навык — по последнему живому прогону чата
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

// ── треды: переименование/удаление в панели «Все чаты» (возврат утерянного) ──────────────────────
const superChRender13 = chRender13;
chRender13 = () => {
  superChRender13();
  // поверх мокаповских строк: ✎ и ✕ только у живых чатов
  const список = document.querySelector("#chList13");
  if (!список) return;
  список.querySelectorAll(".history").forEach((строка) => {
    const btn = строка.querySelector('[data-a^="thread:"]');
    const mark = строка.querySelector(".mark");
    if (!btn || !mark) return;
    const j = +btn.dataset.a.split(":")[1];
    const t = threads[j];
    if (!t || !liveIds.has(t)) return;
    mark.insertAdjacentHTML("afterbegin",
      '<span data-a="renCh:' + j + '" role="button" tabindex="-1" class="star13" title="Переименовать чат">✎</span>'
      + '<span data-a="delCh:' + j + '" role="button" tabindex="-1" class="star13" title="Удалить чат">✕</span>');
  });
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
async function liveDelete13(j) {
  const t = threads[j];
  try { await api(M + "/threads/" + liveIds.get(t), { method: "DELETE" }); }
  catch (e) { return notify12("Не вышло: " + (e && e.message || "сеть")); }
  document.querySelector("#dlg")?.close();
  threads = threads.filter((x) => x !== t);
  if (c === t) { c = threads[0] || fresh(); render(view === "chat" ? "chat" : view); }
  refreshChBlock13();
  if (chOpen13) chRender13();
  notify12("Чат удалён");
}

async function liveSend() {
  const q = (c.draft || "").trim();
  if (/^\/(report|отчет|отчёт)$/i.test(q)) {    // «/отчёт» — PDF последнего живого прогона
    c.draft = ""; render("chat"); return liveLastReport13();
  }
  if (!q && !c.files.length) return;
  if (c["живойОтправка"]) return;
  c["живойОтправка"] = true;
  try {
    // нить: если живой id ещё нет — создаём (заголовок из первых слов поручения)
    if (!liveIds.has(c)) {
      const т = await api(M + "/threads", { method: "POST", body: JSON.stringify({ title: (q || c.files.join(", ")).slice(0, 48) }) });
      liveIds.set(c, т.id);
      if (pendProject13 != null) {               // чат родился внутри проекта — привязываем
        liveProj13.t[т.id] = pendProject13; lsSave13("abop113.projects", liveProj13);
        pendProject13 = null;
      }
    }
    await flushFiles13(liveIds.get(c));          // вложения, прицепленные до создания нити
    // живой агент выбран → настоящий прогон; «Без агента»/супервайзер → ответ модели стримом
    const jагент = (!c.team && c.agent >= 0 && liveAIds13[c.agent] != null) ? c.agent : -1;
    const m = { id: ++_seq, i: Math.max(jагент, 0), org: c.org, per: c.per, src: [...(c.src || [])],
      files: [...c.files], model: 0, q: q || c.files.join(", "), answer: "", status: "running",
      team: false, dept: dept, stage: 0, title: (q || c.files.join(", ")).slice(0, 55), cost: 0 };
    c.messages.push(m);
    if (c.messages.length === 1) c.title = m.title;
    threads = [c, ...threads.filter((t) => t !== c)];
    c.draft = "";                       // чипы файлов НЕ чистим: они показывают контекст диалога
    render("chat");
    refreshChBlock13();

    if (jагент >= 0) {                          // ── прогон агента (очередь ABOP) ──
      await liveRun13(m, c, { agent_id: liveAIds13[jагент], context: m.q, no_cache: false });
      return;
    }

    // ── стрим ответа: токены приходят кусками — ответ растёт, перерисовка по таймеру ──
    const resp = await fetch(API + M + "/threads/" + liveIds.get(c) + "/send-stream", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ prompt: m.q, deep: !!chatDeep13 }),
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
  // контекст без клиента/периода — ДО загрузки истории: toMessages пишет эти индексы
  if (orgs.length < 3) { orgs.push("Без клиента"); liveNoOrg13 = orgs.length - 1; }
  if (periods.length < 4) { periods.push("Любой"); liveAnyPer13 = periods.length - 1; }
  // проекты — личный список: мокаповский экран «Проекты» рисует те же имена
  projectNames.length = 0; projectNames.push(...liveProj13.list);
  // демо-данные мокапа уходят: оставляем только то, что живое
  await Promise.all([loadThreads(), loadAgents(), loadQueue(), loadSpend(), loadRuns(), loadSchedules()]);
  render(view || "chat");
}

// «Новый чат» мокапа кладёт черновик в threads — живой новый чат создаётся при отправке:
// черновик живёт в c, а тред на сервере появляется с первым поручением.
send = liveSend;

initLive();
