"""Безанкорка на языках сайта продукта (ADR-086): безанкор — продукта и языка, без
списка страны; «Без анкора» в ссылке, поиск по тексту, доли списка, рекомендации,
загрузка с колонкой «Язык», страница «Безанкоры» и окно «Новый безанкор».

Браузерную часть проверяет tests/e2e/test_naked_languages.py.
"""

import datetime as dt
from decimal import Decimal

import pytest
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.test import Client
from django.urls import reverse

from apps.keywords import matching
from apps.keywords.anchors import Anchor, Share, language_stats, overview, recommend
from apps.keywords.models import AnchorList, AnchorType, Keyword, NakedCoverage
from apps.placements.forms import KIND_CHOICES, PlacementLinkForm, naked_languages
from apps.placements.models import Placement, PlacementLink, PlacementStatus
from apps.sites.models import Product, Site, Upload, UploadKind, UploadStatus
from apps.sites.uploads import anchors as upload_anchors
from apps.sites.uploads import service
from apps.workspace.products import choose_product

pytestmark = pytest.mark.django_db

HOME = "https://convertio.co/"
DE = "https://convertio.co/de/"
FR = "https://convertio.co/fr/"
PT = "https://convertio.co/pt/"
MP3 = "https://convertio.co/mp4-mp3/"
PAGE = reverse("admin:keywords_keywordcoverage_changelist")
NAKED_PAGE = reverse("admin:keywords_nakedcoverage_changelist")


@pytest.fixture
def convertio() -> Product:
    return Product.objects.create(name="Convertio", domain="convertio.co")


@pytest.fixture
def us(convertio: Product) -> AnchorList:
    return AnchorList.objects.create(product=convertio, country="us")


@pytest.fixture
def br(convertio: Product, us: AnchorList) -> AnchorList:
    return AnchorList.objects.create(product=convertio, country="br")


def _anchor(
    anchor_list: AnchorList,
    text: str,
    url: str,
    kind: AnchorType,
    language: str | None = None,
    **extra: object,
) -> Keyword:
    """Ключ — в список; безанкор — продукту списка, без списка."""
    naked = kind in (AnchorType.BRANDED, AnchorType.URL, AnchorType.GENERIC)
    return Keyword.objects.create(
        product=anchor_list.product,
        anchor_list=None if naked else anchor_list,
        keyword=text,
        target_url=url,
        anchor_type=kind,
        language=language,
        **extra,
    )


@pytest.fixture
def naked(us: AnchorList, br: AnchorList) -> dict[str, Keyword]:
    """Безанкоры продукта на английском, немецком и португальском и ключ США."""
    return {
        "en_brand": _anchor(
            us, "Convertio", HOME, AnchorType.BRANDED, "en", page_type="Главная", share=Decimal(60)
        ),
        "de_brand": _anchor(us, "Convertio", DE, AnchorType.BRANDED, "de", page_type="Главная"),
        "de_here": _anchor(us, "hier", DE, AnchorType.GENERIC, "de", page_type="Главная"),
        "pt_brand": _anchor(br, "Convertio", PT, AnchorType.BRANDED, "pt", page_type="Главная"),
        "mp3": _anchor(us, "mp4 to mp3", MP3, AnchorType.EXACT, page_type="Video"),
    }


def _placement(
    convertio: Product, anchor_list: AnchorList, domain: str = "vecernji.hr"
) -> Placement:
    return Placement.objects.create(
        site=Site.objects.create(domain=domain),
        product=convertio,
        anchor_list=anchor_list,
        status=PlacementStatus.IN_WORK,
    )


def _form(
    placement: Placement,
    *,
    keyword: Keyword | None = None,
    text: str = "",
    kind: str = "",
    language: str = "",
    url: str = "",
    instance: PlacementLink | None = None,
) -> PlacementLinkForm:
    data = {
        "keyword": str(keyword.pk) if keyword else "",
        "text": text,
        "kind": kind,
        "language": language,
        "target_url": url,
    }
    link = instance or PlacementLink(placement=placement)
    return PlacementLinkForm(
        data=data, instance=link, product_id=placement.product_id, placement=placement
    )


# ---------- Модель ----------


def test_naked_has_no_list_and_is_unique_per_language(
    us: AnchorList, naked: dict[str, Keyword]
) -> None:
    assert naked["en_brand"].anchor_list_id is None and naked["mp3"].anchor_list_id == us.pk
    with pytest.raises(IntegrityError), transaction.atomic():
        _anchor(us, "Convertio", DE, AnchorType.BRANDED, "de")


