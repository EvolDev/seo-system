/* Фоновая часть QoL плагина (ADR-090): боковая панель, вкладки рядом с карточкой
 * площадки и серость из Google.
 *
 * Кнопки карточки передаёт сюда relay.js: страница сама не умеет открыть вкладку, не
 * уйдя на неё, а расширение умеет. Вкладка серости помнится, пока открыта
 * (`job:<вкладка>` → { card, query, kind, url, state }), — закрываем только такие, когда
 * карточка взяла число. Капчу проходит человек: показываем ему ту самую вкладку.
 *
 * Фоновую часть браузер выгружает через полминуты простоя, поэтому всё, что нужно
 * помнить, — в chrome.storage.session: оно живёт до закрытия браузера.
 */
"use strict";

// В Opera такой панели нет: серость и вкладки рядом работают и без неё.
if (chrome.sidePanel) chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true });
else chrome.action.setTitle({ title: "Панель есть в Chrome и Edge, здесь — серость и вкладки рядом" });

const OPENS = ["https://www.google.com/search?", "https://app.ahrefs.com/"];
const JOB = "job:";
const HANDLERS = {
  "qol-open": (message, card) => inTurn(() => openTab(message, card, false)),
  "qol-show": (message, card) => inTurn(() => showTab(message, card)),
  "qol-captcha": captcha,
  "seo-gray-expects": expects,
  "seo-gray-reading": reading,
};

chrome.runtime.onMessage.addListener((message, sender, reply) => {
  const handler = HANDLERS[message?.type];
  if (!handler || !sender.tab) return undefined;
  handler(message, sender.tab).then(reply, () => reply(null));
  // Ответ придёт позже: канал держим открытым.
  return true;
});
chrome.tabs.onRemoved.addListener((id) => chrome.storage.session.remove(JOB + id));

/* ---------- Вкладки рядом ---------- */

// Щелчки — по очереди: вторая вкладка встаёт за первой, а её страница не спросит раньше записи.
let turn = Promise.resolve();
function inTurn(action) {
  const result = turn.then(action);
  turn = result.catch(() => null);
  return result;
}

const jobOf = async (id) => (await chrome.storage.session.get(JOB + id))[JOB + id];
const save = (job) => chrome.storage.session.set({ [JOB + job.id]: job });
const jobs = async () => Object.entries(await chrome.storage.session.get(null)).filter(([name]) => name.startsWith(JOB)).map(([, job]) => job);

async function openTab({ url, query, kind }, card, active) {
  if (!OPENS.some((start) => url.startsWith(start))) return false;
  const known = query && (await jobs()).find((job) => job.card === card.id && job.query === query);
  if (known) {
    // Нажали ещё раз — та же вкладка заново, а не вторая.
    await save({ ...known, url, state: "open" });
    await chrome.tabs.update(known.id, { url, active: active || undefined });
    return true;
  }
  const tab = await chrome.tabs.create({ url, active, openerTabId: card.id, index: await placeAfter(card.id) });
  if (query) await save({ id: tab.id, card: card.id, query, kind, url, state: "open" });
  return true;
}

/* Сразу за карточкой и за вкладками, которые она уже открыла. */
async function placeAfter(id) {
  const card = await chrome.tabs.get(id);
  const row = await chrome.tabs.query({ windowId: card.windowId });
  let index = card.index + 1;
  while (row[index]?.openerTabId === id) index += 1;
  return index;
}

/* «Открыть и пройти»: та самая вкладка; закрыли её — новая. */
async function showTab(message, card) {
  const job = (await jobs()).find((item) => item.card === card.id && item.query === message.query);
  if (!job) return openTab(message, card, true);
  await goTo(job.id);
  return true;
}

async function goTo(id) {
  const tab = await chrome.tabs.update(id, { active: true });
  await chrome.windows.update(tab.windowId, { focused: true });
}

/* ---------- Серость ---------- */

/* Google спрашивает, ждут ли его число. Свою вкладку знаем; открытую колёсиком ищем по карточкам. */
async function expects(message, tab) {
  await turn;
  const job = await jobOf(tab.id);
  if (job?.query === message.query) return { kind: job.kind };
  // Во вкладке уже ищут другое: она больше не наша, закрывать её нельзя.
  if (job) await chrome.storage.session.remove(JOB + tab.id);
  return (await ask(message, tab.id, tab.openerTabId)) || { kind: null };
}

async function reading(message, tab) {
  const job = await jobOf(tab.id);
  const answer = await ask({ ...message, held: Boolean(job) }, tab.id, job ? job.card : tab.openerTabId);
  const taken = Boolean(answer?.taken);
  if (!job) return { taken };
  if (job.state === "captcha") await retryOthers(job.id);
  if (!taken || typeof message.count !== "number") {
    await save({ ...job, state: "empty" });
    return { taken };
  }
  if ((await chrome.tabs.get(tab.id)).active) await goTo(job.card);
  await chrome.tabs.remove(tab.id);
  return { taken };
}

/* Первая вкладка системы, у которой открыта карточка с этим запросом; first — откуда открыли. */
async function ask(message, own, first) {
  const tabs = (await chrome.tabs.query({})).filter((tab) => tab.id !== own);
  tabs.sort((a, b) => (b.id === first) - (a.id === first));
  for (const tab of tabs) {
    const answer = await send(tab.id, message);
    if (answer?.kind || answer?.taken) return answer;
  }
  return null;
}

// У вкладок без нашего скрипта получателя нет — это не ошибка.
const send = (id, message) => chrome.tabs.sendMessage(id, message).catch(() => null);

async function captcha(message, tab) {
  await turn;
  const job = await jobOf(tab.id);
  if (!job) return;
  await save({ ...job, state: "captcha" });
  await send(job.card, { type: "qol-captcha", query: job.query });
}

/* Капчу прошли в одной вкладке — остальные, которые её ждут, открываем заново. */
async function retryOthers(passed) {
  for (const job of await jobs()) {
    if (job.id === passed || job.state !== "captcha") continue;
    await save({ ...job, state: "open" });
    await send(job.card, { type: "qol-retry", query: job.query });
    await chrome.tabs.update(job.id, { url: job.url });
  }
}

/* ---------- Переезд с пробы ---------- */

/* Проба «SEO-панель» один раз отдаёт закреплённые вкладки, шаблон и отметки «Проверено». */
chrome.runtime.onMessageExternal.addListener((message, sender, reply) => {
  if (message?.type !== "qol-import" || !message.data) return undefined;
  takeOver(message.data).then(reply, () => reply(null));
  return true;
});

async function takeOver(data) {
  const own = await chrome.storage.local.get(null);
  if (own.imported) return { done: true };
  const pins = [...(own.pins || []), ...(data.pins || []).filter((pin) => !own.pins?.some((mine) => mine.key === pin.key))];
  const accepted = { ...data.accepted, ...own.accepted };
  await chrome.storage.local.set({ ...data, ...own, pins, accepted, imported: true });
  return { done: true };
}
