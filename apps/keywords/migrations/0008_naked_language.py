# Безанкор — анкор продукта на языке сайта, а не списка страны (ADR-086):
# «hier» ведёт на convertio.co/de/ и ставится с площадки любого региона.
#
# У безанкора появляется язык, а список страны пропадает: ключ — в списке и без
# языка, безанкор — без списка и с языком (проверка базы). Уникальность ключа —
# по-прежнему текст в списке; безанкора — текст и язык в продукте.
#
# Безанкорка, загруженная до языков, получает язык страны своего списка (США —
# английский, Бразилия — португальский; страна без известного языка —
# английский) и уходит из списка. Один текст на одном языке в двух списках
# (США и Британия) — один безанкор: остаётся заведённый раньше, ссылки второго
# переходят к нему.
#
# v_keyword_coverage отдаёт язык и строки без списка (LEFT JOIN).

from django.db import migrations, models
from django.db.backends.base.schema import BaseDatabaseSchemaEditor
from django.db.migrations.state import StateApps

from apps.sites.languages import country_language

NAKED = ["branded", "url", "generic"]
DEFAULT_LANGUAGE = "en"

VIEW = """
CREATE OR REPLACE VIEW v_keyword_coverage AS
SELECT
    k.id,
    k.product_id,
    k.keyword,
    k.tool,
    k.volume,
    k.target_url,
    (SELECT position FROM keyword_positions kp
      WHERE kp.keyword_id = k.id AND kp.country = upper(al.country)
      ORDER BY checked_at DESC LIMIT 1) AS last_position,
    COUNT(pl.id) FILTER (WHERE p.status = 'placed') AS links_placed,
    COUNT(pl.id) FILTER (WHERE p.status IN ('in_work','ordered','writing')) AS links_waiting,
    k.global_volume,
    k.page_type,
    k.anchor_type::text AS anchor_type,
    k.share,
    k.is_active,
    k.anchor_list_id,
    k.language
FROM keywords k
LEFT JOIN anchor_lists al ON al.id = k.anchor_list_id
LEFT JOIN placement_links pl ON pl.keyword_id = k.id
LEFT JOIN placements p ON p.id = pl.placement_id
GROUP BY k.id, al.id;
"""
# Убрать колонку CREATE OR REPLACE не умеет — представление пересоздаётся.
OLD_VIEW = """
DROP VIEW v_keyword_coverage;
CREATE VIEW v_keyword_coverage AS
SELECT
    k.id,
    k.product_id,
    k.keyword,
    k.tool,
    k.volume,
    k.target_url,
    (SELECT position FROM keyword_positions kp
      WHERE kp.keyword_id = k.id AND kp.country = upper(al.country)
      ORDER BY checked_at DESC LIMIT 1) AS last_position,
    COUNT(pl.id) FILTER (WHERE p.status = 'placed') AS links_placed,
    COUNT(pl.id) FILTER (WHERE p.status IN ('in_work','ordered','writing')) AS links_waiting,
    k.global_volume,
    k.page_type,
    k.anchor_type::text AS anchor_type,
    k.share,
    k.is_active,
    k.anchor_list_id
FROM keywords k
JOIN anchor_lists al ON al.id = k.anchor_list_id
LEFT JOIN placement_links pl ON pl.keyword_id = k.id
LEFT JOIN placements p ON p.id = pl.placement_id
GROUP BY k.id, al.id;
"""


def naked_out_of_lists(apps: StateApps, schema_editor: BaseDatabaseSchemaEditor) -> None:
    """Безанкорке — язык страны её списка, безанкор уходит из списка; дубли сливаются."""
    # Проверки внешних ключей — сразу: отложенные не дадут ALTER TABLE ниже в той же
    # транзакции («pending trigger events»).
    schema_editor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    Keyword = apps.get_model("keywords", "Keyword")
    PlacementLink = apps.get_model("placements", "PlacementLink")
    KeywordPosition = apps.get_model("keywords", "KeywordPosition")
    Keyword.objects.exclude(anchor_type__in=NAKED).exclude(language=None).update(language=None)
    kept: dict[tuple[int, str, str], int] = {}
    naked = Keyword.objects.filter(anchor_type__in=NAKED).select_related("anchor_list")
    for keyword in naked.order_by("pk"):
        language = keyword.language
        if language is None and keyword.anchor_list is not None:
            language = country_language(keyword.anchor_list.country)
        language = language or DEFAULT_LANGUAGE
        key = (keyword.product_id, keyword.keyword, language)
        first = kept.get(key)
        if first is None:
            kept[key] = keyword.pk
            Keyword.objects.filter(pk=keyword.pk).update(language=language, anchor_list=None)
            continue
        # Тот же безанкор из другого списка: ссылки — к первому, у безанкора позиций нет.
        PlacementLink.objects.filter(keyword_id=keyword.pk).update(keyword_id=first)
        KeywordPosition.objects.filter(keyword_id=keyword.pk).delete()
        if keyword.is_active:
            Keyword.objects.filter(pk=first).update(is_active=True)
        Keyword.objects.filter(pk=keyword.pk).delete()


