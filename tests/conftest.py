from pathlib import Path

import numpy as np
import pytest

CAPTURES = Path(__file__).parent / "captures"


@pytest.fixture
def rng() -> np.random.Generator:
    return np.random.default_rng(20261116)
