"""Keep stdout and stderr usable when their encoding lacks a character (standard library only)."""

from __future__ import annotations

import codecs
import io
import sys

ESCAPE_ERRORS = "cja_auto_sdr.escape"


def _escape(error: UnicodeError) -> tuple[str, int]:
    r"""Write each character that the encoding lacks as ``\uXXXX``, with two of them for one above U+FFFF.

    That is the escape of JSON, so a JSON document on stdout stays valid and loses nothing.
    """
    if not isinstance(error, UnicodeEncodeError):
        raise error
    units = error.object[error.start : error.end].encode("utf-16-be", "surrogatepass")
    return "".join(f"\\u{units[at : at + 2].hex()}" for at in range(0, len(units), 2)), error.end


def escape_missing_characters() -> None:
    """Let stdout and stderr escape a character that they cannot encode. Call this once in each process.

    A pipe on Windows often uses cp1252, which has no check mark, and Python then stops the run at the first one.
    A worker process gets new streams, so it needs its own call. The encoding stays, and so does an error handler
    that the user chose with ``PYTHONIOENCODING``.
    """
    codecs.register_error(ESCAPE_ERRORS, _escape)
    for stream in (sys.stdout, sys.stderr):
        # Python uses "surrogateescape" in the C locale. In UTF-8 it only passes on the bytes of a file name.
        if isinstance(stream, io.TextIOWrapper) and (
            stream.errors == "strict"
            or (stream.errors == "surrogateescape" and codecs.lookup(stream.encoding).name != "utf-8")
        ):
            stream.reconfigure(errors=ESCAPE_ERRORS)
