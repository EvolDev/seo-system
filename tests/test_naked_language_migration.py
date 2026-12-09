"""Безанкор — продукта и языка (ADR-086): загруженная безанкорка получает язык страны
списка (неизвестный — английский) и уходит из списка, ключи остаются без языка.
Откат возвращает безанкоры в основной список и убирает колонку."""

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

BEFORE = [("keywords", "0007_anchor_list_required")]
AFTER = [("keywords", "0008_naked_language")]


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_naked_language_migration_and_reverse() -> None:
    executor = MigrationExecutor(connection)
    executor.migrate(BEFORE)
    apps = executor.loader.project_state(BEFORE).apps
    products = apps.get_model("sites", "Product")
    lists = apps.get_model("keywords", "AnchorList")
    keywords = apps.get_model("keywords", "Keyword")
    convertio = products.objects.create(name="Convertio", domain="convertio.co")
    us = lists.objects.create(product=convertio, country="us")
    br = lists.objects.create(product=convertio, country="br")
    # Страна без известного языка выдачи — безанкорка становится английской.
    xx = lists.objects.create(product=convertio, country="mt")
    made = {}
    for name, anchor_list, text, kind in (
        ("us_brand", us, "Convertio", "branded"),
        ("us_key", us, "convert", "exact"),
        ("br_here", br, "aqui", "generic"),
        ("mt_brand", xx, "Convertio", "branded"),
    ):
        made[name] = keywords.objects.create(
            product=convertio,
            anchor_list=anchor_list,
            keyword=text,
            target_url="https://convertio.co/",
            anchor_type=kind,
        )

    executor = MigrationExecutor(connection)
    executor.migrate(AFTER)
    apps = executor.loader.project_state(AFTER).apps
    keywords = apps.get_model("keywords", "Keyword")
    # «Convertio» США и Мальты — один английский безанкор: второй слит с первым.
    rows = {
        pk: (lang, lst)
        for pk, lang, lst in keywords.objects.values_list("pk", "language", "anchor_list_id")
    }
    assert rows == {
        made["us_brand"].pk: ("en", None),
        made["us_key"].pk: (None, us.pk),
        made["br_here"].pk: ("pt", None),
    }
    keywords.objects.create(
        product_id=convertio.pk,
        anchor_list_id=None,
        keyword="Convertio",
        target_url="https://convertio.co/de/",
        anchor_type="branded",
        language="de",
    )
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT language FROM v_keyword_coverage WHERE id = %s", [made["br_here"].pk]
        )
        assert cursor.fetchone() == ("pt",)
    keywords.objects.filter(language="de").delete()

    executor = MigrationExecutor(connection)
    executor.migrate(BEFORE)
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT count(*) FROM information_schema.columns"
            " WHERE table_name = 'v_keyword_coverage' AND column_name = 'language'"
        )
        assert cursor.fetchone() == (0,)
    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())
