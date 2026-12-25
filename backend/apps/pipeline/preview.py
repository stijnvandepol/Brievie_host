""" "Wat ziet de AI?": the request a letter would make, and the same for a sample letter on
the settings screen (AI privacy, PR B2).

Computed on request through the pipeline's own builder (`outgoing.prepare`), so the text,
the person list and the label list are exactly what would leave under the privacy preset
in force. Never stored and never logged; the API answers with `Cache-Control: no-store`.

Everything runs as the member who asks, under their RLS context: the letter through
`visible_documents` (`documents.services.get_document`), the known senders as they may see
them (`steps.known_senders`), so a preview never tells of a letter they cannot read. The
pipeline reads as the system and as the scanner; where those see other persons, rules or
senders than the member, the two can differ, never by more than the member may read.
"""

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from uuid import UUID

from apps.documents.models import Document
from apps.documents.services import get_document
from apps.people.matching import PersonNames
from apps.pipeline import settings_service
from apps.pipeline.choices import ExtractionRequest, aliased
from apps.pipeline.exclusions import NameReader, exclusion
from apps.pipeline.models import PRIVACY_CATEGORIES, AIRequestLog, AISettings
from apps.pipeline.outgoing import Letter, Outgoing, known_entities, prepare
from apps.pipeline.persons import active_persons, every_person
from apps.pipeline.settings_service import PAUSED, PrivacyError, mask_policy
from apps.pipeline.steps import ai_labels, known_senders, load_text
from apps.workspaces.models import Membership, Workspace

# Why a letter would not go to the AI service, besides the reasons of the send log.
AI_OFF = "ai_off"
NO_CONSENT = "no_consent"
OWN_DOCUMENT = "own_document"
CLOUD_MODEL = "cloud_model"


@dataclass(frozen=True)
class RequestPreview:
    """What the AI service would get. `kept` says why nothing would go ("" when it would): `ai_off`,
    `paused`, `no_consent` (external without consent in force), `own_document`, `cloud_model` (local
    with a model that runs on the internet), or a reason of the send log (`excluded_private`,
    `excluded_flag`, `excluded_label`, `blocked_by_guard`), or the choice of the workspace that
    keeps it (`person`, `sender`, `subject_health`, `subject_debt`, `subject_justice`,
    `scan_folder`). `outgoing` is the request, also when the guard would stop it (so the screen can
    show what it found); None when the letter is kept for another reason: then nothing of it is
    shown."""

    mode: str
    preset: str
    kept: str = ""
    outgoing: Outgoing | None = None

    @property
    def sends(self) -> bool:
        return not self.kept


def _request(text: str, persons: Sequence[PersonNames], workspace_id: UUID) -> ExtractionRequest:
    """The request before masking, as the pipeline builds it (`steps.run_pipeline`)."""
    labels = ai_labels()
    language = Workspace.objects.values_list("summary_language", flat=True).get(id=workspace_id)
    return ExtractionRequest(
        text,
        *aliased([(p.person_id, p.names[0], p.names[1:]) for p in persons], labels),
        summary_language=str(language),
    )


def letter_preview(membership: Membership, document_id: UUID, *, today: date) -> RequestPreview:
    """The request the letter `document_id` would make now, as the workspace's AI is set.

    Raises the 404 of `get_document` for a letter the member may not see. Needs the
    member's RLS context."""
    workspace_id = membership.workspace_id
    document = get_document(membership=membership, document_id=document_id)
    row = AISettings.objects.filter(workspace_id=workspace_id).first()
    mode = row.mode if row is not None else AISettings.Mode.OFF
    # What the pipeline asks and masks (`send_state` takes it from there too).
    now = settings_service.applied(row)
    preset = now.preset
    if row is None or mode not in (AISettings.Mode.EXTERNAL, AISettings.Mode.LOCAL):
        # Also a stored mode nobody knows: nothing is sent then.
        return RequestPreview(mode=AISettings.Mode.OFF, preset=preset, kept=AI_OFF)
    if mode == AISettings.Mode.EXTERNAL and row.consented_base_url != row.base_url:
        return RequestPreview(mode=mode, preset=preset, kept=NO_CONSENT)
    if mode == AISettings.Mode.LOCAL and settings_service.is_cloud_model(row.model):
        return RequestPreview(mode=mode, preset=preset, kept=CLOUD_MODEL)
    if document.kind != Document.Kind.LETTER:
        return RequestPreview(mode=mode, preset=preset, kept=OWN_DOCUMENT)
    kept = exclusion(document, outside=mode == AISettings.Mode.EXTERNAL, names=NameReader())
    if kept is not None:
        return RequestPreview(mode=mode, preset=preset, kept=kept.reason or str(kept.logged))
    if row.paused:
        # Last: a letter that would not go without the pause either keeps its own reason.
        return RequestPreview(mode=mode, preset=preset, kept=PAUSED)
    text = load_text(document)
    persons = active_persons()
    senders = known_senders(workspace_id, membership.user_id, today=today)
    known = known_entities(text, every_person(), senders)
    letter = Letter(_request(text, persons, workspace_id), known)
    outgoing = prepare(letter, preset, now.policy, now.tasks)
    return RequestPreview(mode=mode, preset=preset, kept=_blocked(outgoing), outgoing=outgoing)


