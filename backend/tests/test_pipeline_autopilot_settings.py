from uuid import UUID

import pytest
from django.test import override_settings

from apps.audit.codes import AuditCode
from apps.audit.models import WorkspaceAuditEvent
from apps.pipeline import settings_service
from apps.pipeline.models import AISettings
from apps.pipeline.settings_service import Actor, AutopilotError
from apps.workspaces.context import SYSTEM, workspace_context
from apps.workspaces.models import Workspace
from tests.documents_support import admin_of

MISTRAL = "https://api.mistral.ai/v1"
OPENAI = "https://api.openai.com/v1"


def external(workspace: Workspace, *, supplier: str = "mistral", model: str = "") -> None:
    settings_service.configure(
        workspace_id=workspace.id,
        mode="external",
        supplier=supplier,
        base_url="",
        model=model,
        api_key="nep-sleutel-voor-tests",
        consent=True,
    )


def switch_off(workspace: Workspace) -> None:
    settings_service.configure(
        workspace_id=workspace.id, mode="off", base_url="", model="", api_key=None
    )


def set_autopilot(
    workspace: Workspace,
    *,
    organise: bool,
    confirm: bool,
    acknowledged: bool = True,
    user_id: UUID | None = None,
) -> settings_service.Autopilot:
    return settings_service.configure_autopilot(
        workspace_id=workspace.id,
        organise=organise,
        confirm=confirm,
        acknowledged=acknowledged,
        actor=Actor(user_id=user_id, label="api"),
    )


def rows(workspace: Workspace) -> list[WorkspaceAuditEvent]:
    return list(
        WorkspaceAuditEvent.objects.filter(
            workspace_id=workspace.id,
            code=AuditCode.WORKSPACE_SETTING_CHANGED,
            values__setting__in=["ai_auto_organise", "ai_auto_confirm"],
        ).order_by("created_at", "id")
    )


def values(workspace: Workspace) -> list[tuple[object, object]]:
    return [(r.values["setting"], r.values["value"]) for r in rows(workspace)]


def test_without_a_settings_row_everything_is_off(ws_a: Workspace) -> None:
    with workspace_context(ws_a.id, actor=SYSTEM):
        assert settings_service.autopilot(ws_a.id) == settings_service.Autopilot(
            organise=False, confirm=False, allowed=True
        )


def test_switching_on_without_ai_needs_ai(ws_a: Workspace) -> None:
    with workspace_context(ws_a.id, actor=SYSTEM):
        with pytest.raises(AutopilotError) as no_row:
            set_autopilot(ws_a, organise=True, confirm=False)
        AISettings.objects.create(workspace=ws_a, mode="off")
        with pytest.raises(AutopilotError) as mode_off:
            set_autopilot(ws_a, organise=False, confirm=True)
        assert rows(ws_a) == []
    assert no_row.value.reason == mode_off.value.reason == "needs_ai"


def test_switching_on_when_the_server_forbids_it_is_forbidden(ws_a: Workspace) -> None:
    with workspace_context(ws_a.id, actor=SYSTEM):
        external(ws_a)
        with (
            override_settings(BRIEVIE_AI_AUTOPILOT_ALLOWED=False),
            pytest.raises(AutopilotError) as error,
        ):
            set_autopilot(ws_a, organise=True, confirm=False)
        assert error.value.reason == "forbidden"
        assert settings_service.autopilot(ws_a.id).organise is False


def test_switching_on_without_acknowledgement_is_refused(ws_a: Workspace) -> None:
    with workspace_context(ws_a.id, actor=SYSTEM):
        external(ws_a)
        with pytest.raises(AutopilotError) as error:
            set_autopilot(ws_a, organise=True, confirm=True, acknowledged=False)
        assert error.value.reason == "ack_required"
        assert settings_service.autopilot(ws_a.id).organise is False
        assert rows(ws_a) == []


def test_switching_on_with_acknowledgement_audits_the_user(ws_a: Workspace) -> None:
    admin = admin_of(ws_a)
    with workspace_context(ws_a.id, actor=SYSTEM):
        external(ws_a)
        result = set_autopilot(ws_a, organise=True, confirm=False, user_id=admin.id)
        assert result == settings_service.Autopilot(
            organise=True, confirm=False, allowed=True, rule_labels=True, retention=True
        )
        (row,) = rows(ws_a)
    assert row.values == {"setting": "ai_auto_organise", "value": True}
    assert (row.actor_id, row.actor_name) == (admin.id, admin.name)


