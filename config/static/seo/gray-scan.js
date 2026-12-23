/* Серость в Google — раздел карточки площадки (E2-06, ADR-054).
 *
 * 1. Доля и зона пересчитываются, пока человек вписывает числа. Правило зон —
 *    как на сервере (apps/sites/gray_scan.py): меньше green — зелёная, до
 *    yellow включительно — жёлтая, больше — красная; доля — два знака.
 * 2. QoL плагин (browser-extension/, ADR-090) присылает «About N results» со
 *    страницы Google сообщением окна
 *    `{ type: "seo-gray-reading", query, count, urls }`. Число встаёт в поле
 *    того запроса, который открыла кнопка раздела (data-total-query или
 *    data-gray-query); примеры адресов — с выдачи серых. Пришли оба числа от
 *    плагина — форма отправляется сама, панель покажет новую карточку.
 *    count не число — Google не показал оценку: подсказка просит вписать руками.
 *    `{ type: "seo-gray-blocked", query, why }` — числа нет: капча (captcha) или
 *    Google молчит (silent); why: null — снова ждём. Строка data-gray-blocked с
 *    кнопкой просит плагин показать ту самую вкладку: `{ type: "seo-gray-show", query }`.
 * 3. Набор условий (ADR-074): выбор в списке с флагами (seo/country-picker.js)
 *    сразу уходит формой — карточка вернётся с новым запросом. ＋ / ✎ / корзина
 *    (data-gray-toggle) раскрывают редактор набора или подтверждение удаления
 *    (data-gray-editor), «Отмена» — пустой data-gray-toggle — прячет.
 *
 * Скрипт стоит в разметке раздела и выполняется при каждом показе карточки:
 * обработчики на document и window навешиваются один раз, пересчёт — каждый.
 */
