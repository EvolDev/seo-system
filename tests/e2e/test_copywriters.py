"""Копирайтер в размещении в браузере (ADR-072): выбор подставляет ставку в пустую цену,
вписанную руками цену не трогает. Статья в «Заплачено» (ADR-088): пустое «Заплачено» —
публикация + статья."""

import pytest
from playwright.sync_api import Page, expect
from pytest_django.live_server_helper import LiveServer

from apps.content.models import Copywriter
from apps.placements.models import Placement, PlacementStatus
from apps.sites.models import Product, Seller, Site, SitePrice

pytestmark = [pytest.mark.e2e, pytest.mark.django_db(transaction=True, serialized_rollback=True)]


@pytest.fixture
def placement() -> Placement:
    Copywriter.objects.create(name="Anna", rate_cents=4000)
    Copywriter.objects.create(name="Igor", rate_cents=3550, currency="USD")
    return Placement.objects.create(
        site=Site.objects.create(domain="writing.com"),
        product=Product.objects.create(name="Convertio", domain="convertio.co"),
        status=PlacementStatus.WRITING,
    )


def test_rate_follows_choice(
    admin_page: Page, live_server: LiveServer, placement: Placement
) -> None:
    page = admin_page
    page.goto(f"{live_server.url}/admin/placements/placement/{placement.pk}/change/")
    select = page.locator("select[name=copywriter]")
    price = page.locator("input[name=copywriter_cents]")
    currency = page.locator("select[name=copywriter_currency]")
    select.select_option(label="Anna")
    expect(price).to_have_value("40")
    expect(currency).to_have_value("EUR")
    # Подставленная ставка сменяется ставкой другого копирайтера.
    select.select_option(label="Igor")
    expect(price).to_have_value("35,50")
    expect(currency).to_have_value("USD")
    # Вписанную руками цену выбор не трогает.
    price.fill("70")
    select.select_option(label="Anna")
    expect(price).to_have_value("70")


def test_paid_follows_copywriter(admin_page: Page, live_server: LiveServer) -> None:
    Copywriter.objects.create(name="Keterina Patra", rate_cents=3000, currency="USD")
    Copywriter.objects.create(name="Lilit Linda", rate_cents=3500, in_paid=False)
    site = Site.objects.create(domain="usatoday.com")
    seller = Seller.objects.create(name="keterinapatra")
    price = SitePrice.objects.create(
        site=site, seller=seller, placement_cents=23000, currency="USD"
    )
    placement = Placement.objects.create(
        site=site,
        product=Product.objects.create(name="Convertio", domain="convertio.co"),
        status=PlacementStatus.ORDERED,
        seller=seller,
        price=price,
    )
    page = admin_page
    page.goto(f"{live_server.url}/admin/placements/placement/{placement.pk}/change/")
    select = page.locator("select[name=copywriter]")
    paid = page.locator("input[name=price_paid_cents]")
    currency = page.locator("select[name=currency]")
    select.select_option(label="Keterina Patra")
    expect(paid).to_have_value("260")
    expect(currency).to_have_value("USD")
    # Цену статьи поправили — сумма за ней.
    page.locator("input[name=copywriter_cents]").fill("35,50")
    page.locator("input[name=copywriter_cents]").dispatch_event("change")
    expect(paid).to_have_value("265,50")
    # Копирайтер отдельно — подставленное «Заплачено» уходит, вписанное руками — нет.
    page.locator("input[name=copywriter_cents]").fill("")
    select.select_option(label="Lilit Linda")
    expect(paid).to_have_value("")
    paid.fill("240")
    select.select_option(label="Keterina Patra")
    expect(paid).to_have_value("240")
