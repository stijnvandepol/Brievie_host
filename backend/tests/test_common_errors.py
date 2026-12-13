import logging
import re

import pytest
from django.test import Client

from apps.workspaces.models import Workspace

pytestmark = pytest.mark.urls("tests.error_api")


def assert_error(r_json: object, code: str) -> None:
    assert isinstance(r_json, dict)
    assert set(r_json) == {"code", "message"}
    assert r_json["code"] == code
    assert r_json["message"]


def test_api_error_renders_its_status_code_and_message(client: Client) -> None:
    r = client.get("/api/conflict")
    assert r.status_code == 409
    assert r.json() == {"code": "already_set_up", "message": "Brievie is al ingesteld."}


def test_validation_error_is_422_with_error_shape(client: Client) -> None:
    r = client.get("/api/number?n=abc")
    assert r.status_code == 422
    assert_error(r.json(), "validation_error")


def test_http404_inside_an_endpoint_uses_error_shape(client: Client) -> None:
    r = client.get("/api/missing")
    assert r.status_code == 404
    assert_error(r.json(), "not_found")


def test_authentication_error_is_401_not_authenticated(client: Client) -> None:
    r = client.get("/api/unauthenticated")
    assert r.status_code == 401
    assert_error(r.json(), "not_authenticated")


def test_session_interrupted_is_401_not_authenticated(client: Client) -> None:
    # The session was ended (another tab, "end this session") while this request ran.
    r = client.get("/api/session-interrupted")

    assert r.status_code == 401
    assert r.json()["code"] == "not_authenticated"


def test_authorization_error_is_403_forbidden(client: Client) -> None:
    r = client.get("/api/forbidden")
    assert r.status_code == 403
    assert_error(r.json(), "forbidden")


def test_throttled_is_429_too_many_attempts_with_retry_after(client: Client) -> None:
    r = client.get("/api/throttled")
    assert r.status_code == 429
    assert_error(r.json(), "too_many_attempts")
    assert r.headers["Retry-After"] == "30"


def test_other_http_errors_keep_their_status_with_error_shape(client: Client) -> None:
    r = client.get("/api/teapot")
    assert r.status_code == 418
    assert_error(r.json(), "error")


def test_wrong_method_is_405_method_not_allowed(client: Client) -> None:
    r = client.delete("/api/conflict")
    assert r.status_code == 405
    assert_error(r.json(), "method_not_allowed")
    assert r.headers["Allow"] == "GET"


@pytest.mark.urls("brievie.urls")
def test_wrong_method_on_the_real_api_is_405_with_error_shape(client: Client) -> None:
    r = client.post("/api/v1/health", content_type="application/json")
    assert r.status_code == 405
    assert_error(r.json(), "method_not_allowed")


def test_unhandled_exception_is_500_internal_error_and_rolls_back(
    client: Client, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.ERROR):
        r = client.post(
            "/api/crash", data={"secret": "geheim-123"}, content_type="application/json"
        )
    assert r.status_code == 500
    assert_error(r.json(), "internal_error")
    assert Workspace.objects.count() == 0
    assert "geheim-123" not in caplog.text


