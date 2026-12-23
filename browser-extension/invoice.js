/* Счёт продавца: разбор текста страницы PayPal и сверка строк с собранным.
 * Только чтение: ни одной кнопки на странице счёта панель не касается. */
"use strict";

const NUMBER = String.raw`\d{1,3}(?:[ \u00a0\u202f.,]\d{3})+(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?`;
const MONEY = String.raw`([€$]?)[ \u00a0\u202f]*(${NUMBER})[ \u00a0\u202f]*(€|\$|eur\w*|usd)?`;
// Статья: полный адрес или просто домен — в тексте счёта встречается и так и так.
const ADDRESS = /https?:\/\/\S+|(?<![@\w./-])(?:[a-z0-9-]+\.)+[a-z]{2,}(?:\/\S*)?(?![\w@])/gi;
const CLOSED_BY_SELLER = ["approved", "indexing done"];
// «1 x 188,00 €»: в русском PayPal между ними русская «х».
const TIMES = "[xх×]";
const cents = (sum) => Math.round(sum * 100) / 100;

function parseInvoice(text) {
  const found = [...text.matchAll(ADDRESS)];
  const blocks = [...text.matchAll(new RegExp(String.raw`(\d+)\s*${TIMES}\s*${MONEY}`, "gi"))];
  const items = [];
  found.forEach((match, index) => {
    const url = match[0].replace(/[),.;:]+$/, "");
    const rest = text.slice(match.index + match[0].length, found[index + 1]?.index);
    // Сумма — сразу за адресом; «1 x 188,00 €» — это уже следующий блок счёта.
    const money = new RegExp(String.raw`^[\s\-–—=:(|]*${MONEY}(?![ \u00a0]*${TIMES}\s)`, "i").exec(rest);
    const full = /^https?:/i.test(url);
    if ((!full && !money) || /(^|\.)paypal(objects)?\.com(:\d+)?$/.test(siteOf(url).split("\\")[0])) return;
    items.push({
      block: blocks.findLast((block) => block.index < match.index),
      url: full ? url : `https://${url}`,
      key: keyOf(full ? url : `https://${url}`),
      site: siteOf(url),
      sum: money ? toNumber(money[2]) : 0,
      currency: money ? currencyOf(money[1] + (money[3] || "")) : "",
    });
  });
  // У статьи свой блок, цена стоит над адресом: «1 x 380,00 $», ниже ссылка. Две ссылки
  // в блоке — чья цена, не знаем.
  for (const item of items) {
    if (item.sum || !item.block || items.filter((other) => other.block === item.block).length > 1) continue;
    const [, count, before, price, after] = item.block;
    item.sum = cents(count * toNumber(price));
    item.currency = currencyOf(before + (after || ""));
  }
  for (const item of items) delete item.block;
  const total = new RegExp(String.raw`^\s*(?:всего|итого|к оплате|total|amount due)\s*:?\s*${MONEY}`, "im").exec(text);
  const fee = new RegExp(String.raw`(?:fee|комисси[а-я]*)[^\d\n]*${MONEY}`, "i").exec(text);
  const sample = total || blocks[0]?.slice(1);
  // Оплачен: вверху «0,00 $» и пометка «Оплачено» или вся сумма в истории платежей.
  const history = new RegExp(String.raw`(?:(\d\d[/.]\d\d[/.]\d{4})\s*)?(?:всего оплачено|total paid)\s*:?\s*${MONEY}`, "i").exec(text);
  const nothingDue = /^\s*[€$]?\s*0[.,]00\s*(?:€|\$|eur|usd)?\s*$/im.test(text);
  const settled = /^\s*(?:оплачено|paid)\s*$/im.test(text) || Boolean(history && total && toNumber(history[3]) >= toNumber(total[2]));
  return {
    items,
    paid: nothingDue && settled,
    paidOn: history?.[1] || "",
    fee: fee ? toNumber(fee[2]) : 0,
    total: total ? toNumber(total[2]) : cents(blocks.reduce((sum, block) => sum + block[1] * toNumber(block[3]), 0)),
    currency: (sample && currencyOf(sample[1] + (sample[3] || ""))) || items.find((item) => item.currency)?.currency || "",
  };
}

