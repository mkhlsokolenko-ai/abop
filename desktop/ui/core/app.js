// Ядро фронта: загрузчик модулей + маршрутизация + API-клиент к сайдкару + общие примитивы UI.
// Примитивы карточки живут отдельным модулем (`core/cards.js`): там они чистые функции,
// и правило числа проверяется их ВЫЗОВОМ, а не поиском имени переменной в этом файле.
import { card, tile, kpi, kpis, head, origin, esc } from "./cards.js";
import { ящик, ссылки } from "./store.js";
// Модули НЕ хардкодятся: берём список из /api/modules и динамически импортируем панель.
// Добавить фичу = новый backend-модуль + ui/modules/<id>/panel.js. Ядро не меняется.
//
// UX-аудит 25.09 (docs/UX_AUDIT_2026-09-25.md, раздел Desktop): здесь закрыты D-C1 (api() читает
// тело ошибки и переводит её человеку), D-H2 (экран «Запускаю движок…» с ретраем), D-H11 (кэш
// модулей — рейл не пересоздаёт панель и не стирает черновики), D-H12 (401 → шапка «Войти», один
// термин «ABOP»), D-H15 (стек оверлеев: Esc закрывает верхний, фокус-ловушка), D-H16 (стек тостов).

import { apeLogo, apeMascot } from "./ape.js";
// Значки: один набор на приложение, спрайт вставляется при старте (см. core/icons.js).
import { icon, установитьСпрайт } from "./icons.js";

const API = new URLSearchParams(location.search).get("api") || "http://127.0.0.1:8799";

// Дизайн-слой v11.3 (пересборка десктопа на новом дизайне, слово владельца 13.12): подключён
// в index.html статически (без вспышки старой кожи на старте); это условие новых экранов.
// Выключение — только для сравнения на время пересборки: ape_design113=0 снимает слой.
function слойДизайна113() {
  try { return localStorage.getItem("ape_design113") !== "0"; } catch { return true; }
}
function переключитьДизайн113() {
  try { localStorage.setItem("ape_design113", слойДизайна113() ? "0" : "1"); } catch { /* приватное окно */ }
  location.reload();
}
if (!слойДизайна113()) {
  const _l = document.querySelector('link[href="core/design113.css"]');
  if (_l) _l.remove();
}

// ── API-клиент ──────────────────────────────────────────────────────────────────────────────────
export class ApiError extends Error {
  constructor(status, detail, body) { super(detail || ("HTTP " + status)); this.status = status; this.detail = detail || ""; this.body = body || null; }
}
// Сетевая ли форма отказа: сайдкар-прокси кладёт в тело ТИП исключения (URLError, Connection…),
// а честный 502/503 сервера несёт осмысленный detail («PDF не собран: …»). По форме текста и
// различаем — иначе любая серверная ошибка звала «проверьте сеть» и врала о причине (репорт 01.12).
const СЕТЬ_РЕ = /^(движок недоступен|Failed to fetch|URLError|TimeoutError|ConnectionError|ConnectionRefusedError|ConnectionResetError|SocketTimeout|RemoteDisconnected|HTTPError|timed out)/;
const этосеть = (т) => СЕТЬ_РЕ.test(String(т || ""));
export async function api(path, opts = {}) {
  let r;
  try {
    r = await fetch(API + path, { headers: { "Content-Type": "application/json" }, ...opts });
  } catch (e) {
    if (e && e.name === "AbortError") throw e;
    const _off = new ApiError(0, "движок недоступен", null);
    try { markOffline(_off); } catch { /* индикатор не критичен */ }
    throw _off;
  }
  const txt = await r.text();
  let data = null;
  try { data = txt ? JSON.parse(txt) : null; } catch { data = null; }
  if (!r.ok) {
    const detail = (data && (data.error || data.detail || data.message)) || txt.slice(0, 200) || r.statusText;
    const st = (data && Number(data.status)) || r.status;
    if (st === 401) queueAuthRefresh();
    const _err = new ApiError(st, String(detail), data);
    // Офлайн-индикатор — только для сетевых форм отказа: 502 «PDF не собран» от сервера связью
    // не является и не должен перекрашивать «Сервер ABOP» в недоступный.
    if ((st === 502 || st === 503 || st === 504) && этосеть(detail)) { try { markOffline(_err); } catch { /* индикатор не критичен */ } }
    throw _err;
  }
  if (!linkOk) { try { recheckLink(); } catch { /* индикатор не критичен */ } }
  return data;
}
// Ошибка → человеческая фраза (D-C1). Понимает ApiError, строки вида «ABOP 401: …» и коды сайдкара.
export function humanError(e) {
  const raw = e == null ? "" : (typeof e === "string" ? e : (e.detail || e.message || String(e)));
  let st = e && typeof e === "object" ? Number(e.status || 0) : 0;
  const m = /ABOP (\d{3})\s*:\s*(.*)/.exec(raw);
  let d = raw;
  if (m) { st = st || Number(m[1]); d = m[2] || ""; }
  if (/^auth_required$|401/.test(raw) || st === 401) return "Нужно войти в ABOP — кнопка «Войти» вверху справа.";
  if (st === 403 || /^forbidden$/.test(raw)) return "Нет прав: " + (d && d !== "forbidden" ? d : "действие недоступно вашей роли.");
  if (st === 404) return d || "Не найдено.";
  if (st === 409) return d || "Уже обработано.";
  if (st === 0 || этосеть(d || raw))
    return "ABOP недоступен — проверьте сеть и повторите." + (d && !/движок недоступен/.test(d) ? " (" + d.slice(0, 120) + ")" : "");
  if (st >= 500) return "Ошибка на сервере ABOP: " + (d || st);
  return d || "Не удалось выполнить действие.";
}


// ── стек оверлеев: Esc закрывает верхний, фокус-ловушка, возврат фокуса (D-H15) ─────────────────
const overlays = [];
export function openOverlay({ html, onClose, closeOnBackdrop = true, label = "Диалог", className = "" } = {}) {
  const ov = document.createElement("div");
  ov.className = "overlay";
  ov.style.zIndex = String(300 + overlays.length);
  ov.setAttribute("role", "dialog"); ov.setAttribute("aria-modal", "true"); ov.setAttribute("aria-label", label);
  ov.innerHTML = html;
  const prev = document.activeElement;
  let closed = false;
  const close = (v) => {
    if (closed) return; closed = true;
    const i = overlays.indexOf(rec); if (i >= 0) overlays.splice(i, 1);
    HTMLElement.prototype.remove.call(ov);
    if (onClose) { try { onClose(v); } catch (e) { console.error(e); } }
    if (prev && prev.focus && document.contains(prev)) { try { prev.focus(); } catch { /* noop */ } }
  };
  const rec = { el: ov, close };
  overlays.push(rec);
  ov.remove = () => close(undefined);   // старые модули зовут ov.remove() — стек всё равно чистится
  ov.close = close;
  if (closeOnBackdrop) ov.addEventListener("mousedown", (e) => { if (e.target === ov) close(undefined); });
  ov.addEventListener("keydown", (e) => {   // фокус-ловушка внутри верхнего оверлея
    if (e.key !== "Tab") return;
    const f = [...ov.querySelectorAll("button,[href],input,select,textarea,[tabindex]:not([tabindex='-1'])")].filter((x) => !x.disabled && x.offsetParent !== null);
    if (!f.length) return;
    const first = f[0], last = f[f.length - 1];
    if (e.shiftKey && document.activeElement === first) { last.focus(); e.preventDefault(); }
    else if (!e.shiftKey && document.activeElement === last) { first.focus(); e.preventDefault(); }
  });
  document.body.appendChild(ov);
  const auto = ov.querySelector("[autofocus]") || ov.querySelector("input,textarea,select") || ov.querySelector("button.primary, button");
  if (auto) setTimeout(() => { try { auto.focus(); } catch { /* noop */ } }, 0);
  if (className) ov.classList.add(className);
  return ov;
}
// Esc — на фазе захвата, чтобы модуль (напр. чат) не остановил стрим, закрывая модалку.
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape" || !overlays.length) return;
  e.stopPropagation(); e.preventDefault();
  overlays[overlays.length - 1].close(undefined);
}, true);

// Универсальная модалка ДС. onOk(body) → false = не закрывать. Возвращает элемент оверлея
// (querySelector/close/remove работают).
export function modal(title, bodyHTML, onOk, okLabel, opts = {}) {
  const ov = openOverlay({
    label: title || "Диалог",
    closeOnBackdrop: opts.closeOnBackdrop !== false,
    html: `<div class="modal" style="${opts.width ? "width:min(" + opts.width + ",100%)" : ""}">
      <div class="modal-head">
        ${opts.kicker ? `<div class="lbl">${esc(opts.kicker)}</div>` : ""}
        <h2 style="margin:0;font-size:14px;font-weight:700;color:var(--text)">${esc(title || "")}</h2>
      </div>
      <div class="modal-body" id="mBody" style="padding:14px 18px">${bodyHTML || ""}</div>
      <div class="modal-foot">
        <span class="modal-note"></span>
        <button class="btn btn-ghost btn-sm" id="mCancel">${esc(opts.cancelLabel || (onOk ? "Отмена" : "Закрыть"))}</button>
        ${onOk ? `<button class="btn ${opts.okKind === "primary" ? "btn-primary" : (opts.danger ? "btn-fuse" : "btn-in")} btn-sm" id="mOk">${
          opts.okIcon ? icon(opts.okIcon) : ""}${esc(okLabel || "Готово")}</button>` : ""}
      </div></div>`,
    onClose: opts.onClose,
  });
  ov.querySelector("#mCancel").onclick = () => ov.close(false);
  // Enter подтверждает В ЛЮБОМ диалоге. Раньше это зависело от того, повесил ли автор конкретного
  // окна свой обработчик: в одном Enter подтверждал, в соседнем не делал ничего.
  // Исключения осознанные: в многострочном поле Enter — перенос строки, на кнопке и в списке его
  // обрабатывает сам элемент, а Ctrl/Cmd+Enter подтверждает отовсюду, включая поле ввода текста.
  if (onOk) ov.addEventListener("keydown", (e) => {
    if (e.key !== "Enter" || e.isComposing) return;
    const t = e.target, tag = (t && t.tagName) || "";
    const hard = e.ctrlKey || e.metaKey;
    if (!hard && (tag === "TEXTAREA" || tag === "BUTTON" || tag === "SELECT" || (t && t.isContentEditable))) return;
    const ok = ov.querySelector("#mOk");
    if (!ok || ok.disabled) return;
    e.preventDefault(); ok.click();
  });
  if (onOk) ov.querySelector("#mOk").onclick = async () => {
    const b = ov.querySelector("#mOk"); const t = b.textContent;
    b.disabled = true;
    try { const r = await onOk(ov.querySelector("#mBody")); if (r !== false) ov.close(true); else { b.disabled = false; b.textContent = t; } }
    catch (e) { b.disabled = false; b.textContent = t; toast(humanError(e), "danger"); }
  };
  return ov;
}
// Подтверждение опасного действия → Promise<bool> (D-H9: вместо confirm()).
export function confirmDialog({ title, text, okLabel = "Удалить", danger = true, kicker } = {}) {
  return new Promise((resolve) => {
    const ov = modal(title || "Подтвердите действие", `<div style="font-size:13px;line-height:1.6;color:var(--ink-2)">${text || ""}</div>`,
      () => { resolve(true); }, okLabel, { danger, kicker, onClose: (v) => { if (v !== true) resolve(false); } });
    return ov;
  });
}
// Approve/deny-гейт (из макета Overlays «Подтверждение действия»). Governance-слой:
// действие наружу (письмо/тикет/публикация) требует явного разрешения. Promise<bool>.
export function apeGate(action) {
  const a = action || {};
  // Строка окна: [подпись, значение, имя значка?]. Значок рисует ОКНО — в данных его быть не
  // должно: значения приходят из письма и из команды в систему, и они экранируются. Разметка,
  // положенная в значение, напечаталась бы тегом (так и случилось 27.10.2026 с каналом «yandex»).
  const rows = (a.fields || []).map((f) => `<div style="display:flex;gap:10px;font-size:13px;margin-bottom:6px;align-items:baseline"><span class="faint" style="width:110px;flex:none">${esc(f[0])}</span><span style="min-width:0;overflow-wrap:anywhere;display:flex;align-items:center;gap:6px">${f[2] ? icon(String(f[2])) : ""}${esc(f[1])}</span></div>`).join("");
  // Предпросмотр чистим ЗДЕСЬ, а не надеемся на вызывающего: html приходит из отчёта агента,
  // то есть снаружи, и источников вызова у окна много. Сервер отдаёт уже тело документа — это
  // второй слой, не замена первому.
  return new Promise((resolve) => {
    modal(a.title || "Подтверждение действия",
      `${rows}${a.body ? `<div style="background:var(--field);border:1px solid var(--line);border-radius:11px;padding:11px 13px;font-size:12.5px;line-height:1.5;margin:8px 0;white-space:pre-wrap;max-height:40vh;overflow:auto">${esc(a.body)}</div>` : ""}
       ${a.html ? `<div class="gate-prev">${sanitizeHtml(a.html)}</div>` : ""}
       <div class="faint" style="font-size:11.5px;margin:6px 0 2px">${esc(a.note || "Наружу ничего не уйдёт без вашего решения.")}</div>`,
      () => { resolve(true); }, a.allowLabel || "Разрешить",
      { kicker: a.kicker || "Требуется подтверждение · governance", cancelLabel: a.denyLabel || "Отклонить",
        okKind: "ok", okIcon: "shield", onClose: (v) => { if (v !== true) resolve(false); } });
  });
}

// ── стек тостов (D-H16: один слот 2.6 с терял итог платного прогона) ────────────────────────────
// IPC-вызов с таймаутом: зависший invoke (обработчик молчит) неотличим от мёртвой кнопки —
// репорт 02.12 «кнопка Открыть не рабочая» мог быть именно им. 6 с без ответа = отказ.
const _ipcС = (p, ms = 6000) => Promise.race([
  Promise.resolve(p),
  new Promise((_, rej) => setTimeout(() => rej(new Error("время вышло")), ms)),
]);

// Файл сохранён — сразу предлагаем открыть его или показать в папке. Раньше человеку доставался
// только путь в уведомлении, а открыть файл из приложения было нечем.
export function fileToast(msg, path) {
  // оба вида слэшей: Windows-путь с обратными иначе не резался, и тост нёс весь C:\Users\…
  const name = String(path || "").split(/[\\/]/).pop();
  if (window.ape && window.ape.openFile) {
    toast(msg + (name ? ": " + name : ""), "ok", { ttl: 9000, action: { label: "Открыть", run: async () => {
      // Репорт 02.12: «кнопка открытия отчёта не работает». invoke мог реджектиться (старый
      // билд, сбой preload) или висеть без ответа — в обоих случаях клик выглядел мёртвым.
      // Ловим всё: спадение openFile → показать в папке; спадение и его — честный путь текстом.
      try {
        const r = await _ipcС(window.ape.openFile(path));
        if (!r || !r.ok) throw new Error((r && r.error) || "не открылся");
      } catch {
        try {
          if (window.ape.revealFile) { await _ipcС(window.ape.revealFile(path)); toast("Не удалось открыть — показали файл в папке", "warn"); return; }
        } catch { /* и его нет — путь текстом */ }
        toast("Файл сохранён: " + path, "ok", { ttl: 12000 });
      }
    } } });
  } else {
    toast(msg + (path ? ": " + path : ""), "ok", { ttl: 9000 });
  }
}

// Копирование отвечает ОДИНАКОВО везде: отметка прямо на нажатой кнопке (она рядом с тем, что
// скопировано) плюс объявление для экранного диктора. Всплывающее уведомление для этого не нужно —
// раньше половина мест отвечала им, и одно и то же действие выглядело как два разных.
// Отказ буфера (нет разрешения, пустой источник) теперь виден: прежде кнопка врала «скопировано».
export async function copyText(text, btn, what) {
  const v = String(text == null ? "" : text);
  // Три пути по убыванию надёжности. `navigator.clipboard` зависит от разрешений и фокуса документа
  // и отказывает МОЛЧА — тогда кнопка говорила «скопировано», а вставлять было нечего. Путь через
  // main (модуль clipboard Electron) таких условий не имеет; execCommand остаётся для веб-версии.
  let ok = false;
  if (window.ape && window.ape.clipboard) {
    try { ok = !!(await window.ape.clipboard.writeText(v)); } catch { ok = false; }
  }
  if (!ok) { try { await navigator.clipboard.writeText(v); ok = true; } catch { ok = false; } }
  if (!ok) {
    try {
      const ta = document.createElement("textarea");
      ta.value = v; ta.setAttribute("readonly", "");
      ta.style.cssText = "position:fixed;left:-9999px;top:0";
      document.body.appendChild(ta); ta.select();
      ok = document.execCommand("copy");
      ta.remove();
    } catch { ok = false; }
  }
  if (btn) {
    const was = btn.dataset.copyWas || btn.textContent;
    btn.dataset.copyWas = was;
    btn.innerHTML = icon(ok ? "check" : "close") + (ok ? " скопировано" : " не удалось");
    setTimeout(() => { btn.textContent = btn.dataset.copyWas || was; delete btn.dataset.copyWas; }, 1400);
  }
  say(ok ? `Скопировано${what ? ": " + what : ""}` : "Скопировать не удалось: буфер обмена недоступен");
  return ok;
}

