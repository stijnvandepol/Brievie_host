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
(`/app/deploy/brievie/parser-external`): the server as root of that container with group `parse`
(10012) and only `SETUID`, `SETGID` and `KILL`, every child as uid and gid `parser` (10006)
before it reads a byte (section 4a), `network_mode: none`, `read_only`, `no-new-privileges`, no
environment, no secret, no Brievie volume. It runs `apps.parser.server` (one child at a time,
limits, timeouts, kills) on a unix socket in a small tmpfs volume `parser-io` that both
containers mount at `/parser-io` (the brievie container read-only). The brievie container finds
it on its own: when its built-in parser says `ready` it uses that, else when the external one
says `ready` (fresh, regular file of uid 0, the checks of `client.state`) it uses that, else
reading is unavailable as today. Before a byte goes out the client checks who holds the other
end (`SO_PEERCRED`): uid 10006 for the built-in socket, uid 0 for the parser container's. No setting, no new revision.

## 3. How the two talk without a network

- The wire is the existing one (`apps/parser/__init__.py`): one request per connection over a
  unix stream socket, header, `TAKEN`/`REFUSED`, the bytes, a length-prefixed JSON answer.
  `network_mode: none` removes every interface but `lo` (and a network namespace of its own, so
  no abstract unix socket of the brievie container is reachable); a unix socket in a shared
  volume still works, because it is a file of the same kernel.
- Volume `parser-io`: the local driver with `type: tmpfs`,
  `o: size=1m,nr_inodes=64,uid=0,gid=10012,mode=0750`. In memory (nothing of a letter can
  stay on a disk; nothing to back up), at most 1 MiB and 64 names, owned by the server and
  readable by group `parse` only, set by the mount itself (no copy of the image's mount point
  needed, no `CHOWN`). The server holds the socket (`0660`) and its state file (`0640`); uid
  `parser` (every child) is not in group `parse` and cannot even list the directory.
- The brievie container mounts it `:ro`. Connecting to a unix socket needs no write access to
  the file system (the kernel refuses writes on a read-only mount for files, directories and
  links only), so the api, the worker, the intake and the courier (group `parse`) connect, while
  nothing in the brievie container (not even its own refusing parser, the same uid) can plant a
  name there. The client checks that the name is a socket (`lstat`) and, after `connect`, that
  the peer is the expected uid (section 4a).
- Sizes and times stay those of the protocol: header 4 KiB, body 256 MiB at most (the api's
  upload limit is far lower), answers by operation, `QUEUE_WAIT` 120 s, the request's own
  timeout plus `SLACK`, `HEADER_WAIT` 5 s. Unchanged, so both parsers mean the same.

## 4. The parser container

- **Fail closed on its own isolation.** `parser-external` refuses to serve (one log line, no
  state, then it waits) unless it runs as uid 0, gid 10012 with exactly `SETUID`, `SETGID` and
  `KILL` (`CapEff` `0xe0`), and then states `unavailable` and waits unless either the kernel
  installs the `nosocket` filter (then it uses it, as in the image) or the container has no
  network interface but `lo` (`/sys/class/net`, which shows the container's own network
  namespace). A user who removes `network_mode: none` on a kernel without the filter gets
  "unavailable", never a parser with a network.
- **PID 1.** The server is PID 1 (no init). `SIGTERM` ends it through its `finally` (every
  child killed).

## 4a. Threat model

The attacker is a file: a PDF or image that takes over the parser child that reads it. In the
image the child runs under `deny("all")` and can make no socket at all. In the parser container
without seccomp it can call `socket(AF_UNIX)`, `bind` and `connect`; there is no other network
(`network_mode: none`). What it must not reach: other letters, the brievie container, the server.

- **T1 (high, security review 2026-12-15): socket hijack.** A child of the same uid as the server
  could bind its own socket at the server's name (or replace the name by a link to it) and so
  receive every later letter, and answer the worker in the parser's name.
  *Answer, two layers.* (a) Different users: the server is root of the container; each child
  drops to uid and gid `parser` with no supplementary group (`server.drop_to`: `setgroups([])`,
  `setresgid`, `setresuid`, read back; root to non-root clears every capability) before it
  reads a byte, or exits. `/parser-io` is `root:parse 0750`: the child can neither list, write
  nor bind there, nor signal the server (other uid, no capability), nor read its memory.
  (b) The client authenticates the peer: after `connect` and before the header it reads
  `SO_PEERCRED` and requires exactly uid 0 for the parser container, uid 10006 for the built-in
  parser (`client.peer_is`; unknown is refused). A socket bound by a child (uid 10006) is
  refused at the external name, whatever reaches the name.
- **T2 (medium, same review): TOCTOU between `lstat` and `connect`.** The path is resolved twice;
  a link swapped in between could lead `connect` to another socket. *Answer*: the peer check runs
  on the connected socket itself, so whatever the name led to, a peer of another uid is sent
  nothing; and with T1 (a) no child can change the name. The `lstat` stays as a cheap first
  check. PostgreSQL's and the api's own sockets have other uids (999, 10002) and are refused;
  the only uid-0 listener the brievie container could be led to is in its own container, which
  no child reaches (other container, read-only mount).
- **T3: the state file.** Only a regular file of uid 0 reached without a link counts
  (`client.state(owner=0)`); a child cannot write there.
- **What a child still has without seccomp**: unix sockets and files in `/tmp` (tmpfs, 512 MiB,
  mode 1777) for as long as its own request runs; no network, no capability, no key, no
  document, no other letter (one child at a time). Recorded in DECISIONS as the accepted risk.
- **Why root with three capabilities, not uid 10006 with none** (the first draft): separating the
  server from its children needs `SETUID`/`SETGID`, ending a child of another uid needs `KILL`.
  The server never parses a file; it reads a 4 KiB JSON header and copies bytes. It has no
  `CHOWN`, `DAC_OVERRIDE`, `NET_*` or `SYS_*`, a read-only root, no network and no secret.
  Peer uids assume both containers share a user namespace (Docker's default, also on DSM).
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
  reading banner with both states, the compose file rules, the release scripts with an anchor;
  `drop_to` (order, never root, a refused or unheld drop), `peer_is`, a socket of another uid
  gets nothing, the shape refusal (uid, gid, `CapEff`).
- CI job `one-parser`: the parser file with a seccomp profile on both containers that refuses
  `seccomp(2)` and `prctl(PR_SET_SECCOMP)` (a kernel without filters, as far as Brievie can
  tell): the built-in parser says `unavailable`, the external one `ready`; a PDF is rendered and
  OCR'd from the worker's uid through the external socket; the status shows `reading_external`;
  the parser container has no network, uid 0 with `CapEff` `0xe0`, read-only root, the socket's
  directory `0:10012 750` that uid 10006 cannot list; the same image with a network refuses to
  serve, and with every capability it refuses too.
- **Not proven**: the real Synology kernel (4.4, no seccomp at all, DSM's Docker and Container
  Manager, the tmpfs volume options there). The owner tests it before the release says
  "works on Synology".
