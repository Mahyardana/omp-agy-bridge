"""omp-agy-bridge: Bidirectional session bridge between oh-my-pi (omp) and Antigravity CLI (agy)."""

__version__ = "1.0.0"

from .bridge import (
    export_agy_to_omp,
    export_omp_to_agy,
    format_session_handoff,
    list_agy_sessions,
    list_omp_sessions,
    parse_agy_session,
    parse_omp_session,
    read_session_turns,
    resolve_session,
)

__all__ = [
    "__version__",
    "export_agy_to_omp",
    "export_omp_to_agy",
    "format_session_handoff",
    "list_agy_sessions",
    "list_omp_sessions",
    "parse_agy_session",
    "parse_omp_session",
    "read_session_turns",
    "resolve_session",
]
