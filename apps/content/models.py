"""Блоки 4–5 модели данных: настройки, промпты, копирайтеры.

Пока только `prompt_templates` и `prompt_variants` — на них ссылается
`llm_calls` (ADR-031), и `domain_settings` — из неё читает порог написания
`v_product_site_latest` (E1-05). Статьи, пул знаний и правила появятся в
своих задачах. Как модели повторяют `schema.sql` — ADR-029.
"""

from typing import ClassVar

from django.db import models
from django.db.models.functions import Lower

from config.db import PgNow


class PromptTemplate(models.Model):
    """Задача и имя промпта, без текста.

    `product` пусто — общий шаблон, заполнен — локальный для продукта;
    локальный перекрывает общий той же задачи (ADR-030).
    """

    product = models.ForeignKey(
        "sites.Product",
        models.PROTECT,
        verbose_name="продукт",
        related_name="prompt_templates",
        null=True,
        blank=True,
        db_index=False,
    )
    task = models.TextField("задача")
    name = models.TextField("название")
    is_active = models.BooleanField("активен", default=True, db_default=True)
    created_at = models.DateTimeField("создан", db_default=PgNow())

    class Meta:
        db_table = "prompt_templates"
        verbose_name = "шаблон промпта"
        verbose_name_plural = "шаблоны промптов"

    def __str__(self) -> str:
        return f"{self.task} · {self.name}"


class PromptVariant(models.Model):
    """Конкретная формулировка промпта. Доля принятых — из двух счётчиков."""

    template = models.ForeignKey(
        PromptTemplate,
        models.PROTECT,
        verbose_name="шаблон",
        related_name="variants",
        db_index=False,
    )
    label = models.TextField("метка")
    body = models.TextField("текст промпта")
    times_used = models.IntegerField("использован, раз", default=0, db_default=0)
    times_accepted = models.IntegerField("принят, раз", default=0, db_default=0)
    is_active = models.BooleanField("активен", default=True, db_default=True)
    created_at = models.DateTimeField("создан", db_default=PgNow())

    class Meta:
        db_table = "prompt_variants"
        verbose_name = "вариант промпта"
        verbose_name_plural = "варианты промптов"

    def __str__(self) -> str:
        return f"{self.template} · {self.label}"


class DomainSetting(models.Model):
    """Порог, ориентир или список без критичности: ключ → значение в JSONB.

    `product` пусто — общее значение, заполнен — локальное для продукта;
    локальное перекрывает общее с тем же ключом (ADR-030). Какое значение
    действует для продукта — `apps.content.domain_settings.get_setting`.
    Какие ключи бывают — там же, `SETTING_KEYS`.
    """

    key = models.TextField("ключ")
    product = models.ForeignKey(
        "sites.Product",
        models.PROTECT,
        verbose_name="продукт",
        related_name="domain_settings",
        null=True,
        blank=True,
        db_index=False,
    )
    value = models.JSONField("значение")
    description = models.TextField("описание", null=True, blank=True)
    updated_at = models.DateTimeField("изменена", auto_now=True, db_default=PgNow())

    class Meta:
        db_table = "domain_settings"
        verbose_name = "настройка"
        verbose_name_plural = "настройки"
        constraints: ClassVar[list[models.BaseConstraint]] = [
            # NULLS NOT DISTINCT: двух общих значений одного ключа тоже быть не может.
            models.UniqueConstraint(
                fields=["key", "product"],
                name="domain_settings_key_product_id_key",
                nulls_distinct=False,
                violation_error_message="Эта настройка у этого продукта уже есть.",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.key} · {self.product or 'общее'}"


class Copywriter(models.Model):
    """Наш копирайтер: пишет статьи для площадок, где статью пишем мы (ADR-072).

    Ставка — за статью, справочно: при назначении она подставляется в
    размещение, и дальше цена статьи живёт там — смена ставки уже назначенные
    статьи не меняет. Имя уникально без учёта регистра. `in_paid` — статья
    оплачивается вместе с размещением и входит в его «Заплачено» (ADR-088).
    """

    name = models.TextField("имя")
    rate_cents = models.IntegerField("ставка за статью, центы", null=True, blank=True)
    currency = models.CharField("валюта ставки", max_length=3, default="EUR", db_default="EUR")
    contacts = models.TextField("контакты", null=True, blank=True)
    notes = models.TextField("заметки", null=True, blank=True)
    is_active = models.BooleanField(
        "работает",
        default=True,
        db_default=True,
        help_text="Не работает — не предлагается в размещении, его статьи остаются.",
    )
    # Статью оплачиваем вместе с размещением (ADR-088): её цена входит в
    # «Заплачено» размещения и в бюджет. Нет — копирайт отдельно, не из бюджета.
    in_paid = models.BooleanField(
        "цена статьи входит в «Заплачено»",
        default=True,
        db_default=True,
        help_text=(
            "Да — «Заплачено» размещения = публикация + статья, «Экономика» считает статью"
            " в бюджете. Нет — копирайт отдельно, не из бюджета."
        ),
    )
    created_at = models.DateTimeField("заведён", db_default=PgNow())

    class Meta:
        db_table = "copywriters"
        verbose_name = "копирайтер"
        verbose_name_plural = "копирайтеры"
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(
                Lower("name"),
                name="copywriters_name_key",
                violation_error_message="Копирайтер с таким именем уже есть (регистр не важен).",
            ),
        ]

    def __str__(self) -> str:
        return self.name
