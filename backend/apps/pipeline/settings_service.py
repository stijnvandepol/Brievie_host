"""How a workspace has its documents read: its AI settings and the provider they give."""

import hashlib
import ipaddress
import json
import re
import socket
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from types import MappingProxyType
from urllib.parse import urlsplit
from uuid import UUID

from django.conf import settings as django_settings
from django.db import transaction
from django.utils import formats
from django.utils.functional import Promise
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _

from apps.accounts.models import User
from apps.audit.codes import AuditCode, TargetKind
from apps.audit.services import AuditActor, AuditTarget, record
from apps.common import crypto
from apps.pipeline.choices import AI_TASKS, CONFIRM_TASKS
from apps.pipeline.errors import PermanentError
from apps.pipeline.masking import Category, MaskPolicy
from apps.pipeline.masking import Preset as MaskPreset
from apps.pipeline.models import (
    PRIVACY_CATEGORIES,
    AIConsentEvent,
    AISettings,
    default_ai_tasks,
)
from apps.pipeline.own_network import OwnNetworkTransport
from apps.pipeline.providers import (
    READ_SECONDS,
    TOTAL_SECONDS,
    AnthropicProvider,
    LLMProvider,
    OpenAICompatibleProvider,
)
from apps.workspaces.keys import workspace_key

DEFAULT_SUPPLIER = "mistral"
DEFAULT_EXTERNAL_URL = "https://api.mistral.ai/v1"
DEFAULT_EXTERNAL_MODEL = "mistral-small-latest"


CUSTOM_SUPPLIER = "custom"
COMMAND_LINE = "command line"


@dataclass(frozen=True)
class SupplierPreset:
    api: str
    base_url: str
    model: str  # "" = no default: the caller must name a model
    name: str
    # Where the service's company is established, as told to whoever gives consent.
    country: Promise
    # Where the service processes the text, and whether a European-only option exists.
    processing: Promise


SUPPLIERS: dict[str, SupplierPreset] = {
    "mistral": SupplierPreset(
        AISettings.Api.OPENAI,
        DEFAULT_EXTERNAL_URL,
        DEFAULT_EXTERNAL_MODEL,
        "Mistral",
        _("Frankrijk (Europese Unie)"),
        _("in de Europese Unie"),
    ),
    "openai": SupplierPreset(
        AISettings.Api.OPENAI,
        "https://api.openai.com/v1",
        "",
        "OpenAI",
        _("Verenigde Staten"),
        _("in de Verenigde Staten of elders in de wereld"),
    ),
    "claude": SupplierPreset(
        AISettings.Api.ANTHROPIC,
        "https://api.anthropic.com",
        "claude-opus-5-5",
        "Claude (Anthropic)",
        _("Verenigde Staten"),
        _(
            "in de Verenigde Staten of elders in de wereld. Je kunt niet kiezen voor "
            "alleen de Europese Unie"
        ),
    ),
}


class AiSettingsError(ValueError):
    """Settings that cannot be saved; `reason` says why in a word, for a Dutch answer."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason


class ConsentRequiredError(ValueError):
    """Switching to this external service needs somebody's explicit consent first, or what was
    agreed to is not what would be stored now."""


class PrivacyError(ValueError):
    """The privacy preset cannot be saved; `reason` says why in a word.

    `unknown_preset`, `unknown_category`: not one of ours. `ack_required`: a choice that
    sends more than now without the administrator agreeing to the notice. `names_required`:
    `masked` or `strict` without the category `names` (that is what `full` sends; choose
    `full`, which asks for the notice).
    """

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def privacy_error_message(reason: str) -> str:
    """The Dutch sentence for a `PrivacyError` reason: the API's answer and the command's."""
    if reason == "ack_required":
        return gettext("Lees eerst wat er dan naar de AI-dienst gaat en geef akkoord.")
    if reason == "names_required":
        return gettext(
            "Bij Gemaskeerd en Streng kun je namen niet uitzetten: namen die Brievie herkent, "
            "worden een code. Wil je namen meesturen? Kies dan Volledig."
        )
    return gettext("Deze privacy-instelling bestaat niet.")


class PauseNeedsAiError(ValueError):
    """The AI cannot be paused while it is off: there is nothing to pause."""


class AutopilotError(ValueError):
    """The autopilot switches cannot be saved; `reason` says why in a word.

    `forbidden`: the server does not allow it. `needs_ai`: the workspace's AI is off.
    `needs_tasks`: confirming would go on while the AI is not asked for all of
    `CONFIRM_TASKS`. `ack_required`: a switch goes on without the notice being acknowledged.
    """

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Autopilot:
    """The autopilot switches. `allowed` is the server switch. `notice_outdated`: a switch
    is on but was agreed to under an older notice. `rule_labels`: the autopilot may apply a
    rule's label proposal (the notice that says so was agreed to). `retention`: what the
    autopilot confirms or labels also gets the default "Bewaren tot" (notice version 3).
    `confirm_needs`: the tasks that are off and that confirming needs (`CONFIRM_TASKS`)."""

    organise: bool
    confirm: bool
    allowed: bool
    notice_outdated: bool = False
    rule_labels: bool = False
    retention: bool = False
    confirm_needs: tuple[str, ...] = ()


@dataclass(frozen=True)
class Actor:
    """Who decides about a workspace's AI: a user, or whoever runs the command."""

    user_id: UUID | None = None
    label: str = COMMAND_LINE
    client_ip: str | None = None


@dataclass(frozen=True)
class Target:
    """Checked settings, before anything is stored."""

    mode: str
    api: str
    # A key of `SUPPLIERS`, `custom` for another address, "" when not external.
    supplier: str
    base_url: str
    model: str
    host: str


@dataclass(frozen=True)
class AiStatus:
    """What a member may know about the workspace's AI."""

    mode: str
    supplier: str | None = None
    host: str | None = None
    since: datetime | None = None
    has_api_key: bool = False
    model: str | None = None
    # `local` with a model that runs on the internet: nothing is sent, no letter is read.
    cloud_model: bool = False
    # An administrator paused the AI: nothing is sent, new letters are read without it.
    paused: bool = False


@dataclass(frozen=True)
class Preview:
    """What saving these settings would ask of whoever saves them."""

    needs_consent: bool
    # The text to agree to; "" when no consent is needed.
    notice: str
    # The external address the consent is about; "" when not external.
    address: str
    # What exactly the notice is about (`fingerprint`); "" when no consent is needed.
    fingerprint: str = ""
    # The service has consent already: only another privacy choice is agreed to.
    choice_only: bool = False


# The sealed API key is bound to its workspace and to the one address it may be sent to
# (security review 2026-11-20): whoever changes `base_url` in the table behind our back
# gets a key that no longer opens, instead of the key arriving at their server. Keys
# sealed before (`b"ai-api-key"`) no longer open either; the administrator types the key
# again.
_KEY_AAD_PREFIX = b"ai-api-key-v2|"


# What a proposal names as its reader when the AI runs on the own network.
LOCAL_PROVIDER_NAME = "local"


def _key_aad(workspace_id: UUID, base_url: str) -> bytes:
    return _KEY_AAD_PREFIX + str(workspace_id).encode() + b"|" + base_url.encode()


def _open_key(workspace_id: UUID, sealed: bytes, base_url: str) -> str | None:
    """The API key when it was sealed for this workspace and exactly this address."""
    try:
        opened = crypto.open_sealed(
            workspace_key(workspace_id), sealed, aad=_key_aad(workspace_id, base_url)
        )
    except crypto.DecryptionError:
        return None
    return opened.decode()


# A DNS name is at most 253 characters, each label at most 63.
_MAX_HOST = 253
_HOST_LABEL = re.compile(r"[a-z0-9_]([a-z0-9_-]{0,61}[a-z0-9_])?", re.IGNORECASE)
# Integer and hex forms that `inet_aton` and most resolvers read as an IPv4 address:
# `134744072`, `0x7f000001`, `017700000001`.
_NUMERIC_HOST = re.compile(r"(0x[0-9a-f]*|[0-9]+)", re.IGNORECASE)


def resolve(*, mode: str, base_url: str, model: str, supplier: str = DEFAULT_SUPPLIER) -> Target:
    """Check the settings and fill in the supplier's preset. Raises `ValueError`.

    `external`: an https service; `supplier` picks the preset (Mistral by default,
    OpenAI, Claude), `base_url` and `model` override it. `local`: a service on the own
    network only, so no document text leaves it. `off`: nothing.
    """
    if mode not in AISettings.Mode.values:
        raise AiSettingsError("unknown_mode", f"Unknown mode: {mode!r}")
    preset = SUPPLIERS.get(supplier)
    if preset is None:
        raise AiSettingsError("unknown_supplier", f"Unknown supplier: {supplier!r}")
    if mode == AISettings.Mode.OFF:
        return Target(mode, AISettings.Api.OPENAI, "", "", "", "")
    api: str = AISettings.Api.OPENAI
    if mode == AISettings.Mode.EXTERNAL:
        api = preset.api
        base_url = base_url or preset.base_url
        model = model or preset.model
        if not model:
            raise AiSettingsError("model_required", f"Supplier {supplier} needs a model name.")
    if len(model) > (AISettings._meta.get_field("model").max_length or 0):
        raise AiSettingsError("model_invalid", "The model name is too long.")
    _check_address(base_url or DEFAULT_EXTERNAL_URL)
    host = _host(base_url)
    if mode == AISettings.Mode.EXTERNAL:
        if urlsplit(base_url).scheme != "https":
            raise AiSettingsError("not_https", "An external AI service needs an https address.")
        if _is_non_public_ip(host):
            raise AiSettingsError(
                "not_public", "An external AI service cannot be a private or local IP address."
            )
        # A preset's name on somebody else's server would be a false statement.
        named = supplier if host == _host(preset.base_url) else CUSTOM_SUPPLIER
        return Target(mode, api, named, base_url, model, host)
    if not is_on_own_network(base_url):
        raise AiSettingsError("not_local", "A local AI service must be on the own network.")
    if not model:
        raise AiSettingsError("model_required", "A local AI service needs a model name.")
    if is_cloud_model(model):
        raise AiSettingsError("cloud_model", "This model runs at Ollama, not on the own network.")
    return Target(mode, api, "", base_url, model, host)


