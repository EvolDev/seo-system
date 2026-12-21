"""Страны площадки в карточке (ADR-082, ADR-089): выбор нескольких по ✎, «Сохранить»."""

import pytest
from playwright.sync_api import FilePayload, Page, expect
from pytest_django.live_server_helper import LiveServer

from apps.sites.models import Product, Site

pytestmark = [pytest.mark.e2e, pytest.mark.django_db(transaction=True, serialized_rollback=True)]


@pytest.mark.parametrize("panel", [True, False])
def test_card_countries(admin_page: Page, live_server: LiveServer, panel: bool) -> None:
    Product.objects.get_or_create(domain="convertio.co", defaults={"name": "Convertio"})
    site = Site.objects.create(domain="noticias.example", countries=["do"])
    page = admin_page
    if panel:
        page.goto(f"{live_server.url}/admin/sites/productsitelatest/?list=all")
        page.locator("#result_list a[data-panel]", has_text=site.domain).first.click()
        expect(page.locator(".seo-panel [data-site-card]")).to_be_visible()
    else:
        page.goto(f"{live_server.url}/admin/sites/site/{site.pk}/card/")
    tile = page.locator("[data-site-card] .seo-card-country")
    expect(tile).to_contain_text("Доминиканская Республика")
    # Длинное название обрезается, ✎ — на виду; список стран подгружается по нему.
    edit = tile.locator("[data-country-edit]").bounding_box()
    box = tile.bounding_box()
    assert edit is not None and box is not None
    assert edit["x"] + edit["width"] <= box["x"] + box["width"], (edit, box)
    tile.locator("[data-country-edit]").click()
    expect(tile.locator(".seo-country-input")).to_be_focused()
    expect(tile.locator(".seo-country-chip")).to_have_count(1)
    # Две страны подряд — список не закрывается.
    tile.locator(".seo-country-input").fill("brazil")
    tile.locator(".seo-country-list li", has_text="Бразилия").click()
    tile.locator(".seo-country-input").fill("kaz")
    tile.locator(".seo-country-list li", has_text="Казахстан").click()
    expect(tile.locator(".seo-country-chip")).to_have_count(3)
    # Доминиканскую убрали крестиком.
    tile.locator(".seo-country-chip", has_text="Доминиканская").locator("button").click()
    expect(tile.locator(".seo-country-chip")).to_have_count(2)
    page.screenshot(path=f"/app/test-results/site-country/open-{panel}.png")
    with page.expect_response(lambda response: "/card/country/" in response.url):
        tile.get_by_role("button", name="Сохранить").click()

    tile = page.locator("[data-site-card] .seo-card-country")
    # Несколько стран — кодами, названия — в подсказке.
    expect(tile).to_contain_text("BR, KZ")
    expect(tile.locator(".seo-card-country-name")).to_have_attribute("title", "Бразилия, Казахстан")
    expect(tile.locator(".seo-country-input")).to_have_count(0)
    site.refresh_from_db()
    assert site.countries == ["br", "kz"]
    page.screenshot(path=f"/app/test-results/site-country/saved-{panel}.png")


def test_cancel_keeps_countries(admin_page: Page, live_server: LiveServer) -> None:
    Product.objects.get_or_create(domain="convertio.co", defaults={"name": "Convertio"})
    site = Site.objects.create(domain="cancel.example", countries=["us"])
    page = admin_page
    page.goto(f"{live_server.url}/admin/sites/site/{site.pk}/card/")
    tile = page.locator("[data-site-card] .seo-card-country")
    tile.locator("[data-country-edit]").click()
    tile.locator(".seo-country-chip button").click()
    tile.get_by_role("button", name="Отмена").click()
    expect(tile).to_contain_text("США")
    expect(tile.locator(".seo-country-input")).to_have_count(0)
    site.refresh_from_db()
    assert site.countries == ["us"]


def test_upload_guesses_country_from_file_name(admin_page: Page, live_server: LiveServer) -> None:
    page = admin_page
    page.goto(f"{live_server.url}/admin/sites/upload/add/")
    page.locator("input[name=kind][value=collaborator_catalog]").check()
    row = page.locator(".form-row", has=page.locator("#id_site_countries"))
    expect(row).to_be_visible()
    page.locator("input[type=file]").set_input_files(
        files=FilePayload(
            name="collaborator.pro-21 December 2026 14_40_KZ.csv",
            mimeType="text/csv",
            buffer=b"Domain\n",
        )
    )
    expect(row.locator(".seo-country-chip")).to_have_text("Казахстан · KZ×")
