/* Разбор прочитанных таблиц: лист размещений продавца и «Линкбилдинг». Без сети и экрана. */
"use strict";

// Без этих колонок лист — не размещения; остальные могут отсутствовать.
const REQUIRED = ["Site URL", "Status", "Anchor text"];
const COLUMNS = [...REQUIRED, "Target link", "Article draft link", "Live link", "Link Type"];
const LINKBUILDING = ["URL статьи", "Источник", "Статус", "Дата размещения", "Месяц", "Анкор1", "Ссылка1", "Анкор2", "Ссылка2", "Итог цена"];
// Без этих сверять нечего. Любой другой может не быть — её просто не сравниваем.
const VITAL = ["URL статьи", "Статус", "Анкор1", "Ссылка1"];
// Те же колонки под другими названиями: слева — как у коллег, справа — как их знает система.
const ALIASES = {
  source: "Источник",
  "комментарий": "Комментарий по размещению",
  traffic: "Organic / Traffic",
  "top geo traf": "Top Geo Traff",
  "us traf": "US Traff",
  "цена размещ": "Цена размещения статья, EUR",
  "цена анонса": "Цена анонса статья, EUR",
  "цена написания": "Цена написания статья, EUR",
  "collaborator url": "URL Коллаборатора",
};
const PRICE = /^(price|copywriting|announcement)\b/i;
// Известные колонки, которые проба не читает: в «незнакомые» не попадают.
const KNOWN = /^(dr|organic ?\/ ?traffic|region( traff)?|post type)$/i;

