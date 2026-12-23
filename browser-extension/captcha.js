/* Страница «Подтвердите, что вы не робот» вместо выдачи Google (ADR-090).
 * Капчу не трогаем: говорим фоновой части, а карточка площадки покажет кнопку сюда. */
"use strict";
chrome.runtime.sendMessage({ type: "qol-captcha" }).catch(() => null);
