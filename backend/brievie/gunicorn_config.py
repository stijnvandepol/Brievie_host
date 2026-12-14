"""gunicorn's settings module (`gunicorn --config python:brievie.gunicorn_config`).

The master is made not dumpable before it forks its workers (`on_starting`); the
workers inherit it. The command line in `deploy/Dockerfile` holds the other settings.

The control socket (`gunicornc`, gunicorn 25.1+) is off: Brievie does not use it, its default
place is under the api's home (`/nonexistent` on a read-only root, "Control server error:
[Errno 30]"), and a socket in the api's directory would be open to Caddy's group (one
container spec S 11)."""

from apps.common.hardening import forbid_inspection

control_socket_disable = True


def on_starting(server: object) -> None:
    forbid_inspection()
