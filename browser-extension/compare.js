/* Экран сверки «Размещено» с «Линкбилдингом»: один и тот же на странице «Размещений»
 * и на самой таблице. Разбор и правила — в placed.js, общее состояние — в panel.js. */
"use strict";

// { at, base, product, total, blank, template, rows } — последний ответ системы.
let placed = null;
let placing = false;
let placedError = "";
// Отмеченное «проверено»: запись → её отпечаток. Пока он тот же, запись не показываем.
let accepted = {};
// Что показывать: "all", "3" и "12" — последние месяцы, "2026-12" — один месяц.
let period = "all";
// Снятые галочки у «Нет в таблице» и открытый список.
const skipped = new Set();
let openGroup = null;
let copiedNote = "";
// Последнее размещение, которое спросили отдельно: { id, status }, status пуст — система его не отдала.
let single = null;
let compared = { key: "", result: null };

const GROUPS = {
  missing: ["Нет в таблице", "declined", "Размещено в системе, строки в «Линкбилдинге» нет"],
  differ: ["Расходится", "pending", "Строка есть, но что-то записано иначе"],
  twice: ["Дважды в таблице", "posting off", "Эта же статья уже стоит в другой строке"],
  extra: ["Нет в системе", "indexing done", "В таблице учтена, а в системе среди размещённых её нет"],
  accepted: ["Проверено", "approved", "Отмечено как верное. Вернётся, если значение изменится"],
};
const shortBook = (title) => title.replace(/\.xlsx$/i, "");
const monthTitle = (key) => new Date(`${key}-15`).toLocaleDateString("ru-RU", { month: "long", year: "numeric" }).replace(" г.", "");

/* Сохранённое раньше или в панели другого окна. Возвращает, поменялось ли что-то. */
function takeSaved(saved) {
  if (saved.placed) placed = saved.placed;
  if (saved.accepted) accepted = saved.accepted;
  if (saved.period) period = saved.period;
  for (const [key, order] of Object.entries(saved.orders || {})) orders.set(key, order);
  return Boolean(saved.orders || saved.placed || saved.accepted || saved.period);
}

/* ---------- Сбор ---------- */

// «Линкбилдинг» продукта, выбранного в шапке системы.
const bookOf = () => bookFor(workingProduct());
const placedNow = () => (placed?.product === workingProduct() ? placed : null);

/* id — открыта страница одного размещения: его и спрашиваем, если остальные уже собраны. */
async function readPlaced(tabId, again, id) {
  if (placing) return;
  placing = true;
  placedError = "";
  const form = id ? await readForm(tabId, id) : null;
  draw();
  // Пока не «Размещено», в таблицу вносить нечего: нужна только проверка статьи.
  if (!form || form.status === DONE) await readTableAndSystem(tabId, again, id);
  placing = false;
  draw();
  if (form?.live && (again || form.status !== DONE)) await checkArticles([{ key: keyOf(form.live), url: form.live }], again);
}

async function readTableAndSystem(tabId, again, id) {
  if (!(await readBook(again))) return;
  await askSystem(tabId, placedNow() ? id : "");
  if (id && placedNow() && single?.id !== id && !placedError) await askSystem(tabId, id);
}

async function readBook(again) {
  const entry = settings.books[workingProduct()];
  if (entry && (again || !bookOf() || !fresh.has(entry.table))) await readTable(entry.table);
  return Boolean(bookOf());
}

async function askSystem(tabId, id = "", twice = false) {
  try {
    const { template } = settings.books[workingProduct()];
    const [{ result }] = await chrome.scripting.executeScript({
      target: { tabId },
      func: readPlacedInPage,
      args: [{ ...bookOf().head, product: workingProduct() }, PLACED_FIELDS, PLACED_LIMIT, baseOf((await chrome.tabs.get(tabId)).url), id, template],
    });
    if (result.error) throw new Error(result.error);
    if (result.other) {
      // Продукт переключили в другой вкладке, а эта его ещё не показала.
      await correctSeo(result.product);
      if (!twice && workingProduct() === result.product && (await readBook(false))) await askSystem(tabId, "", true);
      return;
    }
    const answer = placedOf(result);
    if (id) {
      const [item] = answer.rows;
      single = { id, status: item?.status || "" };
      const rest = placed.rows.filter((row) => row.id !== id);
      const rows = item?.status === DONE ? [...rest, item] : rest;
      placed = { ...placed, revised: Date.now(), total: placed.total + rows.length - placed.rows.length, rows };
    } else placed = { at: Date.now(), ...answer };
    copiedNote = "";
    await chrome.storage.local.set({ placed });
  } catch (error) {
    placedError = `Размещения не прочитала: ${error.message}`;
  }
}

