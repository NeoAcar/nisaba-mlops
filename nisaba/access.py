"""Which requests belong to the people who run the system and not to the grower.

The API asks for the operator key on these, and the grower's site refuses to forward them at all.
"""
from __future__ import annotations

import re

OPERATOR = re.compile(r"(GET|POST) /(ml|monitoring|models|admin)(/.*)?|POST /clock|POST /jobs/[^/]+/retry")


def operator_only(method: str, path: str) -> bool:
    return OPERATOR.fullmatch(f"{'GET' if method == 'HEAD' else method} {path.rstrip('/')}") is not None
