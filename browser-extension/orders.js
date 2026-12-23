/* Что заказано в SEO-системе: анкоры и статья размещения, ещё не «Размещено» в том числе.
 * Нужны на странице статьи с Collaborator: таблицы продавца у неё нет. Только чтение. */
"use strict";

// Ключ статьи → { id, base, site, status, live, links }.
const orders = new Map();
// Форма открытого размещения: номер → то же самое. Поля — как на экране, даже не сохранённые.
const forms = new Map();
// Статьи, которых в системе не нашлось: ключ → "closed" (система не открыта), "none" или ошибка.
const lookedUp = new Map();
const OVER = ["Размещено", "Отказ", "Отбрасываю", "Чёрный список"];

/* Статьи всех размещённых: ключ → размещение. Пересобираем, только когда пришли новые. */
let keysOf = { rows: null, map: new Map() };
function placedKeys() {
  if (placed && keysOf.rows !== placed.rows) {
    keysOf = { rows: placed.rows, map: new Map(placed.rows.map((row) => [keyOf(row.live), { ...row, base: placed.base }])) };
  }
  return keysOf.map;
}

const orderOf = (key) => orders.get(key) || placedKeys().get(key);
const openOrder = ({ base, id }) => chrome.tabs.create({ url: `${base}${id}/change/`, openerTabId: current.id });

async function saveOrder(key, order) {
  orders.set(key, order);
  await chrome.storage.local.set({ orders: Object.fromEntries(orders) });
}

/* Выполняется на странице размещения, снаружи ничего не видит. */
function readFormInPage() {
  const field = (name) => document.querySelector(`[name="${name}"]`);
  const text = (name) => (field(name)?.value || "").trim();
  const chosen = (select) => (select?.value ? select.selectedOptions[0].textContent.trim() : "");
  // Только просмотр (правит коллега или другой продукт) — вместо полей текст.
  const shown = (name) => (document.querySelector(`.field-${name} .readonly`)?.textContent || "").trim();
  const deal = document.querySelector("[data-collab-block]");
  let links = [...document.querySelectorAll('input[name^="links-"][name$="-target_url"]')]
    .map((input) => ({ prefix: input.name.replace("target_url", ""), url: input.value.trim() }))
    .filter(({ prefix, url }) => url && !prefix.includes("__prefix__") && !field(`${prefix}DELETE`)?.checked)
    .map(({ prefix, url }) => ({ anchor: text(`${prefix}text`) || chosen(field(`${prefix}keyword`)), url }));
  // Ссылок в размещении нет — берём заказанные на Collaborator: «анкор» → адрес.
  if (!links.length && deal) {
    links = [...deal.querySelectorAll(".seo-collab-links li")].map((item) => {
      const pairs = [...item.textContent.matchAll(/«([^»]*)»\s*→\s*(\S+)/g)];
      const [, anchor, url] = pairs[pairs.length - 1] || [];
      return { anchor, url };
    }).filter((link) => link.url);
  }
  const status = document.querySelector('input[name="status"]:checked');
  return {
    locked: !field("status"),
    site: chosen(field("site")) || shown("site"),
    status: status?.closest("label")?.textContent.trim() || document.querySelector(`label[for="${status?.id}"]`)?.textContent.trim() || chosen(field("status")) || shown("status"),
    // В форме адрес ещё пуст — у Collaborator статья уже может быть.
    live: text("article_url") || /^https?:\S+/.exec(shown("article_url"))?.[0] || deal?.querySelector('.seo-collab-line a[target="_blank"]')?.href || "",
    links,
  };
}

async function readForm(tabId, id) {
  try {
    const [{ result }] = await chrome.scripting.executeScript({ target: { tabId }, func: readFormInPage });
    const tab = await chrome.tabs.get(tabId);
    const form = { ...result, id, base: baseOf(tab.url), site: siteOf(result.site) };
    // В просмотре анкоров не видно — спрашиваем у системы; не ответила — остаются с Collaborator.
    if (form.locked) form.links = (await askOrders(form.site)).rows?.find((row) => row.id === id)?.links || form.links;
    forms.set(id, form);
    if (keyOf(form.live)) await saveOrder(keyOf(form.live), form);
    return form;
  } catch {
    // Страница ещё грузится: спросим при следующем событии.
    return null;
  }
}

/* Адрес списка размещений по любой странице системы: раздел — первая часть пути. */
function baseOf(url) {
  const { origin, pathname } = new URL(url);
  if (placed?.base.startsWith(`${origin}/`)) return placed.base;
  return `${origin}/${pathname.split("/")[1]}/placements/placement/`;
}

/* Статья открыта, а чья она — неизвестно: спрашиваем у системы размещения этого домена. */
async function findOrder(key, again) {
  const site = siteOf(`https://${key}`);
  const { vendors } = collected();
  if (vendors.some(({ sheets }) => sheets.some((sheet) => sheet.rows.some((row) => keyOf(row.live) === key)))) return;
  if (lookedUp.get(key) === "wait" || placedKeys().has(key) || (!again && (orders.has(key) || lookedUp.has(key)))) return;
  lookedUp.set(key, "wait");
  const answer = await askOrders(site);
  const found = answer.rows?.find((row) => keyOf(row.live) === key) || answer.rows?.filter((row) => !OVER.includes(row.status)).pop();
  if (found) await saveOrder(key, { id: found.id, base: answer.base, site, status: found.status, live: found.live, links: found.links });
  lookedUp.set(key, answer.error || "none");
  if (current.key === key) draw();
}

async function askOrders(site) {
  const tab = await systemTab();
  if (!tab) return { error: "closed" };
  try {
    const [{ result }] = await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      func: readPlacedInPage,
      args: [{ titles: [], names: [] }, PLACED_FIELDS, PLACED_LIMIT, baseOf(tab.url), "", "none", site],
    });
    if (result.error) return { error: result.error };
    return { base: result.base, rows: placedOf(result).rows.filter((row) => row.site === site) };
  } catch (error) {
    return { error: error.message };
  }
}

function noOrderText(key) {
  const why = lookedUp.get(key);
  if (!why || why === "wait") return "Ищу заказ в системе…";
  if (why === "closed") return "Заказанный анкор не знаю: открой систему в любой вкладке и нажми ↻";
  if (why === "none") return "Заказанный анкор не знаю: ни в таблицах продавцов, ни в системе у выбранного продукта этой статьи нет";
  return `Заказанный анкор не знаю. ${why}`;
}

/* Статья на странице размещения: проверяется, не открывая её. */
function drawFormArticle(box, form) {
  add(box, "h2", "Статья");
  if (!form.live) return void add(box, "p", "Адреса ещё нет: ни в поле размещения, ни у Collaborator", "muted");
  const key = keyOf(form.live);
  const article = articles.get(key);
  addRow(box, siteOf(form.live), "открыть", "Открыть статью: на ней покажу и саму ссылку", () => visit(form.live));
  if (checking.has(key)) return void add(box, "p", "Проверяю ссылку в статье…", "muted");
  if (article) return void drawReport(box, key, article);
  addCopy(box, "Проверить статью", "Скачаю страницу и посмотрю ссылку, анкор и nofollow.", async () => {
    if (await chrome.permissions.request(ANY_SITE)) checkArticles([{ key, url: form.live }], true);
  });
}
