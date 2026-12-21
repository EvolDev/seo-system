"""Несколько стран у площадки (ADR-089) вместо одной (ADR-082).

Пользователь (21.12.2026): выгрузки Collaborator по странам (USA, KZ) — площадка
бывает про несколько стран, в колонке `Country` каталога их список
(«Ukraine,Kazakhstan,Germany»). Страна переносится в список из одного кода. Журнал
загрузок (ADR-060) помнит строки площадок с прежней колонкой — в нём `country`
тоже становится списком `countries`, иначе отмена старой загрузки стёрла бы страны.
Переписываются только строки журнала со страной или с её правкой: пустая страна
и так вернётся пустой (неизвестные ключи `jsonb_populate_recordset` пропускает),
а строк площадок в журнале прода — сотни тысяч.
"""

from django.contrib.postgres.fields import ArrayField
from django.db import migrations, models

FORWARD = """
UPDATE sites SET countries = ARRAY[country]::varchar(2)[] WHERE country IS NOT NULL;
UPDATE upload_changes
SET before = CASE WHEN before ? 'country'
                  THEN (before - 'country') || jsonb_build_object(
                      'countries', CASE WHEN before->>'country' IS NULL THEN 'null'::jsonb
                                        ELSE jsonb_build_array(before->>'country') END)
                  ELSE before END,
    after = CASE WHEN after ? 'country'
                 THEN (after - 'country') || jsonb_build_object(
                     'countries', CASE WHEN after->>'country' IS NULL THEN 'null'::jsonb
                                       ELSE jsonb_build_array(after->>'country') END)
                 ELSE after END
WHERE table_name = 'sites' AND (before->>'country' IS NOT NULL OR after ? 'country');
"""

BACKWARD = """
UPDATE sites SET country = countries[1] WHERE countries IS NOT NULL;
UPDATE upload_changes
SET before = CASE WHEN before ? 'countries'
                  THEN (before - 'countries') || jsonb_build_object('country', before->'countries'->0)
                  ELSE before END,
    after = CASE WHEN after ? 'countries'
                 THEN (after - 'countries') || jsonb_build_object('country', after->'countries'->0)
                 ELSE after END
WHERE table_name = 'sites' AND (before ? 'countries' OR after ? 'countries');
"""


class Migration(migrations.Migration):
    dependencies = [
        ("sites", "0034_site_country"),
    ]

    operations = [
        migrations.AddField(
            model_name="site",
            name="countries",
            field=ArrayField(
                base_field=models.CharField(max_length=2),
                blank=True,
                null=True,
                size=None,
                verbose_name="страны площадки",
            ),
        ),
        migrations.AddField(
            model_name="upload",
            name="site_countries",
            field=ArrayField(
                base_field=models.CharField(max_length=2),
                blank=True,
                null=True,
                size=None,
                verbose_name="страны площадок файла",
            ),
        ),
        migrations.RunSQL(FORWARD, BACKWARD),
        migrations.RemoveField(model_name="site", name="country"),
    ]
