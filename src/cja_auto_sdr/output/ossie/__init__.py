"""Apache Ossie output: a description-only semantic model and a portability report."""

from __future__ import annotations

from cja_auto_sdr.output.ossie.builder import (
    ADOBE_CJA,
    CONVERTER_NAME,
    OSSIE_SPEC_COMMIT,
    OSSIE_SPEC_VERSION,
    PORTABILITY_PROTOCOL_VERSION,
    build_ossie_documents,
    canonical_json,
)
from cja_auto_sdr.output.ossie.naming import assign_names, slugify
from cja_auto_sdr.output.ossie.writer import (
    OSSIE_MODEL_SUFFIX,
    OSSIE_REPORT_SUFFIX,
    serialize_ossie_json,
    write_ossie_output,
)

__all__ = [
    "ADOBE_CJA",
    "CONVERTER_NAME",
    "OSSIE_MODEL_SUFFIX",
    "OSSIE_REPORT_SUFFIX",
    "OSSIE_SPEC_COMMIT",
    "OSSIE_SPEC_VERSION",
    "PORTABILITY_PROTOCOL_VERSION",
    "assign_names",
    "build_ossie_documents",
    "canonical_json",
    "serialize_ossie_json",
    "slugify",
    "write_ossie_output",
]
