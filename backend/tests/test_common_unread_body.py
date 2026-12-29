"""The routes that Caddy passes on before the whole body is in (deploy/Caddyfile: the uploads
and `confirmDocument`): somebody without a session or a device token is refused before a byte
of the body is read. Else a few slow clients without an account would hold every request."""

import io
import uuid

import pytest
from django.test import Client, RequestFactory

DOCUMENTS = f"/api/v1/workspaces/{uuid.uuid4()}/documents"
FORM = "multipart/form-data; boundary=x"


class NeverRead(io.RawIOBase):
    def readable(self) -> bool:
        return True

    def read(self, size: int | None = -1) -> bytes:
        raise AssertionError("the body was read")

    def readline(self, size: int | None = -1) -> bytes:
        raise AssertionError("the body was read")


@pytest.mark.parametrize("authorization", ["", "Bearer junk"])
@pytest.mark.parametrize(
    ("path", "kind"),
    [
        (f"{DOCUMENTS}/{uuid.uuid4()}/confirm", "application/json"),
        (DOCUMENTS, FORM),
        (f"{DOCUMENTS}/files", FORM),
    ],
)
@pytest.mark.django_db
def test_a_stranger_is_refused_before_the_body_is_read(
    path: str, kind: str, authorization: str
) -> None:
    environ = RequestFactory().post(path, b"x" * 2000, content_type=kind).environ
    environ["wsgi.input"] = NeverRead()
    if authorization:
        environ["HTTP_AUTHORIZATION"] = authorization

    # Not `WSGIHandler` itself: its `request_started` signal closes the connection that holds the
    # test's transaction (`close_old_connections`), and looking up the token then answers 500.
    # The test client sends the same environ through the same middleware without that signal.
    response = Client(enforce_csrf_checks=True).request(**environ)

    assert response.status_code == 401
    assert response.json()["code"] == "not_authenticated"