# The sample letter of the settings screen: made up, a Dutch letter as Brievie reads them.
# `{naam}` becomes a person of the workspace (or the made-up one below), so the screen shows
# what happens to a name the workspace knows.
SAMPLE_SENDER = "Gemeente Voorbeeldstad"
SAMPLE_PERSON = PersonNames(
    uuid.UUID("00000000-0000-4000-8000-000000000001"), ("Jan de Vries", "J. de Vries")
)
SAMPLE_LETTER = (
    "Gemeente Voorbeeldstad\n"
    "Postbus 1234, 1000 AB Voorbeeldstad\n"
    "\n"
    "{naam}\n"
    "Kerkstraat 12\n"
    "1234 AB Voorbeeldstad\n"
    "\n"
    "Datum: 1 december 2026\n"
    "Klantnummer: 88412907\n"
    "Betreft: aanslag gemeentelijke belastingen 2027\n"
    "\n"
    "Geachte {naam},\n"
    "\n"
    "U moet € 312,40 betalen vóór 31 januari 2027. Maak het bedrag over naar "
    "NL91 ABNA 0417 1643 00 t.n.v. Gemeente Voorbeeldstad. Zet uw klantnummer bij de "
    "betaling. Uw BSN 111222333 staat op de aanslag.\n"
    "\n"
    "Vragen? Bel 020-1234567 of mail belastingen@voorbeeldstad.nl.\n"
    "\n"
    "Met vriendelijke groet,\n"
    "mevrouw A. Jansen\n"
    "Afdeling Belastingen\n"
)


def sample_preview(
    workspace_id: UUID,
    *,
    preset: str,
    categories: Iterable[str],
    label_names: bool | None = None,
    persons_task: bool | None = None,
) -> RequestPreview:
    """The sample letter as it would go to an external service under `preset` and
    `categories` (not stored: the settings screen shows a choice before it is saved), with
    the tasks as stored, except `persons` when `persons_task` says otherwise. `label_names`
    None: as saving this choice would set it (`settings_service.choose_label_names`).
    Addressed to the workspace's first person by name, with the workspace's own person and
    label lists. Raises `PrivacyError` for an unknown preset or category. Needs the
    member's RLS context."""
    if preset not in AISettings.Privacy.values:
        raise PrivacyError("unknown_preset")
    chosen = list(categories)
    if not set(chosen) <= set(PRIVACY_CATEGORIES):
        raise PrivacyError("unknown_category")
    if preset != AISettings.Privacy.FULL and "names" not in chosen:
        raise PrivacyError("names_required")
    persons = active_persons()
    addressee = min(persons, key=lambda p: (p.names[0].casefold(), str(p.person_id)), default=None)
    if addressee is None:
        addressee = SAMPLE_PERSON
        persons = [SAMPLE_PERSON]
    text = SAMPLE_LETTER.replace("{naam}", addressee.names[0])
    dictionary = every_person()
    if addressee is SAMPLE_PERSON:
        dictionary = [SAMPLE_PERSON, *dictionary]
    known = known_entities(text, dictionary, (SAMPLE_SENDER,))
    letter = Letter(_request(text, persons, workspace_id), known)
    stored = settings_service.privacy(workspace_id)
    names = settings_service.choose_label_names(stored, preset, label_names)
    chosen_policy = mask_policy(preset, chosen, label_names=names)
    tasks = stored.tasks
    if persons_task is not None:
        tasks = tasks | {"persons"} if persons_task else tasks - {"persons"}
    outgoing = prepare(letter, preset, chosen_policy, tasks)
    return RequestPreview(
        mode=AISettings.Mode.EXTERNAL, preset=preset, kept=_blocked(outgoing), outgoing=outgoing
    )


def _blocked(outgoing: Outgoing) -> str:
    return str(AIRequestLog.Outcome.BLOCKED_BY_GUARD) if outgoing.blocked else ""
