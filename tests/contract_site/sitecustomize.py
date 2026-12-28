"""Install the fake Adobe API in a new Python process.

``contract_harness.subprocess_environment`` puts this folder on ``PYTHONPATH``, so Python
imports this module at start, also in the worker processes of a batch run. Without the
variable below it does nothing.
"""

from __future__ import annotations

import os

if os.environ.get("CJA_CONTRACT_ORG_FILE"):
    from pathlib import Path

    from tests.contract_harness import FakeAdobe, FakeOrg

    _org = FakeOrg.from_json(Path(os.environ["CJA_CONTRACT_ORG_FILE"]).read_text(encoding="utf-8"))
    _installed = FakeAdobe(_org).installed()
    _installed.__enter__()
