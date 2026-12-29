from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID

from ninja import Schema
from pydantic import Field

from apps.common.schemas import InputSchema
from apps.pipeline.models import PRIVACY_CATEGORIES, AIRequestLog, AISettings
from apps.pipeline.settings_service import LOCAL_PROVIDER_NAME

if TYPE_CHECKING:
    from apps.pipeline.settings_service import AiStatus, Autopilot


class AiStatusOut(Schema):
    # `off`, `external` or `local`.
    mode: str
    # For `external` with consent in force: `mistral`, `openai`, `claude` or `custom`.
    supplier: str | None = None
    # Host of the external service the text of letters goes to; never for `local`.
    host: str | None = None
    # When somebody agreed to this external service, or when `local` was set. Empty for
    # `external` means no consent is recorded: no letter is read until there is one.
    since: datetime | None = None
    # Whether a key for the service is stored. The key itself is never given.
    has_api_key: bool = False
    # The model in use, for an administrator only, so a form can keep it.
    model: str | None = None
    # The AI autopilot as stored (see `AiAutopilotOut`); `autopilot_allowed` is the server switch.
    auto_organise: bool = False
    auto_confirm: bool = False
    autopilot_allowed: bool = True
    # `local`, but with a model that runs on the internet (stored before Brievie refused
    # those): nothing is sent and no letter is read until an administrator picks another.
    cloud_model: bool = False
    # An administrator paused the AI (`pauseAi`): nothing goes to it, and new letters are read
    # without it. The other fields say what applies again after the pause.
    paused: bool = False

    @classmethod
    def from_status(
        cls,
        status: "AiStatus",
        *,
        with_model: bool,
        autopilot: "Autopilot | None" = None,
    ) -> "AiStatusOut":
        """What every member sees; `with_model` only for an administrator's form.

        Without `autopilot` the autopilot fields keep their defaults.
        """
        extra = (
            {}
            if autopilot is None
            else {
                "auto_organise": autopilot.organise,
                "auto_confirm": autopilot.confirm,
                "autopilot_allowed": autopilot.allowed,
            }
        )
        return cls(
            mode=status.mode,
            supplier=status.supplier,
            host=status.host,
            since=status.since,
            has_api_key=status.has_api_key,
            model=status.model if with_model else None,
            cloud_model=status.cloud_model,
            paused=status.paused,
            **extra,
        )


class AiSupplierOut(Schema):
    key: str
    name: str
    # Where the service's company is established, as a Dutch phrase.
    country: str
    host: str
    # "" = no default: a model name must be given.
    default_model: str


class AiSettingsPreviewIn(InputSchema):
    mode: str
    supplier: str = "mistral"
    # "" = the supplier's own address and default model.
    base_url: str = Field(default="", max_length=300)
    model: str = Field(default="", max_length=100)


class AiSettingsIn(AiSettingsPreviewIn):
    # Write-only. Left out: the stored key stays, at the same address only.
    api_key: str | None = Field(default=None, max_length=500)
    # The `address` of the preview whose notice the administrator agreed to.
    consent_address: str | None = Field(default=None, max_length=300)
    # The `fingerprint` of that preview, needed with a yes that is needed: when the service or
    # a privacy choice changed since, nothing is stored.
    consent_fingerprint: str = Field(default="", max_length=64)


class AiSettingsPreviewOut(Schema):
    needs_consent: bool
    # The text to show and agree to; "" when no consent is needed.
    notice: str
    # The external address the consent is about; `updateAiSettings` wants it back as
    # `consent_address`.
    address: str
    # What exactly the notice is about, as an opaque code; send it back with the yes as
    # `consent_fingerprint`. "" when no consent is needed.
    fingerprint: str = ""


class AiAutopilotOut(Schema):
    # The stored switches: put letters under persons and labels itself, and confirm them itself.
    auto_organise: bool
    auto_confirm: bool
    # The server switch: false means the autopilot cannot be switched on here.
    allowed: bool
    # The text to agree to before a switch goes on.
    notice: str
    # A switch is on, but was agreed to under an older `notice`: show it to agree again
    # (`updateAiAutopilot` with the same switches and `acknowledged`). Until then the
    # autopilot does only what the older notice said.
    notice_outdated: bool = False
    # The tasks (`actions`, `payment`, `persons` of `getAiChoices`) that are off and that
    # `auto_confirm` needs: while there is one, it cannot go on.
    confirm_needs: list[str] = Field(default_factory=list)


