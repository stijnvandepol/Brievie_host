"""Paperless-ngx's API as Brievie calls it (export-integration spec S 7.2): the paths, the
token header, names found and made, the body of `post_document`, the task's states. Pure:
a fake caller answers as the CI proof `paperless-proof` recorded."""

import json
from datetime import date

import pytest

from apps.common import outbound
from apps.integrations import paperless_api
from apps.integrations.paperless_api import Client, Found, Letter
from tests.paperless_support import TASK_ID, FakePaperless

TOKEN = "0123456789abcdef0123456789abcdef01234567"


@pytest.fixture(autouse=True)
def _database() -> None:
    """Overrides the suite's database fixture: these tests are pure."""


@pytest.fixture(scope="session", autouse=True)
def _test_role_is_subject_to_rls() -> None:
    """Overrides the suite's session check: no database is used here."""


def client(fake: FakePaperless, address: str = "https://paperless.thuis.lan/") -> Client:
    return Client(address=address, token=TOKEN, caller=fake)


def letter(**changes: object) -> Letter:
    values: dict[str, object] = {
        "data": b"%PDF-1.4 brief",
        "content_type": "application/pdf",
        "file_name": "brievie-1.pdf",
        "title": "Gemeente \u2013 9 december 2026",
        "created": date(2026, 12, 9),
        "correspondent": 4,
        "document_type": 5,
        "tags": [6, 7],
    }
    values.update(changes)
    return Letter(**values)  # type: ignore[arg-type]


def test_every_call_carries_the_token_and_a_trailing_slash() -> None:
    fake = FakePaperless()
    paperless_api.find(client(fake), "tags", "Belasting")
    paperless_api.check(client(fake))
    for seen in fake.calls:
        assert seen.headers["Authorization"] == f"Token {TOKEN}"
        assert seen.path.endswith("/")


def test_an_address_with_a_path_keeps_it() -> None:
    fake = FakePaperless()
    paperless_api.find(client(fake, "https://nas.thuis.lan/paperless"), "tags", "x")
    assert fake.calls[0].path == "/paperless/api/tags/"


def test_the_token_is_not_in_the_clients_repr() -> None:
    assert TOKEN not in repr(client(FakePaperless()))


def test_the_test_reads_a_list_and_maps_a_wrong_token() -> None:
    fake = FakePaperless()
    assert paperless_api.check(client(fake)) == ""
    assert fake.calls[0].path == "/api/tags/"
    fake.refuse["/api/tags/"] = 401
    assert paperless_api.check(client(fake)) == outbound.UNAUTHORIZED
    fake.refuse["/api/tags/"] = 403
    assert paperless_api.check(client(fake)) == paperless_api.FORBIDDEN


def test_a_name_is_found_case_insensitively_and_checked_here_too() -> None:
    fake = FakePaperless()
    fake.names["correspondents"]["Gemeente Utrecht"] = 9
    assert paperless_api.find(client(fake), "correspondents", "gemeente utrecht") == Found(9)
    assert fake.calls[0].query == {"name__iexact": ["gemeente utrecht"]}


def test_a_filter_paperless_ignores_never_picks_another_name() -> None:
    fake = FakePaperless()

    def everything(method: str, url: str, **_kwargs: object) -> outbound.Answer:
        rows = [{"id": 1, "name": "Gemeente"}, {"id": 2, "name": "Gemeente Utrecht B.V."}]
        return outbound.Answer("", 200, json.dumps({"count": 2, "results": rows}).encode())

    found = paperless_api.find(Client("https://p.lan/", TOKEN, caller=everything), "tags", "x")
    assert found == Found()
    assert fake.calls == []


def test_a_missing_name_is_made_without_automatic_matching() -> None:
    fake = FakePaperless()
    found = paperless_api.find_or_create(client(fake), "tags", "Belasting")
    assert found.id is not None
    made = [c for c in fake.calls if c.method == "POST"]
    assert json.loads(made[0].body) == {"name": "Belasting", "matching_algorithm": 0}


def test_a_name_made_meanwhile_is_found_on_the_second_look() -> None:
    fake = FakePaperless()

    def other_call_made_it(method: str, url: str, **kwargs: object) -> outbound.Answer:
        if method == "POST":
            # Another call made it between the look and the create: Paperless answers 400.
            fake.names["tags"]["belasting"] = 55
            return outbound.Answer(outbound.REJECTED, 400)
        return fake(method, url, **kwargs)  # type: ignore[arg-type]

    found = paperless_api.find_or_create(
        Client("https://p.lan/", TOKEN, caller=other_call_made_it), "tags", "Belasting"
    )
    assert found == Found(55)


def test_a_create_refused_for_rights_is_paperless_forbidden() -> None:
    fake = FakePaperless()

    def refuse_post(method: str, url: str, **kwargs: object) -> outbound.Answer:
        if method == "POST":
            return outbound.Answer(outbound.FORBIDDEN, 403)
        return fake(method, url, **kwargs)  # type: ignore[arg-type]

    found = paperless_api.find_or_create(
        Client("https://p.lan/", TOKEN, caller=refuse_post), "tags", "Belasting"
    )
    assert found == Found(code=paperless_api.FORBIDDEN)


def test_names_and_titles_lose_quotes_line_breaks_and_length() -> None:
    assert paperless_api.clean('A "B"\r\nC\\D', 100) == "A B C D"
    assert len(paperless_api.clean("x" * 300, 128)) == 128
    assert paperless_api.clean(" \n ", 10) == ""


