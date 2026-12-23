/* Экран «Плагины» (ADR-084, ADR-090): стоит ли QoL плагин в этом браузере и какой версии.
 *
 * Плагин (browser-extension/relay.js) на страницах системы кладёт свою версию в атрибут
 * data-qol-plugin у <html>: страница и скрипт расширения видят один DOM. Скрипт расширения
 * запускается, когда страница уже загружена, — поэтому ждём атрибут до трёх секунд.
 * data-seo-extension — прежний плагин серости: его просим удалить.
 */
(function () {
  "use strict";

  var WAIT_MS = 3000;

  function parts(version) {
    return String(version || "").split(".").map(function (part) { return parseInt(part, 10) || 0; });
  }

  // -1 — a старее b, 0 — одинаковые, 1 — a новее.
  function compare(a, b) {
    var left = parts(a), right = parts(b);
    for (var i = 0; i < Math.max(left.length, right.length); i += 1) {
      var diff = (left[i] || 0) - (right[i] || 0);
      if (diff) return diff < 0 ? -1 : 1;
    }
    return 0;
  }

  function show(card, installed, old) {
    var status = card.querySelector("[data-plugin-status]");
    var latest = card.dataset.version;
    var text;
    card.classList.remove("is-current", "is-outdated", "is-missing");
    if (!installed) {
      card.classList.add("is-missing");
      text = old
        ? "Стоит прежний плагин «Серость из Google». Поставьте этот: он умеет то же и больше."
        : "В этом браузере плагина не видно: не установлен, выключен или вкладку не перезагрузили " +
          "после установки. Скачайте архив ниже.";
    } else if (compare(installed, latest) < 0) {
      card.classList.add("is-outdated");
      text = "У вас стоит версия " + installed + ", здесь — " + latest +
        ". Обновите: скачайте архив и распакуйте поверх старой папки.";
    } else {
      card.classList.add("is-current");
      text = "У вас стоит версия " + installed + " — актуальная.";
    }
    if (installed && old) text += " Прежний «Серость из Google» тоже стоит — удалите его на странице расширений.";
    status.textContent = text;
  }

  function init() {
    var card = document.querySelector("[data-plugin]");
    if (!card || card.dataset.checked) return;
    card.dataset.checked = "1";
    var data = document.documentElement.dataset;
    function check() { show(card, data.qolPlugin, data.seoExtension); }
    var observer = new MutationObserver(check);
    observer.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ["data-qol-plugin", "data-seo-extension"],
    });
    if (data.qolPlugin) check();
    setTimeout(function () {
      observer.disconnect();
      check();
    }, WAIT_MS);
  }

  document.addEventListener("seo:load", init);
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init, { once: true });
  else init();
})();