// Одна область объявлений на всё приложение: короткие сообщения о том, что произошло, для тех,
// кто работает с экранным диктором.
export function say(msg) {
  let el = document.getElementById("apeSay");
  if (!el) {
    el = document.createElement("div"); el.id = "apeSay"; el.className = "sr-only";
    el.setAttribute("role", "status"); el.setAttribute("aria-live", "polite");
    document.body.appendChild(el);
  }
  el.textContent = "";
  setTimeout(() => { el.textContent = String(msg || ""); }, 30);
}

export function toast(msg, kind = "", opts = {}) {
  let box = document.getElementById("apeToasts");
  if (!box) { box = document.createElement("div"); box.id = "apeToasts"; box.className = "toasts"; box.setAttribute("aria-live", "polite"); document.body.appendChild(box); }
  const t = document.createElement("div");
  t.className = "toast";
  t.innerHTML = `<span style="min-width:0">${esc(msg)}</span>${opts.action ? `<button type="button" class="toast-act">${esc(opts.action.label)}</button>` : ""}`;
  if (opts.action) t.querySelector("button").onclick = () => {
    // run() бывает async: его реджект — не «ничего не произошло» молча, а видимый отказ
    try { Promise.resolve(opts.action.run()).catch((er) => toast(humanError(er), "warn")); } finally { t.remove(); }
  };
  box.appendChild(t);
  while (box.children.length > 4) box.firstChild.remove();
  const ttl = opts.ttl || (opts.action ? 7000 : 4200);
  setTimeout(() => { t.style.transition = "opacity .25s"; t.style.opacity = "0"; setTimeout(() => t.remove(), 260); }, ttl);
  return t;
}

// ── контекст модулей ────────────────────────────────────────────────────────────────────────────
// Один санитайзер на приложение. Их было два: строгий в чате и слабее в прогонах — последний
// пропускал обработчики в одинарных кавычках (onclick='…'). Один и тот же HTML отчёта с сервера
// очищался по-разному, и слабый рано или поздно стал бы дырой.
// НЕЗАКРЫТЫЙ `<style>` вырезаем до конца строки. Иначе — случай 29.10.2026: сервер отдал отчёт,
// обрезанный посреди стилей, закрывающего тега не нашлось, санитайзер не убрал ничего, и браузер
// счёл стилями весь остаток документа. Предпросмотр стал пустым, а светлая тема отчёта растеклась
// по тёмному приложению: «сливается с фоном по шрифтам, что подтверждать не раскрывается».
// Голову документа убираем тоже: в окне показывают содержание, а не целый html-файл.
export function sanitizeHtml(html) {
  return String(html || "")
    .replace(/<script[\s\S]*?<\/script>/gi, "")
    .replace(/<style[\s\S]*?<\/style>/gi, "")
    .replace(/<iframe[\s\S]*?<\/iframe>/gi, "")
    .replace(/<(?:script|style|iframe)\b[\s\S]*$/i, "")
    .replace(/<!DOCTYPE[^>]*>/gi, "")
    .replace(/<title\b[^>]*>[\s\S]*?<\/title\s*>/gi, "")
    .replace(/<\/?(?:html|head|body)\b[^>]*>/gi, "")
    .replace(/<(?:meta|link|base)\b[^>]*>/gi, "")
    .replace(/\son\w+\s*=\s*"[^"]*"/gi, "")
    .replace(/\son\w+\s*=\s*'[^']*'/gi, "")
    .replace(/\son\w+\s*=\s*[^\s>]+/gi, "")
    .replace(/javascript:/gi, "");
}

export const ctx = {
  api, base: API, user: null, roles: [], email: null, authed: false,
  card, tile, origin,
  // Плитка числа и шапка раздела — те же, что в макетах: три панели писали их своей разметкой,
  // и экраны расходились между собой и с концептами.
  kpi, kpis, head,
  // Значок из общего набора: панель рисует его тем же вызовом, что оболочка, и не заводит свой.
  icon,
  // Чьи данные на экране. Считает СЕРВЕР (`tenant_active`), десктоп только показывает: правило
  // вычисления арендатора живёт на сервере, и местная копия разошлась бы с ним молча.
  tenant: "", tenantOwn: "", tenantKnown: false, tenantCanSwitch: false,
  gate: apeGate, mascot: apeMascot, modal, confirm: confirmDialog, toast, humanError, esc, openOverlay,
  copy: copyText, say, sanitizeHtml,
  // навигация с намерением: ctx.open("chat", { attach: {...} }) — модуль получает intent (см. loadModule)
  open: (id, intent) => loadModule(id, intent),
  fileToast,
  setHitlCount,
  // Уведомление ОС: прогон идёт минуты, и окно за это время закрывают. Решает КОГДА извещать
  // модуль — он знает, что произошло; main только показывает.
  notify: извещение,
  reload: (id) => reloadModule(id),
  login: () => startLogin(),
  // Слова вертикали: в графике предмет — «пункт», в потоке разработки — «задача». Панель,
  // которая говорит своими словами, в чужой вертикали читается как чужая.
  // Включить представление: пересобирает рейл, слова и начальный экран на месте. Витрина
  // шаблонов в «Отделах» зовёт именно её — своей копии у неё быть не должно.
  включитьПредставление,
  вертикаль: () => вертикаль(),
  // Чей пульт открыт: очередь подтверждений и «Решения» показывают работу места, а не
  // все цепочки установки (админ иначе тонет в чужих HITL).
  отдел_места,
};

// Профиль активной вертикали: ядро одно, представлений много. Разделы, термины и начальный
// экран объявлены в пакете вертикали (`оболочка` в манифесте), а не в сборке приложения —
// поэтому переключение представления не требует новой версии .exe.
//
// Пустой профиль — не ошибка, а честное «всё»: прятать разделы из-за того, что вертикаль не
// выбрана или сервер недоступен, значит врать о возможностях приложения.
let ПРОФИЛЬ = { активная: null, доступные: [], почему: "" };
// ADR-99: рабочее место = отдел. Профиль места сильнее профиля установки: доступ
// из JWT (department) определяет ЧЬЁ место, вертикаль — лишь шаблон, откуда место
// собирали. Администратор (полный рейл) видит всё, как раньше.
let МЕСТО = null;
async function загрузитьМесто() {
  try {
    const м = await api("/api/me/workspace");
    МЕСТО = (м && м["профиль"]) || null;
  } catch { МЕСТО = null; /* нет места — полный рейл, не ошибка */ }
}
function вертикаль() { return МЕСТО || ПРОФИЛЬ.активная || null; }

const $ = (id) => document.getElementById(id);
let MODULES = [];
let active = null;
const mounted = new Map();        // id → { root, mod }   (D-H11: кэш модулей)

// Значок раздела — из общего набора (`core/icons.js`). Раньше здесь жила таблица символов
// шрифта («✦», «◷», «⎔»): у них нет общей толщины линии и оптического размера, а рядом с
// эмодзи кнопок получался набор из трёх разных миров. Имя значка приходит из манифеста
// модуля, поэтому неизвестное имя рисует точку и пишет предупреждение, а не похожий значок.

// ── вход: единый термин «ABOP» (Keycloak за шлюзом — детали пользователю не нужны) (D-H12) ──────
let _authTimer = null;
function queueAuthRefresh() { clearTimeout(_authTimer); _authTimer = setTimeout(() => renderAuth(), 150); }
let _loginBusy = false;
async function startLogin(запомнить) {
  if (_loginBusy) return;
  // По умолчанию запоминаем: обычная сессия живёт сутки, и утром приложение встречало человека
  // просьбой войти заново — ровно то, что выглядело как «токен не приходит».
  const помнить = запомнить === undefined ? true : !!запомнить;
  _loginBusy = true; renderAuthBox({ authed: false, busy: true });
  try {
    const res = await api("/api/auth/login", { method: "POST", body: JSON.stringify({ "запомнить": помнить }) });
    if (!res || !res.ok) toast("Вход не удался: " + ((res && res.error) || "попробуйте ещё раз"), "danger");
    else toast("Вы вошли в ABOP", "ok");
  } catch (e) { toast("Вход не удался: " + humanError(e), "danger"); }
  _loginBusy = false;
  await renderAuth();
  reloadAll();
}
// Вход организацией: логин и пароль той же учётки, что в веб-платформе (realm abop), — без
// браузера. PKCE через GitHub остался запасной веткой той же модалки. Пароль живёт только
// в поле ввода: после обмена сайдкар держит токены (файл 600), пароль не сохраняется.
async function loginDialog() {
  const ov = modal("Вход в ABOP",
    `<div style="display:flex;flex-direction:column;gap:10px;max-width:340px">
      <div class="lbl">Почта</div>
      <input id="loginEmail" type="email" autocomplete="username" placeholder="name@company.ru"
        style="width:100%;box-sizing:border-box">
      <div class="lbl">Пароль</div>
      <input id="loginPass" type="password" autocomplete="current-password"
        style="width:100%;box-sizing:border-box">
      <label for="loginRemember" style="display:flex;align-items:center;gap:6px;font-size:11.5px;color:var(--ink-2);cursor:pointer">
        <input type="checkbox" id="loginRemember" checked style="margin:0">Запомнить меня
        <span style="color:var(--ink-3)">— иначе сессия живёт минуты</span></label>
      <button class="btn primary" id="doLoginBtn" style="justify-content:center">${icon("key")}Войти</button>
      <div style="display:flex;align-items:center;gap:8px;color:var(--ink-3);font-size:11px">
        <span style="flex:1;height:1px;background:var(--ink-3);opacity:.35"></span>или
        <span style="flex:1;height:1px;background:var(--ink-3);opacity:.35"></span></div>
      <button class="btn sm" id="browserLoginBtn" style="justify-content:center">${icon("ext")}Войти через браузер (GitHub)</button>
    </div>`, null, "Закрыть", { width: "400px" });
  const поля = { e: ov.querySelector("#loginEmail"), p: ov.querySelector("#loginPass") };
  const отправить = async () => {
    const btn = ov.querySelector("#doLoginBtn");
    btn.disabled = true; btn.textContent = "Входим…";
    try {
      const res = await api("/api/auth/org-login", { method: "POST", body: JSON.stringify({
        username: поля.e.value.trim(), password: поля.p.value,
        "запомнить": ov.querySelector("#loginRemember").checked }) });
      if (res && res.ok) {
        toast("Вы вошли в ABOP", "ok"); ov.close(true);
        await renderAuth(); reloadAll(); return;
      }
      toast("Вход не удался: " + ((res && res.error) || "попробуйте ещё раз"), "danger");
    } catch (e) { toast("Вход не удался: " + humanError(e), "danger"); }
    btn.disabled = false; btn.innerHTML = icon("key") + "Войти";
  };
  ov.querySelector("#doLoginBtn").onclick = отправить;
  поля.p.onkeydown = (ev) => { if (ev.key === "Enter") отправить(); };
  ov.querySelector("#browserLoginBtn").onclick = async () => {
    ov.close(true); await startLogin(ov.querySelector("#loginRemember").checked);
  };
  поля.e.focus();
}
// Переключатель представления: у консультанта вертикалей несколько, и выбор — его, а не сборки.
// Кнопка показывается ТОЛЬКО когда есть из чего выбирать: единственная установленная вертикаль
// (обычный случай у заказчика) не нуждается в переключателе и не должна его показывать.
/**
 * Включить представление (вертикаль) или вернуться в широкий режим.
 *
 * Пересобирает оболочку НА МЕСТЕ: разделы рейла, слова, быстрые кнопки, плашку в шапке и
 * начальный экран. Это и значит «нативно»: вертикаль не требует перезапуска приложения —
 * её разделы и термины приезжают профилем и применяются сразу.
 *
 * Живёт в ядре, потому что звать её должны двое: переключатель в шапке и витрина шаблонов
 * во вкладке «Отделы».
 * Копия в разделе уже стоила нам того, что кнопка «Сделать активной» ничего не меняла на экране.
 */
export async function включитьПредставление(id) {
  ПРОФИЛЬ = await api("/api/vertical/activate",
                      { method: "POST", body: JSON.stringify({ id: id || "" }) }) || ПРОФИЛЬ;
  renderNav(); renderQuick();
  const имя = (вертикаль() || {})["название"] || "широкий режим";
  // Разделы вертикали могли смениться целиком: открытый раздел мог исчезнуть из маршрута.
  // Поэтому уходим на начальный экран вертикали, а если его нет — на первый доступный.
  const старт = (вертикаль() || {})["начальный_экран"] || "";
  const доступные = railModules().map((m) => m.id);
  if (старт && доступные.includes(старт)) loadModule(старт);
  else if (active && !доступные.includes(active) && доступные.length) loadModule(доступные[0]);
  else reloadModule(active);        // тот же раздел, но слова вертикали уже другие
  return имя;
}

