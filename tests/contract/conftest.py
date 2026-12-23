import sys
from pathlib import Path

_ROOT = str(Path(__file__).resolve().parents[2])      # lets `pytest tests/contract` run on its own
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import pytest
from agentguard_contracts import FileType
from mocks.mock_adapters import MockFileAdapter
from engine.vault import InMemoryVault


@pytest.fixture
def docx(tmp_path_factory):
    a = MockFileAdapter(FileType.DOCX, expected_dir=tmp_path_factory.mktemp("exp"))
    return a, a.extract("sample.docx", "f1")


@pytest.fixture
def pdf(tmp_path_factory):
    a = MockFileAdapter(FileType.PDF, expected_dir=tmp_path_factory.mktemp("exp"))
    return a, a.extract("sample.pdf", "f2")


@pytest.fixture
def vault():
    return InMemoryVault()
