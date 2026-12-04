"""session-bridge: 3-way session bridge across oh-my-pi (omp), Antigravity CLI (agy), and OpenCode v2 (opencode)."""

__version__ = "1.1.0"

from .bridge import (
    export_agy_to_omp,
    export_agy_to_opencode,
    export_omp_to_agy,
    export_omp_to_opencode,
    export_opencode_to_agy,
    export_opencode_to_omp,
    export_to_opencode,
    format_session_handoff,
    list_agy_sessions,
    list_omp_sessions,
    list_opencode_sessions,
    parse_agy_session,
    parse_omp_session,
    parse_opencode_session,
    read_session_turns,
    resolve_session,
)

__all__ = [
    "__version__",
    "export_agy_to_omp",
    "export_agy_to_opencode",
    "export_omp_to_agy",
    "export_omp_to_opencode",
    "export_opencode_to_agy",
    "export_opencode_to_omp",
    "export_to_opencode",
    "format_session_handoff",
    "list_agy_sessions",
    "list_omp_sessions",
    "list_opencode_sessions",
    "parse_agy_session",
    "parse_omp_session",
    "parse_opencode_session",
    "read_session_turns",
    "resolve_session",
]
