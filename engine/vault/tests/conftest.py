import pytest
from engine.vault import InMemoryVault


@pytest.fixture
def vault():
    return InMemoryVault()
