/* Боковая панель (E11-05): узнаёт открытую страницу и показывает то, что к ней относится.
 * Собранное — таблицы из настроек (settings.js), проверенные статьи — копится в браузере,
 * и на странице счёта PayPal строки счёта сверяются с ним.
 *
 * Сетку Google рисует картинкой, из страницы её не прочитать. Поэтому таблица
 * скачивается как XLSX — тем же адресом, что «Файл → Скачать», — и разбирается
 * здесь же. Собранное никуда не отправляется.
 */
"use strict";

// Адрес системы — тот, что дописан в manifest при скачивании (ADR-084).
const SITES = [
  ["sheet", ["https://docs.google.com/spreadsheets/*"]],
  ["collaborator", ["https://collaborator.pro/*"]],
  ["system", chrome.runtime.getManifest().content_scripts.find(({ js }) => js.includes("relay.js")).matches],
  ["invoice", ["https://www.paypal.com/*"]],
];
const NAMES = { sheet: "Google-таблица", collaborator: "Collaborator", system: "SEO-система", invoice: "PayPal" };
// Статьи лежат на любых сайтах: доступ к ним Chrome спрашивает один раз, по кнопке.
const ANY_SITE = { origins: ["https://*/*", "http://*/*"] };
const HOUR = 60 * 60 * 1000;
// Порядок списков: сверху то, что пора проверять, ниже — ждём, отклонено, закрыто.
// Approved — размещение внесено, ждёт оплаты; Paid — оплачено.
// Незнакомые статусы встают на место null. Сам открывается первый непустой из CHECK.
const CHECK = ["indexing done", "awaiting indexation", "published", "pending"];
const ORDER = [...CHECK, "in progress", "to do", null, "declined", "posting off", "approved", "paid"];
const ICONS = {
  article: "M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5",
  draft: "M14 3H6a1 1 0 0 0-1 1v16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V8zM14 3v5h5M9 13h6M9 17h4",
  pin: "M12 17v5M9 10.8a2 2 0 0 1-1.1 1.8l-1.8.9A2 2 0 0 0 5 15.2V16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-.8a2 2 0 0 0-1.1-1.7l-1.8-.9A2 2 0 0 1 15 10.8V7a1 1 0 0 1 1-1 2 2 0 0 0 0-4H8a2 2 0 0 0 0 4 1 1 0 0 1 1 1z",
  check: "M20 6 9 17l-5-5",
  undo: "M9 14 4 9l5-5M4 9h10a6 6 0 0 1 0 12h-3",
  copy: "M9 9h11v11H9zM5 15H4V4h11v1",
  system: "M4 5h16v14H4zM4 10h16M10 10v9",
  refresh: "M20 11a8 8 0 1 0-2.3 6.3M20 5v6h-6",
  plus: "M12 5v14M5 12h14",
  close: "M6 6l12 12M18 6 6 18",
  settings: "M12.2 2h-.4a2 2 0 0 0-2 2v.2a2 2 0 0 1-1 1.7l-.4.3a2 2 0 0 1-2 0l-.2-.1a2 2 0 0 0-2.7.7l-.2.4a2 2 0 0 0 .7 2.7l.2.1a2 2 0 0 1 1 1.7v.5a2 2 0 0 1-1 1.8l-.2.1a2 2 0 0 0-.7 2.7l.2.4a2 2 0 0 0 2.7.7l.2-.1a2 2 0 0 1 2 0l.4.3a2 2 0 0 1 1 1.7v.2a2 2 0 0 0 2 2h.4a2 2 0 0 0 2-2v-.2a2 2 0 0 1 1-1.7l.4-.3a2 2 0 0 1 2 0l.2.1a2 2 0 0 0 2.7-.7l.2-.4a2 2 0 0 0-.7-2.7l-.2-.1a2 2 0 0 1-1-1.8v-.5a2 2 0 0 1 1-1.7l.2-.1a2 2 0 0 0 .7-2.7l-.2-.4a2 2 0 0 0-2.7-.7l-.2.1a2 2 0 0 1-2 0l-.4-.3a2 2 0 0 1-1-1.7V4a2 2 0 0 0-2-2zM15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0z",
};

const $ = (id) => document.getElementById(id);
// Название без хвоста, который Google дописывает к каждой таблице.
const titleOf = (tab) => (tab.title || "Без названия").replace(/ [-–] Google (Sheets|Таблицы)$/, "");

let current = null;
// Накопитель, переживает закрытие панели. Таблицы: адрес → { title, at, sheets, books, list }
// или { error }; статьи: ключ адреса → итог проверки.
const read = new Map();
const articles = new Map();
const reading = new Set();
const checking = new Set();
// Что прочитано с открытия панели: старое из накопителя перечитываем сами.
const fresh = new Set();
// По вкладке: разобранный счёт { items, fee, total, currency, off, open }.
const invoices = new Map();
const opening = new Set();
// Вкладки, открытые из панели: по номеру вкладки — адрес статьи. Сайт мог увести на
// другой адрес, а без доступа к сайтам адрес вкладки не виден вовсе.
const visits = new Map();
// Страницы, которые человек велел проверить как статью.
const asPages = new Set();
// Автосбор. Выключен — панель ничего не читает и не открывает, пока не нажмут кнопку.
let auto = false;
// Рабочая зона: закреплённые страницы [{ key, url, title, tabId }] по порядку.
let pins = [];
// Какой список открыт у таблицы: «лист|статус», пусто — все закрыты.
const opened = new Map();