def test_keys_stay_unique_in_list(us: AnchorList) -> None:
    _anchor(us, "convert", HOME, AnchorType.EXACT)
    with pytest.raises(IntegrityError), transaction.atomic():
        _anchor(us, "convert", HOME, AnchorType.EXACT)


def test_language_is_normalized_and_defaults_to_english(us: AnchorList) -> None:
    keyword = _anchor(us, "here", HOME, AnchorType.GENERIC, " ")
    assert keyword.language == "en"
    keyword.language = " DE "
    keyword.save()
    assert keyword.language == "de"


def test_kind_change_moves_between_list_and_naked(us: AnchorList) -> None:
    """Сменили вид в форме анкора: безанкор уходит из списка, ключ — в основной список."""
    keyword = _anchor(us, "convert", HOME, AnchorType.EXACT, "de")
    assert _place(keyword) == (us.pk, None)
    keyword.anchor_type = AnchorType.GENERIC
    keyword.language = "de"
    keyword.save()
    assert _place(keyword) == (None, "de")
    keyword.anchor_type = AnchorType.EXACT
    keyword.save()
    assert _place(keyword) == (us.pk, None)


def _place(keyword: Keyword) -> tuple[int | None, str | None]:
    return keyword.anchor_list_id, keyword.language


def test_database_refuses_naked_in_list(us: AnchorList) -> None:
    with pytest.raises(IntegrityError), transaction.atomic():
        Keyword.objects.bulk_create(
            [
                Keyword(
                    product=us.product,
                    anchor_list=us,
                    keyword="hier",
                    target_url=DE,
                    anchor_type=AnchorType.GENERIC,
                    language="de",
                )
            ]
        )


# ---------- Форма ссылки ----------


def test_kind_has_three_choices() -> None:
    assert [value for value, _ in KIND_CHOICES] == ["", "exact", "naked"]


def test_languages_english_first(naked: dict[str, Keyword]) -> None:
    assert [code for code, _ in naked_languages()] == ["en", "de", "pt"]
    assert dict(naked_languages())["de"] == "Немецкий"


def test_naked_from_any_region(
    convertio: Product, br: AnchorList, naked: dict[str, Keyword]
) -> None:
    """Хорватская площадка со списком Бразилии ставит немецкий «hier»: адрес и подвид —
    из безанкора."""
    placement = _placement(convertio, br)
    form = _form(placement, keyword=naked["de_here"], kind="naked", language="de")
    assert form.is_valid(), form.errors
    link = form.save()
    assert (link.anchor, link.anchor_type, link.target_url) == ("hier", AnchorType.GENERIC, DE)


def test_key_of_other_list_is_refused(
    convertio: Product, us: AnchorList, br: AnchorList, naked: dict[str, Keyword]
) -> None:
    form = _form(_placement(convertio, br), keyword=naked["mp3"])
    assert not form.is_valid()
    assert "Анкор из списка" in form.errors["keyword"][0]


def test_naked_kind_with_key_is_rejected(
    convertio: Product, us: AnchorList, naked: dict[str, Keyword]
) -> None:
    form = _form(_placement(convertio, us), keyword=naked["mp3"], kind="naked")
    assert not form.is_valid()
    assert "не безанкор" in form.errors["keyword"][0]


def test_saved_naked_link_shows_naked_and_language(
    convertio: Product, us: AnchorList, naked: dict[str, Keyword]
) -> None:
    placement = _placement(convertio, us)
    link = PlacementLink.objects.create(
        placement=placement,
        keyword=naked["de_brand"],
        anchor="Convertio",
        anchor_type=AnchorType.BRANDED,
        target_url=DE,
    )
    form = PlacementLinkForm(instance=link, product_id=convertio.pk, placement=placement)
    assert form.fields["kind"].initial == "naked"
    assert form.fields["language"].initial == "de"
    html = str(form["keyword"])
    assert 'data-language="de"' in html and 'data-language-name="Немецкий"' in html


def test_free_text_naked_gets_subtype_by_text(convertio: Product, us: AnchorList) -> None:
    placement = _placement(convertio, us)
    for text, kind in (
        ("convertio.co/de/", AnchorType.URL),
        ("Convertio auf Deutsch", AnchorType.BRANDED),
        ("klicken Sie hier", AnchorType.GENERIC),
    ):
        form = _form(placement, text=text, kind="naked", url=DE)
        assert form.is_valid(), form.errors
        link = form.save()
        assert (link.keyword, link.anchor_type) == (None, kind), text


