from src.entrypoint import entrypoint
from src.grammar import get_grammer

# make it output the grammar to a file or something


@entrypoint
def main(*args: str) -> int:
    _grammar = get_grammer()
    print("✓ Grammar generated")
    return 0
