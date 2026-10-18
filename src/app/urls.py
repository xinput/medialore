from django.urls import path, re_path, register_converter
from django.views.generic import RedirectView

from app import converters, views

register_converter(converters.MediaTypeChecker, "media_type")
register_converter(converters.SourceChecker, "source")


urlpatterns = [
    path("", views.home, name="home"),
    path("timeline", views.timeline, name="timeline"),
    # Old name of the Timeline page; kept so bookmarks keep working
    path(
        "recently-watched",
        RedirectView.as_view(pattern_name="timeline", query_string=True),
    ),
    path(
        "episode-label/<media_type:media_type>/<int:instance_id>",
        views.episode_label,
        name="episode_label",
    ),
    path("now_playing", views.now_playing, name="now_playing"),
    path(
        "library/<media_type:media_type>",
        views.my_media_list,
        name="my_medialist",
    ),
    path("<str:username>/<media_type:media_type>", views.media_list, name="medialist"),
    path("search", views.media_search, name="search"),
    path(
        "details/<source:source>/<media_type:media_type>/<str:media_id>/<str:title>",
        views.media_details,
        name="media_details",
    ),
    path(
        "details/<source:source>/<media_type:media_type>/<str:media_id>/<str:title>/season/<int:season_number>",
        views.season_details,
        name="season_details",
    ),
    path(
        "update-score/<media_type:media_type>/<int:instance_id>",
        views.update_media_score,
        name="update_media_score",
    ),
    path(
        "details/sync/<source:source>/<media_type:media_type>/<str:media_id>",
        views.sync_metadata,
        name="sync_metadata",
    ),
    path(
        "details/sync/<source:source>/<media_type:media_type>/<str:media_id>/<int:season_number>",
        views.sync_metadata,
        name="sync_metadata",
    ),
    path(
        "track_modal/<source:source>/<media_type:media_type>/<str:media_id>",
        views.track_modal,
        name="track_modal",
    ),
    path(
        "track_modal/<source:source>/<media_type:media_type>/<str:media_id>/<int:season_number>",
        views.track_modal,
        name="track_modal",
    ),
    path(
        "progress_edit/<media_type:media_type>/<int:instance_id>",
        views.progress_edit,
        name="progress_edit",
    ),
    path("media_save", views.media_save, name="media_save"),
    path("media_delete", views.media_delete, name="media_delete"),
    path(
        "user_messages/mark_shown",
        views.mark_user_messages_shown,
        name="mark_user_messages_shown",
    ),
    path("episode_save", views.episode_save, name="episode_save"),
    path(
        "history_modal/<source:source>/<media_type:media_type>/<str:media_id>",
        views.history_modal,
        name="history_modal",
    ),
    path(
        "history_modal/<source:source>/<media_type:media_type>/<str:media_id>/<int:season_number>",
        views.history_modal,
        name="history_modal",
    ),
    path(
        "history_modal/<source:source>/<media_type:media_type>/<str:media_id>/<int:season_number>/<int:episode_number>",
        views.history_modal,
        name="history_modal",
    ),
    path(
        "media/play/<str:media_type>/<int:play_id>/delete/",
        views.delete_episode_play,
        name="delete_episode_play",
    ),
    path(
        "media/history/<str:media_type>/<int:history_id>/delete/",
        views.delete_history_record,
        name="delete_history_record",
    ),
    path("create", views.create_entry, name="create_entry"),
    path("search/parent_tv", views.search_parent_tv, name="search_parent_tv"),
    path(
        "search/parent_season",
        views.search_parent_season,
        name="search_parent_season",
    ),
    path("statistics", views.statistics, name="statistics"),
    path(
        "media/concerts/<str:filename>",
        views.concert_poster,
        name="concert_poster",
    ),
    path(
        "concert_attendance/<int:media_id>",
        views.concert_attendance,
        name="concert_attendance",
    ),
    path(
        "concert_poster_candidates/<int:item_id>",
        views.concert_poster_candidates,
        name="concert_poster_candidates",
    ),
    path(
        "concert_poster_pick/<int:item_id>",
        views.concert_poster_pick,
        name="concert_poster_pick",
    ),
    path(
        "concert_poster_upload/<int:item_id>",
        views.concert_poster_upload,
        name="concert_poster_upload",
    ),
    path(
        "concert_refresh/<int:item_id>",
        views.concert_refresh,
        name="concert_refresh",
    ),
    path(
        "concert_hide_stage/<int:item_id>",
        views.concert_hide_stage,
        name="concert_hide_stage",
    ),
    path("serviceworker.js", views.service_worker, name="service_worker"),
    path("offline", views.offline, name="offline"),
    path("sw.js", views.service_worker_kill_switch, name="service_worker_kill_switch"),
    re_path(r"^workbox-[\w.-]+\.js$", views.workbox_stub, name="workbox_stub"),
]