function renderAuthBox(me) {
  const box = $("authBox"); if (!box) return;
  if (me.authed) {
    // Учётная запись занимала треть шапки: имя, почта и «Выйти» в строку. Теперь одна плашка с
    // инициалами, а имя, почта, отдел и выход — по нажатию: шапка про состояние работы, а не про то,
    // кто вошёл. Почта остаётся видимой в подсказке — под ней действуют агенты.
    const nm = String(me.name || me.user || "").trim();
    const ini = (nm.split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0]).join("") || "·").toUpperCase();
    // v11.3 (мокап foot): профиль — аватар-инициалы, имя и роль/отдел строкой ниже; сама
    // плашка плоская (сведение). Имя-почта-выход — по нажатию, как раньше.
    const роль = String(me.department || (ctx.roles || [])[0] || ctx.level || "");
    box.innerHTML = `<button id="meBtn" title="${esc(nm + (me.email ? " · " + me.email : ""))}" aria-label="Учётная запись: ${esc(nm)}"
        style="display:flex;align-items:center;gap:9px;width:100%;padding:6px 9px;border:1px solid transparent;border-radius:9px;background:transparent;color:var(--text-2)">
        <span class="avatar" aria-hidden="true" style="width:28px;height:28px;flex:none;border-radius:9999px;background:var(--accent-dim);color:var(--accent-ink);font-family:var(--font-mono);font-size:11.5px;font-weight:700;display:flex;align-items:center;justify-content:center">${esc(ini)}</span>
        <span class="col" style="min-width:0;overflow:hidden;text-align:left"><span style="display:block;font-size:12.5px;font-weight:600;color:var(--text);overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(nm)}</span>${роль ? `<small style="display:block;font-size:11px;color:var(--text-2);overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(роль)}</small>` : ""}</span></button>`;
    $("meBtn").onclick = () => {
      const rows = [["имя", nm], ["почта", me.email || "—"], ["отдел", me.department || "—"],
                    ["сессия", me["запомнили"] ? "запомнена (действует до выхода)" : "до суток"],
                    ["роль", (ctx.roles || []).join(", ") || ctx.level || "—"],
                    ["арендатор", ctx.tenantKnown
                      ? (ctx.tenant + (ctx.tenant !== ctx.tenantOwn ? " (данные клиента)" : ""))
                      : "неизвестно — нет связи"]];
      const ov = modal("Учётная запись",
        `<div style="display:flex;flex-direction:column;gap:8px">${rows.map(([k, v]) => `<div style="display:flex;gap:10px;align-items:baseline">
          <span class="lbl" style="min-width:52px">${k}</span><span style="font-size:13px;color:var(--ink);word-break:break-all">${esc(String(v))}</span></div>`).join("")}
          <div class="dcard-note">Под этой почтой агенты отправляют письма и заводят задачи — проверяйте её перед внешними действиями.${
            me["запомнили"] ? " Сессия запомнена: на этом компьютере лежит действующий ключ доступа — выходите, если оставляете его другим." : ""}</div>
          <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:4px">
            <button class="btn danger" id="logoutBtn">${icon("exit")}Выйти из ABOP</button>
            <button class="btn sm" id="tenantBtn">${icon("watch")}Чьи данные на экране</button>
          </div></div>`,
        null, "Закрыть", { width: "420px" });
      ov.querySelector("#tenantBtn").onclick = () => { ov.close(true); tenantDetails(); };
      ov.querySelector("#logoutBtn").onclick = async () => {
        // «Вышел» не должно означать «забыл локально»: с запомненной сессией не отозванный токен
        // остаётся действующим ключом, и об этом человеку надо сказать, а не промолчать.
        let итог = null;
        try { итог = await api("/api/auth/logout", { method: "POST" }); } catch { /* noop */ }
        if (итог && итог["отозван"] === false) {
          toast("Вы вышли на этом компьютере, но сессию на сервере закрыть не удалось"
            + (итог["почему"] ? " (" + итог["почему"] + ")" : "") + " — закройте её в браузере", "warn");
        }
        ov.close(true); await renderAuth(); reloadAll();
      };
    };
  } else if (me.busy) {
    box.innerHTML = `<span style="display:flex;align-items:center;gap:8px">
        <span style="font-size:12px;color:var(--ink-2)">${apeMascot("thinking", 18)}</span>
        <span style="font-size:12px;color:var(--ink-2)">Вход в браузере… завершите там</span>
        <button class="btn sm" id="loginCancel" title="Убрать ожидание (окно браузера можно закрыть)">Отмена</button></span>`;
    $("loginCancel").onclick = () => { _loginBusy = false; renderAuthBox({ authed: false }); };
  } else {
    // Причина, по которой вход нужен снова, важнее общей подписи: «сессия истекла» и «нет связи
    // с сервером входа» требуют разных действий, а выглядели одинаково — пустым окном с кнопкой.
    const почему = String(me["почему"] || "");
    const подпись = me["нужен_вход"] && почему ? почему : "одна учётная запись: почта и доступы";
    const цвет = me["нужен_вход"] && почему ? "var(--warn, #fbbf24)" : "var(--ink-3)";
    box.innerHTML = `<span style="display:flex;flex-direction:column;align-items:flex-end;gap:3px">
        <button class="btn primary sm" id="loginBtn">${icon("key")}Войти в ABOP</button>
        <span style="font-size:11px;color:${цвет};max-width:260px;text-align:right">${esc(подпись)}</span></span>`;
    $("loginBtn").onclick = () => loginDialog();
  }
}
async function renderAuth() {
  let me = { authed: false };
  try { me = await api("/api/auth/me"); } catch { me = { authed: false }; }
  const was = ctx.authed;
  ctx.user = me.user || null; ctx.roles = me.roles || []; ctx.email = me.email || null; ctx.authed = !!me.authed;
  ctx.userName = String(me.name || me.user || "").trim();   // приветствие лендинга чата (v11.3)
  ctx.level = me.level || "analyst"; ctx.canApprove = me.can_approve !== false;
  ctx.tenant = me.tenant || ""; ctx.tenantOwn = me.tenant_own || "";
  ctx.tenantKnown = !!me.tenant_known; ctx.tenantCanSwitch = !!me.tenant_can_switch;
  renderTenant();
  if (_loginBusy && !me.authed) return;   // ждём завершения входа — не мигаем кнопкой
  renderAuthBox(me);
  refreshCost();
  refreshModelChip();
  if (was !== ctx.authed) { renderNav(); renderQuick(); }
}

// RBAC-видимость модулей по ШКАЛЕ ABOP (analyst < manager < support < admin) — её же считает
// сайдкар в /api/modules/.../me и сервер в require_level. Раньше здесь стояли роли "lecturer" и
// "admin" из чужого realm: роли lecturer в ABOP нет, поэтому «Граф» был скрыт от manager и
// support молча — человек уровня «менеджер» не видел раздела и не получал объяснения.
const LEVELS = ["analyst", "manager", "support", "admin"];
// Лента контроля — сводка по ЛЮДЯМ отдела: аналитику её показывать незачем, у него и своих решений
// хватает. Это не «режим руководителя»: раздел просто не виден тем, кому он не адресован.
const MODULE_MIN_LEVEL = { graphlens: "manager", control: "manager", security: "support",
                           opslens: "support",
                           // Ручки реестра клиентов требуют manager на сервере. Показать экран
                           // аналитику значило бы дать кнопки, которые ответят 403: отказ после
                           // нажатия хуже отсутствия пункта.
                           clients: "manager" };
function levelAtLeast(min) {
  const have = LEVELS.indexOf(ctx.level || "analyst");
  const need = LEVELS.indexOf(min);
  return need < 0 || (have >= 0 && have >= need);
}
function canSee(id) { const min = MODULE_MIN_LEVEL[id]; return !min || levelAtLeast(min); }
// «Операции» (opslens) убраны как лишние (#10); «Безопасность» слита в «Кабинет» (#11).
// «Находки» и «Источники» убраны из маршрута по решению владельца 05.10: находки видны в карточке
// прогона и в отчёте, а подключение источников — работа по управлению, её место в вебе (там же
// создаются агенты и правятся рецепты). Разделы не удалены: они открываются из палитры команд
// (Ctrl+K) и по прямой ссылке — убрана только постоянная кнопка, которой никто не пользовался.
// «Вертикали» убраны целиком (решение владельца, продолжение ADR-099): рабочее место определяет
// отдел, а каталог шаблонов поставки переехал во вкладку «Отделы» пульта — своего раздела и
// кнопки в палитре у вертикалей больше нет.
// «Граф» — только в полноценной веб-платформе управления, в десктопе его нет вообще (слово
// владельца 14.12): модуль не удаляем (сторона сервера живая), но поверхности в десктопе нет.
const HIDDEN_MODULES = new Set(["opslens", "security", "findings", "connectors", "ocr", "verticals", "graphlens"]);
function visibleModules() { return MODULES.filter((m) => !HIDDEN_MODULES.has(m.id) && canSee(m.id)); }
// «Решения» стоят вторыми: там ждут человека, и это важнее журнала прогонов. Переключателя
// режимов нет (DIZAJN, 5.1) — руководитель тоже ставит задачи, и прыгать между двумя
// приложениями ради одного подтверждения он не должен.
// Рейл = кольцо работы (дизайн-допрос 21.11, STYLE_APP_DESKTOP §4): первый класс — 6 разделов,
// каждый — этап кольца «открыл пульт → разобрал → запустил → прогон → реестр → кабинет».
// Инженерное — под капсой «сервис», для тех, кому ABAC его показывает. Каталог шаблонов поставки
// (бывшие вертикали) живёт во вкладке «Отделы», представление меняется его витриной
// (включитьПредставление) — рейл не расходует на это первый класс.
// v11.3 (14.12, слово владельца: «состав меню как в мокапе»): кольцо рейла — восемь пунктов
// мокапа в его порядке (Чат первым, «Мой отдел» — пульт, Агенты — каталог); имена и значки —
// мокаповские. Клиенты и Настройки — подвал рейла (мокап foot); вертикальные и служебные
// разделы (Сверка, OCR, коннекторы, контроль…) в рейл не входят — путь к ним палитра Ctrl K.
const РЕЙЛ_КОЛЬЦО = [
  { "id": "chat", "title": "Чат", "icon": "chat" },
  { "id": "agents-catalog", "title": "Агенты", "icon": "agents" },
  { "id": "agents", "title": "Мой отдел", "icon": "board" },
  { "id": "decisions", "title": "Решения", "icon": "decisions" },
  { "id": "runs", "title": "Прогоны", "icon": "runs" },
  { "id": "results", "title": "Результаты", "icon": "doc" },
  { "id": "auto", "title": "Автоматизации", "icon": "repeat" },
  { "id": "cabinet", "title": "Кабинет", "icon": "user" },
];
function railModules() { return РЕЙЛ_КОЛЬЦО.filter((m) => m["id"] === "agents-catalog" || visibleModules().some((в) => в["id"] === m["id"])); }
// Разделы вертикали: лишний раздел не ломает работу, но мешает — руководителю разработки не
// нужны портфель и график. Кабинет и чат остаются всегда: без первого человек не выйдет и не
// увидит, чьи данные на экране, без второго не сможет ничего попросить.
// Клиенты — тоже всегда (мокап-dark 21.11: первый класс кольца). Пульт отдела — с тех пор, как
// вертикали ушли в «Отделы» (ADR-099): в узком профиле это единственный путь к витрине шаблонов
// и смене представления. Представление меняет слова и порядок, но не может спрятать базу
// клиентов: без неё нет границы расчёта.
// v11.3 (14.12, «весь UI мокапа обязателен к показу»): кольцо мокапа — база, вертикаль не
// вправе его прятать: результаты/автоматизации/проекты — витрины чужих живых реестров.
const РАЗДЕЛЫ_ВСЕГДА = new Set(["chat", "cabinet", "agents", "clients", "results", "auto", "projects"]);
export function разделыПрофиля(модули, профиль) {
  const в = профиль === undefined ? вертикаль() : профиль;
  const нужные = (в && в.разделы) || [];
  if (!нужные.length) return модули;
  const набор = new Set(нужные.concat([...РАЗДЕЛЫ_ВСЕГДА]));
  return модули.filter((m) => набор.has(m.id));
}
// Сколько действий ждёт решения — показываем на кнопке чата в боковом меню: очередь жила только
// внутри чата, и из «Прогонов» или «Кабинета» о висящих письмах и задачах было не узнать.
let hitlCount = 0;
// 1.3б: ближайший срок открытой заявки (⏳ у бейджа чата); пишется pollHitl в boot()
let ближнийСрок = "";
// Работа в «Решениях»: находки расчёта и поля первички. Два числа, а не одно: «это проблема или
// норма» и «что в документе на самом деле» — разные вопросы к человеку.
let работаCount = { находки: 0, поля: 0 };
// ── строка живой работы ─────────────────────────────────────────────────────────────────────
// «что идёт, где оно и сколько уже стоило» — одной строкой и из любого раздела. Опрос идёт, только
// пока что-то действительно идёт: пустой опрос раз в пять секунд — это батарея ноутбука за то, что
// никому не нужно. Поэтому пауза растёт, когда живого нет.
let _живоеTimer = null;
let _живоеПусто = 0;
function живаяСтрокаHTML(список) {
  if (!список.length) return "";
  const r = список[0];
  const ещё = список.length > 1 ? ` · и ещё ${список.length - 1}` : "";
  const сек = r["начато"] ? Math.max(0, Math.round((Date.now() - Date.parse(r["начато"])) / 1000)) : 0;
  const длит = длительность(сек);
  const куда = r.status === "awaiting_hitl" ? "decisions" : "runs";
  return `<div id="liveWork" class="livestrip">
    <span class="beacon" aria-hidden="true"></span>
    <span>идёт: <b style="font-weight:700">${esc(r["что"])}</b> · ${esc(r.agent_id || "агент")}</span>
    ${r["шаг"] ? `<span class="dim">· ${esc(r["шаг"])}</span>` : ""}
    <span class="dim">${esc(ещё)}</span>
    <span class="dim">${r["место"] ? "в очереди " + esc(r["место"]) : (длит ? esc(длит) : "")}</span>
    <span style="margin-left:auto"></span>
    <button id="liveOpen" class="livestrip-link" data-go="${esc(куда)}">прогон →</button>
  </div>`;
}
function длительность(с) {
  if (!с) return "";
  if (с < 60) return с + " с";
  const м = Math.floor(с / 60), о = с % 60;
  return о ? `${м} м ${String(о).padStart(2, "0")} с` : `${м} м`;
}
async function tickЖивое() {
  const узел = $("liveWorkSlot");
  if (!узел) return;
  let список = [];
  try { список = ((await api("/api/modules/runs/live")) || {})["живое"] || []; }
  catch { список = []; }            // движок недоступен — строки просто нет, это не ошибка
  узел.innerHTML = живаяСтрокаHTML(список);
  const b = $("liveOpen");
  if (b) b.onclick = () => loadModule(b.dataset.go);
  if (список.length !== _идут) { _идут = список.length; отрисоватьМаршрутЧип(); }
  _живоеПусто = список.length ? 0 : Math.min(_живоеПусто + 1, 6);
  clearTimeout(_живоеTimer);
  _живоеTimer = setTimeout(tickЖивое, список.length ? 5000 : 5000 + _живоеПусто * 5000);
}
export function startЖивое() { clearTimeout(_живоеTimer); tickЖивое(); }

// ── «Сейчас» (v11.3, мокап #live13/edge14): живая панель событий ────────────────────────────
// Раскладка и поведение — мокап (категории-значки, пин, автоскрытие 10 с без закрепления);
// строки — живые источники: выполняющиеся прогоны, свежие находки, очередь первички,
// готовые отчёты, заявки на внешние действия. Клик по строке ведёт в раздел с предметом.
const ПИН_ЗНАЧОК = '<svg class="i" viewBox="0 0 24 24"><path d="M7 3h10l-2 2v5l4 4v1H5v-1l4-4V5ZM12 15v7"/></svg>';
let _сейчас = { открыто: false, закреплено: false, категория: 0, таймер: null, до: 0, тик: null, данные: null };
const СЕЙЧАС_КАТ = [
  { имя: "Все события", иконка: "board", инд: 0 },
  { имя: "Прогоны", иконка: "runs", инд: 1 },
  { имя: "Находки", иконка: "filter", инд: 2 },
  { имя: "Входящие ЭДО", иконка: "mail", инд: 3 },
  { имя: "Отчёты", иконка: "doc", инд: 4 },
  { имя: "Решения", иконка: "decisions", инд: 5 },
];
// порядок групп на панели — мокап: [прогоны, отчёты, находки, ЭДО, решения]
const СЕЙЧАС_ПОРЯДОК = [1, 4, 2, 3, 5];
const fmtДату = (s) => { try { return new Date(s).toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }); } catch { return String(s || ""); } };

async function данныеСейчас() {
  const [live, findings, fields, runs, hitl] = await Promise.all([
    api("/api/modules/runs/live").catch(() => ({})),
    api("/api/modules/decisions/findings").catch(() => ({})),
    api("/api/modules/decisions/fields").catch(() => ({})),
    api("/api/modules/runs/list?limit=8").catch(() => ({})),
    api("/api/modules/agents/hitl").catch(() => []),
  ]);
  const строка = (куда, title, sub, тон, право = "") =>
    `<div class="log13 ${тон}"><div class="stream13"><button type="button" class="jump13" data-live-go="${esc(куда)}"><span>${esc(title)}</span><small>${esc(sub)}</small></button></div>${право}</div>`;
  const прогонны = ((live || {})["живое"] || []).map((x) =>
    строка("runs", String(x["что"] || x.agent_id || "Прогон"), `${String(x.agent_id || "агент")}${x["шаг"] ? " · ступень: " + x["шаг"] : ""}`, "purple13"));
  const находки = ((findings || {})["findings"] || []).slice(0, 8).map((н) =>
    строка("decisions", String(н["название"] || н["код"] || "находка"), [н["организация"], н["серьёзность"], н["предмет"]].filter(Boolean).join(" · "), "gold13"));
  const доки = ((fields || {})["документы"] || []).slice(0, 8).map((д) =>
    строка("edo", String(д["файл"] || "документ"), [д["тип"], (д["поля"] || []).length ? `${д["поля"].length} полей к проверке` : String(д["состояние"] || "")].filter(Boolean).join(" · "), "blue13"));
  const отчёты = ((runs || {})["runs"] || []).slice(0, 6).map((r) =>
    строка("runs:" + String(r.id || ""), String(r.agent_name || r.agent_id || "Прогон"), `№${String(r.id || "")} · ${fmtДату(r.created_at)}${r.cost != null ? " · " + Math.round(Number(r.cost)) + " ₽" : ""} · ${r.verdict_ok ? "пройден" : "замечания"}`, "green13"));
  const решения = (Array.isArray(hitl) ? hitl : []).slice(0, 8).map((h) =>
    строка("decisions", String(h.title || h.channel || "Внешнее действие"), [h.agent_id, h.channel, h.to_addr].filter(Boolean).join(" · "), "gold13"));
  return { 1: прогонны, 2: находки, 3: доки, 4: отчёты, 5: решения };
}

