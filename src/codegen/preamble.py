from typing import Final
from collections.abc import Mapping

# mer operator -> Python. Entries that aren't Python operators route to a
# helper defined in OPERATOR_HELPERS.
OPERATOR_TABLE: Final[Mapping[str, str]] = {
    "+": "+",
    "-": "-",
    "*": "*",
    "/": "/",
    "//": "//",
    "%": "%",
    "%%": "__mer_irem",
    "==": "==",
    "!=": "!=",
    "<": "<",
    "<=": "<=",
    ">": ">",
    ">=": ">=",
    "is": "is",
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
def __mer_irem(a, b):
    """Nim-style irem: remainder with the sign of the dividend."""
    return a - __mer_idiv(a, b) * b


def __mer_idiv(a, b):
    """Nim-style idiv: integer division truncating toward zero."""
    q = a // b
    if q < 0 and q * b != a:
        q += 1
    return q
'''

LOOP_HELPERS: Final[str] = '''\
def __mer_each(cond):
    """`for <expr>`: an iterable is iterated, a bool loops while truthy
    (re-evaluating `cond` each round so the condition is polled)."""
    value = cond()
    return __mer_while(cond, value) if isinstance(value, bool) else value


def __mer_while(cond, value):
    while value:
        yield None
        value = cond()
'''

PREAMBLE: Final[str] = (
    "from dataclasses import dataclass\nfrom typing import Any\n"
    + OPERATOR_HELPERS
    + "\n\n"
    + LOOP_HELPERS
)
