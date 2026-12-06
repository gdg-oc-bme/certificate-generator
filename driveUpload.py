from contextlib import ExitStack
from pathlib import Path
import sys
from typing import Dict, Optional
from legacyDistributionGuard import LegacyGuardError,legacy_attachment,legacy_directory,legacy_inventory

from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload

from google_auth_oauthlib.flow import InstalledAppFlow
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request


# -------- Config --------
BASE_DIR = Path(__file__).resolve().parent

SCOPES = ["https://www.googleapis.com/auth/drive"]
CLIENT_SECRETS_FILE = BASE_DIR / "client_secret.json" if not getattr(sys, 'frozen', False) else None
TOKEN_FILE = BASE_DIR / "token.json" if not getattr(sys, 'frozen', False) else None

SKIP_DIRS = {".git", ".venv", "venv", "__pycache__", ".pytest_cache"}
SKIP_FILES = {"client_secret.json", "token.json", "credentials.json"}
ALLOWED_EXTS = {".pdf", ".png", ".jpg", ".jpeg"}  # certificate output types


class DriveAuthError(Exception):
    pass


def _escape_drive_q(value: str) -> str:
    """
    Escape a string for Drive 'q' queries where literals are wrapped in single quotes.
    Drive requires escaping backslash and apostrophe inside string literals.
    """
    return value.replace("\\", "\\\\").replace("'", "\\'")


def Authenticate():
    """
    Authenticate the user and return a Google Drive service object.
    Uses the per-user Google OAuth store in the frozen application.
    """
    from legacyOAuth import OAuthPathError, oauth_paths, save_token

    try:
        client_file, token_file = oauth_paths('drive', CLIENT_SECRETS_FILE, TOKEN_FILE)
    except OAuthPathError as error:
        raise DriveAuthError(str(error)) from error
    creds = None
    store = False

    # Load existing token if available
    if token_file.exists():
        creds = Credentials.from_authorized_user_file(str(token_file), SCOPES)

    # Refresh expired token if possible
    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())
        store = bool(getattr(sys, 'frozen', False) and creds.valid)

    # If no valid creds, run OAuth flow
    if not creds or not creds.valid:
        if not client_file.exists():
            raise DriveAuthError(
                "Missing Google OAuth credentials (client_secret.json).\n\n"
                "Create an OAuth Client ID (Desktop) in Google Cloud, download the JSON, "
                "rename it to 'client_secret.json', and place it in the project folder "
                "(same folder as driveUpload.py / main.py)."
            )

        flow = InstalledAppFlow.from_client_secrets_file(str(client_file), SCOPES)
        creds = flow.run_local_server(port=0)
        store = True

    if store:
        try:
            save_token(token_file, creds.to_json())
        except OAuthPathError as error:
            raise DriveAuthError(str(error)) from error

    service = build("drive", "v3", credentials=creds)
    print("Authentication successful!")
    return service


def CheckPermissions(service, required_permissions):
    """
    Basic permissions check. Kept as-is from the original approach.
    """
    try:
        permissions = service.permissions().list(fileId="root").execute()
        for permission in permissions.get("permissions", []):
            role = permission.get("role")
            if role in required_permissions:
                return True
        return False
    except HttpError as error:
        print(f"An error occurred: {error}")
        return False


def CreateFolder(service, folder_name: str, parent_id: Optional[str] = None, set_public_reader: bool = False):
    """
    Create (or find) a folder in Google Drive.
    - Uses a safe query (handles apostrophes, backslashes).
    - Optionally sets 'anyone with link can read' permission on that folder.
    """
    try:
        if not CheckPermissions(service, ["owner", "writer"]):
            raise Exception("Insufficient permissions.")

        safe_folder_name = _escape_drive_q(folder_name)
        query = f"name='{safe_folder_name}' and mimeType='application/vnd.google-apps.folder'"
        if parent_id:
            query += f" and '{parent_id}' in parents"

        results = service.files().list(q=query, fields="files(id)").execute()
        folders = results.get("files", [])

        if folders:
            # Folder already exists
            folder_id = folders[0]["id"]
        else:
            folder_metadata = {
                "name": folder_name,  # real name can include apostrophes, commas, etc.
                "mimeType": "application/vnd.google-apps.folder",
            }
            if parent_id:
                folder_metadata["parents"] = [parent_id]

            folder = service.files().create(body=folder_metadata, fields="id").execute()
            folder_id = folder.get("id")
            print(f"Folder created: {folder_name}")

        if set_public_reader:
            permission = {"type": "anyone", "role": "reader"}
            service.permissions().create(fileId=folder_id, body=permission).execute()
            print("Folder permission set: anyone can read")

        return folder_id

    except HttpError as error:
        print(f"An error occured: {error}")
        return None


