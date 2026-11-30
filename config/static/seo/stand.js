/*
 * Тестовый стенд (ADR-085): окно «Это тестовый стенд — здесь отключено».
 *
 * Подключается только на стенде ({% stand_head %}, config/stand.py). Кнопка,
 * которая на стенде отключена, получает от сервера:
 * - на запрос скрипта — JSON {error, stand: true}: скрипт кнопки зовёт
 *   window.seoStand.show(текст) (seo/indexation.js, seo/collaborator.js);
 * - на обычный запрос (действие над списком, кнопка в карточке) — возврат на
 *   страницу с сообщением класса seo-stand-off: его окно показывает само, по
 *   seo:load (seo/soft-nav.js) и при первой загрузке.
 */
(function () {
  "use strict";
  if (window.seoStand) return;

  var dialog = null;

  function build() {
    dialog = document.createElement("dialog");
    dialog.className = "seo-stand-dialog";
    dialog.setAttribute("aria-labelledby", "seo-stand-dialog-title");
    dialog.innerHTML =
      '<form method="dialog" class="seo-stand-dialog-body">' +
      '<h2 id="seo-stand-dialog-title">Это тестовый стенд</h2>' +
      "<p></p>" +
      '<div class="seo-stand-dialog-buttons">' +
      '<button type="submit" class="seo-btn seo-btn-primary">Понятно</button>' +
      "</div></form>";
    // Щелчок мимо окна — тоже «Понятно».
    dialog.addEventListener("click", function (event) {
      if (event.target === dialog) dialog.close();
    });
    document.body.appendChild(dialog);
  }

  function show(text) {
    if (!dialog || !dialog.isConnected) build();
    dialog.querySelector("p").textContent = text || "";
    if (!dialog.open) dialog.showModal();
    dialog.querySelector("button").focus();
  }

  function fromMessages() {
    var item = document.querySelector(".messagelist li.seo-stand-off");
    if (!item) return;
    show(item.textContent.trim());
    item.remove();
  }

  window.seoStand = { show: show };
  document.addEventListener("seo:load", fromMessages);
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", fromMessages);
  else fromMessages();
})();
