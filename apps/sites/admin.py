"""Админка блока 1: продукты, площадки, решения, продавцы, цены, списки.

Удалить можно любую запись (ADR-060): подтверждение показывает, что уйдёт
вместе с ней — правила сборки в `config/deletion.py`. Площадку можно и не
удалять, а скрыть пометкой «удалена»; решение по ней меняется статусом.

Рабочая цена, предложения продавцов, заметки и карточка площадки —
ADR-043; правила смены цены — `apps/sites/offers.py`. Серость в Google в
карточке — E2-06, `apps/sites/gray_scan.py`.
"""

import datetime as dt
import math
from collections.abc import Callable, Iterable, Iterator, Sequence
from collections.abc import Set as AbstractSet
from contextlib import suppress
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import TYPE_CHECKING, Any, ClassVar

from django import forms
from django.contrib import admin, messages
from django.contrib.admin import helpers
from django.contrib.admin.views.main import ChangeList
from django.core.exceptions import EmptyResultSet
from django.db import connection, models
from django.db.models import Case, Count, Exists, F, Max, OuterRef, Q, Subquery, Value, When
from django.db.models.fields.json import KT
from django.db.models.functions import Cast
from django.forms.models import BaseInlineFormSet
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect, JsonResponse
from django.shortcuts import get_object_or_404
from django.template.response import TemplateResponse
from django.urls import URLPattern, path, reverse
from django.utils import timezone
from django.utils.html import format_html, format_html_join
from django.utils.safestring import SafeString
from django.views.decorators.http import require_GET, require_http_methods, require_POST
from rangefilter.filters import NumericRangeFilter

from apps.content.admin import (
    PRODUCT_SETTING_FIELDS,
    ProductOtherSettingsInline,
    ProductSettingsForm,
)
from apps.content.domain_settings import gray_zones, site_list_filter_recent
from apps.content.models import DomainSetting
from apps.placements import invoices, other_products, repeat, status_chips
from apps.placements.models import Invoice, InvoiceStatus, Placement
from apps.sites import (
    ahrefs_domains,
    ahrefs_links,
    countries,
    gray_scan,
    languages,
    offers,
    rating,
    sellers,
)
from apps.sites import export as site_export
from apps.sites.display import (
    Amount,
    announce_text,
    delta,
    delta_html,
    delta_text,
    domain_tools_html,
    price_html,
    rating_html,
    rating_title,
    round_euros,
    seller_cell,
    seller_mark,
    site_url,
    take_placement_html,
    writing_html,
)
from apps.sites.domains import normalize_domain
from apps.sites.export import REGION_AT, REGION_KEYWORDS, REGION_TRAFFIC
from apps.sites.models import (
    ExchangeRate,
    GrayScan,
    GrayTermSet,
    LinkType,
    PlacementType,
    Product,
    ProductRefDomain,
    ProductSite,
    ProductSiteLatest,
    Seller,
    Site,
    SiteAudit,
    SiteCountryLatest,
    SiteCountryMetric,
    SiteLatest,
    SiteList,
    SiteListItem,
    SiteMetric,
    SiteOffer,
    SitePrice,
    StatusSource,
    WorkStatus,
)
from apps.sites.site_card import STATUS_TONES, euros, fields_text, note_rows, notes_summary
from apps.sites.site_card import price_summary as card_price_summary
from apps.sites.status_history import site_history
from apps.workspace import card as card_sections
from apps.workspace import locks
from apps.workspace.filters import Remembering
from apps.workspace.products import (
    FrameProductFilter,
    WorkingProductFilter,
    products_of,
    working_product_id,
)
from config import export
from config.admin import (
    MultiChoiceFilter,
    PerPageChangeList,
    RecordAdmin,
    SnapshotAdmin,
    TabularInline,
    is_partial,
)
from config.assets import Css, Js
from config.changes import stamped
from config.export import attachment
from config.forms import ChoiceButtons

if TYPE_CHECKING:
    # Словарь пункта фильтра описан только в заглушках django-stubs:
    # под TYPE_CHECKING его видит mypy, а Python при запуске — нет.
    from django.contrib.admin.filters import _ListFilterChoices


@admin.register(Product)
class ProductAdmin(RecordAdmin):
    """Продукт и его настройки: заводя продукт, человек сразу видит, что заполнить."""

    panel = True
    form = ProductSettingsForm
    list_display = ("name", "domain", "is_active", "created_at")
    readonly_fields = ("created_at",)
    fieldsets = (
        (None, {"fields": ("name", "domain", "is_active", "created_at")}),
        (
            "Настройки продукта",
            {
                "fields": PRODUCT_SETTING_FIELDS,
                "description": (
                    "Пустое поле — у продукта нет своего значения: действует общее из"
                    " раздела «Настройки», а где общего нет, признак не считается."
                ),
            },
        ),
    )
    inlines = (ProductOtherSettingsInline,)

    def save_model(
        self, request: HttpRequest, obj: Product, form: ProductSettingsForm, change: bool
    ) -> None:
        super().save_model(request, obj, form, change)
        form.save_settings(obj)


class DeletedFilter(admin.SimpleListFilter):
    """По умолчанию — только площадки без пометки «удалена»."""

    title = "удалённые"
    parameter_name = "deleted"

    def lookups(self, request: HttpRequest, model_admin: Any) -> list[tuple[str, str]]:
        return [("yes", "Только удалённые"), ("all", "Все, включая удалённые")]

    def queryset(self, request: HttpRequest, queryset: models.QuerySet[Any]) -> Any:
        if self.value() == "yes":
            return queryset.filter(is_deleted=True)
        if self.value() == "all":
            return queryset
        return queryset.filter(is_deleted=False)

    def choices(self, changelist: Any) -> Iterator[Any]:
        # Первый пункт Django называет «Все», но без фильтра у нас — активные.
        choices = super().choices(changelist)
        yield {**next(choices), "display": "Активные"}
        yield from choices


def _note_rejection(request: HttpRequest, row: ProductSite, changed: list[str]) -> None:
    """Комментарий, поставленный в админке, — сразу и в историю заметок (ADR-043)."""
    if "comment" in changed and row.comment:
        offers.add_note(row.site_id, row.comment, product=row.product, author=request.user)


class ProductSiteInline(TabularInline):
    """Статус площадки по каждому продукту. Строки создаёт система."""

    model = ProductSite
    fields = ("product", "status", "comment", "imported_undecided")
    readonly_fields = ("product", "imported_undecided")
    extra = 0
    can_delete = False

    def has_add_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False


def _day(moment: dt.datetime | None) -> str:
    """Дата по времени проекта: в базе UTC, и 27.09 00:00 по Москве — это 26.09."""
    return f"{timezone.localtime(moment):%d.%m.%Y}" if moment else ""


def card_url(site_id: int) -> str:
    return reverse("admin:sites_site_card", args=[site_id])


class WorkingLinkTypeFilter(admin.SimpleListFilter):
    title = "тип ссылки"
    parameter_name = "link_type"

    def lookups(self, request: HttpRequest, model_admin: Any) -> list[tuple[str, str]]:
        return [("empty", "не указан"), *LinkType.choices]

    def queryset(self, request: HttpRequest, queryset: models.QuerySet[Any]) -> Any:
        field = "link_type" if queryset.model is ProductSiteLatest else "price__link_type"
        if self.value() == "empty":
            return queryset.filter(Q(**{f"{field}__isnull": True}) | Q(**{field: ""}))
        if self.value() in LinkType.values:
            return queryset.filter(**{field: self.value()})
        return queryset


class CountriesSelect(forms.SelectMultiple):
    """Несколько стран с флагами и поиском (ADR-089): seo/country-picker.js поверх списка."""

    def create_option(self, name: str, value: Any, *args: Any, **kwargs: Any) -> dict[str, Any]:
        option = super().create_option(name, value, *args, **kwargs)
        country = countries.get(str(value))
        if country is not None:
            option["attrs"]["data-search"] = country.search
            if country.flag:
                option["attrs"]["data-flag"] = country.flag
        return option

    def render(self, name: str, value: Any, attrs: Any = None, renderer: Any = None) -> SafeString:
        select = super().render(name, value, attrs, renderer)
        return format_html(
            '<div class="seo-country" data-country-picker data-auto data-label="Страны площадки"'
            ' data-placeholder="Добавить страну: Бразилия, br…">{}</div>',
            select,
        )


class CountriesField(forms.TypedMultipleChoiceField):
    """Страны площадки кодами по алфавиту; ничего не выбрано — None, как в базе."""

    widget = CountriesSelect

    def __init__(self, **kwargs: Any) -> None:
        kwargs.setdefault("required", False)
        kwargs.setdefault("choices", lambda: [(c.code, c.label) for c in countries.all_countries()])
        super().__init__(**kwargs)

    def to_python(self, value: Any) -> list[str]:
        return [str(code).strip().lower() for code in super().to_python(value)]

    def clean(self, value: Any) -> list[str] | None:
        return countries.merge(super().clean(value))

    def has_changed(self, initial: Any, data: Any) -> bool:
        return countries.merge(initial) != countries.merge(data)