/* ---------- Мелочи разметки ---------- */

function add(parent, tag, text, className) {
  const node = document.createElement(tag);
  node.textContent = text;
  if (className) node.className = className;
  parent.append(node);
  return node;
}

function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
  for (const [key, value] of Object.entries({
    viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", "stroke-width": "2",
    "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true",
  })) svg.setAttribute(key, value);
  path.setAttribute("d", ICONS[name]);
  svg.append(path);
  return svg;
}

/* Строка списка: название слева, пометка справа. Подсказка — если задержать курсор. */
function addRow(parent, title, note, hint, onclick) {
  const row = add(parent, "div", "", "row");
  const go = add(row, "button", "", "go");
  go.type = "button";
  go.title = hint;
  add(go, "b", title);
  if (note) add(go, "span", note);
  go.onclick = onclick;
  return row;
}

function addIcon(row, name, hint, onclick) {
  const button = add(row, "button", "", "icon");
  button.type = "button";
  button.title = hint;
  button.setAttribute("aria-label", hint);
  button.append(icon(name));
  button.onclick = onclick;
  return button;
}

async function visit(url) {
  const tab = await chrome.tabs.create({ url, openerTabId: current.id });
  visits.set(tab.id, url);
  refresh();
}

const timeOf = (at) => {
  const today = new Date(at).toDateString() === new Date().toDateString();
  return new Date(at).toLocaleString("ru-RU", { ...(today ? {} : { day: "numeric", month: "short" }), hour: "2-digit", minute: "2-digit" });
};

/* ---------- Вкладки ---------- */

function kindOf(url) {
  // Адрес виден только у вкладок сайтов из host_permissions.
  if (!url) return null;
  const { protocol, hostname, pathname } = new URL(url);
  // Шаблон без порта подходит любому порту — так же считает и Chrome.
  const place = `${protocol}//${hostname}${pathname}`;
  const found = SITES.find(([, patterns]) => patterns.some((pattern) => place.startsWith(pattern.slice(0, -1))));
  return found ? found[0] : null;
}

// Номер последнего взгляда: пока спрашиваем систему, человек мог уйти на другую вкладку.
let looks = 0;
// Пока сохранённое не поднято, рисовать нечего: настройки показались бы пустыми.
let ready = false;
async function refresh() {
  if (!ready) return;
  const look = (looks += 1);
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  // У вкладки, которая только открывается, адреса ещё нет — появится со следующим событием.
  // «/api/» — скачанные файлы Collaborator, а не страницы.
  const tabs = (await chrome.tabs.query({ url: SITES.flatMap(([, patterns]) => patterns) })).filter(
    (item) => kindOf(item.url) && !item.url.includes("/api/")
  );
  if (!tab) return;
  if (kindOf(tab.url) === "system") {
    await learnSeo(tab);
    if (look !== looks) return;
  }
  noticeTables(tabs);
  show(tab);
  drawProject();
  drawNeeds();
  drawPins(tab, await chrome.tabs.query({}));
  const [summary, box] = $("tabs").children;
  summary.textContent = "Рабочие вкладки";
  add(summary, "span", String(tabs.length), "count");
  box.replaceChildren();
  const group = (title, list) => {
    if (!list.length) return;
    add(box, "h2", title);
    for (const item of list) {
      const row = addRow(box, titleOf(item), "", `${NAMES[kindOf(item.url)]}: перейти на вкладку`, () => switchTo(item));
      row.setAttribute("aria-current", String(item.id === tab.id));
      addIcon(row, "pin", "В рабочую зону", () => togglePin(item));
    }
  };
  if (pins.length) add(box, "h2", "Рабочая зона");
  for (const pin of pins) {
    const row = addRow(box, pin.title, "", "Перейти на вкладку", () => openPin(pin));
    addIcon(row, "pin", "Убрать из рабочей зоны", () => togglePin(pin)).classList.add("on");
  }
  // Закреплённые уже стоят выше — второй раз не показываем.
  const rest = tabs.filter((item) => !pins.some((pin) => pin.key === pinKey(item.url)));
  group("В этом окне", rest.filter((item) => item.windowId === tab.windowId));
  group("В других окнах", rest.filter((item) => item.windowId !== tab.windowId));
}

