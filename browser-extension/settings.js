/* Настройки: с каким продуктом работаем (выбор вверху панели) и откуда берём данные:
 * «Линкбилдинг» — таблица и лист продукта, таблицы продавцов — списком. Читаются только
 * они; у каждого человека в браузере — свои. */
"use strict";

// project — выбранный продукт; books: продукт → { table, title, sheet, map, template }; vendors: [{ table, title, map }].
// map — колонки, которые указал человек: { "Источник": "Source" }, пусто — такой колонки нет.
let settings = { books: {}, vendors: [] };
// Что знаем об открытой системе: адрес, продукты и выбранный в шапке.
let seo = { url: "", product: "", products: ["Convertio", "Clideo"] };
// Продукт в шапке каждой вкладки системы. Их бывает несколько, и на старой он уже не тот:
// known — откуда и когда (at) узнали нынешний, раньше загруженным страницам не верим.
const shownIn = new Map();
let known = { origin: "", at: 0 };
let settingsOpen = false;
// Таблицы из открытых и закреплённых вкладок: [{ table, title }].
let openTables = [];
// Открыта ли система: "yes", "login" — ждёт входа, "" — нет.
let seoState = "";
// Новая таблица, которую сами не добавили: { title, error } или { title, name, sheet }.
const strange = new Map();
// Последняя скачанная книга: другой лист или колонку берём из неё, не качая заново.
let raw = { table: "", sheets: [] };

const bare = (text) => text.toLowerCase().replace(/[^\p{L}\d]/gu, "");
/* Чей это адрес: «https://clideo.com/video-editor» → «Clideo». Чужой — пусто. */
const productOf = (url) => seo.products.find((name) => bare(name) && bare(siteOf(url)).startsWith(bare(name))) || "";
// Таблица одна и та же, под каким бы аккаунтом Google её ни открыли.
const idOf = (table) => /\/d\/([\w-]+)/.exec(table || "")?.[1] || "";
const entries = () => [...Object.values(settings.books), ...settings.vendors];
const entryOf = (table) => entries().find((entry) => idOf(entry.table) === idOf(table));
const booksAt = (table) => Object.keys(settings.books).filter((name) => settings.books[name].table === table);
const workingProduct = () => settings.project || seo.product || Object.keys(settings.books)[0] || seo.products[0] || "";
const outdated = (tabId) => shownIn.has(tabId) && shownIn.get(tabId) !== seo.product;
const titleAt = (table) => openTables.find((one) => one.table === table)?.title || entryOf(table)?.title || read.get(table)?.title || "Без названия";

/* Адрес таблицы: у указанной в настройках — тот, что там. */
function tableOf(url) {
  const table = exportUrl(url || "");
  return table && (entryOf(table)?.table || table);
}

/* «Линкбилдинг» продукта, если он указан и прочитан. */
function bookFor(name) {
  const entry = settings.books[name];
  const result = entry && read.get(entry.table);
  const found = result?.books?.[name];
  if (!found || found.head.sheet !== entry.sheet) return null;
  return { product: name, table: entry.table, title: result.title, at: result.at, book: found.rows, head: found.head };
}

/* Прочитанное из указанных таблиц: { vendors, books, rows } — rows со всех «Линкбилдингов». */
function collected() {
  const vendors = settings.vendors.map(({ table }) => ({ table, ...read.get(table) })).filter((result) => result.sheets?.length);
  const books = Object.keys(settings.books).map(bookFor).filter(Boolean);
  return { vendors, books, rows: books.flatMap(({ book }) => book) };
}

/* ---------- Что мешает работать ---------- */

const sentence = (text) => text && text[0].toUpperCase() + text.slice(1);
const quoted = (names) => names.map((name) => `«${name}»`).join(", ");

function bookTrouble(name) {
  const { table, sheet, map } = settings.books[name];
  const result = read.get(table);
  if (result?.error) return result.error;
  if (!result?.list?.length || result.books[name]) return "";
  if (!sheet) return "выбери лист";
  const found = result.list.find((one) => one.name === sheet);
  return found ? `не вижу колонки ${quoted(lackingIn(found.titles, LINKBUILDING, map))}` : `листа «${sheet}» больше нет`;
}

function vendorTrouble({ table, map }) {
  const result = read.get(table);
  if (result?.error) return result.error;
  if (!result?.list?.length || result.sheets.length) return "";
  return `не вижу колонки ${quoted(lackingIn(vendorSheet(result.list).titles, REQUIRED, map))}`;
}

