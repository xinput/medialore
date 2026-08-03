from django.core.management.base import BaseCommand

from app.models import Anime, Movie


class Command(BaseCommand):
    """Read-only diagnostic for the anime-movie track modal PK-collision bug.

    For every Anime row, reports whether its Item is actually media_type
    'anime' (catches stale/corrupt Item rows from before the anime-movie
    write paths were fixed), and whether its own pk collides with a Movie
    row belonging to the same user (the exact failure mode that makes
    track_modal resolve to the wrong model instance). Writes nothing.
    """

    help = (
        "Read-only report on Anime rows with bad Item.media_type or "
        "colliding pks with Movie rows."
    )

    def handle(self, *args, **options):  # noqa: ARG002
        """Print diagnostics for Anime rows with bad media_type or pk collisions."""
        anime_rows = Anime.objects.select_related("item", "user")
        movie_by_pk_and_user = {
            (movie.id, movie.user_id): movie
            for movie in Movie.objects.select_related("item").only(
                "id",
                "user_id",
                "item__title",
            )
        }

        bad_media_type_count = 0
        colliding_pk_count = 0

        for anime in anime_rows:
            item = anime.item
            problems = []

            if item.media_type != "anime":
                problems.append(
                    f"item.media_type={item.media_type!r} (expected 'anime')",
                )
                bad_media_type_count += 1

            colliding_movie = movie_by_pk_and_user.get((anime.id, anime.user_id))
            if colliding_movie:
                problems.append(
                    f"pk collides with Movie id={colliding_movie.id} "
                    f"title={colliding_movie.item.title!r} (same user)",
                )
                colliding_pk_count += 1

            if problems:
                self.stdout.write(
                    f"Anime id={anime.id} user_id={anime.user_id} "
                    f"title={item.title!r} item_id={item.id} "
                    f"media_id={item.media_id!r}: " + "; ".join(problems),
                )

        self.stdout.write("\nSummary:")
        self.stdout.write(f"  Anime rows checked: {anime_rows.count()}")
        self.stdout.write(f"  Bad item.media_type: {bad_media_type_count}")
        self.stdout.write(f"  Colliding pk with same-user Movie: {colliding_pk_count}")
