"""Models backing the Discover page."""

from django.db import models


class NetflixTop10Entry(models.Model):
    """One row of Netflix's weekly top 10 for a country and category."""

    CATEGORY_TV = "tv"
    CATEGORY_FILM = "film"

    week = models.DateField()
    country = models.CharField(max_length=2)
    category = models.CharField(
        max_length=4,
        choices=[(CATEGORY_TV, "TV"), (CATEGORY_FILM, "Films")],
    )
    rank = models.PositiveSmallIntegerField()
    show_title = models.TextField()
    season_title = models.TextField(blank=True)
    tmdb_id = models.CharField(max_length=36, null=True)  # noqa: DJ001
    media_type = models.CharField(max_length=10, null=True)  # noqa: DJ001

    class Meta:
        """Meta options for NetflixTop10Entry."""

        ordering = ["rank"]
        constraints = [
            models.UniqueConstraint(
                fields=["week", "country", "category", "rank"],
                name="unique_netflix_top10_rank",
            ),
        ]
        indexes = [
            models.Index(
                fields=["country", "category", "week"],
                name="netflix_top10_lookup_idx",
            ),
        ]

    def __str__(self):
        """Return a short label."""
        return f"{self.country} {self.category} #{self.rank}: {self.show_title}"