/* Лист продавца — тот, где знакомых колонок больше. */
const vendorSheet = (list) => [...list].sort((a, b) => lackingIn(a.titles, REQUIRED).length - lackingIn(b.titles, REQUIRED).length)[0];

function needsNow() {
  const list = [];
  const setUp = (text, label = "Указать") => void list.push({ text, label, act: () => openSettings(true) });
  const name = workingProduct();
  const withVendors = ["invoice", "sheet"].includes(current?.kind);
  if (!entries().length) setUp("Не указаны рабочие таблицы");
  else {
    if (!settings.books[name]) setUp(`Не указан «Линкбилдинг» ${name}`);
    if (withVendors && !settings.vendors.length) setUp("Не указаны таблицы продавцов");
  }
  if (settings.books[name] && bookTrouble(name)) setUp(`«Линкбилдинг» ${name}: ${bookTrouble(name)}`, "Настройки");
  if (withVendors) for (const vendor of settings.vendors) if (vendorTrouble(vendor)) setUp(`${shortName(titleAt(vendor.table))}: ${vendorTrouble(vendor)}`, "Настройки");
  if (outdated(current?.id)) list.push({ text: `В системе уже выбран ${seo.product}, а страница ещё показывает ${shownIn.get(current.id)}`, label: "Обновить", act: () => chrome.tabs.reload(current.id) });
  if (seo.product && seo.product !== name && ["system", "placed", "one", "sheet"].includes(current?.kind)) {
    list.push({ text: `В системе выбран ${seo.product}, а здесь ${name}`, label: `Перейти на ${seo.product}`, act: () => chooseProject(seo.product) });
  }
  if (!seoState) list.push({ text: "SEO-система не открыта", label: seo.url && "Открыть", act: () => chrome.tabs.create({ url: seo.url }) });
  if (seoState === "login") list.push({ text: "Войди в SEO-систему: она ждёт пароль" });
  return list;
}

function drawNeeds() {
  const box = $("needs");
  const list = settingsOpen ? [] : needsNow();
  box.hidden = !list.length;
  box.replaceChildren();
  for (const { text, label, act } of list) {
    const line = add(box, "p", "");
    add(line, "span", text);
    if (!label) continue;
    const button = add(line, "button", label);
    button.type = "button";
    button.onclick = act;
  }
}

/* Выбор вверху панели. Перерисовываем, только если список другой: иначе он закрылся бы. */
let projects = "";
function drawProject() {
  const select = $("project");
  const names = [...new Set([...seo.products, ...Object.keys(settings.books)])];
  if (projects !== names.join("|")) {
    projects = names.join("|");
    select.replaceChildren();
    for (const name of names) add(select, "option", name);
  }
  select.value = workingProduct();
}

async function chooseProject(name) {
  settings.project = name;
  if (current) current.stale = true;
  await saveSettings();
  await refresh();
}

/* ---------- Хранение ---------- */

// Хранилище Chrome отдаёт ключи по алфавиту — сравниваем, приведя к одному порядку.
const stable = (value) => JSON.stringify(value, (key, item) =>
  item && typeof item === "object" && !Array.isArray(item) ? Object.fromEntries(Object.entries(item).sort(([a], [b]) => (a < b ? -1 : 1))) : item);
// Что лежит в хранилище и какие свои записи ещё вернутся событием: их второй раз не берём.
let stored = "";
const ownSaves = new Set();

async function saveSettings() {
  const text = stable(settings);
  if (text === stored) return;
  stored = text;
  ownSaves.add(text);
  await chrome.storage.local.set({ settings });
}

/* Настроили в другом окне — у панели каждого окна всё своё, а настройки общие. */
function takeSettings(value) {
  const text = stable(value);
  if (ownSaves.delete(text) || text === stored) return;
  stored = text;
  settings = value;
  draw();
}

/* Первый запуск с настройками: всё, что панель уже читала, и есть рабочие таблицы. */
async function moveOver(saved) {
  if (entries().length) return;
  const tables = Object.entries(saved).filter(([name]) => name.startsWith("table:")).map(([name, result]) => ({ table: name.slice(6), ...result }));
  for (const { table, title, at, sheets, book, head } of tables) {
    if (entryOf(table)) continue;
    const name = book && head && (productOf(book.flatMap((row) => row.links).find((link) => productOf(link.url))?.url) || seo.products[0]);
    if (name && !settings.books[name]) {
      settings.books[name] = { table, title, sheet: head.sheet, map: {}, template: saved.template || "" };
      const rows = book.map((row) => ({ ...row, product: name }));
      const result = { title, at, sheets: [], list: [], books: { [name]: { rows, head: { ...head, names: head.titles } } } };
      read.set(table, result);
      await chrome.storage.local.set({ [`table:${table}`]: result });
    } else if (sheets?.length) settings.vendors.push({ table, title, map: {} });
  }
  if (entries().length) await saveSettings();
}

