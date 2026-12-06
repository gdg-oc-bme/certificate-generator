import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

import certificateDistribution as gmail
import driveUpload as drive
import legacyFilesystem


@pytest.mark.parametrize('channel', ['gmail', 'drive'])
@pytest.mark.parametrize('frozen', [False, True])
def test_legacy_oauth_reads_configuration_and_persists_separate_tokens(tmp_path, monkeypatch, channel, frozen):
    from googleapiclient import discovery
    from google_auth_oauthlib.flow import InstalledAppFlow

    source = tmp_path / 'source'
    source.mkdir()
    native = tmp_path / 'known-folder'
    native.mkdir()
    oauth = native / 'GDGoC-BME' / 'CertificateGenerator' / 'GoogleOAuth'
    config = oauth / 'config' if frozen else source
    if frozen:
        config.mkdir(parents=True)
    secret = config / 'client_secret.json'
    secret.write_text('{}')
    expected_token = (oauth / 'tokens' / f'{channel}_token.json' if frozen
                      else source / ('gmail_token.json' if channel == 'gmail' else 'token.json'))
    first_extract = tmp_path / 'extraction-one'
    first_extract.mkdir()
    monkeypatch.setattr(sys, 'frozen', frozen, raising=False)
    monkeypatch.setattr(sys, '_MEIPASS', str(first_extract), raising=False)
    monkeypatch.setattr(legacyFilesystem, 'native_data_root', lambda: native)
    monkeypatch.setenv('LOCALAPPDATA', str(first_extract))
    monkeypatch.setattr(drive, 'CLIENT_SECRETS_FILE', source / 'client_secret.json')
    monkeypatch.setattr(drive, 'TOKEN_FILE', source / 'token.json')
    creds = Mock(valid=True, expired=False)
    creds.to_json.return_value = '{"synthetic":true}'
    flow = Mock()
    flow.run_local_server.return_value = creds
    from_config = Mock(return_value=flow)
    monkeypatch.setattr(InstalledAppFlow, 'from_client_secrets_file', from_config)
    token_read = Mock(return_value=creds)
    monkeypatch.setattr(drive.Credentials, 'from_authorized_user_file', token_read)
    service = object()
    build = Mock(return_value=service)
    monkeypatch.setattr(discovery, 'build', build)
    monkeypatch.setattr(drive, 'build', build)

    def authenticate():
        if channel == 'gmail':
            return gmail.get_gmail_service(str(source / 'client_secret.json'), str(source / 'gmail_token.json'))
        return drive.Authenticate()

    scopes = gmail.GMAIL_SCOPES if channel == 'gmail' else drive.SCOPES
    assert authenticate() is service
    from_config.assert_called_once_with(str(secret), scopes)
    assert expected_token.read_text() == creds.to_json.return_value
    monkeypatch.setattr(sys, '_MEIPASS', str(tmp_path / 'extraction-two'))
    assert authenticate() is service
    token_read.assert_called_once_with(str(expected_token), scopes)
    assert flow.run_local_server.call_count == 1
    assert not list(first_extract.iterdir())


@pytest.mark.parametrize('channel', ['gmail', 'drive'])
def test_frozen_missing_configuration_reports_only_the_supported_location(tmp_path, monkeypatch, channel):
    from google_auth_oauthlib.flow import InstalledAppFlow

    extract = tmp_path / 'extraction'
    extract.mkdir()
    (extract / 'client_secret.json').write_text('{}')
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.setattr(sys, '_MEIPASS', str(extract), raising=False)
    monkeypatch.setattr(legacyFilesystem, 'native_data_root', lambda: tmp_path / 'known-folder')
    monkeypatch.setattr(drive, 'CLIENT_SECRETS_FILE', extract / 'client_secret.json')
    monkeypatch.setattr(drive, 'TOKEN_FILE', extract / 'token.json')
    oauth = Mock(side_effect=AssertionError('OAuth must not start'))
    monkeypatch.setattr(InstalledAppFlow, 'from_client_secrets_file', oauth)
    error = gmail.GmailAuthError if channel == 'gmail' else drive.DriveAuthError
    with pytest.raises(error, match='GoogleOAuth.*config.*client_secret.json'):
        if channel == 'gmail':
            gmail.get_gmail_service(str(extract / 'client_secret.json'), str(extract / 'gmail_token.json'))
        else:
            drive.Authenticate()
    oauth.assert_not_called()
    assert {path.name for path in extract.iterdir()} == {'client_secret.json'}


def test_frozen_credential_resolver_rejects_an_extraction_directory_as_the_known_folder(tmp_path, monkeypatch):
    from legacyOAuth import OAuthPathError, oauth_paths

    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.setattr(sys, '_MEIPASS', str(tmp_path), raising=False)
    monkeypatch.setattr(legacyFilesystem, 'native_data_root', lambda: tmp_path)
    with pytest.raises(OAuthPathError):
        oauth_paths('gmail', Path('client_secret.json'), Path('gmail_token.json'))