def _unhandled_records(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    # Django's own `django.request` line for a 500 names only the path.
    return [
        r for r in caplog.records if r.levelno >= logging.ERROR and r.name == "apps.common.errors"
    ]


def test_an_unexpected_error_is_logged_by_type_and_reference_only(
    client: Client, caplog: pytest.LogCaptureFixture
) -> None:
    """Audit, architecture #4: an exception's message may quote a letter, and a database
    error's DETAIL the values of a row. The log line names the type, where it happened
    (file, line, function) and a reference; never the message, never a traceback with it."""
    with caplog.at_level(logging.ERROR):
        r = client.get("/api/crash-with-detail")
    assert r.status_code == 500
    assert_error(r.json(), "internal_error")
    [record] = _unhandled_records(caplog)
    assert record.exc_info is None
    assert record.exc_text is None
    text = caplog.text
    assert "IntegrityError" in text
    assert "error_api.py" in text
    assert "crash_with_detail" in text
    assert "jan@example.nl" not in text
    assert "Belastingdienst" not in text
    assert "DETAIL" not in text
    reference = r["X-Brievie-Error-Ref"]
    assert re.fullmatch(r"[0-9a-f]{12}", reference)
    assert reference in text


def test_every_unexpected_error_gets_its_own_reference(client: Client) -> None:
    first = client.get("/api/crash-with-detail")["X-Brievie-Error-Ref"]
    second = client.get("/api/crash-with-detail")["X-Brievie-Error-Ref"]
    assert first != second


def test_a_lock_wait_past_lock_timeout_is_409_try_again(client: Client) -> None:
    """`lock_timeout` (settings, audit architecture #3) ends a wait for a lock that another
    change holds: like a deadlock, trying again works."""
    r = client.get("/api/lock-timeout")
    assert r.status_code == 409
    assert r.json()["code"] == "try_again"
    assert Workspace.objects.count() == 0


def test_a_statement_past_statement_timeout_is_500_by_type(
    client: Client, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.ERROR):
        r = client.get("/api/statement-timeout")
    assert r.status_code == 500
    assert_error(r.json(), "internal_error")
    assert "QueryCanceled" in caplog.text
    assert "canceling statement" not in caplog.text
    assert Workspace.objects.count() == 0


def test_an_error_in_a_view_outside_the_request_transaction_still_answers_json(
    client: Client,
) -> None:
    """A view taken out of ATOMIC_REQUESTS has no request transaction to roll back; the
    handler must not mark one (Django refuses that outside an atomic block, and inside a
    test it would poison the test's own transaction)."""
    r = client.get("/api/crash-non-atomic")
    assert r.status_code == 500
    assert_error(r.json(), "internal_error")
    assert Workspace.objects.count() == 1


@pytest.mark.parametrize("url", ["/api/deadlock", "/api/serialization"])
def test_deadlock_or_serialization_failure_is_409_try_again_and_rolls_back(
    client: Client, url: str
) -> None:
    r = client.get(url)
    assert r.status_code == 409
    assert r.json() == {
        "code": "try_again",
        "message": "Dit lukte niet door een andere wijziging. Probeer het opnieuw.",
    }
    assert Workspace.objects.count() == 0


def test_other_operational_error_is_500_and_rolls_back(client: Client) -> None:
    r = client.get("/api/database-down")
    assert r.status_code == 500
    assert_error(r.json(), "internal_error")
    assert Workspace.objects.count() == 0


def assert_no_error_logs(caplog: pytest.LogCaptureFixture) -> None:
    assert [r for r in caplog.records if r.levelno >= logging.ERROR] == []


@pytest.mark.parametrize("url", ["/api/suspicious", "/api/bad-request"])
def test_suspicious_operation_is_400_bad_request_without_error_log(
    client: Client, caplog: pytest.LogCaptureFixture, url: str
) -> None:
    with caplog.at_level(logging.DEBUG):
        r = client.get(url)
    assert r.status_code == 400
    assert_error(r.json(), "bad_request")
    assert_no_error_logs(caplog)


def test_request_data_too_big_is_413_without_error_log(
    client: Client, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG):
        r = client.get("/api/too-big")
    assert r.status_code == 413
    assert_error(r.json(), "payload_too_large")
    assert_no_error_logs(caplog)


def test_permission_denied_is_403_forbidden_without_error_log(
    client: Client, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG):
        r = client.get("/api/permission-denied")
    assert r.status_code == 403
    assert_error(r.json(), "forbidden")
    assert_no_error_logs(caplog)


def test_model_validation_error_is_422_with_its_first_message(
    client: Client, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG):
        r = client.get("/api/model-validation")
    assert r.status_code == 422
    assert r.json() == {"code": "validation_error", "message": "Een map heeft een naam nodig."}
    assert_no_error_logs(caplog)
