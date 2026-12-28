"""See ``typings/scipy/__init__.pyi``."""

from collections.abc import Iterable

import numpy as np
import numpy.typing as npt

def linkage(y: npt.NDArray[np.float64], method: str = "single") -> npt.NDArray[np.float64]: ...

# The labels are numpy integers. ``json`` cannot write them, so turn each one into an ``int``.
def fcluster(Z: npt.NDArray[np.float64], t: float, criterion: str = "inconsistent") -> Iterable[np.int32]: ...
