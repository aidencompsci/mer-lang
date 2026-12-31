"""Compatibility re-export for external-module lookup.

The implementation lives in `src.codegen.external_modules` so inference can
type calls to imported Python modules without the codegen layer importing
the LSP package.
"""

from src.codegen.external_modules import (
    ModuleMember,
    module_class_member,
    module_class_members,
    module_member,
    module_members,
)

__all__ = [
    "ModuleMember",
    "module_class_member",
    "module_class_members",
    "module_member",
    "module_members",
]
