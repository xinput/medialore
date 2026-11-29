"""Discover row registry: which rows a user sees and the cards in each row."""

import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from django.core.cache import cache

from app import tasks
from app.discover import personal
from app.discover.anime import TrackKey, resolver
from app.discover.netflix import TMDB_MEDIA_TYPE
from app.models import MediaTypes, NetflixTop10Entry, Sources
from app.providers import tmdb
from app.providers.services import ProviderAPIError

logger = logging.getLogger(__name__)

UNSET_REGION = "UNSET"
NETFLIX_CATEGORIES = {"tv": "Netflix top 10 · TV", "film": "Netflix top 10 · Films"}
NETFLIX_ROW_SIZE = 10
NETFLIX_ENQUEUE_TIMEOUT = 60 * 60
HYDRATE_WORKERS = 8
PERSONAL_MEDIA_TYPES = {MediaTypes.MOVIE.value, MediaTypes.TV.value}
DATE_FIELDS = ("release_date", "first_air_date")


class RowNotFound(Exception):  # noqa: N818
    """Raised when a row key is unknown or does not apply to the user."""


@dataclass
class Card:
    """One title on a Discover row.

    A Netflix title that could not be matched to TMDB has no media_id and no
    track_key; it renders as a title-only card.
    """

    media_type: str
    media_id: str | None
    source: str
    title: str
    image: str
    year: int | None = None
    rank: int | None = None
    reason: list[str] = field(default_factory=list)
    providers: list[dict] = field(default_factory=list)
    track_key: TrackKey | None = None
    tracked_status: str | None = None
    is_anime: bool = False


@dataclass(frozen=True)
class RowSpec:
    """A row's key (used in its URL) and its heading."""

    key: str
    title: str


@dataclass
class DiscoverLayout:
    """The rows to render and which preference prompts to show."""

    rows: list[RowSpec]
    needs_region: bool
    needs_services: bool


def watch_region(user) -> str | None:
    """Return the user's watch region, or None when unset or disabled."""
    region = user.watch_provider_region
    if not region or region == UNSET_REGION:
        return None
    return region


def country_name(region: str) -> str:
    """Return the English name TMDB gives a region, or the code itself."""
    try:
        names = dict(tmdb.watch_provider_regions())
    except ProviderAPIError:
        logger.warning("Region names unavailable", exc_info=True)
        return region
    return names.get(region) or region


def _services(user, region: str) -> list[tuple[int, str]]:
    """Return (provider id, name) for the user's services available in region.

    Ids missing from the region's provider list (for example left over from a
    previous region) are dropped. The user's saved order is kept.
    """
    names = {
        provider["provider_id"]: provider["provider_name"]
        for provider in tmdb.region_providers(region)
    }
    return [
        (provider_id, names[provider_id])
        for provider_id in user.streaming_services
        if provider_id in names
    ]


def row_specs(user) -> DiscoverLayout:
    """Return the ordered rows for a user's Discover page."""
    specs: list[RowSpec] = []
    region = watch_region(user)
    needs_services = False

    if region:
        specs.extend(
            RowSpec(f"netflix-{category}", title)
            for category, title in NETFLIX_CATEGORIES.items()
        )
        try:
            services = _services(user, region)
        except ProviderAPIError:
            logger.warning(
                "Provider list unavailable for %s; hiding popular rows",
                region,
                exc_info=True,
            )
            services = []
            needs_services = not user.streaming_services
        else:
            needs_services = not services
        specs.extend(
            RowSpec(f"popular-{provider_id}", f"Popular on {name}")
            for provider_id, name in services
        )

    seeds = personal.seeds(user)
    specs.append(RowSpec("picked", "Picked for you"))
    specs.extend(
        RowSpec(
            f"byw-{seed.media_type}-{seed.media_id}",
            f"Because you watched {seed.title}",
        )
        for seed in seeds
    )
    return DiscoverLayout(
        rows=specs,
        needs_region=region is None,
        needs_services=needs_services,
    )


def _card_factory(user, tracked: dict[TrackKey, str]):
    """Return a function turning a TMDB item dict into a Card.

    One anime resolver is shared by every card the factory builds.
    """
    resolve_key = resolver(user)

    def make(item: dict, rank: int | None = None) -> Card:
        media_id = str(item["media_id"])
        key = resolve_key(item["media_type"], media_id)
        # A title counts as tracked under its anime key or its TMDB key.
        tmdb_key = (Sources.TMDB.value, item["media_type"], media_id)
        return Card(
            media_type=item["media_type"],
            media_id=media_id,
            source=item.get("source") or Sources.TMDB.value,
            title=item["title"],
            image=item.get("image") or "",
            rank=rank,
            reason=list(item.get("reason", [])),
            track_key=key,
            tracked_status=tracked.get(key) or tracked.get(tmdb_key),
            is_anime=key[0] != Sources.TMDB.value,
        )

    return make


def _enqueue_netflix_refresh(country: str) -> None:
    """Queue a Netflix refresh, at most once per hour per country."""
    if cache.add(f"discover_netflix_enqueued_{country}", 1, NETFLIX_ENQUEUE_TIMEOUT):
        tasks.refresh_netflix_top10.delay()


