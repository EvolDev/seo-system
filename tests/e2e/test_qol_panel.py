"""Боковая панель «QoL плагина» (ADR-090): статья до «Размещено», счёт PayPal, настройки.

Панель открыта обычной вкладкой — боковую Playwright не видит. «Открытой страницей»
для неё служит та, что на экране: выводим её вперёд и просим панель посмотреть.
"""

import json
from collections.abc import Callable, Iterator, Sequence
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path

import pytest
from django.contrib.auth.models import User
from openpyxl import Workbook
from playwright.sync_api import BrowserContext, Page, Playwright, Route, expect
from pytest_django.live_server_helper import LiveServer

from apps.placements.models import Placement, PlacementLink
from apps.sites.models import Product, Seller, Site, WorkStatus
from apps.workspace.products import choose_product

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


# --- Настройки: откуда панель берёт данные ------------------------------------

SHEETS = "https://docs.google.com/spreadsheets/d/"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
# «Линкбилдинг» коллеги: «Source» вместо «Источник», «Traffic» вместо «Organic / Traffic».
COLLEAGUE = [
    "Target",
    "Person",
    "Source",
    "URL статьи",
    "Индексация",
    "наличие ссылки",
    "Статус",
    "Дата размещения",
    "Месяц",
    "Комментарий",
    "Анкор1",
    "Ссылка1",
    "Анкор2",
    "Ссылка2",
    "Приложение",
    "Traffic",
    "Итог цена",
]
type Rows = Sequence[Sequence[object]]
VENDOR = ["Site URL", "Status", "Anchor text", "Target link", "Live link", "Price EUR"]
CLIDEO = "https://clideo.com/video-editor"


def _colleague(site: str, article: str = "", *, placed: bool = False) -> list[object]:
    # Дата в таблице — число дней: 09.12.2026 и «Dec-26», то есть 26.12.2026.
    days = [46365, 46382] if placed else ["", ""]
    state = ["да", "да", "Размещено"] if placed else ["", "", ""]
    links = ["", "video editor", CLIDEO, "", "", "", 9000, 100]
    return [site, "Evgeniy", "Raba", article, *state, *days, *links]


def _xlsx(**sheets: Rows) -> bytes:
    book = Workbook()
    book.remove(book["Sheet"])
    for name, rows in sheets.items():
        sheet = book.create_sheet(name)
        for row in rows:
            sheet.append(row)
    file = BytesIO()
    book.save(file)
    return file.getvalue()


@pytest.fixture
def google(context: BrowserContext) -> Callable[..., list[str]]:
    """Подменяет Google: имя таблицы в адресе → файл. Возвращает список скачанных."""
    asked: list[str] = []

    def serve(**files: bytes) -> list[str]:
        def answer(route: Route) -> None:
            name = route.request.url.split("/d/")[1].split("/")[0]
            if "/export?" not in route.request.url:
                title = f"<title>{name} - Google Sheets</title>"
                return route.fulfill(content_type="text/html; charset=utf-8", body=title)
            asked.append(name)
            return route.fulfill(content_type=XLSX, body=files[name])

        context.route(f"{SHEETS}**", answer)
        return asked

    return serve


def _open(context: BrowserContext, name: str) -> Page:
    page = context.new_page()
    page.goto(f"{SHEETS}{name}/edit#gid=0")
    return page


@pytest.fixture
def clideo(admin_user: User) -> Product:
    """Две размещённые статьи Clideo — рабочего продукта; у Convertio — своя."""
    product, _ = Product.objects.get_or_create(name="Clideo", defaults={"domain": "clideo.com"})
    other, _ = Product.objects.get_or_create(name="Convertio", defaults={"domain": "convertio.co"})
    seller = Seller.objects.create(name="Raba")
    for own, domain in ((product, "one.example"), (product, "two.example"), (other, "x.example")):
        placement = Placement.objects.create(
            site=Site.objects.create(domain=domain, language="en"),
            product=own,
            seller=seller,
            status=WorkStatus.PLACED,
            article_url=f"https://{domain}/a",
            published_at=datetime(2026, 12, 9, 9, tzinfo=UTC),
            price_paid_cents=10000,
            currency="EUR",
        )
        PlacementLink.objects.create(
            placement=placement, link_index=1, anchor="video editor", target_url=CLIDEO
        )
    choose_product(admin_user, product)
    return product


