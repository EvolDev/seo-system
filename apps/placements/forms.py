"""Формы размещения и счёта под удобство (E9-11, ADR-048) — в панели и на полной странице.

Статус — кнопками по порядку: путь заявки, затем отказ и отмена. Кнопка
«Заявка отправлена» ставит сегодняшний день в пустую дату заявки,
«Опубликовано» — в пустую дату публикации (seo/widgets.js). Даты — день без
времени, «Заплачено» — сумма в валюте, а не центы (config/forms.py).

Счёт (E1-14, ADR-055): статус кнопками, «Оплачен» ставит сегодняшний день в
пустую дату оплаты; доли строк — `apps.placements.invoices.shares`.

Статья (ADR-072): копирайтер — список работающих с их ставкой в данных
вариантов; выбор подставляет ставку в пустую «Цену копирайтера»
(seo/copywriter-pick.js), без скрипта — при сохранении (`clean`).
Копирайтер, чья статья входит в «Заплачено» (ADR-088): пустое «Заплачено»
заполняется ценой публикации из предложения размещения плюс ценой статьи, валюта —
предложения; валюты разные — не заполняется. Тоже скриптом и при сохранении.

Новое размещение на площадке (ADR-073): «Через кого» — текущие предложения
продавцов площадки, рабочая цена выбрана заранее; продавец, услуга, тип ссылки
и само предложение берутся из выбранного. «Сделать эту цену рабочей» — по
желанию. Площадку из чёрного списка продукта форма не берёт.

Карточка размещения: продавец сменил цену той же услуги (сумму, валюту) —
«Предложение продавца» выбором: прежняя цена размещения или новая.

Ссылка размещения (E3-05, ADR-059, ADR-069): анкор — одно поле с поиском по
анкорам продукта (seo/anchors.js), «куда ведёт» подставляется из анкора и
правится; текст на сайте — свой (разбавленный анкор) или текст анкора, вид
ссылки — по тексту или выбором человека; номер ссылки ставится сам.
"""

from typing import Any, ClassVar

from django import forms
from django.db.models import Max, Q
from django.forms.models import BaseInlineFormSet
from django.urls import reverse
from django.utils import timezone

from apps.content.models import Copywriter
from apps.keywords import matching
from apps.keywords.models import NAKED_TYPES, AnchorList, AnchorType, Keyword
from apps.placements import invoices, repeat
from apps.placements.models import (
    Invoice,
    InvoiceItem,
    InvoiceStatus,
    Placement,
    PlacementLink,
    PlacementStatus,
)
from apps.sites.languages import language_name
from apps.sites.models import Product, Site, SiteOffer, SitePrice
from apps.sites.offers import CURRENCIES, money
from config.forms import ChoiceButtons, DayField, DayFieldsForm, DayInput, MoneyField

# Какую дату ставит кнопка статуса, если поле пустое.
STATUS_FILLS: dict[str, str] = {
    PlacementStatus.ORDERED: "ordered_at",
    PlacementStatus.PLACED: "published_at",
}


# Блок «Статья»: правка в нём заполняет пустое «Заплачено» (ADR-088).
ARTICLE_FIELDS = frozenset({"copywriter", "copywriter_cents", "copywriter_currency"})