function renderСейчас() {
  const aside = $("live13"), edge = $("edge14");
  if (!aside) return;
  aside.inert = !_сейчас.открыто;
  aside.classList.toggle("shown14", _сейчас.открыто);
  if (edge) edge.hidden = _сейчас.открыто;
  if (!_сейчас.открыто) return;
  const д = _сейчас.данные || { 1: [], 2: [], 3: [], 4: [], 5: [] };
  const имяПо = (i) => (СЕЙЧАС_КАТ.find((к) => к.инд === i) || {})["имя"];
  const группы = _сейчас.категория ? [_сейчас.категория] : СЕЙЧАС_ПОРЯДОК;
  const тело = группы.map((i) => {
    const строки = д[i] || [];
    return `<div class="label">${имяПо(i)} · ${строки.length}</div>`
      + (строки.slice(0, _сейчас.категория ? 100 : i === 1 ? 3 : 2).join("") || `<div class="thin" style="padding:6px 19px">Пока нет событий</div>`);
  }).join("");
  aside.innerHTML = `<div class="liveTop row"><span class="dot"></span><h3>Сейчас</h3>
    <button type="button" id="livePin" class="${_сейчас.закреплено ? "on" : ""}" title="${_сейчас.закреплено ? "Открепить панель" : "Закрепить панель"}" aria-pressed="${_сейчас.закреплено}">${ПИН_ЗНАЧОК}</button>
    <button type="button" id="liveHide" class="ico" title="Закрыть панель" aria-label="Закрыть панель">${icon("close")}</button></div>
    <div class="row icons13">${СЕЙЧАС_КАТ.map((к) => `<button type="button" class="${_сейчас.категория === к.инд ? "on" : ""}" data-кат="${к.инд}" title="${к.имя}">${icon(к.иконка)}</button>`).join("")}</div>
    <div id="events13">${тело}</div>
    <footer class="row"><small id="count13"></small><span class="space"></span>
    <button type="button" class="link" id="liveSys" title="Системы и коннекторы, доступные агентам">${icon("link")}Системы</button></footer>`;
  aside.querySelector("#livePin").onclick = () => { _сейчас.закреплено = !_сейчас.закреплено; перезапуститьСейчас(); };
  aside.querySelector("#liveHide").onclick = () => показатьСейчас(false);
  aside.querySelectorAll("[data-кат]").forEach((б) => б.onclick = () => { _сейчас.категория = +б.dataset.кат; renderСейчас(); });
  aside.querySelector("#liveSys").onclick = модалСистем;
  aside.querySelectorAll("[data-live-go]").forEach((б) => б.onclick = () => {
    const [куда, инт] = String(б.dataset.liveGo || "").split(":");
    if (куда === "edo") { openЭДО(); return; }   // мокап: строка ЭДО открывает карточку документа, не раздел
    loadModule(куда, инт ? { run: инт } : null);
  });
  тикСейчас();
}

function тикСейчас() {
  const с = $("count13");
  if (с) с.textContent = _сейчас.закреплено
    ? "Закреплено · живые события"
    : "Скроется через " + Math.max(0, Math.ceil((_сейчас.до - Date.now()) / 1000)) + " с";
}

function перезапуститьСейчас() {
  clearTimeout(_сейчас.таймер); clearInterval(_сейчас.тик);
  if (_сейчас.открыто && !_сейчас.закреплено) {
    _сейчас.до = Date.now() + 10000;
    _сейчас.таймер = setTimeout(() => показатьСейчас(false), 10000);
    _сейчас.тик = setInterval(() => { if (!_сейчас.открыто) { clearInterval(_сейчас.тик); return; } тикСейчас(); }, 500);
  } else тикСейчас();
  renderСейчас();
}

async function показатьСейчас(on) {
  _сейчас.открыто = !!on;
  const кнопка = $("nowBtn");
  if (кнопка) кнопка.classList.toggle("on", _сейчас.открыто);
  if (on) {
    _сейчас.данные = await данныеСейчас();
    перезапуститьСейчас();
  } else {
    _сейчас.закреплено = false;
    clearTimeout(_сейчас.таймер); clearInterval(_сейчас.тик);
    renderСейчас();
  }
}

// Мокап ведёт «Системы» в переходы 1С/ЭДО/Redmine — живых переходов нет, поэтому честный
// список: коннекторы Data Plane из реестра ABOP (что реально видит агент) с состоянием.
async function модалСистем() {
  let список = [];
  try { список = ((await api("/api/modules/connectors/list")) || {})["connectors"] || []; }
  catch { список = []; }
  const строки = список.slice(0, 12).map((c) => `<div class="entry" style="cursor:default">${icon("link")}
    <span class="col"><b>${esc(String(c.title || c.id || "коннектор"))}</b><small>${esc(String(c.note || ""))}</small></span>
    <span class="tag${c.status === "blocked" ? " mid" : " ok"}">${c.status === "blocked" ? "нет доступа" : "агент видит"}</span></div>`).join("");
  modal("Системы", строки || `<div class="empty"><p>Коннекторов нет: подключение источников — работа администратора в вебе ABOP.</p></div>`, null, "Закрыть", { width: "460px" });
}

// ── «Входящие ЭДО» (мокап case 'edo' + document13): живая очередь + локальный ящик ──────────
// Мокап открывает ящик выгрузки из клиентов/отдела/решений. Живой аналог ящика — очередь
// первички (decisions/fields): документы ниже порога распознавания с полями к проверке.
// Импорт JSON-выгрузки (мокаповский input file) — локальный ящик store.js: документы
// видны здесь и уходят в чат названием. Экран доступен из «Сейчас» и пульта отдела.
async function openЭДО() {
  let д = {};
  try { д = await api("/api/modules/decisions/fields") || {}; } catch { д = {}; }
  const доки = д["документы"] || [];
  const строки = доки.map((д, i) => `<div class="entry" data-эдо="${i}" style="cursor:pointer" title="Карточка документа — поля к проверке">
    ${icon("mail")}
    <span class="col"><b>${esc(д["файл"] || "документ")}</b><small>${[д["название_типа"] || д["тип"], д["сумма"] ? д["сумма"] + " ₽" : "", д["организация"], д["на_проверку"] ? "полей к проверке: " + д["на_проверку"] : ""].filter(Boolean).join(" · ")}</small></span>
    ${Number(д["на_проверку"] || 0) ? `<span class="tag mid">ждёт полей</span>` : `<span class="tag ok">проверен</span>`}
    ${icon("right")}
  </div>`).join("");
  const ящикСтроки = ящик.все().map((д, i) => `<div class="entry" style="cursor:default">
    ${icon("doc")}
    <span class="col"><b>${esc(д["title"])}</b><small>из выгрузки · локально на этой машине</small></span>
    <span style="display:flex;gap:6px">
      ${ссылкиНаСистемы(д["id"])}
      <button type="button" class="btn sm" data-ящик-чат="${i}" title="Новый чат с этим документом">${icon("chat")}В чат</button>
      <button type="button" class="ico danger" data-ящик-дел="${i}" title="Убрать из ящика" aria-label="Убрать">${icon("close")}</button>
    </span>
  </div>`).join("");
  const тело = `<div style="font-size:12px;color:var(--ink-3);margin-bottom:10px">Живая очередь конвейера первички: документы ниже порога распознавания ждут вашего слова по полям.</div>`
    + (строки || `<div class="empty"><p>Входящих, ждущих проверки полей, нет. Очередь появится, когда распознавание встретит поле ниже порога.</p></div>`)
    + `<div style="display:flex;align-items:center;gap:10px;margin:14px 0 6px">
        <b style="font-size:13px">Ящик выгрузки · ${ящик.все().length}</b>
        <label class="btn sm" style="cursor:pointer" title="JSON со списком документов (title/name — как в мокапе)">${icon("clip")}Импортировать<input id="эдоИмпорт" type="file" accept=".json,application/json" hidden aria-label="Импорт выгрузки"></label>
        <span class="space"></span>
        <button type="button" class="link" id="эдоСсылки" title="HTTPS-адреса ваших систем; {id} подставит номер документа">${icon("ext")}Ссылки на системы</button>
      </div>`
    + (ящикСтроки || `<div class="note10">Ящик пуст: импортируйте JSON-выгрузку (title/name) — документы лягут сюда и уйдут в чат одним кликом.</div>`);
  const ov = modal("Входящие ЭДО", `<div style="display:flex;flex-direction:column;gap:6px">${тело}</div>`, null, "Закрыть", { width: "620px" });
  ov.querySelectorAll("[data-эдо]").forEach((стр) => стр.onclick = () => карточкаЭДО(доки[+стр.dataset.эдо]));
  ov.querySelectorAll("[data-ящик-чат]").forEach((б) => б.onclick = () => {
    const д = ящик.все()[+б.dataset.ящикЧат];
    loadModule("chat", { newTask: { text: д ? "Разбери документ из ЭДО-выгрузки: «" + д["title"] + "»." : "" } });
  });
  ov.querySelectorAll("[data-ящик-дел]").forEach((б) => б.onclick = () => { ящик.убрать(+б.dataset.ящикДел); openЭДО(); });
  const имп = ov.querySelector("#эдоИмпорт");
  if (имп) имп.onchange = async () => {
    const ф = (имп.files || [])[0];
    if (!ф) return;
    try {
      const список = JSON.parse(await ф.text());
      const докиСписок = Array.isArray(список) ? список : ((список || {})["documents"] || (список || {})["документы"] || []);
      const н = ящик.добавить(докиСписок);
      toast(н ? "В ящик добавлено: " + н : "В файле не нашлось документов (нужны title или name)", н ? "ok" : "warn");
    } catch (e) { toast("JSON не прочитался: " + (e && e.message || e), "danger"); }
    openЭДО();
  };
  const сс = ov.querySelector("#эдоСсылки"); if (сс) сс.onclick = модалСсылки;
}

// Значки-переходы в системы (мокап ext13): адрес с {id} подставляет идентификатор записи.
// Адресов нет — значок ведёт в настройки (модал), а не в пустоту.
function ссылкиНаСистемы(id) {
  return ссылки.все().map((з) => {
    const урл = String(з.url || "").replaceAll("{id}", encodeURIComponent(String(id || "")));
    return `<a class="chip" href="${esc(урл)}" target="_blank" rel="noopener noreferrer" title="Открыть в ${esc(з.имя || з.id)}" aria-label="Открыть в ${esc(з.имя || з.id)}">${icon("ext")}</a>`;
  }).join("");
}

// «Ссылки на системы» (мокап links13): HTTPS-адреса 1С/ЭДО/Redmine, {id} — номер записи.
// Хранение локальное (мокап: «до перезагрузки»; живём дольше — localStorage).
function модалСсылки() {
  const системы = [["1c", "1С"], ["edo", "ЭДО"], ["redmine", "Redmine"]];
  const значения = Object.fromEntries(ссылки.все().map((з) => [String(з.id), з]));
  const поля = системы.map(([id, имя]) => `<label style="display:flex;flex-direction:column;gap:4px">
      <span style="font-size:11.5px;color:var(--ink-3)">${esc(имя)} — адрес страницы или записи ({id} подставит номер)</span>
      <input data-ссылка="${id}" type="url" placeholder="https://" value="${esc((значения[id] || {}).url || "")}" style="padding:10px 12px;border-radius:9px;border:1px solid var(--border);background:var(--field);color:var(--text);font-size:13px">
    </label>`).join("");
  const ov = modal("Ссылки на системы", `<div style="display:flex;flex-direction:column;gap:10px">
      ${поля}
      <div class="dcard-note">Действуют на этой машине. Значок перехода появится у документов ящика и в карточке документа; без адреса — не появляется.</div>
    </div>`, async () => {
    const массив = [...ov.querySelectorAll("[data-ссылка]")].map((и) => ({
      "id": и.dataset.ссылка, "имя": (системы.find((с) => с[0] === и.dataset.ссылка) || [])[1] || "",
      "url": (и.value || "").trim(),
    }));
    ссылки.сохранить(массив);
    toast("Ссылки сохранены", "ok");
  }, "Сохранить", { width: "480px" });
}

// Карточка входящего документа (мокап document13): поля с уверенностью, порогом и способом;
// действие — к проверке в «Решениях». Значения живые; переходы в системы — по настроенным
// ссылкам ({id} — идентификатор документа).
function карточкаЭДО(д) {
  const поля = (д && д["поля"]) || [];
  const строкаПоля = (п) => `<div class="entry" style="cursor:default">
    ${icon("doc")}
    <span class="col"><b>${esc(п["имя"] || "поле")} · ${esc(п["текст"] || String(п["значение"] ?? ""))}</b>
    <small>уверенность ${Math.round(Number(п["уверенность"] || 0) * 100)}% · порог ${Math.round(Number(п["порог"] || 0) * 100)}%${п["способ"] ? " · " + esc(п["способ"]) : ""}</small></span>
    ${п["подтверждено"] === "да" ? `<span class="tag ok">подтверждено</span>` : п["отклонено"] === "да" ? `<span class="tag mid">отклонено</span>` : `<span class="tag mid">ждёт</span>`}
  </div>`;
  const почему = String((д && д["почему"]) || "");
  modal("Входящий документ", `
    <h3 style="margin:2px 0 6px;font-size:15px">${esc((д && (д["название_типа"] || д["файл"])) || "документ")}</h3>
    <div style="display:flex;align-items:center;gap:10px;font-size:12px;color:var(--ink-3);margin-bottom:8px">
      <span>${esc((д && д["файл"]) || "")}${д && д["сумма"] ? " · " + esc(д["сумма"]) + " ₽" : ""}${д && д["организация"] ? " · " + esc(д["организация"]) : ""}</span>
      <span style="display:flex;gap:6px">${ссылкиНаСистемы((д && д["документ"]) || "")}</span>
    </div>
    ${почему ? `<div style="font-size:12.5px;color:var(--warn-ink);margin-bottom:10px">${esc(почему)}</div>` : ""}
    ${поля.map(строкаПоля).join("") || '<div class="empty"><p>Полей к проверке нет — документ прошёл порог.</p></div>'}
    <div class="dcard-note" style="margin-top:10px">Проверка и подтверждение полей — в «Решениях», вкладка «Первичка»: решение пишется в журнал. Переходы в системы — кнопка «Ссылки на системы» в списке ЭДО.</div>`,
    null, "Закрыть", { width: "560px" });
}
window.__apeЭДО = openЭДО;   // вход из модулей: пульт и «Сейчас» зовут экран одним именем

// «Недавние чаты» в рейле (мокап chBlock13): когда чат смонтирован, блок рисует он сам —
// с живым состоянием нитей. Вне чата слот пустовал и рейл «ничего не показывал» (слово
// владельца 14.12) — оболочка рисует компактный список сама, чат при монтировании заберёт
// слот себе. Запуск с задержкой: первый модуль грузится асинхронно, и если это чат —
// он успевает заполнить слот раньше, и оболочка не мешает.
export function initНедавние() {
  const слот = $("chBlockSlot");
  if (!слот) return;
  setTimeout(async () => {
    if (слот.children.length) return;      // чат уже владеет слотом
    let нити = [];
    try {
      const р = await api("/api/modules/chat/threads");
      // ручка отдаёт список напрямую; {threads} — запасная форма на случай обёртки
      нити = Array.isArray(р) ? р : ((р || {})["threads"] || []);
    } catch { return; }                        // ручки нет/офлайн — рейл просто без блока
    if (слот.children.length || !нити.length) return;
    слот.innerHTML = `<div class="label">Недавние чаты</div>`
      + нити.slice(0, 6).map((н) =>
        `<button type="button" class="history" data-нить="${esc(String(н.id))}" title="${esc(н.title || "Новый чат")}">${icon("chat", "sm")}<span style="flex:1;min-width:0;overflow:hidden;white-space:nowrap;text-overflow:ellipsis">${esc(н.title || "Новый чат")}</span></button>`).join("");
    слот.querySelectorAll("[data-нить]").forEach((б) => б.onclick = () => loadModule("chat", { thread: б.dataset.нить }));
  }, 2500);
}

export function initСейчас() {
  const кнопка = $("nowBtn"), край = $("edge14");
  if (кнопка) {
    кнопка.innerHTML = icon("watch");
    кнопка.onclick = () => показатьСейчас(!_сейчас.открыто);
  }
  if (край) {
    край.innerHTML = `<svg class="i"><use href="#ape-i-left"/></svg>`;
    край.onclick = () => показатьСейчас(true);
  }
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    if (_сейчас.открыто && !_сейчас.закреплено) показатьСейчас(false);
  });
  initРасходМодал();
}

