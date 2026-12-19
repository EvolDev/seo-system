"""«Выгрузить ▾» у «Анкоров» и «Безанкоров»: колонки таблицы, фильтры, память галочек."""

import csv
import datetime as dt
import io
from decimal import Decimal
from typing import Any

import pytest
from django.contrib.auth.models import User
from django.test import Client
from django.urls import reverse
from openpyxl import load_workbook

from apps.keywords.models import AnchorList, AnchorType, Keyword, KeywordPosition
from apps.sites.models import Product
from apps.workspace.products import choose_product

pytestmark = pytest.mark.django_db

PAGE = reverse("admin:keywords_keywordcoverage_changelist")
NAKED_PAGE = reverse("admin:keywords_nakedcoverage_changelist")


def _url(name: str, fmt: str) -> str:
    return reverse(f"admin:keywords_{name}_export", args=[fmt])


@pytest.fixture
def product(admin_user: User) -> Product:
    product = Product.objects.create(name="Convertio", domain="convertio.co")
    choose_product(admin_user, product)
    us = AnchorList.objects.create(product=product, country="us")
    mp3 = Keyword.objects.create(
        product=product,
        anchor_list=us,
        keyword="mp4 to mp3",
        target_url="https://convertio.co/mp4-mp3/",
        tool="Audio",
        page_type="Tool",
        volume=1200,
        global_volume=5000,
    )
    Keyword.objects.create(
        product=product,
        anchor_list=us,
        keyword="wav to mp3",
        target_url="https://convertio.co/wav-mp3/",
        tool="Audio",
        is_active=False,
    )
    Keyword.objects.create(
        product=product,
        anchor_list=us,
        keyword="pdf to word",
        target_url="https://convertio.co/pdf-doc/",
        tool="Document",
    )
    KeywordPosition.objects.create(
        keyword=mp3, country="US", position=7, checked_at=dt.date(2026, 12, 1)
    )
    Keyword.objects.create(
        product=product,
        keyword="Convertio",
        target_url="https://convertio.co/",
        anchor_type=AnchorType.BRANDED,
        language="en",
        share=Decimal(60),
    )
    Keyword.objects.create(
        product=product,
        keyword="hier",
        target_url="https://convertio.co/de/",
        anchor_type=AnchorType.GENERIC,
        language="de",
    )
    return product


def _xlsx(response: Any, sheet: str) -> list[list[Any]]:
    assert response.status_code == 200, response.content[:300]
    book = load_workbook(io.BytesIO(response.content))
    return [list(row) for row in book[sheet].iter_rows(values_only=True)]


def test_anchors_like_the_table_with_filters(admin_client: Client, product: Product) -> None:
    response = admin_client.get(
        _url("keywordcoverage", "xlsx"),
        {"product": str(product.pk), "tool": "Audio", "activity": "all"},
    )
    rows = _xlsx(response, "Анкоры")
    assert rows[0] == [
        "Анкор", "Активность", "URL", "Volume", "Global", "Placed", "Waiting",
        "Pos 01.12", "Tool", "Page type", "Вид",
    ]  # fmt: skip
    by_anchor = {row[0]: row for row in rows[1:]}
    assert set(by_anchor) == {"mp4 to mp3", "wav to mp3"}  # фильтры — как на экране
    assert by_anchor["mp4 to mp3"] == [
        "mp4 to mp3", "Активен", "https://convertio.co/mp4-mp3/", 1200, 5000, 0, 0,
        7, "Audio", "Tool", None,
    ]  # fmt: skip
    assert by_anchor["wav to mp3"][1] == "Неактивен"
    # Без фильтра активности — как экран: только активные.
    default = _xlsx(
        admin_client.get(_url("keywordcoverage", "xlsx"), {"product": str(product.pk)}), "Анкоры"
    )
    assert "wav to mp3" not in {row[0] for row in default}


def test_chosen_columns_and_csv_are_remembered(admin_client: Client, product: Product) -> None:
    url = _url("keywordcoverage", "csv") + f"?product={product.pk}"
    response = admin_client.post(url, {"columns": ["anchor", "positions"], "select_across": "1"})
    assert response.status_code == 200
    assert response["Content-Type"].startswith("text/csv")
    text = response.content.decode("utf-8-sig")
    lines = list(csv.reader(io.StringIO(text), delimiter=";"))
    assert lines[0] == ["Анкор", "Pos 01.12"]
    assert ["mp4 to mp3", "7"] in lines
    # Без снятых галочек окно в следующий раз откроется с тем же выбором.
    off = set(admin_client.session["seo_export_off"]["keywords_keywordcoverage"])
    assert {"url", "volume", "placed"} <= off and "anchor" not in off
    page = admin_client.get(PAGE, {"product": str(product.pk)}).content.decode()
    assert 'value="positions" checked' in page and 'value="url" checked' not in page
    again = admin_client.get(_url("keywordcoverage", "xlsx"), {"product": str(product.pk)})
    assert _xlsx(again, "Анкоры")[0] == ["Анкор", "Pos 01.12"]


def test_transfer_excel_stays(admin_client: Client, product: Product) -> None:
    page = admin_client.get(PAGE, {"product": str(product.pk)}).content.decode()
    assert reverse("admin:keywords_keywordcoverage_transfer") in page
    assert "Выгрузить ▾" in page


def test_naked_all_languages(admin_client: Client, product: Product) -> None:
    response = admin_client.get(
        _url("nakedcoverage", "xlsx"), {"product": str(product.pk), "lang": "all"}
    )
    rows = _xlsx(response, "Безанкоры")
    assert rows[0] == [
        "Анкор", "Активность", "Язык", "Вид", "URL", "Цель, %", "Placed", "Waiting", "Факт, %",
    ]  # fmt: skip
    by_anchor = {row[0]: row for row in rows[1:]}
    assert set(by_anchor) == {"Convertio", "hier"}  # ключи списков — не безанкоры
    assert by_anchor["Convertio"][2:6] == ["Английский", "Бренд", "https://convertio.co/", 60]


def test_naked_one_language_has_no_language_column(admin_client: Client, product: Product) -> None:
    page = admin_client.get(NAKED_PAGE, {"product": str(product.pk), "lang": "de"}).content.decode()
    assert "Выгрузить ▾" in page
    response = admin_client.get(
        _url("nakedcoverage", "xlsx"), {"product": str(product.pk), "lang": "de"}
    )
    rows = _xlsx(response, "Безанкоры")
    assert "Язык" not in rows[0]
    assert [row[0] for row in rows[1:]] == ["hier"]
