from pathlib import Path
import pytest


def test_missing_legacy_attachment_has_deliberate_error(tmp_path):
    from legacyDistributionGuard import legacy_attachment
    with pytest.raises(FileNotFoundError):
        with legacy_attachment(tmp_path/'missing.pdf',journal_path=tmp_path/'absent.sqlite3'):
            pass


def test_missing_official_code_still_rejected(tmp_path):
    from legacyDistributionGuard import legacy_attachment,LegacyGuardError
    with pytest.raises(LegacyGuardError):
        with legacy_attachment(tmp_path/'GDG-2026-1234.pdf',journal_path=tmp_path/'absent.sqlite3'):
            pass


def test_default_discovery_is_isolated_and_uses_real_guard(isolated_operational_storage,tmp_path):
    from legacyDistributionGuard import check_legacy,LegacyGuardError
    draft=tmp_path/'ordinary.pdf';draft.write_bytes(b'synthetic')
    check_legacy(draft)
    protected=tmp_path/'GDG-2026-1234.pdf';protected.write_bytes(b'synthetic')
    with pytest.raises(LegacyGuardError):check_legacy(protected)


def test_synthetic_corrupt_default_inventory_fails_closed(isolated_operational_storage,tmp_path):
    from legacyDistributionGuard import check_legacy,LegacyGuardError
    base=isolated_operational_storage/'GDGoC-BME'/'CertificateGenerator';base.mkdir(parents=True)
    (base/'recovery.sqlite3').write_bytes(b'synthetic corrupt database')
    draft=tmp_path/'ordinary.pdf';draft.write_bytes(b'synthetic')
    with pytest.raises(LegacyGuardError):check_legacy(draft)


def test_missing_attachment_never_calls_gmail(tmp_path):
    from unittest.mock import MagicMock
    from certificateDistribution import send_email_with_attachment
    service=MagicMock()
    with pytest.raises(FileNotFoundError):
        send_email_with_attachment(service,'synthetic@example.test','subject','body',str(tmp_path/'missing.pdf'))
    service.users.assert_not_called()


def test_pinned_attachment_cannot_be_replaced(tmp_path):
    from legacyDistributionGuard import legacy_attachment
    path=tmp_path/'ordinary.pdf';path.write_bytes(b'synthetic')
    with legacy_attachment(path,journal_path=tmp_path/'absent.sqlite3') as pinned:
        assert pinned.read()==b'synthetic'
        with pytest.raises(PermissionError):path.unlink()


def test_disappearance_before_pin_fails_closed_without_send(tmp_path,monkeypatch):
    from contextlib import contextmanager
    from unittest.mock import MagicMock
    import legacyDistributionGuard as guard
    from certificateDistribution import send_email_with_attachment
    path=tmp_path/'draft.pdf';path.write_bytes(b'synthetic')
    original=guard.pinned_file
    @contextmanager
    def disappear(target):
        if Path(target)==path:path.unlink()
        with original(target) as source:yield source
    monkeypatch.setattr(guard,'pinned_file',disappear)
    service=MagicMock()
    with pytest.raises(guard.LegacyGuardError):send_email_with_attachment(service,'a@example.test','subject','body',str(path))
    service.users.assert_not_called()


def test_native_known_folder_boundary_uses_expected_identifier(monkeypatch,tmp_path):
    import legacyFilesystem as fs
    seen=[]
    monkeypatch.setattr(fs,'windows',lambda:True)
    monkeypatch.setattr(fs,'_known_folder',lambda identifier:seen.append(identifier) or tmp_path)
    assert fs.native_data_root()==tmp_path
    assert seen==['f1b32785-6fba-4fcf-9d55-7b8e7f157091']
