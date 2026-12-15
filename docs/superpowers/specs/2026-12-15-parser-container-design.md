# A separate parser container for kernels without seccomp (Synology)

Status: decided 2026-12-15 (owner: "a separate, optional parser container without a network").
Builds on the one-container design (`2026-12-03-een-container-design.md`), owner rulings O3
(refuse without the filter) and E1 (say so instead of reading).

## 1. Problem

The `parser` service reads every stranger's PDF and image. In the image it runs only under the
`nosocket` seccomp filter (no `AF_INET`/`AF_INET6`/... socket; the child no socket at all). A
Synology on DSM 7 (kernel 4.4.302+, no `Seccomp` and no `NoNewPrivs` line in
`/proc/self/status`, confirmed by the owner) has no seccomp filters, so the parser refuses (O3)
and Brievie stores letters but reads none (E1). Reading is the core of the product.

## 2. Decision in one paragraph

The same image runs a second, optional service `parser` with another entrypoint
(`/app/deploy/brievie/parser-external`): uid `parser` (10006), primary group `parse` (10012),
`network_mode: none`, `read_only`, `cap_drop: ALL`, `no-new-privileges`, no environment, no
secret, no Brievie volume. It runs the unchanged `apps.parser.server` (one child at a time,
limits, timeouts, kills) on a unix socket in a small tmpfs volume `parser-io` that both
containers mount at `/parser-io` (the brievie container read-only). The brievie container finds
it on its own: when its built-in parser says `ready` it uses that, else when the external one
says `ready` (fresh, regular file of uid 10006, the checks of `client.state`) it uses that, else
reading is unavailable as today. No setting, no new revision.

## 3. How the two talk without a network

- The wire is the existing one (`apps/parser/__init__.py`): one request per connection over a
  unix stream socket, header, `TAKEN`/`REFUSED`, the bytes, a length-prefixed JSON answer.
  `network_mode: none` removes every interface but `lo` (and a network namespace of its own, so
  no abstract unix socket of the brievie container is reachable); a unix socket in a shared
  volume still works, because it is a file of the same kernel.
- Volume `parser-io`: the local driver with `type: tmpfs`,
  `o: size=1m,nr_inodes=64,uid=10006,gid=10012,mode=0750`. In memory (nothing of a letter can
  stay on a disk; nothing to back up), at most 1 MiB and 64 names, owned by the parser and
  readable by group `parse` only, set by the mount itself (no copy of the image's mount point
  needed, no `CHOWN`). The parser holds the socket (`0660`) and its state file (`0640`).
- The brievie container mounts it `:ro`. Connecting to a unix socket needs no write access to
  the file system (the kernel refuses writes on a read-only mount for files, directories and
  links only), so the api, the worker, the intake and the courier (group `parse`) connect, while
  nothing in the brievie container (not even its own refusing parser, the same uid) can plant a
  name there. The client checks that the name is a socket (`lstat`) before it connects.
- Sizes and times stay those of the protocol: header 4 KiB, body 256 MiB at most (the api's
  upload limit is far lower), answers by operation, `QUEUE_WAIT` 120 s, the request's own
  timeout plus `SLACK`, `HEADER_WAIT` 5 s. Unchanged, so both parsers mean the same.

## 4. The parser container

- **Fail closed on its own isolation.** `parser-external` refuses to serve (state
  `unavailable`, one log line, then it waits) unless it runs as uid 10006 and either the kernel
  installs the `nosocket` filter (then it uses it, as in the image) or the container has no
  network interface but `lo` (`/sys/class/net`, which shows the container's own network
  namespace). A user who removes `network_mode: none` on a kernel without the filter gets
  "unavailable", never a parser with a network.
- **PID 1.** The server is PID 1 (no init): the kernel drops `SIGKILL` and `SIGSTOP` sent to it
  from inside the container, so a child taken over by a file (same uid) cannot kill the server
  and take over its socket. `SIGTERM` ends it through its `finally` (every child killed).