/* Выбранный продукт и список — с любой страницы системы: переключатель есть в каждой шапке. */
async function learnSeo(tab) {
  const found = await chrome.scripting.executeScript({
    target: { tabId: tab.id },
    injectImmediately: true,
    func: () => {
      const select = document.querySelector('select[name="working_product"]');
      const nameOf = (option) => option.textContent.trim();
      return select && { loaded: performance.timeOrigin, product: select.selectedOptions[0] ? nameOf(select.selectedOptions[0]) : "", products: [...select.options].map(nameOf) };
    },
  }).then(([{ result }]) => result, () => null);
  if (!found?.product) return;
  const { loaded, product, products } = found;
  const { origin, port, pathname } = new URL(tab.url);
  // Продукт меняют и без перезагрузки: тогда страница старая, а выбор на ней новый.
  const switched = shownIn.has(tab.id) && shownIn.get(tab.id) !== product;
  shownIn.set(tab.id, product);
  const trusted = switched || origin !== known.origin || loaded >= known.at;
  if (trusted) known = { origin, at: switched ? Date.now() : loaded };
  // Адрес с портом — тестовый стенд: рабочий адрес им не затираем.
  await rememberSeo({ products, url: port && seo.url ? seo.url : `${origin}/${pathname.split("/")[1]}/`, ...(trusted && { product }) });
}

/* Система ответила про другой продукт, чем показывает страница: верим системе. */
async function correctSeo(product) {
  known.at = Date.now();
  await rememberSeo({ product });
}

async function rememberSeo(news) {
  const next = { ...seo, ...news };
  if (JSON.stringify(next) === JSON.stringify(seo)) return;
  // В шапке системы выбрали другой продукт — панель идёт следом.
  if (next.product !== seo.product && (seo.product || !settings.project)) {
    settings.project = next.product;
    await saveSettings();
  }
  seo = next;
  if (current) current.stale = true;
  await chrome.storage.local.set({ seo });
}

/* ---------- Чтение ---------- */

/* Книга → то, что храним: строки указанных листов и список листов для настроек. */
function resultOf(table, title, sheets) {
  const books = {};
  for (const name of booksAt(table)) {
    const { sheet, map } = settings.books[name];
    const found = sheets.find((one) => one.name === sheet);
    const parsed = found && linkbuilding(found, map);
    if (parsed) books[name] = { ...parsed, rows: parsed.rows.map((row) => ({ ...row, product: name })) };
  }
  const vendor = settings.vendors.find((entry) => entry.table === table);
  return {
    title, at: Date.now(), books,
    sheets: vendor ? sheets.map((sheet) => placements(sheet, vendor.map)).filter(Boolean) : [],
    list: sheets.filter((sheet) => sheet.rows.length).map(overviewOf),
  };
}

async function keep(table, sheets) {
  const result = resultOf(table, titleAt(table), sheets);
  read.set(table, result);
  await chrome.storage.local.set({ [`table:${table}`]: result });
}

/* Поменяли лист или колонку: та же книга, разобранная заново. */
async function parseAgain(table) {
  await saveSettings();
  if (raw.table !== table) return readTable(table);
  await keep(table, raw.sheets);
  draw();
}

/* Лист продукта: где его ссылки и есть размещённые. Чужой сам не выбираем. */
function bestSheet(list, name) {
  const own = list.filter((sheet) => sheet.fits && sheet.product === name);
  const pool = own.length ? own : list.filter((sheet) => sheet.fits && !sheet.product);
  return (pool.find((sheet) => sheet.done) || pool[0])?.name || "";
}

