"""Name matching and product checks shared by the concert providers.

The add-on, seating and tribute rules are ported from Tunelore
(apps/server/src/tunelore/events/addons.ts and eventim.ts).
"""

import re
import unicodedata

# Never part of a real concert name. No leading \b so German compounds
# (Fanpaket, Hotelpaket, Premiumpackage) are caught too. Camping, Plakette
# and Parzelle cover the festival extras Eventim sells as own products.
STRONG_RE = re.compile(
    r"(park[\s-]*(ticket|platz|plätze|ing)|\bparken\b|\bvip\b"
    r"|meet\s*(&|and|\+|und)\s*greet|early[\s-]*entry|side[\s-]*stage|trikot"
    r"|fast[\s-]*lane|\bshuttle\b|paket\b|packages?\b|upgrade"
    r"|camping|plakette|parzelle|boxenplatz)",
    re.IGNORECASE,
)
# Words that also occur in real tour or event names ("Hotel Diablo Tour").
AMBIGUOUS_RE = re.compile(
    r"\b(hotel|lounge|hospitality|merch(andise)?)\b", re.IGNORECASE
)
TOURISH_RE = re.compile(
    r"\b(tour|tournee|live|konzert|concert|festival|open[\s-]?air|show)\b",
    re.IGNORECASE,
)
# Seating zones and premium areas sold as separate products of the same show.
SEATING_RE = re.compile(
    r"\b(logen?\w*|premium\w*|sitzpl(atz|ätze)|stehpl(atz|ätze)|innenraum"
    r"|tribüne|business[\s-]*seats?|golden[\s-]*circle|front[\s-]*of[\s-]*stage)",
    re.IGNORECASE,
)
TRIBUTE_RE = re.compile(
    r"\btribute\b|\bcover\s*band\b|\bcoverband\b|\bcover\s*show\b|\bsalute\s*to\b",
    re.IGNORECASE,
)


def norm_name(s):
    """Compare names ignoring case, accents, stray whitespace and "&" vs "and"."""
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    s = s.replace("&", " and ")
    return " ".join(s.split())


# English exonyms of German-speaking cities; setlist.fm and Eventim use
# different spellings ("Cologne" vs "Köln").
CITY_ALIASES = {
    "cologne": "koln",
    "munich": "munchen",
    "nuremberg": "nurnberg",
    "hanover": "hannover",
    "brunswick": "braunschweig",
    "vienna": "wien",
}


def city_key(city):
    """Normalize a city for comparing: "Nürburg/Eifel" -> "nurburg".

    English exonyms map to the local name: "Cologne" -> "koln".
    """
    key = norm_name((city or "").split("/")[0])
    return CITY_ALIASES.get(key, key)


def venue_key(venue, city):
    """Return a (venue, city) key that ignores the city spelled into the name.

    "E-Werk Köln", "E-Werk, Cologne" and "E-Werk" in Köln share one key; an
    E-Werk in Erlangen keeps its own.
    """
    city = city_key(city)
    name = norm_name(venue)
    forms = {city} | {alias for alias, key in CITY_ALIASES.items() if key == city}
    for form in sorted(filter(None, forms), key=len, reverse=True):
        city_re = re.escape(form)
        stripped = re.sub(
            rf"^{city_re}[\s,:\u2013-]+|[\s,(\u2013-]+{city_re}\)?$", "", name
        ).strip()
        if stripped and stripped != name:
            name = stripped
            break
    return name, city


def _without_names(name, names):
    rest = name or ""
    for other in names:
        trimmed = (other or "").strip()
        if trimmed:
            rest = re.sub(re.escape(trimmed), " ", rest, flags=re.IGNORECASE)
    return rest


def is_addon_product(name, names):
    """Return True when the product name looks like an add-on, not a show.

    Artist and performer names are removed first, so a band called
    "Tokio Hotel" is not an add-on.
    """
    rest = _without_names(name, names)
    if STRONG_RE.search(rest):
        return True
    return bool(AMBIGUOUS_RE.search(rest)) and not TOURISH_RE.search(rest)


def is_seating_product(name, names):
    """Return True when the product is one seating zone or premium area of a show."""
    return bool(SEATING_RE.search(_without_names(name, names)))


def is_tribute(text):
    """Return True when the text names a tribute or cover act."""
    return bool(TRIBUTE_RE.search(text or ""))