// Мокап «Расходы» (budget): клик по чипу расхода в шапке — живая сводка: квота и расход
// из биллинга (тот же источник, что чип), плюс сутки по журналам (runs/spend).
function initРасходМодал() {
  const pill = $("costPill"); if (!pill || pill.onclick) return;
  pill.setAttribute("role", "button"); pill.tabIndex = 0;
  const открыть = async () => {
    const [b, s] = await Promise.all([
      api("/api/modules/cabinet/billing").catch(() => null),
      api("/api/modules/runs/spend").catch(() => null),
    ]);
    const fmt = (n) => (n >= 1e6 ? (n / 1e6).toFixed(2) + "M" : n >= 1e3 ? Math.round(n / 1e3) + "k" : String(n));
    const токены = b && !b.error && b.tokens != null ? b : null;
    // spend живой: за_сутки{всего_руб, уход_руб, доля_ухода} + по_моделям + источник.
    const за24 = s && s["за_сутки"] ? s : null;
    const тело = `
      <h2 style="font-size:18px;margin:2px 0 8px">${токены ? (Math.round(Number(токены.spent_rub || 0) * 100) / 100) + " ₽ списано" : "расход —"}</h2>
      ${токены ? `<progress max="${Number(токены.token_quota || 100)}" value="${Math.min(Number(токены.tokens || 0), Number(токены.token_quota || 100))}" style="width:100%;accent-color:var(--accent)"></progress>
      <div style="font-size:12px;color:var(--ink-3);margin-top:6px">Токены: ${fmt(токены.tokens)} из ${fmt(токены.token_quota)} (${Math.round(токены.tokens_pct || 0)}%) · остаток ${fmt(токены.tokens_remaining)}</div>` : ""}
      ${за24 ? `<div style="font-size:12.5px;color:var(--ink-2);margin-top:10px">За сутки по прогонам: ${за24["за_сутки"]["всего_руб"] ?? 0} ₽, из них наружу — ${за24["за_сутки"]["уход_руб"] ?? 0} ₽${(за24["по_моделям"] || []).length ? " · модели: " + за24["по_моделям"].map((м) => esc(String(м["модель"] || ""))).slice(0, 3).join(", ") : " · прогонов не было"}</div>` : ""}
      <div class="dcard-note" style="margin-top:10px">Счётчик — реальные токены прогонов и чата (RunMetrics). Прогоны на своей модели стоят ≈0 ₽; платный резерв включается только при отказе своего бокса.</div>`;
    modal("Расходы", тело, null, "Закрыть", { width: "420px" });
  };
  pill.onclick = открыть;
  pill.onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); открыть(); } };
}

// ── privacy-чип шапки (v11.3, мокап privacy111/rt-*) — маршрут данных: локально или наружу ──
// Мокап выводит состояние из последнего сообщения чата; здесь честная замена на живые ручки:
// runs/live (что идёт сейчас — из тика живой строки), llm-fallback (свой бокс или резерв),
// runs/spend (что было за сутки). Пять состояний мокапа сохранены: run/warn/ext/ok/plan.
let _маршрутBase = null;   // null = ручки нет на старом сайдкаре — чип молчит (hidden)
let _идут = 0;             // число идущих прогонов из tickЖивое: чип переключается с живой строкой в такт
async function зарядитьМаршрутBase() {
  const [fb, sp] = await Promise.all([
    api("/api/modules/agents/llm-fallback").catch(() => null),
    api("/api/modules/runs/spend").catch(() => null),
  ]);
  if (!fb) { _маршрутBase = null; отрисоватьМаршрутЧип(); return; }
  _маршрутBase = {
    база: fb.base_url || "", модель: fb.model || "", уход: Number(fb.total || 0),
    // spend отдаёт за_сутки{всего_руб, уход_руб} + по_моделям: числа «были ли прогоны» нет,
    // но список моделей за сутки — живой сигнал (пустой = прогонов не было).
    сутки: sp && !sp.error && sp["за_сутки"] ? {
      было: (sp["по_моделям"] || []).length > 0,
      наружу_руб: Number(sp["за_сутки"]["уход_руб"] || 0),
    } : null,
  };
  отрисоватьМаршрутЧип();
}
function отрисоватьМаршрутЧип() {
  const чип = $("routePill");
  if (!чип) return;
  const б = _маршрутBase;
  if (!б) { чип.hidden = true; return; }
  const с = б.сутки || { было: false, наружу_руб: 0 };
  let t = "План · локально", k = "plan",
    d = "Следующее поручение выполнится на своём боксе · внешних вызовов не будет.";
  if (_идут) {
    t = "Проверяем данные"; k = "run";
    d = `Идёт прогонов: ${_идут}. Фактический маршрут — в карточке прогона: «Затраты» и «Доставка».`;
  } else if (б.уход) {
    t = "Уходит в резерв"; k = "warn";
    d = `Свой бокс недоступен · прогоны уходят через платный RouteAI (откатов: ${б.уход}).`;
  } else if (с.наружу_руб > 0) {
    t = "Внешняя модель · сутки"; k = "ext";
    d = `За сутки наружу ушло ${Math.round(с.наружу_руб)} ₽ — платный резерв, а не свой бокс.`;
  } else if (с.было) {
    t = "Выполнено локально"; k = "ok";
    d = "За сутки прогоны шли на своём боксе · наружу 0 ₽.";
  }
  чип.hidden = false;
  чип.className = "privacy111 rt-" + k;
  чип.innerHTML = `${icon("shield")}<span>${esc(t)}</span>`;
  чип.title = d;
}
function модалМаршрут() {
  const б = _маршрутBase;
  if (!б) return;
  const с = б.сутки;
  modal("Маршрут данных", `
    <h2 style="font-size:18px;margin:2px 0 8px">${б.уход ? "резерв · данные уходят наружу" : "свой бокс · локально"}</h2>
    <div style="font-size:12.5px;color:var(--ink-2)">Прогоны идут: <span style="font-family:var(--mono)">${esc(б.база || "адрес не задан")}</span> · модель ${esc(б.модель || "?")}</div>
    ${с ? `<div style="font-size:12.5px;color:var(--ink-2);margin-top:8px">За сутки: ${с.было ? "прогоны были" : "прогонов не было"}, наружу — ${Math.round(с.наружу_руб)} ₽</div>` : ""}
    <div class="dcard-note" style="margin-top:10px">Маршрут каждого прогона — в его карточке: «Затраты» (модель и вызовы) и «Доставка» (что и куда передавалось). Свой бокс — данные не покидают ваш сервер; резерв — внешняя модель.</div>`,
    null, "Закрыть", { width: "420px" });
}
export function initМаршрутЧип() {
  const чип = $("routePill");
  if (!чип || чип.onclick) return;
  чип.onclick = модалМаршрут;
  зарядитьМаршрутBase();
  setInterval(зарядитьМаршрутBase, 300000);
}

export function setHitlCount(n) {
  const v = Math.max(0, Number(n) || 0);
  if (v === hitlCount) return;
  const было = hitlCount;
  hitlCount = v;
  renderNav();
  // Счётчик в трее — всегда, уведомление — только на ПРИБАВЛЕНИЕ. Иначе каждый опрос очереди
  // превращался бы в всплывающее окно, а это верный способ научить человека их закрывать не читая.
  try { window.ape?.os?.badge?.(v); } catch (e) { /* не в electron — ничего страшного */ }
  if (v > было) {
    извещение({
      title: v === 1 ? "Действие ждёт вашего решения" : `Ждут решения: ${v}`,
      body: "Агент подготовил внешнее действие и остановился до вашего «да».",
      куда: "chat",
    });
  }
}

export function setРаботаCount(находки, поля) {
  const н = Math.max(0, Number(находки) || 0);
  const п = Math.max(0, Number(поля) || 0);
  if (н === работаCount.находки && п === работаCount.поля) return;
  const было = работаCount.находки + работаCount.поля;
  работаCount = { находки: н, поля: п };
  renderNav();
  if (н + п > было) {
    извещение({
      title: н + п === 1 ? "Расчёт ждёт вашего слова" : `Ждут вашего слова: ${н + п}`,
      body: [н ? `находок: ${н}` : "", п ? `полей первички: ${п}` : ""].filter(Boolean).join(", ")
        + ". Это не отправка наружу — признание и проверка значений.",
      куда: "decisions",
      ключ: "работа",
    });
  }
}

// Уведомление ОС. Работает только в приложении (в браузере моста нет) и не повторяет одно и то
// же чаще, чем раз в минуту: прогон может доложиться дважды, человек не должен получать дубль.
const _извещено = new Map();
export function извещение({ title, body, куда, ключ }) {
  const мост = window.ape?.os?.notify;
  if (!мост) return false;
  const k = String(ключ || title || "");
  const t = Date.now();
  if (t - (_извещено.get(k) || 0) < 60000) return false;
  _извещено.set(k, t);
  try { мост({ title, body, куда }); return true; } catch (e) { return false; }
}

// Раздел в рейле — строка маршрута, как в вебе: плашка знака, подпись, полоса слева у текущего.
// Форма и цвет живут в теме (.navitem), здесь только данные: иначе вид расходился между рейлом
// десктопа и навигацией веба при каждой правке.
function railBtn(m, on) {
  const label = m.title;
  const работа = работаCount.находки + работаCount.поля;
  // Подсказка расшифровывает число: одно «7» на кнопке не говорит, что именно ждёт человека, а
  // вопросы разные — признать находку или проверить значение в документе.
  const изЧего = [работаCount.находки ? `находок: ${работаCount.находки}` : "",
                  работаCount.поля ? `полей первички: ${работаCount.поля}` : ""]
    .filter(Boolean).join(" · ");
  let badge = "", aria = label;
  if (m.id === "chat" && hitlCount) {
    // 1.3б: срок ближайшей заявки — тремя шансами заметить (строка → цвет → извещение);
    // здесь второй: цветная метка рядом со счётчиком
    let срок = "";
    if (ближнийСрок) {
      const мин = Math.max(0, Math.round((ближнийСрок.getTime() - Date.now()) / 60000));
      срок = `<span style="margin-left:6px;color:var(--warn);font:500 12px var(--font-mono)" title="Ближайший срок заявки">⏳${мин < 60 ? мин + "м" : Math.round(мин / 60) + "ч"}</span>`;
    }
    badge = `<span class="num" title="Ждут вашего решения">${hitlCount > 99 ? "99+" : hitlCount}</span>${срок}`;
    aria = `${label}, ждут решения: ${hitlCount}${ближнийСрок ? ", ближайший срок " + ближнийСрок.toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" }) : ""}`;
  } else if (m.id === "decisions" && работа) {
    badge = `<span class="num" title="${esc(изЧего)}">${работа > 99 ? "99+" : работа}</span>`;
    aria = `${label}, ${изЧего}`;
  }
  // v11.3: пункт рейла — кнопка мокапа (nav button + .on); счётчик — .num.
  return `<button type="button" class="${on ? "on" : ""}" data-id="${esc(m.id)}" title="${esc(label)}" aria-label="${esc(aria)}" aria-current="${on ? "page" : "false"}">
    ${icon(m.icon)}<span style="flex:1;min-width:0;overflow:hidden;white-space:nowrap;text-overflow:ellipsis">${esc(label)}</span>${badge}</button>`;
}
function renderNav() {
  const nav = $("railNav"); if (!nav) return;
  // Кольцо мокапа (РЕЙЛ_КОЛЬЦО): «Агенты» — каталог (псевдораздел), «Мой отдел» — пульт.
  // Прочие модули (клиенты, вертикали, служебные) в рейл не входят: клиенты и настройки —
  // подвал (renderRailFoot), остальное — палитра Ctrl K.
  const по = new Map(visibleModules().map((m) => [m.id, m]));
  nav.innerHTML = РЕЙЛ_КОЛЬЦО
    .filter((m) => m["id"] === "agents-catalog" || по.has(m["id"]))
    .map((m) => railBtn(m, m["id"] === active)).join("");
  // Подвал рейла — мокап foot: Клиенты (link) и Настройки (gear). «Настройки» — не модуль,
  // а живой модал инструментов, поэтому фильтр по модулям его не трогает.
  const под = $("railFoot");
  if (под) {
    под.innerHTML = [
      по.has("clients") ? { "id": "clients", "title": "Клиенты", "icon": "link" } : null,
      { "id": "settings", "title": "Настройки", "icon": "gear" },
    ].filter(Boolean).map((м) => railBtn(м, false)).join("");
    под.querySelectorAll("[data-id]").forEach((b) => { b.onclick = () => (b.dataset.id === "settings" ? модалНастройки() : loadModule(b.dataset.id)); });
  }
  nav.querySelectorAll("[data-id]").forEach((b) => { b.onclick = () => loadModule(b.dataset.id); });
}

// «Настройки» (мокап foot): живые инструменты в одном месте — ссылки на системы, тема,
// расходы, клиенты, учётная запись. Модель — состоянием (смена на сервере).
function модалНастройки() {
  modal("Настройки", `<div style="display:flex;flex-direction:column;gap:6px">
      <div class="entry" style="cursor:pointer" id="stLinks">${icon("link")}
        <span class="col"><b>Ссылки на системы</b><small>1С, ЭДО, Redmine — переходы из карточек документов</small></span>${icon("right")}</div>
      <div class="entry" style="cursor:pointer" id="stTheme">${icon("moon")}
        <span class="col"><b>Сменить тему</b><small>светлая / тёмная</small></span>${icon("right")}</div>
      <div class="entry" style="cursor:pointer" id="stBudget">${icon("ticket")}
        <span class="col"><b>Расходы</b><small>квота и расход за сутки</small></span>${icon("right")}</div>
      <div class="entry" style="cursor:pointer" id="stClients">${icon("user")}
        <span class="col"><b>Клиенты</b><small>источники и ЭДО</small></span>${icon("right")}</div>
      <div class="entry" style="cursor:pointer" id="stMe">${icon("key")}
        <span class="col"><b>Учётная запись</b><small>имя, отдел, выход</small></span>${icon("right")}</div>
    </div>`, null, "Закрыть", { width: "460px" });
  const к = (id) => document.querySelector("#" + id);
  if (к("stLinks")) к("stLinks").onclick = (e) => { e.stopPropagation(); модалСсылки(); };
  if (к("stTheme")) к("stTheme").onclick = () => { const т = $("themeBtn"); if (т) т.click(); };
  if (к("stBudget")) к("stBudget").onclick = () => { const р = $("costPill"); if (р) р.click(); };
  if (к("stClients")) к("stClients").onclick = () => { loadModule("clients"); };
  if (к("stMe")) к("stMe").onclick = () => { const м = $("meBtn"); if (м) м.click(); };
}

