/* Живая проверка статьи: где наши ссылки и какие они. Страницу берём с сайта, а если
 * сайт её не отдал — из вкладки, когда человек её откроет. */
"use strict";

/* Выполняется и здесь, и на странице статьи, поэтому снаружи ничего не берёт. */
function factsOf(page = document) {
  const ours = /^(https?:)?\/\/(www\.)?(convertio\.co|clideo\.com)([/?#]|$)/i;
  const links = [...page.querySelectorAll("a[href]")]
    .filter((link) => ours.test(link.getAttribute("href").trim()))
    .map((link) => ({
      url: link.getAttribute("href").trim().replace(/^\/\//, "https://"),
      rel: (link.getAttribute("rel") || "").toLowerCase(),
      anchor: link.textContent.replace(/\s+/g, " ").trim() || (link.querySelector("img") ? "картинка" : ""),
    }));
  const robots = [...page.querySelectorAll('meta[name="robots" i], meta[name="googlebot" i]')];
  // «max-image-preview:none» — не запрет, поэтому слово целиком.
  const told = (word) => robots.some((meta) => new RegExp(`(^|[\\s,])(${word}|none)([\\s,]|$)`, "i").test(meta.content));
  const others = [...page.querySelectorAll('a[rel~="nofollow" i]')].filter((link) => !ours.test(link.getAttribute("href") || ""));
  return { links, noindex: told("noindex"), nofollow: told("nofollow"), others: others.length };
}

/* Показать нашу ссылку на странице статьи. Выполняется там же. */
function markInPage(index) {
  const ours = /^(https?:)?\/\/(www\.)?(convertio\.co|clideo\.com)([/?#]|$)/i;
  const link = [...document.querySelectorAll("a[href]")].filter((item) => ours.test(item.getAttribute("href").trim()))[index];
  if (!link) return;
  const before = link.style.cssText;
  link.scrollIntoView({ block: "center", behavior: "smooth" });
  link.style.cssText += ";outline: 3px solid #ff3333 !important; outline-offset: 3px !important;";
  setTimeout(() => { link.style.cssText = before; }, 5000);
}

async function readArticle(url) {
  const at = Date.now();
  try {
    const response = await fetch(url, { credentials: "omit", signal: AbortSignal.timeout(25000) });
    if (!response.ok) return { at, error: `сайт ответил ${response.status}` };
    const bytes = await response.arrayBuffer();
    const head = new TextDecoder("latin1").decode(bytes.slice(0, 3000));
    const charset = /charset=["']?([\w-]+)/i.exec(response.headers.get("content-type") || "") || /charset=["']?([\w-]+)/i.exec(head);
    let decoder = new TextDecoder();
    try {
      if (charset) decoder = new TextDecoder(charset[1]);
    } catch {
      // Неизвестная кодировка в заголовке — читаем как UTF-8.
    }
    const facts = factsOf(new DOMParser().parseFromString(decoder.decode(bytes), "text/html"));
    const robots = response.headers.get("x-robots-tag") || "";
    const told = (word) => new RegExp(`(^|[\\s,:])(${word}|none)([\\s,]|$)`, "i").test(robots.replace(/max-image-preview:\s*none/gi, ""));
    const header = { noindex: told("noindex"), nofollow: told("nofollow") };
    return { at, ...facts, header, moved: keyOf(response.url) === keyOf(url) ? "" : response.url };
  } catch (error) {
    return { at, error: error.name === "TimeoutError" ? "сайт не ответил за 25 секунд" : "сайт не открылся" };
  }
}
