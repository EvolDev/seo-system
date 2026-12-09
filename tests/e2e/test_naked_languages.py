"""«Без анкора» в ссылке размещения (ADR-086) в браузере — seo/anchors.js.

Вид «Без анкора» открывает поле «Язык» с языком списка размещения; в «Анкоре» —
безанкоры выбранного языка из любого списка, адрес подставляется сам. Сменили
язык — чужой безанкор, текст и адрес очищаются. Вернули «По тексту» — поля
«Язык» не видно, безанкоров других языков в поиске нет.
Страница «Безанкоры»: выбор языка, строка языка открывает язык, строка
безанкора — его ссылки на месте списка, «← Назад» возвращает список.
Серверную часть проверяет tests/test_naked_languages.py.
"""

import pytest
from django.contrib.auth.models import User
from playwright.sync_api import Page, expect
from pytest_django.live_server_helper import LiveServer

from apps.keywords.models import AnchorList, AnchorType, Keyword
from apps.placements.models import Placement, PlacementLink, PlacementStatus
from apps.sites.models import Product, Site
from apps.workspace.products import choose_product

pytestmark = [pytest.mark.e2e, pytest.mark.django_db(transaction=True, serialized_rollback=True)]

HOME = "https://convertio.co/"
DE = "https://convertio.co/de/"


@pytest.fixture
def placement(admin_user: User) -> Placement:
    product, _ = Product.objects.get_or_create(
        name="Convertio", defaults={"domain": "convertio.co"}
    )
    choose_product(admin_user, product)
    us = AnchorList.objects.create(product=product, country="us")
    for text, url, kind, language in (
        ("mp4 to mp3", "https://convertio.co/mp4-mp3/", AnchorType.EXACT, None),
        ("Convertio", HOME, AnchorType.BRANDED, "en"),
        ("Convertio", DE, AnchorType.BRANDED, "de"),
        ("hier", DE, AnchorType.GENERIC, "de"),
    ):
        Keyword.objects.create(
            anchor_list=us,
            keyword=text,
            target_url=url,
            anchor_type=kind,
            language=language,
            page_type="Главная",
        )
    return Placement.objects.create(
        site=Site.objects.create(domain="vecernji.hr"), product=product, anchor_list=us
    )


def test_naked_language_then_anchor(
    admin_page: Page, live_server: LiveServer, placement: Placement
) -> None:
    page = admin_page
    page.goto(f"{live_server.url}/admin/placements/placement/{placement.pk}/change/")
    page.locator(".inline-group .add-row a").click()
    row = page.locator("#links-0")
    kind = row.locator("select[data-anchor-kind]")
    language = row.locator("select[data-anchor-language]")
    expect(row.locator(".form-row.field-language")).to_be_hidden()

    # «По тексту»: немецких безанкоров в поиске нет.
    picker = row.locator(".seo-picker-input")
    picker.fill("hier")
    expect(row.locator(".seo-picker-list")).to_contain_text("Такого анкора нет")
    picker.press("Escape")

    kind.select_option("naked")
    expect(row.locator(".form-row.field-language")).to_be_visible()
    expect(language).to_have_value("en")  # язык списка «США»
    picker.click()
    names = row.locator(".seo-picker-list li[data-index] .seo-picker-name")
    expect(names).to_have_text(["Convertio"])
    names.first.click()
    expect(row.locator("input[data-anchor-url]")).to_have_value(HOME)

    # Другой язык — английский «Convertio» не подходит: поле, текст и адрес пусты.
    language.select_option("de")
    expect(picker).to_have_value("")
    expect(row.locator("input[data-anchor-url]")).to_have_value("")
    picker.click()
    expect(names).to_have_text(["Convertio", "hier"])
    row.locator(".seo-picker-list li[data-index]", has_text="hier").click()
    expect(row.locator("input[data-anchor-url]")).to_have_value(DE)
    expect(row.locator("input[data-anchor-text]")).to_have_value("hier")

    page.locator("input[name=_continue]").click()
    expect(page.locator(".messagelist, .seo-toast").first).to_be_visible()
    link = placement.links.get()
    assert (link.anchor, link.anchor_type, link.target_url) == ("hier", AnchorType.GENERIC, DE)

    # Открыли снова — «Без анкора», язык немецкий; «По тексту» прячет язык.
    row = page.locator("#links-0")
    expect(row.locator("select[data-anchor-kind]")).to_have_value("naked")
    expect(row.locator("select[data-anchor-language]")).to_have_value("de")
    row.locator("select[data-anchor-kind]").select_option("")
    expect(row.locator(".form-row.field-language")).to_be_hidden()


