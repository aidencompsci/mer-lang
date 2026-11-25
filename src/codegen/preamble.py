from typing import Final
from collections.abc import Mapping

# mylang operator -> Python. Entries that aren't Python operators route to a
# helper defined in OPERATOR_HELPERS.
OPERATOR_TABLE: Final[Mapping[str, str]] = {
    "+": "+",
    "-": "-",
    "*": "*",
    "/": "/",
    "//": "//",
    "%": "%",
    "%%": "__mylang_irem",
    "==": "==",
    "!=": "!=",
    "<": "<",
    "<=": "<=",
    ">": ">",
    ">=": ">=",
    "and": "and",
    "or": "or",
    # compound assignments
    "+=": "+=",
    "-=": "-=",
    "*=": "*=",
    "/=": "/=",
    "//=": "//=",
    "%=": "%=",
    "and=": "and=",
    "or=": "or=",
}

OPERATOR_HELPERS: Final[str] = '''\
def __mylang_irem(a, b):
    """Nim-style irem: remainder with the sign of the dividend."""
    return a - __mylang_idiv(a, b) * b


def __mylang_idiv(a, b):
    """Nim-style idiv: integer division truncating toward zero."""
    q = a // b
    if q < 0 and q * b != a:
        q += 1
    return q
'''

PREAMBLE: Final[str] = (
    "from dataclasses import dataclass\nfrom typing import Any\n" + OPERATOR_HELPERS
)