def test_typed_naked_of_other_language_is_found(
    convertio: Product, br: AnchorList, naked: dict[str, Keyword]
) -> None:
    """«По тексту»: «hier» целиком — немецкий безанкор, хоть список размещения — Бразилия."""
    form = _form(_placement(convertio, br), text="hier")
    assert form.is_valid(), form.errors
    link = form.save()
    assert (link.keyword, link.anchor_type, link.target_url) == (
        naked["de_here"],
        AnchorType.GENERIC,
        DE,
    )


# ---------- Поиск по тексту ----------


def test_candidates_add_naked_of_product(
    convertio: Product, br: AnchorList, naked: dict[str, Keyword]
) -> None:
    pool = matching.candidates(convertio.pk, br.pk)
    by_id = {c.id: c for c in pool}
    assert by_id[naked["pt_brand"].pk].own
    assert not by_id[naked["de_here"].pk].own
    assert naked["mp3"].pk not in by_id


def test_same_text_prefers_link_address_then_own_list(
    convertio: Product, us: AnchorList, br: AnchorList, naked: dict[str, Keyword]
) -> None:
    pool = matching.candidates(convertio.pk, us.pk)
    found = matching.find("Convertio", pool)
    assert found.keyword is not None and found.keyword.id == naked["en_brand"].pk
    assert len(found.candidates) == 1
    found = matching.find("convertio", pool, url=DE)
    assert found.keyword is not None and found.keyword.id == naked["de_brand"].pk
    found = matching.find("Convertio", matching.candidates(convertio.pk, br.pk))
    assert found.keyword is not None and found.keyword.id == naked["pt_brand"].pk


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("convertio.co", AnchorType.URL),
        ("convertio.co/de/", AnchorType.URL),
        ("https://convertio.co/de/", AnchorType.URL),
        ("Convertio", AnchorType.BRANDED),
        ("convertio.co Werkzeug", AnchorType.BRANDED),
        ("здесь", AnchorType.GENERIC),
    ],
)
def test_naked_type_by_text(text: str, kind: AnchorType) -> None:
    assert matching.naked_type(text, "Convertio", "convertio.co") == kind


# ---------- Доли и рекомендации ----------


def _link(
    placement: Placement, keyword: Keyword, status: str = PlacementStatus.PLACED
) -> PlacementLink:
    placement.status = status
    placement.save(update_fields=["status"])
    return PlacementLink.objects.create(
        placement=placement,
        keyword=keyword,
        anchor=keyword.keyword,
        anchor_type=keyword.anchor_type,
        target_url=keyword.target_url,
    )


def test_languages_counted_across_regions(
    convertio: Product, us: AnchorList, br: AnchorList, naked: dict[str, Keyword]
) -> None:
    _link(_placement(convertio, br, "a.hr"), naked["de_here"])
    _link(_placement(convertio, us, "b.de"), naked["de_brand"], PlacementStatus.IN_WORK)
    _link(_placement(convertio, us, "c.com"), naked["en_brand"])
    _link(_placement(convertio, us, "d.com"), naked["mp3"])
    stats = {item.language: (item.placed, item.waiting) for item in language_stats(convertio.pk)}
    assert stats == {"de": (1, 1), "en": (1, 0)}
    assert language_stats(convertio.pk)[0].name == "Немецкий"


def test_list_counts_naked_links_of_its_placements(
    convertio: Product, us: AnchorList, br: AnchorList, naked: dict[str, Keyword]
) -> None:
    """Доли списка — смесь ссылок его размещений: немецкий «hier» на площадке со
    списком Бразилии — в безанкорке Бразилии, не США."""
    _link(_placement(convertio, br, "a.hr"), naked["de_here"])
    _link(_placement(convertio, us, "b.de"), naked["de_brand"], PlacementStatus.IN_WORK)
    _link(_placement(convertio, us, "c.com"), naked["en_brand"])
    us_data = overview(convertio.pk, us)
    assert us_data.language == "en"
    home = next(t for t in us_data.types if t.page_type == "Главная")
    assert home.kinds.naked == 2
    counted = {a.id: (a.placed, a.waiting) for a in us_data.anchors if a.is_naked}
    assert counted[naked["de_here"].pk] == (0, 0)
    assert counted[naked["de_brand"].pk] == (0, 1)
    br_data = overview(convertio.pk, br)
    assert br_data.language == "pt"
    home = next(t for t in br_data.types if t.page_type == "Главная")
    assert home.kinds.naked == 1
    # Рекомендации Бразилии — португальские безанкоры, хоть они и не «её списка».
    picks = recommend(br_data.anchors, br_data.shares, limit=5, skip_top=3, language="pt")
    assert all(p.anchor.language in (None, "pt") for p in picks)