// ── Отделы в рейле (оболочка v5): отделы — навигация первого класса, не вкладка внутри агентов ──
let ОТДЕЛЫ = [];          // [{id, title, mission, ика}]
// Рабочее место = чей пульт открыт (ADR-99). Отдел из доступа задаёт место сотруднику; у
// администратора с полным рейлом место выбирается «формой отдела» в шапке (ape_dept_sel).
// Очереди чата и «Решений» следуют месту: иначе админу сыпались цепочки ВСЕХ отделов, и чужие
// подтверждения вытесняли его работу (просьба владельца 02.12).
function отдел_места() {
  // ctx.user бывает null (вход ещё не состоялся): `(ctx.user || {}) && ctx.user.department`
  // всё равно читал бы .department у null — правый операнд && вычисляется при truthy левого,
  // а {} truthy. Гонка убивала boot на loadОтделы: рейл нарисован, кнопки отдела нет.
  const мой = String(((ctx.user || {}).department) || "");
  if (мой && мой !== "*") return мой;
  try { return localStorage.getItem("ape_dept_sel") || ""; } catch { return ""; }
}
async function loadОтделы() {
  try {
    const fams = await api("/api/modules/agents/families");
    const список = (Array.isArray(fams) ? fams : [])
      .map((f) => ({ id: f.id, title: f.title || f.id, mission: f.mission || "", ика: null }));
    await Promise.all(список.map(async (о) => {
      try {
        const и = await api("/api/modules/agents/families/ika?family=" + encodeURIComponent(о.id) + "&дней=30");
        о.ика = (и || {})["ика"] ?? null;
      } catch { /* бейдж «—»: число без данных лучше сломанной навигации */ }
    }));
    ОТДЕЛЫ = список;
  } catch { ОТДЕЛЫ = []; }
  брендОбновить();
  статусОбновить();
}
// ── бренд-чип отдела в шапке + статус-строка (мокап-dark 21.11, полное соответствие) ──
// Отдел живёт в шапке рядом с логотипом: название = вход на его пульт, клик — смена отдела.
function брендОбновить() {
  const б = $("brandDept"); if (!б) return;
  const м = отдел_места();
  const о = (м && м !== "*" && ОТДЕЛЫ.find((x) => x.id === м)) || null;
  // v11.3: чип отдела шапки — «{отдел} ⌄» (мокап: headDept, смена места по клику)
  б.textContent = (о ? о.title : "отдел") + " ⌄";
  б.onclick = () => выбратьОтделОкно();
}
function выбратьОтделОкно() {
  if (!ОТДЕЛЫ.length) return;
  const м = отдел_места();
  const строки = ОТДЕЛЫ.map((о) => {
    const кл = о.ика == null ? "" : о.ика >= 90 ? " bdg-ok" : о.ика >= 70 ? " bdg-mid" : " bdg-sev";
    return `<button class="navitem${м === о.id ? " on" : ""}" data-pd="${esc(о.id)}" style="border-radius:var(--r-md);width:100%">
      <span class="lbl" style="font-weight:600">${esc(о.title)}</span><span class="bdg${кл}">${о.ика == null ? "—" : о.ика}</span></button>`;
  }).join("");
  const ov = openOverlay({ label: "Мой отдел", html: `<div class="ape-modal" style="width:min(460px,92vw)">
    <div class="lbl">мой отдел</div><h2>Отдел: чей пульт открыт</h2>
    <div id="mBody" style="display:flex;flex-direction:column;gap:4px">${строки}</div></div>` });
  ov.querySelectorAll("[data-pd]").forEach((b) => (b.onclick = () => { открытьОтдел(b.dataset.pd); ov.close(); }));
}
function статусОбновить() {
  const с = $("statusbar"); if (!с) return;
  const м = отдел_места();
  const о = (м && м !== "*" && ОТДЕЛЫ.find((x) => x.id === м)) || null;
  const версия = (($("verChip") || {}).textContent || "").replace(/^v/, "") || "";
  const д = new Date(Date.now() + 3 * 3600000);
  const время = `МСК ${String(д.getUTCHours()).padStart(2, "0")}:${String(д.getUTCMinutes()).padStart(2, "0")}`;
  const уровень = о && о.ика != null ? (о.ика >= 90 ? "повышенная" : о.ика >= 70 ? "стандартная" : "суженная") : "";
  const тон = о && о.ика != null ? (о.ика >= 90 ? "ok" : о.ика >= 70 ? "warn" : "danger") : "";
  с.innerHTML = `<span>ABOP${версия ? " " + версия : ""}</span><span class="sep" aria-hidden="true"></span>`
    + (о && о.ика != null
        ? `<span style="display:inline-flex;align-items:center;gap:7px"><span class="dot dot-${тон}"></span> ИКА ${о.ика} · автономия: ${уровень}</span><span class="sep" aria-hidden="true"></span>`
        : "")
    + `<span class="spacer" style="flex:1"></span><span>${время}</span>`;
}
setInterval(статусОбновить, 60000);

function открытьОтдел(id) {
  try { localStorage.setItem("ape_dept_sel", id); } catch { /* приватное окно */ }
  loadModule("agents", { dept: id });
}

// Свёрнутый рейл: место под работу на небольшом экране. Выбор человека переживает перезапуск —
// иначе каждый вход возвращал меню в состояние по умолчанию.
const LS_RAIL = "ape_rail_min";   // переименован при переносе на abop.css: старый «свёрнутый» не наследуется
function railNarrow() { try { return localStorage.getItem(LS_RAIL) === "1"; } catch { return false; } }
function applyRail() {
  // v11.3: сворот рейла = body.closed (мокап: .closed #app — колонка навигации 0, nav скрыт).
  document.body.classList.toggle("closed", railNarrow());
  const f = $("railFold");
  if (f) {
    f.innerHTML = icon(railNarrow() ? "right" : "left");
    const что = railNarrow() ? "Развернуть меню" : "Свернуть меню";
    f.title = что; f.setAttribute("aria-label", что);
    f.onclick = toggleRail;
  }
  // Быстрые кнопки v11.3 — статичны в рейле (мокап): «Новый чат» — главное действие входа.
  const nc = $("newChat");
  if (nc) nc.onclick = () => loadModule("chat", { newChat: true });
}
function toggleRail() {
  try { localStorage.setItem(LS_RAIL, railNarrow() ? "0" : "1"); } catch { /* приватное окно */ }
  applyRail();
}

// Быстрые функции в рейле (настраиваемые, persist localStorage) — из макета.
const QF_DEFAULT = ["new"];
function quickActions() {
  const a = [
    { id: "new", label: "Новый чат", icon: "plus", run: () => loadModule("chat", { newChat: true }) },
    { id: "palette", label: "Команды", icon: "search", run: openPalette },
    { id: "theme", label: "Тема", icon: "moon", run: toggleTheme },
  ];
  // В палитре — ВСЕ разделы, включая убранные из маршрута: убрать кнопку не значит отнять раздел.
  // Храним ИМЯ значка, а не его разметку: кнопка рисуется в двух видах (узкий рейл и широкий),
  // и готовая разметка в данных означала бы, что один из видов получит чужой размер.
  MODULES.filter((m) => canSee(m.id)).forEach((m) => a.push({ id: "mod:" + m.id, label: m.title, icon: m.icon, run: () => loadModule(m.id) }));
  // Мокап нового дизайна (v11.3) — вагон переноса «как есть» (слово владельца 13.12):
  // файл живёт в бандле, вход — только руководителю, аналитику витрина переноса не нужна.
  if (levelAtLeast("manager")) a.push({ id: "design", label: "Дизайн v11.3 · мокап", icon: "pencil", run: открытьМокапДизайна });
  return a;
}
function getPins() { try { return JSON.parse(localStorage.getItem("ape_quickfns")) || QF_DEFAULT; } catch { return QF_DEFAULT; } }
function slotBtn(inner, attrs, title, dashed) {
  // Свёрнутый рейл — только плашка знака; развёрнутый — строка с подписью, как у разделов:
  // два разных вида одной кнопки в одном меню выглядели как две разные системы.
  if (railNarrow()) {
    const b = dashed ? "dashed var(--line-2)" : "solid var(--line)";
    return `<button ${attrs} title="${esc(title)}" aria-label="${esc(title)}" style="width:44px;height:44px;display:flex;align-items:center;justify-content:center;border:1px ${b};border-radius:var(--r-md);background:var(--panel);color:var(--ink-2);font-size:15px">${inner}</button>`;
  }
  return `<button class="navitem" ${attrs} title="${esc(title)}" aria-label="${esc(title)}" style="border-radius:var(--r-md);padding:7px 10px 7px 8px">
    <span class="glyph" aria-hidden="true"${dashed ? ' style="border:1px dashed var(--line-2);background:transparent"' : ""}>${inner}</span><span class="lbl">${esc(title)}</span></button>`;
}
function renderQuick() {
  const el = $("railQuick"); if (!el) return;
  const acts = quickActions(), pins = getPins();
  el.innerHTML = pins.map((id) => { const a = acts.find((x) => x.id === id); return a ? slotBtn(icon(a.icon, "lg"), `data-id="${esc(a.id)}"`, a.label) : ""; }).join("")
    + slotBtn(icon("plus", "lg"), `id="qfAdd"`, "Настроить", true);
  el.querySelectorAll("[data-id]").forEach((b) => b.onclick = () => { const a = acts.find((x) => x.id === b.dataset.id); if (a) a.run(); });
  $("qfAdd").onclick = openQuickManage;
}
function openQuickManage() {
  const acts = quickActions(), pins = getPins();
  modal("Быстрые функции в меню",
    acts.map((a) => `<label style="display:flex;gap:8px;align-items:center;padding:7px 0;font-size:13px;cursor:pointer"><input type="checkbox" class="qfc" value="${esc(a.id)}" ${pins.includes(a.id) ? "checked" : ""}/> ${icon(a.icon)} ${esc(a.label)}</label>`).join(""),
    (b) => { localStorage.setItem("ape_quickfns", JSON.stringify([...b.querySelectorAll(".qfc:checked")].map((x) => x.value))); renderQuick(); }, "Сохранить", { width: "420px" });
}

// ── модули: кэш вместо пересоздания (D-H11), намерения при переходе (D-H6/D-H8) ─────────────────
// back13 (мокап): «Назад · Alt + ←» в шапке. История — стек разделов; глубина 30, повторный
// вход в тот же раздел стек не растит. Внутренние экраны раздела (карточка прогона, вкладка)
// в стек не идут — назад возвращает к разделу, как в мокапе возвращало к виду.
let _история = [];
function записатьИсторию(id) {
  if (_история[_история.length - 1] === id) return;
  _история.push(id);
  if (_история.length > 30) _история.shift();
  const к = $("backBtn");
  if (к) к.hidden = _история.length <= 1;
}
function назадРаздел() {
  _история.pop();                      // текущий раздел
  const пред = _история.pop();
  if (пред) loadModule(пред);
  const к = $("backBtn");
  if (к) к.hidden = _история.length <= 1;
}

async function loadModule(id, intent, _без_истории = false) {
  if (!_без_истории) записатьИсторию(id);
  // v11.3: «Агенты» (каталог) — навигационный псевдораздел: тот же модуль, вход во вкладку.
  // Подсветка в рейле остаётся у каталога: после монтирования модуля возвращаем active.
  if (id === "agents-catalog") {
    const инт = Object.assign({ catalog: true }, intent || {});
    await loadModule("agents", инт, true);
    active = "agents-catalog"; renderNav();
    return;
  }
  const m = MODULES.find((x) => x.id === id);
  if (!m) { toast("Модуль «" + id + "» недоступен", "warn"); return; }
  active = id; renderNav();
  const panel = $("panel");
  // Модуль ОСТАЁТСЯ в кэше даже при ошибке монтирования: иначе его root выпадал из списка
  // скрытия и карточка «не загрузился» навсегда висела поверх других разделов (глюк 22.11).
  mounted.forEach((rec, k) => { rec.root.hidden = k !== id; });
  let rec = mounted.get(id);
  if (!rec) {
    const root = document.createElement("div");
    root.dataset.module = id;
    root.innerHTML = `<div style="flex:1;padding:24px;display:flex;flex-direction:column;gap:12px"><div class="skeleton" style="height:28px;width:40%"></div><div class="skeleton" style="height:14px;width:70%"></div><div class="skeleton" style="height:120px"></div></div>`;
    panel.appendChild(root);
    rec = { root, mod: null, intent: intent || null };
    mounted.set(id, rec);
  }
  const смонтировать = async () => {
    rec.root.hidden = false;
    rec.root.innerHTML = `<div style="flex:1;padding:24px;display:flex;flex-direction:column;gap:12px"><div class="skeleton" style="height:28px;width:40%"></div><div class="skeleton" style="height:14px;width:70%"></div><div class="skeleton" style="height:120px"></div></div>`;
    try {
      const mod = await import(`../modules/${m.ui}/panel.js`);
      rec.root.innerHTML = "";
      rec.mod = mod;
      ctx.takeIntent = () => { const i = rec.intent; rec.intent = null; return i; };
      await mod.mount(rec.root, ctx);
    } catch (e) {
      rec.mod = null;
      const сломан = e instanceof SyntaxError || /Invalid or unexpected token|Unexpected (token|identifier|end of input)|failed to fetch dynamically imported module|is not defined/i.test(String(e && (e.message || e)));
      const почему = сломан
        ? "Код раздела повреждён: " + esc(String((e && e.message) || e).slice(0, 200)) + ". Сеть тут ни при чём — обновите приложение или сообщите об этом."
        : esc(humanError(e));
      rec.root.innerHTML = `<div style="padding:24px;display:flex;flex-direction:column;gap:10px;max-width:560px"><div style="font-weight:700">Раздел «${esc(m.title)}» не загрузился</div><div class="danger-ink" style="font-size:12.5px;line-height:1.55">${почему}</div><button class="btn" id="modRetry" style="align-self:flex-start">Повторить</button></div>`;
      rec.root.querySelector("#modRetry").onclick = смонтировать;
      console.error(e);
    }
  };
  // Повторный вход в кэшированный модуль: просто показать и отдать намерение.
  if (rec.mod) {
    if (intent) rec.root.dispatchEvent(new CustomEvent("ape:intent", { detail: intent }));
    return;
  }
  await смонтировать();
  if (intent) rec.root.dispatchEvent(new CustomEvent("ape:intent", { detail: intent }));
}

function reloadModule(id) { const rec = mounted.get(id); if (rec) { rec.root.remove(); mounted.delete(id); } if (active === id) loadModule(id); }
// Мягкое обновление после возврата связи: раздел перечитывает свои данные САМ, оставаясь на месте.
// Пересборка разделов тут не годится — она уничтожает то, чего ещё нет на сервере: незаписанный
// новый чат, набранный текст, выбранный профиль. Один сорвавшийся опрос — и человека выбрасывало
// в последний чат, где шла цепочка.
function relinkModules() { mounted.forEach((rec) => rec.root.dispatchEvent(new CustomEvent("ape:relink"))); }
function reloadAll() { const cur = active; mounted.forEach((rec) => rec.root.remove()); mounted.clear(); if (cur) loadModule(cur); }

// Когда проверяли обновления — на самом значке версии. Молчание апдейтера не должно читаться
// как «у вас последняя версия»: 27.10.2026 на машине неделю стояла 1.0.27 при вышедшей 1.0.31,
// и по экрану это было никак не отличить от «всё свежее».
async function показатьПроверку() {
  const v = $("verChip"); if (!v || !window.ape || !window.ape.updater || !window.ape.updater.state) return;
  let с = null;
  try { с = await window.ape.updater.state(); } catch { с = null; }
  if (!с) return;
  if (!с["поддержано"]) { v.title = "Авто-обновление выключено в этой сборке — обновлять вручную"; return; }
  const ручной = с["канал"] === "ручной";
  const когда = с["проверено"] ? Math.round((Date.now() - с["проверено"]) / 60000) : null;
  const давность = когда == null ? "проверки ещё не было"
    : когда < 1 ? "проверено только что"
      : когда < 60 ? `проверено ${когда} мин назад`
        : `проверено ${Math.round(когда / 60)} ч назад`;
  v.title = с["ошибка"]
    ? `Обновления: проверка не удалась (${с["ошибка"]}). Повторю сама, можно и вручную: «Проверить обновления».`
    : с.state === "ready" ? `Обновление v${с.version} скачано — перезапустите, чтобы поставить`
      : с.state === "manual" ? `Вышла версия v${с.version} — на macOS её ставят вручную, нажмите «Скачать»`
        : с.state === "available" ? `Найдено обновление v${с.version} — скачиваю`
          : ручной ? `Установлена последняя версия · ${давность} · на macOS обновление ставится вручную`
            : `Установлена последняя версия · ${давность}`;
  // Сорвавшуюся проверку человек должен видеть, а не узнавать из подсказки под курсором. То же
  // и с вышедшей версией на маке: окно перезагружают (своей же полосой «интерфейс обновился»),
  // а событие апдейтера приходит раз в шесть часов — без этого баннер пропадал бы до вечера.
  if (с["ошибка"]) renderUpdate({ state: "error", message: с["ошибка"] });
  else if (с.state === "manual") renderUpdate({ state: "manual", version: с.version });
}

function renderUpdate(s) {
  const bar = $("updateBar"); if (!bar) return;
  const show = (html, bg) => {
    bar.style.display = "flex";
    bar.style.cssText += ";align-items:center;gap:12px;padding:8px 16px;border-bottom:1px solid var(--line);font-size:13px;" + (bg ? "background:var(--accent-bg)" : "background:var(--panel)");
    bar.innerHTML = html;
  };
  if (s.state === "ui") {
    show(`<span style="flex:1;display:flex;align-items:center;gap:8px">${icon("refresh")} Интерфейс обновился — обновите окно, чтобы увидеть изменения</span>`
         + `<button class="btn ok sm" id="uiNow">Обновить окно</button>`, true);
    const b = $("uiNow"); if (b) b.onclick = () => location.reload();
    return;
  }
  if (s.state === "downloading") show(`${icon("download")} Обновление ${s.version ? "v" + esc(s.version) : ""} — скачивается ${s.percent || 0}%`);
  else if (s.state === "available") show(`${icon("download")} Найдено обновление v${esc(s.version)} — скачиваю…`);
  else if (s.state === "ready") {
    show(`<span style="flex:1;display:flex;align-items:center;gap:8px">${icon("check")} Обновление <b>v${esc(s.version)}</b> готово к установке</span><button class="btn primary sm" id="updNow">Перезапустить и обновить</button>`, true);
    const b = $("updNow"); if (b) b.onclick = () => window.ape.updater.install();
  } else if (s.state === "manual") {
    // macOS: установить обновление приложение не может (сборка подписана ad-hoc, Squirrel.Mac
    // такую не принимает), но молчать о вышедшей версии — хуже: на маке об этом узнавали
    // только со слов. Поэтому баннер говорит прямо и ведёт к файлу.
    show(`<span style="flex:1;display:flex;align-items:center;gap:8px">${icon("download")} Вышла версия <b>v${esc(s.version)}</b> — на macOS её ставят вручную</span>`
         + `<button class="btn primary sm" id="updGet">Скачать</button>`, true);
    const b = $("updGet"); if (b) b.onclick = () => window.ape.updater.download();
  } else if (s.state === "error") show(`<span class="faint">Апдейтер: ${esc((s.message || "").slice(0, 120))}</span>`);
  else bar.style.display = "none";
}