(function () {
  "use strict";

  var ZONE_TITLES = { green: "зелёная зона", yellow: "жёлтая зона", red: "красная зона" };

  // Одна строка на раздел: капчу проходят один раз, остальные вкладки плагин откроет заново.
  var BLOCKED = {
    captcha: ["Google просит капчу. Пройдите её — число заберётся само, вкладка закроется.", "Открыть и пройти"],
    silent: ["Google пока не ответил. Посмотрите, что на его странице.", "Посмотреть вкладку"],
    empty: ["На странице Google нет «About N results»: впишите число руками.", "Посмотреть вкладку"],
  };
  // Запрос → чего ждёт. На window: скрипт выполняется при каждом показе карточки.
  var blocked = window.seoGrayBlocked = window.seoGrayBlocked || {};

  function norm(text) {
    return String(text || "").replace(/\s+/g, " ").trim();
  }

  function sections() {
    return document.querySelectorAll("[data-gray-scan]");
  }

  function number(input) {
    var value = input ? input.value.trim() : "";
    return /^\d+$/.test(value) ? parseInt(value, 10) : null;
  }

  function zoneOf(ratio, section) {
    var green = parseFloat(section.dataset.green);
    var yellow = parseFloat(section.dataset.yellow);
    if (isNaN(green) || isNaN(yellow)) return null;
    if (ratio < green) return "green";
    return ratio <= yellow ? "yellow" : "red";
  }

  function queriesOf(section) {
    return [norm(section.dataset.totalQuery), norm(section.dataset.grayQuery)];
  }

  function drawBlocked(section) {
    var line = section.querySelector("[data-gray-blocked]");
    if (!line) return;
    var waiting = queriesOf(section).filter(function (query) { return blocked[query]; });
    var query = waiting.filter(function (item) { return blocked[item] === "captcha"; })[0] || waiting[0];
    line.hidden = !query;
    line.textContent = "";
    if (!query) return;
    var words = BLOCKED[blocked[query]];
    line.append(words[0]);
    var button = document.createElement("button");
    button.type = "button";
    button.className = "seo-btn seo-btn-small";
    button.textContent = words[1];
    button.addEventListener("click", function () {
      window.postMessage({ type: "seo-gray-show", query: query }, window.location.origin);
    });
    line.append(button);
  }

  function block(data) {
    var query = norm(data.query);
    if (BLOCKED[data.why]) blocked[query] = data.why;
    else delete blocked[query];
    sections().forEach(drawBlocked);
  }

  function update(section) {
    var form = section.querySelector(".seo-gray-form");
    if (!form) return;
    var out = form.querySelector("[data-gray-result]");
    var total = number(form.elements.total);
    var gray = number(form.elements.gray);
    out.textContent = "";
    out.className = "seo-gray-result";
    if (total === null || gray === null) return;
    if (total === 0) {
      out.textContent = "в индексе 0 страниц — доли нет";
      return;
    }
    var ratio = Math.round((Math.min(gray, total) * 10000) / total) / 100;
    var text = ratio.toFixed(2).replace(/\.?0+$/, "").replace(".", ",") + " %";
    var zone = zoneOf(ratio, section);
    out.textContent = "→ " + text + (zone ? " · " + ZONE_TITLES[zone] : "");
    if (zone) out.classList.add("seo-gray-zone", "seo-gray-" + zone);
  }

  function hint(section, text, warn) {
    var line = section.querySelector("[data-gray-hint]");
    if (!line) return;
    line.textContent = text;
    line.classList.toggle("seo-gray-hint-warn", Boolean(warn));
  }

  function receive(data) {
    // Стоит и прежний плагин серости: число придёт дважды, слушаем только новый.
    if (document.documentElement.dataset.qolPlugin && !data.qol) return;
    var query = norm(data.query);
    block({ query: query, why: typeof data.count !== "number" && data.held ? "empty" : null });
    sections().forEach(function (section) {
      var kind = norm(section.dataset.totalQuery) === query ? "total"
        : norm(section.dataset.grayQuery) === query ? "gray" : null;
      var form = section.querySelector(".seo-gray-form");
      if (!kind || !form) return;
      var what = kind === "total" ? "всего страниц" : "серых";
      if (typeof data.count !== "number" || data.count < 0) {
        hint(section, "Google не показал оценку «About N results» (" + what + "): впишите число руками.", true);
        return;
      }
      var input = form.elements[kind];
      input.value = String(data.count);
      input.dataset.fromExtension = "1";
      input.classList.add("seo-gray-filled");
      if (kind === "gray") form.elements.sample_urls.value = (data.urls || []).join("\n");
      update(section);
      if (form.elements.total.dataset.fromExtension && form.elements.gray.dataset.fromExtension) {
        form.elements.source.value = "extension";
        form.requestSubmit();
        return;
      }
      hint(section, kind === "total"
        ? "Всего — из Google. Теперь «Google: серые темы»."
        : "Серых — из Google. Теперь «Google: всего страниц».");
    });
  }

  function toggle(button) {
    var section = button.closest("[data-gray-scan]");
    if (!section) return;
    var kind = button.getAttribute("data-gray-toggle");
    section.querySelectorAll("[data-gray-editor]").forEach(function (editor) {
      var open = editor.getAttribute("data-gray-editor") === kind && editor.hidden;
      editor.hidden = !open;
      if (!open) return;
      var field = editor.querySelector("textarea") || editor.querySelector("button[type=submit]");
      if (field) field.focus();
    });
  }

  if (!window.seoGrayReady) {
    window.seoGrayReady = true;
    document.addEventListener("click", function (event) {
      var button = event.target.closest ? event.target.closest("[data-gray-toggle]") : null;
      if (button) toggle(button);
    });
    document.addEventListener("change", function (event) {
      var select = event.target;
      if (!select.matches || !select.matches("[data-gray-language]")) return;
      // requestSubmit — с событием submit: в панели форму отправляет seo/panel.js.
      if (select.form.requestSubmit) select.form.requestSubmit();
      else select.form.submit();
    });
    document.addEventListener("input", function (event) {
      var input = event.target;
      if (!input.matches || !input.matches("[data-gray-input]")) return;
      // Поправили руками — число уже не от расширения: само не отправится.
      delete input.dataset.fromExtension;
      input.classList.remove("seo-gray-filled");
      var section = input.closest("[data-gray-scan]");
      if (section) update(section);
    });
    window.addEventListener("message", function (event) {
      var data = event.data;
      if (event.source !== window || !data) return;
      if (data.type === "seo-gray-reading") receive(data);
      if (data.type === "seo-gray-blocked") block(data);
    });
    // Замер сохраняют — руками или сам: ждать от Google больше нечего.
    document.addEventListener("submit", function (event) {
      if (!event.target.matches || !event.target.matches(".seo-gray-form")) return;
      queriesOf(event.target.closest("[data-gray-scan]")).forEach(function (query) { delete blocked[query]; });
    }, true);
  }
  sections().forEach(update);
  sections().forEach(drawBlocked);
})();
