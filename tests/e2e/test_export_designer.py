"""Реальный браузер: конструктор, сохранение, перетаскивание, импорт и оба файла."""

import csv
import datetime as dt
import io
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from openpyxl import Workbook, load_workbook
from playwright.sync_api import Page, expect
from pytest_django.live_server_helper import LiveServer

from apps.placements.models import Placement
from apps.sites.models import ExchangeRate, Product, Seller, Site

pytestmark = [pytest.mark.e2e, pytest.mark.django_db(transaction=True, serialized_rollback=True)]
URL = "/admin/placements/placement/export-designer/"


@pytest.fixture
def placements() -> None:
    product = Product.objects.create(name="Convertio", domain="convertio.co")
    for number in range(7):
        Placement.objects.create(
            site=Site.objects.create(domain=f"site{number}.com"),
            product=product,
            price_paid_cents=10000 + number,
        )


def _boxes(page: Page) -> tuple[Any, Any]:
    """Ручка первой строки и четвёртая строка списка колонок — с размерами.

    Ответ предпросмотра приходит с сервера и перерисовывает строки
    (`renderColumns`): в этот миг у строки нет размеров. С записью трассы
    (`make e2e`) браузер медленнее, и разовый замер падал примерно раз из
    четырёх (09.11.2026) — ждём, пока размеры есть у обеих.
    """
    rows = page.locator("#columns tr")
    for _ in range(50):
        handle = rows.first.locator(".drag-handle").bounding_box()
        target = rows.nth(3).bounding_box()
        if handle is not None and target is not None:
            return handle, target
        page.wait_for_timeout(100)
    raise AssertionError("строки списка колонок так и не получили размеров")


def test_constructor_profile_drag_and_files(
    admin_page: Page, live_server: LiveServer, placements: None, tmp_path: Path
) -> None:
    page = admin_page
    page.goto(live_server.url + URL)
    expect(page.locator("#server-status")).to_contain_text("Готово: 7 строк")
    expect(page.locator("#columns tr")).to_have_count(35)
    assert page.locator("#unlock-drag").count() == 0
    page.locator('[data-preset="anchors"]').click()
    expect(page.locator("#server-status")).to_contain_text("5 колонок")
    page.locator("#columns tr").first.locator('[data-action="header"]').fill("Донор")
    page.locator("#columns tr").first.locator('[data-action="header"]').press("Tab")
    page.locator("#presetname").fill("Мой отчёт")
    page.locator("#saveform button").click()
    expect(page.locator("#savedlist button")).to_contain_text("Мой отчёт")
    page.reload()
    page.locator("#savedlist button").click()
    expect(page.locator("#columns tr").first.locator('[data-action="header"]')).to_have_value(
        "Донор"
    )
    page.locator("#expand-columns").click()
    expect(page.locator("#columns-dialog")).to_be_visible()
    before = page.locator("#columns tr").evaluate_all("rs=>rs.map(r=>r.dataset.id)")
    handle, target = _boxes(page)
    page.mouse.move(handle["x"] + 8, handle["y"] + 8)
    page.mouse.down()
    page.mouse.move(handle["x"] + 8, target["y"] + target["height"] * 0.8, steps=18)
    page.mouse.up()
    expect(page.locator("#columns tr").first).not_to_have_attribute("data-id", before[0])
    page.locator("#expand-columns").click()
    expect(page.locator("#expand-columns")).to_have_attribute("aria-expanded", "false")
    page.locator("#tab-preview").click()
    expect(page.locator("#preview tbody tr")).to_have_count(5)
    with (
        page.expect_response(lambda r: "attachment" in r.headers.get("content-disposition", "")),
        page.expect_download() as info,
    ):
        page.locator("#download-xlsx").click()
    path = tmp_path / "export.xlsx"
    info.value.save_as(path)
    sheet = load_workbook(path).active
    assert sheet is not None and sheet.max_row == 8 and sheet.max_column == 5
    assert "Донор" in [cell.value for cell in sheet[1]]
    with (
        page.expect_response(lambda r: "attachment" in r.headers.get("content-disposition", "")),
        page.expect_download() as info,
    ):
        page.locator("#download").click()
    path = tmp_path / "export.csv"
    info.value.save_as(path)
    rows = list(csv.reader(io.StringIO(path.read_text(encoding="utf-8-sig")), delimiter=";"))
    assert len(rows) == 8 and len(rows[0]) == 5


