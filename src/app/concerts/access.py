"""Who may change the concert data that all trackers share."""

from app.models import Concert

SHARED_EDIT_DENIED = (
    "Other users track this concert too. Only an administrator can change it."
)


def can_edit_shared(user, item_id):
    """Return True if the user may change data every tracker of a concert sees.

    Poster, setlists and hidden stages live on the shared item and event, so a
    change by one user would show for everyone. Allowed for superusers and for
    the only user who tracks the concert.
    """
    if user.is_superuser:
        return True
    return not Concert.objects.filter(item_id=item_id).exclude(user=user).exists()
