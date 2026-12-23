/* Разбор прочитанных таблиц: лист размещений продавца и «Линкбилдинг». Без сети и экрана. */
"use strict";

// Без этих колонок лист — не размещения; остальные могут отсутствовать.
const REQUIRED = ["Site URL", "Status", "Anchor text"];
const COLUMNS = [...REQUIRED, "Target link", "Article draft link", "Live link", "Link Type"];
const LINKBUILDING = ["URL статьи", "Источник", "Статус", "Анкор1", "Ссылка1", "Анкор2", "Ссылка2", "Итог цена"];
const PRICE = /^(price|copywriting|announcement)\b/i;
// Известные колонки, которые проба не читает: в «незнакомые» не попадают.
const KNOWN = /^(dr|organic ?\/ ?traffic|region( traff)?|post type)$/i;

const clean = (text) => String(text || "").replace(/\s+/g, " ").trim();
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

function headerOf(sheet, names) {
  const columns = {};
  const other = [];
  for (const [letter, cell] of Object.entries(sheet.rows[0]?.cells || {})) {
    const title = clean(cell.text);
    const name = names.find((column) => column.toLowerCase() === title.toLowerCase());
    if (name && !columns[name]) columns[name] = letter;
    else if (title) other.push({ letter, title });
  }
  return { columns, other };
}

const reader = (columns) => (row, name) => row.cells[columns[name]] || { text: "", link: "" };

function placements(sheet) {
  const { columns, other } = headerOf(sheet, COLUMNS);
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

/* { rows, head: { sheet, titles, letters, next } }: titles — заголовки по порядку колонок,
 * letters — где какая колонка, next — первая пустая строка внизу. */
function linkbuilding(sheet) {
  const { columns, other } = headerOf(sheet, LINKBUILDING);
  if (LINKBUILDING.some((name) => !columns[name])) return null;
  const letters = { ...Object.fromEntries(other.map((column) => [column.title, column.letter])), ...columns };
  const titles = [];
  for (const [title, letter] of Object.entries(letters)) titles[indexOf(letter)] = title;
  const cell = reader(letters);
  const text = (row, name) => clean(cell(row, name).text);
  const rows = sheet.rows
    .slice(1)
    .map((row) => ({
      number: row.number,
      site: siteOf(row.cells.A?.text),
      cells: Array.from(titles, (title, index) => cellText(row.cells[letterOf(index)]?.text, title)),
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
  return { rows, head: { sheet: sheet.name, titles: Array.from(titles, (title) => title || ""), letters, next } };
}
