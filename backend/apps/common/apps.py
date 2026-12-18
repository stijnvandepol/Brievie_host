from django.apps import AppConfig


class CommonConfig(AppConfig):
    name = "apps.common"
    label = "common"

    def ready(self) -> None:
        from apps.common import checks  # noqa: F401  (registers the system checks)
        from apps.common.log_language import activate_marked

        activate_marked()