class CopywriterSelect(forms.Select):
    """Копирайтер со ставкой в данных варианта: скрипт подставит её в цену статьи."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.rates: dict[str, tuple[int | None, str]] = {}
        # Чья статья входит в «Заплачено» (ADR-088): скрипт заполнит пустое «Заплачено».
        self.in_paid: set[str] = set()

    def create_option(self, name: str, value: Any, *args: Any, **kwargs: Any) -> dict[str, Any]:
        option = super().create_option(name, value, *args, **kwargs)
        if str(value) in self.in_paid:
            option["attrs"]["data-in-paid"] = "1"
        rate = self.rates.get(str(value))
        if rate is not None and rate[0] is not None:
            units, rest = divmod(rate[0], 100)
            option["attrs"]["data-rate"] = f"{units}" if rest == 0 else f"{units},{rest:02d}"
            option["attrs"]["data-currency"] = rate[1]
        return option


class PlacementForm(DayFieldsForm):
    # Подписи — с большой буквы, как Django пишет подписи полей модели.
    ordered_at = DayField(label="Заявка отправлена", required=False)
    published_at = DayField(label="Опубликовано", required=False)
    price_paid_cents = MoneyField(label="Заплачено", required=False)
    currency = forms.ChoiceField(label="Валюта", required=False)
    copywriter_cents = MoneyField(
        label="Цена копирайтера",
        required=False,
        help_text="За статью; при выборе копирайтера — его ставка.",
    )
    copywriter_currency = forms.ChoiceField(label="Валюта", required=False)
    # Новое размещение на площадке (ADR-073): через какое предложение продавца.
    # Варианты — у площадки из формы; нет предложений — поля нет в форме.
    offer = forms.TypedChoiceField(
        label="Через кого",
        coerce=int,
        required=False,
        empty_value=None,
        widget=forms.RadioSelect(attrs={"class": "seo-offer-pick"}),
        help_text="Рабочая цена выбрана заранее; можно взять другого продавца.",
    )
    make_working = forms.BooleanField(
        label="Сделать эту цену рабочей для площадки",
        required=False,
        help_text="Иначе рабочая цена площадки остаётся прежней.",
    )
    # Список анкоров — регион размещения (ADR-075). На экране — выбор с флагами в
    # блоке «Анкоры продукта» над ссылками, а не в полях формы; нет блока (у
    # продукта нет списков) — поля в запросе нет, и сохранённое не трогаем.
    anchor_list = forms.ModelChoiceField(
        label="Список анкоров",
        queryset=AnchorList.objects.all(),
        required=False,
    )
    # «Через кого» на экране: форма из вкладок площадки (адрес с ?site=) —
    # ставит админка. В обычной «Добавить» поля нет, продавец и услуга — полями.
    offer_shown = False
    # Карточка размещения: его предложение и новая цена того же продавца
    # (`repeat.offer_switch`) — ставит админка, когда в форме выбор между ними.
    offer_switch: tuple[SitePrice | None, SitePrice | None] = (None, None)

    class Meta:
        model = Placement
        # Предложение ставит выбор «Через кого», а не список всех цен базы.
        exclude = ("price",)
        widgets: ClassVar[dict[str, forms.Widget]] = {
            "status": ChoiceButtons(
                rows=(PlacementStatus.IN_WORK, PlacementStatus.DISCARDED), fills=STATUS_FILLS
            ),
            "copywriter": CopywriterSelect(attrs={"data-copywriter": ""}),
            "draft_url": forms.TextInput(
                attrs={"class": "vTextField", "placeholder": "https://docs.google.com/…"}
            ),
        }

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        _currency_choices(self, blank=True)
        _currency_choices(self, blank=True, name="copywriter_currency")
        field = self.fields.get("copywriter")
        if isinstance(field, forms.ModelChoiceField):
            # Не работающих не предлагаем, но уже назначенный остаётся в списке.
            current = self.instance.copywriter_id
            choices = Copywriter.objects.filter(
                Q(is_active=True) | Q(pk=current) if current else Q(is_active=True)
            ).order_by("name")
            field.queryset = choices
            # В админке список обёрнут кнопками «добавить / изменить» — ставки нужны
            # самому списку внутри обёртки.
            widget = getattr(field.widget, "widget", field.widget)
            if isinstance(widget, CopywriterSelect):
                widget.rates = {
                    str(pk): (rate, currency)
                    for pk, rate, currency in choices.values_list("pk", "rate_cents", "currency")
                }
                widget.in_paid = {
                    str(pk) for pk in choices.filter(in_paid=True).values_list("pk", flat=True)
                }
        self._paid_offer_attrs()
        self.offers: dict[int, SitePrice] = {}
        if self.instance.pk is None and self.offer_shown:
            self._offer_choices()
        elif self.instance.pk is not None and self.offer_switch[1] is not None:
            self._switch_choices()

    def _paid_offer(self) -> SitePrice | None:
        """Предложение размещения — цена публикации для «Заплачено» (ADR-088)."""
        if self.instance.price_id is not None:
            price: SitePrice = self.instance.price
            return price
        if self.instance.pk is None:
            return None
        return repeat.offers_of([self.instance]).get(self.instance.pk)

    def _paid_offer_attrs(self) -> None:
        """Цена публикации в данных поля «Заплачено»: скрипт сложит её с ценой статьи."""
        field = self.fields.get("price_paid_cents")
        if field is None or self.instance.pk is None:
            return
        offer = self._paid_offer()
        if offer is None or offer.placement_cents is None:
            return
        field.widget.attrs["data-offer"] = str(offer.placement_cents)
        field.widget.attrs["data-offer-currency"] = offer.currency

    def _fill_paid(self, cleaned: dict[str, Any]) -> None:
        """Пустое «Заплачено» = публикация по предложению + статья (ADR-088).

        Только у копирайтера, чья статья входит в «Заплачено», когда правили блок
        «Статья», и при одной валюте у предложения и статьи. Вписанное руками
        «Заплачено» и «Заплачено» из счёта (поля нет в форме) не трогаем.
        """
        copywriter = cleaned.get("copywriter")
        copy = cleaned.get("copywriter_cents")
        if (
            copywriter is None
            or not copywriter.in_paid
            or copy is None
            or "price_paid_cents" not in self.fields
            or cleaned.get("price_paid_cents") is not None
            or not ARTICLE_FIELDS & set(self.changed_data)
        ):
            return
        offer = self._paid_offer()
        if (
            offer is None
            or offer.placement_cents is None
            or offer.currency != cleaned.get("copywriter_currency")
        ):
            return
        cleaned["price_paid_cents"] = offer.placement_cents + copy
        cleaned["currency"] = offer.currency

    def _offer_choices(self) -> None:
        """Предложения площадки для «Через кого»: рабочая — первой и выбрана заранее."""
        site_id = _int(self.data.get("site")) if self.is_bound else _int(self.initial.get("site"))
        if site_id is None:
            return
        site = Site.all_objects.select_related("price").filter(pk=site_id).first()
        if site is None:
            return
        # Цена услуги в евро — для порядка и пометки «дешевле рабочей».
        eur: dict[int, int | None] = dict(
            SiteOffer.objects.filter(site_id=site.pk).values_list("pk", "placement_eur_cents")
        )
        working = site.price_id
        ids = list(eur)
        if working is not None and working not in eur:
            # Рабочая — не последний снимок продавца (заявка держит прежнюю цену).
            ids.append(working)
        prices = SitePrice.objects.select_related("seller").in_bulk(ids)
        ordered = sorted(
            prices, key=lambda pk: (pk != working, eur.get(pk) is None, eur.get(pk) or 0)
        )
        work_eur = eur.get(working) if working is not None else None
        choices = [
            (pk, _offer_label(prices[pk], pk == working, work_eur, eur.get(pk))) for pk in ordered
        ]
        self.offers = {pk: prices[pk] for pk in ordered}
        field = self.fields["offer"]
        assert isinstance(field, forms.TypedChoiceField)
        field.choices = choices
        if working in self.offers:
            field.initial = working

    def _switch_choices(self) -> None:
        """«Предложение продавца» в карточке: цена размещения или новая того же продавца."""
        held, current = self.offer_switch
        assert current is not None
        working = self.instance.site.price_id
        choices = []
        if held is not None:
            choices.append(
                (held.pk, _switch_label(held, held.pk == working, "сейчас у размещения"))
            )
        choices.append(
            (current.pk, _switch_label(current, current.pk == working, "новая цена продавца"))
        )
        self.offers = {offer.pk: offer for offer in (held, current) if offer is not None}
        field = self.fields["offer"]
        assert isinstance(field, forms.TypedChoiceField)
        field.label = "Предложение продавца"
        field.help_text = (
            "План «Экономики» — по выбранной цене, пока нет «Заплачено»."
            " Другой продавец — полем «Продавец»."
        )
        field.choices = choices
        field.initial = held.pk if held is not None else None

    def clean(self) -> dict[str, Any] | None:
        cleaned = super().clean()
        if cleaned is None:
            return None
        if self.instance.pk is None:
            self._clean_new(cleaned)
        elif self.offers and "offer" in self.changed_data:
            # Взяли новую цену продавца — по ней строка и план «Экономики».
            offer = self.offers.get(cleaned.get("offer") or 0)
            if offer is not None:
                self.instance.price = offer
        if "anchor_list" in self.data:
            self._clean_anchor_list(cleaned)
        copywriter = cleaned.get("copywriter")
        if copywriter is not None and cleaned.get("copywriter_cents") is None:
            # Цена не вписана — ставка копирайтера; без скрипта в браузере тоже.
            cleaned["copywriter_cents"] = copywriter.rate_cents
            if copywriter.rate_cents is not None:
                cleaned["copywriter_currency"] = copywriter.currency
        if cleaned.get("copywriter_cents") is None:
            # Без суммы валюта ни к чему: «EUR» по умолчанию не записываем.
            cleaned["copywriter_currency"] = None
        elif not cleaned.get("copywriter_currency"):
            cleaned["copywriter_currency"] = copywriter.currency if copywriter else "EUR"
        self._fill_paid(cleaned)
        return cleaned

    def _clean_new(self, cleaned: dict[str, Any]) -> None:
        """Новое размещение: не на площадке из чёрного списка; предложение — в запись."""
        site, product = cleaned.get("site"), cleaned.get("product")
        if site is not None and product is not None:
            reason = repeat.blocked_reason(site.pk, product.pk)
            if reason:
                self.add_error(None, reason)
        offer = self.offers.get(cleaned.get("offer") or 0)
        if offer is None:
            if self.offer_shown and self.offers:
                self.add_error("offer", "Выберите, через кого заводим размещение.")
            return
        # Продавец, услуга и тип ссылки — из предложения: в форме их тогда нет.
        self.instance.price = offer
        self.instance.seller_id = offer.seller_id
        self.instance.placement_type = offer.placement_type
        if "link_type" not in self.fields:
            self.instance.link_type = offer.link_type

    def _clean_anchor_list(self, cleaned: dict[str, Any]) -> None:
        """Список анкоров — продукта размещения; в запись — сразу, до ссылок.

        Ссылки проверяются после формы размещения и сверяют свои анкоры с этим
        списком, поэтому он ставится в размещение уже здесь.
        """
        chosen: AnchorList | None = cleaned.get("anchor_list")
        product = cleaned.get("product") or getattr(self.instance, "product", None)
        if chosen is not None and product is not None and chosen.product_id != product.pk:
            self.add_error(
                None, "Список анкоров другого продукта — выберите список этого размещения."
            )
            return
        self.instance.anchor_list = chosen

    def clean_copywriter_currency(self) -> str | None:
        value: str = self.cleaned_data.get("copywriter_currency") or ""
        return value or None

    def clean_link_type(self) -> str | None:
        # Пустой выбор тоже решение человека: автоматическая подстановка его не отменяет.
        self.instance.link_type_manual = True
        return self.cleaned_data.get("link_type") or None

    def clean_currency(self) -> str | None:
        value: str = self.cleaned_data.get("currency") or ""
        return value or None


def _int(value: Any) -> int | None:
    value = getattr(value, "pk", value)
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _offer_label(price: SitePrice, working: bool, work_eur: int | None, eur: int | None) -> str:
    """«Collaborator · публикация · €126.50 · прайс от 11.10.2026 — рабочая»."""
    text = (
        f"{price.seller.name} · {price.get_placement_type_display()} · "
        f"{money(price.placement_cents, price.currency)} · "
        f"прайс от {timezone.localtime(price.checked_at):%d.%m.%Y}"
    )
    if working:
        return f"{text} — рабочая"
    if work_eur is not None and eur is not None and eur < work_eur:
        return f"{text} — ▼ дешевле рабочей на {money(work_eur - eur, 'EUR')}"
    return text


def _switch_label(price: SitePrice, working: bool, note: str) -> str:
    """«Morgan Hugh · публикация · $360 · прайс от 30.10.2026 — новая цена продавца, рабочая»."""
    marks = f"{note}, рабочая" if working else note
    return f"{_offer_label(price, False, None, None)} — {marks}"


def _currency_choices(
    form: forms.ModelForm,  # type: ignore[type-arg]
    *,
    blank: bool,
    name: str = "currency",
) -> None:
    """Валюты на выбор; валюта не из списка (так записал импорт) остаётся выбранной."""
    current = getattr(form.instance, name)
    codes = list(CURRENCIES) if current in CURRENCIES or not current else [*CURRENCIES, current]
    field = form.fields.get(name)
    if isinstance(field, forms.ChoiceField):
        choices = [(code, code) for code in codes]
        field.choices = [("", "—"), *choices] if blank else choices
        field.initial = current or "EUR"


class InvoiceForm(forms.ModelForm):  # type: ignore[type-arg]
    amount_cents = MoneyField(label="Сумма")
    currency = forms.ChoiceField(label="Валюта")
    issued_on = forms.DateField(label="Выставлен", widget=DayInput)
    paid_on = forms.DateField(label="Оплачен", widget=DayInput, required=False)

    class Meta:
        model = Invoice
        fields = (
            "seller",
            "status",
            "amount_cents",
            "currency",
            "pay_url",
            "number",
            "issued_on",
            "paid_on",
            "paid_by",
            "comment",
        )
        widgets: ClassVar[dict[str, forms.Widget]] = {
            "status": ChoiceButtons(fills={InvoiceStatus.PAID: "paid_on"}),
        }

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        _currency_choices(self, blank=False)
        if "issued_on" in self.fields and self.instance.pk is None:
            self.fields["issued_on"].initial = timezone.localdate

    def clean_amount_cents(self) -> int:
        value: int = self.cleaned_data["amount_cents"]
        if value <= 0:
            raise forms.ValidationError("Сумма счёта — больше нуля.")
        return value

    def clean(self) -> dict[str, Any] | None:
        cleaned = super().clean()
        if cleaned is None:
            return None
        # «Оплачен» без даты — сегодня: кнопка статуса ставит её и в браузере.
        if cleaned.get("status") == InvoiceStatus.PAID and not cleaned.get("paid_on"):
            cleaned["paid_on"] = timezone.localdate()
        return cleaned


class InvoiceItemForm(forms.ModelForm):  # type: ignore[type-arg]
    amount_cents = MoneyField(
        label="Доля",
        required=False,
        help_text="Пусто — сумма делится поровну.",
    )

    class Meta:
        model = InvoiceItem
        fields = ("placement", "amount_cents")


class InvoiceItemFormSet(BaseInlineFormSet):  # type: ignore[type-arg]
    """Строки счёта: пустые доли делят остаток поровну, сумма долей — сумма счёта.

    Сумму и валюту берём у счёта (`self.instance`): админка строит строки
    после проверки формы счёта. Форма счёта с ошибками — строки не сверяем.
    """

    def clean(self) -> None:
        if any(self.errors):
            return
        invoice: Invoice = self.instance
        live = [
            form
            for form in self.forms
            if "placement" in form.fields
            and form.cleaned_data.get("placement") is not None
            and not form.cleaned_data.get("DELETE")
        ]
        placements = [form.cleaned_data["placement"] for form in live]
        # Раньше штатной проверки уникальности: её подпись про «повторяющееся значение».
        if len({placement.pk for placement in placements}) != len(placements):
            raise forms.ValidationError("Размещение в счёте дважды — оставьте одну строку.")
        super().clean()
        if invoice.amount_cents is None or invoice.seller_id is None:
            return
        errors = invoices.item_errors(
            invoice, placements, currency=invoice.currency, seller_id=invoice.seller_id
        )
        if errors:
            raise forms.ValidationError(errors)
        unchanged = not any(form.has_changed() for form in live) and not self.deleted_forms
        if unchanged and not _total_changed(invoice):
            return
        given = [form.cleaned_data.get("amount_cents") for form in live]
        try:
            values = invoices.shares(invoice.amount_cents, given, invoice.currency)
        except invoices.ShareError as error:
            raise forms.ValidationError(str(error)) from error
        for form, value in zip(live, values, strict=True):
            form.cleaned_data["amount_cents"] = value
            form.instance.amount_cents = value


def _total_changed(invoice: Invoice) -> bool:
    """Сумма или валюта счёта не те, что в базе: доли надо сверить заново."""
    if invoice.pk is None:
        return True
    before = Invoice.objects.filter(pk=invoice.pk).values_list("amount_cents", "currency").first()
    return before != (invoice.amount_cents, invoice.currency)


class AnchorSelect(forms.Select):
    """Выбор анкора: обычный <select>, seo/anchors.js превращает его в поле с поиском.

    У каждого варианта — продукт, адрес и тип страницы: поле показывает
    анкоры продукта размещения и подставляет адрес в «Куда ведёт». У безанкора —
    язык: при виде «Без анкора» поле показывает безанкоры выбранного языка. `legacy` —
    текст старой ссылки без анкора из списка: остаётся выбранным, пока не
    выберут анкор.
    """

    legacy: str = ""

    def __init__(self, attrs: dict[str, Any] | None = None) -> None:
        super().__init__({"data-anchor-select": "", **(attrs or {})})

    def create_option(
        self,
        name: str,
        value: Any,
        label: Any,
        selected: Any,
        index: int,
        subindex: int | None = None,
        attrs: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        option = super().create_option(name, value, label, selected, index, subindex, attrs)
        keyword = getattr(value, "instance", None)
        if isinstance(keyword, Keyword):
            option["attrs"].update(
                {
                    "data-product": str(keyword.product_id),
                    # У безанкора списка нет — он из любого региона (ADR-086).
                    "data-list": str(keyword.anchor_list_id or ""),
                    "data-url": keyword.target_url,
                    "data-type": keyword.page_type or "",
                    "data-naked": "1" if keyword.anchor_type in NAKED_TYPES else "",
                    # Поле «Язык» фильтрует безанкоры по языку.
                    "data-language": keyword.language or "",
                    "data-language-name": language_name(keyword.language)
                    if keyword.language
                    else "",
                }
            )
        elif value == "" and self.legacy:
            option["label"] = f"«{self.legacy}» — нет в анкорах"
            option["attrs"]["data-legacy"] = "1"
        return option


# «Вид ссылки» в форме (ADR-086): три пункта вместо пяти видов. Разбавленный
# определяет «по тексту», подвид безанкора — выбранный безанкор.
KIND_AUTO = ""
KIND_EXACT = "exact"
KIND_NAKED = "naked"
KIND_CHOICES = [
    (KIND_AUTO, "По тексту"),
    (KIND_EXACT, "Прямой"),
    (KIND_NAKED, "Без анкора"),
]


def naked_languages(current: str | None = None) -> list[tuple[str, str]]:
    """Языки безанкоров для выбора: английский первым, остальные по названию."""
    codes = {
        code
        for code in Keyword.objects.filter(
            is_active=True, anchor_list__isnull=True, language__isnull=False
        )
        .values_list("language", flat=True)
        .distinct()
        if code
    }
    return language_choices(codes, current)


def language_choices(codes: set[str], current: str | None = None) -> list[tuple[str, str]]:
    """Коды языков → варианты выбора; язык анкора ссылки — даже если он выключен."""
    if current:
        codes = codes | {current}
    ordered = sorted(codes, key=lambda code: (code != "en", language_name(code)))
    return [(code, language_name(code)) for code in ordered]


class PlacementLinkForm(forms.ModelForm):  # type: ignore[type-arg]
    """Ссылка размещения: вид ссылки, ключ, текст на сайте и куда ведёт (ADR-069).

    Текст пустой — берётся текст анкора, ссылка прямая. Свой текст с ключом
    внутри («Convertio's mp4 to mp3 converter») — разбавленная; ключ не выбран —
    подставляется найденный во фразе (`apps.keywords.matching`). Вид «по
    тексту» определяет система; выбранного ключа во фразе нет — разбавленная.
    «Без анкора» (ADR-086) — язык, затем безанкор этого языка: подвид (бренд,
    адрес, слово) и адрес берутся из безанкора. Текст и адрес сохранённой
    ссылки форма сама не меняет.
    """

    keyword = forms.ModelChoiceField(
        label="Анкор",
        queryset=Keyword.objects.none(),
        required=False,
        widget=AnchorSelect,
        empty_label="— выберите анкор —",
    )
    text = forms.CharField(
        label="Текст на сайте",
        required=False,
        max_length=500,
        widget=forms.TextInput(attrs={"data-anchor-text": "", "autocomplete": "off"}),
        help_text="Пусто — текст анкора. С брендом или словами вокруг ключа — разбавленная ссылка.",
    )
    kind = forms.ChoiceField(
        label="Вид ссылки",
        required=False,
        choices=KIND_CHOICES,
        widget=forms.Select(attrs={"data-anchor-kind": ""}),
        help_text="«По тексту» — прямой или разбавленный определит система."
        " «Без анкора» — выберите язык, затем безанкор.",
    )
    # Не поле ссылки: по нему поле «Анкор» показывает безанкоры языка (seo/anchors.js).
    language = forms.ChoiceField(
        label="Язык",
        required=False,
        choices=[("", "—")],
        widget=forms.Select(attrs={"data-anchor-language": ""}),
        help_text="Язык сайта, куда ведёт безанкор: адрес подставится сам.",
    )
    target_url = forms.CharField(
        label="Куда ведёт",
        required=False,
        max_length=2000,
        widget=forms.URLInput(attrs={"data-anchor-url": "", "class": "vURLField"}),
        help_text="Подставляется из анкора; если адрес другой — впишите свой.",
    )

    class Meta:
        model = PlacementLink
        fields = ("keyword", "target_url")

    def __init__(
        self,
        *args: Any,
        product_id: int | None = None,
        placement: Placement | None = None,
        languages: set[str] | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        self.product_id = product_id
        # Размещение формы: его список анкоров ставит форма размещения при проверке,
        # а она проверяется раньше ссылок — поэтому список читаем при проверке.
        self.placement = placement
        field = self.fields["keyword"]
        assert isinstance(field, forms.ModelChoiceField)
        current = self.instance.keyword_id
        # Активные анкоры всех продуктов: поле само оставит анкоры продукта
        # размещения; выключенный анкор этой ссылки — тоже, иначе он пропал бы.
        field.queryset = (
            Keyword.objects.filter(Q(is_active=True) | Q(pk=current))
            .only(
                "pk",
                "keyword",
                "product_id",
                "anchor_list_id",
                "target_url",
                "page_type",
                "anchor_type",
                "language",
            )
            .order_by("product_id", "anchor_list_id", "keyword")
        )
        field.widget.attrs["data-match-url"] = reverse("admin:keywords_anchor_match")
        link = self.instance
        keyword = link.keyword if current else None
        language = keyword.language if keyword is not None and keyword.is_naked else None
        language_field = self.fields["language"]
        assert isinstance(language_field, forms.ChoiceField)
        # Языки — один запрос на набор ссылок (`languages` от набора), иначе свой.
        language_field.choices = [
            ("", "—"),
            *(
                language_choices(languages, language)
                if languages is not None
                else naked_languages(language)
            ),
        ]
        language_field.initial = language or ""
        if (keyword is not None and keyword.is_naked) or link.anchor_type in NAKED_TYPES:
            self.fields["kind"].initial = KIND_NAKED
        elif link.pk is not None and link.anchor and link.anchor_type == AnchorType.EXACT:
            # «Прямой» показываем, только если текст дал бы другой вид: иначе
            # «по тексту», и правка текста пересчитает вид.
            auto = (
                matching.kind(link.anchor, keyword.keyword, keyword.anchor_type)
                if keyword is not None
                else None
            )
            if auto != AnchorType.EXACT:
                self.fields["kind"].initial = KIND_EXACT
        if link.pk is not None and link.anchor:
            self.fields["text"].initial = link.anchor
        if link.pk is not None and current is None and link.anchor:
            widget = field.widget
            assert isinstance(widget, AnchorSelect)
            widget.legacy = link.anchor
            field.empty_label = ""

    def clean(self) -> dict[str, Any] | None:
        data = super().clean()
        if data is None:
            return None
        keyword: Keyword | None = data.get("keyword")
        url = (data.get("target_url") or "").strip()
        text = " ".join((data.get("text") or "").split())
        chosen = data.get("kind") or None
        product_id = self._product_id()
        if keyword is not None and product_id and keyword.product_id != product_id:
            self.add_error("keyword", "Анкор другого продукта — выберите анкор этого размещения.")
            return data
        anchor_list = self._anchor_list()
        changed = self.instance.pk is None or "keyword" in self.changed_data
        if (
            keyword is not None
            and anchor_list is not None
            and changed
            # Безанкор — без списка, его ставят из любого региона (ADR-086).
            and keyword.anchor_list_id is not None
            and keyword.anchor_list_id != anchor_list.pk
        ):
            # Старая ссылка с анкором другого списка остаётся как была — история.
            other = AnchorList.objects.get(pk=keyword.anchor_list_id).region_name
            mine = anchor_list.region_name
            self.add_error(
                "keyword",
                f"Анкор из списка «{other}», а у размещения — «{mine}»:"
                " выберите анкор этого списка или смените список над ссылками.",
            )
            return data
        # Ключ по фразе — только когда фразу ввели: сохранённую ссылку без ключа
        # обычное сохранение молча не привязывает.
        typed = self.instance.pk is None or "text" in self.changed_data
        if keyword is None and text and product_id and typed:
            pool = matching.candidates(product_id, anchor_list.pk if anchor_list else None)
            found = matching.find(text, pool, url=url or None)
            if found.ambiguous:
                names = ", ".join(f"«{c.keyword}»" for c in found.candidates[:4])
                self.add_error(
                    "keyword", f"Во фразе ключи на разные страницы: {names} — выберите анкор."
                )
                return data
            if found.keyword is not None:
                keyword = Keyword.objects.get(pk=found.keyword.id)
                data["keyword"] = keyword
                self.instance.keyword = keyword
        if keyword is not None:
            text = text or keyword.keyword
            kind = self._kind(chosen, text, keyword, changed)
            if kind is None:
                self.add_error(
                    "keyword",
                    f"«{keyword.keyword}» — не безанкор: для «Без анкора» выберите язык,"
                    " затем безанкор, или смените вид ссылки.",
                )
            self.instance.anchor = text
            self.instance.anchor_type = kind
            if not url:
                url = keyword.target_url
        elif text and (self.instance.pk is None or typed):
            # Фраза без ключа из списка: ссылка сохраняется как есть, в долях —
            # отдельной строкой «без анкора из списка».
            self.instance.anchor_type = self._free_kind(chosen, text)
            self.instance.anchor = text
        elif self.instance.pk is not None and self.instance.anchor:
            if chosen:
                self.instance.anchor_type = self._free_kind(chosen, self.instance.anchor)
        else:
            if url:
                self.add_error("keyword", "Выберите анкор или впишите текст ссылки.")
            return data
        if url and not url.startswith(("http://", "https://")):
            self.add_error("target_url", "Адрес страницы целиком: https://…")
        elif not url:
            self.add_error("target_url", "Впишите, куда ведёт ссылка.")
        data["target_url"] = url
        return data

    def _kind(
        self, chosen: str | None, text: str, keyword: Keyword, changed: bool
    ) -> AnchorType | None:
        """Вид ссылки с ключом; None — «Без анкора», а выбран не безанкор."""
        if chosen == KIND_NAKED:
            if keyword.is_naked:
                return AnchorType(keyword.anchor_type)
            # Старая ссылка, где вид «бренд» выбрали у ключа вручную, — как была.
            before = self.instance.anchor_type
            if not changed and before in NAKED_TYPES:
                return AnchorType(before)
            return None
        if chosen == KIND_EXACT:
            return AnchorType.EXACT
        found = matching.kind(text, keyword.keyword, keyword.anchor_type)
        if found is not None:
            return found
        # Ключа во фразе нет, а выбрал его человек («converting MP4 into MP3»):
        # фраза вокруг ключа — разбавленная, безанкор — своего подвида.
        if keyword.is_naked:
            return AnchorType(keyword.anchor_type)
        return AnchorType.DILUTED

    def _free_kind(self, chosen: str | None, text: str) -> AnchorType | None:
        """Вид фразы без анкора из списка: безанкор — подвид по тексту; не выбран — пусто."""
        if chosen == KIND_EXACT:
            return AnchorType.EXACT
        if chosen == KIND_NAKED:
            before = self.instance.anchor_type
            if before in NAKED_TYPES and text == self.instance.anchor:
                return AnchorType(before)
            product_id = self._product_id()
            product = Product.objects.filter(pk=product_id).first() if product_id else None
            if product is None:
                return AnchorType.GENERIC
            return matching.naked_type(text, product.name, product.domain)
        return None

    def _anchor_list(self) -> AnchorList | None:
        """Список анкоров размещения — выбранный в блоке над ссылками (ADR-075)."""
        placement = self.placement
        if placement is None:
            try:
                placement = self.instance.placement
            except Placement.DoesNotExist:
                return None
        return placement.anchor_list if placement.anchor_list_id is not None else None

    def _product_id(self) -> int | None:
        """Продукт размещения: его передаёт набор ссылок, у нового размещения — из формы."""
        if self.product_id is not None:
            return self.product_id
        try:
            placement: Placement = self.instance.placement
        except Placement.DoesNotExist:
            return None
        return placement.product_id


class PlacementLinkFormSet(BaseInlineFormSet):  # type: ignore[type-arg]
    """Ссылки статьи: номер новой ссылки — следующий за последним у размещения."""

    # Языки безанкоров — один раз на набор, а не запросом на каждую ссылку.
    _languages: set[str]

    def get_form_kwargs(self, index: int | None) -> dict[str, Any]:
        # Продукт и размещение — для поиска ключа во фразе и проверки анкора и его списка.
        if not hasattr(self, "_languages"):
            self._languages = {code for code, _ in naked_languages()}
        return {
            **super().get_form_kwargs(index),
            "product_id": self.instance.product_id,
            "placement": self.instance,
            "languages": self._languages,
        }

    def save_new(self, form: forms.ModelForm, commit: bool = True) -> Any:  # type: ignore[type-arg]
        link = form.save(commit=False)
        link.placement = self.instance
        if link.link_index is None:
            last = PlacementLink.objects.filter(placement=self.instance).aggregate(
                last=Max("link_index")
            )["last"]
            link.link_index = (last or 0) + 1
        if commit:
            link.save()
        return link
