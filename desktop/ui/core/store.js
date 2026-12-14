// Локальные сущности человека: избранное прогонов, проекты, ссылки на системы, ящик ЭДО,
// шаблоны задач (мокап v11.3: результат-star, linkProject/handover/saveTpl, links13,
// импорт выгрузки). Хранение — localStorage на ЭТОЙ машине, как в самом мокапе; перенос
// в Postgres — отдельный шаг лестницы персистентности (прецедент: admin/billing раньше
// жили в localStorage). Ключи с префиксом ape_, чтобы не смешивать со старыми темами.
const ч = (к, умолчание) => {
  try { const в = JSON.parse(localStorage.getItem(к)); return в == null ? умолчание : в; }
  catch { return умолчание; }                 // битая запись читается как пустая
};
const п = (к, в) => { try { localStorage.setItem(к, JSON.stringify(в)); } catch { /* приватный режим */ } };

// ── избранное прогонов (мокап: star на карточке результата, таб «Избранное») ──
export const звёзды = {
  все: () => ч("ape_stars", []),
  есть: (id) => ч("ape_stars", []).includes(String(id)),
  переключить: (id) => {
    const с = new Set(ч("ape_stars", []).map(String));
    if (с.has(String(id))) с.delete(String(id)); else с.add(String(id));
    п("ape_stars", [...с]);
    return с.has(String(id));
  },
};

// ── проекты: группы чатов и прогонов (мокап: projectNames + project экран) ──
export const проекты = {
  все: () => ч("ape_projects", []),
  создать: (имя) => {
    const с = { "id": "p" + Date.now().toString(36), "имя": String(имя || "").trim().slice(0, 80), "создан": new Date().toISOString() };
    if (!с["имя"]) return null;
    п("ape_projects", [...ч("ape_projects", []), с]);
    return с;
  },
  переименовать: (id, имя) => п("ape_projects", ч("ape_projects", []).map((x) => (x["id"] === id ? { ...x, "имя": String(имя || "").trim().slice(0, 80) || x["имя"] } : x))),
  удалить: (id) => {
    п("ape_projects", ч("ape_projects", []).filter((x) => x["id"] !== id));
    const м = { ...ч("ape_project_map", {}) };
    for (const к of Object.keys(м)) if (м[к] === id) delete м[к];
    п("ape_project_map", м);
  },
  // «что» — ключ сущности: "run:<id>" или "thread:<id>"
  связь: (что, pid) => {
    const м = { ...ч("ape_project_map", {}) };
    if (pid) м[что] = pid; else delete м[что];
    п("ape_project_map", м);
  },
  кого: (что) => String(ч("ape_project_map", {})[что] || ""),
  имя: (pid) => String(((ч("ape_projects", []).find((x) => x["id"] === pid) || {})["имя"]) || ""),
};

// ── переходы в системы (мокап links13: HTTPS-адреса с {id} подстановкой) ──
export const ссылки = {
  все: () => ч("ape_sys_links", []),          // [{id:"1c"|"edo"|"redmine", имя, url}]
  сохранить: (массив) => п("ape_sys_links", массив.filter((с) => с && с.url)),
  для: (id) => ч("ape_sys_links", []).find((с) => String(с.id || "") === String(id)) || null,
};

// ── ящик ЭДО из выгрузки (мокап case 'edo': JSON-файл со списком документов) ──
export const ящик = {
  все: () => ч("ape_edo_box", []),            // [{title, name?, id?}]
  добавить: (доки) => {
    const чистые = (доки || []).map((д) => ({
      "title": String((д && (д.title || д.name || д.название)) || "").slice(0, 200),
      "id": String((д && (д.id || д.документ || д.номер)) || ""),
    })).filter((д) => д["title"]);
    if (!чистые.length) return 0;
    п("ape_edo_box", [...ч("ape_edo_box", []), ...чистые].slice(0, 200));
    return чистые.length;
  },
  убрать: (i) => п("ape_edo_box", ч("ape_edo_box", []).filter((_, j) => j !== i)),
};

// ── шаблоны задач (мокап saveTpl: «Сохранить шаблон» в действиях результата) ──
export const шаблоны = {
  все: () => ч("ape_task_tpl", []),           // [{имя, агент, задача}]
  сохранить: (ш) => {
    if (!ш || !ш["имя"] || !ш["задача"]) return false;
    п("ape_task_tpl", [...ч("ape_task_tpl", []), ш].slice(0, 50));
    return true;
  },
  убрать: (i) => п("ape_task_tpl", ч("ape_task_tpl", []).filter((_, j) => j !== i)),
};