def test_import_columns_and_create_profile(
    admin_page: Page, live_server: LiveServer, placements: None, tmp_path: Path
) -> None:
    page = admin_page
    page.goto(live_server.url + URL)
    page.locator("#new-profile").click()
    expect(page.locator("#columns tr")).to_have_count(0)
    sample = tmp_path / "sample.csv"
    sample.write_text(",Месяц\nmissing.com,Oct-26\n")
    page.locator("#samplefile").set_input_files(sample)
    page.locator("#importform button[type=submit]").click()
    expect(page.locator("#server-status")).to_contain_text("Готово: 7 строк, 2 колонок")
    page.locator("#addcol").click()
    expect(page.locator("#columns tr")).to_have_count(3)
    page.get_by_role("button", name="Удалить колонку B", exact=True).click()
    expect(page.locator("#columns tr")).to_have_count(2)
    page.locator("#saveform button").click()
    expect(page.locator("#savedlist button")).to_contain_text("sample")
    page.reload()
    page.locator("#savedlist button").click()
    expect(page.locator("#columns tr").last.locator('[data-action="header"]')).to_have_value(
        "Моя колонка"
    )
    with page.expect_download() as download:
        page.locator("#download-xlsx").click()
    path = tmp_path / "designer.xlsx"
    download.value.save_as(path)
    sheet = load_workbook(path).active
    assert sheet is not None and sheet.max_row == 8
    assert {sheet.cell(i, 1).value for i in range(2, 9)} == {f"site{i}.com" for i in range(7)}


def test_import_can_be_undone_with_profile_and_csv_format(
    admin_page: Page, live_server: LiveServer, placements: None, tmp_path: Path
) -> None:
    page = admin_page
    page.goto(live_server.url + URL)
    expect(page.locator("#server-status")).to_contain_text("Готово")
    page.locator("#presetname").fill("Existing")
    page.locator("#saveform button").click()
    expect(page.locator("#replace-profile")).to_be_visible()
    sample = tmp_path / "columns.csv"
    sample.write_text("Домен,Месяц\n")
    page.locator("#samplefile").set_input_files(sample)
    page.locator("#importform button[type=submit]").click()
    expect(page.locator("#columns tr")).to_have_count(2)
    page.locator("#tab-preview").click()
    expect(page.locator("#csv-separator")).to_have_value(",")
    page.locator("#undo-import").click()
    expect(page.locator("#csv-separator")).to_have_value(";")
    page.locator("#tab-columns").click()
    expect(page.locator("#columns tr")).to_have_count(35)
    expect(page.locator("#presetname")).to_have_value("Existing")
    expect(page.locator("#replace-profile")).to_be_visible()
    expect(page.locator("#undo-import")).to_be_hidden()
    with page.expect_download() as info:
        page.locator("#download").click()
    path = tmp_path / "restored.csv"
    info.value.save_as(path)
    rows = list(csv.reader(io.StringIO(path.read_text(encoding="utf-8-sig")), delimiter=";"))
    assert len(rows) == 8 and len(rows[0]) == 35


def test_selected_rows_from_list(
    admin_page: Page, live_server: LiveServer, placements: None
) -> None:
    page = admin_page
    page.goto(live_server.url + "/admin/placements/placement/")
    page.locator("#result_list input.action-select").nth(0).check()
    page.locator("#result_list input.action-select").nth(2).check()
    page.locator("[data-designer-open] button").click()
    expect(page.locator("#server-status")).to_contain_text("Готово: 2 строк")