/* Любая открытая страница системы, кроме входа: из неё спрашиваем размещения. */
async function systemTab() {
  const tabs = await chrome.tabs.query({ url: SITES.find(([kind]) => kind === "system")[1] });
  const ready = tabs.filter((tab) => tab.status === "complete" && kindOf(tab.url) && !/\/(login|otp)\//.test(tab.url));
  // Рядом открыт тестовый стенд (тот же адрес с портом) — спрашиваем рабочую систему.
  ready.sort((a, b) => Boolean(new URL(a.url).port) - Boolean(new URL(b.url).port));
  return ready.find((tab) => isPlacements(tab.url)) || ready[0];
}

/* Другой шаблон — другие значения в строках: их собирает система, спрашиваем заново. */
async function chooseTemplate(value) {
  const tab = await systemTab();
  if (!tab) {
    draw();
    $("note").textContent = "Открой во вкладке систему, чтобы собрать строки по другому шаблону";
    $("note").hidden = false;
    return;
  }
  settings.books[placed.product].template = value;
  await saveSettings();
  placing = true;
  draw();
  await askSystem(tab.id);
  placing = false;
  draw();
}

/* По какому шаблону собраны строки и что он вписывает во все одинаково. */
function drawTemplate(parent) {
  const line = add(parent, "label", "", "template");
  add(line, "span", "Шаблон");
  const select = add(line, "select", "");
  for (const { id, name } of [...(placed.templates || []), { id: "none", name: "По названиям колонок" }]) add(select, "option", name).value = id;
  select.value = placed.template;
  select.title = "Личные шаблоны выгрузки из системы: какие данные ставить в какую колонку";
  select.onchange = () => chooseTemplate(select.value);
  for (const [title, value] of placed.constants || []) {
    add(parent, "p", title === "Месяц"
      ? `В шаблоне «Месяц» всегда ${value}. Ставлю месяц самой статьи`
      : `${title}: во всех строках «${value}», так в шаблоне`, "muted lead");
  }
}

/* ↻ на «Линкбилдинге»: таблица и, если открыта любая страница системы, размещения. */
async function readBoth(table) {
  const tab = await systemTab();
  if (tab) await learnSeo(tab);
  if (tab && settings.books[workingProduct()]?.table === table) return readPlaced(tab.id, true);
  copiedNote = "";
  return readTable(table);
}

/* ---------- Показ ---------- */

function comparison(book) {
  const key = `${placed.at}|${placed.revised}|${book.product}|${book.at}`;
  if (compared.key !== key) compared = { key, result: comparePlaced(placed.rows, book.book, book.head.letters) };
  return compared.result;
}

const recentMonth = (back) => {
  const day = new Date();
  day.setDate(1);
  day.setMonth(day.getMonth() - back + 1);
  return `${day.getFullYear()}-${String(day.getMonth() + 1).padStart(2, "0")}`;
};
const inPeriod = (entry) => {
  const months = monthsOf(entry);
  if (period === "all" || !months.length) return true;
  return months.some((month) => (period.length < 3 ? month >= recentMonth(Number(period)) : month === period));
};

function drawPlaced(box) {
  const { kind, key } = current;
  if (kind === "one") return drawOne(box, key);
  if (notReady(box)) return;
  if (!placedNow()) return void addStart(box, "Сверить с «Линкбилдингом»", "Возьму все «Размещено» выбранного в шапке продукта, со всех страниц списка. Ни в системе, ни в таблице ничего не меняю.");
  drawCompare(box);
}

function notReady(box) {
  if (placing) {
    add(box, "p", reading.size ? "Читаю «Линкбилдинг»…" : "Забираю размещения из системы…", "muted");
    return true;
  }
  if (placedError) add(box, "p", placedError, "no");
  const name = workingProduct();
  // Почему нельзя сверить, говорит строка вверху панели, там же кнопка.
  const other = seo.product && seo.product !== name;
  if (!other && settings.books[name] && !bookTrouble(name)) return false;
  add(box, "p", other ? `Чтобы сверить ${name}, выбери его в шапке системы.` : `Сверить не с чем: нужен «Линкбилдинг» ${name}.`, "muted");
  return true;
}

/* Страница одного размещения: до «Размещено» — в порядке ли статья, после — чего нет в таблице. */
function drawOne(box, id) {
  const form = forms.get(id);
  if (!form && placing) return void add(box, "p", "Смотрю размещение…", "muted");
  if (!form) return void addStart(box, "Проверить размещение", "Посмотрю ссылку в статье, а у размещённого — его строку в «Линкбилдинге».", ANY_SITE);
  $("title").textContent = $("title").title = form.site;
  if (form.status === DONE) drawInTable(box, id);
  drawFormArticle(box, form);
  if (form.status !== DONE) add(box, "p", `Сейчас «${form.status}». Когда поставишь «Размещено» и сохранишь, нажми ↻: покажу, что внести в «Линкбилдинг»`, "muted");
}

function drawInTable(box, id) {
  if (notReady(box)) return;
  const book = bookOf();
  const item = placed?.rows.find((row) => row.id === id);
  if (!book || !placedNow()) return void add(box, "p", "Нажми ↻: это размещение ещё не сверяла", "muted");
  $("hint").textContent = timeOf(Math.min(placed.revised || placed.at, book.at));
  $("hint").title = "Когда сверено";
  if (!item) {
    if (single?.id !== id) return void add(box, "p", "Нажми ↻: это размещение ещё не сверяла", "muted");
    return void add(box, "p", single.status
      ? `«Размещено» ещё не сохранено, в системе «${single.status}». Сохрани и нажми ↻`
      : "Это размещение другого продукта. Выбери его продукт в шапке системы и нажми ↻", "muted");
  }
  const all = comparison(book);
  if (all.missing.some((entry) => entry.item === item)) {
    add(box, "p", "В таблице этой статьи нет", "verdict ask");
    addCopy(box, "Скопировать строку", `Перейду к строке ${book.head.next}, останется Ctrl+V.`, () => copyRows([item], book));
    return void drawTemplate(box);
  }
  const pair = [...all.differ, ...all.good].find((entry) => entry.item === item);
  const { row, problems } = pair;
  add(box, "p", problems.length ? "В таблице записано иначе" : "В таблице всё верно", `verdict ${problems.length ? "ask" : "yes"}`);
  drawEntry(box, { ...pair, kind: "differ", mark: markOf("differ", pair) }, book);
  const fixes = fixesOf(pair, book.head);
  if (fixes) addCopy(box, "Скопировать исправления", `Перейду на ячейку ${fixes.letter}${row.number}, останется Ctrl+V.`, () => copyFixes(pair, book));
}

function addCopy(box, text, note, onclick) {
  const line = add(box, "div", "", "sites");
  const button = add(line, "button", text);
  button.type = "button";
  button.onclick = onclick;
  add(line, "span", note, "muted");
  return button;
}

/* Скопировать и сразу встать на ячейку: дальше человеку остаётся вставить. */
async function copyTo(lines, what, spot, plain) {
  await toClipboard(lines, plain);
  copiedNote = `Скопировано: ${what}. Щёлкни ячейку ${spot.letter}${spot.number}, нажми Ctrl+V, потом ↻ здесь`;
  await openRow(spot);
  draw();
}
const spotIn = (book, number, letter = "A") => ({ table: book.table, sheet: book.head.sheet, number, letter });
const copyRows = (items, book) =>
  copyTo(items.map((item) => item.line), items.length > 1 ? `строк: ${items.length}` : `строка ${items[0].site}`, spotIn(book, book.head.next));
function copyFixes(pair, book) {
  const { names, letter, values } = fixesOf(pair, book.head);
  return copyTo([values], `${pair.item.site}, ${names.join(", ")}`, spotIn(book, pair.row.number, letter), true);
}

/* Открыта сама таблица; names — продукты, чей «Линкбилдинг» в ней ведут. */
function drawBook(box, names) {
  if (!names.includes(workingProduct())) {
    return void addCopy(box, `Перейти на ${names[0]}`, `Это «Линкбилдинг» ${names[0]}, а вверху выбран ${workingProduct()}.`, () => chooseProject(names[0]));
  }
  if (placedNow()) return drawCompare(box);
  add(box, "p", "Открой в системе «Размещения» и нажми там «Сверить с «Линкбилдингом»».", "muted");
}

function drawCompare(box) {
  const book = bookFor(placed.product);
  if (!book) return void add(box, "p", "Нажми ↻: таблицу надо прочитать заново.", "no");
  $("hint").textContent = timeOf(Math.min(placed.at, book.at));
  $("hint").title = `Система — ${timeOf(placed.at)}, «Линкбилдинг» — ${timeOf(book.at)}`;
  if (copiedNote) add(box, "p", copiedNote, "tip");
  if (placed.rows.length < placed.total) add(box, "p", `Система насчитала ${placed.total}, а отдала ${placed.rows.length}: сверка неполная, нажми ↻`, "no");

  const all = comparison(book);
  const groups = { missing: [], differ: [], twice: [], extra: [], accepted: [] };
  for (const kind of ["missing", "differ", "twice", "extra"]) {
    for (const entry of all[kind]) {
      const mark = markOf(kind, entry);
      groups[accepted[mark.id] === mark.sign ? "accepted" : kind].push({ ...entry, kind, mark });
    }
  }
  const questions = [...groups.missing, ...groups.differ, ...groups.twice, ...groups.extra];
  drawPeriod(box, all, questions, book);
  drawTemplate(box);
  for (const kind of Object.keys(groups)) groups[kind] = groups[kind].filter(inPeriod);
  const good = all.good.filter(inPeriod).length;
  const bad = questions.filter(inPeriod).length;
  add(box, "p", `Сошлось: ${good}${bad ? "" : ". Расхождений нет"}`, bad ? "muted" : "yes");

  const first = ["missing", "differ", "twice", "extra"].find((kind) => groups[kind].length);
  const shown = openGroup === null || (openGroup && !groups[openGroup]?.length) ? first : openGroup;
  for (const [kind, list] of Object.entries(groups)) {
    if (!list.length) continue;
    const [title, colour, hint] = GROUPS[kind];
    const details = add(box, "details", "", "status");
    details.name = "compare";
    details.dataset.status = colour;
    details.dataset.group = kind;
    details.open = shown === kind;
    const summary = add(details, "summary", title);
    summary.title = hint;
    add(summary, "span", String(list.length), "count");
    summary.addEventListener("click", () => {
      openGroup = details.open ? "" : kind;
    });
    if (kind === "missing") drawCopy(details, list, book);
    if (kind === "differ") add(details, "p", "Щелчок по значению копирует его из системы и ставит на ячейку, значок копирования — все исправления строки сразу.", "muted lead");
    for (const entry of list) drawEntry(details, entry, book);
  }
}

/* Выбор срока и сводка: сколько в системе, сколько в таблице и сколько не сошлось. */
function drawPeriod(box, all, questions, book) {
  const months = new Map();
  const at = (key) => {
    if (!months.has(key)) months.set(key, { system: 0, table: 0, open: 0 });
    return months.get(key);
  };
  for (const item of placed.rows) if (item.published) at(monthsOf({ item })[0]).system += 1;
  for (const row of book.book) if (countedByDynamics(row)) at(row.month.slice(0, 7)).table += 1;
  for (const entry of questions) for (const key of new Set(monthsOf(entry))) if (months.has(key)) months.get(key).open += 1;
  const keys = [...months.keys()].sort().reverse();
  if (period.length > 3 && !months.has(period)) period = "all";

  const details = add(box, "details", "", "months");
  details.open = Boolean(drawPeriod.open);
  details.addEventListener("toggle", () => { drawPeriod.open = details.open; });
  const summary = add(details, "summary", "Срок");
  summary.title = "Раскрой, чтобы увидеть сводку по месяцам";
  const select = add(summary, "select", "");
  select.setAttribute("aria-label", "За какой срок показывать");
  for (const [value, text] of [["all", "Всё время"], ["3", "3 месяца"], ["12", "Год"], ...keys.map((key) => [key, monthTitle(key)])]) {
    const option = add(select, "option", text);
    option.value = value;
  }
  select.value = period;
  // Список внутри заголовка: щелчок по нему не должен раскрывать сводку.
  select.onclick = (event) => event.preventDefault();
  select.onchange = () => choose(select.value);
  add(summary, "span", `система ${placed.rows.length} · таблица ${book.book.filter((row) => row.status === DONE).length}`, "count");
  for (const key of keys) {
    const { system, table, open } = months.get(key);
    const note = `${system} и ${table}${open ? `, вопросов ${open}` : ""}`;
    const row = addRow(details, monthTitle(key), note, "Показать только этот месяц: в системе и в таблице", () => choose(period === key ? "all" : key));
    row.setAttribute("aria-current", String(period === key));
    if (open || system !== table) row.classList.add("open");
  }
}

function choose(value) {
  period = value;
  chrome.storage.local.set({ period });
  draw();
}

/* Готовые строки: колонки — в порядке таблицы, вставлять в первую пустую строку. */
function drawCopy(parent, list, book) {
  const items = list.map((entry) => entry.item).filter((item) => !skipped.has(item.id));
  const blank = placed.blank.length ? ` Останутся пустыми, в системе таких полей нет: ${placed.blank.join(", ")}.` : "";
  addCopy(parent, `Скопировать строк: ${items.length}`, `Перейду к строке ${book.head.next}, останется Ctrl+V. Сними галочку, если строку пока не вносишь.${blank}`, () => copyRows(items, book)).disabled = !items.length;
}

/* plain — только текст: вставка не меняет оформление ячеек, которые уже заполнены. */
async function toClipboard(lines, plain) {
  const { text, html } = clipboardOf(lines);
  if (plain) return navigator.clipboard.writeText(text);
  await navigator.clipboard.write([new ClipboardItem({
    "text/plain": new Blob([text], { type: "text/plain" }),
    "text/html": new Blob([html], { type: "text/html" }),
  })]);
}

function drawEntry(parent, { kind, item, row, problems = [], mark }, book) {
  const spot = row && { ...row, table: book.table, sheet: book.head.sheet };
  const openItem = () => chrome.tabs.create({ url: `${placed.base}${item.id}/change/`, openerTabId: current.id });
  const note = row ? `строка ${row.number}` : item.paid ? money(item.eur || item.paid, item.eur ? "EUR" : item.currency) : "без цены";
  const line = addRow(parent, item?.site || row.site, note, row ? `Показать строку ${row.number} в таблице` : "Открыть размещение в системе", () => (row ? openRow(spot) : openItem()));
  if (kind === "missing") {
    const tick = document.createElement("input");
    tick.type = "checkbox";
    tick.checked = !skipped.has(item.id);
    tick.title = "Взять в копирование";
    tick.setAttribute("aria-label", `${item.site}: взять в копирование`);
    tick.onchange = () => {
      skipped[tick.checked ? "delete" : "add"](item.id);
      copiedNote = "";
      draw();
    };
    line.prepend(tick);
  }
  const fixes = row && item && fixesOf({ row, problems }, book.head);
  if (fixes) addIcon(line, "copy", `Скопировать исправления (${fixes.names.join(", ")}) и встать на ячейку`, () => copyFixes({ item, row, problems }, book));
  if (item && row && current.kind !== "one") addIcon(line, "system", "Открыть размещение в системе", openItem);
  const back = accepted[mark.id] === mark.sign;
  if (problems.length || !row || kind !== "differ") addIcon(line, back ? "undo" : "check", back ? "Вернуть в вопросы" : "Проверено, так и должно быть. Вернётся, если значение изменится", () => accept(mark, back));
  if (kind === "extra" && row.status !== DONE) add(parent, "p", `В таблице «${row.status || "нет статуса"}», но Dynamics её считает`, "why ask");
  for (const problem of problems) {
    const text = `${problem.field}: ${problem.was || "пусто"}, в системе ${problem.now || "пусто"}`;
    if (!problem.column) {
      add(parent, "p", `${problem.field}${problem.now ? `: ${problem.was} и ${problem.now}` : `, в таблице ${problem.was}`}`, "why ask");
      continue;
    }
    const fix = add(parent, "button", text, "why");
    fix.type = "button";
    fix.title = "Скопировать значение из системы и встать на эту ячейку. Если ошибка в системе — открой размещение значком справа";
    fix.onclick = () => copyTo([[problem.paste || problem.now]], `${item.site}, ${problem.field}`, spotIn(book, row.number, book.head.letters[problem.column]), true);
  }
}

async function accept(mark, back) {
  accepted = { ...accepted };
  if (back) delete accepted[mark.id];
  else accepted[mark.id] = mark.sign;
  await chrome.storage.local.set({ accepted });
  draw();
}