// ── баннер состояния модели ─────────────────────────────────────────────────────────────────
// Полоса молчит, пока модель здорова: состояние интересно, только когда оно ухудшилось —
// свой бокс не отвечает, ушли в откат каскада, кредит GPU на исходе. Проверки дёшевы:
// health бокса кэшируется на сервере 60 с, кредит GPU — 10 мин; без входа/сервера прячем.
function renderModel(s) {
  const bar = $("modelBar"); if (!bar) return;
  const полоса = (html) => {
    bar.style.display = "flex";
    bar.style.cssText += ";align-items:center;gap:12px;padding:8px 16px;border-bottom:1px solid var(--line);font-size:13px;background:var(--accent-bg)";
    bar.innerHTML = html;
  };
  if (!s || s.ок === false || s.detail) { bar.style.display = "none"; return; }
  const loc = s.local || {}, fb = (s.fallback || {}).last || {}, gpu = s.gpu || {};
  const t = fb.at ? Date.parse(fb.at) : NaN;
  const давность = isNaN(t) ? null : Math.round((Date.now() - t) / 60000);
  if (s.self_hosted && loc.configured && loc.ok === false)
    полоса(`<span style="flex:1;display:flex;align-items:center;gap:8px">${icon("watch")} Модель: свой бокс не отвечает — следующий вызов уйдёт в откат каскада${s.active ? ` (активна «${esc(s.active)}»)` : ""}</span>`);
  else if (fb.model && давность != null && давность >= 0 && давность < 30)
    полоса(`<span style="flex:1;display:flex;align-items:center;gap:8px">${icon("watch")} Модель: своя не ответила — работаем на откате «${esc(fb.model)}» (${давность < 1 ? "только что" : давность + " мин назад"})</span>`);
  else if (gpu.hours_left != null && gpu.hours_left < 4)
    полоса(`<span style="flex:1;display:flex;align-items:center;gap:8px">${icon("watch")} GPU-кредит: $${esc(String(gpu.credit))} ≈ ${gpu.hours_left} ч работы бокса</span>`);
  else bar.style.display = "none";
}

async function проверитьМодель() {
  let s = null;
  try { s = await api("/api/llm-status"); } catch { s = null; }
  renderModel(s);
}

// ── обновление интерфейса без перезапуска ────────────────────────────────────────────────────
//
// Интерфейс приезжает с сервера, но сайдкар тянул его только при старте: приложение живёт в
// трее неделями, и правки не доходили до человека. Теперь окно спрашивает версию бандла и, когда
// она разошлась, предлагает обновиться. Молча не перезагружаем: в чате может лежать набранный
// текст, а в «Решениях» — открытая карточка.
const ИНТЕРФЕЙС_ПРОВЕРКА = 10 * 60 * 1000;
let _версияUI = "";
let _ждётОбновления = false;

async function проверитьИнтерфейс(руками) {
  let с = null;
  try { с = await api("/api/ui/version"); }
  catch (e) {
    // Старый движок приложения этой ручки не знает — это не ошибка, а его версия.
    if (руками) toast("Обновление интерфейса на лету появилось в версии 1.0.33 — обновите приложение", "warn");
    return null;
  }
  if (!_версияUI) _версияUI = String((с && с["кэш"]) || "");
  const сервер = String((с && с["сервер"]) || "");
  if (руками && с && с["почему"]) toast("Интерфейс: " + с["почему"], "warn");
  if (сервер && _версияUI && сервер !== _версияUI && !_ждётОбновления) {
    _ждётОбновления = true;
    // Тянем новый бандл в кэш сайдкара, чтобы перезагрузка окна показала уже свежий интерфейс.
    try { await api("/api/ui/sync", { method: "POST", body: "{}" }); } catch (e) { /* покажем как есть */ }
    renderUpdate({ state: "ui", version: сервер });
  } else if (руками) {
    toast("Интерфейс актуален", "ok");
  }
  return с;
}

function applyTheme(t) {
  document.documentElement.dataset.theme = t;
  // v11.3: тему несёт body (слой мокапа: body[data-theme=light] перекрывает токены)
  document.body.dataset.theme = t;
  const b = $("themeBtn");
  if (b) { b.innerHTML = icon(t === "light" ? "sun" : "moon", "lg"); b.setAttribute("aria-label", t === "light" ? "Тема: светлая. Переключить на тёмную" : "Тема: тёмная. Переключить на светлую"); }
}
function toggleTheme() { const t = (localStorage.getItem("ape_theme") || "dark") === "dark" ? "light" : "dark"; localStorage.setItem("ape_theme", t); applyTheme(t); }
function initTheme() { applyTheme(localStorage.getItem("ape_theme") || "dark"); const b = $("themeBtn"); if (b) b.onclick = toggleTheme; }

// ── командная палитра (Ctrl+K) — из макета «Поиск и команды» ────────────────────────────────────
function buildCommands() {
  // Палитра знает про ВСЕ разделы, включая убранные из маршрута («Находки», «Источники»): кнопку
  // убрали, раздел остался — иначе это не уборка интерфейса, а потеря функции.
  const cmds = MODULES.filter((m) => canSee(m.id)).map((m) => ({
    glyph: m.icon, label: "Открыть: " + m.title,
    note: HIDDEN_MODULES.has(m.id) ? "раздел · не в маршруте" : "раздел",
    run: () => loadModule(m.id) }));
  cmds.push({ glyph: "plus", label: "Новый чат", note: "чат", keys: "Alt N", run: () => loadModule("chat", { newChat: true }) });
  cmds.push({ glyph: "moon", label: "Переключить тему", note: "светлая / тёмная", run: toggleTheme });
  if (!ctx.authed) cmds.push({ glyph: "key", label: "Войти в ABOP", note: "вход", run: startLogin });
  if (window.ape && window.ape.updater) cmds.push({ glyph: "download", label: "Проверить обновления", note: "апдейтер", run: () => window.ape.updater.check() });
  cmds.push({ glyph: "refresh", label: "Обновить интерфейс", note: "подтянуть свежий UI с сервера", run: () => проверитьИнтерфейс(true) });
  if (levelAtLeast("manager")) cmds.push({ glyph: "pencil", label: "Дизайн v11.3 · мокап", note: "перенос · как есть", run: открытьМокапДизайна });
  if (levelAtLeast("manager")) cmds.push({ glyph: "pencil", label: "Дизайн v11.3: " + (слойДизайна113() ? "выключить" : "включить"), note: "слой нового дизайна · перезагрузка", run: переключитьДизайн113 });
  return cmds;
}

// Мокап нового дизайна v11.3 — в десктоп «как есть» (слово владельца 13.12): файл едет бандлом
// (design/v11.html, путь А — git-деплой без пересборки .exe), iframe — тот же приём, что экран
// Верстака из пульта. Данные постановочные: это витрина врат переноса, экраны пускаются вживую
// по одному и только после подтверждения владельца.
function открытьМокапДизайна() {
  modal("Дизайн · v11.3.2",
    `<iframe class="dsn-frame" src="${API}/ui/design/v11.html" title="Мокап нового дизайна десктопа"></iframe>`,
    null, "Закрыть", { kicker: "мокап как есть · данные постановочные", width: "1380px" });
}
function openPalette() {
  if (document.getElementById("cmdPalette")) return;
  const all = buildCommands();
  const ov = openOverlay({
    label: "Палитра команд",
    className: "",
    html: `<div class="modal pal" id="cmdPalette" role="dialog" aria-modal="true" aria-label="Палитра команд">
      <input id="cmdInp" class="pal-input" placeholder="Команда или раздел…" autocomplete="off" aria-label="Поиск команд"/>
      <div id="cmdList" class="pal-list" role="listbox"></div>
      <div class="modal-foot" style="justify-content:flex-end"><span class="origin">↑↓ — выбор · Enter — выполнить · Esc — закрыть</span></div></div>`,
  });
  let items = all, sel = 0;
  const list = ov.querySelector("#cmdList");
  const runSel = () => { const c = items[sel]; ov.close(); if (c) c.run(); };
  const paint = () => {
    list.innerHTML = items.map((c, i) => `<button class="pal-item${i === sel ? " on" : ""}" role="option" aria-selected="${i === sel}" data-i="${i}">
      <span class="rail-ico" aria-hidden="true">${icon(c.glyph || "dot")}</span>
      <span style="flex:1;min-width:0;font-weight:600">${esc(c.label)}</span>
      ${c.note ? `<span class="cap">${esc(c.note)}</span>` : ""}
      ${c.keys ? `<span class="kbd">${esc(c.keys)}</span>` : ""}</button>`).join("")
      || `<div style="padding:26px;text-align:center;font-size:12.5px;color:var(--ink-3)">Ничего не нашлось.</div>`;
    list.querySelectorAll(".cmd").forEach((e) => { e.onmouseenter = () => { sel = +e.dataset.i; paint(); }; e.onclick = runSel; });
  };
  const inp = ov.querySelector("#cmdInp");
  inp.oninput = () => { const q = inp.value.toLowerCase(); items = all.filter((c) => c.label.toLowerCase().includes(q)); sel = 0; paint(); };
  ov.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown") { sel = Math.min(sel + 1, items.length - 1); paint(); e.preventDefault(); }
    else if (e.key === "ArrowUp") { sel = Math.max(sel - 1, 0); paint(); e.preventDefault(); }
    else if (e.key === "Enter") { e.preventDefault(); runSel(); }
  });
  paint(); inp.focus();
}

// ── расход в шапке: реальный биллинг из RunMetrics (тот же источник, что чип в чате) ─────────────
// v11.3 (мокап budget): «₽» + списано + тонкая полоска квоты + токены. Прежняя версия писала
// в #costVal/#quotaVal, которых никто не создавал, — индикатор молча не рисовался вовсе.
async function refreshCost() {
  try {
    const b = await api("/api/modules/cabinet/billing");
    const pill = $("costPill");
    if (!pill) return;
    if (b && !b.error && b.tokens != null) {
      const fmt = (n) => (n >= 1e6 ? (n / 1e6).toFixed(1) + "M" : n >= 1e3 ? Math.round(n / 1e3) + "k" : String(n));
      const pct = Math.min(100, Math.round(b.tokens_pct || 0));
      const тон = pct >= 90 ? "var(--danger)" : pct >= 70 ? "var(--warn)" : "var(--accent)";
      const цифра = pct >= 90 ? "var(--danger-ink)" : pct >= 70 ? "var(--warn-ink)" : "var(--text-3)";
      pill.innerHTML = `<span style="font-family:var(--font-mono);font-size:11.5px;color:var(--text-2)">₽ ${b.spent_rub ? Math.round(Number(b.spent_rub) * 100) / 100 : "≈0"}</span>
        <span style="display:block;width:64px;height:3px;border-radius:12px;background:var(--border);overflow:hidden" aria-hidden="true"><i style="display:block;height:100%;width:${pct}%;background:${тон}"></i></span>
        <span id="quotaVal" style="font-family:var(--font-mono);font-size:10.5px;color:${цифра}" title="остаток ${fmt(b.tokens_remaining)} токенов · ${100 - pct}% квоты">${fmt(b.tokens)}/${fmt(b.token_quota)}</span>`;
    } else if (ctx.authed) {
      pill.innerHTML = `<span style="font-family:var(--font-mono);font-size:11.5px;color:var(--text-3)">квота —</span>`;
    } else { pill.innerHTML = ""; }
  } catch { /* шапка не критична */ }
}
window.__apeRefreshCost = refreshCost;   // модули дёргают после платных прогонов (два счётчика — один источник)

// ── модель-чип шапки (решение допроса 28.11, ADR-092/FR-7): куда идут прогоны ────────────────
// «свой бокс · Qwen3-30B» рядом со связью; уход в платный резерв = warn-точка + тост один раз.
// Источники уже есть: /api/models (llm_active) и last_fallback у сайдкара.
let __модельТост = false;
async function refreshModelChip() {
  const pill = $("modelPill");
  if (!pill) return;
  let base = "", model = "", fb = null;
  try {
    fb = await api("/api/modules/agents/llm-fallback");   // одна ручка: модель + отвалы
    base = fb.base_url || ""; model = fb.model || "";
  } catch { /* ручки нет на старом сайдкаре — чип просто молчит */ }
  const уход = !!(fb && fb.total);
  const свой = /82\.|local|127\.0\.0\.1/.test(base || "");
  pill.innerHTML = уход
    ? '<span class="dot dot-warn"></span><span>уход: RouteAI</span>'
    : '<span class="dot dot-ok"></span><span>свой бокс · ' + (model ? model.slice(0, 18) : "?") + "</span>";
  pill.title = "Куда идут прогоны: " + (base || "не задан") + (уход ? " · откатов на облако: " + fb.total : " · свой бокс, 0 ₽ за токены");
  if (уход && !__модельТост) {
    __модельТост = true;
    извещение({ title: "Бокс недоступен — прогоны уходят в резерв",
      body: "RouteAI, платно · откатов: " + fb.total, куда: "cabinet", ключ: "модель" });
  }
  if (!уход) __модельТост = false;
}

// ── загрузка: движок может подниматься дольше окна → экран с ретраем, а не «Проверь сайдкар» (D-H2) ──
async function waitEngine() {
  const panel = $("panel");
  for (let i = 0; ; i++) {
    try { return await api("/api/health"); }
    catch {
      if (i === 0) panel.innerHTML = `<div style="flex:1;display:flex;align-items:center;justify-content:center"><div style="display:flex;flex-direction:column;align-items:center;gap:14px;text-align:center;max-width:380px;animation:ape-in .3s ease">
        ${apeMascot("thinking", 64)}<div style="font-size:17px;font-weight:700">Запускаю движок…</div>
        <div id="engNote" style="font-size:12.5px;color:var(--ink-2);line-height:1.5">Локальный сервис ABOP Desktop поднимается. Обычно это несколько секунд.</div>
        <button class="btn" id="engRetry" style="display:none">Повторить</button></div></div>`;
      if (i >= 12) { const n = $("engNote"), b = $("engRetry"); if (n) n.textContent = "Движок не отвечает. Перезапустите приложение или нажмите «Повторить»."; if (b) { b.style.display = ""; await new Promise((r) => { b.onclick = r; }); i = 0; continue; } }
      await new Promise((r) => setTimeout(r, 1200));
    }
  }
}

// ── состояние связи с ABOP: честная деградация вместо пустых панелей ──────────────────────
// Локальный движок приложения может быть жив, а сервер — нет: тогда история чата и настройки доступны,
// а запуск агентов и очередь подтверждений — нет. Показываем это в шапке, а не в каждой ошибке.
let linkOk = true, linkTimer = null;
let linkState = { phase: "checking", url: "", error: "", at: 0, engine: true };

// Светофор связи: зелёный — ABOP отвечает, жёлтый — идёт проверка, красный — не отвечает.
// Индикатор виден ВСЕГДА: раньше он появлялся только при аварии, и рабочее состояние ничем не
// подтверждалось — было не отличить «всё хорошо» от «проверка зависла».
const LINK_LOOK = {
  ok:       { dot: "var(--ok-ink)",     ink: "var(--ink-2)",      text: "ABOP на связи",      bg: "var(--ok-bg)",     br: "var(--ok-line)" },
  checking: { dot: "var(--warn-ink)",   ink: "var(--ink-2)",      text: "проверяю связь…",    bg: "var(--warn-bg)",   br: "var(--warn-line)" },
  down:     { dot: "var(--danger-ink)", ink: "var(--danger-ink)", text: "Нет связи с ABOP",   bg: "var(--danger-bg)", br: "var(--danger-line)" },
  engine:   { dot: "var(--danger-ink)", ink: "var(--danger-ink)", text: "Движок не отвечает", bg: "var(--danger-bg)", br: "var(--danger-line)" },
};

