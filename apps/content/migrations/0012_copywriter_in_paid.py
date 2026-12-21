"""Копирайтер: цена статьи входит в «Заплачено» размещения или идёт отдельно (ADR-088).

Пользователь (21.12.2026): статьи почти всех копирайтеров оплачиваются вместе с
размещением — их цена уже вписана в «Заплачено», а статьи Lilit оплачиваются
отдельно и не из бюджета. По умолчанию — «входит», как у большинства.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("content", "0011_site_list_filter"),
    ]

    operations = [
        migrations.AddField(
            model_name="copywriter",
            name="in_paid",
            field=models.BooleanField(
                db_default=True,
                default=True,
                help_text=(
                    "Да — «Заплачено» размещения = публикация + статья, «Экономика» считает"
                    " статью в бюджете. Нет — копирайт отдельно, не из бюджета."
                ),
                verbose_name="цена статьи входит в «Заплачено»",
            ),
        ),
    ]
