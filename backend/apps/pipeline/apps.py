import os

from django.apps import AppConfig


class PipelineConfig(AppConfig):
    name = "apps.pipeline"
    label = "pipeline"

    def ready(self) -> None:
        # Only the worker's run script switches it on (apps.common.heartbeat).
        from apps.common import heartbeat

        heartbeat.start_if_enabled(os.environ)