def test_colleague_table_is_recognised_and_compared(
    context: BrowserContext,
    look: Callable[[Page], Page],
    live_server: LiveServer,
    google: Callable[..., list[str]],
    clideo: Product,
) -> None:
    """Другие названия колонок: лист найден сам, дописать предлагает в ту же строку."""
    rows: Rows = [
        COLLEAGUE,
        _colleague("one.example", "https://one.example/a", placed=True),
        _colleague("two.example"),
    ]
    google(evg=_xlsx(Счета=[["Дата", "Сумма"], ["09.12", 5]], Размещения=rows))
    panel = look(_open(context, "evg"))
    result = panel.locator("#result")
    expect(panel.locator("#needs")).to_contain_text("Не указаны рабочие таблицы")
    result.locator("button", has_text="Добавить таблицу").click()
    expect(panel.locator("#needs")).not_to_contain_text("рабочие таблицы")

    page = context.new_page()
    page.goto(f"{live_server.url}/admin/placements/placement/")
    look(page)
    result.locator("button", has_text="Сверить с «Линкбилдингом»").click()
    expect(result).to_contain_text("Сошлось: 1")
    expect(result.locator("details[data-group=missing]")).to_have_count(0)
    differ = result.locator("details[data-group=differ]")
    expect(differ).to_contain_text("two.example")
    expect(differ).to_contain_text("строка 3")
    expect(differ).to_contain_text("Адрес статьи: пусто, в системе https://two.example/a")
    # Готовая строка: домен, «Source» и «Месяц» стоят в своих колонках таблицы коллеги.
    line = panel.evaluate("placed.rows.find((row) => row.site === 'two.example').line")
    assert [line[COLLEAGUE.index(title)] for title in ("Target", "Source", "Месяц")] == [
        "two.example",
        "Raba",
        "Dec-26",
    ]


def test_product_switched_in_another_tab(
    context: BrowserContext,
    look: Callable[[Page], Page],
    live_server: LiveServer,
    google: Callable[..., list[str]],
    admin_user: User,
    clideo: Product,
) -> None:
    """Страница показывает прежний продукт, в системе уже другой: верим системе."""
    google(evg=_xlsx(Размещения=[COLLEAGUE, _colleague("one.example", "https://one.example/a")]))
    panel = look(_open(context, "evg"))
    result = panel.locator("#result")
    result.locator("button", has_text="Добавить таблицу").click()
    expect(result).to_contain_text("Открой в системе «Размещения»")
    page = context.new_page()
    page.goto(f"{live_server.url}/admin/placements/placement/")
    choose_product(admin_user, Product.objects.get(name="Convertio"))
    look(page)
    result.locator("button", has_text="Сверить с «Линкбилдингом»").click()
    needs = panel.locator("#needs")
    expect(needs).to_contain_text("Не указан «Линкбилдинг» Convertio")
    expect(needs).to_contain_text(
        "В системе уже выбран Convertio, а страница ещё показывает Clideo"
    )
    look(page)
    expect(needs).to_contain_text("Не указан «Линкбилдинг» Convertio")
    needs.locator("button", has_text="Обновить").click()
    expect(needs).not_to_contain_text("ещё показывает")
    expect(panel.locator("#project")).to_have_value("Convertio")


def test_project_is_chosen_once_at_the_top(
    context: BrowserContext,
    look: Callable[[Page], Page],
    live_server: LiveServer,
    clideo: Product,
) -> None:
    """Один выбор вверху: идёт за шапкой системы, меняется и здесь; настройки — только его."""
    page = context.new_page()
    page.goto(f"{live_server.url}/admin/placements/placement/")
    panel = look(page)
    project, needs = panel.locator("#project"), panel.locator("#needs")
    expect(project).to_have_value("Clideo")
    project.select_option("Convertio")
    expect(needs).to_contain_text("В системе выбран Clideo, а здесь Convertio")
    expect(panel.locator("#result")).to_contain_text("выбери его в шапке системы")
    panel.locator("#settings").click()
    expect(panel.locator("#result .source")).to_have_count(1)
    expect(panel.locator("#result")).to_contain_text("«Линкбилдинг» Convertio")
    panel.locator("#settings").click()
    needs.locator("button", has_text="Перейти на Clideo").click()
    expect(project).to_have_value("Clideo")
    expect(needs).not_to_contain_text("а здесь")

    # Система меняет продукт без перезагрузки страницы — панель это видит.
    page.bring_to_front()
    page.locator("select[name=working_product]").select_option(label="Convertio")
    page.wait_for_timeout(500)
    look(page)
    expect(project).to_have_value("Convertio")
    expect(needs).not_to_contain_text("ещё показывает")


