const value = x => x == null || x === "" ? "Нет данных" : String(x);
const list = x => Array.isArray(x) ? x : [];
const amount = (x, unit = "₽") => x == null || x === "" ? "Нет данных"
  : typeof x === "number" ? `${x.toLocaleString("ru-RU")} ${unit}` : String(x);

export function evidence09(c) {
  const raw = c.evidence || {};
  const objects = new Map();
  function object(o) {
    const key = String(o.id != null && o.id !== "" ? o.id : o.url || o.title || "");
    if (!key) return "";
    if (!objects.has(key)) objects.set(key, { ...o, id: key });
    return key;
  }
  list(raw.objects).forEach(object);
  const sourceIds = new Set(list(raw.objects).filter(o => o.id != null && o.id !== "").map(o => String(o.id)));
  const defect = d => {
    const rule = d["правило"] || {}, e = d.explain || {};
    const refs = [object({ title: d.doc_line, url: d.doc_url, date: d.doc?.Дата })];
    for (const z of list(d.chain)) refs.push(object({ title: z.doc_line, url: z.url, date: z.doc?.Дата }));
    const facts = Object.entries(rule["факты"] || {}).map(([k, v]) => `${k}: ${typeof v === "object" ? JSON.stringify(v) : v}`);
    return { title: d.check, status: ({ confirmed: "Подтверждён экспертом", rejected: "Отклонён экспертом", unsure: "Нужна дополнительная проверка" })[d.label?.decision] || "Требует проверки",
      cause: rule["причина"] || d.broken_link, facts: [e.where, ...facts].filter(Boolean).join(" · "),
      check: rule["подсказка"] || e.action, conclusion: e.what,
      refs: [...new Set(refs.filter(Boolean))], alternatives: list(e.cause_alternatives) };
  };
  const main = defect(c);
  const explicit = list(raw.defects);
  const defects = explicit.length ? explicit.map(d => ({ ...d, refs: list(d.object_ids) }))
    : [main, ...list(c.co_defects).map(defect)];
  const e = raw.effect || {};
  const returned = e.type === "Возврат";
  const confirmed = e.status === "Подтверждён" && Boolean(e.type && e.basis?.trim?.())
    && (!returned || (Number.isFinite(e.received_amount) && e.received_amount > 0 && sourceIds.has(String(e.object_id ?? ""))));
  const expected = e.status === "Ожидаемый эффект" || (returned && e.status === "Подтверждён" && !confirmed && e.amount != null);
  const effect = confirmed || expected ? {
    ...e, basis: confirmed || e.status !== "Подтверждён" ? e.basis : "Нет подтверждения поступления по выписке.",
    status: confirmed ? "Подтверждён" : "Ожидаемый эффект",
    value: amount(confirmed && returned ? e.received_amount : e.amount, e.unit || "₽"),
  } : { status: "Эффект не установлен" };
  const events = list(raw.timeline);
  const timeline = (events.length ? events.slice() : [...objects.values()]
    .filter(o => o.date && o.title).map(o => ({ date: o.date, event: o.title, object_id: o.id }))).sort((a, b) => {
    const date = x => String(x || "9999").replace(/^(\d\d)\.(\d\d)\.(\d{4})$/, "$3-$2-$1");
    return date(a.date).localeCompare(date(b.date));
  });
  return { c, objects, effect, defects, timeline, chain: list(c.chain), first: raw.first || defects[0]?.check,
    calculation: raw.calculation, scope: raw.scope, missing: list(raw.missing), numbers: list(raw.numbers),
    symptom: c.explain?.what || c.check, deviation: c.amount == null ? "Нет данных" : c.amount_text || amount(c.amount) };
}

export function evidenceSections09(m) {
  const field = (label, text, ref) => ({ label, text: value(text), refs: ref ? [String(ref)] : [] });
  const section = (title, rows, key) => ({ title, rows, key });
  const { c, effect } = m;
  return [
    section("Контекст", [field("Находка", c.id), field("Прогон", c.run_id),
      field("Организация", c["организация"] || c["клиент"]), field("Период", c["период"]),
      ...(m.scope ? [field("Объекты и период", m.scope)] : []), ...(c.group_status ? [field("Статус группы", c.group_status)] : [])]),
    section("Отклонение", [field("Исходный симптом", m.symptom), ...m.numbers.map(n => field(n.label, [n.value, n.source].filter(x => x != null && x !== "").join(" · "))),
      field("Первоначальное отклонение", m.deviation), field("Расчёт", m.calculation)]),
    section("Эффект", [field("Состояние", effect.status), ...(effect.type ? [field("Тип", effect.type), field("Величина", effect.value), field("Основание", effect.basis, effect.object_id)] : [])]),
    section("Что проверить первым", [field("", m.first)]),
    ...(m.missing.length ? [section("Не хватает данных", m.missing.map(x => field("", x)))] : []),
    section("Дефекты и доказательства", m.defects.map(d => ({ title: value(d.title), rows: [
      field("Состояние проверки", d.status), field("Вероятная точка разрыва", d.cause), field("Подтверждающие факты", d.facts),
      field("Вывод", d.conclusion), field("Ручная проверка", d.check),
      ...(d.alternatives?.length ? [field("Другие объяснения", d.alternatives.join(" · "))] : []),
      { ...field("Объекты и источники", d.refs.some(k => m.objects.has(k)) ? "" : "Нет данных"),
        text: d.refs.some(k => m.objects.has(k)) ? "" : "Нет данных", refs: d.refs },
    ] })), "deviations"),
    section("Временная линия", m.timeline.length ? m.timeline.map(t => field(t.date || "Дата неизвестна", t.event, t.object_id)) : [field("", null)]),
    ...(m.chain.length ? [section("Как получено", m.chain.map(z => field(z.label, [z.status, z.doc_line, z.note].filter(Boolean).join(" · "))))] : []),
    section("Объекты 1С и источники", m.objects.size ? [...m.objects.values()].map(o =>
      field("", [o.meta, o.date, o.details].filter(Boolean).join(" · ") || "", o.id)) : [field("", null)], "sources"),
    ...(c.norm?.title ? [section("Нормативное основание", [field(c.norm.title, [c.norm.section, c.norm.url].filter(Boolean).join(" · "))])] : []),
  ];
}

export function evidenceText09(m) {
  const lines = rows => rows.flatMap(r => r.rows ? [r.title, ...lines(r.rows), ""] : [
    (r.label ? r.label + ": " : "") + r.text,
    ...r.refs.map(k => m.objects.get(k)).filter(Boolean).map(o => [o.title, safeSource09(o.url)].filter(Boolean).join(" · ")),
  ]);
  return ["ABOP · Пакет доказательств", value(m.c.check), "", ...evidenceSections09(m).flatMap(s => [s.title, ...lines(s.rows), ""])].join("\n");
}

export function safeSource09(url) {
  try { return ["http:", "https:"].includes(new URL(url).protocol) ? url : ""; } catch { return ""; }
}