class AiAutopilotIn(InputSchema):
    # Only the switches that are sent change.
    auto_organise: bool | None = None
    auto_confirm: bool | None = None
    # Whether the administrator read `notice`; needed when a switch goes from off to on.
    acknowledged: bool = False


_SHARED_DESCRIPTION = (
    "The kinds that could go along readable under the choice in force for that request: the "
    "categories that were not masked (`addresses`, `contact`, `names`, `numbers`), `sender`, "
    "`label_names` and `persons` (the list of persons, with their names). A request from "
    "before this was recorded names only which of `addresses`, `contact` and `numbers` were "
    "not masked under `masked` or `strict`, never the other kinds. An empty list means a "
    "service on the own network, nothing readable, or such an older request with nothing to "
    "name."
)
# Outcomes of a request that left, and the presets that mask by category.
_LEFT = frozenset({AIRequestLog.Outcome.SENT, AIRequestLog.Outcome.FAILED})
_MASKING_PRESETS = frozenset({AISettings.Privacy.MASKED, AISettings.Privacy.STRICT})


def _readable_kinds(
    row: "AIRequestLog | AiRequestLogEntryOut | AiLetterRequestOut",
) -> list[str]:
    """`shared` as stored, and for a row from before it was recorded what the counts tell:
    they have a key for each category that was masked (`outgoing._counts`, since 0.10.0), so
    one without a key went readable. A newer row holds those already. Only which keys there
    are, never a number: a number can tell of a sender this reader may not know."""
    kinds = set(row.shared)
    if (
        row.masked_counts
        and row.outcome in _LEFT
        and row.preset in _MASKING_PRESETS
        and row.host != LOCAL_PROVIDER_NAME
    ):
        kinds |= {"addresses", "contact", "numbers"} - row.masked_counts.keys()
    return sorted(kinds)


class AiRequestLogEntryOut(Schema):
    """One row of the AI send log: a request to the AI service for a letter, or a letter kept
    from it. Never its text or a name."""

    id: UUID
    # When the letter was read.
    created_at: datetime
    # The letter; for `sent` and `failed` it may be in the trash or purged since (another row
    # is only given for a letter the caller sees: `send_log.entries`).
    document_id: UUID
    # The service's host, or `local` for a service on the own network.
    host: str
    model: str
    # The privacy preset in force: `masked`, `strict` or `full` (also every row of before
    # presets existed, and a service on the own network).
    preset: str
    # `sent`, `failed` (the request was made but gave no usable answer: text may have
    # left), or why the letter was kept from the service: `excluded_private`,
    # `excluded_flag`, `excluded_label`, `excluded_choice`, `blocked_by_guard`,
    # `address_refused` (the address of the AI on the own network leads off it).
    outcome: str
    # Per category the preset masks, how many values were masked in what was sent, and
    # `bsn`; for `blocked_by_guard` what the last check found. Empty when the letter was
    # kept back for another reason.
    masked_counts: dict[str, int] = Field(default_factory=dict)
    # The version of the external AI notice in force; 0 for a service on the own network.
    notice_version: int = 0
    shared: list[str] = Field(
        default_factory=list,
        description=f"{_SHARED_DESCRIPTION} Also empty for a letter kept from the service.",
    )

    @staticmethod
    def resolve_shared(obj: "AIRequestLog | AiRequestLogEntryOut") -> list[str]:
        return _readable_kinds(obj)


class AiLetterRequestOut(Schema):
    """One request about a letter that left for the AI service, for whoever may read the
    letter. Never its text or a name."""

    created_at: datetime
    # The service's host, or `local` for a service on the own network (never its address).
    host: str
    model: str
    # As in `AiRequestLogEntryOut`.
    preset: str
    # `sent`, or `failed`: the request was made but gave no usable answer, so text may have
    # left.
    outcome: str
    masked_counts: dict[str, int] = Field(
        default_factory=dict,
        description=(
            "Under `masked` and `full`: per category the preset masks, how many values went "
            "as codes, and `bsn`. Under `strict` no counts are given (an empty object)."
        ),
    )
    shared: list[str] = Field(default_factory=list, description=_SHARED_DESCRIPTION)

    @staticmethod
    def resolve_masked_counts(obj: "AIRequestLog | AiLetterRequestOut") -> dict[str, int]:
        """Counts for `masked` and `full` only, which mask no known sender. Under `strict` one
        counts as a name, also a sender known only from a letter this reader may not see: the
        number of names would tell that such a letter exists. Every other count can change with
        it: a sender inside an e-mail address, a street or a number takes that out of its
        category, and a number near the word "BSN" can count as one once a code replaced the
        long name between them. Any other preset gives nothing either (fail closed). An
        administrator's list (`AiRequestLogEntryOut`) has all."""
        if obj.preset not in (AISettings.Privacy.MASKED, AISettings.Privacy.FULL):
            return {}
        return dict(obj.masked_counts)

    @staticmethod
    def resolve_shared(obj: "AIRequestLog | AiLetterRequestOut") -> list[str]:
        return _readable_kinds(obj)