def configure(
    *,
    workspace_id: UUID,
    mode: str,
    base_url: str,
    model: str,
    api_key: str | None,
    supplier: str = DEFAULT_SUPPLIER,
    actor: Actor | None = None,
    consent: bool = False,
    consent_address: str | None = None,
    consent_fingerprint: str | None = None,
    agreed: "Choice | None" = None,
) -> AISettings:
    """Set the workspace's AI mode and record the decision. Needs the workspace's RLS context.

    See `resolve` for the settings. Switching to an external service whose address has no
    consent in force raises `ConsentRequiredError` unless `actor` was told what leaves
    the server and agreed: `consent` when the caller showed the notice for these very
    settings itself (the command), `consent_address` when the caller only knows which
    address the actor agreed to (the API); that counts for exactly that address.
    `consent_fingerprint` (of the notice that was read) that no longer fits what would be
    agreed to raises `ConsentRequiredError` too, and so does a consent with "" (see
    `_check_fingerprint`). `agreed`: the choice the notice named, when the caller stores it in
    the same transaction after this; the consent's history then names it, not the stored one.

    Leaving the own network, also by switching AI off, with `strict` stored switches the
    label names off (`moved_to`). Switching AI off ends a pause; another service or model
    keeps it.

    Without `api_key` the stored key stays, but only at the same address: a key never
    moves to another service.
    """
    target = resolve(mode=mode, base_url=base_url, model=model, supplier=supplier)
    consent = consent or (consent_address is not None and consent_address == target.base_url)
    actor = actor or Actor()
    with transaction.atomic():
        # Locked, so a decision taken at the same moment cannot slip in between the
        # check and the write.
        current = locked_row(workspace_id)
        before = _privacy_of(current)
        chosen = moved_to(target.mode, before, before.chosen())
        event: str | None = AIConsentEvent.Event.CHANGED
        consented = ""
        if target.mode == AISettings.Mode.EXTERNAL:
            asks = current.consented_base_url != target.base_url
            _check_fingerprint(
                consent_fingerprint, target.base_url, chosen, agrees=asks and consent
            )
            consented = target.base_url
            if asks:
                if not consent:
                    raise ConsentRequiredError("An external AI service needs explicit consent.")
                event = AIConsentEvent.Event.GRANTED
        elif target.mode == AISettings.Mode.OFF:
            was_on = current.mode != AISettings.Mode.OFF
            event = AIConsentEvent.Event.SWITCHED_OFF if was_on else None
        sealed: bytes | None = None
        if api_key and target.mode != AISettings.Mode.OFF:
            sealed = crypto.seal(
                workspace_key(workspace_id),
                api_key.encode(),
                aad=_key_aad(workspace_id, target.base_url),
            )
        elif target.mode == AISettings.Mode.EXTERNAL:
            # Only a key that is already at this very address may stay.
            kept = None
            if api_key is None and current.base_url == target.base_url:
                kept = current.api_key_sealed if current.mode == target.mode else None
            # A key sealed for another address (or before keys were bound) is no key.
            if kept is not None and _open_key(workspace_id, bytes(kept), target.base_url) is None:
                kept = None
            if kept is None:
                raise AiSettingsError("key_required", "An external AI service needs an API key.")
            sealed = bytes(kept)
        # Autopilot was agreed to for the AI as it was. Three things end it: AI switched
        # off, another mode (external <-> local: another model, often weaker), or consent
        # granted for another address. Another model in the same mode at the same address
        # does not. Both switches stay off until somebody agrees again.
        reset = (
            target.mode == AISettings.Mode.OFF
            or target.mode != current.mode
            or event == AIConsentEvent.Event.GRANTED
        )
        was_organise = reset and current.auto_organise
        was_confirm = reset and current.auto_confirm
        # Nothing to pause any more: AI switched on again later is on.
        ends_pause = target.mode == AISettings.Mode.OFF and current.paused
        defaults: dict[str, object] = {
            "mode": target.mode,
            "api": target.api,
            "base_url": target.base_url,
            "model": target.model,
            "api_key_sealed": sealed,
            "consented_base_url": consented,
            "external_notice_version": _notice_version(target.mode, event, current),
            "privacy_label_names": chosen.label_names,
            "paused": current.paused and not ends_pause,
        }
        if reset:
            defaults |= {"auto_organise": False, "auto_confirm": False}
        settings, _created = AISettings.objects.update_or_create(
            workspace_id=workspace_id, defaults=defaults
        )
        for name, ended in (
            (_ORGANISE, was_organise),
            (_CONFIRM, was_confirm),
            (_PAUSED, ends_pause),
        ):
            if ended:
                _record_switch(workspace_id, actor, name, False)
        if chosen.label_names != before.label_names:
            _record_privacy(
                workspace_id, actor, {"category": "label_names", "on": chosen.label_names}
            )
        if event is not None:
            told = agreed or _privacy_of(settings).chosen()
            AIConsentEvent.objects.create(
                workspace_id=workspace_id,
                event=event,
                mode=target.mode,
                supplier=target.supplier,
                host=target.host,
                model=target.model,
                notice_version=(
                    EXTERNAL_NOTICE_VERSION if event == AIConsentEvent.Event.GRANTED else 0
                ),
                preset=told.preset if event == AIConsentEvent.Event.GRANTED else "",
                shared=(sorted(told.shared()) if event == AIConsentEvent.Event.GRANTED else []),
                actor_id=actor.user_id,
                actor_label=actor.label,
            )
            # Beside the consent event, in the same transaction; never the key or address.
            record(
                AuditCode.WORKSPACE_SETTING_CHANGED,
                actor=audit_actor(actor),
                target=AuditTarget(TargetKind.WORKSPACE, workspace_id),
                workspace_id=workspace_id,
                values={"setting": "ai", "value": target.mode},
            )
    return settings


def _notice_version(mode: str, event: str | None, current: AISettings) -> int:
    """The external notice version of the consent in force after `configure`: the current
    one when consent is granted now, the stored one when an earlier consent stays (the same
    address), 0 without an external service."""
    if mode != AISettings.Mode.EXTERNAL:
        return 0
    if event == AIConsentEvent.Event.GRANTED:
        return EXTERNAL_NOTICE_VERSION
    return current.external_notice_version


_ORGANISE = "ai_auto_organise"
_CONFIRM = "ai_auto_confirm"
_PAUSED = "ai_paused"


def _record_switch(workspace_id: UUID, actor: Actor, name: str, value: bool) -> None:
    record(
        AuditCode.WORKSPACE_SETTING_CHANGED,
        actor=audit_actor(actor),
        target=AuditTarget(TargetKind.WORKSPACE, workspace_id),
        workspace_id=workspace_id,
        values={"setting": name, "value": value},
    )


# The version of `autopilot_notice`. Raise it when the notice says the autopilot does
# more: a switch agreed to under an older version asks again (`notice_outdated`).
AUTOPILOT_NOTICE_VERSION = 3
# From this notice version on, the autopilot may apply a rule's label proposal.
RULE_LABELS_FROM_NOTICE = 2
# From this notice version on, a letter the autopilot confirms (or a label it applies) also
# gets the workspace's default "Bewaren tot" (spec S 9.1, Besluit B1). Under an older notice
# nothing is set by itself: the first person's touch of the letter (a confirm, a change of
# its labels) or the admin's "Ook toepassen op bestaande brieven" does it.
RETENTION_FROM_NOTICE = 3


def autopilot(workspace_id: UUID) -> Autopilot:
    """The stored switches (off without a settings row). Needs the workspace's RLS context."""
    row = AISettings.objects.filter(workspace_id=workspace_id).first()
    organise = row is not None and row.auto_organise
    confirm = row is not None and row.auto_confirm
    version = row.autopilot_notice_version if row is not None else 0
    return Autopilot(
        organise=organise,
        confirm=confirm,
        allowed=_autopilot_allowed(),
        notice_outdated=(organise or confirm) and version < AUTOPILOT_NOTICE_VERSION,
        rule_labels=organise and version >= RULE_LABELS_FROM_NOTICE,
        retention=(organise or confirm) and version >= RETENTION_FROM_NOTICE,
        confirm_needs=_confirm_needs(_privacy_of(row).tasks),
    )


def _confirm_needs(tasks: frozenset[str]) -> tuple[str, ...]:
    """The tasks an automatic confirm needs that are not in `tasks`, in our order."""
    return tuple(task for task in AI_TASKS if task in CONFIRM_TASKS - tasks)


def autopilot_in_force(workspace_id: UUID) -> Autopilot:
    """What the pipeline may do now: nothing unless the server allows it and AI is on and not
    paused, and no confirming while a task it needs is off (`CONFIRM_TASKS`). `autopilot` keeps
    telling the stored switches.

    Checked at the moment of use, so a server switch turned off after the fact or a row
    changed behind our back stops the autopilot at once. Needs the workspace's RLS context.
    """
    stored = autopilot(workspace_id)
    row = AISettings.objects.filter(workspace_id=workspace_id).first()
    on = (
        stored.allowed
        and row is not None
        and row.mode != AISettings.Mode.OFF
        and not _is_paused(row)
    )
    organise = on and stored.organise
    confirm = on and stored.confirm and not stored.confirm_needs
    return Autopilot(
        organise=organise,
        confirm=confirm,
        allowed=stored.allowed,
        notice_outdated=stored.notice_outdated,
        rule_labels=on and stored.rule_labels,
        retention=(organise or confirm) and stored.retention,
        confirm_needs=stored.confirm_needs,
    )


