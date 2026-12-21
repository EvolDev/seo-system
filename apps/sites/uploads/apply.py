"""Запись плана загрузки в базу — в одной транзакции её открывает `service.write`.

По видам данных (ADR-033, ADR-043, ADR-044):
- площадки — одна на домен: новых нет — создаются со статусом «Новая» под
  все продукты. Факты карточки Collaborator перезаписываются непустыми
  значениями каталога; тип ссылки хранится только у предложения продавца;
- предложения — снимок на дату цен: та же дата обновляется на месте,
  кроме рабочей цены — та остаётся, другая цена встаёт рядом новой строкой;
- рабочая цена — по решению плана; старые неразобранные цены того же
  продавца за ту же услугу разбираются сами: их сменила новая;
- метрики продавца — снимок с продавцом на дату цен;
- наша заметка из файла — в историю, тот же текст второй раз не пишется;
- все площадки файла — в рабочий список «<продавец> · <дата>».
"""

import datetime as dt
from collections import Counter
from collections.abc import Sequence
from enum import StrEnum
from typing import Any

from django.utils import timezone

from apps.sites import countries, latest
from apps.sites.models import (
    MetricSource,
    PlacementType,
    Site,
    SiteList,
    SiteListItem,
    SiteMetric,
    SiteNote,
    SitePrice,
    Upload,
    UploadItem,
    UploadKind,
    ensure_product_sites,
)
from apps.sites.uploads.plan import LIST_LIMIT, Plan, PlanItem, start_of_day

# Факты карточки Collaborator — поля `sites`, их пишет только каталог.
CARD_FIELDS = (
    "source",
    "collaborator_url",
    "language",
    "languages",
    "topics",
    "declared_topics",
    "site_type",
    "links_allowed",
    "marks_as_ad",
)
PRICE_FIELDS = (
    "placement_cents",
    "currency",
    "gray_cents",
    "writing_cents",
    "announce_cents",
    "extra",
    "link_type",
    "link_type_manual",
)
METRIC_FIELDS = ("dr", "organic_traffic", "total_keywords")
BATCH = 1000


def list_name(seller: str, day: dt.date, site_countries: Sequence[str] | None = None) -> str:
    """«Collaborator · US, KZ · 21.12.2026»: страны загрузки — в названии (ADR-089),
    иначе выгрузки разных стран одного дня слились бы в один список."""
    where = ", ".join(code.upper() for code in site_countries or ())
    return " · ".join(part for part in (seller, where, f"{day:%d.%m.%Y}") if part)


class Part(StrEnum):
    """Что записать из файла — галочки у кнопок каталога (ADR-044)."""

    PRICES = "prices"
    METRICS = "metrics"
    CARD = "card"

    @property
    def label(self) -> str:
        return {
            "prices": "цены",
            "metrics": "метрики: DR, трафик, ключи",
            "card": "описание: тематики, языки, тип сайта, реклама",
        }[self.value]

    @property
    def short(self) -> str:
        return {"prices": "цены", "metrics": "метрики", "card": "описание"}[self.value]


ALL_PARTS = frozenset(Part)


