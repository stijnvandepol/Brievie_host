from typing import ClassVar

from django.db import models
from django.db.models.functions import Lower

from apps.common.models import WorkspaceModel

# The fixed palette; the web has one CSS class per colour, the app maps each to its own.
COLORS = ("grey", "blue", "teal", "green", "yellow", "orange", "red", "purple")


class Label(WorkspaceModel):
    """A label the user puts on documents; one from a preset has a `system_key`.

    A label of a department (`department`) is offered to that department's members and to
    admins while departments are on, and managed by admins and the department's leads. It
    grants nothing: who sees a letter never depends on its labels (S 4.6, R42).
    """

    same_workspace_fields = ("department",)

    # Trimmed and BSN-masked (see labels.services).
    name = models.CharField(max_length=50)
    color = models.CharField(max_length=10, choices=[(c, c) for c in COLORS], default="grey")
    # The preset label's stable key, so later features find it whatever its name; empty
    # for an own label.
    system_key = models.CharField(max_length=50, blank=True, default="")
    department = models.ForeignKey(
        "people.Person", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    # A letter with this label is kept at least this many years (1 to 30; null: no term of its
    # own). The largest term of the letter's labels and the workspace's default wins
    # (`apps.documents.retention`, spec S 9.1). Set by an admin only.
    retention_years = models.PositiveSmallIntegerField(null=True, blank=True)
    # "Nooit naar AI": a letter with this label when its reading starts is read as with AI
    # off (`apps.pipeline.exclusions`). On for the preset's sensitive labels in a new
    # workspace (`apps.labels.presets`). Also a database default false (labels 0004) for raw
    # inserts; no `db_default`.
    never_to_ai = models.BooleanField(default=False)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(
                models.F("workspace"), Lower("name"), name="labels_label_name_unique"
            ),
            models.UniqueConstraint(
                fields=["workspace", "system_key"],
                condition=~models.Q(system_key=""),
                name="labels_label_system_key_unique",
            ),
        ]

    def __str__(self) -> str:
        return str(self.id)