def _autopilot_allowed() -> bool:
    return bool(django_settings.BRIEVIE_AI_AUTOPILOT_ALLOWED)


def autopilot_notice() -> str:
    """What whoever switches the autopilot on must know and agree to (B1 Dutch).

    Paragraphs are separated by a blank line.
    """
    return gettext(
        "Je zet de AI-autopilot aan. Lees dit eerst.\n"
        "\n"
        "Brievie zet brieven dan zelf onder personen en labels. Zet je ook "
        '"Brieven zelf bevestigen" aan? Dan bevestigt Brievie brieven ook zelf, '
        "zonder dat iemand eerst kijkt.\n"
        "\n"
        "Een label dat een regel voorstelt, zet Brievie er dan ook zelf op. Maar alleen als "
        "de regel het woord in de afzender of bovenaan de brief vond, of als de AI zeker is "
        "van hetzelfde label. Staat het woord alleen verderop in de brief en is de AI niet "
        "zeker? Dan blijft het een voorstel.\n"
        "\n"
        'Een regel op "Automatisch toepassen" zet een label altijd zelf op.\n'
        "\n"
        "De AI leest wat er in de brief staat en gelooft dat. Maar een brief kan fout zijn, "
        "of je misleiden. Dan klopt ook de afzender, de datum of de taak niet.\n"
        "\n"
        "Brievie bevestigt een brief alleen als het de afzender, de datum en elke termijn "
        "in de brief zelf heeft gevonden. Noemt de brief een termijn die Brievie niet in "
        "een taak met een datum kan zetten? Dan laat Brievie de brief voor jou staan.\n"
        "\n"
        "Een brief die Brievie zelf bevestigt, krijgt ook de bewaartermijn van de werkruimte.\n"
        "\n"
        "Toch kan Brievie iets missen. Is een brief belangrijk? Lees dan zelf de brief.\n"
        "\n"
        'Alles wat Brievie zelf doet, krijgt het kenmerk "Automatisch door AI" (een label '
        'van een regel: "Automatisch door regel"). Je kunt het terugdraaien. Of je '
        'controleert de brief zelf met "Zelf controleren".\n'
    )


def configure_autopilot(
    *,
    workspace_id: UUID,
    organise: bool | None = None,
    confirm: bool | None = None,
    acknowledged: bool,
    actor: Actor,
) -> Autopilot:
    """Set the two autopilot switches and audit every one that changed.

    A switch that is left out (None) stays as it is stored under the row lock, so a caller
    never puts back what somebody else changed meanwhile.

    Raises `AutopilotError`: `forbidden` or `needs_ai` when a switch would go on while the
    server forbids it or the workspace's AI is off, `needs_tasks` when confirming would go on
    while a task of `CONFIRM_TASKS` is off, `ack_required` when a switch goes from off to on
    without `acknowledged`. Switching off always works. Agreeing
    (`acknowledged`) with a switch on stores the current notice version, also when no
    switch changes (agreeing again to a newer notice). Needs the RLS context.
    """
    with transaction.atomic():
        row = AISettings.objects.select_for_update().filter(workspace_id=workspace_id).first()
        before = {
            _ORGANISE: row is not None and row.auto_organise,
            _CONFIRM: row is not None and row.auto_confirm,
        }
        now = {
            _ORGANISE: before[_ORGANISE] if organise is None else organise,
            _CONFIRM: before[_CONFIRM] if confirm is None else confirm,
        }
        turned_on = [name for name, value in now.items() if value and not before[name]]
        if turned_on:
            if not _autopilot_allowed():
                raise AutopilotError("forbidden")
            if row is None or row.mode == AISettings.Mode.OFF:
                raise AutopilotError("needs_ai")
        if _CONFIRM in turned_on and _confirm_needs(_privacy_of(row).tasks):
            raise AutopilotError("needs_tasks")
        if turned_on and not acknowledged:
            raise AutopilotError("ack_required")
        if row is not None:
            row.auto_organise = now[_ORGANISE]
            row.auto_confirm = now[_CONFIRM]
            fields = ["auto_organise", "auto_confirm", "updated_at"]
            if acknowledged and any(now.values()):
                row.autopilot_notice_version = AUTOPILOT_NOTICE_VERSION
                fields.append("autopilot_notice_version")
            row.save(update_fields=fields)
            for name, value in now.items():
                if value != before[name]:
                    _record_switch(workspace_id, actor, name, value)
    return autopilot(workspace_id)


@dataclass(frozen=True)
class Privacy:
    """The privacy preset as stored, and what the pipeline applies to an external service.

    `in_force` is the stored preset, except `full` agreed to under a notice older than
    `FULL_FROM_NOTICE`: that runs as `masked`. A category switched off under a notice older
    than `LESS_MASKED_FROM_NOTICE` is masked all the same (`categories_in_force`); both are
    `categories_outdated`. Label names under `strict` stay back under a notice older than
    `STRICT_LABELS_FROM_NOTICE` (`labels_outdated`). Each until an administrator agrees again
    (`notice_outdated`: either one). `applies`: the workspace
    sends to an external service now; a service on the own network (`own_network`) reads the
    whole BSN-masked text whatever is stored. `tasks` (`choices.AI_TASKS`) and `label_names`
    hold for both. `label_names` is the stored switch, `label_names_in_force` what is applied.
    """

    preset: str
    categories: tuple[str, ...]
    in_force: str
    applies: bool
    categories_outdated: bool = False
    labels_outdated: bool = False
    label_names: bool = True
    tasks: frozenset[str] = frozenset(default_ai_tasks())
    own_network: bool = False
    paused: bool = False

    @property
    def notice_outdated(self) -> bool:
        return self.categories_outdated or self.labels_outdated

    @property
    def categories_in_force(self) -> tuple[str, ...]:
        return PRIVACY_CATEGORIES if self.categories_outdated else self.categories

    @property
    def label_names_in_force(self) -> bool:
        return self.label_names and not self.labels_outdated

    def policy(self) -> MaskPolicy:
        """What the masker masks for an external service under this privacy."""
        return mask_policy(
            self.in_force, self.categories_in_force, label_names=self.label_names_in_force
        )

    def policy_in_force(self) -> MaskPolicy:
        """What the masker masks for the service that is set: `policy`, or on the own network
        the BSN only, with every person."""
        if self.own_network:
            return replace(MaskPolicy.bsn_only(), label_names=self.label_names_in_force)
        return self.policy()

    def shared(self) -> frozenset[str]:
        """What goes along to an external service now that the narrowest choice holds back
        (`shared_items`)."""
        return shared_items(
            self.in_force, self.categories_in_force, self.label_names_in_force, self.tasks
        )

    def chosen(self) -> "Choice":
        """What is stored, also what waits for a newer notice: what an agreement covers."""
        return Choice(self.preset, self.categories, self.label_names, self.tasks)

    def waiting(self) -> str:
        """In words, what is stored but stays back until somebody agrees to a newer notice; ""
        when nothing waits. Whoever agrees to a change that leaves it stored agrees to it."""
        waits = self.chosen().shared() - self.shared()
        if not waits:
            return ""
        if self.preset == AISettings.Privacy.FULL:
            kinds = [gettext("de hele tekst (Volledig)")]
        else:
            kinds = [text for name, text in _kinds().items() if name in waits]
            if "label_names" in waits:
                kinds.append(gettext("de namen van labels bij Streng"))
        return gettext(
            "Dit is al eerder gekozen, maar wacht nog op akkoord: %(kinds)s. Verander je dat "
            "niet? Dan geldt het na je akkoord ook."
        ) % {"kinds": "; ".join(kinds)}


# From this external notice version on, `full` may be chosen: version 2 says what each preset
# sends. A consent under version 1 stays valid for `masked` and `strict`, which send less.
FULL_FROM_NOTICE = 2
# From this external notice version on, a category may be left unmasked under `masked` and
# `strict`: the notices before it said that addresses, contact details and numbers become codes.
LESS_MASKED_FROM_NOTICE = 3
# From this external notice version on, the label names may go along under `strict`: the
# notices before it said that they never do.
STRICT_LABELS_FROM_NOTICE = 4


def default_label_names(preset: str) -> bool:
    """Whether the label names go along when `preset` is chosen: the standard of that preset."""
    return preset != AISettings.Privacy.STRICT


def choose_label_names(before: Privacy, preset: str, given: bool | None) -> bool:
    """The switch for label names after choosing `preset`: what is `given`, else as stored
    when the preset stays the same, else the default of the new preset."""
    if given is not None:
        return given
    return before.label_names if preset == before.preset else default_label_names(preset)


def moved_to(mode: str, before: Privacy, chosen: "Choice") -> "Choice":
    """`chosen` as it is stored once AI runs in `mode`. Leaving the own network, for a service
    on the internet or by switching AI off (it may go to such a service later), switches the
    label names off under `strict`: nobody chose there that they may go along (the own network
    applies no preset). An administrator can switch them on afterwards."""
    leaves = before.own_network and mode != AISettings.Mode.LOCAL
    if leaves and chosen.preset == AISettings.Privacy.STRICT:
        return replace(chosen, label_names=False)
    return chosen


# Every code `shared_items` can give: the only ones the send log takes (`send_log.record`).
SHARED_CODES = frozenset({*PRIVACY_CATEGORIES, "sender", "label_names", "persons"})


