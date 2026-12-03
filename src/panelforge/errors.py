"""Typed errors and stable CLI exit codes."""

from __future__ import annotations

# Exit codes are part of the command-line contract. Keep them stable.
EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_UNSUPPORTED = 3
EXIT_VALIDATION = 4
EXIT_INPUT = 5


class PanelForgeError(Exception):
    """Base class for errors that should be reported without a traceback."""

    exit_code = EXIT_ERROR


class InputError(PanelForgeError):
    """The source archive or a command-line path is unusable."""

    exit_code = EXIT_INPUT


class PanelDataError(PanelForgeError):
    """Panel metadata is missing, malformed or inconsistent with the source."""

    exit_code = EXIT_INPUT


class ExportError(PanelForgeError):
    """The KFX exporter failed."""

    exit_code = EXIT_ERROR


class ValidationFailure(PanelForgeError):
    """A generated artifact failed structural validation."""

    exit_code = EXIT_VALIDATION


class UnsupportedError(PanelForgeError):
    """A requested feature is not implemented in this milestone."""

    exit_code = EXIT_UNSUPPORTED
