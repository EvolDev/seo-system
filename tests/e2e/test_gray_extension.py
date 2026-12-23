"""«QoL плагин» и карточка площадки (E2-06, ADR-090): вкладки рядом, серость, капча.

Chromium с загруженным `browser-extension/`; страницы Google и Ahrefs подменяет
перехват запросов Playwright — настоящий Google встретил бы капчей. Подставная
выдача повторяет то, что читает расширение: оценка в `#result-stats` (у серых
появляется только после «Tools»), результаты — ссылки с `<h3>`.
"""

from collections.abc import Callable, Iterator
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

import pytest
from django.contrib.auth.models import User
from playwright.sync_api import BrowserContext, Locator, Page, Playwright, Route, expect
from pytest_django.live_server_helper import LiveServer

from apps.sites.models import GrayScan, Product, Site, SiteList, SiteListItem, SiteMetric

from .conftest import qol_browser, qol_worker

pytestmark = [pytest.mark.e2e, pytest.mark.django_db(transaction=True, serialized_rollback=True)]

PANEL = ".seo-panel"
TOTAL = "Google: всего страниц"
GRAY = "Google: серые темы"

TOTAL_PAGE = """<html><body>
<div id="result-stats">About 375 results<nobr> (0.21 seconds)</nobr></div>
<div id="search"><div id="rso"><a href="https://youengage.me/"><h3>Home</h3></a></div></div>
</body></html>"""

# Оценка спрятана: появляется после нажатия «Tools», как у Google.
GRAY_PAGE = """<html><body>
<div id="hdtb"><div role="button" id="tools">Tools</div></div>
<div id="search"><div id="rso">
  <div><a href="https://youengage.me/casino-review"><h3>Casino review</h3></a></div>
  <div><a href="https://www.google.com/url?q=https://youengage.me/cbd&amp;sa=U"><h3>CBD</h3></a></div>
  <div><a href="https://youengage.me/casino-review"><h3>Casino review again</h3></a></div>
</div></div>
<script>
document.getElementById("tools").addEventListener("click", function () {
  setTimeout(function () {
    var stats = document.createElement("div");
    stats.id = "result-stats";
    stats.textContent = "About 12 results (0.30 seconds)";
    document.body.appendChild(stats);
  }, 300);
});
</script>
</body></html>"""


class Google:
    """Подставной Google: `captcha` — вместо выдачи уводит на страницу капчи."""

    def __init__(self) -> None:
        self.captcha = False

    def __call__(self, route: Route) -> None:
        url = route.request.url
        if "/sorry/" in url:
            back = parse_qs(urlsplit(url).query)["continue"][0]
            body = f'<a id="human" href="{back.replace("&", "&amp;")}">Я не робот</a>'
        elif self.captcha:
            there = f"/sorry/index?continue={quote(url, safe='')}"
            body = f"<script>location.replace('{there}')</script>"
        else:
            query = parse_qs(urlsplit(url).query)["q"][0]
            body = TOTAL_PAGE if query == "site:youengage.me" else GRAY_PAGE
        route.fulfill(status=200, content_type="text/html; charset=utf-8", body=body)


@pytest.fixture
def site() -> Site:
    Product.objects.get_or_create(name="Convertio", defaults={"domain": "convertio.co"})
    site = Site.objects.create(domain="youengage.me", language="en")
    SiteMetric.objects.create(site=site, dr=40, organic_traffic=1000)
    SiteListItem.objects.create(site_list=SiteList.objects.create(name="Октябрь"), site=site)
    return site


@pytest.fixture
def google() -> Google:
    return Google()


@pytest.fixture
def context(
    playwright: Playwright,
    tmp_path: Path,
    live_server: LiveServer,
    admin_user: User,
    google: Google,
) -> Iterator[BrowserContext]:
    with qol_browser(playwright, tmp_path, live_server, admin_user) as context:
        context.route("https://www.google.com/**", google)
        context.route(
            "https://app.ahrefs.com/**",
            lambda route: route.fulfill(content_type="text/html", body="<title>Ahrefs</title>"),
        )
        yield context


def _open_card(context: BrowserContext, live_server: LiveServer) -> tuple[Page, Locator]:
    page = context.new_page()
    page.goto(f"{live_server.url}/admin/sites/productsitelatest/")
    page.locator("#result_list a[data-panel]", has_text="youengage.me").click()
    panel = page.locator(PANEL)
    expect(panel.locator(".seo-panel-title")).to_have_text("youengage.me")
    page.wait_for_function("window.seoGrayReady === true")
    return page, panel


def _in_front(context: BrowserContext, page: Page) -> bool:
    """Эта вкладка — на экране. Спрашиваем браузер: в окне без экрана видимы все."""
    title = qol_worker(context).evaluate(
        "async () => (await chrome.tabs.query({ active: true, lastFocusedWindow: true }))[0].title"
    )
    return bool(title == page.title())