/* Новая таблица: сама понимаю, «Линкбилдинг» это или продавец. */
async function addTable(table) {
  const title = titleAt(table);
  strange.delete(table);
  reading.add(table);
  draw();
  try {
    const sheets = await download(table);
    raw = { table, sheets };
    const list = sheets.filter((sheet) => sheet.rows.length).map(overviewOf);
    const main = list.find((sheet) => sheet.fits);
    // Сначала — выбранный продукт, если его лист тут есть, потом тот, чья таблица. Занято у
    // обоих — спросим, заменить ли.
    const own = [workingProduct(), main?.product].filter((one) => one && bestSheet(list, one));
    const name = own.find((one) => !settings.books[one]) || own[0];
    if (name && settings.books[name]) strange.set(table, { title, name });
    else if (name) settings.books[name] = { table, title, sheet: bestSheet(list, name), map: {}, template: "" };
    else if (sheets.some((sheet) => placements(sheet))) settings.vendors.push({ table, title, map: {} });
    else strange.set(table, { title });
    if (!strange.has(table)) {
      fresh.add(table);
      await saveSettings();
      await keep(table, sheets);
    }
  } catch (error) {
    strange.set(table, { title, error: error.message });
  }
  reading.delete(table);
  draw();
}

/* «Линкбилдинг» продукта — эта таблица; пусто — убрать. */
async function setBook(name, table) {
  const before = settings.books[name];
  delete settings.books[name];
  if (before) await forget(before.table);
  if (table) settings.books[name] = { table, title: titleAt(table), sheet: "", map: {}, template: "" };
  await saveSettings();
  if (!table) return draw();
  strange.delete(table);
  if (raw.table !== table) await readTable(table);
  const entry = settings.books[name];
  if (raw.table !== table || entry?.table !== table) return draw();
  entry.sheet = bestSheet(raw.sheets.filter((sheet) => sheet.rows.length).map(overviewOf), name);
  await parseAgain(table);
}

async function addVendor(table) {
  settings.vendors.push({ table, title: titleAt(table), map: {} });
  strange.delete(table);
  await parseAgain(table);
}

async function removeVendor(table) {
  settings.vendors = settings.vendors.filter((entry) => entry.table !== table);
  await saveSettings();
  await forget(table);
  draw();
}

/* Таблица больше нигде не указана — прочитанное из неё не храним. */
async function forget(table) {
  if (entryOf(table)) return;
  read.delete(table);
  fresh.delete(table);
  await chrome.storage.local.remove(`table:${table}`);
}

/* ---------- Экран ---------- */

function openSettings(on) {
  settingsOpen = on;
  if (current) current.stale = true;
  refresh();
}

function addSelect(parent, label, options, value, onchange) {
  const select = add(parent, "select", "");
  select.setAttribute("aria-label", label);
  for (const [key, text] of options) add(select, "option", text).value = key;
  select.value = value;
  select.onchange = () => onchange(select.value);
  return select;
}

async function openTable(table) {
  const tab = (await chrome.tabs.query({ url: "https://docs.google.com/spreadsheets/*" })).find((one) => tableOf(one.url) === table);
  if (tab) return switchTo(tab);
  await chrome.tabs.create({ url: table.replace("/export?format=xlsx", "/edit") });
}

function drawSettings(box) {
  const tables = new Map([...entries(), ...openTables].map(({ table }) => [table, shortBook(titleAt(table))]));
  drawBookSettings(box, workingProduct(), tables);
  if (!openTables.length) add(box, "p", "Нужной таблицы нет в списке — открой её в соседней вкладке.", "muted lead");

  add(add(box, "h2", "Таблицы продавцов"), "span", settings.vendors.length ? ` ${settings.vendors.length}` : "");
  if (!settings.vendors.length) add(box, "p", "Ни одной. Без них счёт сверить не с чем.", "muted lead");
  for (const vendor of settings.vendors) drawVendorSettings(box, vendor);

  const others = openTables.filter(({ table }) => !entryOf(table));
  if (others.length) add(box, "h2", "Открыты, но не добавлены");
  for (const other of others) drawOther(box, other);

  add(box, "h2", "SEO-система");
  const state = { yes: "открыта", login: "ждёт вход" }[seoState] || "не открыта";
  addRow(box, seo.product ? `Выбран продукт ${seo.product}` : "Нужна для сверки размещений", state, "Перейти в систему", async () => {
    const tab = await systemTab();
    if (tab) return switchTo(tab);
    if (seo.url) await chrome.tabs.create({ url: seo.url });
  });
  addCopy(box, "Готово", "Плагин читает только эти таблицы и ничего в них не меняет. Настройки — в этом браузере, у коллег свои.", () => openSettings(false));
}

