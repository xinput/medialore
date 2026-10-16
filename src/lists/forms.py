from django import forms
from django_select2 import forms as s2forms

from lists.models import CustomList


class CollaboratorsWidget(s2forms.ModelSelect2MultipleWidget):
    """Custom widget for selecting multiple users."""

    search_fields = ["username__icontains"]


class CustomListForm(forms.ModelForm):
    """Form for creating new custom lists."""

    class Meta:
        """Bind form to model."""

        model = CustomList
        fields = ["name", "description", "collaborators"]
        widgets = {
            "collaborators": CollaboratorsWidget(
                attrs={
                    "data-minimum-input-length": 1,
                    "data-placeholder": "Search users to add...",
                    "data-allow-clear": "false",
                },
            ),
        }

    def __init__(self, *args, user=None, **kwargs):
        """Leave out collaborators unless the user owns the list.

        Collaborators may rename the list, but only the owner decides who
        else has access.
        """
        super().__init__(*args, **kwargs)
        instance = self.instance
        if user is not None and instance.pk and instance.owner_id != user.id:
            del self.fields["collaborators"]
