"""Security audit 0.7.0 (M1): the throttle counters live in the database cache. Django's
default `MAX_ENTRIES` (300) would let a few hundred client addresses cull other callers'
counters, so the cache has a generous, explicit bound."""

from typing import cast

from django.conf import settings


def test_the_database_cache_has_a_generous_bound_and_culls_in_part() -> None:
    cache = settings.CACHES["default"]

    assert cache["BACKEND"] == "django.core.cache.backends.db.DatabaseCache"
    options = cast("dict[str, int]", cache["OPTIONS"])

    assert options["MAX_ENTRIES"] == 100_000
    # 0 would mean `clear()` on overflow: every counter gone at once, and one burst of
    # addresses could trigger it on purpose.
    assert options["CULL_FREQUENCY"] == 3