def _until(page: Page, check: Callable[[], bool]) -> None:
    """Ждём, пока вкладки откроются или закроются: `expect` для вкладок нет.

    Пауза — через страницу: пока Python просто спит, Playwright о вкладках не узнаёт.
    """
    for _ in range(200):
        if check():
            return
        page.wait_for_timeout(50)
    pytest.fail("не дождались вкладок")


def test_numbers_come_and_tabs_close(
    context: BrowserContext, live_server: LiveServer, site: Site
) -> None:
    """Обе кнопки подряд: карточка всё время на экране, вкладки Google закрылись сами."""
    page, panel = _open_card(context, live_server)
    section = panel.locator("[data-gray-scan]")
    tabs = len(context.pages)
    for name in (TOTAL, GRAY):
        with context.expect_page():
            section.locator("a.seo-btn", has_text=name).click()
        assert _in_front(context, page)

    expect(panel.locator(".seo-gray-latest")).to_contain_text("3,2 %", timeout=10_000)
    _until(page, lambda: len(context.pages) == tabs)
    assert _in_front(context, page)
    scan = GrayScan.objects.get(site=site)
    assert (scan.total_indexed, scan.gray_hits) == (375, 12)
    assert (scan.breakdown or {})["source"] == "extension"
    assert scan.sample_urls == ["https://youengage.me/casino-review", "https://youengage.me/cbd"]


def test_tab_opened_by_hand_stays(
    context: BrowserContext, live_server: LiveServer, site: Site
) -> None:
    """Запрос открыл человек, а не кнопка: число в карточке, вкладка остаётся."""
    _, panel = _open_card(context, live_server)
    section = panel.locator("[data-gray-scan]")
    opened = context.new_page()
    opened.goto(section.locator("a.seo-btn", has_text=TOTAL).get_attribute("href") or "")
    expect(section.locator("input[name=total]")).to_have_value("375", timeout=10_000)
    expect(opened.get_by_text("SEO-система: 375 — в карточку площадки")).to_be_visible()


def test_captcha_is_passed_once_by_human(
    context: BrowserContext, live_server: LiveServer, site: Site, google: Google
) -> None:
    """Капча на обеих вкладках → кнопка в карточке → прошёл одну → оба числа, замер сохранён."""
    google.captcha = True
    page, panel = _open_card(context, live_server)
    section = panel.locator("[data-gray-scan]")
    blocked = section.locator("[data-gray-blocked]")
    expect(blocked).to_be_hidden()
    tabs = len(context.pages)
    for name in (TOTAL, GRAY):
        with context.expect_page():
            section.locator("a.seo-btn", has_text=name).click()
    expect(blocked).to_contain_text("Google просит капчу", timeout=10_000)
    assert _in_front(context, page)
    _until(page, lambda: sum("/sorry/" in tab.url for tab in context.pages) == 2)

    blocked.locator("button", has_text="Открыть и пройти").click()
    _until(page, lambda: not _in_front(context, page))
    assert len(context.pages) == tabs + 2
    google.captcha = False
    total = next(tab for tab in context.pages if "/sorry/" in tab.url and "casino" not in tab.url)
    total.locator("#human").click()

    expect(panel.locator(".seo-gray-latest")).to_contain_text("3,2 %", timeout=10_000)
    expect(section.locator("[data-gray-blocked]")).to_be_hidden()
    _until(page, lambda: len(context.pages) == tabs)
    assert _in_front(context, page)
    assert GrayScan.objects.filter(site=site).count() == 1


def test_ahrefs_opens_beside_and_stays(
    context: BrowserContext, live_server: LiveServer, site: Site
) -> None:
    page, panel = _open_card(context, live_server)
    qol_worker(context).evaluate("chrome.tabs.create({ url: 'about:blank', active: false })")
    for name in ("Overview", "Top pages"):
        with context.expect_page() as opened:
            panel.locator("#card-ahrefs a.seo-btn", has_text=name).click()
        opened.value.wait_for_url("https://app.ahrefs.com/**")
        assert _in_front(context, page)
    # Обе — сразу за карточкой, в порядке нажатия (номера вкладок растут), посторонняя — дальше.
    beside = qol_worker(context).evaluate(
        """async () => {
          const [card] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
          const row = await chrome.tabs.query({ windowId: card.windowId });
          return row.slice(card.index + 1).map((tab) => [tab.id, tab.openerTabId === card.id]);
        }"""
    )
    assert [own for _, own in beside] == [True, True, False]
    assert beside[0][0] < beside[1][0]


def test_ordinary_search_is_left_alone(
    context: BrowserContext, live_server: LiveServer, site: Site
) -> None:
    """Поиск, которого не ждёт ни одна карточка, расширение не трогает: «Tools» не нажат."""
    google = context.new_page()
    google.goto("https://www.google.com/search?q=site%3Aother.com+%22casino%22&hl=en")
    google.wait_for_timeout(1500)
    expect(google.locator("#result-stats")).to_have_count(0)
    expect(google.get_by_text("SEO-система")).to_have_count(0)
