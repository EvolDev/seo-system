/* Копирайтер в размещении (ADR-072): выбор подставляет его ставку.
 *
 * У вариантов списка «Копирайтер» — `data-rate` и `data-currency`. Ставка
 * встаёт в «Цену копирайтера», если там пусто или стоит подставленная раньше
 * ставка другого копирайтера; вписанную руками цену не трогаем. Слушатель — на
 * документе: форма приходит и панелью, и страницей (seo/panel.js, soft-nav.js).
 *
 * Статья входит в «Заплачено» (ADR-088): у такого копирайтера вариант с
 * `data-in-paid`, у поля «Заплачено» — цена публикации предложения
 * (`data-offer`, центы, и `data-offer-currency`). Пустое «Заплачено» (или
 * заполненное этим же скриптом) = публикация + статья, валюта — предложения;
 * валюты разные — не заполняем. То же делает сервер при сохранении.
 */
(function () {
  "use strict";

  if (window.seoCopywriterPick) return;
  window.seoCopywriterPick = true;

  function cents(text) {
    var value = String(text || "").replace(/\s/g, "").replace(",", ".");
    if (!value) return null;
    var number = Number(value);
    return isFinite(number) ? Math.round(number * 100) : null;
  }

  function format(total) {
    var units = Math.floor(total / 100);
    var rest = total % 100;
    return rest ? units + "," + (rest < 10 ? "0" : "") + rest : String(units);
  }

  function changed(field) {
    field.dispatchEvent(new Event("input", { bubbles: true }));
    field.dispatchEvent(new Event("change", { bubbles: true }));
  }

  function pickRate(select) {
    var form = select.form;
    var amount = form.querySelector("[name=copywriter_cents]");
    var currency = form.querySelector("[name=copywriter_currency]");
    if (!amount) return;
    var option = select.selectedOptions[0];
    var rate = option ? option.getAttribute("data-rate") : null;
    var filled = amount.getAttribute("data-filled");
    if (amount.value && amount.value !== filled) return;
    amount.value = rate || "";
    if (rate) amount.setAttribute("data-filled", rate);
    else amount.removeAttribute("data-filled");
    if (currency && rate) currency.value = option.getAttribute("data-currency") || "EUR";
    changed(amount);
  }

  function fillPaid(form) {
    var paid = form.querySelector("[name=price_paid_cents]");
    var select = form.querySelector("select[data-copywriter]");
    if (!paid || !select || !paid.hasAttribute("data-offer")) return;
    if (paid.value && paid.value !== paid.getAttribute("data-filled")) return;
    var option = select.selectedOptions[0];
    var amount = form.querySelector("[name=copywriter_cents]");
    var currency = form.querySelector("[name=copywriter_currency]");
    var offerCurrency = paid.getAttribute("data-offer-currency");
    var copy = amount ? cents(amount.value) : null;
    var fits =
      option &&
      option.hasAttribute("data-in-paid") &&
      copy !== null &&
      currency &&
      currency.value === offerCurrency;
    var value = fits ? format(Number(paid.getAttribute("data-offer")) + copy) : "";
    if (value === paid.value) return;
    paid.value = value;
    if (value) {
      paid.setAttribute("data-filled", value);
      var paidCurrency = form.querySelector("[name=currency]");
      if (paidCurrency) paidCurrency.value = offerCurrency;
    } else {
      paid.removeAttribute("data-filled");
    }
    changed(paid);
  }

  document.addEventListener("change", function (event) {
    var field = event.target;
    var form = field && field.form;
    if (!form) return;
    if (field instanceof HTMLSelectElement && field.hasAttribute("data-copywriter")) {
      pickRate(field);
      fillPaid(form);
    } else if (field.name === "copywriter_cents" || field.name === "copywriter_currency") {
      fillPaid(form);
    }
  });
})();