@admin.register(Site)
class SiteAdmin(RecordAdmin):
    """Каталог площадок — факты о площадке. Цены и заметки — в её карточке."""

    panel = True
    list_display = (
        "domain",
        "working_price",
        "language",
        "working_link_type",
        "marks_as_ad",
        "is_deleted",
    )
    list_filter = (DeletedFilter, "language", WorkingLinkTypeFilter, "marks_as_ad")
    search_fields = ("domain",)
    domain_search = "domain"
    list_select_related = ("price__seller",)
    # Рабочую цену меняют кнопками карточки и действиями «Площадок», не полем
    # формы: каждая смена — заметка в истории (ADR-043).
    exclude = ("price", "link_type")
    readonly_fields = ("card_link", "working_price", "created_at", "updated_at")
    inlines = (ProductSiteInline,)

    class Media:
        css: ClassVar[dict[str, tuple[Css, ...]]] = {
            "all": (Css("seo/offers.css"), Css("flags/sprite-hq.css"))
        }
        # Выбор стран площадки в «Фактах о площадке» (ADR-089).
        js = (Js("seo/country-picker.js"),)

    def get_queryset(self, request: HttpRequest) -> models.QuerySet[Site]:
        # Менеджер по умолчанию прячет удалённые; здесь их скрывает
        # DeletedFilter, чтобы пометку можно было снять.
        return Site.all_objects.select_related("price__seller")

    # ---------- Блокировка правки (ADR-077) ----------
    # Карточку площадки правит один человек, для всех продуктов: у второго она
    # только для просмотра, запись поверх чужой блокировки не проходит. Заметка
    # и своя звёздочка — можно: они ничего не перетирают (`_may_change`).

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        if not super().has_change_permission(request, obj):
            return False
        return obj is None or locks.blocker(request, locks.site_key(obj.pk)) is None

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        if not super().has_delete_permission(request, obj):
            return False
        return obj is None or locks.blocker(request, locks.site_key(obj.pk)) is None

    def _may_change(self, request: HttpRequest, site: Site) -> bool:
        """Право менять площадку, без оглядки на блокировку: заметка, звёздочка."""
        return super().has_change_permission(request, site)

    def formfield_for_dbfield(
        self, db_field: "models.Field[Any, Any]", request: HttpRequest, **kwargs: Any
    ) -> forms.Field | None:
        # Страны площадки (ADR-089) — из справочника, а не текстом: коды строчными,
        # как их пишут загрузка и карточка, иначе фильтр «Страна площадки» их не найдёт.
        # Выбор нескольких с флагами и поиском — seo/country-picker.js.
        if db_field.name == "countries":
            return CountriesField(label=str(db_field.verbose_name).capitalize())
        return super().formfield_for_dbfield(db_field, request, **kwargs)

    def _claim(self, request: HttpRequest, site: Site) -> HttpResponse | None:
        """Запись в карточку: блокировка — за этим человеком; держит другой — отказ."""
        key = locks.site_key(site.pk)
        holder = locks.claim(request, key)
        return locks.refused(request, key, holder, card_url(site.pk)) if holder else None

    def changeform_view(
        self,
        request: HttpRequest,
        object_id: str | None = None,
        form_url: str = "",
        extra_context: dict[str, Any] | None = None,
    ) -> Any:
        # «Факты о площадке» — тоже карточка: открыли — её блокировка за этим
        # человеком; держит другой — только просмотр, запись не проходит.
        if object_id is not None:
            site = Site.all_objects.filter(pk=_number(object_id)).first()
            if site is not None and self._may_change(request, site):
                if request.method != "POST":
                    locks.claim(request, locks.site_key(site.pk))
                else:
                    refusal = self._claim(request, site)
                    if refusal is not None:
                        return refusal
        return super().changeform_view(request, object_id, form_url, extra_context)

    def render_change_form(
        self,
        request: HttpRequest,
        context: dict[str, Any],
        add: bool = False,
        change: bool = False,
        form_url: str = "",
        obj: Any = None,
    ) -> HttpResponse:
        if obj is not None:
            context["seo_lock"] = locks.marker(request, locks.site_key(obj.pk))
        return super().render_change_form(request, context, add, change, form_url, obj)

    def delete_view(
        self, request: HttpRequest, object_id: str, extra_context: dict[str, Any] | None = None
    ) -> HttpResponse:
        site = Site.all_objects.filter(pk=_number(object_id)).first()
        if site is not None:
            key = locks.site_key(site.pk)
            # Подтверждение удаления — запись: берёт блокировку; страница вопроса — нет.
            if request.method == "POST":
                holder = locks.claim(request, key)
            else:
                holder = locks.blocker(request, key)
            if holder is not None:
                return locks.refused(request, key, holder, card_url(site.pk))
        return super().delete_view(request, object_id, extra_context)

    def get_search_results(
        self, request: HttpRequest, queryset: models.QuerySet[Site], search_term: str
    ) -> tuple[models.QuerySet[Site], bool]:
        # Человек вставит адрес целиком: https://www.example.com/article.
        # Не домен (например, пустой запрос) — ищем как есть. Столбик доменов
        # сводит каждый домен сам (`ModelAdmin.get_search_results`).
        if self.pasted_domains(search_term) is None:
            with suppress(ValueError):
                search_term = normalize_domain(search_term)
        return super().get_search_results(request, queryset, search_term)

    def save_formset(
        self,
        request: HttpRequest,
        form: Any,
        formset: "BaseInlineFormSet[Any, Any, Any]",
        change: bool,
    ) -> None:
        super().save_formset(request, form, formset, change)
        if formset.model is ProductSite:
            for inline_form in formset.forms:
                if inline_form.instance.pk is not None:
                    _note_rejection(request, inline_form.instance, inline_form.changed_data)

    @admin.display(description="рабочая цена", ordering="price__placement_cents")
    def working_price(self, obj: Site) -> str:
        price = obj.price if obj.pk is not None else None
        if price is None:
            return "—"
        return f"{offers.describe(price)} · {_day(price.checked_at)}"

    @admin.display(description="тип ссылки", ordering="price__link_type", empty_value="")
    def working_link_type(self, obj: Site) -> str:
        return obj.price.link_type or "" if obj.price is not None else ""

    @admin.display(description="карточка")
    def card_link(self, obj: Site) -> SafeString | str:
        if obj.pk is None:
            return "появится после сохранения"
        # Открывается в той же панели (seo/panel.js), на полной странице — тоже панелью.
        return format_html(
            '<a href="{}" data-panel>Цены, предложения продавцов и заметки</a>',
            card_url(obj.pk),
        )

    # ---------- Карточка площадки: панель справа или отдельная страница ----------

    def get_urls(self) -> list[URLPattern]:
        own = [
            path(
                "<int:object_id>/card/price/",
                self.admin_site.admin_view(require_POST(self.card_price_view)),
                name="sites_site_card_price",
            ),
            path(
                "<int:object_id>/card/extra-price/",
                self.admin_site.admin_view(require_POST(self.card_extra_price_view)),
                name="sites_site_card_extra_price",
            ),
            path(
                "<int:object_id>/card/link-type/",
                self.admin_site.admin_view(require_POST(self.card_link_type_view)),
                name="sites_site_card_link_type",
            ),
            path(
                "<int:object_id>/card/country/",
                self.admin_site.admin_view(
                    require_http_methods(["GET", "POST"])(self.card_country_view)
                ),
                name="sites_site_card_country",
            ),
            path(
                "<int:object_id>/card/",
                self.admin_site.admin_view(require_GET(self.card_view)),
                name="sites_site_card",
            ),
            path(
                "<int:object_id>/card/fix/",
                self.admin_site.admin_view(require_POST(self.card_fix_view)),
                name="sites_site_card_fix",
            ),
            path(
                "<int:object_id>/card/keep/",
                self.admin_site.admin_view(require_POST(self.card_keep_view)),
                name="sites_site_card_keep",
            ),
            path(
                "<int:object_id>/card/note/",
                self.admin_site.admin_view(require_POST(self.card_note_view)),
                name="sites_site_card_note",
            ),
            path(
                "<int:object_id>/card/gray/",
                self.admin_site.admin_view(require_POST(self.card_gray_view)),
                name="sites_site_card_gray",
            ),
            path(
                "<int:object_id>/card/gray-language/",
                self.admin_site.admin_view(require_POST(self.card_gray_language_view)),
                name="sites_site_card_gray_language",
            ),
            path(
                "<int:object_id>/card/gray-set/",
                self.admin_site.admin_view(require_POST(self.card_gray_set_view)),
                name="sites_site_card_gray_set",
            ),
            path(
                "<int:object_id>/card/gray-set-delete/",
                self.admin_site.admin_view(require_POST(self.card_gray_set_delete_view)),
                name="sites_site_card_gray_set_delete",
            ),
            path(
                "<int:object_id>/rate/",
                self.admin_site.admin_view(require_POST(self.rate_view)),
                name="sites_site_rate",
            ),
        ]
        return own + super().get_urls()

    def rate_view(self, request: HttpRequest, object_id: int) -> HttpResponse:
        """Оценка площадки звёздочкой (E1-21): ставит, меняет или снимает.

        Пустое `value` — снять оценку: промах мышью иначе не отменить.
        Отвечает JSON со средним и подсказкой — строку списка обновит сам
        скрипт, без перезагрузки.
        """
        site = get_object_or_404(Site.all_objects, pk=object_id)
        if not self._may_change(request, site):
            return JsonResponse({"error": "Нет прав на изменение."}, status=403)
        try:
            value = rating.clean_value(request.POST.get("value"))
        except ValueError:
            return JsonResponse({"error": "Оценка — от 1 до 5 звёзд."}, status=400)
        rating.set_rating(site, request.user, value)
        average, count = rating.summary(site)
        return JsonResponse(
            {
                "average": str(average) if average is not None else None,
                "count": count,
                "mine": value,
                "title": rating_title(average, count, value),
            }
        )

    def card_view(
        self,
        request: HttpRequest,
        object_id: int,
        gray_form: "GrayReadingForm | None" = None,
        price_form: "OfferPriceForm | None" = None,
        extra_form: "OfferExtraPriceForm | None" = None,
        set_form: "GrayTermSetForm | None" = None,
    ) -> HttpResponse:
        """Карточка: панели (заголовок X-Seo-Partial) — только содержимое, иначе страница.

        `gray_form` — форма замера серости с ошибками: карточка покажет их у полей;
        `set_form` — набор условий серости с ошибками: редактор набора открыт.
        """
        site = get_object_or_404(Site.all_objects.select_related("price__seller"), pk=object_id)
        if not self.has_view_permission(request, site):
            return HttpResponse(status=403)
        # Открыли карточку — её блокировка за этим человеком (ADR-077); держит
        # другой — карточка только для просмотра (has_change_permission), окошко
        # и опрос — admin/seo_lock.html.
        if self._may_change(request, site):
            locks.claim(request, locks.site_key(site.pk))
        seo_lock = locks.marker(request, locks.site_key(site.pk))
        partial = is_partial(request)
        gray = _gray_context(site, gray_form, request, set_form)
        working = working_product_id(request)
        context = {
            **self.admin_site.each_context(request),
            **_card_context(site, working, request.user),
            # Вкладки «Площадка · №1 · №2 · + Ещё размещение» (ADR-073).
            "site_tabs": repeat.tabs(
                site.pk,
                working,
                "site",
                can_add=request.user.has_perm("placements.add_placement"),
                can_delete=request.user.has_perm("placements.delete_placement"),
            )
            if working is not None
            else None,
            "gray": gray,
            "price_form": price_form,
            "price_offer_id": price_form.data.get("offer") if price_form is not None else None,
            # Правка написания или анонса с ошибкой: тот редактор открыт, ошибка в нём.
            "extra_form": extra_form,
            "extra_open": f"{extra_form.data.get('offer')}:{extra_form.data.get('kind')}"
            if extra_form is not None
            else "",
            "can_edit_price": self.has_change_permission(request, site)
            and request.user.has_perm("sites.add_siteprice")
            and request.user.has_perm("sites.change_siteprice"),
            # Свёрнутые разделы — у пользователя, на все карточки (ADR-058):
            # сервер сразу отдаёт их свёрнутыми, без мигания при открытии.
            "closed": card_sections.closed_sections(request.user),
            "card_section_count": len(card_sections.SECTIONS),
            "title": site.domain,
            "subtitle": "Карточка площадки",
            "opts": self.model._meta,
            "can_change": self.has_change_permission(request, site),
            "can_note": self._may_change(request, site),
            "seo_lock": seo_lock,
            "can_change_type": self.has_change_permission(request, site)
            and request.user.has_perm("sites.change_siteprice"),
            "panel": partial,
            "panel_title": site.domain,
            # Название — ссылка на сайт в новой вкладке, рядом — значки «открыть
            # сайт» и «скопировать домен».
            "panel_title_url": site_url(site.domain),
            "panel_title_tools": domain_tools_html(site.domain),
            "panel_sub": "Карточка площадки",
            "panel_links": [
                ("Факты о площадке", reverse("admin:sites_site_change", args=[site.pk]), True)
            ],
            "panel_full_url": card_url(site.pk),
        }
        template = "admin/sites/site/card_body.html" if partial else "admin/sites/site/card.html"
        return TemplateResponse(request, template, context)

    def card_fix_view(self, request: HttpRequest, object_id: int) -> HttpResponse:
        site = get_object_or_404(Site.all_objects, pk=object_id)
        if self._may_change(request, site):
            refusal = self._claim(request, site)
            if refusal is not None:
                return refusal
            offer = get_object_or_404(SitePrice, pk=request.POST.get("offer"), site=site)
            offers.set_working_price(offer, author=request.user)
        return self._back_to_card(request, object_id)

    def card_price_view(self, request: HttpRequest, object_id: int) -> HttpResponse:
        site = get_object_or_404(Site.all_objects, pk=object_id)
        if not self._may_change(request, site) or not all(
            request.user.has_perm(permission)
            for permission in ("sites.add_siteprice", "sites.change_siteprice")
        ):
            return HttpResponse(status=403)
        refusal = self._claim(request, site)
        if refusal is not None:
            return refusal
        form = OfferPriceForm(request.POST)
        if form.is_valid():
            offer = get_object_or_404(SitePrice, pk=form.cleaned_data["offer"], site=site)
            try:
                offers.edit_price(
                    offer,
                    int(form.cleaned_data["amount"] * 100),
                    form.cleaned_data["currency"],
                    expected_latest_id=form.cleaned_data["latest"],
                    author=request.user,
                )
            except ValueError as error:
                form.add_error(None, str(error))
            else:
                return self._back_to_card(request, object_id)
        return self.card_view(request, object_id, price_form=form)

    def card_extra_price_view(self, request: HttpRequest, object_id: int) -> HttpResponse:
        """Цена написания или анонса у предложения — карандашом в карточке."""
        site = get_object_or_404(Site.all_objects, pk=object_id)
        if not self._may_change(request, site) or not request.user.has_perm(
            "sites.change_siteprice"
        ):
            return HttpResponse(status=403)
        refusal = self._claim(request, site)
        if refusal is not None:
            return refusal
        form = OfferExtraPriceForm(request.POST)
        if form.is_valid():
            offer = get_object_or_404(SitePrice, pk=form.cleaned_data["offer"], site=site)
            amount = form.cleaned_data["amount"]
            try:
                offers.set_extra_price(
                    offer,
                    form.cleaned_data["kind"],
                    None if amount is None else int(amount * 100),
                    author=request.user,
                )
            except ValueError as error:
                form.add_error(None, str(error))
            else:
                return self._back_to_card(request, object_id)
        return self.card_view(request, object_id, extra_form=form)

    def card_link_type_view(self, request: HttpRequest, object_id: int) -> HttpResponse:
        site = get_object_or_404(Site.all_objects, pk=object_id)
        if not self._may_change(request, site) or not request.user.has_perm(
            "sites.change_siteprice"
        ):
            return HttpResponse(status=403)
        refusal = self._claim(request, site)
        if refusal is not None:
            return refusal
        value = request.POST.get("link_type") or None
        if value is not None and value not in LinkType.values:
            return JsonResponse({"error": "Неизвестный тип ссылки."}, status=400)
        offer = get_object_or_404(SitePrice, pk=_posted_id(request, "offer"), site=site)
        offers.set_link_type(offer, value, author=request.user)
        return self._back_to_card(request, object_id)

    def card_country_view(self, request: HttpRequest, object_id: int) -> HttpResponse:
        """Страны площадки выбором в карточке (ADR-089); ничего не выбрано — «не указана».

        GET — сам выбор: плитка «Страны» подгружает его по ✎, а не с каждой
        карточкой (249 стран удваивали её вес). POST — сохранить.
        """
        site = get_object_or_404(Site.all_objects, pk=object_id)
        if not self._may_change(request, site):
            return HttpResponse(status=403)
        if request.method == "GET":
            context = {
                "site": site,
                "country_url": reverse("admin:sites_site_card_country", args=[site.pk]),
                "all_countries": countries.all_countries(),
            }
            return TemplateResponse(request, "admin/sites/site/card_country.html", context)
        refusal = self._claim(request, site)
        if refusal is not None:
            return refusal
        value = countries.merge(request.POST.getlist("countries"))
        if value is not None and not all(countries.is_known(code) for code in value):
            return JsonResponse({"error": "Неизвестная страна."}, status=400)
        if countries.merge(site.countries) != value:
            Site.all_objects.filter(pk=site.pk).update(countries=value, updated_at=timezone.now())
        return self._back_to_card(request, object_id)

    def card_keep_view(self, request: HttpRequest, object_id: int) -> HttpResponse:
        site = get_object_or_404(Site.all_objects, pk=object_id)
        if self._may_change(request, site):
            refusal = self._claim(request, site)
            if refusal is not None:
                return refusal
            offers.keep_current_for_sites([site.pk])
        return self._back_to_card(request, object_id)

    def card_note_view(self, request: HttpRequest, object_id: int) -> HttpResponse:
        # Заметка — лента, а не правка: пишется и под чужой блокировкой (ADR-077).
        site = get_object_or_404(Site.all_objects, pk=object_id)
        body = (request.POST.get("body") or "").strip()
        if body and self._may_change(request, site):
            product = Product.objects.filter(pk=_posted_id(request, "product")).first()
            offers.add_note(site, body, product=product, author=request.user)
        return self._back_to_card(request, object_id)

    def card_gray_view(self, request: HttpRequest, object_id: int) -> HttpResponse:
        """Замер серости из карточки: числа «About N results» двух запросов (E2-06)."""
        site = get_object_or_404(Site.all_objects, pk=object_id)
        if not self._may_change(request, site):
            return self._back_to_card(request, object_id)
        refusal = self._claim(request, site)
        if refusal is not None:
            return refusal
        form = GrayReadingForm(request.POST)
        if not form.is_valid():
            if is_partial(request):
                return self.card_view(request, object_id, gray_form=form)
            return self._back_to_card(request, object_id)
        gray_scan.record(site, form.reading())
        return self._back_to_card(request, object_id)

    def card_gray_language_view(self, request: HttpRequest, object_id: int) -> HttpResponse:
        """Набор условий серости выбран руками: держится до конца сессии (ADR-074).

        Пустой выбор — «Авто»: снова по языку площадки.
        """
        get_object_or_404(Site.all_objects, pk=object_id)
        language = request.POST.get("language") or ""
        if GrayTermSet.objects.filter(language=language).exists():
            request.session[GRAY_LANGUAGE_SESSION] = language
        else:
            request.session.pop(GRAY_LANGUAGE_SESSION, None)
        return self._back_to_card(request, object_id)

    def card_gray_set_view(self, request: HttpRequest, object_id: int) -> HttpResponse:
        """Новый набор условий серости или правка набора — из карточки (ADR-074)."""
        get_object_or_404(Site.all_objects, pk=object_id)
        original = GrayTermSet.objects.filter(language=request.POST.get("original") or "").first()
        permission = "change_graytermset" if original is not None else "add_graytermset"
        if not request.user.has_perm(f"sites.{permission}"):
            return HttpResponse(status=403)
        form = GrayTermSetForm(request.POST, original=original)
        if not form.is_valid():
            return self.card_view(request, object_id, set_form=form)
        term_set = original or GrayTermSet()
        renamed = original is not None and original.language != form.cleaned_data["language"]
        term_set.language = form.cleaned_data["language"]
        term_set.terms = form.cleaned_data["terms"]
        term_set.updated_at = timezone.now()
        term_set.save()
        # Сменили язык выбранного набора — выбор идёт за набором.
        if renamed and original is not None and request.session.get(GRAY_LANGUAGE_SESSION):
            request.session[GRAY_LANGUAGE_SESSION] = term_set.language
        return self._back_to_card(request, object_id)

    def card_gray_set_delete_view(self, request: HttpRequest, object_id: int) -> HttpResponse:
        """Удалить набор условий серости. Прошлые замеры остаются: запрос — в замере."""
        get_object_or_404(Site.all_objects, pk=object_id)
        if not request.user.has_perm("sites.delete_graytermset"):
            return HttpResponse(status=403)
        language = request.POST.get("language") or ""
        GrayTermSet.objects.filter(language=language).delete()
        if request.session.get(GRAY_LANGUAGE_SESSION) == language:
            request.session.pop(GRAY_LANGUAGE_SESSION)
        return self._back_to_card(request, object_id)

    def _back_to_card(self, request: HttpRequest, object_id: int) -> HttpResponse:
        # Панель ждёт новую карточку целиком, страница без скрипта — переход на неё.
        if is_partial(request):
            return self.card_view(request, object_id)
        return HttpResponseRedirect(card_url(object_id))