def shared_items(
    preset: str, categories: Iterable[str], label_names: bool, tasks: Iterable[str]
) -> frozenset[str]:
    """What a choice lets go to an external service that `strict` with everything masked and
    the task `persons` off holds back, as codes: a category that is not masked, `sender` (a
    known sender and the names after a title), `label_names` and `persons` (the list of
    persons, also when their names go as codes). A choice that adds a code sends more."""
    if preset == AISettings.Privacy.FULL:
        items = {*PRIVACY_CATEGORIES, "sender"}
    else:
        items = set(PRIVACY_CATEGORIES) - {*categories, "names"}
        if preset != AISettings.Privacy.STRICT:
            items.add("sender")
    if label_names:
        items.add("label_names")
    if "persons" in tasks:
        items.add("persons")
    return frozenset(items)


def _outdated(preset: str, categories: Iterable[str], version: int) -> bool:
    """Whether the notice of `version` did not say yet that this choice leaves so much of the
    text readable."""
    if preset == AISettings.Privacy.FULL:
        return version < FULL_FROM_NOTICE
    return version < LESS_MASKED_FROM_NOTICE and not set(PRIVACY_CATEGORIES) <= {
        *categories,
        "names",
    }


def mask_policy(preset: str, categories: Iterable[str], *, label_names: bool = True) -> MaskPolicy:
    """The masker's policy for a stored preset. `full` masks the BSN only and sends only the
    persons the letter names. An unknown preset counts as `masked` (fail closed)."""
    if preset == AISettings.Privacy.FULL:
        return replace(MaskPolicy.bsn_only(), label_names=label_names, named_persons_only=True)
    # Names are always masked under `masked` and `strict`: without them the letter goes as
    # `full` would send it, which needs its own agreement (`configure_privacy` refuses it).
    chosen = frozenset(
        Category(name) for name in (*categories, "names") if name in PRIVACY_CATEGORIES
    )
    if preset == AISettings.Privacy.STRICT:
        return MaskPolicy(MaskPreset.STRICT, chosen, label_names)
    return MaskPolicy(MaskPreset.MASKED, chosen, label_names)


def _privacy_of(row: AISettings | None) -> Privacy:
    if row is None:
        return Privacy(
            preset=AISettings.Privacy.MASKED,
            categories=PRIVACY_CATEGORIES,
            in_force=AISettings.Privacy.MASKED,
            applies=False,
        )
    stored = row.privacy_preset
    if stored not in AISettings.Privacy.values:
        stored = AISettings.Privacy.MASKED
    stored_categories = set(_category_list(row.privacy_categories))
    if stored != AISettings.Privacy.FULL:
        # As `mask_policy` applies it: names are always masked under `masked` and `strict`,
        # also for a row stored before that rule, so the screen never shows them as sent.
        stored_categories.add("names")
    categories = tuple(name for name in PRIVACY_CATEGORIES if name in stored_categories)
    external = row.mode == AISettings.Mode.EXTERNAL
    outdated = external and _outdated(stored, categories, row.external_notice_version)
    labels_outdated = (
        external
        and row.privacy_label_names
        and stored == AISettings.Privacy.STRICT
        and row.external_notice_version < STRICT_LABELS_FROM_NOTICE
    )
    full = stored == AISettings.Privacy.FULL
    return Privacy(
        preset=stored,
        categories=categories,
        in_force=AISettings.Privacy.MASKED if outdated and full else stored,
        applies=external,
        categories_outdated=outdated,
        labels_outdated=labels_outdated,
        label_names=row.privacy_label_names,
        tasks=_task_set(row.tasks),
        own_network=row.mode == AISettings.Mode.LOCAL,
        paused=_is_paused(row),
    )


def _category_list(value: object) -> list[str]:
    """The stored categories; anything else than a list of names counts as all of them
    (fail closed: a row changed behind our back masks more, never less)."""
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        return list(PRIVACY_CATEGORIES)
    return [str(item) for item in value]


def _task_set(value: object) -> frozenset[str]:
    """The stored tasks this version knows; anything else than a list of codes counts as none
    (fail closed: a row changed behind our back asks less, never more)."""
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        return frozenset()
    return frozenset(AI_TASKS) & frozenset(value)


@dataclass(frozen=True)
class Applied:
    """What the stored choices make of a request: the arguments of `outgoing.prepare`, and
    `shared`: what goes along readable to a service outside the own network (codes of
    `shared_items`, sorted; persons who go as codes are not in it)."""

    preset: str
    policy: MaskPolicy
    tasks: frozenset[str]
    shared: tuple[str, ...]


def applied(row: AISettings | None) -> Applied:
    """The one place that turns the stored choices into what is asked and masked, for sending
    (`send_state`) and for the preview of a letter. An external service gets the preset in
    force. A service on the own network reads the whole BSN-masked text (`full`), whatever
    preset is stored; the tasks and the switch for label names hold there too. No row (a state
    nobody expects) masks as `masked`."""
    found = _privacy_of(row)
    policy = found.policy_in_force()
    if found.own_network:
        return Applied(AISettings.Privacy.FULL, policy, found.tasks, ())
    shared = found.shared()
    if Category.NAMES in policy.categories:
        shared -= {"persons"}
    return Applied(found.in_force, policy, found.tasks, tuple(sorted(shared)))


def deviations(found: Privacy) -> tuple[str, ...]:
    """Where what is in force differs from the standard of its preset, as codes in the order
    of the page. On the own network no preset applies: only the tasks and the label names
    count there."""
    codes: list[str] = []
    if not found.own_network and found.in_force != AISettings.Privacy.FULL:
        codes += [
            f"{name}_shown"
            for name in ("addresses", "contact", "numbers")
            if name not in found.categories_in_force
        ]
    standard = found.own_network or found.in_force != AISettings.Privacy.STRICT
    if found.label_names_in_force != standard:
        codes.append("label_names_off" if standard else "label_names_on")
    codes += [f"{task}_off" for task in AI_TASKS if task not in found.tasks]
    return tuple(codes)


def privacy(workspace_id: UUID) -> Privacy:
    """The workspace's privacy preset (`masked` with every category without a settings
    row). Needs the workspace's RLS context."""
    return _privacy_of(AISettings.objects.filter(workspace_id=workspace_id).first())


def sends_more(
    before: Privacy, preset: str, categories: Iterable[str], label_names: bool | None = None
) -> bool:
    """Whether choosing this needs somebody's agreement: an external service applies, and the
    choice lets more go to it than what is in force (`before`), or keeps what an older notice
    did not say. `label_names` None: as `choose_label_names`. A choice that only takes away
    from what is stored never asks; what is left of a part that waits keeps waiting."""
    names = choose_label_names(before, preset, label_names)
    # The tasks are not part of this choice, so they count the same on both sides.
    wanted = shared_items(preset, categories, names, before.tasks)
    if not before.applies or wanted <= before.shared():
        return False
    return not wanted < before.chosen().shared()


# The switch for label names among the choices of `configure_tasks`; stored as
# `AISettings.privacy_label_names`.
LABELS = "labels"


def switches_on_more(before: Privacy, changes: Mapping[str, bool]) -> bool:
    """Whether these switches of `configure_tasks` need somebody's agreement: `persons` or
    `labels` goes on for an external service that does not get them now. A stored choice that
    waits for a newer notice never makes another switch ask."""
    shared = before.shared()
    codes = {"persons": "persons", LABELS: "label_names"}
    return before.applies and any(
        changes.get(name, False) and code not in shared for name, code in codes.items()
    )


def locked_row(workspace_id: UUID) -> AISettings:
    """The workspace's settings row, made when there is none, and locked: two administrators
    who change something at the same moment follow each other, also the first time. Call it
    inside `transaction.atomic`."""
    AISettings.objects.get_or_create(workspace_id=workspace_id)
    return AISettings.objects.select_for_update().get(workspace_id=workspace_id)


def fingerprint(address: str, chosen: "Choice") -> str:
    """What an agreement is about, as an opaque code: the address, the version of the notice
    and the whole choice as it will be stored (preset, categories, label names, tasks). It
    comes with a notice and back with the yes, so a yes counts for nothing else."""
    about = [
        address,
        EXTERNAL_NOTICE_VERSION,
        chosen.preset,
        sorted(chosen.categories),
        chosen.label_names,
        sorted(chosen.tasks),
    ]
    return hashlib.sha256(json.dumps(about).encode()).hexdigest()


def _check_fingerprint(given: str | None, address: str, chosen: "Choice", *, agrees: bool) -> None:
    """Refuse an agreement to something else than what would be stored now: somebody changed
    the service or a choice after the notice was read. "" says that the yes names no notice:
    refused when the change `agrees` to something, since then nobody can tell what was read.
    None: not checked, for a caller that showed the notice for this very change itself."""
    if given is None or (given == "" and not agrees):
        return
    if given != fingerprint(address, chosen):
        raise ConsentRequiredError("This is not what was agreed to (any more).")


def _agree(row: AISettings, actor: Actor) -> None:
    """Record that `actor` agreed to the current notice for the whole stored choice, with
    everything in it that waited for a newer notice: from now on all of it goes to the service
    in force. That is the notice version of the consent and a row of the consent's own
    history, beside the purgeable audit row. Call it with the new choice in `row`."""
    row.external_notice_version = EXTERNAL_NOTICE_VERSION
    row.save(update_fields=["external_notice_version", "updated_at"])
    agreed = _privacy_of(row)
    service = _stored_target(row)
    AIConsentEvent.objects.create(
        workspace_id=row.workspace_id,
        event=AIConsentEvent.Event.NOTICE_AGREED,
        mode=row.mode,
        supplier=service.supplier,
        host=service.host,
        model=row.model,
        notice_version=EXTERNAL_NOTICE_VERSION,
        preset=agreed.in_force,
        shared=sorted(agreed.shared()),
        actor_id=actor.user_id,
        actor_label=actor.label,
    )
    _record_privacy(
        row.workspace_id,
        actor,
        {"preset": agreed.in_force, "notice_version": EXTERNAL_NOTICE_VERSION},
    )