/* Счёт целиком лежит в одной рамке страницы: в самой странице или вложенной. Берём ту, где
 * больше статей с суммой; остальные — реклама, помощь и служебный код. Первая — сама страница. */
function pickInvoice(texts) {
  const priced = ({ items }) => items.filter((item) => item.sum).length;
  return texts.map(parseInvoice).reduce((best, next) => (priced(next) > priced(best) ? next : best));
}

/* Из таблиц продавцов и «Линкбилдинга» — строки каждой статьи счёта. */
function matchItems(items, vendors, book) {
  const rows = vendors.flatMap(({ table, title, sheets }) =>
    sheets.flatMap((sheet) => sheet.rows.map((row) => ({ ...row, table, title, sheet: sheet.name }))));
  const byUrl = (item) => rows.find((row) => row.live && keyOf(row.live) === item.key);
  // Чей счёт — видно по адресам статей: один домен бывает у двух продавцов.
  const votes = new Map();
  for (const row of items.map(byUrl).filter(Boolean)) votes.set(row.table, (votes.get(row.table) || 0) + 1);
  const main = [...votes].sort((x, y) => y[1] - x[1])[0]?.[0];
  return items.map((item) => {
    const same = rows.filter((row) => row.site === item.site && (!main || row.table === main));
    const row = byUrl(item) || same.find((one) => one.status.toLowerCase() !== "paid") || same[0];
    // Одна площадка бывает у двух продуктов: чья это статья, видно по ссылке в строке продавца.
    const product = productOf(row?.links[0]?.url);
    const own = book.filter((one) => one.site === item.site && !/отказ/i.test(one.status) && (!product || one.product === product));
    return {
      item,
      row,
      product,
      entry: book.find((row) => row.live && keyOf(row.live) === item.key) || own.filter((row) => !row.live).pop(),
    };
  });
}

const money = (sum, currency) =>
  new Intl.NumberFormat("ru-RU", currency
    ? { style: "currency", currency, trailingZeroDisplay: "stripIfInteger" }
    : { trailingZeroDisplay: "stripIfInteger", minimumFractionDigits: 2 }).format(sum);

function checkSum({ item, row, entry }, currency, say) {
  if (!item.sum) return say("ask", "В счёте не вижу суммы этой статьи");
  const main = row && (row.prices.find((price) => price.currency === currency) || row.prices[0]);
  if (row && !main) say("ask", "В таблице нет цены");
  if (main) {
    const own = main.currency || currency;
    const parts = [main, ...row.extras].map((part) => ({ sum: part.sum, currency: part.currency || own }));
    const text = parts.map((part) => money(part.sum, part.currency)).join(" + ");
    const plain = parts.filter((part) => part.currency === currency).reduce((sum, part) => sum + part.sum, 0);
    const foreign = parts.filter((part) => part.currency !== currency).reduce((sum, part) => sum + part.sum, 0);
    if (own !== currency) say("ask", `Счёт в другой валюте: в таблице ${text}`);
    // Доплата в другой валюте: курса в таблице нет, поэтому сверяем с запасом.
    // Доллар в евро — от 0,8 до 1, евро в доллар — от 1 до 1,25.
    else if (
      item.sum < plain + foreign * (currency === "EUR" ? 0.8 : 1) - 1 ||
      item.sum > plain + foreign * (currency === "EUR" ? 1 : 1.25) + 1
    ) {
      say("no", `Сумма не сходится: в таблице ${text}${row.extras.length && !foreign ? ` = ${money(cents(plain), currency)}` : ""}`);
    }
  }
  if (entry?.total && currency === "EUR" && Math.abs(entry.total - item.sum) > 1) {
    say("ask", `В «Линкбилдинге» другая сумма: ${money(entry.total, "EUR")}`);
  }
}

/* Оценка статьи: [{ level: "yes" | "no" | "ask" | "info", text, index }], index — номер
 * нашей ссылки на странице. nofollow у чужих ссылок нас не касается, у нашей — да. */
