# Third-party notices

Brievie host is licensed under AGPL-3.0-or-later ([LICENSE](LICENSE)). Its image also contains
software of others. This list was made from `backend/uv.lock`, `web/pnpm-lock.yaml`,
`deploy/Dockerfile` and `deploy/Dockerfile.brievie` at version 0.10.2. The licence of a package
is what the metadata of the installed package of that version states.

**This list is not complete and not legal advice.** Missing:

- the full licence texts and copyright lines, here and in the image (the Dockerfiles copy no
  licence file of Brievie or of the programs below);
- the licences of the programs and the base image below;
- the other Debian packages of the base image and their licences (look in the image under
  `/usr/share/doc/*/copyright`);
- libraries bundled inside Python wheels and inside the Caddy and restic binaries;
- which npm packages really end up in the web bundle: the npm list is the upper limit and holds
  build tools too.

The list is kept by hand and goes stale: make it with a tool at build time.

## Programs and base image

| What | Version | Where it comes from |
| --- | --- | --- |
| Python (`python:3.13-slim`, a Debian image) | 3.13 | base image, pinned by digest |
| PostgreSQL server, client and libpq | 18.7 | the PostgreSQL project's Debian repository |
| Tesseract OCR and its Dutch data | not pinned | Debian packages |
| locales | not pinned | Debian package |
| Caddy, rebuilt with newer klauspost/compress and golang.org/x/net | 2.11.9 | built with xcaddy |
| restic | 0.19.1 | binary from the official image |
| s6-overlay | 3.2.3.2 | release archives |

## Python packages (runtime)

| Package | Version | Licence as stated |
| --- | --- | --- |
| annotated-types | 0.8.0 | MIT |
| anthropic | 2.8.0 | Apache Software License |
| anyio | 4.16.0 | MIT |
| asgiref | 3.13.0 | BSD-3-Clause |
| attrs | 26.1.0 | MIT |
| certifi | 2026.10.23 | Mozilla Public License 2.0 (MPL 2.0) |
| cffi | 2.1.1 | MIT-0 |
| croniter | 7.0.0 | MIT |
| cryptography | 50.0.2 | Apache-2.0 OR BSD-3-Clause |
| django | 6.1.4 | BSD-3-Clause |
| django-axes | 9.0.0 | MIT License |
| django-environ | 0.14.0 | MIT |
| django-ninja | 1.8.0 | MIT License |
| docstring-parser | 0.18.0 | MIT License |
| gunicorn | 27.0.1 | MIT |
| h11 | 0.16.0 | MIT License |
| httpcore | 1.0.9 | BSD-3-Clause |
| httpcore2 | 2.16.2 | BSD-3-Clause |
| httpx | 0.28.1 | BSD License |
| httpx2 | 2.16.2 | BSD-3-Clause |
| idna | 3.20 | BSD-3-Clause |
| jiter | 0.19.0 | MIT |
| opentelemetry-api | 1.45.2 | Apache-2.0 |
| packaging | 26.3 | Apache-2.0 OR BSD-2-Clause |
| pillow | 13.0.0 | MIT-CMU |
| procrastinate | 3.11.0 | MIT License |
| psycopg | 3.3.9 | LGPL-3.0-only |
| psycopg-binary | 3.3.9 | LGPL-3.0-only |
| psycopg-pool | 3.3.3 | LGPL-3.0-only |
| pycparser | 3.12 | BSD-3-Clause |
| pydantic | 2.14.3 | MIT |
| pydantic-core | 2.50.4 | MIT |
| pypdfium2 | 5.15.2 | BSD-3-Clause, Apache-2.0, dependency licenses |
| python-dateutil | 4.0.0 | BSD-3-Clause |
| sniffio | 1.3.1 | MIT License; Apache Software License |
| sqlparse | 0.6.1 | BSD License |
| truststore | 0.10.5 | MIT |
| typing-extensions | 4.16.0 | PSF-2.0 |
| typing-inspection | 0.4.5 | MIT |
| tzdata | 2026.6 | Apache-2.0 |
| whitenoise | 6.12.0 | MIT |

## npm packages (runtime dependencies of the web interface and what they depend on)