def _address(row: AISettings) -> str:
    """The external service's address; "" with AI off or on the own network."""
    return row.base_url if row.mode == AISettings.Mode.EXTERNAL else ""


def _switched(chosen: "Choice", changes: Mapping[str, bool]) -> "Choice":
    """`chosen` with these switches of `configure_tasks`."""
    return replace(
        chosen,
        label_names=changes.get(LABELS, chosen.label_names),
        tasks=frozenset(task for task in AI_TASKS if changes.get(task, task in chosen.tasks)),
    )


def _sends_with_consent(row: AISettings) -> bool:
    """Whether an external service has a consent in force that an agreement can add to."""
    return row.mode == AISettings.Mode.EXTERNAL and row.consented_base_url == row.base_url


def _record_privacy(
    workspace_id: UUID, actor: Actor, values: Mapping[str, str | int | bool]
) -> None:
    record(
        AuditCode.AI_PRIVACY_CHANGED,
        actor=audit_actor(actor),
        target=AuditTarget(TargetKind.WORKSPACE, workspace_id),
        workspace_id=workspace_id,
        values=values,
    )


def _checked_categories(preset: str, categories: Iterable[str]) -> tuple[str, ...]:
    """The categories to store with `preset`, in our order. Raises `PrivacyError` for a preset
    or category we do not know, and for `masked` or `strict` without names."""
    if preset not in AISettings.Privacy.values:
        raise PrivacyError("unknown_preset")
    chosen = set(categories)
    if not chosen <= set(PRIVACY_CATEGORIES):
        raise PrivacyError("unknown_category")
    if preset != AISettings.Privacy.FULL and "names" not in chosen:
        raise PrivacyError("names_required")
    return tuple(name for name in PRIVACY_CATEGORIES if name in chosen)


def configure_privacy(
    *,
    workspace_id: UUID,
    preset: str,
    categories: Iterable[str],
    acknowledged: bool,
    actor: Actor,
    label_names: bool | None = None,
    consent_fingerprint: str | None = None,
) -> Privacy:
    """Set the privacy preset, its categories and whether label names go along (None: as
    `choose_label_names`), one audit row per change.

    Raises `PrivacyError`: `unknown_preset`, `unknown_category`, or `ack_required` when the
    choice sends more than what is in force (`sends_more`) without `acknowledged`; sending
    less never asks (what an older notice did not name is stored, and stays back until agreed
    to: `notice_outdated`). Agreeing with an external service whose consent is in force covers
    the whole stored choice (`_agree`). With AI off or local nothing is asked: the choice is
    stored for later, and applies only to an external service, whose consent (`configure`)
    shows the current notice with everything that is on then. `ConsentRequiredError` when
    `consent_fingerprint`, of the notice that was read (`preview_change`), is not that of
    what would be stored now, or is "" where an agreement is needed (`_check_fingerprint`).
    Needs the workspace's RLS context.
    """
    chosen = _checked_categories(preset, categories)
    with transaction.atomic():
        row = locked_row(workspace_id)
        before = _privacy_of(row)
        names = choose_label_names(before, preset, label_names)
        needs_yes = sends_more(before, preset, chosen, names)
        _check_fingerprint(
            consent_fingerprint,
            _address(row),
            Choice(preset, chosen, names, before.tasks),
            agrees=needs_yes and acknowledged,
        )
        if needs_yes and not acknowledged:
            raise PrivacyError("ack_required")
        row.privacy_preset = preset
        row.privacy_categories = list(chosen)
        row.privacy_label_names = names
        row.save(
            update_fields=[
                "privacy_preset",
                "privacy_categories",
                "privacy_label_names",
                "updated_at",
            ]
        )
        if needs_yes and _sends_with_consent(row):
            _agree(row, actor)
        elif preset != before.preset:
            _record_privacy(workspace_id, actor, {"preset": preset})
        for name in PRIVACY_CATEGORIES:
            on = name in chosen
            if on != (name in before.categories):
                _record_privacy(workspace_id, actor, {"category": name, "on": on})
        if names != before.label_names:
            _record_privacy(workspace_id, actor, {"category": "label_names", "on": names})
    return privacy(workspace_id)


def configure_with_privacy(
    *,
    workspace_id: UUID,
    mode: str,
    base_url: str,
    model: str,
    api_key: str | None,
    supplier: str,
    preset: str,
    asked: Preview,
) -> AISettings:
    """`configure` and, with `preset`, `configure_privacy` (the categories stay), as one
    change by the command line. `asked` is the `preview` of the same settings, agreed to: a
    choice changed since raises `ConsentRequiredError` and nothing is stored. While no
    external service applies the preset is stored first, so the consent's own history names
    the choice that was agreed to. Needs the workspace's RLS context."""
    actor = Actor()
    with transaction.atomic():
        before = _privacy_of(locked_row(workspace_id))

        def choose(acknowledged: bool, consent_fingerprint: str | None) -> None:
            configure_privacy(
                workspace_id=workspace_id,
                preset=preset,
                categories=before.categories,
                acknowledged=acknowledged,
                actor=actor,
                consent_fingerprint=consent_fingerprint,
            )

        # The fingerprint is of the end state, so the last step checks it.
        choice_last = bool(preset) and (before.applies or mode != AISettings.Mode.EXTERNAL)
        agreed: Choice | None = None
        if choice_last:
            agreed = Choice(
                preset,
                _checked_categories(preset, before.categories),
                choose_label_names(before, preset, None),
                before.tasks,
            )
        if preset and not choice_last:
            choose(False, None)
        configure(
            workspace_id=workspace_id,
            mode=mode,
            supplier=supplier,
            base_url=base_url,
            model=model,
            api_key=api_key,
            actor=actor,
            consent=asked.needs_consent and not asked.choice_only,
            consent_fingerprint=None if choice_last else asked.fingerprint,
            agreed=agreed,
        )
        if choice_last:
            choose(asked.needs_consent, asked.fingerprint)
        return AISettings.objects.get(workspace_id=workspace_id)


def configure_tasks(
    *,
    workspace_id: UUID,
    changes: Mapping[str, bool],
    acknowledged: bool,
    actor: Actor,
    consent_fingerprint: str | None = None,
) -> Privacy:
    """Switch what the AI does on or off: tasks (`choices.AI_TASKS`) and `labels`. Only what is
    in `changes` changes; every switch that really changes is one audit row. Without all of
    `CONFIRM_TASKS` the autopilot may not confirm: that switch goes off too, with its own row,
    and stays off when the tasks come back.

    Raises `PrivacyError("ack_required")` when an external service would get the persons or
    the label names while they do not go along now, without `acknowledged`; the agreement
    covers the whole stored choice, as in `configure_privacy`, and `consent_fingerprint` is
    checked as there. Switching off never asks, nor do the other tasks (they send nothing more), nor
    AI that is off or on the own network: consent for an external service later covers
    everything that is on then. Needs the workspace's RLS context.
    """
    if not set(changes) <= {*AI_TASKS, LABELS}:
        raise ValueError("Unknown choice for the AI")
    with transaction.atomic():
        row = locked_row(workspace_id)
        before = _privacy_of(row)
        after = _switched(before.chosen(), changes)
        tasks, names = after.tasks, after.label_names
        needs_yes = switches_on_more(before, changes)
        _check_fingerprint(
            consent_fingerprint, _address(row), after, agrees=needs_yes and acknowledged
        )
        if needs_yes and not acknowledged:
            raise PrivacyError("ack_required")
        fields = []
        if tasks != before.tasks:
            fields.append("tasks")
        if names != before.label_names:
            fields.append("privacy_label_names")
        # The row is locked, as in `configure_autopilot`: confirming cannot go on in between.
        # Also when the tasks before lacked one (a row changed behind our back): a task that
        # comes back never starts confirming again.
        ends_confirm = row.auto_confirm and bool(
            _confirm_needs(before.tasks) or _confirm_needs(tasks)
        )
        if ends_confirm:
            row.auto_confirm = False
            fields.append("auto_confirm")
        if fields:
            row.tasks = [task for task in AI_TASKS if task in tasks]
            row.privacy_label_names = names
            row.save(update_fields=[*fields, "updated_at"])
        if needs_yes and _sends_with_consent(row):
            _agree(row, actor)
        for task in AI_TASKS:
            if (task in tasks) != (task in before.tasks):
                _record_switch(workspace_id, actor, f"ai_task_{task}", task in tasks)
        if ends_confirm:
            _record_switch(workspace_id, actor, _CONFIRM, False)
        if names != before.label_names:
            _record_privacy(workspace_id, actor, {"category": "label_names", "on": names})
    return privacy(workspace_id)


# Why a letter was read without AI, or would not go: the AI is paused.
PAUSED = "paused"


def _is_paused(row: AISettings) -> bool:
    return row.paused and row.mode != AISettings.Mode.OFF


def is_paused(workspace_id: UUID) -> bool:
    """Whether an administrator paused the workspace's AI (never while it is off). Needs the
    workspace's RLS context."""
    row = AISettings.objects.filter(workspace_id=workspace_id).first()
    return row is not None and _is_paused(row)


def set_paused(*, workspace_id: UUID, paused: bool, actor: Actor) -> None:
    """Pause the AI or let it go on: from now on nothing goes to it (`provider_for`,
    `send_state`), on the own network neither, and the service, key, agreement and every
    choice stay. A request that already left cannot be stopped. Going on needs no new
    agreement: whatever is chosen during a pause asks as always. One audit row when it changes.

    Raises `PauseNeedsAiError` for a pause while AI is off; going on always works. Needs the
    workspace's RLS context.
    """
    with transaction.atomic():
        row = AISettings.objects.select_for_update().filter(workspace_id=workspace_id).first()
        if paused and (row is None or row.mode == AISettings.Mode.OFF):
            raise PauseNeedsAiError("A pause needs AI that is on.")
        if row is None or row.paused == paused:
            return
        row.paused = paused
        row.save(update_fields=["paused", "updated_at"])
        _record_switch(workspace_id, actor, _PAUSED, paused)