- **What a child taken over by a file has without seccomp**: unix sockets and files in `/tmp`
  (tmpfs, 512 MiB) and `/parser-io` (1 MiB); no network, no capability, no key, no document,
  no other letter than its own (one child at a time; the server notices within 100 ms when the
  socket's name is replaced and stops, killing the child). Recorded in DECISIONS as the accepted
  risk of this form.
- **Same image.** One image keeps one version, one gate, one scan, one SBOM and one release. The
  image's `ENTRYPOINT` (entry, as root, s6) is not run: the service sets `entrypoint`, `user` and
  its own `healthcheck` (`parser-external --health`: the state is `ready`). Entry never sees this
  container; nothing of entry's ownership pass, gate or keys runs there.
- **Logging**: codes only (`brievie parser: ...`), never a file, answer or name; json-file rotated
  like brievie's.

## 5. The brievie container

- `apps.parser.client.choose(builtin, external)` (pure) and `socket_path()`: the built-in socket
  when the built-in parser is `ready` (or `unfiltered`), the external one when it is `ready`,
  else the built-in path (which answers `ParserUnavailableError` as today).
  `sandbox._run`, `access.reading.reading_unavailable` and `access.status._parser_codes` all go
  through `choose`, so the banner and the status page agree with what the worker does.
- Status page (Van buiten bereikbaar): built-in says nothing (as today); the external parser is
  a new check `reading_external` (level `ok`, "Brieven worden gelezen in de aparte
  parsercontainer, zonder netwerk."); none is `reading_unavailable` as today, its sentence now
  pointing to the parser container. The member banner (`reading_unavailable_reason`) is unchanged.
- The brievie container does not wait for the parser (no `depends_on`): without it, or while it
  starts, letters wait as they do now and are read when it is there.

## 6. The compose form

- **A second complete file**, `deploy/brievie/docker-compose.parser.yml`: the standard file plus
  the service `parser`, one mount line on `brievie` and the volume `parser-io`. One file to paste
  (Container Manager takes one file per project; `profiles` cannot be switched on from a paste
  and Compose 2.20.2 is our floor; a commented block would need three edits). The standard file
  stays one service, byte for byte, so nothing changes for anyone with seccomp.
- The image is named once: `image: &brievie-image ghcr.io/stijnvandepol/brievie:X.Y.Z` on
  `brievie`, `image: *brievie-image` on `parser`. One line to change on an update, and the two
  can never differ. `release-check.py` and `pin-compose.py` accept the anchor; the release
  attaches it as `brievie-compose-parser.yml` and `brievie-compose-parser.digest.yml`.
- **No new `BRIEVIE_COMPOSE_REVISION`.** The image does not need the service (a file of 0.8.x
  keeps starting and simply has no external parser), so revision 3 stays in both files.
- A test keeps the second file equal to the standard file plus exactly the parser additions.

## 7. Update, back-up, restore

- From 0.8.x on a Synology: replace the file by the parser file (same project, same volumes),
  update the version, start. The new volume is made on the first start. Going back: the
  standard file; the volume is unused (in memory, empty).
- The parser has no data: back-up and restore are unchanged and never touch `parser-io`.
  `docker compose down -v` removes it with the rest.

## 8. Tests and what is not proven

- Unit (no kernel filter needed): `choose`, the isolation check (`lo` only), the server's
  isolated mode with a fake `available`, the state and socket paths, the status codes and the
  reading banner with both states, the compose file rules, the release scripts with an anchor.
- CI job `one-parser`: the parser file with a seccomp profile on both containers that refuses
  `seccomp(2)` and `prctl(PR_SET_SECCOMP)` (a kernel without filters, as far as Brievie can
  tell): the built-in parser says `unavailable`, the external one `ready`; a PDF is rendered and
  OCR'd from the worker's uid through the external socket; the status shows `reading_external`;
  the parser container has no network, no capability, uid 10006, read-only root; the same image
  with a network refuses to serve.
- **Not proven**: the real Synology kernel (4.4, no seccomp at all, DSM's Docker and Container
  Manager, the tmpfs volume options there). The owner tests it before the release says
  "works on Synology".