def _a(pk: int, kind: str, language: str | None, share: str | None = None) -> Anchor:
    return Anchor(
        pk, f"a{pk}", HOME, "Главная", kind, Decimal(share) if share else None,
        0, 0, None, None, None, None, language,
    )  # fmt: skip


def test_recommend_offers_only_list_language() -> None:
    shares = [Share("Главная", Decimal(100), Decimal(0), Decimal(0), Decimal(100))]
    anchors = [_a(1, "branded", "de", "90"), _a(2, "branded", "en", "10")]
    picks = recommend(anchors, shares, limit=3, skip_top=3, language="en")
    assert [p.anchor.id for p in picks] == [2]
    picks = recommend(anchors, shares, limit=3, skip_top=3)
    assert {p.anchor.id for p in picks} == {1, 2}


def test_anchors_page_links_to_naked_page(
    admin_client: Client,
    admin_user: User,
    convertio: Product,
    us: AnchorList,
    naked: dict[str, Keyword],
) -> None:
    choose_product(admin_user, convertio)
    _link(_placement(convertio, us), naked["de_here"])
    page = admin_client.get(PAGE, {"list": us.pk})
    data = page.context["anchors_page"]
    assert data["keys"] == 1 and data["naked_links"] == 1
    assert f"{NAKED_PAGE}?product={convertio.pk}" in page.content.decode()


# ---------- Страница «Безанкоры» ----------


def test_naked_page_all_languages(
    admin_client: Client,
    admin_user: User,
    convertio: Product,
    us: AnchorList,
    br: AnchorList,
    naked: dict[str, Keyword],
) -> None:
    choose_product(admin_user, convertio)
    _link(_placement(convertio, br, "a.hr"), naked["de_here"])
    page = admin_client.get(NAKED_PAGE, {"product": str(convertio.pk), "lang": "all"})
    data = page.context["naked_page"]
    assert data["all"] and data["anchors"] == 4
    rows = {row["code"]: row for row in data["rows"]}
    assert (rows["de"]["anchors"], rows["de"]["placed"], rows["de"]["fact"]) == (2, 1, "100%")
    assert rows["pt"]["anchors"] == 1
    assert data["rows"][0]["code"] == "de"
    assert rows["de"]["url"].endswith("lang=de")
    shown = {row.keyword + row.language for row in page.context["cl"].result_list}
    assert shown == {"Convertioen", "Convertiode", "hierde", "Convertiopt"}
    assert "Безанкоры Convertio · все языки" in page.content.decode()


def test_naked_page_one_language_is_remembered(
    admin_client: Client, admin_user: User, convertio: Product, naked: dict[str, Keyword]
) -> None:
    choose_product(admin_user, convertio)
    page = admin_client.get(NAKED_PAGE, {"product": str(convertio.pk), "lang": "de"})
    assert [row.keyword for row in page.context["cl"].result_list] == ["Convertio", "hier"]
    data = page.context["naked_page"]
    assert (data["language"], data["language_name"]) == ("de", "Немецкий")
    assert "anchor_language=de" in data["upload_url"]
    assert data["dialog"]["current_language"] == "de"
    again = admin_client.get(NAKED_PAGE, {"product": str(convertio.pk)})
    assert again.context["naked_page"]["language"] == "de"


def test_naked_links_view(
    admin_client: Client, convertio: Product, us: AnchorList, naked: dict[str, Keyword]
) -> None:
    _link(_placement(convertio, us, "old.de"), naked["de_here"])
    _link(_placement(convertio, us, "new.de"), naked["de_here"], PlacementStatus.ORDERED)
    url = reverse("admin:keywords_anchor_links", args=[naked["de_here"].pk])
    page = admin_client.get(url)
    rows = page.context["rows"]
    assert [row["domain"] for row in rows] == ["new.de", "old.de"]  # ждущие первыми
    assert (page.context["placed"], page.context["waiting"]) == (1, 1)
    html = page.content.decode()
    assert "data-anchor-back" in html and "data-panel" in html
    assert rows[0]["kind"] == "Безанкор · нейтральное слово"