def audit_actor(actor: Actor) -> AuditActor:
    """The audit actor: the user (their name is loaded; `Actor` holds none) or the system."""
    if actor.user_id is None:
        return AuditActor.system()
    user = User.objects.only("id", "name").get(id=actor.user_id)
    return AuditActor.for_user(user, client_ip=actor.client_ip)


def status(workspace_id: UUID) -> AiStatus:
    """The mode and, for an external service, where the text goes and since when.

    `since` is empty for an external service without consent in force: then no letter
    is read. The address on the own network is nobody's business. Needs the RLS context.
    """
    settings = AISettings.objects.filter(workspace_id=workspace_id).first()
    if settings is None or settings.mode == AISettings.Mode.OFF:
        return AiStatus(mode=AISettings.Mode.OFF)
    events = AIConsentEvent.objects.filter(workspace_id=workspace_id).order_by("-created_at")
    # A key that does not open for this address is as good as none: the form asks for it.
    has_key = (
        settings.api_key_sealed is not None
        and _open_key(workspace_id, bytes(settings.api_key_sealed), settings.base_url) is not None
    )
    if settings.mode == AISettings.Mode.LOCAL:
        latest = events.first()
        since = latest.created_at if latest and latest.mode == AISettings.Mode.LOCAL else None
        return AiStatus(
            mode=settings.mode,
            since=since,
            has_api_key=has_key,
            model=settings.model,
            cloud_model=is_cloud_model(settings.model),
            paused=settings.paused,
        )
    host = _host(settings.base_url)
    granted = None
    if settings.consented_base_url == settings.base_url:
        granted = events.filter(event=AIConsentEvent.Event.GRANTED, host=host).first()
    if granted is None:
        return AiStatus(
            mode=settings.mode,
            host=host or None,
            has_api_key=has_key,
            model=settings.model,
            paused=settings.paused,
        )
    return AiStatus(
        mode=settings.mode,
        supplier=granted.supplier,
        host=host,
        since=granted.created_at,
        has_api_key=has_key,
        model=settings.model,
        paused=settings.paused,
    )


def preview(
    *,
    workspace_id: UUID,
    workspace_name: str,
    mode: str,
    base_url: str,
    model: str,
    supplier: str = DEFAULT_SUPPLIER,
    preset: str = "",
) -> Preview:
    """Check the settings without saving them, and say what saving would ask. `preset`: the
    privacy preset that is chosen with them (`configure_with_privacy`).

    Raises `AiSettingsError`. Needs the workspace's RLS context.
    """
    target = resolve(mode=mode, base_url=base_url, model=model, supplier=supplier)
    if target.mode != AISettings.Mode.EXTERNAL:
        return Preview(needs_consent=False, notice="", address="")
    row = AISettings.objects.filter(workspace_id=workspace_id).first()
    before = _privacy_of(row)
    # A consent covers one address: another host, port or path asks again (behind one host a
    # path can lead to another service).
    if row is not None and row.consented_base_url == target.base_url:
        if preset:
            return _preview_change(row, workspace_name, preset=preset, categories=before.categories)
        return Preview(needs_consent=False, notice="", address=target.base_url)
    chosen = before.chosen()
    if preset:
        names = choose_label_names(before, preset, None)
        chosen = replace(chosen, preset=preset, label_names=names)
    chosen = moved_to(target.mode, before, chosen)
    return Preview(
        needs_consent=True,
        notice=external_notice(workspace_name, target, chosen=chosen),
        address=target.base_url,
        fingerprint=fingerprint(target.base_url, chosen),
    )


# The version of `external_notice`; raise it when the notice says that more leaves the
# server. A consent stores the version it was given under (`external_notice_version`),
# and the send log records that stored one. Version 2 (AI privacy, PR B2) names the
# privacy presets and what each one sends, the processor role under a known service's terms,
# where the text is processed, how long the service keeps it, and that whether it trains on
# the text is in its own terms. Version 3 (0.10.1) says that a kind of data can be left
# unmasked, that label names can be kept back, and that under every preset the service reads
# what the letter is about, health too. Version 4 (part A of "AI and privacy") says that label
# names can go along under `strict` too, that the list of persons can be switched off, and that
# `full` lists only the persons Brievie recognises in the letter. Clearer wording that sends
# nothing more keeps the version.
EXTERNAL_NOTICE_VERSION = 4
# When Brievie last read the known services' terms (retention, processor): told in the notice.
TERMS_CHECKED_ON = date(2026, 12, 21)


def preset_name(preset: str) -> str:
    """The Dutch name of a privacy preset, as the notice and the screens say it."""
    if preset == AISettings.Privacy.STRICT:
        return gettext("Streng")
    if preset == AISettings.Privacy.FULL:
        return gettext("Volledig")
    return gettext("Gemaskeerd")


def _kinds() -> dict[str, str]:
    """The categories a choice can leave readable, as the notice says them."""
    return {
        "addresses": gettext("adressen en postcodes"),
        "contact": gettext("telefoonnummers en e-mailadressen"),
        "numbers": gettext("nummers, zoals een IBAN"),
    }


@dataclass(frozen=True)
class Choice:
    """A privacy choice as the notice names it."""

    preset: str = AISettings.Privacy.MASKED
    categories: tuple[str, ...] = PRIVACY_CATEGORIES
    label_names: bool = True
    # With the task `persons` the list of persons goes along.
    tasks: frozenset[str] = frozenset(AI_TASKS)

    def shared(self) -> frozenset[str]:
        """What goes along under this choice once it is agreed to (`shared_items`)."""
        return shared_items(self.preset, self.categories, self.label_names, self.tasks)

    def sentence(self) -> str:
        """The choice in words: every kind of data that stays readable, and whether the label
        names and the list of persons go along."""
        text = gettext("Nu gekozen: %(preset)s.") % {"preset": preset_name(self.preset)}
        if self.preset != AISettings.Privacy.FULL:
            stay = [text for name, text in _kinds().items() if name not in self.categories]
            if stay:
                text += " " + gettext("Dit wordt geen code en gaat gewoon mee: %(kinds)s.") % {
                    "kinds": "; ".join(stay)
                }
        if not self.label_names:
            text += " " + gettext("De namen van labels gaan niet mee.")
        elif self.preset == AISettings.Privacy.STRICT:
            text += " " + gettext("Ook bij Streng gaan de namen van labels nu mee.")
        else:
            text += " " + gettext("De namen van labels gaan mee.")
        if "persons" not in self.tasks:
            text += " " + gettext("De lijst van personen gaat niet mee.")
        elif self.preset == AISettings.Privacy.FULL:
            text += " " + gettext("De lijst van personen gaat mee, met hun namen.")
        else:
            text += " " + gettext("De lijst van personen gaat mee, met codes.")
        return text


def more_notice(workspace_id: UUID, workspace_name: str) -> str:
    """What an administrator agrees to for a choice that sends more than now (`sends_more`,
    `switches_on_more`), without naming that choice: the screen does. What is stored but waits
    for a newer notice is named apart. The notice of one given choice is `preview_change`'s.
    With an external service whose consent is in force: the whole external notice for that
    service. Otherwise what each preset sends. Needs the workspace's RLS context."""
    row = AISettings.objects.filter(workspace_id=workspace_id).first()
    return _notice_for_change(row, workspace_name, chosen=None, change="more")


def privacy_notice(workspace_id: UUID, workspace_name: str) -> str:
    """What an administrator agrees to when choosing `full` (`configure_privacy` with
    `acknowledged`): as `more_notice`, with `full` chosen. Needs the workspace's RLS
    context."""
    row = AISettings.objects.filter(workspace_id=workspace_id).first()
    # Never "label names stay": the switch goes on with the new preset.
    chosen = Choice(AISettings.Privacy.FULL, tasks=_privacy_of(row).tasks)
    return _notice_for_change(row, workspace_name, chosen=chosen, change="full")


def _notice_for_change(
    row: AISettings | None, workspace_name: str, *, chosen: Choice | None, change: str
) -> str:
    if row is None or not _sends_with_consent(row):
        # The external notice itself is shown when consent is asked.
        about = chosen.sentence() if chosen is not None else _privacy_of(row).waiting()
        return presets_notice() + (f"{about}\n" if about else "")
    return external_notice(
        workspace_name,
        _stored_target(row),
        chosen=chosen,
        change=change,
        waiting=_privacy_of(row).waiting() if chosen is None else "",
    )


def preview_change(
    *,
    workspace_id: UUID,
    workspace_name: str,
    preset: str = "",
    categories: Iterable[str] = PRIVACY_CATEGORIES,
    label_names: bool | None = None,
    switches: Mapping[str, bool] | None = None,
) -> Preview:
    """What saving a change would ask, without saving it: `configure_privacy` with `preset`,
    `categories` and `label_names`, `configure_tasks` with `switches`, or both. The notice, the
    address and the fingerprint are of the whole choice as it would be stored, all from one
    read. Needs the workspace's RLS context."""
    return _preview_change(
        AISettings.objects.filter(workspace_id=workspace_id).first(),
        workspace_name,
        preset=preset,
        categories=categories,
        label_names=label_names,
        switches=switches or {},
    )


