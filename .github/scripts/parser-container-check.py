"""Reads a letter through the parser container (CI job `one-parser`, design 2026-12-15).

Run in the brievie container as the worker, the way the worker parses:

    docker exec -i <brievie> /app/deploy/brievie/run-as worker /opt/venv/bin/python -I - < this

The built-in parser must say `unavailable` (the job's seccomp profile refuses the filter),
the parser container `ready`; the worker's requests must go to the parser container's socket,
and a PDF is counted, rendered and read by OCR there. Prints one JSON line of facts (no text
of the letter but whether the planted words were found). Exit 1 on any difference.
"""

import json
import sys

sys.path.insert(0, "/app")

from apps import parser  # noqa: E402
from apps.intake import sandbox  # noqa: E402
from apps.parser import client  # noqa: E402

WORDS = "Een proefbrief"


def pdf(text: str) -> bytes:
    """The one-page PDF of .github/scripts/make-test-pdf.py."""
    stream = f"BT /F1 18 Tf 72 720 Td ({text}) Tj ET".encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R"
        b" /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


facts: dict[str, object] = {
    "builtin": client.state(),
    "external": client.external_state(),
    "where": client.where(),
    "socket": client.socket_path(),
}
data = pdf(WORDS)
facts["pages"] = sandbox.count_pdf_pages(data, timeout=60)
rendered = sandbox.render(data, kind="pdf", max_pages=1, timeout=120)
facts["rendered"] = len(rendered)
text = sandbox.read_text(rendered[0].jpeg, timeout=120)
facts["read"] = "proefbrief" in text.lower()
print(json.dumps(facts))
expected = {
    "builtin": parser.UNAVAILABLE,
    "external": parser.READY,
    "where": "external",
    "socket": parser.EXTERNAL_SOCKET,
    "pages": 1,
    "rendered": 1,
    "read": True,
}
wrong = {key: facts[key] for key in expected if facts[key] != expected[key]}
if wrong:
    print(f"parser-container-check: unexpected {wrong}", file=sys.stderr)
    sys.exit(1)
