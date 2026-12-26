from pathlib import Path

import numpy as np
import pytest
from hypothesis import settings

CAPTURES = Path(__file__).parent / "captures"

settings.register_profile("slow machine", deadline=None)
settings.load_profile("slow machine")


@pytest.fixture
def rng() -> np.random.Generator:
    return np.random.default_rng(20261116)