def test_switching_off_needs_no_acknowledgement_and_is_audited(ws_a: Workspace) -> None:
    with workspace_context(ws_a.id, actor=SYSTEM):
        external(ws_a)
        set_autopilot(ws_a, organise=True, confirm=True)
        set_autopilot(ws_a, organise=False, confirm=False, acknowledged=False)
        assert settings_service.autopilot(ws_a.id).organise is False
        assert values(ws_a)[2:] == [("ai_auto_organise", False), ("ai_auto_confirm", False)]


def test_switching_off_works_even_when_the_server_forbids_it(ws_a: Workspace) -> None:
    with workspace_context(ws_a.id, actor=SYSTEM):
        external(ws_a)
        set_autopilot(ws_a, organise=True, confirm=False)
        with override_settings(BRIEVIE_AI_AUTOPILOT_ALLOWED=False):
            result = set_autopilot(ws_a, organise=False, confirm=False, acknowledged=False)
        assert result.organise is False


def test_no_change_writes_no_audit_row(ws_a: Workspace) -> None:
    with workspace_context(ws_a.id, actor=SYSTEM):
        external(ws_a)
        set_autopilot(ws_a, organise=True, confirm=False)
        set_autopilot(ws_a, organise=True, confirm=False)
        assert values(ws_a) == [("ai_auto_organise", True)]


def test_staying_on_needs_no_new_acknowledgement(ws_a: Workspace) -> None:
    with workspace_context(ws_a.id, actor=SYSTEM):
        external(ws_a)
        set_autopilot(ws_a, organise=True, confirm=False)
        # confirm goes on, organise stays on: only the new switch needs the ack.
        with pytest.raises(AutopilotError) as error:
            set_autopilot(ws_a, organise=True, confirm=True, acknowledged=False)
        assert error.value.reason == "ack_required"
        set_autopilot(ws_a, organise=True, confirm=False, acknowledged=False)


def test_switching_ai_off_resets_both_switches_and_audits(ws_a: Workspace) -> None:
    admin = admin_of(ws_a)
    with workspace_context(ws_a.id, actor=SYSTEM):
        external(ws_a)
        set_autopilot(ws_a, organise=True, confirm=True)
        settings_service.configure(
            workspace_id=ws_a.id,
            mode="off",
            base_url="",
            model="",
            api_key=None,
            actor=Actor(user_id=admin.id, label="api"),
        )
        stored = AISettings.objects.get(workspace=ws_a)
        assert (stored.auto_organise, stored.auto_confirm) == (False, False)
        assert values(ws_a)[2:] == [("ai_auto_organise", False), ("ai_auto_confirm", False)]
        assert {r.actor_id for r in rows(ws_a)[2:]} == {admin.id}


def test_off_and_on_again_leaves_both_switches_off(ws_a: Workspace) -> None:
    with workspace_context(ws_a.id, actor=SYSTEM):
        external(ws_a)
        set_autopilot(ws_a, organise=True, confirm=True)
        switch_off(ws_a)
        external(ws_a)
        assert settings_service.autopilot(ws_a.id) == settings_service.Autopilot(
            organise=False, confirm=False, allowed=True
        )


def test_consent_to_another_address_resets_both_switches(ws_a: Workspace) -> None:
    with workspace_context(ws_a.id, actor=SYSTEM):
        external(ws_a)
        set_autopilot(ws_a, organise=True, confirm=True)
        external(ws_a, supplier="openai", model="gpt-test")
        stored = AISettings.objects.get(workspace=ws_a)
        assert stored.consented_base_url == OPENAI
        assert (stored.auto_organise, stored.auto_confirm) == (False, False)
        assert values(ws_a)[2:] == [("ai_auto_organise", False), ("ai_auto_confirm", False)]


LOCAL = "http://ollama:11434/v1"


def local(workspace: Workspace, *, model: str = "qwen") -> None:
    settings_service.configure(
        workspace_id=workspace.id, mode="local", base_url=LOCAL, model=model, api_key=None
    )


def test_moving_from_external_to_local_resets_both_switches(ws_a: Workspace) -> None:
    with workspace_context(ws_a.id, actor=SYSTEM):
        external(ws_a)
        set_autopilot(ws_a, organise=True, confirm=True)
        local(ws_a)
        stored = AISettings.objects.get(workspace=ws_a)
        assert (stored.mode, stored.auto_organise, stored.auto_confirm) == ("local", False, False)
        assert values(ws_a)[2:] == [("ai_auto_organise", False), ("ai_auto_confirm", False)]