def _card_context(
    site: Site, working_product: int | None = None, user: Any = None
) -> dict[str, Any]:
    """Всё для карточки: метрики, статусы с историей, рабочая цена, предложения,
    история цен, заметки. Рабочий продукт пользователя — первым (E9-13)."""
    rows = sorted(
        ProductSiteLatest.objects.filter(site_id=site.pk).select_related("product"),
        key=lambda row: (row.product_id != working_product, row.product_id),
    )
    latest = rows[0] if rows else None
    working = site.price
    working_amount = (
        Amount(working.placement_cents, working.currency, latest.placement_eur_cents)
        if working is not None and latest is not None
        else None
    )
    current = list(
        SiteOffer.objects.filter(site_id=site.pk).order_by(
            F("placement_eur_cents").asc(nulls_last=True), "pk"
        )
    )
    current_ids = {offer.pk for offer in current}
    # Оценка продавца рядом с именем (E1-24): среднее по всем и своя. Считаем
    # разом на всех продавцов таблицы, а не запросом на строку.
    seller_marks = rating.seller_marks({o.seller_id for o in current}, user)
    offer_rows = []
    for offer in current:
        amount = Amount(offer.placement_cents, offer.currency, offer.placement_eur_cents)
        same_service = working is not None and offer.placement_type == working.placement_type
        offer_rows.append(
            {
                "offer": offer,
                "seller": seller_cell(offer.seller_id, offer.seller_name, seller_marks),
                "price": price_html(amount),
                "amount": price_amount(offer.placement_cents),
                "is_working": working is not None and offer.pk == working.pk,
                "delta": delta_html(delta(amount, working_amount))
                if same_service and working_amount is not None
                else None,
                "other_service": working is not None and not same_service,
                "pending": offer.reviewed_at is None,
                "writing": writing_html(offer.writing_cents, offer.currency),
                "writing_amount": price_amount(offer.writing_cents),
                "announce": announce_text(offer.announce_cents, offer.currency)
                if offer.placement_type == PlacementType.GUEST_POST
                else "—",
                "announce_amount": price_amount(offer.announce_cents),
                # У вставки ссылки нет статьи и анонса — править нечего.
                "extra": offer.placement_type != PlacementType.LINK_INSERTION,
                "gray": offers.money(offer.gray_cents, offer.currency) or "—",
            }
        )
    history = list(
        SitePrice.objects.filter(site=site)
        .exclude(pk__in=current_ids)
        .select_related("seller")
        .order_by("-checked_at", "-pk")
    )
    # Кто снял площадку с продажи (ADR-068): у продавца и услуги нет текущего
    # предложения — значит, их последний снимок в истории — снятие.
    current_keys = {(offer.seller_id, offer.placement_type) for offer in current}
    withdrawn_by: list[str] = []
    for snapshot in history:
        key = (snapshot.seller_id, snapshot.placement_type)
        name = snapshot.seller.name
        if key not in current_keys and snapshot.withdrawn and name not in withdrawn_by:
            withdrawn_by.append(name)
        current_keys.add(key)
    withdrawn_at = latest.withdrawn_at if latest is not None else None
    status_history = site_history(site.pk)
    articles = other_products.articles_by_product(site.pk)
    # Статус у продукта с размещениями — их фишки (ADR-073), за всё время.
    chips = status_chips.product_cells(site.pk)
    # Размещение каждого продукта на площадке — у чужих продуктов ссылкой «только
    # просмотр» (ADR-073): статью и карточку видно, менять — переключив продукт.
    placement_of = {
        product_id: pk for product_id, _, pk in other_products.by_site([site.pk]).get(site.pk, [])
    }
    # Ссылается ли площадка на продукт — по его выгрузке Ahrefs (ADR-051).
    refs = {ref.product_id: ref for ref in ProductRefDomain.objects.filter(domain=site.domain)}
    notes = note_rows(site.notes.select_related("author", "product").order_by("-created_at", "-pk"))
    extras = [offer for offer in current if offer.extra]
    pending = sum(1 for row in offer_rows if row["pending"] and not row["is_working"])
    working_eur = euros(working_amount.eur_cents) if working_amount else ""
    if working is not None and not working_eur:
        # Курса нет — в евро не пересчитать, показываем как есть.
        working_eur = offers.money(working.placement_cents, working.currency)
    return {
        "site": site,
        "ahrefs": ahrefs_links.report_links(site.domain),
        "latest": latest,
        "statuses": [
            {
                "row": row,
                "tone": STATUS_TONES.get(WorkStatus(row.status), "info"),
                "change_url": reverse("admin:sites_productsite_change", args=[row.pk]),
                "decision_url": reverse("admin:sites_productsite_decision", args=[row.pk]),
                # Строка «Площадок» — та же строка product_sites (pk общий).
                "history": status_history.get(row.pk, []),
                "articles": articles.get(row.product_id, []),
                "ref": refs.get(row.product_id),
                # Решение меняют только у рабочего продукта шапки (ADR-073).
                "editable": row.product_id == working_product,
                "chips": status_chips.cell_html(chips[row.product_id])
                if row.product_id in chips and chips[row.product_id].placements
                else "",
                "decision_label": decision_label(
                    row.status, row.product_id in chips and chips[row.product_id].placements > 0
                ),
                "placement_url": other_products.card_url(placement_of[row.product_id])
                if row.product_id in placement_of
                else "",
            }
            for row in rows
        ],
        "geo_flag": countries.flag_html(latest.top_geo) if latest is not None else "",
        "traffic_text": gray_scan.count_text(latest.organic_traffic if latest else None),
        "geo_traffic_text": gray_scan.count_text(latest.top_geo_traffic)
        if latest is not None and latest.top_geo_traffic is not None
        else "",
        # Плитка «Рабочая цена»: крупно в евро, мелко — исходная цена и услуга.
        "working_eur": working_eur,
        "working_original": offers.money(working.placement_cents, working.currency)
        if working is not None and working.currency != "EUR"
        else "",
        "price_summary": card_price_summary(
            working_eur,
            working.seller.name if working else "",
            len(offer_rows),
            pending,
            withdrawn=_day(withdrawn_at),
        ),
        "withdrawn_by": withdrawn_by,
        "withdrawn_at": withdrawn_at,
        "has_gray_price": any(offer.gray_cents is not None for offer in current),
        "pending_count": pending,
        "metrics_mark": seller_mark(latest.metrics_seller)
        if latest is not None and latest.metrics_trusted is False
        else "",
        "working": working,
        "working_price": price_html(working_amount) if working_amount else None,
        "working_amount": price_amount(working.placement_cents) if working else "",
        "working_latest_id": next(
            (
                o.pk
                for o in current
                if working is not None
                and o.seller_id == working.seller_id
                and o.placement_type == working.placement_type
            ),
            working.pk if working else None,
        ),
        "currencies": offers.CURRENCIES,
        "price_url": reverse("admin:sites_site_card_price", args=[site.pk]),
        "extra_price_url": reverse("admin:sites_site_card_extra_price", args=[site.pk]),
        "working_writing_amount": price_amount(working.writing_cents) if working else "",
        "working_announce_amount": price_amount(working.announce_cents) if working else "",
        "working_extra": working is not None
        and working.placement_type != PlacementType.LINK_INSERTION,
        "working_writing": writing_html(working.writing_cents, working.currency) if working else "",
        "working_announce": announce_text(working.announce_cents, working.currency)
        if working
        else "",
        "offer_rows": offer_rows,
        "has_pending": any(row["pending"] for row in offer_rows),
        "history": [
            {
                "offer": offer,
                "price": price_html(Amount(offer.placement_cents, offer.currency, None)),
            }
            for offer in history
        ],
        "extras": extras,
        "extras_summary": " · ".join(
            f"{offer.seller_name} · {fields_text(len(offer.extra or {}))}" for offer in extras
        )
        or "нет",
        "notes": notes,
        "notes_summary": notes_summary(notes),
        "products": Product.objects.order_by("pk"),
        # Новая заметка — к рабочему продукту пользователя.
        "note_product": working_product,
        "link_types": LinkType.choices,
        "link_type_url": reverse("admin:sites_site_card_link_type", args=[site.pk]),
        "fix_url": reverse("admin:sites_site_card_fix", args=[site.pk]),
        "keep_url": reverse("admin:sites_site_card_keep", args=[site.pk]),
        "note_url": reverse("admin:sites_site_card_note", args=[site.pk]),
        "add_offer_url": reverse("admin:sites_siteprice_add") + f"?site={site.pk}",
        "change_url": reverse("admin:sites_site_change", args=[site.pk]),
        # Страны площадки (ADR-089): плитка «Страны», выбор — по ✎ (card_country_view).
        "country_url": reverse("admin:sites_site_card_country", args=[site.pk]),
        # Одна страна — названием, несколько — кодами: плитка узкая (ADR-089).
        "site_countries": [
            {
                "flag": countries.flag_html(code),
                "name": countries.name(code),
                "short": countries.name(code) if len(site.countries or ()) == 1 else code.upper(),
            }
            for code in site.countries or ()
        ],
    }


def price_amount(cents: int | None) -> str:
    if cents is None:
        return ""
    units, rest = divmod(cents, 100)
    return f"{units}.{rest:02d}"


class OfferPriceForm(forms.Form):
    offer = forms.IntegerField(min_value=1, widget=forms.HiddenInput)
    latest = forms.IntegerField(min_value=1, widget=forms.HiddenInput)
    amount = forms.DecimalField(
        label="Сумма",
        localize=True,
        min_value=0,
        max_value=Decimal("21474836.47"),
        decimal_places=2,
        error_messages={"required": "Укажите цену.", "invalid": "Введите число."},
    )
    currency = forms.ChoiceField(choices=[(value, value) for value in offers.CURRENCIES])


class OfferExtraPriceForm(forms.Form):
    """Написание или анонс у предложения: пустая сумма — «не указано», 0 — бесплатно."""

    offer = forms.IntegerField(min_value=1, widget=forms.HiddenInput)
    kind = forms.ChoiceField(choices=[(key, key) for key in offers.EXTRA_PRICES])
    amount = forms.DecimalField(
        label="Сумма",
        required=False,
        localize=True,
        min_value=0,
        max_value=Decimal("21474836.47"),
        decimal_places=2,
        error_messages={"invalid": "Введите число."},
    )


class GrayReadingForm(forms.Form):
    """Замер серости из карточки: два числа из Google и запросы, по которым искали."""

    total = forms.IntegerField(
        label="Всего",
        min_value=0,
        error_messages={"required": "Впишите, сколько всего страниц в индексе."},
    )
    gray = forms.IntegerField(
        label="Серых",
        min_value=0,
        error_messages={"required": "Впишите, сколько серых страниц."},
    )
    total_query = forms.CharField(max_length=4000)
    gray_query = forms.CharField(max_length=4000, required=False)
    sample_urls = forms.CharField(required=False)
    source = forms.ChoiceField(
        choices=[(gray_scan.SOURCE_TYPED, "вручную"), (gray_scan.SOURCE_EXTENSION, "расширение")],
        required=False,
    )
    language = forms.CharField(max_length=16, required=False)

    def clean_sample_urls(self) -> list[str]:
        # Примеры — по адресу на строку; не адрес страницы — не пример.
        urls: list[str] = []
        for line in self.cleaned_data["sample_urls"].splitlines():
            url = line.strip()
            if url.startswith(("http://", "https://")) and len(url) <= 2000 and url not in urls:
                urls.append(url)
        return urls[: gray_scan.SAMPLE_LIMIT]

    def reading(self) -> gray_scan.Reading:
        data = self.cleaned_data
        return gray_scan.Reading(
            total=data["total"],
            gray=data["gray"],
            total_query=data["total_query"],
            gray_query=data["gray_query"],
            sample_urls=data["sample_urls"],
            source=data["source"] or gray_scan.SOURCE_TYPED,
            language=data["language"] or None,
        )


# Языки набора серости — по алфавиту названий, как в карточке Collaborator.
GRAY_LANGUAGE_CHOICES = sorted(languages.LANGUAGE_NAMES.items(), key=lambda item: item[1])