def _preview_change(
    row: AISettings | None,
    workspace_name: str,
    *,
    preset: str,
    categories: Iterable[str],
    label_names: bool | None = None,
    switches: Mapping[str, bool] = MappingProxyType({}),
) -> Preview:
    before = _privacy_of(row)
    chosen = before.chosen()
    changes = dict(switches)
    asks = False
    if preset:
        names = choose_label_names(before, preset, label_names)
        chosen = Choice(preset, _checked_categories(preset, categories), names, before.tasks)
        asks = sends_more(before, preset, chosen.categories, names)
    elif label_names is not None:
        changes[LABELS] = label_names
    chosen = _switched(chosen, changes)
    asks = asks or switches_on_more(before, changes)
    address = _address(row) if row is not None else ""
    if not asks:
        return Preview(needs_consent=False, notice="", address=address)
    full = AISettings.Privacy.FULL
    to_full = chosen.preset == full and before.in_force != full
    return Preview(
        needs_consent=True,
        notice=_notice_for_change(
            row, workspace_name, chosen=chosen, change="full" if to_full else "more"
        ),
        address=address,
        fingerprint=fingerprint(address, chosen),
        choice_only=True,
    )


def _stored_target(row: AISettings) -> Target:
    """The stored external service as a `Target` (supplier by its exact address)."""
    supplier = next(
        (key for key, preset in SUPPLIERS.items() if preset.base_url == row.base_url),
        CUSTOM_SUPPLIER,
    )
    return Target(
        mode=row.mode,
        api=row.api,
        supplier=supplier,
        base_url=row.base_url,
        model=row.model,
        host=_host(row.base_url),
    )


def presets_notice() -> str:
    """What each privacy preset sends along with every letter (B1 Dutch): part of the
    external notice, and what an administrator agrees to before choosing `full`."""
    return gettext(
        "Wat er bij elke brief naar de AI-dienst gaat, hangt af van de privacy-instelling:\n"
        "- Gemaskeerd (standaard): de tekst van de brief. De namen van je personen, "
        "adressen, telefoonnummers, e-mailadressen en nummers (zoals een IBAN of "
        "klantnummer) die Brievie herkent, zijn vervangen door een code, zoals [PERSOON_1] "
        "of [IBAN_1]. Andere namen blijven staan. De afzender, bedragen en de meeste datums "
        "blijven staan. De namen van de labels gaan mee, behalve van labels die op "
        '"Nooit naar AI" staan. Een beheerder kan adressen, telefoonnummers en '
        "e-mailadressen, of nummers ook laten staan. Die gaan dan gewoon mee. Een "
        "telefoonnummer of IBAN kan ook dan nog een code worden: Brievie verbergt liever te "
        "veel dan te weinig.\n"
        "- Streng: zoals Gemaskeerd. Ook een naam na meneer, mevrouw of Geachte wordt een "
        "code, en een afzender die Brievie al kent: [AFZENDER]. Wie de brief krijgt, heet "
        "[ONTVANGER]. De namen van de labels gaan niet mee: de AI stelt dan geen labels "
        "voor. Een beheerder kan ze ook bij Streng laten meegaan. Herkent Brievie in een label "
        "zo'n naam of afzender, dan gaat dat label ook dan niet mee. Brievie herkent niet elke "
        "naam.\n"
        "- Volledig: de hele tekst van de brief. Alleen een BSN dat Brievie herkent, is "
        "vervangen door [BSN]. Ook de namen van de labels gaan mee, behalve van labels die op "
        '"Nooit naar AI" staan.\n'
        "Een beheerder kan bij elke instelling kiezen of de namen van labels meegaan.\n"
        "Met de brief gaat een lijst van personen mee. Daaruit kiest de AI voor wie de brief "
        "is. Op die lijst staan alleen personen uit deze werkruimte van wie Brievie de naam in "
        "de brief herkent. Bij Gemaskeerd en Streng staat er een code. Past een naam bij meer "
        "personen? Dan zet die naam bij Gemaskeerd en Streng niemand op de lijst, en bij "
        "Volledig al die personen. Bij Volledig staat hun naam er, met elke schrijfwijze die in "
        "Brievie staat. Een beheerder kan deze lijst uitzetten. De tekst van de brief verandert "
        "daardoor niet.\n"
        "Bij elke instelling, ook bij Streng, leest de AI-dienst waar de brief over gaat. "
        "Gegevens over gezondheid, geld, schulden of een rechtszaak gaan dus gewoon mee.\n"
        "Een BSN dat Brievie herkent, gaat nooit mee. Gemaskeerd is niet anoniem: Brievie "
        "herkent niet alles. "
        "Een naam die Brievie niet kent, kan blijven staan. En uit de rest van de brief kan "
        "iemand soms toch afleiden over wie hij gaat.\n"
    )


def external_notice(
    workspace_name: str,
    target: Target,
    *,
    chosen: Choice | None = None,
    change: str = "",
    waiting: str = "",
) -> str:
    """What whoever decides must know before letters go to an external AI service
    (version `EXTERNAL_NOTICE_VERSION`). `chosen`: the privacy choice that will apply (by
    default `masked` with everything on). `change`: AI is on already and only another
    privacy choice is agreed to, so the first sentence names that act instead of switching
    AI on: `full`, or `more` for any other choice that sends more. Without `chosen` the screen
    names that choice, and `waiting` (`Privacy.waiting`) is said beside it: only a notice of
    one given choice says that the agreement is for the whole of it.

    The command and the web interface show this same text.
    """
    supplier = SUPPLIERS.get(target.supplier)
    if supplier is None or target.base_url != supplier.base_url:
        # The consent is for this very address, so that is what is shown: behind one
        # host another port or path can lead to another service, also at a preset's host.
        parts = urlsplit(target.base_url)
        service = f"{parts.scheme}://{parts.netloc.rpartition('@')[2]}{parts.path}"
        country = gettext("onbekend. Zoek zelf op in welk land deze dienst staat.")
        where = gettext("- Waar: onbekend. Zoek zelf op waar deze dienst de tekst verwerkt.\n")
        role = gettext(
            "Of deze dienst je tekst alleen voor jou gebruikt (verwerker is), staat in zijn "
            "eigen voorwaarden. Brievie weet dat niet."
        )
        terms = gettext(
            "- Hoe lang deze dienst de tekst bewaart en of hij er zijn AI mee traint, staat "
            "in de voorwaarden van de dienst zelf. Brievie weet dat niet en heeft daar geen "
            "invloed op.\n"
        )
    else:
        service = f"{supplier.name} ({target.host})"
        country = str(supplier.country)
        where = gettext("- De dienst verwerkt de tekst %(where)s.\n") % {
            "where": str(supplier.processing)
        }
        role = gettext(
            "Volgens de voorwaarden van de dienst voor zijn API is hij verwerker. Of dat ook "
            "geldt voor jouw abonnement (bijvoorbeeld een gratis sleutel), staat in die "
            "voorwaarden."
        )
        terms = gettext(
            "- De dienst bewaart de tekst meestal tot ongeveer 30 dagen, om misbruik op te "
            "sporen. Korter of helemaal niet kan alleen met een aparte afspraak met de dienst "
            "(zero data retention). Brievie kan dat niet regelen of controleren.\n"
            "- Of de dienst de tekst gebruikt om zijn AI te trainen, staat in de voorwaarden "
            "van de dienst. Kijk het daar na. Let extra op bij een gratis sleutel: dan mag een "
            "dienst je tekst soms wel gebruiken om te trainen.\n"
            "- Brievie las de voorwaarden van de dienst op %(checked)s. Ze kunnen veranderen; "
            "Brievie heeft daar geen invloed op.\n"
        ) % {"checked": formats.date_format(TERMS_CHECKED_ON, "j F Y")}
    if change == "full":
        opening = gettext("Je kiest Volledig voor werkruimte %(workspace)s. Lees dit eerst.")
    elif change:
        opening = gettext(
            "Je laat meer meesturen naar de AI-dienst voor werkruimte %(workspace)s. "
            "Lees dit eerst."
        )
    else:
        opening = gettext("Je zet AI aan voor werkruimte %(workspace)s. Lees dit eerst.")
    opening %= {"workspace": workspace_name}
    choice = (
        gettext("Wat je nu kiest, geldt zodra je akkoord geeft.")
        if change == "more" and chosen is None
        else (chosen or Choice()).sentence()
    )
    if waiting:
        choice += " " + waiting
    if change and chosen is not None:
        choice += " " + gettext("Je akkoord geldt voor deze hele keuze.")
    return gettext(
        "%(opening)s\n"
        "\n"
        "Een AI-dienst leest je brieven voor Brievie. %(role)s\n"
        "\n"
        "%(presets)s"
        "%(choice)s Een beheerder kan dit later veranderen. Wie later meer laat meesturen "
        "dan nu, geeft daar eerst apart akkoord voor.\n"
        "\n"
        "Dit gaat er nooit naartoe:\n"
        "- De foto's of scans van de pagina's.\n"
        "- Je regels en de interne nummers van brieven, labels en personen.\n"
        '- Privébrieven, brieven die op "Niet naar AI" staan, en brieven met een label op '
        '"Nooit naar AI", als het label er al op staat of een regel het geeft voordat de AI '
        "de brief leest.\n"
        "\n"
        "Hier gaat het naartoe:\n"
        "- Dienst: %(service)s, model %(model)s\n"
        "- Land: %(country)s\n"
        "%(where)s"
        "\n"
        "Let op:\n"
        "%(terms)s"
        "- Jij beslist dit voor iedereen van wie post in deze werkruimte staat. Vertel "
        "het hun.\n"
        "- Brievie legt vast dat je akkoord bent, en wanneer. Elk lid van de werkruimte "
        "kan zien dat AI aan staat.\n"
        "- Je kunt AI altijd weer uitzetten. Wat al verstuurd is, haal je daarmee niet "
        "terug.\n"
        "- Kies je later een ander adres voor de AI-dienst? Dan vraagt Brievie opnieuw om "
        "akkoord. Een ander model bij dezelfde dienst valt onder dit akkoord.\n"
    ) % {
        "opening": opening,
        "role": role,
        "presets": presets_notice(),
        "choice": choice,
        "service": service,
        "model": target.model,
        "country": country,
        "where": where,
        "terms": terms,
    }


