"""The parser process of the two-container form (spec S 5.1): every stranger's file is parsed
here, by uid `parser` with no key and no socket. Not a Django app: nothing in it imports
Django or reads a setting, as the process gets only `PATH` and `LANG`.

The wire (one request per connection, `client` <-> `server`):

1. client: a 4-byte big-endian length, then a JSON header (at most `HEADER_BYTES_MAX`)
   `{"op": "count" | "render" | "ocr", "kind": str, "max_pages": int, "timeout": float,
   "size": int}`;
2. server: one byte, `TAKEN` (a child runs it now) or `REFUSED` (a header it will not run);
3. client: `size` bytes, the file;
4. server: a 4-byte big-endian length, then the JSON answer (what `parsers.py` writes, or
   `{"ok": true, "text": str}` for `ocr`); nothing at all when the child failed.

Step 2 is not in the plan's wire: it tells a parser that is busy or gone (try again later)
apart from one that failed on this file.
"""

SOCKET = "/run/brievie/parser/parser.sock"
STATE = "/run/brievie/parser/state"
# The optional parser container (`apps.parser.external`, design 2026-12-15): a tmpfs volume
# both containers mount here, the brievie container read-only. Its socket and state are made
# by the parser container; the brievie container only connects and reads.
EXTERNAL = "/parser-io"
EXTERNAL_SOCKET = "/parser-io/parser.sock"
EXTERNAL_STATE = "/parser-io/state"
# The parser's own temporary files (every request's file and answer), `0700`, made by entry.
TEMPORARY = "/run/brievie/parser-tmp"
HEADER_BYTES_MAX = 4096
# The file, whatever BRIEVIE_MAX_UPLOAD_BYTES says (the parser reads no setting): the api
# and the scan folder refuse larger files long before.
BODY_BYTES_MAX = 256 * 1024 * 1024
TAKEN = b"\x01"
REFUSED = b"\x00"

# What `STATE` holds: the parser serves with its filter, serves without one (owner ruling
# O3, `server.WITHOUT_FILTER`), or does not serve because the kernel refused the filter.
READY = "ready"
UNFILTERED = "unfiltered"
UNAVAILABLE = "unavailable"
# The server writes `STATE` again every `server.BEAT` seconds; a word older than this is read
# as `UNAVAILABLE` (a stopped or hanging server, re-review of PR #74, N1).
STALE = 120.0