def naked_back_to_lists(apps: StateApps, schema_editor: BaseDatabaseSchemaEditor) -> None:
    """Назад: безанкор — в основной список продукта (заведённый первым)."""
    schema_editor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    AnchorList = apps.get_model("keywords", "AnchorList")
    Keyword = apps.get_model("keywords", "Keyword")
    for product_id in (
        Keyword.objects.filter(anchor_list=None).values_list("product_id", flat=True).distinct()
    ):
        main = AnchorList.objects.filter(product_id=product_id).order_by("created_at", "pk").first()
        if main is None:
            main = AnchorList.objects.create(product_id=product_id, country="us")
        Keyword.objects.filter(product_id=product_id, anchor_list=None).update(anchor_list=main)


class Migration(migrations.Migration):
    dependencies = [
        ("keywords", "0007_anchor_list_required"),
        ("placements", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="keyword",
            name="language",
            field=models.TextField(
                blank=True,
                help_text="Код языка: de, pt. Только у безанкора — его ставят из любого региона.",
                null=True,
                verbose_name="язык безанкора",
            ),
        ),
        migrations.AlterField(
            model_name="keyword",
            name="anchor_list",
            field=models.ForeignKey(
                blank=True,
                db_index=False,
                null=True,
                on_delete=models.deletion.PROTECT,
                related_name="keywords",
                to="keywords.anchorlist",
                verbose_name="список анкоров",
            ),
        ),
        # Назад — пока в основном списке нет ключа с текстом безанкора.
        migrations.RunPython(naked_out_of_lists, naked_back_to_lists),
        migrations.AddConstraint(
            model_name="keyword",
            constraint=models.UniqueConstraint(
                condition=models.Q(anchor_list__isnull=True),
                fields=("product", "keyword", "language"),
                name="keywords_naked_product_keyword_language_key",
                violation_error_message="Такой безанкор на этом языке уже есть.",
            ),
        ),
        migrations.AddConstraint(
            model_name="keyword",
            constraint=models.CheckConstraint(
                condition=(
                    models.Q(anchor_list__isnull=False, language__isnull=True)
                    & (
                        models.Q(anchor_type__isnull=True)
                        | ~models.Q(anchor_type__in=["branded", "url", "generic"])
                    )
                )
                | models.Q(
                    anchor_list__isnull=True,
                    language__isnull=False,
                    anchor_type__in=["branded", "url", "generic"],
                ),
                name="keywords_naked_language_no_list",
                violation_error_message="Безанкор — без списка и с языком, ключ — в списке.",
            ),
        ),
        migrations.RunSQL(VIEW, reverse_sql=OLD_VIEW),
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.AddField(
                    model_name="keywordcoverage",
                    name="language",
                    field=models.TextField(null=True, verbose_name="язык безанкора"),
                ),
                migrations.AlterField(
                    model_name="keywordcoverage",
                    name="anchor_list",
                    field=models.ForeignKey(
                        db_constraint=False,
                        null=True,
                        on_delete=models.deletion.DO_NOTHING,
                        related_name="+",
                        to="keywords.anchorlist",
                        verbose_name="список анкоров",
                    ),
                ),
            ]
        ),
        migrations.CreateModel(
            name="NakedCoverage",
            fields=[],
            options={
                "verbose_name": "безанкор",
                "verbose_name_plural": "безанкоры",
                "proxy": True,
                "indexes": [],
                "constraints": [],
            },
            bases=("keywords.keywordcoverage",),
        ),
    ]
