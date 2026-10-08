"""Views for concert-only pages."""

import re

from django.http import FileResponse, Http404

from app.concerts.posters import poster_dir

FILENAME_RE = re.compile(r"^\d+\.webp$")


def concert_poster(request, filename):  # noqa: ARG001
    """Serve a stored concert poster to logged-in users."""
    if not FILENAME_RE.match(filename):
        raise Http404
    path = poster_dir() / filename
    if not path.is_file():
        raise Http404
    response = FileResponse(path.open("rb"), content_type="image/webp")
    response["Cache-Control"] = "private, max-age=31536000"
    return response