def test_moving_from_local_to_external_resets_both_switches(ws_a: Workspace) -> None:
    with workspace_context(ws_a.id, actor=SYSTEM):
        local(ws_a)
        set_autopilot(ws_a, organise=True, confirm=True)
        external(ws_a)
        stored = AISettings.objects.get(workspace=ws_a)
        assert (stored.auto_organise, stored.auto_confirm) == (False, False)
        assert values(ws_a)[2:] == [("ai_auto_organise", False), ("ai_auto_confirm", False)]


def test_another_local_model_keeps_the_switches(ws_a: Workspace) -> None:
    with workspace_context(ws_a.id, actor=SYSTEM):
        local(ws_a)
        set_autopilot(ws_a, organise=True, confirm=True)
        local(ws_a, model="llama")
        assert settings_service.autopilot(ws_a.id).confirm is True
        assert len(rows(ws_a)) == 2


def test_another_model_at_the_same_address_keeps_the_switches(ws_a: Workspace) -> None:
    with workspace_context(ws_a.id, actor=SYSTEM):
        external(ws_a)
        set_autopilot(ws_a, organise=True, confirm=True)
        external(ws_a, model="mistral-large-latest")
        assert settings_service.autopilot(ws_a.id).organise is True
        assert len(rows(ws_a)) == 2


def test_in_force_is_off_when_the_server_forbids_it_even_if_stored_on(ws_a: Workspace) -> None:
    with workspace_context(ws_a.id, actor=SYSTEM):
        external(ws_a)
        set_autopilot(ws_a, organise=True, confirm=True)
        assert settings_service.autopilot_in_force(ws_a.id) == settings_service.Autopilot(
            organise=True, confirm=True, allowed=True, rule_labels=True, retention=True
        )
        with override_settings(BRIEVIE_AI_AUTOPILOT_ALLOWED=False):
            assert settings_service.autopilot_in_force(ws_a.id) == settings_service.Autopilot(
                organise=False, confirm=False, allowed=False
            )
            # What is stored stays visible.
            assert settings_service.autopilot(ws_a.id).organise is True


def test_in_force_is_off_when_the_mode_is_off_even_if_stored_on(ws_a: Workspace) -> None:
    with workspace_context(ws_a.id, actor=SYSTEM):
        external(ws_a)
        set_autopilot(ws_a, organise=True, confirm=True)
        # A row changed behind the service's back.
        AISettings.objects.filter(workspace=ws_a).update(mode="off")
        assert settings_service.autopilot_in_force(ws_a.id) == settings_service.Autopilot(
            organise=False, confirm=False, allowed=True
        )


def set_tasks(workspace: Workspace, changes: dict[str, bool], user_id: UUID | None = None) -> None:
    settings_service.configure_tasks(
        workspace_id=workspace.id,
        changes=changes,
        acknowledged=True,
        actor=Actor(user_id=user_id, label="api"),
    )


@pytest.mark.parametrize("task", ["actions", "payment", "persons"])
def test_a_task_that_is_off_ends_confirming_itself(ws_a: Workspace, task: str) -> None:
    admin = admin_of(ws_a)
    with workspace_context(ws_a.id, actor=SYSTEM):
        external(ws_a)
        set_autopilot(ws_a, organise=True, confirm=True)
        set_tasks(ws_a, {task: False}, admin.id)

        state = settings_service.autopilot(ws_a.id)
        assert (state.organise, state.confirm, state.confirm_needs) == (True, False, (task,))
        assert values(ws_a)[2:] == [("ai_auto_confirm", False)]
        assert rows(ws_a)[2].actor_id == admin.id

        # The task comes back; confirming only when somebody switches it on again.
        set_tasks(ws_a, {task: True})
        state = settings_service.autopilot(ws_a.id)
        assert (state.confirm, state.confirm_needs) == (False, ())
        assert len(rows(ws_a)) == 3
        assert set_autopilot(ws_a, organise=True, confirm=True).confirm is True


def test_summary_and_labels_leave_confirming_alone(ws_a: Workspace) -> None:
    with workspace_context(ws_a.id, actor=SYSTEM):
        external(ws_a)
        set_autopilot(ws_a, organise=True, confirm=True)
        set_tasks(ws_a, {"summary": False, "labels": False})

        assert settings_service.autopilot_in_force(ws_a.id).confirm is True
        assert settings_service.autopilot(ws_a.id).confirm_needs == ()
        assert len(rows(ws_a)) == 2


