"""Local privacy-preserving collaborative subtitle editor."""

from .workspace import Workspace
from .merge import merge_documents
from .privacy import assert_clean, scan_for_leaks
from .errata import ErrataCase, NotCertifiable

__all__ = [
    "Workspace",
    "merge_documents",
    "scan_for_leaks",
    "assert_clean",
    "ErrataCase",
    "NotCertifiable",
]
__version__ = "2.0.0"