def test_constructor_admin_palettes_and_soft_navigation(
    admin_page: Page, live_server: LiveServer, placements: None
) -> None:
    page = admin_page
    page.goto(live_server.url + URL)
    expect(page.locator("#server-status")).to_contain_text("Готово: 7 строк")
    expect(page.locator("#header")).to_be_visible()
    expect(page.locator("#nav-sidebar")).to_be_visible()
    colors = set()
    for palette in ("apple-light", "google-dark", "emerald", "ahrefs"):
        page.locator("#palette-switch summary").click()
        page.locator(f'#palette-switch button[data-palette="{palette}"]').click()
        expect(page.locator("html")).to_have_attribute("data-palette", palette)
        page.mouse.move(500, 120)
        page.wait_for_timeout(200)  # Штатный переход цветов кнопок длится 150 мс.
        colors.add(
            page.locator("#download-xlsx").evaluate("e=>getComputedStyle(e).backgroundColor")
        )
        body = page.locator("body").evaluate("e=>getComputedStyle(e).backgroundColor")
        assert page.locator("#search").evaluate("e=>getComputedStyle(e).backgroundColor") == body
        page.locator("#expand-columns").click()
        expect(page.locator("#columns-dialog")).to_be_visible()
        assert (
            page.locator("#columns-dialog").evaluate("e=>getComputedStyle(e).backgroundColor")
            == body
        )
        page.locator("#expand-columns").click()
    assert len(colors) == 4
    page.evaluate("window.__exportSameDocument = true")
    for _ in range(2):
        page.locator(".designer-back a").click()
        expect(page.locator("#result_list")).to_be_visible()
        page.evaluate("url=>window.seoNav.visit(url)", live_server.url + URL)
        expect(page.locator("#server-status")).to_contain_text("Готово: 7 строк")
        page.locator("#expand-columns").click()
        expect(page.locator("#columns-dialog")).to_be_visible()
        page.locator("#expand-columns").click()
        assert page.evaluate("window.__exportSameDocument === true")


def test_currency_choice_converts_and_is_remembered(
    admin_page: Page, live_server: LiveServer
) -> None:
    """Два выбора валюты: пересчёт в предпросмотре, выбор — после перезагрузки."""
    product = Product.objects.create(name="Convertio", domain="convertio.co")
    Placement.objects.create(
        site=Site.objects.create(domain="dollar.com"),
        product=product,
        price_paid_cents=10000,
        currency="USD",
    )
    ExchangeRate.objects.create(
        currency="USD", rate_date=dt.date(2026, 10, 16), rate=Decimal("1.25")
    )
    page = admin_page
    page.goto(live_server.url + URL)
    expect(page.locator("#server-status")).to_contain_text("Готово: 1 строк")
    expect(page.locator("#currency-from")).to_have_value("")
    expect(page.locator("#currency-to")).to_have_value("")
    paid = page.locator(
        "#columns tr", has=page.locator('[data-action="header"][value="Итог цена"]')
    )
    expect(paid.locator(".sample-value")).to_have_text("100.00")

    page.locator("#currency-to").select_option("EUR")
    expect(paid.locator(".sample-value")).to_have_text("80.00")
    expect(page.locator("#currencyhelp")).to_contain_text("в EUR")
    page.wait_for_timeout(1000)
    page.reload()
    expect(page.locator("#currency-to")).to_have_value("EUR")
    expect(paid.locator(".sample-value")).to_have_text("80.00")