def _netflix_cards(user, region: str, category: str) -> list[Card]:
    country = region.upper()
    entries = NetflixTop10Entry.objects.filter(country=country, category=category)
    latest = entries.order_by("-week").values_list("week", flat=True).first()
    if latest is None:
        _enqueue_netflix_refresh(country)
        return []

    make = _card_factory(user, personal.tracked_keys(user))
    cards = []
    for entry in entries.filter(week=latest).order_by("rank")[:NETFLIX_ROW_SIZE]:
        media_type = entry.media_type or TMDB_MEDIA_TYPE[category]
        if entry.tmdb_id:
            item = {
                "media_id": entry.tmdb_id,
                "media_type": media_type,
                "title": entry.show_title,
            }
            cards.append(make(item, rank=entry.rank))
        else:
            cards.append(
                Card(
                    media_type=media_type,
                    media_id=None,
                    source=Sources.TMDB.value,
                    title=entry.show_title,
                    image="",
                    rank=entry.rank,
                ),
            )
    return cards


def _popular_cards(user, region: str, provider_id: int) -> list[Card]:
    items = tmdb.discover_popular(provider_id, region)
    make = _card_factory(user, personal.tracked_keys(user))
    return [make(item) for item in items]


def _find_seed(user, media_type: str, media_id: str) -> personal.Seed | None:
    for seed in personal.seeds(user):
        if seed.media_type == media_type and seed.media_id == media_id:
            return seed
    return None


def _personal_cards(user, key: str) -> list[Card]:
    if key == "picked":
        items = personal.picked_for_you(user, personal.seeds(user))
    else:
        _, _, rest = key.partition("-")
        media_type, _, media_id = rest.partition("-")
        if media_type not in PERSONAL_MEDIA_TYPES or not media_id:
            raise RowNotFound(key)
        seed = _find_seed(user, media_type, media_id)
        if seed is None:
            # The seed stopped qualifying after the page was rendered (score
            # lowered, entry deleted): show an empty row, not an error.
            return []
        items = personal.because_you_watched(user, seed)
    # Personal rows already exclude tracked titles, so no status lookup.
    make = _card_factory(user, {})
    return [make(item) for item in items]


def _year(details: dict) -> int | None:
    for name in DATE_FIELDS:
        value = details.get(name)
        if value and value[:4].isdigit():
            return int(value[:4])
    return None


def _hydrate_card(card: Card, region: str, services: list[int]) -> None:
    """Fill year, providers and a missing poster from the TMDB details."""
    fetch = tmdb.movie if card.media_type == MediaTypes.MOVIE.value else tmdb.tv
    try:
        data = fetch(card.media_id)
        providers = tmdb.filter_providers(data.get("providers"), region) or []
        rank = {provider_id: i for i, provider_id in enumerate(services)}
        providers.sort(key=lambda p: rank.get(p.get("provider_id"), len(rank)))
        card.year = _year(data.get("details") or {})
        card.providers = providers
        if not card.image:
            card.image = data.get("image") or ""
    except Exception:
        logger.warning(
            "Card details unavailable for %s %s",
            card.media_type,
            card.media_id,
            exc_info=True,
        )


def _hydrate(user, region: str, cards: list[Card]) -> None:
    """Fetch TMDB details for every matched card, a few at a time.

    Only Netflix rows do this at row time: their stored entries carry no
    poster. Other rows load year and providers per card later, through
    card_extra().
    """
    targets = [card for card in cards if card.media_id is not None]
    if not targets:
        return
    services = list(user.streaming_services)
    with ThreadPoolExecutor(max_workers=HYDRATE_WORKERS) as executor:
        list(executor.map(lambda c: _hydrate_card(c, region, services), targets))


def build_row(user, key: str) -> list[Card]:
    """Return the cards for one Discover row.

    Raises RowNotFound for unknown keys and for region rows the user cannot
    see. A provider failure for the whole row raises ProviderAPIError.
    """
    region = watch_region(user)

    if key.startswith("netflix-"):
        category = key.removeprefix("netflix-")
        if category not in NETFLIX_CATEGORIES or region is None:
            raise RowNotFound(key)
        cards = _netflix_cards(user, region, category)
        _hydrate(user, region, cards)
        return cards
    if key.startswith("popular-"):
        raw_id = key.removeprefix("popular-")
        if not raw_id.isdigit() or region is None:
            raise RowNotFound(key)
        provider_id = int(raw_id)
        if provider_id not in user.streaming_services:
            raise RowNotFound(key)
        return _popular_cards(user, region, provider_id)
    if key == "picked" or key.startswith("byw-"):
        return _personal_cards(user, key)
    raise RowNotFound(key)


def card_extra(user, media_type: str, media_id: str) -> Card:
    """Return a card holding only the year and providers of one TMDB title.

    Popular and personal rows render from their list payloads; each card then
    asks for this when it scrolls into view. A details failure leaves the
    card empty. Raises RowNotFound when the user has no watch region.
    """
    region = watch_region(user)
    if region is None:
        msg = f"{media_type}-{media_id}"
        raise RowNotFound(msg)
    card = Card(
        media_type=media_type,
        media_id=media_id,
        source=Sources.TMDB.value,
        title="",
        image="",
    )
    _hydrate_card(card, region, list(user.streaming_services))
    return card