| Package | Version | Licence as stated |
| --- | --- | --- |
| @babel/code-frame | 8.0.6 | MIT |
| @babel/compat-data | 8.1.2 | MIT |
| @babel/core | 8.1.3 | MIT |
| @babel/generator | 8.1.3 | MIT |
| @babel/helper-compilation-targets | 8.0.7 | MIT |
| @babel/helper-globals | 8.0.6 | MIT |
| @babel/helper-string-parser | 8.1.3 | MIT |
| @babel/helper-validator-identifier | 8.0.6 | MIT |
| @babel/helper-validator-option | 8.0.0 | MIT |
| @babel/helpers | 8.1.3 | MIT |
| @babel/parser | 8.1.3 | MIT |
| @babel/template | 8.1.2 | MIT |
| @babel/traverse | 8.1.3 | MIT |
| @babel/types | 8.1.3 | MIT |
| @internationalized/date | 3.12.4 | Apache-2.0 |
| @internationalized/number | 3.6.9 | Apache-2.0 |
| @internationalized/string | 3.2.10 | Apache-2.0 |
| @jest/schemas | 29.6.3 | MIT |
| @jest/types | 29.6.3 | MIT |
| @jridgewell/gen-mapping | 0.4.0-beta.0 | MIT |
| @jridgewell/resolve-uri | 3.1.3 | MIT |
| @jridgewell/sourcemap-codec | 1.6.0 | MIT |
| @jridgewell/trace-mapping | 0.3.31 | MIT |
| @lingui/babel-plugin-lingui-macro | 6.12.0 | MIT |
| @lingui/conf | 6.12.0 | MIT |
| @lingui/core | 6.12.0 | MIT |
| @lingui/message-utils | 6.12.0 | MIT |
| @lingui/react | 6.12.0 | MIT |
| @messageformat/date-skeleton | 1.1.0 | MIT |
| @messageformat/parser | 5.2.0 | MIT |
| @noble/hashes | 2.4.0 | MIT |
| @react-types/shared | 3.37.0 | Apache-2.0 |
| @sinclair/typebox | 0.27.12 | MIT |
| @swc/helpers | 0.5.24 | Apache-2.0 |
| @tanstack/history | 1.162.5 | MIT |
| @tanstack/query-core | 5.108.2 | MIT |
| @tanstack/react-query | 5.108.2 | MIT |
| @tanstack/react-router | 1.170.46 | MIT |
| @tanstack/react-store | 0.11.2 | MIT |
| @tanstack/router-core | 1.171.39 | MIT |
| @tanstack/store | 0.11.2 | MIT |
| @types/convert-source-map | 2.0.3 | MIT |
| @types/gensync | 1.0.5 | MIT |
| @types/istanbul-lib-coverage | 2.0.6 | MIT |
| @types/istanbul-lib-report | 3.0.3 | MIT |
| @types/istanbul-reports | 3.0.4 | MIT |
| @types/jsesc | 2.5.1 | MIT |
| @types/node | 26.6.6 | MIT |
| @types/react | 19.3.0 | MIT |
| @types/yargs | 17.0.35 | MIT |
| @types/yargs-parser | 21.0.3 | MIT |
| ansi-styles | 4.3.0 | MIT |
| ansi-styles | 5.2.0 | MIT |
| aria-hidden | 1.2.6 | MIT |
| baseline-browser-mapping | 2.11.39 | Apache-2.0 |
| browserslist | 4.29.6 | MIT |
| camelcase | 6.3.0 | MIT |
| caniuse-lite | 1.0.30001826 | CC-BY-4.0 |
| chalk | 4.1.2 | MIT |
| client-only | 0.0.1 | MIT |
| clsx | 2.1.1 | MIT |
| color-convert | 2.0.1 | MIT |
| color-name | 1.1.4 | MIT |
| convert-source-map | 2.0.0 | MIT |
| cookie-es | 3.1.1 | MIT |
| csstype | 3.2.3 | MIT |
| electron-to-chromium | 1.5.492 | ISC |
| empathic | 2.1.0 | MIT |
| escalade | 3.2.0 | MIT |
| flru | 1.0.2 | MIT |
| gensync | 1.0.0-beta.2 | MIT |
| has-flag | 4.0.0 | MIT |
| import-meta-resolve | 4.2.0 | MIT |
| isbot | 5.2.3 | Unlicense |
| jest-get-type | 29.6.3 | MIT |
| jest-validate | 29.7.0 | MIT |
| jiti | 2.7.0 | MIT |
| js-tokens | 10.0.0 | MIT |
| jsesc | 3.1.0 | MIT |
| json5 | 2.2.3 | MIT |
| leven | 3.1.0 | MIT |
| lilconfig | 3.1.5 | MIT |
| moo | 0.5.3 | BSD-3-Clause |
| node-releases | 2.0.65 | MIT |
| normalize-path | 3.0.0 | MIT |
| obug | 3.0.0 | MIT |
| openapi-fetch | 0.17.0 | MIT |
| openapi-typescript-helpers | 0.1.0 | MIT |
| picocolors | 1.1.1 | ISC |
| pretty-format | 29.7.0 | MIT |
| qrcode.react | 4.2.0 | ISC |
| react | 19.3.1 | MIT |
| react-aria | 3.53.1 | Apache-2.0 |
| react-aria-components | 1.22.1 | Apache-2.0 |
| react-dom | 19.3.1 | MIT |
| react-is | 18.3.1 | MIT |
| react-stately | 3.51.0 | Apache-2.0 |
| scheduler | 0.28.0 | MIT |
| seroval | 1.8.1 | MIT |
| seroval-plugins | 1.8.0 | MIT |
| supports-color | 7.2.0 | MIT |
| tslib | 2.9.1 | 0BSD |
| undici-types | 8.9.0 | MIT |
| update-browserslist-db | 1.4.0 | MIT |
| use-sync-external-store | 1.7.0 | MIT |
| verkit | 0.5.0 | MIT |

## Source code

The source of Brievie is at <https://github.com/stijnvandepol/Brievie_host>, one tag per release.
