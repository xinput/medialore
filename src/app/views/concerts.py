"""Views for concert-only pages and actions."""

import datetime
import re

from django.contrib import messages
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from app import helpers
from app.concerts import artwork, sync
from app.concerts.access import SHARED_EDIT_DENIED, can_edit_shared
from app.concerts.posters import allowed, poster_dir, store_uploaded_poster
from app.models import Concert, ConcertEvent, Status

FILENAME_RE = re.compile(r"^\d+\.webp$")
REFRESH_INTERVAL = datetime.timedelta(minutes=5)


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


def _tracked_event(request, item_id):
    """Return the event of a concert the user tracks, else 404."""
    if not Concert.objects.filter(item_id=item_id, user=request.user).exists():
        raise Http404
    return get_object_or_404(ConcertEvent, item_id=item_id)


@require_POST
def concert_refresh(request, item_id):
    """Fetch the setlists of one concert now."""
    event = _tracked_event(request, item_id)
    checked = event.setlists_checked_at
    if checked and timezone.now() - checked < REFRESH_INTERVAL:
        messages.info(request, "Setlist was refreshed a moment ago")
    elif sync.sync_event(event):
        messages.success(request, "Setlist updated")
    else:
        messages.info(request, "No setlist on setlist.fm yet")
    return helpers.redirect_back(request)


@require_POST
def concert_hide_stage(request, item_id):
    """Remove a stage that does not belong to the festival."""
    event = _tracked_event(request, item_id)
    if not can_edit_shared(request.user, item_id):
        messages.error(request, SHARED_EDIT_DENIED)
        return helpers.redirect_back(request)
    venue_id = request.POST.get("venue_id", "")
    if venue_id and venue_id not in event.hidden_venues:
        event.hidden_venues.append(venue_id)
        event.setlists = {
            key: setlist
            for key, setlist in event.setlists.items()
            if setlist.get("venue_id") != venue_id
        }
        event.save(update_fields=["hidden_venues", "setlists"])
    return helpers.redirect_back(request)


@require_POST
def concert_attendance(request, media_id):
    """Answer "Did you go?" for a past concert in Planning."""
    concert = get_object_or_404(Concert, pk=media_id, user=request.user)
    if request.POST.get("attended") == "yes":
        concert.status = Status.COMPLETED.value
        event = getattr(concert.item, "concert_event", None)
        if event is not None:
            concert.end_date = event.starts_at()
    else:
        concert.status = Status.DROPPED.value
    concert.save()
    return helpers.redirect_back(request)


@require_POST
def concert_poster_upload(request, item_id):
    """Replace a concert's poster with an uploaded image."""
    event = _tracked_event(request, item_id)
    if not can_edit_shared(request.user, item_id):
        messages.error(request, SHARED_EDIT_DENIED)
        return helpers.redirect_back(request)
    upload = request.FILES.get("poster")
    filename = store_uploaded_poster(event.item, upload) if upload else ""
    if not filename:
        messages.error(request, "Poster must be an image of at most 10 MB")
        return helpers.redirect_back(request)
    artwork.set_poster(event, filename)
    messages.success(request, "Poster updated")
    return helpers.redirect_back(request)


@require_GET
def concert_poster_candidates(request, item_id):
    """Return poster choices from the web and the headliner's picture."""
    event = _tracked_event(request, item_id)
    candidates = artwork.search_candidates(event)
    picture = artwork.artist_picture(artwork.headliner(event))
    if picture:
        candidates.insert(
            0,
            {
                "image_url": picture,
                "thumbnail": picture,
                "title": f"{artwork.headliner(event)} (artist picture)",
                "page_url": "",
            },
        )
    return render(
        request,
        "app/components/concert_poster_candidates.html",
        {
            "event": event,
            "candidates": candidates,
            "search_enabled": artwork.enabled(),
            "next": request.GET.get("next", ""),
        },
    )


@require_POST
def concert_poster_pick(request, item_id):
    """Store one of the offered poster choices."""
    event = _tracked_event(request, item_id)
    if not can_edit_shared(request.user, item_id):
        messages.error(request, SHARED_EDIT_DENIED)
        return helpers.redirect_back(request)
    url = request.POST.get("url", "")
    if allowed(url) and artwork.store_choice(event, url):
        messages.success(request, "Poster updated")
    else:
        messages.error(request, "That image could not be loaded")
    return helpers.redirect_back(request)
