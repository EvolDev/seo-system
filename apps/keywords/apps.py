from collections.abc import Iterable

from django.apps import AppConfig
from django.db import models


class KeywordsConfig(AppConfig):
    name = "apps.keywords"
    verbose_name = "Ключи и позиции"

    def ready(self) -> None:
        from config import deletion

        from .models import AnchorList

        # Ссылка ключа на список необязательна только ради безанкоров (у них
        # списка нет, ADR-086). Ключ без списка не живёт: удалили список — уходят
        # и его ключи, а не остаются «без списка» (ADR-060).
        deletion.register_dependents(AnchorList, _list_keywords)


def _list_keywords(ids: list[int]) -> tuple[type[models.Model], Iterable[int]]:
    from .models import Keyword

    return Keyword, Keyword.objects.filter(anchor_list_id__in=ids).values_list("pk", flat=True)
