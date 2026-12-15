"""Every API operation answers 401 without credentials, unless it is on a reviewed list.

The operations come from the OpenAPI schema, so a new endpoint is checked the day it is
added: one that forgets its auth (or says `auth=None` by mistake) fails here before any
per-endpoint test exists. The operations that take only the web session (CLAUDE.md:
settings of the AI, people, members, devices of others, the log, exports) must also
refuse a paired device's token.
"""

import json
import uuid
from typing import Final

import pytest
from django.test import Client

from apps.common.management.commands import export_openapi
from apps.devices.services import create_pairing_code, pair_device
from tests.factories import UserFactory

_HTTP_METHODS: Final = {"get", "put", "post", "delete", "patch"}

# The operations that need no credentials, reviewed one by one. Adding to this list is a
# decision about what an unknown caller may do: say why in the pull request.
ANONYMOUS_OPERATIONS: Final = frozenset(
    {
        "acceptInvitation",  # the invitation's own token
        "completePasswordReset",  # the reset link's own token
        "createPairingChallenge",  # the first step of pairing with proof
        "getCaCertificate",  # the public certificate of the server
        "getHealth",  # up and the database answers
        "getInvitation",  # looks the invitation's token up
        "getSetupStatus",  # whether the server still needs its set-up
        "login",  # the password and, with a factor, the code follow
        "pairDevice",  # the pairing code
        "pairDeviceWithProof",  # the pairing proof
        "setupServer",  # the install code
        "verifySignInCode",  # the second step of a sign-in
    }
)


def _operations() -> dict[str, tuple[str, str, dict[str, object]]]:
    """operationId -> (method, path with its parameters filled in, operation)."""
    schema = json.loads(export_openapi.render_schema())
    found: dict[str, tuple[str, str, dict[str, object]]] = {}
    for path, item in schema["paths"].items():
        for method, operation in item.items():
            if method not in _HTTP_METHODS:
                continue
            url = path
            for parameter in operation.get("parameters", []):
                if parameter["in"] != "path":
                    continue
                kind = parameter["schema"]
                value = "0" if kind.get("type") == "integer" else str(uuid.uuid4())
                url = url.replace("{" + parameter["name"] + "}", value)
            assert "{" not in url, url
            found[str(operation["operationId"])] = (method, url, operation)
    return found


OPERATIONS: Final = _operations()


def _without_auth(operation: dict[str, object]) -> bool:
    return not operation.get("security")


def _only_session(operation: dict[str, object]) -> bool:
    return operation.get("security") == [{"SessionAuth": []}]


def _call(client: Client, method: str, url: str, **headers: str) -> int:
    # No body at all: the content-type check of the API runs before the authentication.
    return client.generic(method.upper(), url, headers=headers or None).status_code


def test_the_anonymous_operations_are_exactly_the_reviewed_list() -> None:
    open_operations = {name for name, (_m, _u, op) in OPERATIONS.items() if _without_auth(op)}

    assert open_operations == ANONYMOUS_OPERATIONS


@pytest.mark.parametrize(
    "operation_id",
    sorted(name for name, (_m, _u, op) in OPERATIONS.items() if not _without_auth(op)),
)
def test_an_operation_without_credentials_answers_401(operation_id: str) -> None:
    method, url, _operation = OPERATIONS[operation_id]

    assert _call(Client(), method, url) == 401


@pytest.mark.parametrize(
    "operation_id",
    sorted(name for name, (_m, _u, op) in OPERATIONS.items() if _only_session(op)),
)
def test_a_session_only_operation_refuses_a_device_token(operation_id: str) -> None:
    method, url, _operation = OPERATIONS[operation_id]
    user = UserFactory.create()
    _, code = create_pairing_code(user)
    _device, token = pair_device(code=code, device_name="iPhone")
    # The token is good: a device may read who it is.
    assert (
        Client().get("/api/v1/me", headers={"Authorization": f"Bearer {token}"}).status_code == 200
    )

    assert _call(Client(), method, url, Authorization=f"Bearer {token}") == 401