def test_key_links_show_kind(
    admin_client: Client, convertio: Product, us: AnchorList, naked: dict[str, Keyword]
) -> None:
    """Ссылки ключа на «Анкорах»: вид — у ссылки; у старой без вида — вид ключа с «?»."""
    mp3 = naked["mp3"]
    diluted = _link(_placement(convertio, us, "a.com"), mp3)
    diluted.anchor_type = AnchorType.DILUTED
    diluted.anchor = "fast mp4 to mp3 tool"
    diluted.save()
    old = _link(_placement(convertio, us, "b.com"), mp3)
    old.anchor_type = None
    old.save()
    page = admin_client.get(reverse("admin:keywords_anchor_links", args=[mp3.pk]))
    kinds = {row["domain"]: (row["kind"], row["kind_recorded"]) for row in page.context["rows"]}
    assert kinds == {"a.com": ("Разбавленный", True), "b.com": ("Прямой", False)}
    assert "Прямой?" in page.content.decode()
    anchors = admin_client.get(PAGE, {"product": str(convertio.pk)}).content.decode()
    assert "data-anchor-links-pane" in anchors and "Где стоят" not in anchors
    url = reverse("admin:keywords_anchor_links", args=[mp3.pk])
    assert f'data-anchor-links="{url}?status=placed"' in anchors
    placed = admin_client.get(url, {"status": "placed"})
    assert [row["domain"] for row in placed.context["rows"]] == ["b.com", "a.com"]
    assert admin_client.get(url, {"status": "waiting"}).context["rows"] == []


def test_naked_page_in_menu_after_anchors(admin_client: Client) -> None:
    html = admin_client.get(reverse("admin:index")).content.decode()
    assert html.index(PAGE) < html.index(NAKED_PAGE)


def test_quick_add_naked_with_language(
    admin_client: Client, convertio: Product, naked: dict[str, Keyword]
) -> None:
    url = reverse("admin:keywords_anchor_add")
    answer = admin_client.post(
        url,
        {"product": convertio.pk, "language": "fr", "keyword": "ici", "target_url": FR},
    ).json()
    assert answer["ok"] and answer["naked"] and answer["language"] == "fr"
    keyword = Keyword.objects.get(pk=answer["id"])
    assert (keyword.anchor_list_id, keyword.anchor_type) == (None, AnchorType.GENERIC)
    again = admin_client.post(
        url, {"product": convertio.pk, "language": "de", "keyword": "HIER", "target_url": DE}
    ).json()
    assert again["existing"] and again["id"] == naked["de_here"].pk
    assert NakedCoverage.objects.filter(language="fr").count() == 1


def test_quick_add_brand_from_anchors_dialog_is_naked_of_list_language(
    admin_client: Client, convertio: Product, us: AnchorList, br: AnchorList
) -> None:
    answer = admin_client.post(
        reverse("admin:keywords_anchor_add"),
        {"product": convertio.pk, "list": br.pk, "keyword": "Convertio", "target_url": PT},
    ).json()
    keyword = Keyword.objects.get(pk=answer["id"])
    assert (keyword.anchor_list_id, keyword.language) == (None, "pt")


# ---------- Загрузка файла с колонкой «Язык» ----------


def _upload(
    product: Product,
    data: bytes,
    *,
    sync: bool = False,
    country: str = "us",
    language: str | None = None,
) -> Upload:
    return service.create_upload(
        SimpleUploadedFile("naked.csv", data),
        kind=UploadKind.ANCHORS,
        seller=None,
        product=product,
        country=country,
        prices_date=dt.date(2026, 12, 9),
        anchor_mode=upload_anchors.Mode.NAKED,
        anchor_policy=upload_anchors.Policy.SYNC if sync else upload_anchors.Policy.MERGE,
        anchor_language=language,
    ).upload


SEED = (
    "Anchor text,URL,%,Язык\n"
    "Convertio,https://convertio.co/de/,,de\n"
    "hier,https://convertio.co/de/,,Немецкий\n"
    "Convertio,https://convertio.co/fr/,,fr\n"
    "ici,https://convertio.co/fr/,,fr\n"
    "tại đây,https://convertio.co/vn/,,vn\n"
    "nope,https://convertio.co/xx/,,xx\n"
).encode()


