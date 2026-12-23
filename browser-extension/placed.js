/* «Размещено» из SEO-системы против «Линкбилдинга». Только чтение: ни в системе, ни в таблице
 * ничего не меняется, готовые строки человек вставляет сам.
 *
 * Размещения берём не с экрана, а у «Конструктора выгрузки» системы: он отдаёт все
 * страницы списка сразу и сам раскладывает значения по колонкам таблицы. */
"use strict";

const DONE = "Размещено";
// Больше система за один запрос не отдаёт (MAX_ROWS конструктора) — дальше берём частями.
const PLACED_LIMIT = 10000;
const PLACED_FIELDS = [
  "record_id", "status", "target", "product", "article_url", "published", "seller", "paid", "currency", "paid_eur",
  "links.1.anchor", "links.1.url", "links.2.anchor", "links.2.url",
];

function isPlacements(url) {
  try {
    return /\/placements\/placement\/$/.test(new URL(url).pathname);
  } catch {
    return false;
  }
}

/* Номер размещения, если открыта его страница. */
function placementOf(url) {
  return /\/placements\/placement\/(\d+)\/change\/$/.exec((url || "").split(/[?#]/)[0])?.[1] || "";
}

/* Выполняется на странице системы, снаружи ничего не видит. titles — заголовки таблицы
 * по порядку, names — под какими именами эти колонки знает система, product — чью таблицу
 * принесли: в шапке уже другой — ответ { product, other: true }, id — только это размещение, с любым статусом, choice — номер личного
 * шаблона выгрузки, "none" — без шаблона, пусто — самый похожий,
 * search — размещения этого домена с любым статусом. Ответ: { base, template, blank, sources, total, rows, lines } или { error }. */
async function readPlacedInPage({ titles, names, product }, wanted, limit, saved, id, choice, search) {
  const list = /^.*\/placements\/placement\//.exec(location.pathname);
  const base = list ? location.origin + list[0] : saved;
  const same = (text) => text.replace(/\s+/g, " ").trim().toLowerCase().replace(". eur", ", eur");
  const now = new Date();
  const [START, END] = [2020 * 12, now.getFullYear() * 12 + now.getMonth()];
  const nameOf = (month) => `${Math.floor(month / 12)}-${String((month % 12) + 1).padStart(2, "0")}`;

  /* Конструктор с отбором: все размещённые или опубликованные с месяца по месяц. */
  async function open(first, last) {
    const query = new URLSearchParams(search ? { q: search } : id ? {} : { status__exact: "placed" });
    if (first > START) query.set("period_from", nameOf(first));
    if (last < END) query.set("period_to", nameOf(last));
    const address = `${base}export-designer/?${query}`;
    const page = await fetch(address, { credentials: "same-origin" });
    const doc = new DOMParser().parseFromString(await page.text(), "text/html");
    const data = doc.querySelector("#export-bootstrap");
    if (!page.ok || !data) throw new Error("Система не отдала размещения. Обнови её страницу и проверь, что вход не закончился");
    const chosen = doc.querySelector('select[name="working_product"] option[selected]')?.textContent.trim() || "";
    return { address, product: chosen, ...JSON.parse(data.textContent), token: doc.querySelector("#csrf-form input").value };
  }

  function columnsOf({ fields, profiles, initial }) {
    const known = new Set(fields.map((field) => field.key));
    const headers = new Set(titles.map(same).filter(Boolean));
    const score = ({ config }) => new Set(config.columns.map((column) => same(column.header)).filter((title) => headers.has(title))).size;
    // Шаблон главнее названий полей: в нём колонки настроил человек.
    const best = [...profiles].sort((x, y) => score(y) - score(x))[0];
    const chosen = profiles.find((profile) => String(profile.id) === choice);
    const own = chosen || (choice !== "none" && best && score(best) > headers.size / 2 ? best : null);
    const constants = [];
    const byTitle = new Map();
    for (const field of fields) for (const title of [field.label, field.header]) byTitle.set(same(title), { source: field.key, constant: "" });
    for (const { header, source, constant } of [...initial.columns, ...(own ? own.config.columns : [])]) {
      if (header.trim() && (known.has(source) || source === "constant" || source === "blank")) byTitle.set(same(header), { source, constant });
    }
    const lost = [];
    const columns = titles.map((title, index) => {
      // Первая колонка — домены, заголовка у неё нет.
      if (!title.trim()) return { source: index ? "blank" : "target", constant: "" };
      // Месяц — всегда от самой статьи: постоянное значение в шаблоне остаётся от прошлого месяца.
      // Как в таблице, а нет — как эту колонку зовёт система: «Source» — это «Источник».
      const found = byTitle.get(same(title)) || byTitle.get(same(names[index]));
      if (found?.source === "constant" && found.constant) constants.push([title, found.constant]);
      if (same(names[index]) === "месяц") return { source: "month", constant: "" };
      if (!found) lost.push(title);
      // Суммы в таблице — в евро, а «Итог цена» системы — в валюте размещения.
      return { source: "blank", constant: "", ...found, ...(found?.source === "paid" && { source: "paid_eur" }) };
    });
    return { columns, own, lost, constants, checks: wanted.filter((key) => known.has(key)).map((source) => ({ source, constant: "" })) };
  }

  async function load(designer, { columns, checks, own }) {
    const config = {
      version: 1, mode: "custom", order: "current", delimiter: ";", decimal: ".", currency_from: "", currency_to: "",
      price_source: own?.config.price_source || "deal",
      columns: [...checks, ...columns].map((column, index) => ({ id: `c${index}`, index, header: "", enabled: true, ...column })),
    };
    const ask = async (action, extra) => {
      const form = new FormData();
      form.set("csrfmiddlewaretoken", designer.token);
      form.set("action", action);
      if (id) form.append("ids", id);
      form.set("payload", JSON.stringify({ config, ...extra }));
      const response = await fetch(designer.address, { method: "POST", body: form, credentials: "same-origin" });
      const answer = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(answer.error || `Система ответила ${response.status}`);
      return answer;
    };
    const { digest } = await ask("preview", {});
    return (await ask("copy", { digest, start: 0, stop: config.columns.length })).rows;
  }

  /* Не помещается в один запрос — делим срок пополам, пока части не станут по силам. */
  async function gather(designer, layout, first, last) {
    if (!designer.count) return [];
    if (designer.count <= limit || first === last) return load(designer, layout);
    const middle = Math.floor((first + last) / 2);
    const older = await gather(await open(first, middle), layout, first, middle);
    return older.concat(await gather(await open(middle + 1, last), layout, middle + 1, last));
  }

  try {
    const all = await open(START, END);
    if (product && all.product && all.product !== product) return { product: all.product, other: true };
    const layout = columnsOf(all);
    const rows = id || search ? await load(all, layout) : await gather(all, layout, START, END);
    const checks = layout.checks.length;
    return {
      base,
      product: all.product,
      template: String(layout.own?.id || "none"),
      templates: all.profiles.map((profile) => ({ id: String(profile.id), name: profile.name })),
      constants: layout.constants,
      blank: layout.lost,
      sources: layout.columns.map((column) => column.source),
      total: id ? rows.length : all.count,
      rows: rows.map((row) => Object.fromEntries(layout.checks.map((column, index) => [column.source, row[index]]))),
      lines: rows.map((row) => row.slice(checks)),
    };
  } catch (error) {
    return { error: error.message };
  }
}

/* ---------- Даты ---------- */

const MONTH_NAMES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
// Дата в XLSX — число дней с 30.12.1899.
const dateOfSerial = (text) => (/^\d{5}(\.\d+)?$/.test(text) ? new Date(Date.UTC(1899, 11, 30 + Math.floor(Number(text)))).toISOString().slice(0, 10) : "");
const dayOf = (text) => dateOfSerial(text).split("-").reverse().join(".") || text;

/* «Месяц» таблицы — дата, где день равен году: «Dec-26» — это 26.12.2026. По ней считает
 * лист Dynamics, поэтому другой день или год для него — другой месяц. */
function monthCell(published) {
  const [, month, century, year] = /^\d\d\.(\d\d)\.(\d\d)(\d\d)$/.exec(published) || [];
  return month ? `${century}${year}-${month}-${year}` : "";
}
const monthName = (iso) => {
  const [, year, month, day] = /^\d\d(\d\d)-(\d\d)-(\d\d)$/.exec(iso) || [];
  return !month ? iso : year === day ? `${MONTH_NAMES[month - 1]}-${year}` : iso.split("-").reverse().join(".");
};
// «Dec-26» Google понимает как день текущего года; для прошлых лет даём дату целиком.
const monthInput = (iso) => (iso.slice(0, 4) === String(new Date().getFullYear()) ? monthName(iso) : iso);

/* ---------- Сверка ---------- */

/* Ответ системы → то, что храним. */
function placedOf(answer) {
  const { base, product, template, templates, constants, blank, total } = answer;
  const rows = answer.rows.map((row, index) => ({
    id: row.record_id,
    status: row.status,
    site: siteOf(row.target),
    live: row.article_url,
    published: row.published,
    seller: clean(row.seller),
    paid: cellNumber(row.paid),
    currency: clean(row.currency) || "EUR",
    eur: cellNumber(row.paid_eur),
    links: [1, 2]
      .map((n) => ({ anchor: clean(row[`links.${n}.anchor`]), url: clean(row[`links.${n}.url`]) }))
      .filter((link) => link.url),
    line: answer.lines[index].map((value, column) =>
      answer.sources[column] === "month" && row.published ? monthInput(monthCell(row.published)) : value),
  }));
  return { base, template, templates, constants, blank, total, product: product || answer.rows[0]?.product || "", rows };
}

/* Что не так в найденной строке таблицы: [{ field, column, text, was, now, paste }].
 * column — колонка таблицы, где править; пусто — править в системе. Колонки, которой в
 * таблице нет (letters — где какая), не сравниваем. */
function differences(item, row, letters) {
  const list = [];
  const say = (field, column, was, now, more) => {
    if (!column || letters[column]) list.push({ field, column, was: was || "", now: now || "", ...more });
  };
  if (row.status !== DONE) say("Статус", "Статус", row.status, DONE);
  if (item.live && keyOf(row.live) !== keyOf(item.live)) say("Адрес статьи", "URL статьи", row.live, item.live);
  if (item.published && row.date !== item.published) say("Дата размещения", "Дата размещения", row.date, item.published);
  const month = monthCell(item.published);
  if (month && row.month !== month) say("Месяц", "Месяц", monthName(row.month), monthName(month), { paste: monthInput(month) });
  // Свои евро сходятся до цента, пересчитанные — по курсу другого дня, поэтому с запасом.
  const slack = item.currency === "EUR" ? 1 : item.eur * 0.1;
  // Доллары, вписанные как евро: разница с курсом мала, ловим по самому числу.
  const raw = item.currency !== "EUR" && row.total && Math.abs(row.total - item.paid) < 1;
  if (!item.paid && row.total) say("Цены нет в системе", "", row.total.toFixed(2), "");
  else if (item.eur && (raw || Math.abs(row.total - item.eur) > slack)) say("Итог цена", "Итог цена", row.total ? row.total.toFixed(2) : "", item.eur.toFixed(2));
  item.links.forEach((link, index) => {
    const found = row.links.filter((other) => keyOf(other.url) === keyOf(link.url));
    if (!found.length) say("Ссылка", `Ссылка${index + 1}`, row.links[index]?.url, link.url);
    else if (!found.some((other) => plainText(other.anchor) === plainText(link.anchor))) say("Анкор", `Анкор${found[0].slot}`, found[0].anchor, link.anchor);
  });
  if (row.links.length > item.links.length) say("Ссылок в системе меньше", "", String(row.links.length), String(item.links.length));
  return list;
}

const groupBy = (list, keyFor) => {
  const map = new Map();
  for (const one of list) {
    const key = keyFor(one);
    if (key) map.set(key, [...(map.get(key) || []), one]);
  }
  return map;
};

// Лист Dynamics считает строку с месяцем и адресом статьи, какой бы ни был статус.
const countedByDynamics = (row) => Boolean(row.live) && /^\d{4}-/.test(row.month);

/* Каждому размещению — своя строка таблицы: { missing, differ, good, twice, extra }. */
function comparePlaced(items, book, letters) {
  const byKey = groupBy(book, (row) => keyOf(row.live));
  const bySite = groupBy(book, (row) => row.site);
  const taken = new Set();
  const pairs = new Map();
  const take = (item, row) => {
    if (!row) return;
    pairs.set(item, row);
    taken.add(row);
  };
  const free = (row) => !taken.has(row);
  const done = (row) => row.status === DONE;
  // Сначала — по адресу статьи, он точный. Остальные — по домену и продавцу.
  for (const item of items) {
    const same = (byKey.get(keyOf(item.live)) || []).filter(free);
    take(item, same.find(done) || same[0]);
  }
  for (const item of items.filter((one) => !pairs.has(one))) {
    const near = (bySite.get(item.site) || []).filter((row) => free(row) && !/отказ/i.test(row.status));
    const mine = near.filter((row) => plainText(row.source) === plainText(item.seller));
    take(item, mine.find(done) || mine[0] || near.find(done));
  }
  const rest = book.filter(free);
  const twin = (row) => (byKey.get(keyOf(row.live)) || []).some((other) => taken.has(other));
  const matched = [...pairs].map(([item, row]) => ({ item, row, problems: differences(item, row, letters) }));
  return {
    missing: items.filter((item) => !pairs.has(item)).map((item) => ({ item })),
    differ: matched.filter((pair) => pair.problems.length),
    twice: rest.filter(twin).map((row) => ({ row })),
    extra: rest.filter((row) => (done(row) || countedByDynamics(row)) && !twin(row)).map((row) => ({ row })),
    good: matched.filter((pair) => !pair.problems.length),
  };
}

/* Исправления одной строкой: от первой неверной колонки до последней. Верные ячейки между
 * ними — те же, что уже стоят в таблице. Ответ: { names, letter, values } или null. */
function fixesOf({ row, problems }, head) {
  const fixes = new Map(problems.filter((one) => one.column).map((one) => [head.names.indexOf(one.column), one]));
  fixes.delete(-1);
  if (!fixes.size) return null;
  const [first, last] = [Math.min(...fixes.keys()), Math.max(...fixes.keys())];
  const values = [];
  for (let index = first; index <= last; index += 1) {
    const fix = fixes.get(index);
    values.push(fix ? fix.paste || fix.now : row.cells[index]);
  }
  return { names: [...fixes.values()].map((one) => one.field), letter: letterOf(first), values };
}

/* Месяцы записи, «2026-12»: по системе и по таблице — они бывают разными. */
function monthsOf({ item, row }) {
  const own = /^\d\d\.(\d\d)\.(\d{4})$/.exec(item?.published || "");
  return [own ? `${own[2]}-${own[1]}` : "", (row?.month || "").slice(0, 7)].filter(Boolean);
}

/* Отметка «проверено» держится, пока запись та же: изменилось значение — снова вопрос. */
function markOf(kind, { item, row, problems }) {
  const id = item ? item.id : `${keyOf(row.live) || row.site}`;
  return { id: `${kind === "missing" || kind === "differ" ? "p" : kind}:${id}`, sign: JSON.stringify([kind, (problems || []).map((one) => [one.field, one.was, one.now])]) };
}

/* Для буфера: Google берёт HTML, текст с табуляцией — запасной вариант. */
function clipboardOf(lines) {
  const quoted = (value) => (/[\t\n"]/.test(value) ? `"${value.replaceAll('"', '""')}"` : value);
  const table = document.createElement("table");
  for (const line of lines) {
    const row = table.insertRow();
    for (const value of line) row.insertCell().innerText = value;
  }
  return { text: lines.map((line) => line.map((value) => quoted(String(value))).join("\t")).join("\n"), html: table.outerHTML };
}