def test_the_post_body_has_the_fields_and_the_file() -> None:
    fake = FakePaperless()
    task = paperless_api.post_document(client(fake), letter(), boundary="brievie-" + "a" * 32)
    assert task == TASK_ID
    seen = fake.posted()[0]
    assert seen.headers["Content-Type"] == f"multipart/form-data; boundary=brievie-{'a' * 32}"
    body = seen.body.decode("latin-1")
    for name, value in (
        ("title", "Gemeente \u2013 9 december 2026".encode().decode("latin-1")),
        ("created", "2026-12-09"),
        ("correspondent", "4"),
        ("document_type", "5"),
    ):
        assert f'name="{name}"\r\n\r\n{value}\r\n' in body
    assert body.count('name="tags"') == 2
    assert 'name="document"; filename="brievie-1.pdf"' in body
    assert body.endswith(f"\r\n--brievie-{'a' * 32}--\r\n")


def test_a_letter_without_sender_type_or_date_leaves_those_fields_out() -> None:
    fake = FakePaperless()
    paperless_api.post_document(
        client(fake),
        letter(created=None, correspondent=None, document_type=None, tags=[]),
        boundary="brievie-" + "b" * 32,
    )
    body = fake.posted()[0].body
    for name in (b"created", b"correspondent", b"document_type", b"tags"):
        assert b'name="' + name + b'"' not in body


@pytest.mark.parametrize("answer", [{"task_id": TASK_ID}, "not-a-task", 12, None])
def test_an_answer_that_is_not_a_task_id_is_unexpected(answer: object) -> None:
    fake = FakePaperless(task_answer=answer)
    found = paperless_api.post_document(client(fake), letter(), boundary="brievie-" + "c" * 32)
    assert found == Found(code=paperless_api.UNEXPECTED)


def test_a_cut_off_answer_is_never_parsed() -> None:
    def cut(method: str, url: str, **_kwargs: object) -> outbound.Answer:
        return outbound.Answer("", 200, json.dumps(TASK_ID).encode(), truncated=True)

    found = paperless_api.post_document(
        Client("https://p.lan/", TOKEN, caller=cut), letter(), boundary="brievie-" + "d" * 32
    )
    assert found == Found(code=paperless_api.UNEXPECTED)


def test_a_refused_upload_keeps_the_guards_code() -> None:
    fake = FakePaperless(refuse={"/post_document/": 413})
    found = paperless_api.post_document(client(fake), letter(), boundary="brievie-" + "e" * 32)
    assert found == Found(code=outbound.TOO_LARGE)


def task(rows: object) -> paperless_api.TaskState:
    def answer(method: str, url: str, **_kwargs: object) -> outbound.Answer:
        return outbound.Answer("", 200, json.dumps(rows).encode())

    return paperless_api.task_state(Client("https://p.lan/", TOKEN, caller=answer), TASK_ID)


def row(status: str, **more: object) -> dict[str, object]:
    return {"task_id": TASK_ID, "status": status, **more}


def page(*rows: dict[str, object]) -> dict[str, object]:
    return {"count": len(rows), "next": None, "previous": None, "results": list(rows)}


def test_the_task_states_of_api_version_10() -> None:
    done = task(page(row("success", result_data={"document_id": 42})))
    assert done == paperless_api.TaskState(done=True, document_id=42)
    assert task(page(row("success", related_document_ids=[7]))).document_id == 7
    assert task(page(row("started"))) == paperless_api.TaskState()
    assert task(page(row("pending"))) == paperless_api.TaskState()
    assert task(page()) == paperless_api.TaskState()
    failed = task(page(row("failure", result_data=None)))
    assert failed == paperless_api.TaskState(failed=True, code=paperless_api.CONSUME_FAILED)
    # A success without a document is no success.
    assert task(page(row("success", result_data={}))).code == paperless_api.CONSUME_FAILED
    # Another task's row is not this one's.
    other: dict[str, object] = {
        "task_id": "f" * 8 + "-0000-0000-0000-" + "0" * 12,
        "status": "success",
    }
    assert task(page(other)) == paperless_api.TaskState()
    # M3 (review of PR #131): a row without a task id is no answer about this task.
    nameless: dict[str, object] = {"status": "success", "result_data": {"document_id": 9}}
    assert task(page(nameless)) == paperless_api.TaskState()
    # A bare list (API version 9) is not what Brievie asked for.
    assert task([row("SUCCESS", related_document=1)]).code == paperless_api.UNEXPECTED


def test_the_version_is_pinned_in_every_call() -> None:
    fake = FakePaperless()
    paperless_api.check(client(fake))
    assert fake.calls[0].headers["Accept"] == "application/json; version=10"


def test_a_checksum_finds_a_document_paperless_holds() -> None:
    fake = FakePaperless(checksums={"0" * 64: 12})
    assert paperless_api.find_document(client(fake), "0" * 64) == Found(12)
    assert paperless_api.find_document(client(fake), "1" * 64) == Found()


def test_a_filter_paperless_ignores_finds_nothing() -> None:
    """Were `checksum__iexact` ignored, every document would come back: the metadata says no."""
    fake = FakePaperless(checksums={"2" * 64: 5}, ignore_checksum_filter=True)
    assert paperless_api.find_document(client(fake), "3" * 64) == Found()
    assert fake.calls[-1].path.endswith("/api/documents/5/metadata/")


def test_only_well_formed_ids_reach_a_url() -> None:
    fake = FakePaperless()
    with pytest.raises(ValueError, match="SHA-256"):
        paperless_api.find_document(client(fake), "../../x")
    with pytest.raises(ValueError, match="task"):
        paperless_api.task_state(client(fake), "1&x=2")
    with pytest.raises(ValueError, match="boundary"):
        paperless_api.post_document(client(fake), letter(), boundary='x"\r\n')
    assert fake.calls == []
