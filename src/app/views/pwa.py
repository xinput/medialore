"""Service worker endpoints of the installable web app."""

from pathlib import Path

from django.conf import settings
from django.contrib.auth.decorators import login_not_required
from django.http import HttpResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET


@login_not_required
@require_GET
def service_worker(_request):
    """Serve the service worker file."""
    sw_path = Path(settings.STATICFILES_DIRS[0]) / "js" / "serviceworker.js"
    with sw_path.open() as f:
        response = HttpResponse(f.read(), content_type="application/javascript")
        response["Service-Worker-Allowed"] = "/"
        return response


@login_not_required
@require_GET
def service_worker_kill_switch(_request):
    """Unregister stale /sw.js service workers from a previous deployment."""
    script = (
        "self.addEventListener('install', () => self.skipWaiting());\n"
        "self.addEventListener('activate', () => {\n"
        "  self.registration.unregister()\n"
        "    .then(() => self.clients.matchAll())\n"
        "    .then((clients) => {\n"
        "      clients.forEach((client) => client.navigate(client.url));\n"
        "    });\n"
        "});\n"
    )
    return HttpResponse(script, content_type="application/javascript")


@login_not_required
@require_GET
def workbox_stub(_request):
    """No-op stub for stale workbox-*.js requests from a previous deployment."""
    return HttpResponse("", content_type="application/javascript")


@login_not_required
@require_GET
def offline(request):
    """Serve the page the service worker shows when a navigation fails offline."""
    return render(request, "offline.html")