@pytest.mark.parametrize("acknowledged", [True, False])
@pytest.mark.parametrize("task", ["actions", "payment", "persons"])
def test_confirming_cannot_go_on_without_its_tasks(
    ws_a: Workspace, task: str, acknowledged: bool
) -> None:
    with workspace_context(ws_a.id, actor=SYSTEM):
        external(ws_a)
        set_tasks(ws_a, {task: False})
        with pytest.raises(AutopilotError) as error:
            set_autopilot(ws_a, organise=True, confirm=True, acknowledged=acknowledged)
        assert error.value.reason == "needs_tasks"
        assert rows(ws_a) == []
        # The other switch does not need them.
        assert set_autopilot(ws_a, organise=True, confirm=False).organise is True


def test_a_row_changed_behind_our_back_does_not_confirm(ws_a: Workspace) -> None:
    with workspace_context(ws_a.id, actor=SYSTEM):
        external(ws_a)
        set_autopilot(ws_a, organise=False, confirm=True)
        AISettings.objects.filter(workspace=ws_a).update(tasks=["summary", "payment", "persons"])

        assert settings_service.autopilot(ws_a.id).confirm is True
        in_force = settings_service.autopilot_in_force(ws_a.id)
        assert (in_force.confirm, in_force.retention) == (False, False)
        # Switching off still works.
        assert set_autopilot(ws_a, organise=False, confirm=False, acknowledged=False).confirm is (
            False
        )

        # The task that comes back does not start confirming again: the switch goes off.
        AISettings.objects.filter(workspace=ws_a).update(auto_confirm=True)
        written = len(rows(ws_a))
        set_tasks(ws_a, {"actions": True})
        state = settings_service.autopilot(ws_a.id)
        assert (state.confirm, state.confirm_needs) == (False, ())
        assert settings_service.autopilot_in_force(ws_a.id).confirm is False
        assert values(ws_a)[written:] == [("ai_auto_confirm", False)]


def test_the_notice_says_what_the_user_must_know() -> None:
    notice = settings_service.autopilot_notice()
    for part in (
        # what Brievie does, and that nobody checks first
        "onder personen en labels",
        '"Brieven zelf bevestigen"',
        "zonder dat iemand eerst kijkt",
        # the AI believes the letter, and a letter can mislead
        "gelooft",
        "misleiden",
        "de afzender, de datum of de taak",
        # what the guard rails check, and when the letter is left for you
        "de afzender, de datum en elke termijn in de brief zelf",
        "een taak met een datum",
        "voor jou staan",
        "Een brief zonder een taak met een datum bevestigt Brievie nooit zelf.",
        # it can still miss something
        "iets missen",
        "Lees dan zelf de brief",
        # the mark, undo and checking yourself
        'het kenmerk "Automatisch door AI"',
        "terugdraaien",
        '"Zelf controleren"',
    ):
        assert part in notice, part


def test_the_notice_has_short_paragraphs_and_no_reassurance() -> None:
    notice = settings_service.autopilot_notice()
    paragraphs = [p for p in notice.split("\n\n") if p.strip()]
    assert len(paragraphs) >= 5
    assert all(len(p) <= 300 for p in paragraphs)
    assert "staat altijd in de brief zelf" not in notice
    assert "kenmerken" not in notice


def test_a_partial_switch_off_works_when_the_server_forbids_it(ws_a: Workspace) -> None:
    with workspace_context(ws_a.id, actor=SYSTEM):
        external(ws_a)
        set_autopilot(ws_a, organise=True, confirm=True)
        with override_settings(BRIEVIE_AI_AUTOPILOT_ALLOWED=False):
            result = set_autopilot(ws_a, organise=True, confirm=False, acknowledged=False)
        assert (result.organise, result.confirm) == (True, False)


def test_a_partial_switch_off_works_when_the_mode_is_off(ws_a: Workspace) -> None:
    with workspace_context(ws_a.id, actor=SYSTEM):
        external(ws_a)
        set_autopilot(ws_a, organise=True, confirm=True)
        AISettings.objects.filter(workspace=ws_a).update(mode="off")
        result = set_autopilot(ws_a, organise=True, confirm=False, acknowledged=False)
        assert (result.organise, result.confirm) == (True, False)


def test_the_notice_names_the_mark_and_the_switch_and_claims_no_correctness() -> None:
    notice = settings_service.autopilot_notice()
    assert "personen en labels" in notice
    assert "kenmerken" not in notice
    assert 'het kenmerk "Automatisch door AI"' in notice
    assert "Brieven zelf bevestigen" in notice
    assert "tweede" not in notice
    assert "staat meteen goed" not in notice