def _all_categories() -> list[str]:
    return list(PRIVACY_CATEGORIES)


class AiPrivacyOut(Schema):
    """How much of a letter goes to an external AI service."""

    # The stored preset: `masked` (the default), `strict` or `full`.
    preset: str
    # What `masked` and `strict` mask: `names`, `addresses`, `contact`, `numbers`. The BSN
    # is always masked.
    categories: list[str]
    # The preset the AI service gets now: the stored one, except `full` agreed to under an
    # older notice (`notice_outdated`), which runs as `masked` until agreed to again.
    # `categories_in_force`: what is masked now; every category while they wait.
    in_force: str
    # Whether the preset applies now: only an external service gets a masked letter; a
    # service on the own network reads the whole (BSN-masked) text.
    applies: bool
    # What is stored was agreed to under an older notice that did not say so (`full`, a
    # category switched off, or label names on under `strict`), so it waits: show the notice of
    # `previewAiPrivacyChange` for the same choice and send that with `acknowledged`.
    notice_outdated: bool = False
    # What to agree to before choosing `full` (B1 Dutch): with an external service whose
    # consent is in force the whole external notice for it, else what each preset sends.
    notice: str = ""
    # What to agree to before any other choice that sends more than what is in force, without
    # naming that choice; `previewAiPrivacyChange` gives the notice that does.
    more_notice: str = ""
    # The version of the external notice.
    notice_version: int = 0
    categories_in_force: list[str] = Field(default_factory=list)
    # Whether the names of the workspace's labels go along, as stored. Under `strict` they
    # stay back while `notice_outdated`; `labels` of `getAiChoices` is what is applied.
    label_names: bool = True


class AiPrivacyIn(InputSchema):
    preset: str = Field(max_length=10)
    # Default: every category on.
    categories: list[str] = Field(default_factory=_all_categories, max_length=4)
    # Whether the label names go along; left out: as stored, and with another preset the
    # default of that preset (off under `strict`, else on).
    label_names: bool | None = None
    # Whether the administrator read the notice; needed when the choice sends more than now.
    acknowledged: bool = False
    # The `fingerprint` of the preview whose notice was read, needed with a yes that is needed:
    # when something else would be agreed to now, nothing is stored.
    consent_fingerprint: str = Field(default="", max_length=64)


class AiPrivacyChangePreviewIn(InputSchema):
    """A change of `updateAiPrivacy` (with `preset`), of `updateAiChoices`, or of both."""

    # "" = the preset and the categories stay as stored.
    preset: str = Field(default="", max_length=10)
    # Only with `preset`. Default: every category on.
    categories: list[str] = Field(default_factory=_all_categories, max_length=4)
    # With `preset` its `label_names`, without it the switch `labels`.
    label_names: bool | None = None
    # The other switches of `updateAiChoices` that are saved with it. Only `persons` can ask;
    # the others count for the fingerprint.
    persons: bool | None = None
    summary: bool | None = None
    actions: bool | None = None
    payment: bool | None = None


class AiChoicesOut(Schema):
    """What the AI does with a letter, and where the choices differ from the standard."""

    # The tasks: a summary, tasks with their deadlines, payment details, and whose letter it
    # is (with it off no list of persons goes along).
    summary: bool
    actions: bool
    payment: bool
    # Whether the AI gets the names of the labels to choose from: what is applied now, so
    # false while label names under `strict` wait for a newer notice.
    labels: bool
    persons: bool
    # Whether the AI is paused (`pauseAi`): nothing goes to it now, and these choices stay.
    paused: bool = False
    # Where the choices in force differ from the standard of the privacy preset:
    # `addresses_shown`, `contact_shown`, `numbers_shown`, `label_names_off`,
    # `label_names_on`, `summary_off`, `actions_off`, `payment_off`, `persons_off`.
    differs: list[str] = Field(default_factory=list)
    # Whether some letters never go to the AI by a choice of an administrator
    # (`listAiExclusions`, which says which; a member learns only that there are).
    exceptions: bool = False