function linkReport({ row, entry, order }, article) {
  const report = [];
  const say = (level, text, index) => void report.push({ level, text, index });
  if (article.error) {
    say("ask", `Ссылку не проверила: ${article.error}. Открой статью — проверю во вкладке`);
    return report;
  }
  const ordered = (row?.links || []).filter((link) => isUrl(link.url)).map((link) => ({ ...link, level: "no" }));
  // Заказ из системы — такой же заказ, как строка продавца; «Линкбилдинг» — только подсказка.
  for (const [links, level] of [[order?.links, "no"], [entry?.links, "ask"]]) {
    for (const link of links || []) {
      if (!ordered.some((other) => keyOf(other.url) === keyOf(link.url))) ordered.push({ ...link, level });
    }
  }
  const plain = (text) => text.toLowerCase().normalize("NFC");
  const closed = (link) => /\b(nofollow|sponsored|ugc)\b/.exec(link.rel)?.[1];
  const links = article.links.map((link, index) => ({ ...link, index }));
  const follow = (link) => {
    if (!closed(link)) say("yes", "Наша ссылка dofollow", link.index);
    else say(row?.nofollow ? "ask" : "no", `Наша ссылка ${closed(link)}${row?.nofollow ? ", в таблице тоже nofollow" : ""}`, link.index);
  };
  if (!links.length) say("no", "Наших ссылок в статье нет");
  for (const link of links.length ? ordered : []) {
    const found = links.filter((other) => keyOf(other.url) === keyOf(link.url));
    const exact = found.find((other) => plain(other.anchor) === plain(link.anchor));
    if (!found.length) {
      say(link.level, `Нет ссылки «${link.anchor}» на ${keyOf(link.url)}`);
      continue;
    }
    if (exact || !link.anchor) say("yes", `Анкор «${(exact || found[0]).anchor}» верный, ведёт на ${keyOf(link.url)}`, (exact || found[0]).index);
    else say("ask", `Анкор «${found[0].anchor}», заказан «${link.anchor}»`, found[0].index);
    follow(exact || found[0]);
  }
  for (const link of links.filter((item) => !ordered.some((other) => keyOf(other.url) === keyOf(item.url)))) {
    say("info", `${ordered.length ? "Ещё наша ссылка" : "Наша ссылка"} «${link.anchor}» на ${keyOf(link.url)}`, link.index);
    follow(link);
  }
  if (article.nofollow || article.header?.nofollow) say("no", "Вся страница помечена nofollow: это касается и нашей ссылки");
  if (article.noindex || article.header?.noindex) say("no", "Страница закрыта от индекса");
  else say("yes", "Страница открыта для индекса");
  if (article.moved) say("ask", `Статья переехала: ${article.moved}`);
  if (article.others) say("info", `У чужих ссылок на странице nofollow (${article.others}): к нам не относится`);
  return report;
}

/* Что не так со статьёй счёта: [{ level: "no" | "ask", text }]. */
function checkItem(match, { currency, hasBook, hasRows, article, repeated }) {
  const problems = [];
  const say = (level, text) => void problems.push({ level, text });
  const { item, row, entry } = match;
  if (repeated) say("no", "Стоит в счёте дважды");
  if (!row && hasRows) say("no", "Нет ни в одной собранной таблице продавцов");
  const open = [];
  if (row) {
    const status = row.status.toLowerCase();
    if (status === "paid") say("no", "В таблице уже Paid");
    // Отказ при вышедшей статье — вопрос: статус могли не обновить.
    else if (!CLOSED_BY_SELLER.includes(status)) open.push(`у продавца ${row.status || "нет статуса"}`);
    if (new URL(item.url).pathname.length > 1 && keyOf(row.live) !== item.key) {
      say("ask", row.live ? "В таблице другой адрес статьи" : "В таблице нет адреса статьи");
    }
  }
  if (hasBook && !entry) open.push("в «Линкбилдинге» её нет");
  else if (entry && entry.status !== "Размещено") open.push(`в «Линкбилдинге» ${entry.status || "нет статуса"}`);
  if (open.length) say("ask", `Не закрыта: ${open.join(", ")}`);
  checkSum(match, currency, say);
  if (article) problems.push(...linkReport(match, article).filter((line) => line.level === "no" || line.level === "ask"));
  return problems;
}