def test_only_listed_tables_are_read(
    context: BrowserContext, look: Callable[[Page], Page], google: Callable[..., list[str]]
) -> None:
    """С «Авто» чужая таблица не скачивается, пока её не добавили; убрали — забыта."""
    vendor: Rows = [VENDOR, ["one.example", "Published", "video editor", CLIDEO, "", 100]]
    asked = google(raba=_xlsx(Placements=vendor), chuzhaya=_xlsx(Лист=[["Имя"], ["Иван"]]))
    raba, other = _open(context, "raba"), _open(context, "chuzhaya")
    panel = look(raba)
    panel.locator("#auto input").check()
    result = panel.locator("#result")
    expect(result.locator("button", has_text="Добавить таблицу")).to_be_visible()
    look(other)
    panel.wait_for_timeout(300)
    assert asked == []

    look(raba)
    result.locator("button", has_text="Добавить таблицу").click()
    expect(result.locator("details.status")).to_contain_text("Published")
    assert asked == ["raba"]
    look(other)
    result.locator("button", has_text="Добавить таблицу").click()
    expect(result).to_contain_text("Знакомых колонок не нашла")

    panel.locator("#settings").click()
    expect(result.locator(".row", has_text="raba")).to_contain_text("строк 1")
    result.locator(".row", has_text="raba").get_by_label("Убрать из настроек").click()
    expect(result).to_contain_text("Ни одной. Без них счёт сверить не с чем")
    left = panel.evaluate("chrome.storage.local.get(null).then((all) => Object.keys(all))")
    assert not [name for name in left if name.startswith("table:")]


def test_unknown_columns_are_shown_by_hand(
    context: BrowserContext, look: Callable[[Page], Page], google: Callable[..., list[str]]
) -> None:
    """Колонка названа незнакомо: человек показывает её один раз, таблица заново не качается."""
    names = {"Source": "Кто продал", "Статус": "Состояние", "Месяц": "Период"}
    head = [names.get(title, title) for title in COLLEAGUE]
    asked = google(odd=_xlsx(Размещения=[head, _colleague("one.example", placed=True)]))
    panel = look(_open(context, "odd"))
    result = panel.locator("#result")
    panel.locator("#settings").click()
    panel.locator("#project").select_option("Clideo")
    result.get_by_label("«Линкбилдинг»: таблица").select_option(label="odd")
    result.get_by_label("«Линкбилдинг»: лист").select_option(label="Размещения")
    expect(result).to_contain_text("Не вижу колонки «Источник», «Статус», «Месяц»")
    result.get_by_label("Колонка «Источник»").select_option(label="Кто продал")
    result.get_by_label("Колонка «Статус»").select_option(label="Состояние")
    # Без месяца сверять можно, без статуса — нет: у него такого выбора и нет.
    assert "Такой нет" not in result.get_by_label("Колонка «Статус»").inner_text()
    result.get_by_label("Колонка «Месяц»").select_option(label="Такой нет")
    expect(result).to_contain_text("строк 1")
    expect(result).not_to_contain_text("Не вижу")
    assert asked == ["odd"]

    panel.reload()
    look(context.pages[-1])
    panel.locator("#settings").click()
    expect(result).to_contain_text("строк 1")
    expect(result.get_by_label("Колонка «Статус»")).to_have_value("=Состояние")


def test_tables_of_previous_version_become_settings(
    context: BrowserContext, look: Callable[[Page], Page]
) -> None:
    """Обновили плагин: прочитанные раньше таблицы остались рабочими, качать не надо."""
    row = {"number": 2, "site": "one.example", "status": "Размещено", "source": "Raba"}
    link = {"slot": 1, "anchor": "video editor", "url": CLIDEO}
    head = {"sheet": "Размещения", "titles": ["", "Источник"], "letters": {"Источник": "B"}}
    book = {
        "title": "Линкбилдинг",
        "at": 1,
        "sheets": [],
        "book": [{**row, "cells": [], "live": "", "month": "", "links": [link]}],
        "head": {**head, "next": 3},
    }
    vendor = {"title": "Raba", "at": 1, "book": None, "sheets": [{"name": "P", "rows": []}]}
    end = "/export?format=xlsx"
    saved = {f"table:{SHEETS}old{end}": book, f"table:{SHEETS}raba{end}": vendor, "template": "7"}
    panel = look(context.pages[0])
    panel.evaluate(
        f"chrome.storage.local.clear().then(() => chrome.storage.local.set({json.dumps(saved)}))"
    )
    panel.reload()
    panel.locator("#settings").click()
    result = panel.locator("#result")
    expect(result.get_by_label("«Линкбилдинг»: лист")).to_have_value("Размещения")
    expect(result).to_contain_text("Таблицы продавцов 1")
    assert panel.evaluate("settings.books.Clideo.template") == "7"