def test_naked_page_language_and_links(
    admin_page: Page, live_server: LiveServer, placement: Placement
) -> None:
    hier = Keyword.objects.get(keyword="hier")
    placement.status = PlacementStatus.PLACED
    placement.save(update_fields=["status"])
    PlacementLink.objects.create(
        placement=placement,
        keyword=hier,
        anchor="hier",
        anchor_type=AnchorType.GENERIC,
        target_url=DE,
    )
    page = admin_page
    page.goto(f"{live_server.url}/admin/keywords/nakedcoverage/?lang=all")
    languages = page.locator("[data-anchor-languages] tbody tr")
    expect(languages.first).to_contain_text("Немецкий")
    languages.first.locator("td").nth(1).click()
    expect(page).to_have_url(
        f"{live_server.url}/admin/keywords/nakedcoverage/?product={placement.product_id}&lang=de"
    )
    rows = page.locator("#result_list tbody tr")
    expect(rows).to_have_count(2)

    row = rows.filter(has_text="hier")
    # Щелчок по строке ничего не открывает — только число.
    row.locator("td.field-kind_cell").click()
    expect(page.locator("[data-anchor-links-pane]")).to_be_hidden()
    row.locator("td.field-placed_cell [data-anchor-links]").click()
    pane = page.locator("[data-anchor-links-pane]")
    expect(pane).to_be_visible()
    expect(pane).to_contain_text("vecernji.hr")
    expect(pane).to_contain_text("размещено 1")
    expect(pane).not_to_contain_text("ждут")
    expect(page.locator("#changelist")).to_be_hidden()

    pane.locator("[data-anchor-back]").click()
    expect(pane).to_be_hidden()
    expect(page.locator("#changelist")).to_be_visible()
    expect(rows).to_have_count(2)


def test_anchor_page_count_shows_links_with_kind(
    admin_page: Page, live_server: LiveServer, placement: Placement
) -> None:
    mp3 = Keyword.objects.get(keyword="mp4 to mp3")
    placement.status = PlacementStatus.ORDERED
    placement.save(update_fields=["status"])
    PlacementLink.objects.create(
        placement=placement,
        keyword=mp3,
        anchor="fast mp4 to mp3 tool",
        anchor_type=AnchorType.DILUTED,
        target_url=mp3.target_url,
    )
    page = admin_page
    page.goto(f"{live_server.url}/admin/keywords/keywordcoverage/")
    rows = page.locator("#result_list tbody tr")
    row = rows.filter(has_text="mp4 to mp3")
    expect(row).not_to_contain_text("Где стоят")
    # Число Waiting — кнопка: рука и плашка под мышью.
    count = row.locator("td.field-waiting_cell [data-anchor-links]")
    expect(count).to_have_text("1")
    expect(count).to_have_css("cursor", "pointer")
    before = count.evaluate("node => getComputedStyle(node).backgroundColor")
    count.hover()
    expect(count).not_to_have_css("background-color", before)
    count.click()
    pane = page.locator("[data-anchor-links-pane]")
    expect(pane).to_be_visible()
    expect(pane).to_contain_text("Разбавленный")
    expect(pane).to_contain_text("fast mp4 to mp3 tool")
    expect(pane).to_contain_text("ждут 1")
    expect(pane).not_to_contain_text("размещено")
    expect(page.locator("#changelist")).to_be_hidden()
    pane.locator("[data-anchor-back]").click()
    expect(pane).to_be_hidden()
    expect(page.locator("#changelist")).to_be_visible()