def test_upload_writes_naked_by_language(convertio: Product, us: AnchorList) -> None:
    _anchor(us, "Convertio", HOME, AnchorType.BRANDED, "en", share=Decimal(60))
    _anchor(us, "convert", HOME, AnchorType.EXACT, page_type="Главная")
    upload = _upload(convertio, SEED)
    plan = service.anchors_plan(upload)
    assert len(plan.parsed.naked) == 5
    assert any("«xx» не узнан" in issue for issue in plan.parsed.issues)
    summary = plan.summary()
    assert {row["naked_type"] for row in summary["new"]} >= {
        "Бренд · Немецкий",
        "Нейтральное слово · Французский",
    }
    counts = upload_anchors.write(plan)
    assert (counts["created"], counts["naked"]) == (0, 5)
    found = {
        (k.keyword, k.language): k
        for k in Keyword.objects.filter(product=convertio, anchor_list__isnull=True)
    }
    assert set(found) == {
        ("Convertio", "en"),
        ("Convertio", "de"),
        ("hier", "de"),
        ("Convertio", "fr"),
        ("ici", "fr"),
        ("tại đây", "vi"),
    }
    assert found[("hier", "de")].anchor_type == AnchorType.GENERIC
    assert found[("Convertio", "fr")].target_url == FR
    # Тип страницы — главная продукта: у адреса /de/ своих ключей нет.
    assert found[("hier", "de")].page_type == "Главная"
    # Английский бренд с долей не тронут.
    assert found[("Convertio", "en")].share == Decimal(60)
    assert service.anchors_plan(_upload(convertio, SEED)).nothing


def test_full_language_file_keeps_other_languages(convertio: Product, us: AnchorList) -> None:
    english = _anchor(us, "Convertio", HOME, AnchorType.BRANDED, "en")
    old_de = _anchor(us, "auf Convertio", DE, AnchorType.BRANDED, "de")
    data = "Anchor text,URL,%,Язык\nhier,https://convertio.co/de/,,de\n".encode()
    plan = service.anchors_plan(_upload(convertio, data, sync=True))
    assert [k.pk for k in plan.deactivate] == [old_de.pk]
    upload_anchors.write(plan)
    english.refresh_from_db()
    assert english.is_active


def test_naked_file_without_language_column_takes_chosen_language(
    convertio: Product, us: AnchorList
) -> None:
    upload = _upload(
        convertio, b"Anchor text,URL,%\nConvertio,https://convertio.co/pt/,50\n", language="pt"
    )
    plan = service.anchors_plan(upload)
    assert plan.summary()["language"] == "Португальский"
    upload_anchors.write(plan)
    keyword = Keyword.objects.get(product=convertio, anchor_list__isnull=True)
    assert (keyword.language, keyword.share) == ("pt", Decimal(50))


def test_naked_upload_does_not_create_country_list(convertio: Product) -> None:
    upload = _upload(
        convertio, b"Anchor text,URL,%\nhier,https://convertio.co/de/,\n", country="de"
    )
    plan = service.anchors_plan(upload)
    assert not plan.nothing
    upload_anchors.write(plan)
    assert not AnchorList.objects.filter(product=convertio).exists()
    assert Keyword.objects.get(keyword="hier").language == "de"


def test_book_naked_sheet_text_on_keys_sheet_is_not_a_key(
    convertio: Product, us: AnchorList
) -> None:
    """В книге «Convertio» и на листе анкоров, и в безанкорке: один безанкор, ключа нет."""
    import io

    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.append(["Keyword", "URL"])
    sheet.append(["mp4 to mp3", MP3])
    sheet.append(["Convertio", HOME])
    other = book.create_sheet("Безанкорка")
    other.append(["Anchor text", "URL", "%"])
    other.append(["Convertio", HOME, 100])
    output = io.BytesIO()
    book.save(output)
    upload = service.create_upload(
        SimpleUploadedFile("book.xlsx", output.getvalue()),
        kind=UploadKind.ANCHORS,
        seller=None,
        product=convertio,
        country="us",
        prices_date=dt.date(2026, 12, 9),
    ).upload
    service.start(upload, UploadStatus.CHECKING)
    service.check(upload.pk)
    upload_anchors.write(service.anchors_plan(upload))
    assert list(Keyword.objects.filter(anchor_list=us).values_list("keyword", flat=True)) == [
        "mp4 to mp3"
    ]
    naked = Keyword.objects.get(anchor_list__isnull=True)
    assert (naked.keyword, naked.language, naked.share) == ("Convertio", "en", Decimal(100))