def test_price_source_switch(admin_page: Page, live_server: LiveServer, offer: Any) -> None:
    """Чьи цены (ADR-083): новый шаблон — размещения, переключение — рабочая, запоминается."""
    site = Site.objects.create(domain="brasil247.com")
    offer(site, 32000, seller=Seller.objects.create(name="star5media"))
    morgan = Seller.objects.create(name="Morgan Hugh")
    Placement.objects.create(
        site=site,
        product=Product.objects.create(name="Convertio", domain="convertio.co"),
        seller=morgan,
        placement_type="guest_post",
        price=offer(site, 28000, seller=morgan, working=False),
    )
    page = admin_page
    page.goto(live_server.url + URL)
    expect(page.locator("#server-status")).to_contain_text("Готово: 1 строк")
    deal = page.locator('[name="price-source"][value="deal"]')
    working = page.locator('[name="price-source"][value="working"]')
    expect(deal).to_be_checked()
    price = page.locator(
        "#columns tr",
        has=page.locator('[data-action="header"][value="Цена размещения статья, EUR"]'),
    )
    expect(price.locator(".sample-value")).to_have_text("280.00")
    expect(price.locator(".field-description")).to_contain_text("через которое его взяли")

    working.check()
    expect(price.locator(".sample-value")).to_have_text("320.00")
    expect(page.locator("#pricehelp")).to_contain_text("рабочая цена площадки")
    expect(price.locator(".field-description")).to_contain_text("другого продавца")
    page.wait_for_timeout(1000)
    page.reload()
    expect(working).to_be_checked()
    expect(price.locator(".sample-value")).to_have_text("320.00")


def test_designer_forms_fit_and_work_at_different_widths(
    admin_page: Page, live_server: LiveServer, placements: None, tmp_path: Path
) -> None:
    page = admin_page
    page.goto(live_server.url + URL)
    expect(page.locator("#server-status")).to_contain_text("Готово")
    page.locator("#presetname").fill("Отчёт Convertio за ноябрь для команды линкбилдинга")
    page.locator("#saveform button").click()
    expect(page.locator("#saved-section")).to_be_visible()
    for width in (1920, 1440, 1024, 390):
        page.set_viewport_size({"width": width, "height": 1000})
        for palette in ("google-dark", "apple-light"):
            page.evaluate("p=>document.documentElement.dataset.palette=p", palette)
            # Поля и действия формы полностью помещаются в своей карточке.
            for selector in (".card", "aside"):
                for container in page.locator("#seo-export-designer " + selector).all():
                    assert container.evaluate(
                        """e => [...e.querySelectorAll('input, select, button')].filter(
                            n => n.getBoundingClientRect().width > 0
                        ).every(n => {
                            const field=n.getBoundingClientRect(), card=e.getBoundingClientRect();
                            return field.left >= card.left && field.right <= card.right;
                        })"""
                    )
            page.screenshot(path=str(tmp_path / f"designer-{width}-{palette}.png"))
            page.locator("#seo-export-designer .scope").screenshot(
                path=str(tmp_path / f"forms-{width}-{palette}.png")
            )
    page.set_viewport_size({"width": 1440, "height": 1000})
    page.get_by_text("Рабочая цена площадки", exact=True).click()
    expect(page.locator("[name=price-source][value=working]")).to_be_checked()
    page.get_by_label("Исходная валюта", exact=True).select_option("EUR")
    expect(page.locator("#currencyhelp")).to_contain_text("EUR")
    page.get_by_label("Заголовки в строке", exact=True).fill("2")
    expect(page.locator("#header-row")).to_be_focused()

    # После чтения XLSX подпись и выбор листа появляются вместе.
    workbook = Workbook()
    first = workbook.active
    assert first is not None
    first.append(["Отчёт"])
    first.append(["Домен"])
    second = workbook.create_sheet("Размещения")
    second.append(["Отчёт"])
    second.append(["URL статьи"])
    sample = tmp_path / "two-sheets.xlsx"
    workbook.save(sample)
    page.get_by_label("Образец CSV / XLSX").set_input_files(sample)
    page.get_by_role("button", name="Прочитать образец").click()
    page.get_by_label("Лист книги").select_option(label="Размещения")
    page.get_by_role("button", name="Прочитать образец").click()
    expect(page.locator('#columns [data-action="header"]')).to_have_value("URL статьи")
    page.get_by_role("button", name="+ Создать новый шаблон", exact=True).click()
    expect(page.get_by_label("Лист книги")).to_be_hidden()