class GrayTermSetForm(forms.Form):
    """Набор условий серости: язык и условия — по одному на строку или запросом целиком."""

    language = forms.ChoiceField(
        label="Язык",
        choices=GRAY_LANGUAGE_CHOICES,
        error_messages={"required": "Выберите язык набора."},
    )
    terms = forms.CharField(
        label="Условия",
        widget=forms.Textarea(attrs={"rows": 10}),
        error_messages={"required": "Впишите хотя бы одно условие."},
    )

    def __init__(self, *args: Any, original: GrayTermSet | None = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.original = original

    def clean_language(self) -> str:
        language: str = self.cleaned_data["language"]
        taken = GrayTermSet.objects.filter(language=language)
        if self.original is not None:
            taken = taken.exclude(pk=self.original.pk)
        if taken.exists():
            raise forms.ValidationError(
                f"Набор «{languages.language_name(language)}» уже есть — правьте его."
            )
        return language

    def clean_terms(self) -> list[str]:
        try:
            return gray_scan.clean_terms(self.cleaned_data["terms"])
        except ValueError as error:
            raise forms.ValidationError(str(error)) from error


def _with_gray_zone(queryset: models.QuerySet[Any]) -> models.QuerySet[Any]:
    """Зона последнего замера серости — `gray_zone`, по общей настройке GRAY_ZONES.

    Границы — подзапросом в том же запросе списка, а не отдельным чтением
    настройки: «Площадки» держат число запросов на страницу. Настройки нет —
    сравнения дают NULL, и зоны нет. Правило — как `gray_scan.zone_of`.
    """
    setting = DomainSetting.objects.filter(key="GRAY_ZONES", product__isnull=True)

    def bound(name: str) -> Subquery:
        value = Cast(KT(f"value__{name}"), models.DecimalField(max_digits=6, decimal_places=2))
        return Subquery(setting.annotate(bound=value).values("bound")[:1])

    green, yellow = bound("green"), bound("yellow")
    annotated: models.QuerySet[Any] = queryset.annotate(
        gray_zone=Case(
            When(gray_ratio__lt=green, then=Value("green")),
            When(gray_ratio__lte=yellow, then=Value("yellow")),
            When(gray_ratio__gt=yellow, then=Value("red")),
            default=None,
            output_field=models.TextField(),
        )
    )
    return annotated


# Замеров серости в истории карточки.
GRAY_HISTORY = 20
# Набор условий серости, выбранный руками (ADR-074): язык набора, до конца сессии.
GRAY_LANGUAGE_SESSION = "seo_gray_language"
GRAY_SOURCES = {gray_scan.SOURCE_EXTENSION: "расширение", gray_scan.SOURCE_TYPED: "вручную"}


def _gray_context(
    site: Site,
    form: GrayReadingForm | None,
    request: HttpRequest,
    set_form: GrayTermSetForm | None = None,
) -> dict[str, Any]:
    """Раздел «Серость в Google»: набор условий, кнопки, форма замера, последний
    замер и история."""
    sets = list(GrayTermSet.objects.all())
    top_geo = languages.top_geo_of(site.pk)
    choice = gray_scan.choose(site, sets, request.session.get(GRAY_LANGUAGE_SESSION), top_geo)
    current = choice.term_set
    # «Авто» в выборе — какой набор взялся бы по языку площадки.
    auto = gray_scan.choose(site, sets, None, top_geo).term_set
    terms = current.terms if current is not None else []
    zones = gray_zones()
    total_query = gray_scan.total_query(site.domain)
    gray_query = gray_scan.gray_query(site.domain, terms) if terms else ""
    rows = []
    for scan in site.gray_scans.order_by("-checked_at", "-pk")[:GRAY_HISTORY]:
        zone = gray_scan.zone_of(scan.ratio, zones)
        breakdown = scan.breakdown or {}
        source = str(breakdown.get("source") or "")
        language = str(breakdown.get("language") or "")
        rows.append(
            {
                "when": f"{timezone.localtime(scan.checked_at):%d.%m.%Y %H:%M}",
                "day": _day(scan.checked_at),
                "percent": gray_scan.percent_text(scan.ratio),
                "zone": zone,
                "zone_title": gray_scan.ZONE_TITLES[zone] if zone else "",
                "total": gray_scan.count_text(scan.total_indexed),
                "gray": gray_scan.count_text(scan.gray_hits),
                "over_total": bool(breakdown.get("over_total")),
                "source": GRAY_SOURCES.get(source, source or "—"),
                "language": languages.language_name(language) if language else "",
                "flag": countries.flag_html(gray_scan.language_flag(language)),
                "samples": scan.sample_urls or [],
            }
        )
    words = gray_scan.word_count(gray_query)
    user = request.user
    return {
        "total_query": total_query,
        "gray_query": gray_query,
        "total_url": gray_scan.google_url(total_query),
        "gray_url": gray_scan.google_url(gray_query) if gray_query else "",
        "words": words,
        "word_limit": gray_scan.GOOGLE_WORD_LIMIT,
        "too_long": words > gray_scan.GOOGLE_WORD_LIMIT,
        "zones": zones,
        "current": _gray_set_row(current) if current is not None else None,
        "auto": _gray_set_row(auto) if auto is not None else None,
        "reason": choice.reason,
        "picked": choice.picked,
        "sets": sorted(
            (_gray_set_row(term_set) for term_set in sets), key=lambda row: str(row["name"])
        ),
        "languages": [
            {"code": code, "name": name, "flag": gray_scan.language_flag(code) or ""}
            for code, name in GRAY_LANGUAGE_CHOICES
        ],
        "can_add_set": user.has_perm("sites.add_graytermset"),
        "can_change_set": user.has_perm("sites.change_graytermset"),
        "can_delete_set": user.has_perm("sites.delete_graytermset"),
        "add_editor": _gray_editor(
            set_form,
            None,
            # Новый набор — сразу на языке площадки: его чаще всего и не хватает.
            languages.site_language(site, top_geo)[0] or "",
            "",
        ),
        "edit_editor": _gray_editor(
            set_form,
            current,
            current.language if current is not None else "",
            "\n".join(terms),
        ),
        "language_url": reverse("admin:sites_site_card_gray_language", args=[site.pk]),
        "set_url": reverse("admin:sites_site_card_gray_set", args=[site.pk]),
        "set_delete_url": reverse("admin:sites_site_card_gray_set_delete", args=[site.pk]),
        "save_url": reverse("admin:sites_site_card_gray", args=[site.pk]),
        "form": form or GrayReadingForm(),
        "latest": rows[0] if rows else None,
        "history": rows,
    }


def _gray_editor(
    form: GrayTermSetForm | None, term_set: GrayTermSet | None, language: str, terms: str
) -> dict[str, object]:
    """Поля редактора набора: после ошибки в этом редакторе — введённое и ошибки."""
    if form is not None and form.original == term_set:
        return {
            "language": form.data.get("language", ""),
            "terms": form.data.get("terms", ""),
            "errors": [error for errors in form.errors.values() for error in errors],
        }
    return {"language": language, "terms": terms, "errors": []}


def _gray_set_row(term_set: GrayTermSet) -> dict[str, object]:
    language = term_set.language
    return {
        "language": language,
        "name": languages.language_name(language),
        "flag": gray_scan.language_flag(language) or "",
        "count": len(term_set.terms),
    }


# Ряды кнопок статуса площадки: путь площадки, отказы, аудит (ADR-047).
# С какого статуса начинается новая строка кнопок: «не взяли» · путь в работу · отказы.
# Девять кнопок в один ряд делают панель шире экрана.
SITE_STATUS_ROWS = (WorkStatus.IN_WORK, WorkStatus.DISCARDED)
# Свой статус площадки (ADR-073) — пока размещений продукта нет. В работу берут
# «Взять в размещение», дальше статус ведут размещения.
OWN_STATUSES = (WorkStatus.NEW, WorkStatus.VIEWED, *status_chips.STOPS)
WORKING_LABEL = "Работаем — по размещениям"


def decision_choices(status: str, placements: Sequence[Placement]) -> list[tuple[str, str]]:
    """Кнопки решения по площадке у продукта (ADR-073).

    Размещений нет — свой статус: Новая, Просмотрено и «больше не работаем».
    Размещения есть — статус идёт за ними: «Работаем — по размещениям» и
    «больше не работаем»; «работаем» после «больше не работаем» ставит статус
    по размещениям (`repeat.implied_status`). Нынешний статус, которого среди
    кнопок нет (старые данные: «В работе» без размещений), остаётся кнопкой —
    правка одного комментария его не меняет.
    """
    stops = [(str(choice), str(choice.label)) for choice in status_chips.STOPS]
    if placements:
        work = status if status not in status_chips.STOPS else repeat.implied_status(placements)
        return [(str(work), WORKING_LABEL), *stops]
    own = [(str(choice), str(choice.label)) for choice in (WorkStatus.NEW, WorkStatus.VIEWED)]
    if status and status not in OWN_STATUSES:
        own.append((status, str(WorkStatus(status).label)))
    return [*own, *stops]


def decision_label(status: str, placements: bool) -> str:
    """Кнопка решения в карточке площадки: по размещениям — «больше не работаем»."""
    if not placements:
        return "Сменить статус"
    return "Сменить решение" if status in status_chips.STOPS else "Больше не работаем…"


class DecisionForm(forms.ModelForm):  # type: ignore[type-arg]
    """Решение по площадке: статус кнопками по порядку и комментарий.

    Панель «Решение по площадке» в «Площадках» и полная форма решения
    (`ProductSiteAdmin.form`). Кнопки — по размещениям продукта на площадке
    (`decision_choices`, ADR-073).
    """

    class Meta:
        model = ProductSite
        fields = ("status", "comment")
        widgets: ClassVar[dict[str, forms.Widget]] = {
            "status": ChoiceButtons(rows=SITE_STATUS_ROWS),
            "comment": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        row = self.instance
        self.placements = repeat.of_site(row.site_id, row.product_id) if row.pk is not None else []
        if "status" in self.fields:
            self.fields["status"].choices = decision_choices(  # type: ignore[attr-defined]
                row.status, self.placements
            )


@admin.register(ProductSite)
class ProductSiteAdmin(RecordAdmin):
    """Решения по площадкам: статус площадки у продукта (ADR-030).

    В «Площадках» статус открывает решение панелью справа (`decision_view`,
    seo/panel.js, E9-11); полная форма — здесь, с теми же кнопками статуса.
    """

    form = DecisionForm
    list_display = ("site", "product", "status", "imported_undecided", "updated_at")
    list_filter = (WorkingProductFilter, "status", "imported_undecided")
    search_fields = ("site__domain",)
    readonly_fields = ("site", "product", "created_at", "updated_at")
    list_select_related = ("site", "product")

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        # Решение — часть карточки площадки: под её блокировкой (ADR-077) — только
        # просмотр, как и у чужого продукта.
        if not self._may_change(request, obj):
            return False
        return obj is None or locks.blocker(request, locks.site_key(obj.site_id)) is None

    def _may_change(self, request: HttpRequest, obj: Any = None) -> bool:
        # Решение другого продукта — только просмотр (ADR-073): меняют, переключив
        # продукт в шапке, — чтобы не задеть его случайно.
        if obj is not None and obj.product_id != working_product_id(request):
            return False
        return super().has_change_permission(request, obj)

    def changeform_view(
        self,
        request: HttpRequest,
        object_id: str | None = None,
        form_url: str = "",
        extra_context: dict[str, Any] | None = None,
    ) -> Any:
        if object_id is not None:
            row = ProductSite.objects.filter(pk=_number(object_id)).first()
            if row is not None and self._may_change(request, row):
                key = locks.site_key(row.site_id)
                holder = locks.claim(request, key)
                if holder is not None and request.method == "POST":
                    return locks.refused(request, key, holder, request.get_full_path())
        return super().changeform_view(request, object_id, form_url, extra_context)

    def render_change_form(
        self,
        request: HttpRequest,
        context: dict[str, Any],
        add: bool = False,
        change: bool = False,
        form_url: str = "",
        obj: Any = None,
    ) -> HttpResponse:
        if obj is not None:
            context["seo_lock"] = locks.marker(request, locks.site_key(obj.site_id))
        return super().render_change_form(request, context, add, change, form_url, obj)

    def formfield_for_dbfield(
        self, db_field: "models.Field[Any, Any]", request: HttpRequest, **kwargs: Any
    ) -> forms.Field | None:
        if db_field.name == "status":
            kwargs["widget"] = ChoiceButtons(rows=SITE_STATUS_ROWS)
        return super().formfield_for_dbfield(db_field, request, **kwargs)

    def save_model(self, request: HttpRequest, obj: ProductSite, form: Any, change: bool) -> None:
        super().save_model(request, obj, form, change)
        _note_rejection(request, obj, form.changed_data)

    def get_urls(self) -> list[URLPattern]:
        own = [
            path(
                "<int:object_id>/decision/",
                self.admin_site.admin_view(self.decision_view),
                name="sites_productsite_decision",
            ),
        ]
        return own + super().get_urls()

    def decision_view(self, request: HttpRequest, object_id: int) -> HttpResponse:
        """Решение панелью: GET — форма, POST — сохранить.

        Панель (заголовок X-Seo-Partial) получает только форму, после записи —
        JSON с подписью для сообщения; строку списка панель обновит сама.
        Без скрипта — полная форма решения.
        """
        row = get_object_or_404(ProductSite.objects.select_related("site", "product"), pk=object_id)
        change_url = reverse("admin:sites_productsite_change", args=[row.pk])
        if not is_partial(request):
            return HttpResponseRedirect(change_url)
        if not self._may_change(request, row):
            return HttpResponse(status=403)
        # Решение — часть карточки площадки: открыли — её блокировка за этим
        # человеком (ADR-077). Держит другой — форма только для просмотра, запись
        # не проходит.
        key = locks.site_key(row.site_id)
        holder = locks.claim(request, key)
        if holder is not None and request.method == "POST":
            return locks.refused(request, key, holder, change_url)
        seo_lock = locks.marker(request, key)
        form = DecisionForm(request.POST or None, instance=row)
        if seo_lock["text"]:
            for field in form.fields.values():
                field.disabled = True
        if request.method == "POST" and form.is_valid():
            form.save()
            _note_rejection(request, row, form.changed_data)
            label = f"{row.site.domain} · {row.product.name} — {row.get_status_display()}"
            return JsonResponse({"saved": True, "message": label})
        # Решение — часть вкладки «Площадка» (ADR-073): те же вкладки сверху; при
        # размещениях — их фишки, без них — «Взять в размещение».
        cell = status_chips.product_cells(row.site_id).get(row.product_id)
        may_take = (
            not form.placements
            and row.status != WorkStatus.BLACKLISTED
            and request.user.has_perm("placements.add_placement")
        )
        context = {
            "form": form,
            "row": row,
            "action_url": reverse("admin:sites_productsite_decision", args=[row.pk]),
            "panel_title": f"{row.site.domain} · {row.product.name}",
            "panel_sub": "Решение по площадке",
            "panel_tabs": repeat.tabs(
                row.site_id,
                row.product_id,
                "site",
                can_add=request.user.has_perm("placements.add_placement"),
                can_delete=request.user.has_perm("placements.delete_placement"),
            ),
            "placement_chips": status_chips.cell_html(cell)
            if cell is not None and cell.placements
            else "",
            "take_url": other_products.add_url(row.site_id, row.product_id) if may_take else "",
            "panel_full_url": change_url,
            "panel_can_save": not seo_lock["text"],
            "seo_lock": seo_lock,
        }
        # Ошибка в форме — та же форма с подсказками, код 200, как у формы записи.
        return TemplateResponse(request, "admin/sites/productsite/decision_body.html", context)


class SellerForm(forms.ModelForm):  # type: ignore[type-arg]
    """Карточка продавца: валюта прайсов — выбором, а не руками (E1-24).

    Поле в базе — три буквы, и в форме это был обычный ввод: код приходилось
    угадывать («доллар», «USD», «usd»). Теперь список известных валют плюс та,
    что уже стоит у продавца, — чужое значение из старых данных не пропадёт.

    Валюта — запасной вариант: она подставляется в выбор на шаге «Колонки»,
    если в файле нигде нет знака валюты (ADR-043). У новой записи подставляется
    умолчание поля модели.
    """

    currency = forms.ChoiceField(
        label="Валюта прайсов",
        choices=(),
        widget=forms.Select(attrs={"data-search": "Найти валюту…"}),
    )

    class Meta:
        model = Seller
        fields = ("name", "currency", "contacts", "notes", "metrics_trusted")

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        own = (self.instance.currency or "").upper()
        codes = sorted({*offers.CURRENCIES, own} - {""})
        self.fields["currency"].choices = [(code, code) for code in codes]  # type: ignore[attr-defined]
        # У формы без записи Django не заполняет initial, а объявленное поле не
        # наследует умолчание модели само. Берём его у модели, чтобы «EUR» не
        # был записан в двух местах.
        self.initial.setdefault("currency", own)


@admin.register(Seller)
class SellerAdmin(RecordAdmin):
    """Продавцы (ADR-041, ADR-043). Collaborator — тоже продавец, его заводит миграция.

    Счета продавца (E1-14, ADR-055): в списке — к оплате и заплачено, в карточке —
    неоплаченные счета и ссылки на все счета и на новый.
    """

    form = SellerForm
    panel = True
    list_display = (
        "name_cell",
        "currency",
        "sites_count",
        "working_count",
        "last_price",
        "due_cell",
        "paid_cell",
        "metrics_trusted",
        "contacts",
    )
    # Запись открывает имя в первой колонке (`name_cell`), а не обёртка Django:
    # рядом с именем звезда оценки, а вложенные в ссылку кнопки недопустимы (E1-24).
    list_display_links = None
    list_editable = ("metrics_trusted",)
    search_fields = ("name",)
    fields = ("name", "currency", "contacts", "notes", "metrics_trusted", "is_collaborator")
    readonly_fields = ("is_collaborator", "invoices_block")

    class Media:
        css: ClassVar[dict[str, tuple[Css, ...]]] = {
            "all": (Css("seo/offers.css"), Css("seo/status-history.css"), Css("seo/invoices.css"))
        }

    def get_fields(self, request: HttpRequest, obj: Any = None) -> Any:
        fields = tuple(super().get_fields(request, obj))
        fields = tuple(field for field in fields if field != "invoices_block")
        return (*fields, "invoices_block") if obj is not None else fields

    actions = ("merge_action",)

    @admin.action(description="Объединить продавцов…", permissions=["change"])
    def merge_action(
        self, request: HttpRequest, queryset: models.QuerySet[Seller]
    ) -> HttpResponse | None:
        """Отмеченные продавцы — на экран слияния: дубли из разных выгрузок."""
        ids = sorted(queryset.values_list("pk", flat=True))
        if len(ids) < 2:
            self.message_user(request, "Отметьте хотя бы двоих.", messages.WARNING)
            return None
        chosen = "&".join(f"id={pk}" for pk in ids)
        return HttpResponseRedirect(f"{reverse('admin:sites_seller_merge')}?{chosen}")

    def render_change_form(
        self,
        request: HttpRequest,
        context: dict[str, Any],
        add: bool = False,
        change: bool = False,
        form_url: str = "",
        obj: Any = None,
    ) -> HttpResponse:
        """Звезда оценки у имени продавца в карточке (E1-24).

        Два места: подзаголовок полной страницы и шапка панели — карточку
        открывают и так, и так.
        """
        if obj is not None:
            marks = rating.seller_marks([obj.pk], request.user)
            average, count, mine = marks.get(obj.pk, (None, 0, None))
            star = rating_html(
                reverse("admin:sites_seller_rate", args=[obj.pk]),
                average,
                count,
                mine,
                "продавца",
            )
            context["rating_star"] = star
            context["panel_title_tools"] = star
            if not obj.is_collaborator and request.user.has_perm("sites.add_upload"):
                context["panel_upload_price_url"] = (
                    f"{reverse('admin:sites_upload_add')}?kind=price_list&seller={obj.pk}"
                )
        return super().render_change_form(request, context, add, change, form_url, obj)

    def get_urls(self) -> list[URLPattern]:
        own = [
            path(
                "merge/",
                self.admin_site.admin_view(self.merge_view),
                name="sites_seller_merge",
            ),
            path(
                "<int:object_id>/rate/",
                self.admin_site.admin_view(require_POST(self.rate_view)),
                name="sites_seller_rate",
            ),
        ]
        return own + super().get_urls()

    def rate_view(self, request: HttpRequest, object_id: int) -> HttpResponse:
        """Оценка продавца звёздочкой (E1-24) — как у площадок (ADR-064)."""
        seller = get_object_or_404(Seller, pk=object_id)
        if not self.has_change_permission(request, seller):
            return JsonResponse({"error": "Нет прав на изменение."}, status=403)
        try:
            value = rating.clean_value(request.POST.get("value"))
        except ValueError:
            return JsonResponse({"error": "Оценка — от 1 до 5 звёзд."}, status=400)
        rating.set_seller_rating(seller, request.user, value)
        average, count = rating.seller_summary(seller)
        return JsonResponse(
            {
                "average": str(average) if average is not None else None,
                "count": count,
                "mine": value,
                "title": rating_title(average, count, value, "продавца"),
            }
        )

    @admin.display(description="имя", ordering="name")
    def name_cell(self, obj: Seller) -> SafeString:
        """Имя со звездой оценки слева — как у домена в «Площадках» (E1-24).

        Ссылку на запись рисуем сами, а обёртку Django снимаем
        (`list_display_links = None`): иначе звезда оказывается внутри ссылки,
        и нажатие на неё уводит на карточку. Вложенная кнопка в ссылке и сама
        по себе недопустима.
        """
        return format_html(
            '{}<a href="{}" title="Карточка продавца">{}</a>',
            rating_html(
                reverse("admin:sites_seller_rate", args=[obj.pk]),
                getattr(obj, "rating_avg", None),
                getattr(obj, "rating_count", 0) or 0,
                getattr(obj, rating.MINE, None),
                "продавца",
            ),
            reverse("admin:sites_seller_change", args=[obj.pk]),
            obj.name,
        )

    def merge_view(self, request: HttpRequest) -> HttpResponse:
        """Граф слияния: клик по узлу делает его главным, наведение — карточка.

        GET — граф и предпросмотр, POST — само слияние одной транзакцией.
        """
        if not self.has_change_permission(request):
            return HttpResponse(status=403)
        ids = [int(value) for value in request.GET.getlist("id") if value.isdigit()]
        chosen = sellers.facts(ids)
        back = reverse("admin:sites_seller_changelist")
        if len(chosen) < 2:
            self.message_user(request, "Отметьте хотя бы двоих продавцов.", messages.WARNING)
            return HttpResponseRedirect(back)
        if request.method == "POST":
            return self._merge(request, chosen, back)
        context = {
            **self.admin_site.each_context(request),
            "title": "Объединить продавцов",
            "opts": self.opts,
            "facts": chosen,
            "nodes": _merge_nodes(chosen),
            "suggested": max(chosen, key=lambda item: item.weight).seller.pk,
            "currencies": sorted({item.seller.currency for item in chosen}),
            "back_url": back,
        }
        return TemplateResponse(request, "admin/sites/seller/merge.html", context)

    def _merge(self, request: HttpRequest, chosen: list[sellers.Facts], back: str) -> HttpResponse:
        by_id = {item.seller.pk: item.seller for item in chosen}
        target = by_id.get(_int(request.POST.get("target")))
        skipped = {_int(value) for value in request.POST.getlist("skip")}
        if target is None:
            self.message_user(request, "Выберите главного продавца.", messages.WARNING)
            return HttpResponseRedirect(request.get_full_path())
        sources = [s for pk, s in by_id.items() if pk != target.pk and pk not in skipped]
        try:
            report = sellers.merge(
                target,
                sources,
                delete_sources=request.POST.get("keep") != "yes",
                currency=request.POST.get("currency") or None,
            )
        except sellers.MergeError as error:
            self.message_user(request, str(error), messages.ERROR)
            return HttpResponseRedirect(request.get_full_path())
        text = (
            f"Объединено в «{report.target.name}»: цен — {report.prices}"
            f" (дублей схлопнуто {report.duplicates}), размещений — {report.placements},"
            f" счетов — {report.invoices}, замеров — {report.metrics},"
            f" загрузок — {report.uploads}."
        )
        if report.deleted:
            text += f" Слитых продавцов удалено: {len(report.sources)}."
        self.message_user(request, text, messages.SUCCESS)
        return HttpResponseRedirect(back)

    def get_queryset(self, request: HttpRequest) -> models.QuerySet[Seller]:
        # Счётчики одним запросом на весь список, а не запросом на строку.
        working = (
            Site.objects.filter(price__seller=OuterRef("pk"))
            .order_by()
            .values("price__seller")
            .annotate(total=Count("pk"))
            .values("total")
        )
        queryset: models.QuerySet[Seller] = super().get_queryset(request)
        # Оценка продавца (E1-24): среднее и своя — подзапросами.
        queryset = rating.with_seller_rating(queryset, request.user)
        # Счета — одним запросом на страницу, суммы по валютам считает Python.
        live = Invoice.objects.exclude(status=InvoiceStatus.CANCELLED).only(
            "seller_id", "status", "amount_cents", "currency"
        )
        return queryset.annotate(
            sites_total=Count("prices__site", distinct=True),
            working_total=Subquery(working),
            last_price_at=Max("prices__checked_at"),
        ).prefetch_related(models.Prefetch("invoices", queryset=live, to_attr="live_invoices"))

    @admin.display(description="к оплате")
    def due_cell(self, obj: Any) -> str:
        summary = invoices.seller_money(obj.live_invoices)
        if not summary.due_count:
            return ""
        return f"{invoices.sums_text(summary.due)} · счетов: {summary.due_count}"

    @admin.display(description="заплачено по счетам")
    def paid_cell(self, obj: Any) -> str:
        return invoices.sums_text(invoices.seller_money(obj.live_invoices).paid)

    @admin.display(description="счета")
    def invoices_block(self, obj: Any) -> SafeString | str:
        """Неоплаченные счета, сколько заплачено; ссылки на все счета и на новый (E1-14)."""
        if obj is None or obj.pk is None:
            return "—"
        rows = list(
            Invoice.objects.filter(seller=obj)
            .exclude(status=InvoiceStatus.CANCELLED)
            .order_by("issued_on", "pk")
            .prefetch_related("items__placement__site")
        )
        summary = invoices.seller_money(rows)
        due = [
            (
                reverse("admin:placements_invoice_change", args=[invoice.pk]),
                f"{invoice.issued_on:%d.%m.%Y}",
                offers.money(invoice.amount_cents, invoice.currency),
                ", ".join(item.placement.site.domain for item in invoice.items.all()) or "—",
            )
            for invoice in rows
            if invoice.status == InvoiceStatus.ISSUED
        ]
        all_url = reverse("admin:placements_invoice_changelist") + f"?seller__id__exact={obj.pk}"
        new_url = reverse("admin:placements_invoice_add") + f"?seller={obj.pk}"
        paid = invoices.sums_text(summary.paid) or "—"
        return format_html(
            '<div class="seo-seller-invoices">'
            "<div>К оплате: <b>{}</b></div>{}"
            "<div>Заплачено по счетам: <b>{}</b>{}</div>"
            '<div class="seo-seller-invoice-links"><a href="{}">Все счета продавца</a>'
            ' · <a href="{}" data-panel>Новый счёт</a></div></div>',
            invoices.sums_text(summary.due) or "ничего",
            format_html(
                '<ul class="seo-status-list">{}</ul>',
                format_html_join(
                    "",
                    '<li><a href="{}" data-panel>{} · {}</a> <span class="seo-sub">{}</span></li>',
                    due,
                ),
            )
            if due
            else "",
            paid,
            format_html(' <span class="seo-sub">счетов: {}</span>', summary.paid_count)
            if summary.paid_count
            else "",
            all_url,
            new_url,
        )

    @admin.display(description="площадок с ценами", ordering="sites_total")
    def sites_count(self, obj: Any) -> int:
        return int(obj.sites_total)

    @admin.display(description="рабочих цен", ordering="working_total")
    def working_count(self, obj: Any) -> int:
        return int(obj.working_total or 0)

    @admin.display(description="последняя цена", ordering="last_price_at")
    def last_price(self, obj: Any) -> str:
        return _day(obj.last_price_at)


@admin.register(ExchangeRate)
class ExchangeRateAdmin(RecordAdmin):
    """Курсы ЕЦБ — только просмотр: их пишет задача раз в день (ADR-043)."""

    list_display = ("currency", "rate", "rate_date", "created_at")
    list_filter = ("currency",)
    ordering = ("-rate_date", "currency")

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False


class SiteSnapshotAdmin(SnapshotAdmin):
    """Снапшоты площадки: последний — среди замеров этой площадки."""

    snapshot_key: tuple[str, ...] = ("site_id",)
    autocomplete_fields: ClassVar[tuple[str, ...]] = ("site",)


@admin.register(SiteMetric)
class SiteMetricAdmin(SiteSnapshotAdmin):
    list_display = (
        "site",
        "dr",
        "organic_traffic",
        "total_keywords",
        "source",
        "seller",
        "checked_at",
    )
    list_filter = ("source", "seller")
    search_fields = ("site__domain",)
    list_select_related = ("site", "seller")
    autocomplete_fields = ("site", "seller")


class PriceSellerFilter(MultiChoiceFilter):
    """Продавцы предложений — галочками, можно отметить нескольких."""

    title = "продавец"
    parameter_name = "seller"

    def lookups(self, request: HttpRequest, model_admin: Any) -> list[tuple[str, str]]:
        sellers = Seller.objects.order_by("name").values_list("pk", "name")
        return [(str(pk), name) for pk, name in sellers]

    def narrow(self, queryset: Any, values: list[str]) -> Any:
        if not all(value.isdigit() for value in values):
            return queryset.none()
        return queryset.filter(seller_id__in=[int(value) for value in values])


class PriceFileFilter(MultiChoiceFilter):
    """Из какого файла цена: загрузка размещений пишет имя файла в «прочие данные».

    По нему разбирают последствия неудачной загрузки: отобрать её цены и удалить
    отмеченные, если загрузку уже не отменить (ADR-060, просьба 05.10.2026).
    """

    title = "из файла"
    parameter_name = "from_file"

    def lookups(self, request: HttpRequest, model_admin: Any) -> list[tuple[str, str]]:
        found = (
            SitePrice.objects.annotate(source_file=KT("extra__Цена из размещения"))
            .exclude(source_file__isnull=True)
            .values_list("source_file", flat=True)
            .distinct()
            .order_by("source_file")
        )
        return [(str(value), str(value)) for value in found]

    def narrow(self, queryset: Any, values: list[str]) -> Any:
        found = models.Q()
        for value in values:
            found |= models.Q(**{"extra__Цена из размещения": value})
        return queryset.filter(found)


@admin.register(SitePrice)
class SitePriceAdmin(SiteSnapshotAdmin):
    """Предложения продавцов. Новое — «Сохранить как новый объект» или «Добавить».

    Первая цена площадки становится рабочей сама; остальные ждут решения в
    карточке площадки или в «Площадках» (ADR-043).
    """

    list_display = (
        "site",
        "seller",
        "placement_type",
        "price",
        "link_type",
        "checked_at",
        "reviewed_at",
        "from_file",
    )
    list_filter = (
        PriceSellerFilter,
        "link_type",
        "placement_type",
        "source",
        "withdrawn",
        PriceFileFilter,
        ("checked_at", admin.DateFieldListFilter),
    )
    search_fields = ("site__domain", "seller__name")
    list_select_related = ("site", "seller")
    autocomplete_fields = ("site", "seller")
    snapshot_key = ("site_id", "seller_id", "placement_type")

    def get_readonly_fields(self, request: HttpRequest, obj: Any = None) -> tuple[str, ...]:
        return (*super().get_readonly_fields(request, obj), "reviewed_at")

    @admin.display(description="цена услуги", ordering="placement_cents")
    def price(self, obj: SitePrice) -> str:
        if obj.withdrawn:
            return "снята с продажи"  # снимок снятия цены не несёт (ADR-068)
        return offers.money(obj.placement_cents, obj.currency)

    @admin.display(description="из файла")
    def from_file(self, obj: SitePrice) -> str:
        """Файл загрузки, из которого цена: по нему её и отбирают фильтром."""
        return str((obj.extra or {}).get("Цена из размещения", ""))

    def save_model(self, request: HttpRequest, obj: SitePrice, form: Any, change: bool) -> None:
        if "link_type" in form.changed_data:
            obj.link_type_manual = True
        if not change:
            # Новое предложение ждёт решения; без рабочей цены — само станет ею.
            obj.reviewed_at = None
        super().save_model(request, obj, form, change)
        if not change and obj.site.price_id is None:
            offers.set_working_price(obj, author=request.user)


@admin.register(GrayScan)
class GrayScanAdmin(SiteSnapshotAdmin):
    list_display = ("site", "ratio", "gray_hits", "total_indexed", "method", "checked_at")
    search_fields = ("site__domain",)
    list_select_related = ("site",)


@admin.register(SiteAudit)
class SiteAuditAdmin(SiteSnapshotAdmin):
    list_display = ("site", "product", "verdict", "score", "author", "created_at")
    list_filter = (WorkingProductFilter, "verdict", "author")
    search_fields = ("site__domain",)
    list_select_related = ("site", "product")
    snapshot_key = ("site_id", "product_id")
    time_field = "created_at"


@admin.register(SiteList)
class SiteListAdmin(RecordAdmin):
    """Рабочие списки (ADR-033). Создаёт их импорт; здесь — обзор и имя."""

    panel = True
    list_display = (
        "name",
        "sites_count",
        "first_seen_count",
        "ahrefs_link",
        "source",
        "created_at",
    )
    search_fields = ("name",)
    readonly_fields = ("created_at", "sites_count", "first_seen_count")

    def get_urls(self) -> list[URLPattern]:
        view = self.admin_site.admin_view
        own = [
            path(
                "<int:list_id>/ahrefs/",
                view(require_GET(self.ahrefs_view)),
                name="sites_sitelist_ahrefs",
            ),
        ]
        return own + super().get_urls()

    def ahrefs_view(self, request: HttpRequest, list_id: int) -> HttpResponse:
        """«Домены для Ahrefs»: части по 500, файл части (?part=N) или все архивом (?zip=1)."""
        site_list = get_object_or_404(SiteList, pk=list_id)
        all_parts = ahrefs_domains.parts(site_list)
        part = request.GET.get("part")
        if part:
            chosen = next((p for p in all_parts if str(p.number) == part), None)
            if chosen is None:
                return HttpResponseRedirect(request.path)
            return attachment(chosen.text().encode(), chosen.file_name(site_list), "text/plain")
        if request.GET.get("zip") and all_parts:
            name, content = ahrefs_domains.archive(site_list, all_parts)
            return attachment(content, name, "application/zip")
        context = {
            **self.admin_site.each_context(request),
            "title": f"Домены для Ahrefs: {site_list.name}",
            "opts": self.model._meta,
            "site_list": site_list,
            "parts": all_parts,
            "total": sum(len(p.domains) for p in all_parts),
            "part_size": ahrefs_domains.PART_SIZE,
            "sites_url": reverse("admin:sites_productsitelatest_changelist")
            + f"?list={site_list.pk}",
            "upload_url": reverse("admin:sites_upload_add"),
        }
        return TemplateResponse(request, "admin/sites/sitelist/ahrefs.html", context)

    def get_queryset(self, request: HttpRequest) -> models.QuerySet[SiteList]:
        # Счётчики одним запросом на весь список, а не запросом на строку.
        queryset: models.QuerySet[SiteList] = super().get_queryset(request)
        return queryset.annotate(
            sites_total=Count("items"),
            first_seen_total=Count("items", filter=Q(items__first_seen=True)),
        )

    @admin.display(description="площадок", ordering="sites_total")
    def sites_count(self, obj: Any) -> str:
        # Ведёт на рабочий экран «Площадки» с этим списком в фильтре, а не в
        # служебную таблицу строк списка — её нет в меню (E9-08).
        url = reverse("admin:sites_productsitelatest_changelist") + f"?list={obj.pk}"
        return format_html('<a href="{}">{}</a>', url, obj.sites_total)

    @admin.display(description="впервые в базе", ordering="first_seen_total")
    def first_seen_count(self, obj: Any) -> int:
        return int(obj.first_seen_total)

    @admin.display(description="Ahrefs")
    def ahrefs_link(self, obj: Any) -> SafeString:
        url = reverse("admin:sites_sitelist_ahrefs", args=[obj.pk])
        return format_html('<a href="{}">{}</a>', url, "Домены для Ahrefs")


@admin.register(SiteListItem)
class SiteListItemAdmin(RecordAdmin):
    """Площадки списка — только просмотр: в список их добавляет импорт."""

    list_display = ("site", "site_list", "first_seen", "added_at")
    list_filter = ("site_list", "first_seen")
    search_fields = ("site__domain",)
    list_select_related = ("site", "site_list")

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False


# ---------- «Площадки»: рабочий экран поверх v_product_site_latest ----------


def _euros(cents: int | None) -> str:
    """Евроценты — в евро для показа: 12000 → «€120», 12050 → «€120.50»."""
    return offers.money(cents, "EUR")


class ProductFilter(admin.SimpleListFilter):
    """Продукт одного экрана: пункта «все» нет, без выбора — рабочий (ADR-057).

    Остался у «Анкоров», где доли считаются по одному продукту. В «Площадках»
    продукт строк задаёт шапка, а фильтр сужает по «другим продуктам»
    (`ProductFrameFilter`, E1-19).
    """

    title = "продукт"
    parameter_name = "product"

    def lookups(self, request: HttpRequest, model_admin: Any) -> list[tuple[str, str]]:
        self.working = working_product_id(request)
        return [(str(pk), name) for pk, name, _ in products_of(request)]

    def value(self) -> str | None:
        value = super().value()
        if not value and self.lookup_choices:
            known = any(pk == str(self.working) for pk, _ in self.lookup_choices)
            value = str(self.working) if known else self.lookup_choices[0][0]
            # Запоминаем, чтобы не спрашивать базу второй раз при отрисовке.
            self.used_parameters[self.parameter_name] = value
        return str(value) if value is not None else None

    def queryset(self, request: HttpRequest, queryset: models.QuerySet[Any]) -> Any:
        value = self.value()
        if value is None:
            return queryset
        return queryset.filter(product_id=int(value)) if value.isdigit() else queryset.none()

    def choices(self, changelist: Any) -> Iterator[Any]:
        # Первый пункт Django — «Все»; у нас без выбора — продукт по умолчанию.
        choices = super().choices(changelist)
        next(choices)
        yield from choices


class ProductFrameFilter(FrameProductFilter):
    """Продукт «Площадок»: строки — рабочего продукта, выбор сужает по размещениям.

    Параметр адреса прежний (`product`): старые ссылки и наборы «Моих
    фильтров» открываются, только читаются теперь как сужение (ADR-063).
    """

    parameter_name = "product"


class SiteListFilter(Remembering, admin.SimpleListFilter):
    """Рабочий список (ADR-033). Без выбора — тот, что выбирали в прошлый раз,
    а не выбирали ни разу — все площадки (E1-19).

    В выпадающем — последние списки по настройке `SITE_LIST_FILTER`: каждая
    загрузка заводит список, и он рос бы без конца. Выбранный старый список
    остаётся в выпадающем, остальные — пунктом «Старые списки…» на экране
    «Рабочие списки».
    """

    title = "список"
    parameter_name = "list"
    ALL = "all"
    older_url: str | None = None

    def lookups(self, request: HttpRequest, model_admin: Any) -> list[tuple[str, str]]:
        # Списков — десятки за месяц: все одним запросом, отбор — здесь же.
        lists = list(SiteList.objects.order_by("-created_at", "-pk").values_list("pk", "name"))
        recent = site_list_filter_recent()
        shown = lists if recent is None else lists[:recent]
        if len(shown) < len(lists):
            chosen = self.last_choice()
            shown += [item for item in lists[len(shown) :] if str(item[0]) == chosen]
            self.older_url = reverse("admin:sites_sitelist_changelist")
        return [*((str(pk), name) for pk, name in shown), (self.ALL, "Все площадки")]

    def value(self) -> str:
        value = self.last_choice()
        known = {lookup for lookup, _ in self.lookup_choices}
        if value is None or (self.url_value is None and value not in known):
            # Запомненный список могли удалить — тогда снова все площадки. Мусор
            # в адресе остаётся мусором: список на него покажет пусто.
            value = self.ALL
        self.used_parameters[self.parameter_name] = value
        return value

    def queryset(self, request: HttpRequest, queryset: models.QuerySet[Any]) -> Any:
        value = self.value()
        self.keep(value)
        if value == self.ALL:
            return queryset
        if not value.isdigit():
            return queryset.none()
        in_list = SiteListItem.objects.filter(site_list_id=int(value)).values("site_id")
        return queryset.filter(site_id__in=in_list)

    def choices(self, changelist: Any) -> Iterator[Any]:
        # «Все площадки» — свой пункт в конце списка, штатное «Все» не нужно.
        choices = super().choices(changelist)
        next(choices)
        yield from choices
        if self.older_url is not None:
            # Не фильтр, а переход: выпадающий открывает адрес пункта (soft-nav.js).
            yield {"selected": False, "query_string": self.older_url, "display": "Старые списки…"}


class WorkedFilter(admin.SimpleListFilter):
    """«Уже работали / новые для нас» — по выбранному продукту (ADR-033).

    Уже работали: статус не «Новая», был аудит под продукт или есть
    размещение продукта в любом статусе. Размещение другого продукта сюда
    не входит — оно видно в колонке «другие продукты».
    """

    title = "уже работали"
    parameter_name = "worked"
    YES, NO = "yes", "no"

    def lookups(self, request: HttpRequest, model_admin: Any) -> list[tuple[str, str]]:
        return [(self.YES, "Уже работали"), (self.NO, "Новые для нас")]

    def queryset(self, request: HttpRequest, queryset: models.QuerySet[Any]) -> Any:
        if self.value() not in (self.YES, self.NO):
            return queryset
        placed = Placement.objects.filter(
            site_id=OuterRef("site_id"), product_id=OuterRef("product_id")
        )
        worked = ~Q(status=WorkStatus.NEW) | Q(audited_at__isnull=False) | Exists(placed)
        return queryset.filter(worked) if self.value() == self.YES else queryset.exclude(worked)


class RefsFilter(admin.SimpleListFilter):
    """«Ссылаются на нас» — по выгрузке Ahrefs «Referring domains» продукта (ADR-051).

    Без выбора площадки, которые уже ссылаются на продукт, скрыты: второй
    ссылкой с того же домена не выиграть. Ссылка пропала — дата Lost у Ahrefs
    или домена нет в новой выгрузке продукта: такие видны, их можно выбрать.
    Домен — точное совпадение. У продукта без выгрузки скрывать нечего.
    """

    title = "ссылаются на нас"
    parameter_name = "refs"
    HIDE, ONLY, LOST, ALL = "hide", "only", "lost", "all"

    def lookups(self, request: HttpRequest, model_admin: Any) -> list[tuple[str, str]]:
        return [
            (self.HIDE, "Скрыть"),
            (self.ONLY, "Только они"),
            (self.LOST, "Ссылка пропала"),
            (self.ALL, "Показать все"),
        ]

    def value(self) -> str | None:
        value = super().value()
        if not value:
            value = self.HIDE
            # Запоминаем, чтобы пункт по умолчанию был выбран и в колонке фильтров.
            self.used_parameters[self.parameter_name] = value
        return str(value)

    def queryset(self, request: HttpRequest, queryset: models.QuerySet[Any]) -> Any:
        value = self.value()
        if value == self.ALL:
            return queryset
        if value == self.ONLY:
            return queryset.filter(pk__in=_ref_rows(linking=True))
        if value == self.LOST:
            return queryset.filter(pk__in=_ref_rows(linking=False))
        return queryset.exclude(pk__in=_ref_rows(linking=True))

    def choices(self, changelist: Any) -> Iterator[Any]:
        # Первый пункт Django — «Все»; у нас без выбора — «Скрыть», «Показать все» — свой.
        choices = super().choices(changelist)
        next(choices)
        yield from choices


def _ref_rows(*, linking: bool) -> Subquery:
    """Строки «Площадок» (id `product_sites`), чей домен в списке продукта (ADR-051).

    Подзапрос по таблицам, а не по представлению «Площадок»: `Exists` по
    представлению сразу после записи выгрузки, пока у таблицы нет статистики,
    Postgres перебирал все домены на каждую площадку — «Площадки» 6 с вместо
    0,5 с (замер E1-09). Подзапрос считается один раз.
    """
    refs = ProductRefDomain.objects.filter(
        product_id=OuterRef("product_id"), domain=OuterRef("site__domain")
    )
    linking_now = Q(lost_at__isnull=True, missing_since__isnull=True)
    refs = refs.filter(linking_now) if linking else refs.exclude(linking_now)
    return Subquery(ProductSite.objects.filter(Exists(refs)).values("pk"))


class SaleFilter(admin.SimpleListFilter):
    """«Снятые с продажи» (ADR-068): ни рабочей цены, ни текущих предложений.

    Без выбора такие скрыты — купить их не у кого (решение пользователя
    12.10.2026). История площадки остаётся: «Только они» и «Показать все».
    """

    title = "снятые с продажи"
    parameter_name = "sale"
    HIDE, ONLY, ALL = "hide", "only", "all"

    def lookups(self, request: HttpRequest, model_admin: Any) -> list[tuple[str, str]]:
        return [(self.HIDE, "Скрыть"), (self.ONLY, "Только они"), (self.ALL, "Показать все")]

    def value(self) -> str | None:
        value = super().value()
        if not value:
            value = self.HIDE
            # Запоминаем, чтобы пункт по умолчанию был выбран и в колонке фильтров.
            self.used_parameters[self.parameter_name] = value
        return str(value)

    def queryset(self, request: HttpRequest, queryset: models.QuerySet[Any]) -> Any:
        value = self.value()
        if value == self.ALL:
            return queryset
        # Подзапросом по копии, как у «Ссылаются на нас»: снятых мало, список их
        # считается один раз, а не условием на каждую строку представления.
        gone = SiteLatest.objects.filter(withdrawn_at__isnull=False).values("site_id")
        if value == self.ONLY:
            return queryset.filter(site_id__in=gone)
        return queryset.exclude(site_id__in=gone)

    def choices(self, changelist: Any) -> Iterator[Any]:
        # Первый пункт Django — «Все»; у нас без выбора — «Скрыть», «Показать все» — свой.
        choices = super().choices(changelist)
        next(choices)
        yield from choices


class OffersFilter(admin.SimpleListFilter):
    """Разбор цен (ADR-043): что пришло нового, где дешевле, у кого нет цены."""

    title = "предложения"
    parameter_name = "offers"

    def lookups(self, request: HttpRequest, model_admin: Any) -> list[tuple[str, str]]:
        return [
            ("pending", "Есть новые, не разобраны"),
            ("cheaper", "Есть дешевле рабочей"),
            ("noprice", "Нет рабочей цены"),
        ]

    def queryset(self, request: HttpRequest, queryset: models.QuerySet[Any]) -> Any:
        value = self.value()
        if value == "pending":
            return queryset.filter(offers_pending=True)
        if value == "cheaper":
            return queryset.filter(cheaper_id__isnull=False)
        if value == "noprice":
            return queryset.filter(price_id__isnull=True)
        return queryset


def _rows_without(
    own: admin.ListFilter, changelist: Any, request: HttpRequest
) -> models.QuerySet[Any]:
    """Строки списка со всеми фильтрами и поиском, кроме `own`, — для чисел у пунктов.

    Штатный способ — `changelist.get_queryset(request, exclude_parameters=...)`,
    как считает свои фасеты сама админка. Он собирает все фильтры страницы
    заново, а каждый из них спрашивает базу про свои пункты: это десять лишних
    запросов на экран. Поэтому берём уже собранные фильтры страницы и применяем
    их сами, без своего.
    """
    rows: models.QuerySet[Any] = changelist.root_queryset
    for spec in changelist.filter_specs:
        if spec is own:
            continue
        narrowed = spec.queryset(request, rows)
        if narrowed is not None:
            rows = narrowed
    if changelist.query:
        rows, _ = changelist.model_admin.get_search_results(request, rows, changelist.query)
    return rows.order_by()


class SellerFilter(MultiChoiceFilter):
    """Площадки, которые предлагает продавец: есть его текущее предложение.

    Снятое с продажи (ADR-068) предложением не считается: продавца, который
    площадку больше не продаёт, здесь у неё нет.

    Отметить можно нескольких сразу (галочки). У имени — сколько площадок
    продавца в списке при остальных выбранных фильтрах: «Athena Smith (12)».
    Продавцы без площадок в таком списке не показываются, кроме отмеченных.
    """

    title = "продавец"
    parameter_name = "seller"
    # Тема спрашивает пункты дважды за страницу (выпадающий список или
    # ссылками — по их числу), а считать площадки второй раз незачем.
    _counted: dict[int, int] | None = None

    def lookups(self, request: HttpRequest, model_admin: Any) -> list[tuple[str, str]]:
        sellers = Seller.objects.order_by("name").values_list("pk", "name")
        return [(str(pk), name) for pk, name in sellers]

    def choices(self, changelist: Any) -> "Iterator[_ListFilterChoices]":
        if self._counted is None:
            self._counted = self._counts(changelist)
        counts = self._counted
        picked = set(self.values())
        items = super().choices(changelist)
        yield next(items)  # «Все»
        for (value, _), choice in zip(self.lookup_choices, items, strict=True):
            count = counts.get(int(value), 0)
            # Продавца без площадок показываем, только если его отметили сами:
            # «отмечены все» по умолчанию — не причина показывать всю сорокапятку.
            if count or str(value) in picked:
                yield {**choice, "display": f"{choice['display']} ({count})"}

    def _counts(self, changelist: Any) -> dict[int, int]:
        """Продавец → площадок в списке со всеми фильтрами, кроме этого. Один запрос."""
        rows = _rows_without(self, changelist, self.request)
        # Цена продавца считается, если после неё он не снимал площадку с продажи
        # (ADR-068): так в одном запросе по таблице получаются ровно текущие
        # предложения. Подсчёт по представлению текущих предложений стоил втрое
        # дороже на каждый показ списка.
        withdrawn_later = SitePrice.objects.filter(
            site_id=OuterRef("site_id"),
            seller_id=OuterRef("seller_id"),
            placement_type=OuterRef("placement_type"),
            withdrawn=True,
            checked_at__gt=OuterRef("checked_at"),
        )
        found = (
            SitePrice.objects.filter(site_id__in=rows.values("site_id"), withdrawn=False)
            .exclude(Exists(withdrawn_later))
            .values("seller_id")
            .annotate(sites=Count("site_id", distinct=True))
            .values_list("seller_id", "sites")
        )
        return dict(found)

    def narrow(self, queryset: Any, values: list[str]) -> Any:
        if not all(value.isdigit() for value in values):
            return queryset.none()
        offered = SiteOffer.objects.filter(
            site_id=OuterRef("site_id"), seller_id__in=[int(value) for value in values]
        )
        return queryset.filter(Exists(offered))


class WritingFilter(admin.SimpleListFilter):
    """Пишет ли площадка статью сама: есть ли цена написания у рабочей цены."""

    title = "написание"
    parameter_name = "writing"

    def lookups(self, request: HttpRequest, model_admin: Any) -> list[tuple[str, str]]:
        return [("yes", "Площадка пишет сама"), ("no", "Пишем сами")]

    def queryset(self, request: HttpRequest, queryset: models.QuerySet[Any]) -> Any:
        if self.value() == "yes":
            return queryset.filter(writing_cents__isnull=False)
        if self.value() == "no":
            return queryset.filter(price_id__isnull=False, writing_cents__isnull=True)
        return queryset


class NotesFilter(admin.SimpleListFilter):
    title = "заметки"
    parameter_name = "notes"

    def lookups(self, request: HttpRequest, model_admin: Any) -> list[tuple[str, str]]:
        return [("yes", "Есть"), ("no", "Нет")]

    def queryset(self, request: HttpRequest, queryset: models.QuerySet[Any]) -> Any:
        if self.value() == "yes":
            return queryset.filter(notes_count__gt=0)
        if self.value() == "no":
            return queryset.filter(notes_count=0)
        return queryset


class PublishedFilter(admin.SimpleListFilter):
    """Есть ли опубликованные размещения выбранного продукта."""

    title = "размещения"
    parameter_name = "published"

    def lookups(self, request: HttpRequest, model_admin: Any) -> list[tuple[str, str]]:
        return [("yes", "Есть опубликованные"), ("no", "Нет опубликованных")]

    def queryset(self, request: HttpRequest, queryset: models.QuerySet[Any]) -> Any:
        if self.value() == "yes":
            return queryset.filter(placements_published__gt=0)
        if self.value() == "no":
            return queryset.filter(placements_published=0)
        return queryset


# Колонки региона (ADR-045): их нет в представлении, их добавляет get_queryset.
REGION_PARAMS = [
    f"{field}__range__{edge}"
    for field in (REGION_TRAFFIC, REGION_KEYWORDS)
    for edge in ("gte", "lte")
]


def _region(request: HttpRequest) -> str | None:
    """Выбранный регион — код страны строчными, или None — «Все»."""
    value = (request.GET.get(RegionFilter.parameter_name) or "").strip().lower()
    return value if len(value) == 2 and value.isalpha() else None


class RegionFilter(admin.SimpleListFilter):
    """Регион (ADR-045): колонки «трафик» и «ключи» страны и фильтры «от/до» по ним.

    Строки не отбирает. В списке — только страны, под которые загружали
    выгрузку Ahrefs по стране, с числом площадок: по топ-региону выгрузки
    «все страны» трафик других стран не узнать. «Все» — колонок региона нет.
    """

    title = "регион"
    parameter_name = "region"
    # Страны с флагами и поиском поверх выпадающего списка (seo/country-picker.js).
    template = "admin/sites/region_filter.html"

    def lookups(self, request: HttpRequest, model_admin: Any) -> list[tuple[str, str]]:
        rows = (
            SiteCountryMetric.objects.values("country")
            .annotate(sites=Count("site_id", distinct=True))
            .order_by("-sites", "country")
        )
        return [
            (
                row["country"],
                f"{countries.name(row['country'])} · {row['country'].upper()} ({row['sites']})",
            )
            for row in rows
        ]

    def queryset(self, request: HttpRequest, queryset: models.QuerySet[Any]) -> Any:
        return queryset

    def choices(self, changelist: Any) -> Iterator[Any]:
        # Другой регион — другие колонки: его «от/до» и сортировка сбрасываются.
        reset = ["o", *REGION_PARAMS]
        yield {
            "selected": self.value() is None,
            "query_string": changelist.get_query_string(remove=[self.parameter_name, *reset]),
            "display": "Все",
            "flag": countries.GLOBE,
            "search": "все all",
        }
        for lookup, title in self.lookup_choices:
            country = countries.get(lookup)
            yield {
                "selected": self.value() == lookup,
                "query_string": changelist.get_query_string(
                    {self.parameter_name: lookup}, remove=reset
                ),
                "display": title,
                "flag": countries.flag_code(lookup),
                "search": country.search if country else lookup,
            }


class SiteCountryFilter(MultiChoiceFilter):
    """Страна площадки (ADR-082, ADR-089): что о ней говорит каталог, загрузка или карточка.

    Не «Регион» (ADR-045): тот — трафик по странам из Ahrefs, строки не отбирает.
    Отметить можно несколько — «Бразилия» и «Португалия»; площадка подходит, если
    среди её стран есть любая из отмеченных. В пунктах — страны, которые есть у
    площадок базы, с числом площадок в списке, и «Не указана»: иначе, сняв одну
    страну, человек терял бы и все площадки, страна которых неизвестна.
    """

    title = "страна площадки"
    parameter_name = "country"
    unknown = "none"
    _counted: dict[str, int] | None = None

    def lookups(self, request: HttpRequest, model_admin: Any) -> list[tuple[str, str]]:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT DISTINCT unnest(countries) FROM sites"
                " WHERE NOT is_deleted AND countries IS NOT NULL"
            )
            present = {str(code) for (code,) in cursor.fetchall() if code}
        known = [(c.code, c.label) for c in countries.all_countries() if c.code in present]
        # Код не из справочника — не прячем: так его видно и можно исправить.
        odd = [(code, code.upper()) for code in sorted(present - {c for c, _ in known})]
        return [*known, *odd, (self.unknown, "Не указана")]

    @property
    def show_search(self) -> bool:
        # Поле поиска — по странам, что есть в списке, а не по всем площадкам базы.
        return len(self._counted or ()) >= self.search_from

    def choices(self, changelist: Any) -> Iterator[Any]:
        if self._counted is None:
            self._counted = self._counts(changelist)
        counts = self._counted
        picked = set(self.values())
        items = super().choices(changelist)
        yield next(items)  # «Все»
        for (value, _), choice in zip(self.lookup_choices, items, strict=True):
            count = counts.get(str(value), 0)
            if count or str(value) in picked:
                yield {**choice, "display": f"{choice['display']} ({count})"}

    def _counts(self, changelist: Any) -> dict[str, int]:
        """Страна → площадок в списке со всеми фильтрами, кроме этого. Один запрос."""
        rows = _rows_without(self, changelist, self.request)
        chosen = Site.all_objects.filter(pk__in=rows.values("site_id")).order_by()
        try:
            sql, params = chosen.values("pk").query.sql_with_params()
        except EmptyResultSet:  # отбор заведомо пустой — например, неизвестный продукт
            return {}
        # Площадка с двумя странами считается у каждой — одним запросом.
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT code, count(*) FROM (SELECT unnest("
                "coalesce(nullif(s.countries, '{}'), ARRAY[NULL]::varchar[])) AS code"
                f" FROM sites s WHERE s.id IN ({sql})) x GROUP BY code",
                params,
            )
            return {code or self.unknown: int(sites) for code, sites in cursor.fetchall()}

    def narrow(self, queryset: Any, values: list[str]) -> Any:
        codes = [value for value in values if value != self.unknown]
        condition = Q(site__countries__overlap=codes)
        if self.unknown in values:
            condition |= Q(site__countries__isnull=True) | Q(site__countries=[])
        return queryset.filter(condition)


class EuroPriceRangeFilter(NumericRangeFilter):  # type: ignore[misc]
    """«Цена, €» от — до: рабочая цена размещения в евро (просьба пользователя 12.10.2026).

    Человек вводит евро, в базе — евроценты (деньги без float, ADR-040):
    границы переводим в центы здесь. Площадка без рабочей цены под диапазон
    не подходит.
    """

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.title = "цена, €"

    def _make_query_filter(self, request: HttpRequest, validated_data: dict[str, Any]) -> Any:
        found: dict[str, int] = {}
        for key, lookup in ((self.lookup_kwarg_gte, "gte"), (self.lookup_kwarg_lte, "lte")):
            value = validated_data.get(key)
            if value is not None:
                cents = (Decimal(str(value)) * 100).to_integral_value()
                found[f"{self.field_path}__{lookup}"] = int(cents)
        return found


def _region_range(field_path: str, title: str) -> type:
    """«от — до» по колонке региона. Поля такого в модели нет — даём фильтру поле-заглушку."""

    class RegionRangeFilter(NumericRangeFilter):  # type: ignore[misc]
        def __init__(self, request: HttpRequest, params: Any, model: Any, model_admin: Any) -> None:
            field = models.IntegerField(verbose_name=title)
            super().__init__(field, request, params, model, model_admin, field_path)

    return RegionRangeFilter


def _region_columns(code: str) -> list[Any]:
    """Колонки «трафик US» и «ключи US» — подписи свои на каждый запрос."""
    label = code.upper()

    def cell(value: int | None, at: dt.datetime | None) -> SafeString | str:
        if value is None:
            return ""
        when = f"{timezone.localtime(at):%d.%m.%Y}" if at else ""
        return format_html('<span title="Ahrefs, замер {}">{}</span>', when, value)

    @admin.display(description=f"трафик {label}", ordering=REGION_TRAFFIC)
    def region_traffic(obj: ProductSiteLatest) -> SafeString | str:
        return cell(getattr(obj, REGION_TRAFFIC, None), getattr(obj, REGION_AT, None))

    @admin.display(description=f"ключи {label}", ordering=REGION_KEYWORDS)
    def region_keywords(obj: ProductSiteLatest) -> SafeString | str:
        return cell(getattr(obj, REGION_KEYWORDS, None), getattr(obj, REGION_AT, None))

    return [region_traffic, region_keywords]


class LanguageFilter(admin.SimpleListFilter):
    """Основной язык площадки. Языков десятки — выпадающий список."""

    title = "язык"
    parameter_name = "language"

    def lookups(self, request: HttpRequest, model_admin: Any) -> list[tuple[str, str]]:
        languages = (
            Site.objects.exclude(language__isnull=True)
            .order_by("language")
            .values_list("language", flat=True)
            .distinct()
        )
        return [(str(language), str(language)) for language in languages]

    def queryset(self, request: HttpRequest, queryset: models.QuerySet[Any]) -> Any:
        value = self.value()
        return queryset.filter(language=value) if value else queryset


def _int(value: str | None) -> int:
    """Число из формы; не число — 0, такого продавца среди выбранных нет."""
    return int(value) if value and value.isdigit() else 0


def _merge_nodes(chosen: "list[sellers.Facts]") -> list[dict[str, Any]]:
    """Положение узлов графа: по кругу, главный — в середине (шаблон рисует SVG)."""
    count = len(chosen)
    nodes = []
    for index, item in enumerate(chosen):
        angle = 2 * math.pi * index / count - math.pi / 2
        # Строками, а не числами: по-русски шаблон напечатал бы «50,0», а SVG и
        # CSS понимают только точку.
        nodes.append(
            {
                "facts": item,
                "x": f"{50 + 34 * math.cos(angle):.2f}",
                "y": f"{50 + 34 * math.sin(angle):.2f}",
            }
        )
    return nodes


class SellerActionForm(helpers.ActionForm):
    """Поля рядом с выбором действия: продавец и статус — для действий над строками."""

    seller = forms.ModelChoiceField(
        queryset=Seller.objects.order_by("name"),
        required=False,
        label="продавец",
        empty_label="продавец…",
        widget=forms.Select(attrs={"data-search": "Найти продавца…"}),
    )
    # Свой статус площадки (ADR-073): статусы работы ведут размещения.
    status = forms.ChoiceField(
        choices=[("", "статус…"), *((str(s), str(s.label)) for s in OWN_STATUSES)],
        required=False,
        label="статус",
    )
    # Видно только при «Цене написания…» (seo/action-fields.js).
    writing = forms.CharField(
        required=False,
        label="написание, €",
        widget=forms.TextInput(
            attrs={
                "inputmode": "decimal",
                "placeholder": "30",
                "size": 6,
                "autocomplete": "off",
                "data-for-action": "set_writing_action",
            }
        ),
    )


class OffersChangeList(PerPageChangeList):
    """Список «Площадок», который заодно достаёт предложения строк страницы.

    Одним запросом на страницу: подсказка «все цены» и «ещё N» в колонке
    «Предложения» берут их отсюда, а не запросом на строку.
    """

    def get_results(self, request: HttpRequest) -> None:
        super().get_results(request)
        by_site = offers.current_offers(row.site_id for row in self.result_list)
        placed = other_products.by_site(row.site_id for row in self.result_list)
        # Колонка «статус» — фишки размещений рабочего продукта за период
        # (ADR-073), без размещений — решение с датой: два запроса на страницу.
        cells = status_chips.cells(
            (row.site_id for row in self.result_list),
            working_product_id(request),
            status_chips.period_of(self),
        )
        for row in self.result_list:
            row.page_offers = by_site.get(row.site_id, [])
            row.page_products = placed.get(row.site_id, [])
            row.page_cell = cells.get(row.site_id)
        # «Домены для Ahrefs» выбранного списка — ссылка над таблицей, без лишнего запроса.
        self.ahrefs_url = None
        for spec in self.filter_specs:
            value = spec.value() if isinstance(spec, SiteListFilter) else None
            if value and value.isdigit():
                self.ahrefs_url = reverse("admin:sites_sitelist_ahrefs", args=[int(value)])


@admin.register(ProductSiteLatest)
class ProductSiteLatestAdmin(RecordAdmin):
    """Площадки продукта «на сегодня» — рабочий список вместо Excel.

    Строка — это представление, поэтому сами строки не правятся. Статус
    меняется по ссылке в колонке «статус», цены и заметки — в карточке
    (панель справа по щелчку на домене, E9-11), рабочая цена отмеченных
    строк — действиями.
    Всё, что в колонках, приходит одним запросом из представления, плюс
    один запрос — предложения строк страницы.
    """

    list_display = (
        "domain_link",
        "status_link",
        "dr_cell",
        "traffic_cell",
        "top_geo_cell",
        "gray_cell",
        "language",
        "price_cell",
        "offers_cell",
        "writing_cell",
        "expected_spend",
        "verdict",
        "placements_published",
        "other_products_cell",
        "notes_cell",
        "link_type_cell",
    )
    list_display_links = None
    list_filter = (
        ProductFrameFilter,
        SiteListFilter,
        WorkedFilter,
        RefsFilter,
        SaleFilter,
        # Статус и «Период ▾» — полосой над списком, по размещениям (ADR-073).
        status_chips.SiteStatusFilter,
        OffersFilter,
        SellerFilter,
        WorkingLinkTypeFilter,
        SiteCountryFilter,
        RegionFilter,
        # Диапазон — поля «С» и «До» (django-admin-rangefilter, ADR-038).
        ("dr", NumericRangeFilter),
        ("organic_traffic", NumericRangeFilter),
        ("placement_eur_cents", EuroPriceRangeFilter),
        LanguageFilter,
        WritingFilter,
        PublishedFilter,
        NotesFilter,
    )
    search_fields = ("domain",)
    domain_search = "domain"
    ordering = (F("dr").desc(nulls_last=True), "domain")
    # Полсотни строк вместо сотни (просьба пользователя 07.10.2026): отрисовка
    # строки стоит около 2,8 мс, и на сотне это треть времени страницы. Размер
    # меняется на экране, выбор живёт в адресе (`per_page`).
    list_per_page = 50
    # Полный счётчик без фильтров — лишний запрос на каждую страницу.
    show_full_result_count = False
    action_form = SellerActionForm
    actions = (
        "take_placement_action",
        "set_status_action",
        "set_writing_action",
        "accept_new_prices_action",
        "fix_seller_action",
        "keep_current_action",
    )

    class Media:
        js = (Js("seo/country-picker.js"), Js("seo/action-fields.js"))
        css: ClassVar[dict[str, tuple[Css, ...]]] = {
            "all": (
                Css("seo/offers.css"),
                Css("seo/gray.css"),
                Css("flags/sprite-hq.css"),
                Css("seo/placement-tabs.css"),
            )
        }

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def has_fix_price_permission(self, request: HttpRequest) -> bool:
        # Строки — представление, их не правят; меняется площадка: её право.
        return bool(request.user.has_perm("sites.change_site"))

    # «Удалить отмеченные» удаляет сами площадки — у всех продуктов (ADR-060).
    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return bool(request.user.has_perm("sites.delete_site"))

    def delete_roots(self, objs: Iterable[Any]) -> dict[Any, list[int]]:
        return {Site: sorted({row.site_id for row in objs})}

    def get_changelist(self, request: HttpRequest, **kwargs: Any) -> type[ChangeList]:
        return export.ExportChangeList if export.is_export(request) else OffersChangeList

    def get_urls(self) -> list[URLPattern]:
        view = self.admin_site.admin_view
        own = [
            path(
                "export/<str:fmt>/",
                view(require_http_methods(["GET", "POST"])(self.export_view)),
                name=export.url_name(self),
            ),
        ]
        return own + super().get_urls()

    def export_choices(self, request: HttpRequest) -> list[export.Choice]:
        """Галочки окна выгрузки (тег `export_tools`); колонки региона — если он выбран."""
        return site_export.choices(_region(request))

    def export_view(self, request: HttpRequest, fmt: str) -> HttpResponse:
        """Окно «Выгрузить»: отобранное на экране или отмеченные строки (E1-06)."""
        region = _region(request)

        def build(
            changelist: ChangeList, queryset: models.QuerySet[Any], wanted: AbstractSet[str]
        ) -> tuple[list[export.Sheet], str]:
            name = f"Площадки {_chosen_product(changelist)} {timezone.localdate():%d.%m.%Y}"
            return [site_export.sheet(queryset, region, wanted)], name

        return export.export_view(self, request, fmt, self.export_choices(request), build)

    def get_queryset(self, request: HttpRequest) -> models.QuerySet[Any]:
        queryset: models.QuerySet[Any] = _with_gray_zone(super().get_queryset(request))
        # Среднее приходит из представления, своя оценка — подзапросом (E1-21).
        queryset = rating.with_mine(queryset, request.user)
        region = _region(request)
        if region is None:
            return queryset
        # Последний замер страны — из v_site_country_latest; по одному значению на строку.
        latest = SiteCountryLatest.objects.filter(site_id=OuterRef("site_id"), country=region)
        annotated: models.QuerySet[Any] = queryset.annotate(
            **{
                REGION_TRAFFIC: Subquery(latest.values("organic_traffic")[:1]),
                REGION_KEYWORDS: Subquery(latest.values("total_keywords")[:1]),
                REGION_AT: Subquery(latest.values("checked_at")[:1]),
            }
        )
        return annotated

    def get_list_display(self, request: HttpRequest) -> Any:
        columns = list(self.list_display)
        region = _region(request)
        if region is not None:
            at = columns.index("top_geo_cell") + 1
            columns[at:at] = _region_columns(region)
        return columns

    def get_sortable_by(self, request: HttpRequest) -> Any:
        # Региональные колонки создаются заново при каждом get_list_display.
        # Сравнение callable по идентичности убирает у них ссылки сортировки.
        # None разрешает колонки с admin_order_field, включая выбранный регион.
        return None

    def get_list_filter(self, request: HttpRequest) -> Any:
        filters = list(self.list_filter)
        region = _region(request)
        if region is not None:
            label = region.upper()
            at = filters.index(("organic_traffic", NumericRangeFilter)) + 1
            filters[at:at] = [
                _region_range(REGION_TRAFFIC, f"трафик {label}"),
                _region_range(REGION_KEYWORDS, f"ключи {label}"),
            ]
        return filters

    def get_search_results(
        self, request: HttpRequest, queryset: models.QuerySet[Any], search_term: str
    ) -> tuple[models.QuerySet[Any], bool]:
        # Как в «Каталоге площадок»: вставленный адрес целиком сводится к домену,
        # столбик доменов — каждый домен сам.
        if self.pasted_domains(search_term) is None:
            with suppress(ValueError):
                search_term = normalize_domain(search_term)
        return super().get_search_results(request, queryset, search_term)

    # ---------- Колонки ----------

    @admin.display(description="домен", ordering="domain")
    def domain_link(self, obj: ProductSiteLatest) -> SafeString:
        # Запись открывается панелью справа (seo/panel.js, E9-11), с Ctrl и без
        # скрипта — отдельной страницей. Рядом — открыть сайт, скопировать домен.
        found: list[other_products.Row] = getattr(obj, "page_products", [])
        placement = other_products.own(found, obj.product_id)
        # Домен открывает карточку площадки — и при размещениях (пользователь
        # 19.10.2026: в «Площадках» сначала площадка); размещения — фишками в
        # «статусе» и вкладками в панели. Без размещений рядом — «Взять в
        # размещение», у чёрного списка — нет: размещение не завести.
        url, title = card_url(obj.site_id), "Карточка площадки"
        tool: SafeString | str = ""
        if placement is None and obj.status != WorkStatus.BLACKLISTED:
            tool = take_placement_html(other_products.add_url(obj.site_id, obj.product_id))
        return format_html(
            '{}<a href="{}" data-panel title="{}">{}</a>{}',
            rating_html(
                reverse("admin:sites_site_rate", args=[obj.site_id]),
                obj.rating_avg,
                obj.rating_count,
                getattr(obj, rating.MINE, None),
            ),
            url,
            title,
            obj.domain,
            domain_tools_html(obj.domain, tool),
        )

    @admin.display(description="статус", ordering="status")
    def status_link(self, obj: ProductSiteLatest) -> SafeString:
        """Фишки размещений рабочего продукта (ADR-073), без них — решение с датой.

        Решение открывается панелью справа (seo/panel.js, E9-11), с Ctrl и без
        скрипта — полной формой; data-seo-field — после записи в панели статус
        меняется здесь сразу.
        """
        cell: status_chips.Cell | None = getattr(obj, "page_cell", None)
        if cell is not None and cell.placements:
            return status_chips.cell_html(cell)
        when = status_chips.decided_html(cell.decided if cell is not None else None)
        return format_html(
            '<a href="{}" data-panel="{}" title="Сменить статус" data-seo-field="status">{}</a>{}',
            reverse("admin:sites_productsite_change", args=[obj.pk]),
            reverse("admin:sites_productsite_decision", args=[obj.pk]),
            obj.get_status_display(),
            when,
        )

    @admin.display(description="DR", ordering="dr")
    def dr_cell(self, obj: ProductSiteLatest) -> SafeString:
        mark = seller_mark(obj.metrics_seller) if obj.metrics_trusted is False else ""
        return format_html("{}{}", "" if obj.dr is None else obj.dr, mark)

    @admin.display(description="трафик", ordering="organic_traffic")
    def traffic_cell(self, obj: ProductSiteLatest) -> str:
        return "" if obj.organic_traffic is None else f"{obj.organic_traffic}"

    @admin.display(description="топ регион", ordering="top_geo_traffic")
    def top_geo_cell(self, obj: ProductSiteLatest) -> SafeString | str:
        # Как Top Geo и Top Geo Traff в таблице: страна с наибольшим трафиком и её трафик.
        if not obj.top_geo:
            return ""
        when = f"{timezone.localtime(obj.top_geo_at):%d.%m.%Y}" if obj.top_geo_at else ""
        return format_html(
            '<span class="seo-geo" title="{}: больше всего трафика; замер {}">{}{} {}</span>',
            countries.name(obj.top_geo),
            when,
            countries.flag_html(obj.top_geo),
            obj.top_geo.upper(),
            "" if obj.top_geo_traffic is None else obj.top_geo_traffic,
        )

    @admin.display(description="серость", ordering="gray_ratio")
    def gray_cell(self, obj: ProductSiteLatest) -> SafeString | str:
        # Последний замер серости в Google (E2-06); зона — из get_queryset.
        if obj.gray_ratio is None:
            return ""
        zone = getattr(obj, "gray_zone", None)
        return format_html(
            '<span class="seo-gray-zone seo-gray-{}" title="{}">{}</span>',
            zone or "none",
            "Доля серых страниц в Google, последний замер"
            + (f": {gray_scan.ZONE_TITLES[zone]}" if zone else ""),
            gray_scan.percent_text(obj.gray_ratio),
        )

    @admin.display(description="цена", ordering="placement_eur_cents")
    def price_cell(self, obj: ProductSiteLatest) -> SafeString:
        if obj.price_id is None and obj.withdrawn_at is not None:
            return format_html(
                '<span class="seo-flat">{}</span><div class="seo-sub">с {}</div>',
                "не продаётся",
                _day(obj.withdrawn_at),
            )
        if obj.price_id is None:
            return format_html('<span class="seo-flat">{}</span>', "нет цены")
        amount = Amount(obj.placement_cents, obj.price_currency or "EUR", obj.placement_eur_cents)
        service = PlacementType(obj.price_type).label if obj.price_type else ""
        return format_html(
            '{}<div class="seo-sub">{} · {}</div>', price_html(amount), service, obj.price_seller
        )

    @admin.display(description="предложения")
    def offers_cell(self, obj: ProductSiteLatest) -> SafeString:
        working = Amount(obj.placement_cents, obj.price_currency or "EUR", obj.placement_eur_cents)
        chips = []
        if obj.new_price_id is not None:
            new = Amount(obj.new_price_cents, obj.new_price_currency or "EUR", None)
            change = delta(new, working)
            arrow = "▲" if change is not None and change.up else "▼"
            kind = ""
            if obj.new_price_pending:
                kind = "seo-up" if change is not None and change.up else "seo-down"
            chips.append(
                format_html(
                    '<span class="seo-chip {}">{} новая {}</span>',
                    kind,
                    arrow,
                    offers.money(obj.new_price_cents, obj.new_price_currency or "EUR"),
                )
            )
        if obj.cheaper_id is not None and obj.cheaper_eur_cents is not None:
            cheaper = Amount(
                obj.cheaper_cents, obj.cheaper_currency or "EUR", obj.cheaper_eur_cents
            )
            change = delta(cheaper, working)
            if change is not None:
                approx = "≈" if change.approx else ""
                chips.append(
                    format_html(
                        '<span class="seo-chip {}">▼ {}{} · {}</span>',
                        "seo-down" if obj.cheaper_pending else "",
                        approx,
                        offers.money(abs(change.cents), change.currency),
                        obj.cheaper_seller,
                    )
                )
        page_offers: list[SiteOffer] = getattr(obj, "page_offers", [])
        others = len([offer for offer in page_offers if offer.pk != obj.price_id])
        if not chips and others:
            chips.append(format_html('<span class="seo-flat">ещё {}</span>', others))
        if not chips:
            return format_html('<span class="seo-flat">{}</span>', "—")
        tip = _offers_tip(page_offers, obj)
        return format_html(
            '<span class="seo-offers" title="{}">{}</span>',
            tip,
            format_html(" ".join(["{}"] * len(chips)), *chips),
        )

    @admin.display(description="написание", ordering="writing_eur_cents")
    def writing_cell(self, obj: ProductSiteLatest) -> SafeString:
        return writing_html(obj.writing_cents, obj.price_currency or "EUR")

    @admin.display(description="плановые расходы", ordering="expected_spend_cents")
    def expected_spend(self, obj: ProductSiteLatest) -> str:
        if obj.expected_spend_cents is None:
            return ""
        euros = obj.expected_spend_cents
        return _euros(euros if obj.price_currency == "EUR" else round_euros(euros))

    @admin.display(description="аудит", ordering="audited_at")
    def verdict(self, obj: ProductSiteLatest) -> str:
        if obj.last_verdict is None:
            return ""
        label = obj.get_last_verdict_display()
        return label if obj.last_score is None else f"{label}, {obj.last_score}"

    @admin.display(description="другие продукты")
    def other_products_cell(self, obj: ProductSiteLatest) -> SafeString | str:
        # Статья другого продукта «уже работали» не делает, но её видно (ADR-033).
        found: list[other_products.Row] = getattr(obj, "page_products", [])
        return other_products.cell(other_products.others(found, obj.product_id))

    @admin.display(description="заметки", ordering="notes_count")
    def notes_cell(self, obj: ProductSiteLatest) -> SafeString | str:
        if not obj.notes_count:
            return ""
        last = obj.last_note or ""
        when = _day(obj.last_note_at)
        return format_html(
            '<a class="seo-notes" href="{}" data-panel title="{}">💬 {}</a>',
            card_url(obj.site_id),
            f"{last}\n{when}".strip(),
            obj.notes_count,
        )

    # ---------- Действия над рабочей ценой отмеченных строк ----------

    @admin.action(description="Принять новые цены", permissions=["fix_price"])
    def accept_new_prices_action(
        self, request: HttpRequest, queryset: models.QuerySet[ProductSiteLatest]
    ) -> None:
        result = offers.accept_new_prices(self._free_sites(request, queryset), author=request.user)
        self._report(request, result, "новой цены того же продавца нет")

    @admin.action(description="Зафиксировать продавца…", permissions=["fix_price"])
    def fix_seller_action(
        self, request: HttpRequest, queryset: models.QuerySet[ProductSiteLatest]
    ) -> None:
        seller = Seller.objects.filter(pk=_posted_id(request, "seller")).first()
        if seller is None:
            self.message_user(request, "Выберите продавца рядом с действием.", messages.WARNING)
            return
        result = offers.fix_seller(self._free_sites(request, queryset), seller, author=request.user)
        self._report(request, result, f"нет предложения {seller} или оно уже рабочее")

    @admin.display(description="тип ссылки", ordering="link_type", empty_value="")
    def link_type_cell(self, obj: ProductSiteLatest) -> str:
        return obj.link_type or ""

    @admin.action(description="Взять в размещение", permissions=["take_placement"])
    def take_placement_action(
        self, request: HttpRequest, queryset: models.QuerySet[ProductSiteLatest]
    ) -> HttpResponse | None:
        """Заводит размещения рабочего продукта отмеченным площадкам (E1-20, ADR-073).

        Сначала окно: каким площадкам заведём размещение, где размещения уже есть
        (ещё одно — только галочкой, может идти параллельно с идущим) и кого
        пропустим — чёрный список. «Завести» — второй запрос с `post`: размещения
        «В работе» от рабочей цены, сотрудник — тот, кто вошёл; статус площадки
        двигает `Placement.save()` (ADR-062).
        """
        working = working_product_id(request)
        if working is None:
            self.message_user(request, "Сначала выберите продукт в шапке.", messages.WARNING)
            return None
        sites = list(dict.fromkeys(queryset.values_list("site_id", flat=True)))
        if request.POST.get("post") != "yes":
            return self._take_confirmation(request, queryset, sites, working)
        again = {int(value) for value in request.POST.getlist("again") if value.isdigit()}
        # Размещения продукта на площадке сейчас правит другой — не заводим (ADR-077).
        sites = self._free_sites(request, sites, lambda site: locks.placements_key(site, working))
        result = repeat.take(sites, working, again=again, employee=request.user)
        parts = [f"Взято в размещение: {len(result.created)}"]
        if result.again:
            parts.append(f"ещё одно: {len(result.again)}")
        if result.skipped:
            parts.append(f"пропущено, размещение уже есть: {result.skipped}")
        if result.blacklisted:
            parts.append(f"пропущено, чёрный список: {result.blacklisted}")
        done = result.created or result.again
        self.message_user(
            request, " · ".join(parts) + ".", messages.SUCCESS if done else messages.WARNING
        )
        return None

    def _take_confirmation(
        self,
        request: HttpRequest,
        queryset: models.QuerySet[ProductSiteLatest],
        sites: list[int],
        working: int,
    ) -> HttpResponse:
        """Окно «Взять в размещение»: три группы площадок, ещё одно — галочками."""
        found = repeat.candidates(sites, working)
        context = {
            **self.admin_site.each_context(request),
            "title": "Взять в размещение",
            "opts": self.model._meta,
            "product": Product.objects.filter(pk=working).first(),
            "fresh": [c for c in found if not c.blacklisted and not c.count],
            "existing": [c for c in found if not c.blacklisted and c.count],
            "blocked": [c for c in found if c.blacklisted],
            "selected": [str(pk) for pk in queryset.values_list("pk", flat=True)],
            "action_checkbox_name": helpers.ACTION_CHECKBOX_NAME,
            # «Отмена» — тот же список с теми же фильтрами.
            "back_url": request.get_full_path(),
        }
        return TemplateResponse(
            request, "admin/sites/productsitelatest/take_placement.html", context
        )

    def has_take_placement_permission(self, request: HttpRequest) -> bool:
        return bool(request.user.has_perm("placements.add_placement"))

    @admin.action(description="Поставить статус…", permissions=["change_status"])
    def set_status_action(
        self, request: HttpRequest, queryset: models.QuerySet[ProductSiteLatest]
    ) -> None:
        """Статус отмеченным строкам — выбором рядом с действием (ADR-062).

        Статус у площадки свой на каждый продукт, поэтому меняем строки
        «продукт × площадка» того продукта, который открыт на экране. Только
        свой статус площадки (ADR-073): «Новая» и «Просмотрено» — площадкам без
        размещений, у остальных статус ведут размещения; «больше не работаем» —
        любым.
        """
        status = request.POST.get("status") or ""
        if status not in OWN_STATUSES:
            self.message_user(request, "Выберите статус рядом с действием.", messages.WARNING)
            return
        # Только рабочий продукт шапки (ADR-073): статус чужого продукта меняют,
        # переключив продукт, — чтобы не задеть его случайно.
        working = working_product_id(request)
        if working is None:
            self.message_user(request, "Сначала выберите продукт в шапке.", messages.WARNING)
            return
        other = queryset.exclude(product_id=working).count()
        if other:
            self.message_user(
                request,
                f"Пропущено строк другого продукта: {other} — переключите продукт в шапке.",
                messages.WARNING,
            )
        sites = self._free_sites(
            request, list(queryset.filter(product_id=working).values_list("site_id", flat=True))
        )
        busy: set[int] = set()
        if status not in status_chips.STOPS:
            busy = set(
                Placement.objects.filter(site_id__in=sites, product_id=working).values_list(
                    "site_id", flat=True
                )
            )
        with stamped(source=StatusSource.FORM):
            changed = (
                ProductSite.objects.filter(
                    site_id__in=[site for site in sites if site not in busy], product_id=working
                )
                .exclude(status=status)
                .update(status=status, updated_at=timezone.now())
            )
        label = WorkStatus(status).label
        message = f"Статус «{label}» поставлен: {changed}."
        if busy:
            message += f" Пропущено, статус ведут размещения: {len(busy)}."
        self.message_user(request, message, messages.SUCCESS)

    def has_change_status_permission(self, request: HttpRequest) -> bool:
        # Строка списка — представление; статус меняется у «продукт × площадка».
        return bool(request.user.has_perm("sites.change_productsite"))

    @admin.action(description="Цена написания…", permissions=["fix_price"])
    def set_writing_action(
        self, request: HttpRequest, queryset: models.QuerySet[ProductSiteLatest]
    ) -> None:
        """Цена написания у рабочей цены отмеченных площадок — суммой в евро рядом.

        Продавцы называют её отдельно от прайса, одной на все свои площадки
        (пользователь, 14.10.2026). Пусто в поле — не трогаем: «не указано»
        ставится карандашом в карточке.
        """
        cents = _euro_cents(request.POST.get("writing"))
        if cents is None:
            self.message_user(
                request,
                "Впишите цену написания в евро рядом с действием: например, 30; 0 — бесплатно.",
                messages.WARNING,
            )
            return
        result = offers.set_writing_for_sites(
            self._free_sites(request, queryset), cents, author=request.user
        )
        text = f"Цена написания {offers.money(cents, 'EUR')} поставлена: {result.changed}."
        skipped = [
            (result.same, "уже стояла эта цена"),
            (result.no_price, "нет рабочей цены"),
            (result.insertion, "рабочая цена — вставка ссылки, статьи нет"),
            (result.no_rate, "нет курса валюты рабочей цены"),
        ]
        reasons = [f"{reason} — {count}" for count, reason in skipped if count]
        if reasons:
            text += " Пропущено: " + "; ".join(reasons) + "."
        if result.converted:
            text += f" У {result.converted} рабочая цена не в евро — пересчитано по курсу ЕЦБ."
        self.message_user(request, text, messages.SUCCESS if result.changed else messages.WARNING)

    @admin.action(description="Оставить как есть", permissions=["fix_price"])
    def keep_current_action(
        self, request: HttpRequest, queryset: models.QuerySet[ProductSiteLatest]
    ) -> None:
        sites = offers.keep_current_for_sites(self._free_sites(request, queryset))
        text = f"Разобрано: {sites}. Рабочие цены не менялись."
        self.message_user(request, text, messages.SUCCESS)

    def _free_sites(
        self,
        request: HttpRequest,
        rows: "models.QuerySet[ProductSiteLatest] | list[int]",
        key_of: Callable[[int], str] = locks.site_key,
    ) -> list[int]:
        """Площадки отмеченных строк, которые сейчас не правит другой человек (ADR-077).

        Остальные пропускаются — о них сообщение: кто правит какую площадку.
        """
        sites = rows if isinstance(rows, list) else _site_ids(rows)
        free, busy = locks.split(request, sites, key_of)
        if busy:
            domains = dict(
                Site.all_objects.filter(pk__in=[site for site, _ in busy]).values_list(
                    "pk", "domain"
                )
            )
            named = [(domains.get(site, str(site)), holder) for site, holder in busy]
            self.message_user(request, locks.skipped_text(named), messages.WARNING)
        return free

    def _report(self, request: HttpRequest, result: offers.Outcome, skip_reason: str) -> None:
        text = f"Рабочая цена изменена: {result.changed}."
        if result.skipped:
            text += f" Пропущено: {result.skipped} — {skip_reason}."
        self.message_user(request, text, messages.SUCCESS if result.changed else messages.WARNING)


def _chosen_product(changelist: ChangeList) -> str:
    """Название рабочего продукта: строки списка и выгрузка — под него (ADR-063)."""
    for spec in changelist.filter_specs:
        if isinstance(spec, ProductFrameFilter):
            names = dict(spec.lookup_choices)
            return str(names.get(str(spec.working), ""))
    return ""


def _number(value: str | None) -> int:
    """Номер записи из адреса; не номер — 0: такой записи нет."""
    return int(value) if value and value.isdigit() else 0


def _posted_id(request: HttpRequest, name: str) -> int:
    """Номер из формы; не номер — 0: такой записи нет, фильтр ничего не найдёт."""
    value = request.POST.get(name) or ""
    return int(value) if value.isdigit() else 0


def _euro_cents(value: str | None) -> int | None:
    """«30», «30,5», «1 200.00» → центы; пусто, не число, меньше нуля — None."""
    text = (value or "").strip().replace("\u202f", "").replace(" ", "").replace(",", ".")
    try:
        amount = Decimal(text)
    except InvalidOperation:
        return None
    if not amount.is_finite() or amount < 0 or amount > Decimal("21474836.47"):
        return None
    return int((amount * 100).quantize(Decimal(1), ROUND_HALF_UP))


def _site_ids(queryset: models.QuerySet[ProductSiteLatest]) -> list[int]:
    return list(queryset.order_by().values_list("site_id", flat=True).distinct())


def _offers_tip(page_offers: list[SiteOffer], obj: ProductSiteLatest) -> str:
    """Подсказка у «Предложений»: все текущие цены площадки, рабочая отмечена."""
    working = Amount(obj.placement_cents, obj.price_currency or "EUR", obj.placement_eur_cents)
    lines = []
    for offer in page_offers:
        amount = Amount(offer.placement_cents, offer.currency, offer.placement_eur_cents)
        service = PlacementType(offer.placement_type).label
        price = offers.money(offer.placement_cents, offer.currency)
        line = f"{offer.seller_name} · {service} {price}"
        if not amount.is_euro and amount.eur_cents is not None:
            line += f" ≈ {offers.money(round_euros(amount.eur_cents), 'EUR')}"
        if offer.writing_cents is not None:
            line += f" · 📝 {offers.money(offer.writing_cents, offer.currency)}"
        line += f" · {_day(offer.checked_at)}"
        if offer.pk == obj.price_id:
            line += " — рабочая"
        elif offer.placement_type != obj.price_type:
            line += " (другая услуга)"
        else:
            change = delta(amount, working)
            if change is not None:
                line += f"  {delta_text(change)}"
        lines.append(line)
    return "\n".join(lines)


# Экраны «Загрузки» (E1-08) и «Ссылающиеся домены» (E1-09) — в своих модулях;
# регистрируются при загрузке этого.
from apps.sites import refdomain_admin, upload_admin  # noqa: E402, F401
