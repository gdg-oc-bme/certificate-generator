"""Per-test synthetic application-data boundary; real legacy guards remain active."""
import sys
from pathlib import Path
import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))


@pytest.fixture(autouse=True)
def isolated_operational_storage(tmp_path,monkeypatch):
    import legacyFilesystem
    root=tmp_path/'synthetic-local-app-data'
    monkeypatch.setenv('LOCALAPPDATA',str(root))
    monkeypatch.delenv('REGISTRY_PROJECT_URL',raising=False)
    monkeypatch.delenv('REGISTRY_PUBLISHABLE_KEY',raising=False)
    monkeypatch.setattr(legacyFilesystem,'_known_folder',lambda identifier:root)
    monkeypatch.setattr(legacyFilesystem,'native_home',lambda:tmp_path/'synthetic-home')
    yield root