// Плашка арендатора: видна ТОЛЬКО когда на экране данные не своей организации. Это состояние
// опасно именно незаметностью — поддержка вендора, забывшая вернуться к себе, продолжает работать
// в данных клиента, а по экрану это ничем не отличается от обычной работы.
function renderTenant() {
  const pill = $("tenantPill"), txt = $("tenantText");
  if (!pill) return;
  const чужое = ctx.authed && ctx.tenantKnown && ctx.tenant && ctx.tenant !== ctx.tenantOwn;
  pill.hidden = !чужое;
  if (!чужое) return;
  // Было: глаз, слова «данные клиента» и код арендатора — из них непонятно ни что это, ни что
  // делать. Владелец так и сказал (27.10.2026): «так и не понял, что это и почему оно там».
  // Теперь плашка называет состояние и держит выход из него рядом с предупреждением.
  if (txt) txt.innerHTML = `Вы в данных клиента · <b style="font-weight:700">${esc(ctx.tenant)}</b>`
    + `<span id="tenantBack" role="button" tabindex="0" style="margin-left:9px;padding:3px 9px;border-radius:9999px;`
    + `background:var(--warn-ink);color:#2a1a00;font-size:11px;font-weight:700">Вернуться к своим</span>`;
  pill.title = "Вы смотрите установку клиента «" + ctx.tenant + "», а не свою («" + (ctx.tenantOwn || "—")
    + "»). Переход записан в журнал сервера. Нажмите, чтобы вернуться к своим данным.";
  pill.onclick = (e) => {
    // Нажали прямо на «Вернуться к своим» — возвращаем, не открывая подробностей: это самое
    // частое действие в этом состоянии, и оно не должно стоить двух нажатий.
    const быстро = e && e.target && e.target.id === "tenantBack";
    if (быстро) { перейтиКАрендатору(""); return; }
    tenantDetails();
  };
}

// Подробности и переход. Переключатель показываем только поддержке вендора — но отказ всё равно
// придёт с сервера, и показываем мы то, что ПО ЕГО МНЕНИЮ действует, а не то, что попросили.
// Переход между арендаторами. Одна функция на оба места — плашку в шапке и окно подробностей:
// две копии разошлись бы, и в одной из них забыли бы перечитать разделы после перехода.
async function перейтиКАрендатору(куда, ov) {
  try {
    const r = await api("/api/auth/tenant", { method: "POST", body: JSON.stringify({ tenant: куда }) });
    ctx.tenant = r.tenant || ""; ctx.tenantOwn = r.tenant_own || ctx.tenantOwn;
    ctx.tenantKnown = !!r.tenant_known;
    renderTenant();
    if (ov) ov.close(true);
    // Сервер мог переход НЕ пустить. Говорим о том, что действует, а не о том, что просили.
    if (куда && ctx.tenant !== куда) toast("Сервер оставил арендатора «" + (ctx.tenant || "—") + "»: переход не разрешён", "danger");
    else toast(куда ? ("Смотрим данные клиента «" + ctx.tenant + "»") : "Вернулись к своим данным", "ok");
    reloadAll();
  } catch (e) { toast("Переход не удался: " + humanError(e), "danger"); }
}

function tenantDetails() {
  const своё = !ctx.tenant || ctx.tenant === ctx.tenantOwn;
  const rows = [
    ["Арендатор", ctx.tenantKnown ? ctx.tenant : "неизвестно — нет связи с сервером"],
    ["Своя организация", ctx.tenantOwn || "—"],
    ["Установка", linkState.url || "—"],
  ];
  const свитч = ctx.tenantCanSwitch
    ? `<div style="display:flex;flex-direction:column;gap:7px;margin-top:12px;padding-top:11px;border-top:1px solid var(--line)">
         <span class="lbl">посмотреть установку клиента</span>
         <div style="display:flex;gap:8px;flex-wrap:wrap">
           <input id="tnInp" value="${esc(своё ? "" : ctx.tenant)}" placeholder="имя арендатора"
                  style="flex:1;min-width:160px;padding:8px 10px;border-radius:9px;border:1px solid var(--line);background:var(--field);color:var(--ink);font-size:12.5px"/>
           <button class="btn sm" id="tnGo">Смотреть</button>
           ${своё ? "" : `<button class="btn sm" id="tnBack">Вернуться к своим</button>`}
         </div>
         <div class="dcard-note">Переход записывается в журнал сервера как событие управления. Вложения и переписка клиента остаются в своей области — со своими они не смешаются.</div>
       </div>`
    : `<div class="dcard-note" style="margin-top:12px">Сменить арендатора может только поддержка вендора. Ваши агенты и данные — в организации «${esc(ctx.tenantOwn || "—")}».</div>`;
  const body = `<div style="display:grid;grid-template-columns:auto 1fr;gap:6px 14px;font-size:12.5px;line-height:1.55">`
    + rows.map(([k, v]) => `<div style="color:var(--ink-3)">${esc(k)}</div><div style="color:var(--ink-1);word-break:break-word">${esc(String(v))}</div>`).join("")
    + `</div>` + свитч;
  const ov = modal("Чьи данные на экране", body, null, "Закрыть", { kicker: "Арендатор", width: "460px" });
  const перейти = (куда) => перейтиКАрендатору(куда, ov);
  const go = ov.querySelector("#tnGo");
  if (go) go.onclick = () => перейти(String((ov.querySelector("#tnInp") || {}).value || "").trim());
  const back = ov.querySelector("#tnBack");
  if (back) back.onclick = () => перейти("");
}

function renderLink(state) {
  const pill = $("linkPill"), txt = $("linkText"), dot = $("linkDot");
  if (!pill) return;
  linkState = { ...linkState, ...state, at: Date.now() };
  const phase = state.phase || (state.ok ? "ok" : (state.engine === false ? "engine" : "down"));
  linkState.phase = phase;
  const look = LINK_LOOK[phase] || LINK_LOOK.checking;
  pill.style.background = look.bg;
  pill.style.borderColor = look.br;
  if (dot) dot.style.background = look.dot;
  if (txt) { txt.style.color = look.ink; txt.textContent = look.text; }
  const why = String(linkState.error || "").replace(/^AbopError:\s*/, "");
  pill.title = phase === "ok"
    ? "Связь с ABOP есть · " + (linkState.url || "") + " · нажмите для подробностей"
    : (why || "Нажмите, чтобы посмотреть причину");
}

function linkDetails() {
  const when = linkState.at ? new Date(linkState.at).toLocaleTimeString("ru-RU") : "—";
  const phase = linkState.phase;
  const rows = [
    ["Состояние", phase === "ok" ? "связь есть, запуск агентов доступен"
      : phase === "engine" ? "локальный движок приложения не отвечает"
      : phase === "checking" ? "идёт проверка" : "сервер ABOP не отвечает"],
    ["Адрес сервера", linkState.url || "—"],
    // Адрес установки без арендатора не отвечает на вопрос «чьи данные я вижу»: одна установка
    // обслуживает несколько организаций, и фильтруют их сторы, а не адрес.
    ["Арендатор", !ctx.authed ? "вы не вошли"
      : (ctx.tenantKnown ? (ctx.tenant + (ctx.tenant !== ctx.tenantOwn ? " — данные клиента, не ваши" : "")) : "неизвестно — сервер не ответил")],
    ["Последняя проверка", when],
  ];
  if (linkState.error) rows.push(["Ответ сервера", String(linkState.error).slice(0, 400)]);
  const body = `<div style="display:grid;grid-template-columns:auto 1fr;gap:6px 14px;font-size:12.5px;line-height:1.55">`
    + rows.map(([k, v]) => `<div style="color:var(--ink-3)">${esc(k)}</div><div style="color:var(--ink-1);word-break:break-word">${esc(v)}</div>`).join("")
    + `</div>`
    + (phase === "ok" ? "" : `<div style="margin-top:12px;font-size:12px;color:var(--ink-3);line-height:1.55">История чата и настройки доступны без сервера. Запуск агентов и очередь подтверждений вернутся сами, как только связь восстановится.</div>`);
  modal("Связь с ABOP", body, () => { pingLink(true); }, "Проверить сейчас", { kicker: "Состояние" });
}

function markOffline(e) {
  const st = e && typeof e === "object" ? Number(e.status || 0) : 0;
  if (!(st === 0 || st === 502 || st === 503 || st === 504)) return;
  if (linkOk) { linkOk = false; renderLink({ ok: false, engine: st !== 0, error: (e && (e.detail || e.message)) || "" }); }
  recheckLink();
}

// Перепроверка связи не чаще раза в 3 с: индикатор чинится фактом ответа, а не таймером.
let _recheckAt = 0;
function recheckLink() {
  const now = Date.now();
  if (now - _recheckAt < 3000) return;
  _recheckAt = now;
  setTimeout(() => { pingLink().catch(() => {}); }, 150);
}

async function pingLink(manual) {
  if (manual) renderLink({ phase: "checking" });
  let h = null, engine = true;
  try { h = await api("/api/health"); } catch { engine = false; }
  const ok = !!(h && h.ok && h.abop !== false);
  if (ok && !linkOk) { toast("Связь с ABOP восстановлена", "ok"); relinkModules(); }
  if (!ok && manual) toast(engine ? "ABOP всё ещё недоступен" : "Движок приложения не отвечает", "warn");
  linkOk = ok;
  renderLink({ ok, engine, url: (h && h.abop_url) || linkState.url, error: (h && h.abop_error) || "" });
  return ok;
}

async function boot() {
  установитьСпрайт();               // значки доступны всем разделам с первой отрисовки
  const lg = $("apeLogo"); if (lg) lg.innerHTML = apeLogo(32);
  applyRail();
  initTheme();
  const h = await waitEngine();
  const v = $("verChip"); if (v) v.textContent = "v" + ((h && h.version) || "?");
  if (window.ape && window.ape.updater) { window.ape.updater.onStatus(renderUpdate); показатьПроверку(); }
  // Интерфейс мог обновиться с момента запуска приложения: спрашиваем сразу и дальше по часам,
  // а также когда человек возвращается в окно — он мог уйти на час и вернуться.
  проверитьИнтерфейс(false);
  await загрузитьМесто();   // ADR-99: место отдела из JWT — до первой резки рейла
  setInterval(() => проверитьИнтерфейс(false), ИНТЕРФЕЙС_ПРОВЕРКА);
  window.addEventListener("focus", () => проверитьИнтерфейс(false));
  // Состояние модели — тот же принцип: спрашиваем сразу, по минутам и при возврате в окно.
  проверитьМодель();
  setInterval(проверитьМодель, 60000);
  window.addEventListener("focus", проверитьМодель);
  // глобальный хоткей: выделенный текст из Word/Excel/браузера → открыть чат и отправить на анализ
  if (window.ape && window.ape.onAnalyze) window.ape.onAnalyze((text) => loadModule("chat", { analyze: text || "" }));
  await renderAuth();
  try { MODULES = await api("/api/modules"); } catch { MODULES = []; }
  // Профиль читаем ДО первой отрисовки рейла: иначе человек видит полный список разделов, и он
  // схлопывается у него на глазах — хуже, чем если бы профиля не было вовсе.
  try { ПРОФИЛЬ = await api("/api/vertical") || ПРОФИЛЬ; } catch { /* офлайн: оболочка полная */ }
  renderNav(); renderQuick();
  $("panel").innerHTML = "";
  // Первый экран v5: свой отдел — сразу к делу. Загрузка отделов ДО выбора экрана: рейл рисуется
  // полным, человек не видит схлопывающуюся навигацию (тот же принцип, что с профилем вертикали).
  await loadОтделы();
  const старт = (вертикаль() || {})["начальный_экран"] || "";
  const доступен = (id) => railModules().some((m) => m.id === id);
  let открыт = false;
  if (ОТДЕЛЫ.length && доступен("agents")) {
    let цель = отдел_места();
    if (!цель || !ОТДЕЛЫ.some((о) => о.id === цель)) цель = ОТДЕЛЫ[0].id;
    // открытьОтдел, а не голый loadModule: выбор места переживает перезапуск, и фильтры
    // очередей (чат, «Решения») читают ровно то место, чей пульт открыт.
    открытьОтдел(цель);
    открыт = true;
  }
  if (!открыт && MODULES.length && старт && доступен(старт)) loadModule(старт);
  else if (!открыт && MODULES.length) loadModule(MODULES.find((m) => m.id === "chat") ? "chat" : MODULES[0].id);
  else if (!MODULES.length) $("panel").innerHTML = `<div style="padding:24px;display:flex;flex-direction:column;gap:10px"><div style="font-weight:700">Модули не найдены</div><div class="faint" style="font-size:12.5px">Движок запущен, но не отдал список разделов. Перезапустите приложение.</div></div>`;
  // Строка живой работы: видна из любого раздела, опрашивается с растущей паузой. Ставим ПОСЛЕ
  // ветки if/else — первая попытка воткнула вызов между `if` и `else`, и модуль перестал
  // разбираться вовсе. Поймал тест на разбор ES-модуля (`node --check`).
  startЖивое();
  initСейчас();
  initМаршрутЧип();
  initНедавние();
  // «Назад» (back13 мокапа): иконка в шапке + Alt+←.
  const назадКнопка = $("backBtn");
  if (назадКнопка) { назадКнопка.innerHTML = icon("left"); назадКнопка.onclick = () => назадРаздел(); }
  document.addEventListener("keydown", (e) => {
    if (e.ctrlKey && (e.key === "k" || e.key === "K")) { e.preventDefault(); openPalette(); }
    else if (e.altKey && (e.key === "n" || e.key === "N")) { e.preventDefault(); loadModule("chat", { newChat: true }); }
    else if (e.altKey && e.key === "ArrowLeft") { e.preventDefault(); назадРаздел(); }
  });
  const pb = $("cmdBtn"); if (pb) pb.onclick = openPalette;
  const lp = $("linkPill"); if (lp) lp.onclick = () => linkDetails();
  await pingLink();
  if (linkTimer) clearInterval(linkTimer);
  linkTimer = setInterval(() => pingLink(), 20000);   // офлайн виден сам, без действий пользователя
  document.addEventListener("visibilitychange", () => { if (!document.hidden) recheckLink(); });
  // Очередь подтверждений опрашивает ядро, а не панель чата: иначе счётчик замирал, стоило уйти
  // в другой раздел, и человек не видел, что письмо или задача ждут решения.
  const pollHitl = async () => {
    try {
      const q = await api("/api/modules/agents/hitl");
      // Счётчик считает МОЁ место (ADR-99), как и полоса в чате: до 02.12 ядро писало всю
      // очередь отдела-аутсайдера поверх числа чата — в рейле горело «99+», а в «Решениях»
      // очередь была пуста. У чата есть и переключатель «все отделы» — он перезапишет точнее.
      const место = отдел_места();
      const видно = Array.isArray(q) && место && место !== "*"
        ? q.filter((h) => String((h && h.family) || "") === место) : q;
      setHitlCount(Array.isArray(видно) ? видно.length : 0);
    }
    catch { /* офлайн покажет светофор, счётчик оставляем прежним */ }
    // 1.3б (допрос): к счётчику чата — ближайший дедлайн открытой заявки (⏳47м),
    // цвет деградирует (<1 ч — красный). Пусто/недоступно — строки нет.
    try {
      const з = await api("/api/modules/agents/approvals");
      const сроки = ((з || {})["заявки"] || [])
        .map((x) => Date.parse(x.expires_at || "") || 0).filter((x) => x > Date.now());
      if (сроки.length) {
        ближнийСрок = new Date(Math.min(...сроки));
        renderNav();
      } else if (ближнийСрок) { ближнийСрок = ""; renderNav(); }
    } catch { /* ручки нет на старом сайдкаре */ }
  };
  // Находки и поля опрашиваются ядром по той же причине, что подтверждения: счётчик не должен
  // замирать, стоило уйти в другой раздел. Старый сайдкар ручки полей не знает — тогда остаётся
  // число находок, а не ошибка на весь рейл.
  const pollРабота = async () => {
    let находки = работаCount.находки, поля = работаCount.поля;
    try {
      const р = await api("/api/modules/decisions/findings");
      находки = Number((р["сводка"] || {})["найдено"] || (р.findings || []).length || 0);
    } catch { /* нет реестра — счётчик остаётся прежним */ }
    try {
      const р = await api("/api/modules/decisions/fields");
      поля = Number((р["контроль"] || {})["полей"] || 0);
    } catch { /* сайдкар старее конвейера первички */ }
    setРаботаCount(находки, поля);
  };
  pollHitl();
  pollРабота();
  setInterval(pollHitl, 45000);
  setInterval(pollРабота, 60000);
  // Клик по уведомлению обязан приводить ТУДА, о чём известили, иначе человек ищет сам.
  try { window.ape?.os?.onOpen?.((куда) => { if (куда) loadModule(String(куда)); }); } catch (e) { /* не electron */ }
  window.addEventListener("online", () => pingLink());
  window.addEventListener("offline", () => { linkOk = false; renderLink({ ok: false }); });
}

boot();
