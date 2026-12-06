# Desktop test storage isolation

`tests/conftest.py` applies a function-scoped fixture that redirects the Windows
Known Folder boundary and LOCALAPPDATA to a synthetic per-test `tmp_path`. The
native-home boundary also uses synthetic storage. Registry configuration
variables are removed for each test.
Pytest's `monkeypatch` restores all overrides after the test. The actual legacy
inventory reader, schema/integrity validation, path guards and file pins remain in
use; the fixture does not make guard decisions or create a production journal.

Tests of discovery itself replace the narrow `_known_folder` boundary with a
synthetic answer. Tests may explicitly inject another `tmp_path` journal or native
location for populated, corrupt, inaccessible, redirect and restart cases. Do not
call the real Known Folder API, use real Google credentials, real registry settings,
or point tests at an operator journal. Subprocess tests must explicitly arrange
their own synthetic discovery boundary because pytest monkeypatches are
process-local. The executable smoke command sets the Windows Known Folder
boundary and LOCALAPPDATA to fresh synthetic storage before checking inventory.
It injects Google behavior and blocks socket connections inside the executable.

`legacy_attachment` raises `FileNotFoundError` for an absent ordinary attachment
after checking official-code and inventory restrictions. Official/unsafe paths
retain `LegacyGuardError`. A disappearance after initial existence checking but
before a safe handle is acquired fails closed as a filesystem guard error; after
pinning, Windows sharing rules prevent replacement or deletion during use.
Legacy batch send prevalidates required attachments. A missing or unsafe attachment
can stop the entire operation before the first send.

Two existing mocked-send test fixtures now create synthetic attachment files in
their `tmp_path`. Their original assertions remain unchanged: the real attachment
guard can no longer be satisfied by a nonexistent placeholder.
