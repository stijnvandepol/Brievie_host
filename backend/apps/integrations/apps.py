from django.apps import AppConfig


class IntegrationsConfig(AppConfig):
    """Brievie calling out: integrations, the consent per address and the deliveries
    (export-integration spec S 5, S 7)."""

    name = "apps.integrations"
    label = "integrations"

    def ready(self) -> None:
        # The kinds' senders, in every process: courier sends, the api only offers the kinds
        # that have one (`services.sendable_kinds`).
        from apps.integrations import deliveries, paperless, webhook
        from apps.integrations.models import Integration

        deliveries.SENDERS.setdefault(Integration.Kind.WEBHOOK, webhook.send)
        deliveries.SENDERS.setdefault(Integration.Kind.PAPERLESS, paperless.send)
        deliveries.AFTER_SENT.setdefault(Integration.Kind.PAPERLESS, paperless.after_sent)
