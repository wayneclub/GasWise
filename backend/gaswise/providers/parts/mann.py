"""Compatibility exports for manufacturer applications."""

from gaswise.modules.parts.adapters import mann as _mann
from gaswise.modules.parts.public import queries

MannRows = _mann.MannRows
match_mann_rows = queries.match_mann_rows
