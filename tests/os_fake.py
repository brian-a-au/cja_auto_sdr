"""Replace functions of ``os`` for one module only."""

from __future__ import annotations

import os
from types import ModuleType, SimpleNamespace
from typing import Any


def fake_os(module: ModuleType, **functions: Any) -> tuple[ModuleType, str, SimpleNamespace]:
    """Return the arguments for ``monkeypatch.setattr`` or ``patch.object``.

    ``patch("package.module.os.write")`` changes the one ``os`` module of the process, so pytest and every
    other thread get the fake too. This gives *module* an ``os`` of its own.
    """
    return module, "os", SimpleNamespace(**{**vars(os), **functions})