/* Какие таблицы открыты и открыта ли система: для настроек и строки «чего не хватает». */
function noticeTables(tabs) {
  const system = tabs.filter((tab) => kindOf(tab.url) === "system");
  seoState = !system.length ? "" : system.every((tab) => /\/(login|otp)\//.test(tab.url)) ? "login" : "yes";
  const found = new Map();
  for (const page of [...tabs, ...pins]) {
    const table = tableOf(page.url);
    if (!table || [...found.keys()].some((known) => idOf(known) === idOf(table))) continue;
    const title = titleOf(page);
    found.set(table, title);
    // Таблицу могли прочитать раньше, чем у вкладки появилось название.
    if (!page.title || page.title.startsWith("docs.google.com")) continue;
    if (read.has(table)) read.get(table).title = title;
    for (const entry of entries()) if (entry.table === table) entry.title = title;
  }
  const before = JSON.stringify(openTables);
  openTables = [...found].map(([table, title]) => ({ table, title }));
  // Список в настройках меняем, только если он правда другой: иначе закрылся бы выбор.
  if (settingsOpen && current && before !== JSON.stringify(openTables)) draw();
}

/* ---------- Рабочая зона ---------- */

// Таблица одна и та же, на какой бы лист и ячейку ни указывал адрес.
const pinKey = (url) => exportUrl(url) || url;
const shortName = (title) => title.replace(/\.xlsx$/i, "").replace(/ [-–] (Convertio|Clideo)(\.com?)?$/i, "");

/* Вкладка закреплённой страницы: та же страница, а если на ней ушли дальше — та же вкладка. */
function tabOf(pin, tabs) {
  return tabs.find((tab) => tab.url && pinKey(tab.url) === pin.key)
    || tabs.find((tab) => tab.id === pin.tabId && tab.url && siteOf(tab.url) === siteOf(pin.url));
}

function drawPins(active, tabs) {
  const box = $("pins");
  box.replaceChildren();
  box.hidden = !pins.length;
  for (const pin of pins) {
    const tab = tabOf(pin, tabs);
    const button = add(box, "button", shortName(pin.title), tab ? "" : "closed");
    button.type = "button";
    button.title = `${pin.title}${tab ? "" : ". Вкладка закрыта — открою заново"}`;
    button.setAttribute("aria-current", String(Boolean(tab) && tab.id === active.id));
    button.onclick = () => openPin(pin);
  }
  const pinned = Boolean(active.url) && pins.some((pin) => pin.key === pinKey(active.url));
  $("pin").hidden = settingsOpen || !/^https?:/.test(active.url || "");
  $("pin").title = pinned ? "Убрать страницу из рабочей зоны" : "Закрепить страницу в рабочей зоне";
  $("pin").setAttribute("aria-label", $("pin").title);
  $("pin").classList.toggle("on", pinned);
  $("pin").onclick = () => togglePin(active);
}

async function openPin(pin) {
  const tab = tabOf(pin, await chrome.tabs.query({}));
  if (tab) return switchTo(tab);
  const created = await chrome.tabs.create({ url: pin.url });
  await savePins(pins.map((item) => (item.key === pin.key ? { ...item, tabId: created.id } : item)));
}

/* Принимает и вкладку, и уже закреплённую страницу. */
function togglePin(item) {
  const key = item.key || pinKey(item.url);
  const rest = pins.filter((pin) => pin.key !== key);
  const title = kindOf(item.url) === "invoice" ? "Счёт PayPal" : titleOf(item);
  return savePins(rest.length < pins.length ? rest : [...pins, { key, url: item.url, title, tabId: item.id }]);
}

async function savePins(list) {
  pins = list;
  await chrome.storage.local.set({ pins });
  await refresh();
}

async function switchTo(tab) {
  await chrome.tabs.update(tab.id, { active: true });
  await chrome.windows.update(tab.windowId, { focused: true });
}

/* Встать на строку листа. Лист из адреса Google на открытой странице не слушает —
 * меняет только ячейку, — поэтому сначала нажимаем ярлычок листа внизу. */
async function goToRow(number, sheet, tabId = current.id, letter = "A") {
  const [{ result }] = await chrome.scripting.executeScript({
    target: { tabId },
    func: jumpInPage,
    args: [`${letter}${number}`, sheet],
  });
  $("note").hidden = result;
  $("note").textContent = result ? "" : `Лист «${sheet}» не открылся. Открой его внизу таблицы и щёлкни строку ещё раз`;
}

/* Со страницы счёта — к строке в таблице: на её вкладку, а если закрыта — открыть. */
async function openRow(row) {
  const tabs = await chrome.tabs.query({ url: "https://docs.google.com/spreadsheets/*" });
  const tab = tabs.find((item) => tableOf(item.url) === row.table);
  if (!tab) return void chrome.tabs.create({ url: row.table.replace("/export?format=xlsx", "/edit") });
  await switchTo(tab);
  await goToRow(row.number, row.sheet, tab.id, row.letter);
}

/* Выполняется на странице таблицы, снаружи ничего не видит. */
async function jumpInPage(place, sheet) {
  const nameOf = (tab) => tab?.querySelector(".docs-sheet-tab-name")?.textContent.trim();
  const active = () => nameOf(document.querySelector(".docs-sheet-active-tab"));
  const gid = () => /[#&]gid=(\d+)/.exec(location.hash)?.[1];
  if (active() !== sheet) {
    const tab = [...document.querySelectorAll(".docs-sheet-tab")].find((item) => nameOf(item) === sheet);
    if (!tab) return false;
    const before = gid();
    for (const type of ["mouseover", "mousedown", "mouseup", "click"]) {
      tab.dispatchEvent(new MouseEvent(type, { bubbles: true, cancelable: true, view: window, button: 0 }));
    }
    // Google сам ставит номер нового листа в адрес.
    for (let i = 0; i < 40 && (active() !== sheet || gid() === before); i += 1) {
      await new Promise((done) => setTimeout(done, 50));
    }
    if (active() !== sheet || gid() === before) return false;
  }
  const list = `#gid=${gid() || 0}`;
  // Второй щелчок по той же строке: адрес должен измениться, иначе Google его не заметит.
  if (location.hash === `${list}&range=${place}`) {
    location.replace(list);
    await new Promise((done) => setTimeout(done, 100));
  }
  location.replace(`${list}&range=${place}`);
  return true;
}

/* ---------- Открытая страница ---------- */

function exportUrl(url) {
  // «/u/1/» в адресе — второй аккаунт Google в этом же браузере, его сохраняем.
  const match = /^https:\/\/docs\.google\.com\/spreadsheets\/(u\/\d+\/)?d\/([\w-]+)/.exec(url);
  return match && `https://docs.google.com/spreadsheets/${match[1] || ""}d/${match[2]}/export?format=xlsx`;
}

function show(tab) {
  const known = kindOf(tab.url);
  const own = known ? "" : keyOf(tab.url || "");
  const asked = visits.get(tab.id) || "";
  const here = asked && (!tab.url || siteOf(tab.url) === siteOf(asked));
  const one = known === "system" ? placementOf(tab.url) : "";
  const key = one || (articleKeys().has(own) ? own : here ? keyOf(asked) : own);
  const kind = (one ? "one" : known === "system" && isPlacements(tab.url) ? "placed" : known) || (key && (here || articleKeys().has(key)) ? "article" : null);
  const table = kind === "sheet" ? tableOf(tab.url) : null;
  const changed = !current || current.stale || current.id !== tab.id || current.table !== table || current.kind !== kind || current.key !== key;
  current = { id: tab.id, url: tab.url, kind, table, key };
  $("title").textContent = settingsOpen ? "Настройки" : kind === "one" ? forms.get(one)?.site || "Размещение" : kind === "placed" ? "Размещения" : kind === "invoice" ? "Счёт PayPal" : kind === "article" ? siteOf(`https://${key}`) : kind ? titleOf(tab) : "Другая страница";
  $("title").title = $("title").textContent;
  if (changed) draw();
  if (!auto) return;
  // Сами читаем только то, что указано в настройках.
  if (table && entryOf(table) && !fresh.has(table) && !reading.has(table)) readTable(table);
  if (changed && kind === "invoice") checkInvoice(tab.id, false);
  // Систему сами спрашиваем не чаще раза в час: каждый раз она собирает весь список.
  if (changed && kind === "one") readPlaced(tab.id, false, key);
  if (changed && kind === "placed" && !(placed?.product === workingProduct() && Date.now() - placed.at < HOUR)) readPlaced(tab.id);
  if (kind === "article" && tab.status === "complete") readOpenArticle(tab);
}

async function download(table) {
  const response = await fetch(table, { credentials: "include" });
  const type = response.headers.get("content-type") || "";
  if (!response.ok || type.includes("text/html")) {
    throw new Error(`Google не отдал таблицу (ответ ${response.status}). Проверь, под тем ли аккаунтом она открыта`);
  }
  return readXlsx(await response.arrayBuffer());
}

async function readTable(table) {
  reading.add(table);
  fresh.add(table);
  draw();
  try {
    const sheets = await download(table);
    raw = { table, sheets };
    await keep(table, sheets);
  } catch (error) {
    read.set(table, { title: titleAt(table), error: error.message });
  }
  reading.delete(table);
  // Пока читали, человек мог уйти на другую страницу: рисуем то, что открыто сейчас.
  draw();
}

/* Не больше `limit` дел сразу: сайты и Google не заваливаем. */
async function inTurn(list, limit, job) {
  const queue = [...list];
  await Promise.all(Array.from({ length: limit }, async () => {
    while (queue.length) await job(queue.shift());
  }));
}

/* ---------- Статьи ---------- */

/* Чужие страницы панель сама не читает — только статьи из таблиц, счёта и системы. */
function articleKeys() {
  const keys = new Set();
  const { vendors, rows } = collected();
  for (const row of [...vendors.flatMap(({ sheets }) => sheets.flatMap((sheet) => sheet.rows)), ...rows]) if (row.live) keys.add(keyOf(row.live));
  for (const { items } of invoices.values()) for (const item of items) keys.add(item.key);
  for (const list of [asPages, orders.keys(), placedKeys().keys()]) for (const key of list) keys.add(key);
  keys.delete("");
  return keys;
}

async function saveArticle(key, result) {
  articles.set(key, result);
  await chrome.storage.local.set({ [`article:${key}`]: result });
}

async function readOpenArticle(tab, again) {
  const { key } = current;
  try {
    const [{ result }] = await chrome.scripting.executeScript({ target: { tabId: tab.id }, func: factsOf });
    // Заголовков ответа во вкладке не видно — берём их из прошлой проверки с сайта.
    await saveArticle(key, { at: Date.now(), ...result, moved: "", header: articles.get(key)?.header });
    if (current.key === key) draw();
    await findOrder(key, again);
  } catch {
    // Доступа к сайтам не давали или страница ещё грузится: останется прежняя проверка.
  }
}

/* Незнакомая страница: человек сам сказал, что это статья. */
async function checkPage(id) {
  const tab = await chrome.tabs.get(id);
  if (!/^https?:/.test(tab.url || "")) {
    $("note").textContent = "Эту страницу Chrome читать не даёт";
    $("note").hidden = false;
    return;
  }
  asPages.add(keyOf(tab.url));
  await refresh();
  await readOpenArticle(tab, true);
}

async function checkArticles(items, again) {
  if (!(await chrome.permissions.contains(ANY_SITE))) return;
  const old = (key) => !articles.has(key) || articles.get(key).error || Date.now() - articles.get(key).at > HOUR;
  const todo = items.filter((item) => !checking.has(item.key) && (again || old(item.key)));
  todo.forEach((item) => checking.add(item.key));
  draw();
  await inTurn(todo, 4, async (item) => {
    await saveArticle(item.key, await readArticle(item.url));
    checking.delete(item.key);
    draw();
  });
}

const MARKS = { yes: "✓", no: "✗", ask: "!", info: "·" };

function drawArticle(box) {
  const { key, id } = current;
  const article = articles.get(key);
  if (!article || article.error) {
    if (!auto) return void addStart(box, "Проверить статью", "Посмотрю на этой странице нашу ссылку, анкор и nofollow.", ANY_SITE);
    add(box, "p", "Смотрю ссылки…", "muted");
    return askForSites(box, "Проверить эту статью", refresh);
  }
  $("hint").textContent = timeOf(article.at);
  $("hint").title = "Когда проверена статья";
  const { match } = drawReport(box, key, article, id);
  const { row, order } = match;
  if (row) {
    const price = [...row.prices, ...row.extras].map((part) => money(part.sum, part.currency)).join(" + ");
    addRow(box, `${row.title}: ${row.status}`, price, `Показать строку ${row.number} в таблице`, () => openRow(row));
  }
  if (order) addRow(box, `SEO-система: ${order.status}`, "", "Открыть размещение", () => openOrder(order));
  if (!row && !order) add(box, "p", noOrderText(key), "muted");
}

/* Итог и строки проверки. tabId — вкладка статьи: щелчок по строке покажет ссылку на ней. */
function drawReport(box, key, article, tabId) {
  const { vendors, rows } = collected();
  const [match] = matchItems([{ key, site: siteOf(`https://${key}`) }], vendors, rows);
  match.order = orderOf(key);
  const report = linkReport(match, article);
  const worst = ["no", "ask"].find((level) => report.some((line) => line.level === level));
  add(box, "p", { no: "Ссылка с проблемой", ask: "Есть вопрос" }[worst] || "Ссылка в порядке", `verdict ${worst || "yes"}`);
  for (const line of report) {
    const shown = tabId !== undefined && line.index !== undefined;
    const row = add(box, shown ? "button" : "p", "", `check ${line.level}`);
    add(row, "span", MARKS[line.level], "mark");
    add(row, "span", line.text);
    if (!shown) continue;
    row.type = "button";
    row.title = "Показать на странице";
    row.onclick = async () => {
      try {
        await chrome.scripting.executeScript({ target: { tabId }, func: markInPage, args: [line.index] });
      } catch {
        $("note").textContent = "Страница не открылась, показать ссылку не на чем";
        $("note").hidden = false;
      }
    };
  }
  return { match, worst };
}

/* ---------- Счёт ---------- */

async function checkInvoice(tabId, again) {
  await openInvoice(tabId);
  const { items = [], paid } = invoices.get(tabId) || {};
  // Оплаченный сверять незачем: ни таблиц, ни статей не читаем.
  if (items.length && !paid) await Promise.all([collect(again), checkArticles(items, again)]);
}

async function openInvoice(tabId) {
  // PayPal дорисовывает счёт уже после загрузки страницы — ждём строки до 8 секунд.
  let invoice = { items: [] };
  opening.add(tabId);
  draw();
  for (let i = 0; i < 16 && !invoice.items.length; i += 1) {
    if (i) await new Promise((done) => setTimeout(done, 500));
    if (current.id !== tabId) break;
    try {
      const frames = await chrome.scripting.executeScript({
        target: { tabId, allFrames: true },
        // У спрятанной рамки innerText отдаёт код скриптов: такие не читаем.
        func: () => (document.body?.getClientRects().length && innerWidth && innerHeight ? document.body.innerText : ""),
      });
      invoice = pickInvoice(frames.map((frame) => frame.result || ""));
    } catch {
      // Страница ещё грузится.
    }
  }
  opening.delete(tabId);
  if (current.id !== tabId && !invoice.items.length) return;
  const before = invoices.get(tabId);
  invoices.set(tabId, { off: before?.off || new Set(), open: before?.open || "", ...invoice });
  draw();
}

/* Прочитать таблицы из настроек. Открывать их вкладки для этого не нужно. */
async function collect(again) {
  const tables = new Set(entries().map(({ table }) => table));
  await inTurn([...tables].filter((table) => !reading.has(table) && (again || !fresh.has(table))), 3, readTable);
}

function drawInvoice(box) {
  const invoice = invoices.get(current.id);
  if (!invoice && !auto && !opening.has(current.id)) {
    return void addStart(box, "Проверить счёт", "Прочитаю таблицы из настроек и посмотрю ссылки в статьях из счёта. Кнопок PayPal не касаюсь.", ANY_SITE);
  }
  if (!invoice) return void add(box, "p", "Читаю счёт…", "muted");
  if (!invoice.items.length) return void add(box, "p", "Статей в счёте не вижу. Открой сам счёт и нажми ↻", "muted");
  if (invoice.paid) return drawPaid(box, invoice);
  const { items, fee, total, currency, off } = invoice;
  const sum = cents(items.reduce((all, item) => all + item.sum, 0));
  const show = (value) => money(value, currency);
  const same = Math.abs(sum + fee - total) < 0.01;
  add(box, "p", `Статьи ${show(sum)}${fee ? ` + комиссия ${show(fee)}` : ""} = ${show(cents(sum + fee))}`);
  if (!same) add(box, "p", `В счёте стоит ${show(total)}: разница ${show(cents(total - sum - fee))}`, "no");

  addLinks(box, items.filter((item) => !off.has(item.key)).map((item) => item.url));

  const { vendors, books, rows } = collected();
  const matches = matchItems(items, vendors, rows);
  const used = new Set(matches.map((match) => match.row?.table).filter(Boolean));
  // Продукт статьи неизвестен или его «Линкбилдинг» не указан — молчим о нём, а не пугаем.
  const bookOfItem = (match) => books.some((book) => !match.product || book.product === match.product);
  const sources = [...vendors.filter((result) => used.has(result.table)), ...books.filter((book) => matches.some((match) => match.product === book.product || match.entry?.product === book.product))];
  const from = [...new Map(sources.map((result) => [result.table, `${result.title} (${timeOf(result.at)})`])).values()].join(", ");
  if (reading.size) add(box, "p", "Собираю данные из таблиц…", "muted");
  else {
    if (from) add(box, "p", `Сверено с: ${from}`, "muted");
    if (settings.vendors.length && !used.size) {
      add(box, "p", "Ни в одной указанной таблице продавца этих статей нет. Открой нужную и добавь её", "no");
      for (const other of openTables.filter(({ table }) => !entryOf(table))) drawOther(box, other);
    }
  }

  const groups = { bad: [], wait: [], good: [] };
  for (const match of matches) {
    const { key } = match.item;
    const article = checking.has(key) ? null : articles.get(key);
    const repeated = items.filter((item) => item.key === key).length > 1;
    const problems = checkItem(match, { currency, hasBook: bookOfItem(match), hasRows: used.size > 0, article, repeated });
    const fine = article && !problems.length ? linkReport(match, article).filter((line) => line.level === "yes" && line.index !== undefined) : [];
    groups[problems.length ? "bad" : article && used.size ? "good" : "wait"].push({ ...match, problems, fine });
  }
  if (items.some((item) => !articles.has(item.key) && !checking.has(item.key))) {
    askForSites(box, "Проверить ссылки в статьях", () => checkArticles(items, false));
  }
  if (checking.size) add(box, "p", `Проверяю статьи, осталось ${checking.size}`, "muted");
  const first = groups.bad.length ? "bad" : groups.wait.length ? "wait" : "good";
  const names = {
    bad: ["Есть вопросы", "declined", "Что-то не сошлось. Причина — под каждой статьёй"],
    wait: ["Статьи ещё не открывала", "pending", "Сумма и статус сошлись, ссылка в самой статье не проверена"],
    good: ["Всё сошлось", "approved", "Сумма, статус, анкор и dofollow верные"],
  };
  for (const [name, list] of Object.entries(groups)) {
    if (!list.length) continue;
    const details = add(box, "details", "", "status");
    details.dataset.status = names[name][1];
    // Помним только выбор человека: само открывается то, с чем надо разобраться.
    details.open = (groups[invoice.open]?.length ? invoice.open : first) === name;
    const summary = add(details, "summary", names[name][0]);
    summary.title = names[name][2];
    add(summary, "span", String(list.length), "count");
    summary.addEventListener("click", () => {
      invoice.open = details.open ? "" : name;
    });
    details.name = "invoice";
    list.forEach((match) => drawItem(details, match, invoice, show));
  }

  const pay = cents(items.filter((item) => !off.has(item.key)).reduce((all, item) => all + item.sum, 0));
  const part = sum ? cents((fee * pay) / sum) : 0;
  const bar = add(box, "p", "", "pay");
  add(bar, "span", off.size ? `Без снятых: ${show(pay)}${fee ? ` + комиссия ${show(part)}` : ""}` : "Весь счёт");
  add(bar, "b", `${off.size && fee ? "≈ " : ""}${show(off.size ? cents(pay + part) : total)}`);
}

/* Счёт уже оплачен: вопросов не задаём, только что в нём было. */
function drawPaid(box, { items, total, currency, paidOn }) {
  add(box, "p", `Счёт оплачен${paidOn ? ` ${paidOn}` : ""}`, "verdict yes");
  addLinks(box, items.map((item) => item.url));
  add(add(box, "h2", "Статьи"), "span", ` ${items.length}`, "muted");
  for (const item of items) {
    addRow(box, item.site, item.sum ? money(item.sum, item.currency || currency) : "", "Открыть статью", () => visit(item.url));
  }
  const bar = add(box, "p", "", "pay");
  add(bar, "span", "Оплачено");
  add(bar, "b", money(total, currency));
}

/* Адреса статей столбиком, как стоят в счёте; снятые галочкой не берём. */
function addLinks(box, urls) {
  const button = add(box, "button", "", "links");
  button.type = "button";
  button.title = "Только адреса, по одному в строке, без цен. Снятые галочкой не копируются";
  button.disabled = !urls.length;
  button.append(icon("copy"));
  const text = add(button, "span", `Скопировать ссылки: ${urls.length}`);
  button.onclick = async () => {
    await navigator.clipboard.writeText(urls.join("\n"));
    text.textContent = `Скопировано ссылок: ${urls.length}`;
  };
}

/* Кнопка вместо автосбора. Если нужен доступ к сайтам, Chrome спросит его здесь же, один раз. */
function addStart(box, text, note, access) {
  const line = add(box, "div", "", "sites");
  const button = add(line, "button", text);
  button.type = "button";
  button.onclick = async () => {
    // Без доступа к сайтам счёт всё равно сверим с таблицами, только без ссылок.
    if (access) await chrome.permissions.request(access).catch(() => false);
    run();
  };
  add(line, "span", note, "muted");
}

/* Кнопка доступа к сайтам: показываем, пока доступа нет. */
async function askForSites(box, text, then) {
  if ((await chrome.permissions.contains(ANY_SITE)) || box.querySelector(".sites")) return;
  const line = document.createElement("div");
  line.className = "sites";
  const button = add(line, "button", text);
  button.type = "button";
  button.onclick = async () => {
    if (await chrome.permissions.request(ANY_SITE)) then();
  };
  add(line, "span", "Chrome один раз спросит доступ к сайтам: статьи лежат на разных доменах.", "muted");
  box.prepend(line);
}

function drawItem(parent, { item, row, problems, fine }, invoice, show) {
  const line = addRow(parent, item.site, item.sum ? show(item.sum) : "?",
    row ? `Показать строку ${row.number}: ${row.title}` : "Открыть статью",
    () => (row ? openRow(row) : visit(item.url)));
  const tick = document.createElement("input");
  tick.type = "checkbox";
  tick.checked = !invoice.off.has(item.key);
  tick.title = "Считать в сумму к оплате";
  tick.setAttribute("aria-label", `${item.site}: считать в сумму к оплате`);
  tick.onchange = () => {
    invoice.off[tick.checked ? "delete" : "add"](item.key);
    draw();
  };
  line.prepend(tick);
  addIcon(line, "article", "Открыть статью", () => visit(item.url));
  for (const line of [...problems, ...fine]) add(parent, "p", line.text, `why ${line.level}`);
}

/* ---------- Таблица продавца ---------- */

/* Строки по статусам: [{ key, title, rows }]. «To do» и «To Do» — один список. */
function byStatus(rows) {
  const lists = new Map();
  for (const row of rows) {
    const key = row.status.toLowerCase();
    if (!lists.has(key)) lists.set(key, { key, title: row.status || "Без статуса", rows: [] });
    lists.get(key).rows.push(row);
  }
  const place = (list) => ORDER.indexOf(ORDER.includes(list.key) ? list.key : null);
  return [...lists.values()].sort((x, y) => place(x) - place(y));
}

function draw() {
  if (!current) return;
  const { kind, table } = current;
  drawProject();
  drawNeeds();
  $("settings").classList.toggle("on", settingsOpen);
  $("tabs").hidden = settingsOpen;
  const box = $("result");
  const result = read.get(table);
  const busy = kind === "invoice" ? reading.size + checking.size > 0 : kind === "placed" || kind === "one" ? placing : reading.has(table);
  box.replaceChildren();
  $("hint").textContent = "";
  $("note").hidden = true;
  $("read").hidden = settingsOpen || !table && !["invoice", "article", "placed", "one"].includes(kind);
  $("read").title = { invoice: "Собрать данные и проверить ссылки заново", placed: "Забрать размещения и «Линкбилдинг» заново", one: "Сверить это размещение заново", article: "Проверить статью заново" }[kind] || "Прочитать таблицу заново";
  $("read").setAttribute("aria-label", $("read").title);
  $("read").classList.toggle("busy", busy);
  $("read").disabled = busy;
  if (settingsOpen) return drawSettings(box);
  if (kind === "invoice") return drawInvoice(box);
  if (kind === "article") return drawArticle(box);
  if (kind === "placed" || kind === "one") return drawPlaced(box);
  if (!kind && /^(https?:|$)/.test(current.url || "")) {
    addStart(box, "Проверить статью", "Найду на этой странице наши ссылки, посмотрю nofollow, а заказанный анкор возьму из системы.", ANY_SITE);
  }
  if (!table) return void add(box, "p", "Открой таблицу продавца, счёт PayPal или «Размещения» в системе.", "muted");
  if (!entryOf(table)) return drawNew(box, table, busy);
  if (!result && !auto && !busy) return void addStart(box, "Прочитать таблицу", "Скачаю её под твоим входом в Google и разложу строки по статусам. В таблице ничего не меняю.");
  if (!result) return void add(box, "p", "Читаю таблицу…", "muted");
  if (result.error) return void add(box, "p", result.error, "no");
  $("hint").textContent = timeOf(result.at);
  $("hint").title = "Когда прочитана таблица";
  const books = booksAt(table);
  if (books.length) return drawBook(box, books);
  // Почему нечего показать, говорит строка вверху панели: там же кнопка в настройки.
  if (!result.sheets.length) return void add(box, "p", "В этой таблице не вижу размещений.", "muted");
  drawSheets(box, table, result.sheets.map((sheet) => ({ ...sheet, lists: byStatus(sheet.rows) })));
}

/* Таблицы нет в настройках: сама её не читаю. */
function drawNew(box, table, busy) {
  if (busy) return void add(box, "p", "Читаю таблицу…", "muted");
  if (strange.has(table)) return drawStrange(box, table);
  addCopy(box, "Добавить таблицу", "Её нет в настройках. Прочитаю и пойму, продавец это или «Линкбилдинг». В таблице ничего не меняю.", () => addTable(table));
}

function drawSheets(box, table, sheets) {
  if (!opened.has(table)) {
    const first = sheets
      .flatMap((sheet) => sheet.lists.map((list) => ({ id: `${sheet.name}|${list.key}`, key: list.key })))
      .find((list) => CHECK.includes(list.key));
    opened.set(table, first ? first.id : "");
  }
  for (const sheet of sheets) {
    if (sheets.length > 1) add(box, "h2", sheet.name);
    for (const list of sheet.lists) drawList(box, table, sheet.name, list);
    if (sheet.unknown.length) add(box, "p", `Незнакомые колонки: ${sheet.unknown.join(", ")}`, "muted");
  }
}

function drawList(box, table, sheet, list) {
  const id = `${sheet}|${list.key}`;
  const details = add(box, "details", "", "status");
  // Одно имя на все списки — Chrome сам закрывает прежний, когда открыт новый.
  details.name = "status";
  details.dataset.status = list.key;
  details.open = opened.get(table) === id;
  add(add(details, "summary", list.title), "span", String(list.rows.length), "count");
  for (const item of list.rows) {
    const hint = `Показать строку ${item.number} в таблице`;
    const row = addRow(details, item.site, item.number, hint, () => goToRow(item.number, sheet));
    if (item.live) addIcon(row, "article", "Открыть статью", () => visit(item.live));
    else if (item.draft) addIcon(row, "draft", "Открыть черновик", () => chrome.tabs.create({ url: item.draft, openerTabId: current.id }));
    else add(row, "span", "", "icon").style.visibility = "hidden";
  }
  details.addEventListener("toggle", () => {
    if (details.open) opened.set(table, id);
    else if (opened.get(table) === id) opened.set(table, "");
  });
}

$("read").append(icon("refresh"));
$("pin").append(icon("pin"));
$("settings").append(icon("settings"));
$("project").onchange = (event) => chooseProject(event.target.value);
$("settings").onclick = () => openSettings(!settingsOpen);
$("auto").firstElementChild.onchange = (event) => chrome.storage.local.set({ auto: event.target.checked });

/* Включили — начинаем с открытой страницы; выключили — больше ничего нового не читаем. */
function setAuto(value) {
  auto = value;
  $("auto").firstElementChild.checked = value;
  // Не пустая, а «устарела»: недочитанное ещё рисует открытую страницу.
  if (current) current.stale = true;
  refresh();
}

// Панель у каждого окна своя: закрепили или собрали в одном — видно и в другом.
chrome.storage.onChanged.addListener((changes) => {
  for (const [name, { newValue }] of Object.entries(changes)) {
    if (name.startsWith("table:")) read[newValue ? "set" : "delete"](name.slice(6), newValue);
    if (name.startsWith("article:") && newValue) articles.set(name.slice(8), newValue);
  }
  if (changes.imported) chrome.storage.local.get(null).then(moveOver);
  if (changes.seo) seo = changes.seo.newValue || seo;
  if (changes.settings) takeSettings(changes.settings.newValue || { books: {}, vendors: [] });
  if (takeSaved(Object.fromEntries(Object.entries(changes).map(([name, { newValue }]) => [name, newValue])))) draw();
  if (changes.auto && Boolean(changes.auto.newValue) !== auto) setAuto(Boolean(changes.auto.newValue));
  if (!changes.pins || JSON.stringify(changes.pins.newValue) === JSON.stringify(pins)) return;
  pins = changes.pins.newValue || [];
  refresh();
});
function run() {
  const { kind, table, id, key } = current;
  if (kind === "invoice") return checkInvoice(id, true);
  if (kind === "article") return readOpenArticle({ id }, true);
  if (!kind) return checkPage(id);
  if (kind === "placed") return readPlaced(id, true);
  if (kind === "one") return readPlaced(id, true, key);
  if (!table) return undefined;
  if (!entryOf(table)) return addTable(table);
  // У «Линкбилдинга» две стороны: открыта система — обновляем и её.
  return booksAt(table).length ? readBoth(table) : readTable(table);
}

$("read").onclick = run;
chrome.tabs.onActivated.addListener(refresh);
chrome.tabs.onRemoved.addListener((id) => {
  visits.delete(id);
  shownIn.delete(id);
  invoices.delete(id);
  refresh();
});
chrome.tabs.onUpdated.addListener((id, change) => {
  // Размещение сохранили, страница та же: его надо сверить заново.
  if (change.status === "complete" && current?.id === id && current.kind === "one") current.stale = true;
  if (change.url || change.title || change.status === "complete") refresh();
});
chrome.storage.local.get(null).then(async (saved) => {
  pins = saved.pins || [];
  settings = saved.settings || settings;
  stored = stable(settings);
  seo = saved.seo || seo;
  takeSaved(saved);
  auto = Boolean(saved.auto);
  $("auto").firstElementChild.checked = auto;
  for (const [name, value] of Object.entries(saved)) {
    if (name.startsWith("table:")) read.set(name.slice(6), value);
    if (name.startsWith("article:")) articles.set(name.slice(8), value);
  }
  await moveOver(saved);
  ready = true;
  refresh();
});