def _host(url: str) -> str:
    try:
        return urlsplit(url).hostname or ""
    except ValueError:
        return ""


def ai_mode(workspace_id: UUID) -> str:
    """The workspace's AI mode; `off` when it has no settings. Needs its RLS context."""
    mode = AISettings.objects.filter(workspace_id=workspace_id).values_list("mode", flat=True)
    return str(mode.first() or AISettings.Mode.OFF)


# The modes in which a letter may go to a service. Any other stored value sends nothing.
_SENDING_MODES = frozenset({AISettings.Mode.EXTERNAL.value, AISettings.Mode.LOCAL.value})


@dataclass(frozen=True)
class Service:
    """The stored service a provider is made from. The sealed key is another one after every
    save of a key, so two equal services mean the same address, model and key."""

    mode: str
    api: str
    base_url: str
    model: str
    key_sealed: bytes = field(repr=False)


def _service_of(row: AISettings | None) -> Service | None:
    if row is None:
        return None
    return Service(row.mode, row.api, row.base_url, row.model, bytes(row.api_key_sealed or b""))


def stored_service(workspace_id: UUID) -> Service | None:
    """The service as stored now; None without a settings row. Needs the workspace's RLS
    context."""
    return _service_of(AISettings.objects.filter(workspace_id=workspace_id).first())


@dataclass(frozen=True)
class SendState:
    """What the stored settings say about sending a letter to `provider` right now."""

    # The service is not on the own network.
    outside: bool
    # The external notice the consent in force was given under; 0 for a local service.
    notice_version: int
    # What `applied` makes of the stored choices: the privacy preset in force
    # (`AISettings.Privacy`) and what it masks, the tasks to ask for, and what goes along
    # readable.
    preset: str
    policy: MaskPolicy
    tasks: frozenset[str]
    shared: tuple[str, ...]
    # The service these settings are of.
    service: Service | None = None


def send_state(workspace_id: UUID, provider: LLMProvider) -> SendState | None:
    """Whether a letter may go to `provider` (the workspace's, from `provider_for`) now:
    None when the stored settings say AI is off or paused, hold a mode nobody knows, or name
    an external address without consent in force, or when the workspace moved to another mode
    or address since the provider was made: its consent is not for `provider`. Inside the own
    network only when both the provider and the stored mode say `local`; a state nobody
    expects (no settings row) must never let a private letter out. What is asked and masked
    is what `applied` says. Needs the workspace's RLS context."""
    settings = AISettings.objects.filter(workspace_id=workspace_id).first()
    if settings is None:
        return _send_state(None, outside=True, notice_version=0)
    if settings.paused or settings.mode not in _SENDING_MODES:
        return None
    # A provider made by `provider_for` says its address.
    address: object = getattr(provider, "base_url", settings.base_url)
    is_local = provider.name == LOCAL_PROVIDER_NAME
    if address != settings.base_url or is_local != (settings.mode == AISettings.Mode.LOCAL):
        return None
    if settings.mode == AISettings.Mode.EXTERNAL:
        if settings.consented_base_url != settings.base_url:
            return None
        return _send_state(settings, outside=True, notice_version=settings.external_notice_version)
    return _send_state(settings, outside=False, notice_version=0)


def _send_state(row: AISettings | None, *, outside: bool, notice_version: int) -> SendState:
    now = applied(row)
    return SendState(
        outside=outside,
        notice_version=notice_version,
        preset=now.preset,
        policy=now.policy,
        tasks=now.tasks,
        shared=now.shared,
        service=_service_of(row),
    )


def provider_for(workspace_id: UUID) -> LLMProvider | None:
    """The provider for the workspace, or `None` when its AI is off or paused. A pause comes
    before every check: a letter that is not sent must not fail on a key that does not open."""
    settings = AISettings.objects.filter(workspace_id=workspace_id).first()
    if settings is None or settings.mode == AISettings.Mode.OFF or settings.paused:
        return None
    if settings.mode not in _SENDING_MODES:
        # A row changed behind our back: which rules hold for it is not known.
        raise PermanentError("ai_not_configured")
    if settings.mode == AISettings.Mode.LOCAL and not is_on_own_network(settings.base_url):
        # Checked again here: a row changed behind our back must not send text outside.
        raise PermanentError("ai_not_configured")
    if settings.mode == AISettings.Mode.LOCAL and is_cloud_model(settings.model):
        # Also a workspace that chose such a model before 0.10.1.
        raise PermanentError("ai_not_configured")
    if settings.mode == AISettings.Mode.EXTERNAL and (
        settings.consented_base_url != settings.base_url
    ):
        # No letter leaves the server for a service nobody agreed to: a workspace set
        # to external before consent was recorded, or a row changed behind our back.
        raise PermanentError("ai_not_configured")
    api_key = None
    if settings.api_key_sealed is not None:
        # Opens only for the address it was stored for: never sent anywhere else.
        api_key = _open_key(workspace_id, bytes(settings.api_key_sealed), settings.base_url)
        if api_key is None:
            raise PermanentError("ai_not_configured")
    provider: LLMProvider
    if settings.mode == AISettings.Mode.LOCAL:
        if settings.api != AISettings.Api.OPENAI:
            # `resolve` never stores this: only the pinned client may be used here.
            raise PermanentError("ai_not_configured")
        local = OpenAICompatibleProvider(
            base_url=settings.base_url,
            api_key=api_key,
            model=settings.model,
            # Where the name leads is judged at every request, not here.
            transport=OwnNetworkTransport(call_seconds=TOTAL_SECONDS, read_seconds=READ_SECONDS),
        )
        # Stored on every proposal, which every member reads: the address on the own
        # network is nobody's business (as in `status`).
        local.name = LOCAL_PROVIDER_NAME
        return local
    if settings.api == AISettings.Api.ANTHROPIC:
        provider = AnthropicProvider(
            base_url=settings.base_url, api_key=api_key, model=settings.model
        )
    else:
        provider = OpenAICompatibleProvider(
            base_url=settings.base_url, api_key=api_key, model=settings.model
        )
    return provider


def _check_address(url: str) -> None:
    """Refuse an address that would not fit its column or is not a host name at all.

    The host becomes the provider name on every proposal: a value that cannot be
    stored would fail every document later instead of here.
    """
    if len(url) > (AISettings._meta.get_field("base_url").max_length or 0):
        raise AiSettingsError("address_invalid", "The address of the AI service is too long.")
    try:
        host = urlsplit(url).hostname or ""
    except ValueError:
        raise AiSettingsError(
            "address_invalid", "The address of the AI service is not valid."
        ) from None
    if host.startswith("[") or _is_ip_literal(host):
        return
    labels = host.rstrip(".").split(".")
    if len(host) > _MAX_HOST or not all(_HOST_LABEL.fullmatch(label) for label in labels):
        raise AiSettingsError("address_invalid", "The host name of the AI service is not valid.")


def _is_non_public_ip(host: str) -> bool:
    """A literal IP address that is not a public one (loopback, private, link-local,
    reserved, shared, unspecified or multicast). A host written as numbers in another form
    that the resolver reads as an IPv4 address (`2130706433`, `0x7f000001`, `0177.0.0.1`,
    `127.1`) is judged as that address, and one that reads as no address at all is not
    public either (security review of 0.9.0, K6; as `apps.common.outbound` does). A host name
    is not judged here."""
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        labels = host.rstrip(".").split(".")
        if not all(_NUMERIC_HOST.fullmatch(label) for label in labels):
            return False
        try:
            address = ipaddress.IPv4Address(socket.inet_aton(host.rstrip(".")))
        except OSError:
            return True
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return not address.is_global or address.is_multicast


def _is_ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def is_cloud_model(model: str) -> bool:
    """Whether `model` is an Ollama model that runs on Ollama's own servers: its tag is
    `cloud` or ends in `-cloud` (`glm-4.6:cloud`, `gpt-oss:120b-cloud`). An Ollama on the own
    network passes the text of such a model on to the internet, so it is no local AI. A name
    is all Brievie sees here: a copy of such a model under another name is not recognised."""
    _name, colon, tag = model.strip().lower().rpartition(":")
    return bool(colon) and (tag == "cloud" or tag.endswith("-cloud"))


def is_on_own_network(url: str) -> bool:
    """Whether `url` names a host that cannot be on the public internet.

    A Compose service name (no dot), `localhost`, a `.local` name, or a literal
    loopback or private address. Other names are refused: they could resolve
    anywhere. Where an accepted name really leads is judged at every request
    (`apps.pipeline.own_network`).
    """
    parts = urlsplit(url)
    host = parts.hostname
    if parts.scheme not in ("http", "https") or not host:
        return False
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        # Python only knows dotted IPv4, but the resolver httpx uses also reads
        # `http://134744072` (8.8.8.8) or `http://0x7f000001` as an address. Such a
        # host has no dot, so it would pass as a Compose service name and send the
        # letters to any public address. Numeric hosts are therefore never names.
        # (Other short forms such as `127.1` contain a dot and are refused below.)
        if _NUMERIC_HOST.fullmatch(host):
            return False
        return "." not in host or host == "localhost" or host.endswith(".local")
    if isinstance(address, ipaddress.IPv6Address):
        # Addresses that carry a public IPv4 address inside count as private to Python.
        if address.sixtofour is not None or address.teredo is not None:
            return False
        address = address.ipv4_mapped or address
    # Link-local is where a cloud keeps its metadata service, never an AI service.
    if address.is_link_local:
        return False
    return address.is_loopback or address.is_private
