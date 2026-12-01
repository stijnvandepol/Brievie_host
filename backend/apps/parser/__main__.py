"""`python -m apps.parser`: the parser service (`apps.parser.server.run`). The image starts
it through `deploy/brievie/parser`, which puts `/app` on the path under `python -I`."""

import sys

from apps.parser.server import run

sys.exit(run())
