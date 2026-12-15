import pytest
from engine.vault import EncryptedVault, InMemoryVault, PlainFileKeyStore


@pytest.fixture(params=["memory", "encrypted"])
def vault(request, tmp_path):
    """Every behaviour test runs on both vaults: they must not differ."""
    if request.param == "memory":
        yield InMemoryVault()
    else:
        with EncryptedVault(tmp_path / "vault.db", PlainFileKeyStore(tmp_path / "vault.key")) as v:
            yield v
