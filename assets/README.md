# Medialore logo package

Medialore is the sibling of Tunelore: same palette, same wordmark style, its own emblem.

## Included

- `emblem-reel-planet.svg`: film-reel planet with a tilted orbital ring; teal-to-blue gradient.
- `emblem-favicon.svg`: the 16/32 px cut of the emblem (sphere and ring only; the reel holes close up at that size).
- `wordmark.svg`: MEDIALORE in geometric custom caps, with Tunelore's three-bar teal-to-blue E.
- `palette.txt`: palette and brand language.

The SVGs are editable vector masters; the wordmark uses shapes and paths rather than a font.
`src/templates/app/icons/logo.svg` and `wordmark.svg` are built from these masters, and
`scripts/generate_favicon_assets.py` renders every app icon and splash screen from them.
