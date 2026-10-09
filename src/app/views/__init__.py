"""Views of the app, grouped by page; urls.py reaches them as ``views.<name>``."""

from app.views.concerts import (  # noqa: F401
    concert_attendance,
    concert_hide_stage,
    concert_poster,
    concert_poster_candidates,
    concert_poster_pick,
    concert_poster_upload,
    concert_refresh,
)
from app.views.dashboard import (  # noqa: F401
    episode_label,
    home,
    mark_user_messages_shown,
    now_playing,
    progress_edit,
    recently_watched,
)
from app.views.details import (  # noqa: F401
    media_details,
    season_details,
    sync_metadata,
    update_media_score,
)
from app.views.entries import (  # noqa: F401
    create_entry,
    episode_save,
    media_delete,
    media_save,
    search_parent_season,
    search_parent_tv,
    track_modal,
)
from app.views.history import (  # noqa: F401
    delete_episode_play,
    delete_history_record,
    history_modal,
)
from app.views.media_lists import (  # noqa: F401
    media_list,
    media_search,
    my_media_list,
)
from app.views.pwa import (  # noqa: F401
    offline,
    service_worker,
    service_worker_kill_switch,
    workbox_stub,
)
from app.views.statistics import (  # noqa: F401
    statistics,
)