class Writer:
    """Один проход записи. Счётчики — в `counts`, они же — итог для человека.

    `parts` — что писать: цены (предложения, рабочая цена, разбор),
    метрики, карточку. Без карточки новая площадка заводится с одним
    доменом и источником. Площадки всегда попадают в рабочий список.
    """

    def __init__(self, upload: Upload, plan: Plan, parts: frozenset[Part] = ALL_PARTS) -> None:
        self.upload = upload
        self.plan = plan
        self.parts = parts
        self.seller = upload.get_seller()
        self.checked_at = start_of_day(upload.prices_date)
        self.now = timezone.now()
        self.counts: Counter[str] = Counter()
        self.facts_changed: list[str] = []
        self.facts_changed_total = 0
        self.site_ids: dict[str, int] = {domain: s.id for domain, s in plan.sites.items()}
        self.created: set[str] = set()

    def run(self) -> dict[str, Any]:
        self._create_sites()
        if Part.CARD in self.parts:
            self._update_sites()
        if Part.PRICES in self.parts:
            prices = self._write_offers()
            self._move_working(prices)
            self._supersede()
        if Part.METRICS in self.parts:
            self._metrics()
        self._notes()
        site_list = self._site_list()
        if Part.PRICES in self.parts:
            self._items(prices)
        self.upload.site_list = site_list
        # Копия «площадки на сегодня» (E1-11): пересчитываем площадки загрузки
        # здесь же, одной транзакцией с записью. Иначе список показывал бы
        # прежние DR и цены до следующего полного пересчёта.
        latest.refresh(self.site_ids.values())
        return {
            "counts": dict(self.counts),
            "list": site_list.name,
            "facts_changed": self.facts_changed,
            "facts_changed_total": self.facts_changed_total,
        }

    # --- Площадки ---

    def _create_sites(self) -> None:
        new: list[Site] = []
        seen: set[str] = set()
        for item in self.plan.items:
            record = item.record
            if item.site is not None or record.domain in seen:
                continue
            seen.add(record.domain)
            fields: dict[str, object]
            if Part.CARD not in self.parts:
                fields = {"source": record.card["source"] if record.card else self.seller.name}
            elif record.card is not None:
                fields = {k: v for k, v in record.card.items() if k in CARD_FIELDS}
            else:
                fields = {"source": self.seller.name}
            if record.countries:
                fields["countries"] = countries.merge(record.countries)
            new.append(Site(domain=record.domain, **fields))
        # Удалённая раньше площадка не создаётся заново (домен уникален и среди
        # удалённых), а возвращается: пометка снимается, описание обновляется.
        restored = [site for site in new if site.domain in self.plan.restore]
        new = [site for site in new if site.domain not in self.plan.restore]
        for site in restored:
            site.pk = self.plan.restore[site.domain]
            site.is_deleted = False
            site.updated_at = self.now
            self.site_ids[site.domain] = site.pk
        if restored:
            names = {"is_deleted", "updated_at"} | {
                name
                for site in restored
                for name in (*CARD_FIELDS, "countries")
                if getattr(site, name) is not None
            }
            Site.all_objects.bulk_update(restored, sorted(names), batch_size=BATCH)
        self.counts["sites_restored"] = len(restored)
        # bulk_create не вызывает save(): домен уже нормализован при разборе,
        # строки «продукт × площадка» создаёт ensure_product_sites одним вызовом.
        created = Site.all_objects.bulk_create(new, batch_size=BATCH)
        ensure_product_sites(site_ids=[site.pk for site in created])
        for site in created:
            self.site_ids[site.domain] = site.pk
            self.created.add(site.domain)
        self.counts["sites_created"] = len(created)

    def _update_sites(self) -> None:
        """Факты карточки из каталога; тип ссылки записывается отдельно у предложения.

        Страны площадки (ADR-089) из файла и выбранные при загрузке добавляются к
        тем, что уже есть, и ничего не стирают. Кому добавятся — сводка до записи.
        """
        records = {
            item.record.domain: item.record
            for item in self.plan.items
            if item.site is not None
            and (
                item.record.card is not None
                or item.record.link_type is not None
                or bool(item.record.countries)
            )
        }
        if not records:
            return
        changed: list[Site] = []
        fields: set[str] = set()
        ids = [self.site_ids[domain] for domain in records]
        for start in range(0, len(ids), BATCH):
            for site in Site.all_objects.filter(pk__in=ids[start : start + BATCH]):
                record = records[site.domain]
                updates: dict[str, object]
                if record.card is not None:
                    updates = {
                        k: v for k, v in record.card.items() if v is not None and k in CARD_FIELDS
                    }
                else:
                    updates = {}
                diff = [k for k, v in updates.items() if getattr(site, k) != v]
                for name in diff:
                    self.facts_changed_total += 1
                    if len(self.facts_changed) < LIST_LIMIT:
                        self.facts_changed.append(
                            f"{site.domain}: «{_label(name)}» {_show(getattr(site, name))} → "
                            f"{_show(updates[name])}"
                        )
                    setattr(site, name, updates[name])
                merged = countries.merge(site.countries, record.countries)
                if merged != countries.merge(site.countries):
                    site.countries = merged
                    diff.append("countries")
                    self.counts["countries_updated"] += 1
                if diff:
                    site.updated_at = self.now
                    fields.update(diff)
                    changed.append(site)
        if changed:
            Site.all_objects.bulk_update(changed, [*sorted(fields), "updated_at"], batch_size=BATCH)
        self.counts["sites_updated"] = len(changed)

    # --- Предложения и рабочая цена ---

    def _write_offers(self) -> list[SitePrice]:
        """Предложение каждой строки плана; порядок результата — порядок `plan.items`."""
        ids = list({self.site_ids[item.record.domain] for item in self.plan.items})
        today: dict[tuple[int, str], SitePrice] = {}
        for start in range(0, len(ids), BATCH):
            rows = SitePrice.objects.filter(
                site_id__in=ids[start : start + BATCH],
                seller=self.seller,
                checked_at=self.checked_at,
            ).order_by("pk")
            for row in rows:
                today[(row.site_id, row.placement_type)] = row
        # Последняя ручная правка относится только к этому продавцу и услуге.
        previous = {
            (site_id, service): (link_type, manual, writing, announce)
            for site_id, service, link_type, manual, writing, announce in SitePrice.objects.filter(
                site_id__in=ids, seller=self.seller
            )
            .order_by("site_id", "placement_type", "-checked_at", "-pk")
            .distinct("site_id", "placement_type")
            .values_list(
                "site_id",
                "placement_type",
                "link_type",
                "link_type_manual",
                "writing_cents",
                "announce_cents",
            )
        }
        previous_types = {key: (row[0], row[1]) for key, row in previous.items()}
        overrides = {key: value for key, (value, manual) in previous_types.items() if manual}
        result: list[SitePrice] = []
        new: list[SitePrice] = []
        updated: list[SitePrice] = []
        for item in self.plan.items:
            site_id = self.site_ids[item.record.domain]
            values = self._price_values(item)
            key = (site_id, item.service)
            self._extra_prices(values, item.service, previous.get(key))
            if values["link_type"] is None and key in previous_types:
                values["link_type"] = previous_types[key][0]
            if key in overrides:
                values["link_type"] = overrides[key]
                values["link_type_manual"] = True
            reviewed = None if item.decision.needs_decision else self.now
            existing = today.get((site_id, item.service))
            working_id = item.site.working.id if item.site and item.site.working else None
            # Снимок «снято с продажи» той же даты не перезаписываем (ADR-068): цена
            # встаёт рядом новой строкой — она новее, а снятие остаётся в истории.
            if existing is not None and existing.pk != working_id and not existing.withdrawn:
                # Снимок этой даты — обновляется на месте.
                for name, value in values.items():
                    setattr(existing, name, value)
                existing.reviewed_at = (existing.reviewed_at or self.now) if reviewed else None
                updated.append(existing)
                result.append(existing)
            elif existing is not None and all(getattr(existing, k) == v for k, v in values.items()):
                # Рабочая цена этой даты та же — повторная загрузка ничего не меняет.
                result.append(existing)
                self.counts["offers_unchanged"] += 1
            else:
                offer = SitePrice(
                    site_id=site_id,
                    seller=self.seller,
                    placement_type=item.service,
                    source=MetricSource.CSV_IMPORT,
                    checked_at=self.checked_at,
                    reviewed_at=reviewed,
                    **values,
                )
                new.append(offer)
                result.append(offer)
        SitePrice.objects.bulk_create(new, batch_size=BATCH)
        if updated:
            SitePrice.objects.bulk_update(updated, [*PRICE_FIELDS, "reviewed_at"], batch_size=BATCH)
        self.counts["offers_created"] = len(new)
        self.counts["offers_updated"] = len(updated)
        return result

    def _extra_prices(
        self, values: dict[str, object], service: str, previous: tuple[Any, ...] | None
    ) -> None:
        """Написание и анонс, которых нет в файле прайса (ADR-071).

        Своя цена из файла главнее; нет её — сумма для всех площадок, вписанная
        в сводке загрузки; нет и её — прежняя цена того же продавца за ту же
        услугу: её могли вписать в карточке, и новый прайс без этой колонки не
        должен её стирать. У вставки ссылки статьи и анонса нет; каталог
        Collaborator цены услуг даёт сам — ему ничего не подставляем.
        """
        if self.upload.kind != UploadKind.PRICE_LIST or service == PlacementType.LINK_INSERTION:
            return
        for index, column, default in (
            (2, "writing_cents", self.upload.writing_cents),
            (3, "announce_cents", self.upload.announce_cents),
        ):
            if values[column] is not None:
                continue
            if default is not None:
                values[column] = default
                self.counts[f"{column}_default"] += 1
            elif previous is not None and previous[index] is not None:
                values[column] = previous[index]

    def _price_values(self, item: PlanItem) -> dict[str, object]:
        record = item.record
        return {
            "placement_cents": item.cents,
            "currency": self.plan.currency,
            **record.price_fields(),
            "extra": record.extra or None,
            "link_type": record.link_types.get(item.service, record.link_type),
            "link_type_manual": False,
        }

    def _move_working(self, prices: Sequence[SitePrice]) -> None:
        moved: dict[int, int] = {}
        for item, price in zip(self.plan.items, prices, strict=True):
            if item.decision.becomes_working:
                moved[self.site_ids[item.record.domain]] = price.pk
        sites = []
        for site_id, price_id in moved.items():
            site = Site(pk=site_id, price_id=price_id, updated_at=self.now)
            sites.append(site)
        # bulk_update по готовым объектам: читать 45 000 площадок ради одного поля не нужно.
        Site.all_objects.bulk_update(sites, ["price", "updated_at"], batch_size=BATCH)
        self.counts["working_set"] = len(sites)

    def _supersede(self) -> None:
        """Старые неразобранные цены продавца за ту же услугу сменила новая — разобраны."""
        by_service: dict[str, list[int]] = {}
        for item in self.plan.items:
            by_service.setdefault(item.service, []).append(self.site_ids[item.record.domain])
        total = 0
        for service, ids in by_service.items():
            for start in range(0, len(ids), BATCH):
                total += SitePrice.objects.filter(
                    site_id__in=ids[start : start + BATCH],
                    seller=self.seller,
                    placement_type=service,
                    reviewed_at__isnull=True,
                    checked_at__lt=self.checked_at,
                ).update(reviewed_at=self.now)
        self.counts["offers_superseded"] = total

    # --- Метрики, заметки, список ---

    def _metrics(self) -> None:
        records = {
            item.record.domain: item.record
            for item in self.plan.items
            if any(item.record.metrics.get(name) is not None for name in METRIC_FIELDS)
        }
        ids = [self.site_ids[domain] for domain in records]
        existing: dict[int, SiteMetric] = {}
        for start in range(0, len(ids), BATCH):
            for metric in SiteMetric.objects.filter(
                site_id__in=ids[start : start + BATCH],
                source=MetricSource.CSV_IMPORT,
                seller=self.seller,
                checked_at=self.checked_at,
            ):
                existing[metric.site_id] = metric
        new: list[SiteMetric] = []
        updated: list[SiteMetric] = []
        for domain, record in records.items():
            site_id = self.site_ids[domain]
            values = {name: record.metrics.get(name) for name in METRIC_FIELDS}
            row = existing.get(site_id)
            if row is None:
                new.append(
                    SiteMetric(
                        site_id=site_id,
                        seller=self.seller,
                        source=MetricSource.CSV_IMPORT,
                        checked_at=self.checked_at,
                        **values,
                    )
                )
            elif any(getattr(row, k) != v for k, v in values.items()):
                for name, value in values.items():
                    setattr(row, name, value)
                updated.append(row)
        SiteMetric.objects.bulk_create(new, batch_size=BATCH)
        SiteMetric.objects.bulk_update(updated, list(METRIC_FIELDS), batch_size=BATCH)
        self.counts["metrics_created"] = len(new)
        self.counts["metrics_updated"] = len(updated)

    def _notes(self) -> None:
        notes = {
            item.record.domain: item.record.note for item in self.plan.items if item.record.note
        }
        if not notes:
            return
        ids = [self.site_ids[domain] for domain in notes]
        known = set(SiteNote.objects.filter(site_id__in=ids).values_list("site_id", "body"))
        new = [
            SiteNote(site_id=self.site_ids[domain], body=body, source=self.upload.file_name)
            for domain, body in notes.items()
            if (self.site_ids[domain], body) not in known
        ]
        SiteNote.objects.bulk_create(new)
        self.counts["notes_created"] = len(new)

    def _site_list(self) -> SiteList:
        site_list, _ = SiteList.objects.get_or_create(
            name=list_name(self.seller.name, self.upload.prices_date, self.upload.site_countries),
            defaults={"source": self.upload.file_name},
        )
        domains = {item.record.domain for item in self.plan.items}
        ids = [self.site_ids[domain] for domain in domains]
        present = set(
            SiteListItem.objects.filter(site_list=site_list).values_list("site_id", flat=True)
        )
        new = [
            SiteListItem(
                site_list=site_list, site_id=self.site_ids[d], first_seen=d in self.created
            )
            for d in domains
            if self.site_ids[d] not in present
        ]
        SiteListItem.objects.bulk_create(new, batch_size=BATCH)
        self.counts["list_items_created"] = len(new)
        self.counts["list_sites"] = len(ids)
        return site_list

    def _items(self, prices: Sequence[SitePrice]) -> None:
        # Кнопки каталога можно нажимать снова. На цену — одна строка разбора,
        # первая: в ней положение на момент записи и рабочая цена до загрузки,
        # по которой отмена загрузки возвращает прежнюю.
        written = set(UploadItem.objects.filter(upload=self.upload).values_list("price", flat=True))
        items = []
        for item, price in zip(self.plan.items, prices, strict=True):
            if price.pk in written:
                continue
            working = item.site.working if item.site else None
            items.append(
                UploadItem(
                    upload=self.upload,
                    site_id=self.site_ids[item.record.domain],
                    price_id=price.pk,
                    ref_price_id=working.id if working else None,
                    review_group=item.decision.group,
                    needs_decision=item.decision.needs_decision,
                    auto_applied=item.decision.becomes_working,
                    site_created=item.record.domain in self.created,
                    line=item.record.line,
                    source_value=item.record.source_value,
                )
            )
        UploadItem.objects.bulk_create(items, batch_size=BATCH)
        self.counts["items"] = len(items)
        self.counts["needs_decision"] = sum(i.decision.needs_decision for i in self.plan.items)


def _label(name: str) -> str:
    field = Site._meta.get_field(name)
    return str(getattr(field, "verbose_name", name))


def _show(value: object) -> str:
    if value is None or value == "":
        return "пусто"
    if isinstance(value, bool):
        return "да" if value else "нет"
    if isinstance(value, list):
        return ", ".join(str(item) for item in value)
    return str(value)