const clean = (text) => String(text || "").replace(/\s+/g, " ").trim();
const plainText = (text) => clean(text).toLowerCase().normalize("NFC");
const isUrl = (text) => /^https?:\/\/\S+$/.test(text);
const siteOf = (text) => clean(text).toLowerCase().replace(/^https?:\/\//, "").replace(/^www\./, "").split("/")[0];

/* Один вид для одного адреса: без http(s), www, косой черты в конце и меток utm. */
function keyOf(text) {
  try {
    const url = new URL(text);
    const query = /(^|[?&])utm_/.test(url.search) ? "" : url.search;
    return (url.hostname.replace(/^www\./, "") + url.pathname.replace(/\/+$/, "")).toLowerCase() + query;
  } catch {
    return "";
  }
}

/* «1 836,00», «1,836.00», «326,70» → число. Разделитель с тремя цифрами после — тысячи. */
function toNumber(text) {
  const digits = String(text || "").replace(/[^\d.,]/g, "");
  const last = Math.max(digits.lastIndexOf("."), digits.lastIndexOf(","));
  const both = digits.includes(".") && digits.includes(",");
  const tail = digits.length - last - 1;
  if (last < 0 || (tail === 3 && !both)) return Number(digits.replace(/[.,]/g, "")) || 0;
  return Number(`${digits.slice(0, last).replace(/[.,]/g, "")}.${digits.slice(last + 1)}`) || 0;
}

// Число в ячейке XLSX лежит как 401.574 — это не тысячи.
const cellNumber = (text) => (/^\d+(\.\d+)?$/.test(clean(text)) ? Number(clean(text)) : toNumber(text));
const currencyOf = (text) => (/eur|€/i.test(text) ? "EUR" : /usd|\$/i.test(text) ? "USD" : "");

/* Заголовки листа → имена, под которыми эти колонки знаем. map — что указал человек. */
function namesOf(titles, map = {}) {
  const known = titles.map(plainText);
  const chosen = new Map(Object.entries(map).filter(([, title]) => title).map(([name, title]) => [plainText(title), name]));
  return titles.map((title, index) => {
    const alias = ALIASES[known[index]];
    return chosen.get(known[index]) || (alias && !known.includes(plainText(alias)) ? alias : title);
  });
}

/* Каких колонок из wanted на листе нет: ни сами не узнали, ни человек не показал. */
function lackingIn(titles, wanted, map = {}) {
  const names = namesOf(titles, map).map(plainText);
  return wanted.filter((name) => map[name] !== "" && !names.includes(plainText(name)));
}

const titlesOf = (sheet) => Object.values(sheet.rows[0]?.cells || {}).map((cell) => clean(cell.text)).filter(Boolean);

function headerOf(sheet, wanted, map) {
  const cells = Object.entries(sheet.rows[0]?.cells || {}).map(([letter, cell]) => ({ letter, title: clean(cell.text) })).filter((cell) => cell.title);
  const names = namesOf(cells.map((cell) => cell.title), map);
  const columns = {};
  const other = [];
  cells.forEach(({ letter, title }, index) => {
    const name = wanted.find((column) => plainText(column) === plainText(names[index]));
    if (name && !columns[name]) columns[name] = letter;
    else other.push({ letter, title });
  });
  return { cells: cells.map((cell, index) => ({ ...cell, name: names[index] })), columns, other };
}

const reader = (columns) => (row, name) => row.cells[columns[name]] || { text: "", link: "" };

function placements(sheet, map) {
  const { columns, other } = headerOf(sheet, COLUMNS, map);
  if (REQUIRED.some((name) => !columns[name])) return null;
  const cell = reader(columns);
  const url = (text) => (isUrl(text) ? text : "");
  const money = other.filter((column) => PRICE.test(column.title));
  // У каждой колонки своя валюта: «Price EUR» бывает рядом с «Copywriting Price in USD».
  const sums = (row, test) =>
    money
      .filter((column) => test(/^price/i.test(column.title)))
      .map((column) => ({ sum: cellNumber(row.cells[column.letter]?.text), currency: currencyOf(column.title) }))
      .filter((item) => item.sum);
  return {
    name: sheet.name,
    unknown: other.map((column) => column.title).filter((title) => !PRICE.test(title) && !KNOWN.test(title)),
    rows: sheet.rows
      .slice(1)
      .map((row) => ({
        number: row.number,
        site: siteOf(cell(row, "Site URL").text),
        status: clean(cell(row, "Status").text),
        // Обычно адрес — текстом, но бывает название статьи со ссылкой внутри.
        live: url(clean(cell(row, "Live link").text)) || url(cell(row, "Live link").link),
        // В ячейке черновика — название документа, адрес — в её ссылке.
        draft: url(cell(row, "Article draft link").link),
        links: [{ anchor: clean(cell(row, "Anchor text").text), url: clean(cell(row, "Target link").text) }],
        nofollow: /nofollow/i.test(cell(row, "Link Type").text),
        prices: sums(row, (isPrice) => isPrice),
        extras: sums(row, (isPrice) => !isPrice),
      }))
      .filter((row) => row.site),
  };
}

const indexOf = (letters) => [...letters].reduce((sum, letter) => sum * 26 + letter.charCodeAt(0) - 64, 0) - 1;

const letterOf = (index) => (index < 26 ? "" : String.fromCharCode(64 + Math.floor(index / 26))) + String.fromCharCode(65 + (index % 26));
/* Ячейка так, как её вписали бы руками: дата — не числом дней, сумма — без хвоста 401.71999. */
function cellText(text = "", title = "") {
  if (title === "Месяц" && dateOfSerial(text)) return monthInput(dateOfSerial(text));
  return /^\d+\.\d{3,}$/.test(text) ? String(Math.round(Number(text) * 100) / 100) : text;
}

/* { rows, head: { sheet, titles, names, letters, next } }: titles — заголовки по порядку
 * колонок, names — под какими именами их знает система, letters — где какая колонка,
 * next — первая пустая строка внизу. */
function linkbuilding(sheet, map) {
  const { cells, columns } = headerOf(sheet, LINKBUILDING, map);
  if (lackingIn(cells.map((cell) => cell.title), LINKBUILDING, map).length) return null;
  const letters = { ...Object.fromEntries(cells.map((column) => [column.title, column.letter])), ...columns };
  const [titles, names] = [[], []];
  for (const { letter, title, name } of cells) {
    titles[indexOf(letter)] = title;
    names[indexOf(letter)] = name;
  }
  const cell = reader(columns);
  const text = (row, name) => clean(cell(row, name).text);
  const rows = sheet.rows
    .slice(1)
    .map((row) => ({
      number: row.number,
      site: siteOf(row.cells.A?.text),
      cells: Array.from(names, (name, index) => cellText(row.cells[letterOf(index)]?.text, name)),
      live: text(row, "URL статьи"),
      source: text(row, "Источник"),
      status: text(row, "Статус"),
      date: dayOf(text(row, "Дата размещения")),
      month: dateOfSerial(text(row, "Месяц")) || text(row, "Месяц"),
      total: cellNumber(text(row, "Итог цена")),
      links: [1, 2]
        .map((slot) => ({ slot, anchor: text(row, `Анкор${slot}`), url: text(row, `Ссылка${slot}`) }))
        .filter((link) => isUrl(link.url)),
    }))
    .filter((row) => row.site);
  const next = Math.max(1, ...rows.map((row) => row.number)) + 1;
  const filled = (list) => Array.from(list, (text) => text || "");
  return { rows, head: { sheet: sheet.name, titles: filled(titles), names: filled(names), letters, next } };
}

/* Лист для настроек: похож ли на «Линкбилдинг», чьи на нём ссылки и сколько размещено. */
function overviewOf(sheet) {
  const rows = linkbuilding(sheet)?.rows;
  const counts = new Map();
  for (const { links } of rows || []) for (const { url } of links) counts.set(productOf(url), (counts.get(productOf(url)) || 0) + 1);
  counts.delete("");
  return {
    name: sheet.name,
    titles: titlesOf(sheet),
    fits: Boolean(rows),
    product: [...counts].sort((a, b) => b[1] - a[1])[0]?.[0] || "",
    done: (rows || []).filter((row) => row.status === DONE).length,
  };
}
