"""Path policy for legacy Google authentication, separate from bundled assets."""
import os
from pathlib import Path
import sys
import tempfile

import legacyFilesystem


class OAuthPathError(ValueError):
    pass


def oauth_paths(channel, source_client, source_token):
    if not getattr(sys, 'frozen', False):
        return Path(source_client), Path(source_token)

    try:
        root = legacyFilesystem.native_data_root() / 'GDGoC-BME' / 'CertificateGenerator' / 'GoogleOAuth'
        config = root / 'config' / 'client_secret.json'
        token = root / 'tokens' / {'gmail': 'gmail_token.json', 'drive': 'drive_token.json'}[channel]
        extraction = getattr(sys, '_MEIPASS', None)
        if extraction and root.resolve().is_relative_to(Path(extraction).resolve()):
            raise OAuthPathError('The Google OAuth directory must be outside the executable extraction directory.')
        for path in (config, token):
            exists = legacyFilesystem.exists_safely(path)
            if exists:
                # Reject reparse points, aliases and hard-linked credential files.
                with legacyFilesystem.pinned_file(path):
                    pass
        if not config.is_file():
            raise OAuthPathError(f'Missing Google OAuth configuration. Place a Desktop OAuth client JSON at {config}.')
        return config, token
    except (legacyFilesystem.FilesystemError, OSError) as error:
        raise OAuthPathError('Cannot access the per-user Google OAuth files. Check the Local AppData directory and file permissions.') from error


def save_token(path, content):
    if not getattr(sys, 'frozen', False):
        path.write_text(content, encoding='utf-8')
        return

    temporary = None
    try:
        legacyFilesystem.exists_safely(path.parent)
        path.parent.mkdir(parents=True, exist_ok=True)
        with legacyFilesystem.directories(path.parent):
            with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                             prefix='.oauth-', suffix='.tmp', delete=False) as target:
                temporary = Path(target.name)
                target.write(content)
            os.replace(temporary, path)
            temporary = None
    except (legacyFilesystem.FilesystemError, OSError) as error:
        raise OAuthPathError('Could not save the Google token in the per-user Google OAuth directory.') from error
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
