"""Боковая панель «QoL плагина» (ADR-090): статья до «Размещено», счёт PayPal.

Панель открыта обычной вкладкой — боковую Playwright не видит. «Открытой страницей»
для неё служит та, что на экране: выводим её вперёд и просим панель посмотреть.
"""

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from django.contrib.auth.models import User
from playwright.sync_api import BrowserContext, Page, Playwright, expect
from pytest_django.live_server_helper import LiveServer

from apps.placements.models import Placement, PlacementLink
from apps.sites.models import Product, Seller, Site, WorkStatus

from .conftest import qol_browser, qol_worker

pytestmark = [pytest.mark.e2e, pytest.mark.django_db(transaction=True, serialized_rollback=True)]

ARTICLE = "https://www.jornal.example/noticia/139267-como-organizar-fotos"
PAGE = """<title>Como organizar fotos</title><p>O Convertio permite
<a href="https://convertio.co/pt/heic-jpg/">transformar heic em jpg</a>.
<a rel="nofollow" href="https://other.example/">parceiro</a></p>"""

# Счёт, где у каждой статьи свой блок: цена над адресом, «х» — русская, как у PayPal.
BILL = """<title>Счёт</title><p>Счет на оплату № 1110</p><p>{due}</p><p>{badge}</p>
<p>Guest Post</p><p>380,00&nbsp;$</p><p>1 х 380,00&nbsp;$</p><p>https://one.example/a-1</p>
<p>Guest Post</p><p>140,00&nbsp;$</p><p>1 х 140,00&nbsp;$</p><p>https://two.example/b-2/</p>
<p>Всего</p><p>520,00&nbsp;$</p>{history}"""
HISTORY = """<p>История платежей</p><p>Дата</p><p>14/12/2026</p>
<p>Всего оплачено</p><p>{sum}&nbsp;$</p>"""


@pytest.fixture
def placement() -> Placement:
    product, _ = Product.objects.get_or_create(
        name="Convertio", defaults={"domain": "convertio.co"}
    )
    placement = Placement.objects.create(
        site=Site.objects.create(domain="jornal.example", language="pt"),
        product=product,
        seller=Seller.collaborator(),
        status=WorkStatus.ORDERED,
    )
    PlacementLink.objects.create(
        placement=placement,
        link_index=1,
        anchor="transformar heic em jpg",
        target_url="https://convertio.co/pt/heic-jpg/",
    )
    return placement


@pytest.fixture
def context(
    playwright: Playwright, tmp_path: Path, live_server: LiveServer, admin_user: User
) -> Iterator[BrowserContext]:
    with qol_browser(playwright, tmp_path, live_server, admin_user, all_sites=True) as context:
        context.route(
            "https://**/*",
            lambda route: route.fulfill(content_type="text/html; charset=utf-8", body=PAGE),
        )
        yield context


@pytest.fixture
def look(context: BrowserContext) -> Iterator[Callable[[Page], Page]]:
    """Панель и её взгляд на страницу; ошибка в скриптах панели роняет проверку."""
    panel = context.new_page()
    errors: list[str] = []
    panel.on("pageerror", lambda error: errors.append(str(error)))
    panel.goto(qol_worker(context).url.replace("background.js", "panel.html"))

    def at(page: Page) -> Page:
        page.bring_to_front()
        panel.evaluate("refresh()")
        return panel

    yield at
    assert not errors, errors


def test_article_is_checked_from_unsaved_placement(
    context: BrowserContext,
    look: Callable[[Page], Page],
    live_server: LiveServer,
    placement: Placement,
) -> None:
    """Адрес статьи вписан, но не сохранён — панель уже проверяет ссылку."""
    page = context.new_page()
    page.goto(f"{live_server.url}/admin/placements/placement/{placement.pk}/change/")
    page.locator("input[name=article_url]").fill(ARTICLE)
    result = look(page).locator("#result")
    result.locator("button", has_text="Проверить размещение").click()
    expect(result).to_contain_text("Ссылка в порядке")
    expect(result).to_contain_text("Анкор «transformar heic em jpg» верный")
    expect(result).to_contain_text("Наша ссылка dofollow")
    expect(result).to_contain_text("Сейчас «Заявка отправлена»")


def test_unknown_article_takes_anchor_from_system(
    context: BrowserContext,
    look: Callable[[Page], Page],
    live_server: LiveServer,
    placement: Placement,
) -> None:
    """Незнакомую страницу читаем только по кнопке, заказанный анкор — из системы."""
    PlacementLink.objects.filter(placement=placement).update(anchor="heic em jpg")
    context.new_page().goto(f"{live_server.url}/admin/sites/productsitelatest/")
    page = context.new_page()
    page.goto(ARTICLE)
    result = look(page).locator("#result")
    expect(result).not_to_contain_text("dofollow")
    result.locator("button", has_text="Проверить статью").click()
    expect(result).to_contain_text("Анкор «transformar heic em jpg», заказан «heic em jpg»")
    expect(result).to_contain_text("SEO-система: Заявка отправлена")


def _bill(context: BrowserContext, **parts: str) -> Page:
    body = BILL.format(**parts)
    context.route(
        "https://www.paypal.com/invoice/**",
        lambda route: route.fulfill(content_type="text/html; charset=utf-8", body=body),
    )
    page = context.new_page()
    page.goto("https://www.paypal.com/invoice/p/#TEST")
    return page


def test_paid_invoice_asks_nothing(context: BrowserContext, look: Callable[[Page], Page]) -> None:
    """К оплате ноль, в истории вся сумма — вопросов нет, статьи и цены видны."""
    page = _bill(context, due="0,00&nbsp;$", badge="Оплачено", history=HISTORY.format(sum="520,00"))
    result = look(page).locator("#result")
    result.locator("button", has_text="Проверить счёт").click()
    expect(result).to_contain_text("Счёт оплачен 14/12/2026")
    expect(result).to_contain_text("Скопировать ссылки: 2")
    expect(result).to_contain_text("380")
    expect(result).not_to_contain_text("вопрос")
    expect(result.locator("input[type=checkbox]")).to_have_count(0)


def test_partly_paid_invoice_is_still_checked(
    context: BrowserContext, look: Callable[[Page], Page]
) -> None:
    """Оплачена часть — проверяем как обычно; цены берутся из блока над адресом."""
    page = _bill(
        context,
        due="220,00&nbsp;$",
        badge="Частично оплачено",
        history=HISTORY.format(sum="300,00"),
    )
    result = look(page).locator("#result")
    result.locator("button", has_text="Проверить счёт").click()
    expect(result).to_contain_text("Статьи 520\u00a0$ = 520\u00a0$")
    expect(result).to_contain_text("Весь счёт")
    expect(result).not_to_contain_text("Счёт оплачен")
    expect(result).not_to_contain_text("не вижу суммы")