class AiChoicesIn(InputSchema):
    # Only the switches that are sent change.
    summary: bool | None = None
    actions: bool | None = None
    payment: bool | None = None
    labels: bool | None = None
    persons: bool | None = None
    # Whether the administrator read the notice (of `previewAiPrivacyChange`); needed when
    # `labels` or `persons` go on for an external service.
    acknowledged: bool = False
    # As in `updateAiPrivacy`.
    consent_fingerprint: str = Field(default="", max_length=64)


class AiExclusionPersonOut(Schema):
    id: UUID
    name: str


class AiExclusionSubjectOut(Schema):
    # `health`, `debt` or `justice`.
    code: str
    never: bool
    # What the subject is recognised by, for people to read; `…` ends the start of a word.
    # One of `words` is enough; one of `together` counts only beside another of the subject;
    # `ignored` do not count, although a word of `together` may stand in them.
    words: list[str]
    together: list[str]
    ignored: list[str]


class AiExclusionsOut(Schema):
    """What never goes to the AI ("Nooit naar AI")."""

    # Archived persons too: the choice stays when somebody is archived.
    persons: list[AiExclusionPersonOut]
    senders: list[str]
    # Every subject, also the ones that do go.
    subjects: list[AiExclusionSubjectOut]
    # Whether letters from the scan folder never go.
    scan_folder: bool
    # Senders to choose from: of confirmed letters the caller may read, never of a private
    # letter, without those on the list.
    known_senders: list[str]


class AiExclusionIn(InputSchema):
    """One choice: `kind` and exactly the field that belongs to it."""

    # `person` (with `person_id`), `sender` (with `sender`), `subject` (with `code` `health`,
    # `debt` or `justice`) or `source` (with `code` `watch_folder`).
    kind: str
    person_id: UUID | None = None
    # 2 to 200 characters, as people write it. Up to three characters ("ING") count
    # only in this spelling or in capitals.
    sender: str = ""
    code: str = ""
    # True: "Nooit naar AI". False: "Naar AI".
    never: bool
    # Whether the administrator agreed that new letters go to the AI again; needed when
    # `never` goes from true to false.
    confirmed: bool = False


class AiPauseIn(InputSchema):
    paused: bool


class AiPrivacySampleIn(InputSchema):
    preset: str = Field(max_length=10)
    categories: list[str] = Field(default_factory=_all_categories, max_length=4)
    # Left out: as saving the preset would set it (see `AiPrivacyIn`).
    label_names: bool | None = None
    # The switch `persons` of `updateAiChoices`; left out: as stored.
    persons: bool | None = None


class AiRequestChoiceOut(Schema):
    """One entry of a list under the letter, as it is sent: an alias and a name (or, when
    names are masked, the person's tag)."""

    alias: str
    name: str
    # Other ways the person's name is written; empty when names are masked.
    also: list[str] = Field(default_factory=list)


class AiRequestPreviewOut(Schema):
    """What the AI service gets for a letter, computed now and never stored."""

    # `off`, `external` or `local`.
    mode: str
    # The privacy preset that applies: `masked`, `strict` or `full` (a service on the own
    # network always reads `full`).
    preset: str
    # Whether the letter would go to the AI service now.
    sends: bool
    # Why not ("" when it would): `ai_off`, `paused`, `no_consent`, `own_document`,
    # `cloud_model`, `excluded_private`, `excluded_flag`, `excluded_label`,
    # `blocked_by_guard`, or the workspace's choice that keeps it: `person`, `sender`,
    # `subject_health`, `subject_debt`, `subject_justice` or `scan_folder`.
    kept: str = ""
    # The letter's text exactly as it is sent (masked, cut to size). Empty when the letter
    # is kept back for another reason than the last guard.
    text: str = ""
    persons: list[AiRequestChoiceOut] = Field(default_factory=list)
    labels: list[AiRequestChoiceOut] = Field(default_factory=list)
    # Per category, how many values were masked (`bsn` always; `full` only `bsn`).
    masked_counts: dict[str, int] = Field(default_factory=dict)
    # What the last guard still found, per category: anything there stops the letter.
    found_counts: dict[str, int] = Field(default_factory=dict)