def _ensure_drive_subfolders(
    service,
    base_drive_folder_id: str,
    rel_dir: str,
    folder_cache: Dict[str, str],
) -> str:
    """
    Ensure that rel_dir (e.g. 'subfolder,test/inner') exists under base_drive_folder_id.
    Returns the Drive folder ID of rel_dir.
    """
    if rel_dir in ("", ".", None):
        return base_drive_folder_id

    # Normalize to forward slashes
    rel_dir = rel_dir.replace("\\", "/").strip("/")

    if rel_dir in folder_cache:
        return folder_cache[rel_dir]

    parts = rel_dir.split("/")
    cur_parent_id = base_drive_folder_id
    cur_rel = ""

    for part in parts:
        cur_rel = part if cur_rel == "" else f"{cur_rel}/{part}"
        if cur_rel not in folder_cache:
            # subfolders inherit permissions from parent by default,
            # so we don't set public permission for each subfolder
            created_id = CreateFolder(service, part, parent_id=cur_parent_id, set_public_reader=False)
            if not created_id:
                raise Exception(f"Failed to create/find Drive subfolder: {cur_rel}")
            folder_cache[cur_rel] = created_id
        cur_parent_id = folder_cache[cur_rel]

    return folder_cache[rel_dir]


def Upload(file_path: str, parent_folder_name: str):
    """
    Upload a file or folder to Google Drive.
    - Creates (or reuses) a Drive folder named parent_folder_name.
    - Preserves local subfolder structure inside the Drive folder.
    - Skips junk folders/files and only uploads allowed extensions.
    - Avoids uploading duplicates by checking if a file with same name already exists in the target Drive folder.
    Returns the Drive folder URL on success.
    """
    path = Path(file_path)
    with legacy_inventory(), ExitStack() as pins:
        entries = []
        if path.is_dir():
            pending = [path]
            while pending:
                directory = pending.pop()
                pins.enter_context(legacy_directory(directory, recursive=True))
                children, attachments = [], []
                try:
                    for item in directory.iterdir():
                        if item.is_dir():
                            if item.name not in SKIP_DIRS and not item.name.startswith("."):
                                children.append(item)
                        elif item.name not in SKIP_FILES and item.suffix.lower() in ALLOWED_EXTS:
                            pins.enter_context(legacy_attachment(item))
                            attachments.append(item)
                except OSError:
                    raise LegacyGuardError() from None
                entries.append((directory, attachments))
                pending.extend(reversed(children))
        else:
            pins.enter_context(legacy_attachment(path))
        # Upload only the paths inventoried and pinned above.
        return _upload_validated(path, parent_folder_name, entries)


def _upload_file(service, local_path, folder_id):
    filename = local_path.name
    safe_name = _escape_drive_q(filename)
    query = f"name='{safe_name}' and '{folder_id}' in parents"
    results = service.files().list(q=query, fields="files(id)").execute()
    if results.get("files", []):
        print(f"File '{filename}' already exists. Skipping.")
        return
    # A publication may have entered inventory during a Drive call.
    with legacy_attachment(local_path):
        metadata = {"name": filename, "parents": [folder_id]}
        media = MediaFileUpload(str(local_path), resumable=True)
        uploaded = service.files().create(body=metadata, media_body=media).execute()
        print(f"Uploaded {uploaded['name']}")


def _upload_validated(path, parent_folder_name, entries):
    service = Authenticate()
    try:
        if not CheckPermissions(service, ["owner", "writer"]):
            raise Exception("Insufficient permissions.")

        # Create/find top-level destination folder and make it public-readable
        parent_folder_id = CreateFolder(service, parent_folder_name, parent_id=None, set_public_reader=True)
        if not parent_folder_id:
            raise Exception("Failed to create/find target folder in Drive.")

        folder_url = f"https://drive.google.com/drive/folders/{parent_folder_id}"
        print(f"Drive folder link: {folder_url}")

        # Upload a folder (preserve structure)
        if entries:
            folder_cache: Dict[str, str] = {"." : parent_folder_id}

            for directory, attachments in entries:
                with legacy_directory(directory, recursive=True):
                    target_folder_id = _ensure_drive_subfolders(
                        service=service,
                        base_drive_folder_id=parent_folder_id,
                        rel_dir="" if directory == path else directory.relative_to(path).as_posix(),
                        folder_cache=folder_cache,
                    )
                for attachment in attachments:
                    _upload_file(service, attachment, target_folder_id)

        # Upload a single file
        else:
            filename = path.name
            if filename in SKIP_FILES:
                raise Exception("Refusing to upload a secret/token file.")

            ext = path.suffix.lower()
            if ext not in ALLOWED_EXTS:
                raise Exception(f"File type not allowed: {ext}")

            _upload_file(service, path, parent_folder_id)

        print("Process completed successfully!")
        return folder_url

    except HttpError as error:
        print(f"An error occured: {error}")
        return None