function drawBookSettings(box, name, tables) {
  const entry = settings.books[name];
  const result = entry && read.get(entry.table);
  const part = add(box, "section", "", "source");
  const head = add(part, "div", "", "source-head");
  add(head, "b", `«Линкбилдинг» ${name}`);
  const rows = result?.books?.[name]?.rows;
  add(head, "span", entry && reading.has(entry.table) ? "Читаю…" : rows ? `строк ${rows.length} · ${timeOf(result.at)}` : "", "muted");
  if (entry) addIcon(head, "refresh", "Прочитать таблицу заново", () => readTable(entry.table));
  addSelect(part, "«Линкбилдинг»: таблица", [["", "Не указан"], ...tables], entry?.table || "", (table) => setBook(name, table));
  if (!entry) return;
  const list = result?.list?.length ? [...result.list].sort((a, b) => b.fits - a.fits) : [{ name: entry.sheet }].filter((one) => one.name);
  addSelect(part, "«Линкбилдинг»: лист", [...(entry.sheet ? [] : [["", "Выбери лист"]]), ...list.map((sheet) => [sheet.name, sheet.name])], entry.sheet, (sheet) => {
    Object.assign(entry, { sheet, map: {} });
    parseAgain(entry.table);
  });
  if (bookTrouble(name)) add(part, "p", sentence(bookTrouble(name)), "no");
  const sheet = list.find((one) => one.name === entry.sheet);
  if (sheet?.product && sheet.product !== name) add(part, "p", `На этом листе ссылки ${sheet.product}, а не ${name}`, "ask");
  if (sheet?.titles) drawColumns(part, sheet.titles, LINKBUILDING, VITAL, entry);
}

function drawVendorSettings(box, vendor) {
  const { table } = vendor;
  const result = read.get(table);
  const count = (result?.sheets || []).reduce((sum, sheet) => sum + sheet.rows.length, 0);
  const row = addRow(box, shortName(titleAt(table)), reading.has(table) ? "Читаю…" : count ? `строк ${count}` : "", "Открыть таблицу", () => openTable(table));
  addIcon(row, "refresh", "Прочитать таблицу заново", () => readTable(table));
  addIcon(row, "close", "Убрать из настроек", () => removeVendor(table));
  if (vendorTrouble(vendor)) add(box, "p", sentence(vendorTrouble(vendor)), "why no");
  if (result?.list?.length) drawColumns(add(box, "section", "", "source"), vendorSheet(result.list).titles, REQUIRED, REQUIRED, vendor);
}

/* Колонки, которые сама не узнала: что из заголовков листа ими считать. */
function drawColumns(part, titles, wanted, vital, entry) {
  for (const name of lackingIn(titles, wanted)) {
    const line = add(part, "label", "", "column");
    add(line, "span", name);
    const options = [["?", "Выбери колонку"], ...titles.map((title) => [`=${title}`, title]), ...(vital.includes(name) ? [] : [["=", "Такой нет"]])];
    addSelect(line, `Колонка «${name}»`, options, name in entry.map ? `=${entry.map[name]}` : "?", (value) => {
      if (value === "?") delete entry.map[name];
      else entry.map[name] = value.slice(1);
      parseAgain(entry.table);
    });
  }
}

/* Таблица не из настроек: добавить её или выбрать, что это. */
function drawOther(box, { table, title }) {
  const row = addRow(box, shortName(title), reading.has(table) ? "Читаю…" : "", "Открыть таблицу", () => openTable(table));
  if (!reading.has(table) && !strange.has(table)) addIcon(row, "plus", "Добавить: сама пойму, чья она", () => addTable(table));
  drawStrange(box, table);
}

function drawStrange(box, table) {
  const found = strange.get(table);
  if (!found) return;
  const { error, name } = found;
  const text = error || (name ? `Это «Линкбилдинг» ${name}, но в настройках уже указана «${shortBook(titleAt(settings.books[name]?.table))}»` : "Знакомых колонок не нашла. Выбери, что это за таблица");
  add(box, "p", text, "why ask");
  const line = add(box, "p", "", "choose");
  const say = (label, act) => {
    const button = add(line, "button", label);
    button.type = "button";
    button.onclick = act;
  };
  if (error) return say("Прочитать ещё раз", () => addTable(table));
  if (name) return say("Заменить на эту", () => setBook(name, table));
  // Дальше надо показать колонки — это уже на экране настроек.
  const assign = (act) => () => {
    openSettings(true);
    act();
  };
  say("Таблица продавца", assign(() => addVendor(table)));
  const own = workingProduct();
  if (!settings.books[own]) say(`«Линкбилдинг» ${own}`, assign(() => setBook(own, table)));
}
