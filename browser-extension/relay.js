/* Вкладка SEO-системы (ADR-054, ADR-090): связь карточки площадки с фоновой частью.
 *
 * 1. Кнопки «Google: …» (data-gray-open) и Ahrefs (data-open-behind) по левой кнопке
 *    открываются вкладкой рядом, карточка остаётся на экране. Ctrl, Shift и колёсико —
 *    как обычно.
 * 2. Фоновой части отвечает, ждёт ли открытая здесь карточка этот запрос (data-total-query
 *    и data-gray-query раздела «Серость в Google»), и отдаёт число странице сообщением окна
 *    `{ type: "seo-gray-reading", … }`. Капча или тишина — `{ type: "seo-gray-blocked", … }`.
 *    Принимает их seo/gray-scan.js; записывает замер сама карточка, под входом человека.
 * 3. Версию плагина кладёт в data-qol-plugin у <html> — для страницы «Плагины».
 */
(function () {
  "use strict";

  // Google обычно отвечает за 1–8 секунд (дольше — если сам прячет оценку за «Tools»).
  var SILENT_MS = 20000;
  var timers = {};

  // DOM у страницы и скрипта расширения общий, переменные — нет.
  document.documentElement.dataset.qolPlugin = chrome.runtime.getManifest().version;

  function norm(text) {
    return String(text || "").replace(/\s+/g, " ").trim();
  }

  function kindFor(query) {
    var wanted = norm(query);
    var sections = document.querySelectorAll("[data-gray-scan]");
    for (var i = 0; i < sections.length; i += 1) {
      if (norm(sections[i].dataset.totalQuery) === wanted) return "total";
      if (norm(sections[i].dataset.grayQuery) === wanted) return "gray";
    }
    return null;
  }

  function post(message) {
    window.postMessage(Object.assign({ qol: true }, message), window.location.origin);
  }

  function heard(query) {
    clearTimeout(timers[query]);
    delete timers[query];
  }

  /* Ни числа, ни капчи: согласие на cookies, нет сети — пусть человек посмотрит сам. */
  function wait(query) {
    heard(query);
    post({ type: "seo-gray-blocked", query: query, why: null });
    timers[query] = setTimeout(function () {
      post({ type: "seo-gray-blocked", query: query, why: "silent" });
    }, SILENT_MS);
  }

  /* Не вышло через расширение — обычная новая вкладка. */
  function ask(type, link) {
    var query = link.matches("[data-gray-open]") ? new URL(link.href).searchParams.get("q") : null;
    if (query && type === "qol-open") wait(query);
    chrome.runtime.sendMessage({ type: type, url: link.href, query: query, kind: query && kindFor(query) }, function (done) {
      if (chrome.runtime.lastError || !done) window.open(link.href, "_blank", "noopener");
    });
  }

  // На window — после обработчиков самой страницы: щелчок ещё разворачивает свёрнутый раздел.
  window.addEventListener("click", function (event) {
    if (event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    var link = event.target.closest ? event.target.closest("a[data-gray-open], a[data-open-behind]") : null;
    // Расширение обновили, а вкладку нет — у старого скрипта связи уже нет, пусть работает ссылка.
    if (!link || event.defaultPrevented || !chrome.runtime.id) return;
    event.preventDefault();
    ask("qol-open", link);
  });

  window.addEventListener("message", function (event) {
    var data = event.data;
    if (event.source !== window || !data || data.type !== "seo-gray-show" || !chrome.runtime.id) return;
    var links = document.querySelectorAll("[data-gray-scan] a[data-gray-open]");
    for (var i = 0; i < links.length; i += 1) {
      if (norm(new URL(links[i].href).searchParams.get("q")) === norm(data.query)) {
        ask("qol-show", links[i]);
        return;
      }
    }
  });

  chrome.runtime.onMessage.addListener(function (message, sender, reply) {
    if (!message || typeof message.query !== "string") return;
    if (message.type === "seo-gray-expects") {
      reply({ kind: kindFor(message.query) });
    } else if (message.type === "qol-captcha") {
      heard(message.query);
      post({ type: "seo-gray-blocked", query: message.query, why: "captcha" });
    } else if (message.type === "qol-retry") {
      wait(message.query);
    } else if (message.type === "seo-gray-reading" && kindFor(message.query)) {
      heard(message.query);
      post({
        type: "seo-gray-reading",
        query: message.query,
        count: message.count,
        urls: Array.isArray(message.urls) ? message.urls : [],
        held: Boolean(message.held),
      });
      reply({ taken: true });
    }
  });
})();
