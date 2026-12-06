"""Persistent metadata-only official file exclusion for non-registry delivery.

No issuer/participant document is selected. Unknown renamed/modified external
files cannot always be recognized; this is an application boundary, not DRM.
"""
from contextlib import contextmanager,ExitStack
from contextvars import ContextVar
from functools import wraps
from hashlib import sha256
import os
from pathlib import Path
import re
import sqlite3
from legacyFilesystem import FilesystemError,pinned_file,exists_safely


class LegacyGuardError(ValueError):
    def __init__(self):super().__init__('Official or unverified artifacts require the official distribution workflow.')


def _path(value):
    path=Path(os.path.abspath(value))
    if str(path).startswith('\\\\'):raise LegacyGuardError()
    for part in path.parts[1:]:
        if (re.search(r'[<>:"|?*\x00-\x1f]',part) or part.endswith((' ','.')) or
            re.fullmatch(r'(?i)(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?',part)):raise LegacyGuardError()
    return path
def _within(child,parent):return child==parent or parent in child.parents


def _metadata_path(value):
    if not isinstance(value,str) or not Path(value).is_absolute() or '..' in Path(value).parts:
        raise ValueError()
    return _path(value)


def _inventory_location(journal_path):
    import legacyFilesystem as filesystem
    roots=[]
    if journal_path is None:
        try:
            if filesystem.windows():
                native=filesystem.native_data_root()
                journal_path=native/'GDGoC-BME'/'CertificateGenerator'/'recovery.sqlite3'
                # Reject redirects, while missing LOCALAPPDATA alone is harmless:
                # the OS identity remains authoritative and survives unsetenv.
                if os.environ.get('LOCALAPPDATA') and _path(os.environ['LOCALAPPDATA'])!=native:raise LegacyGuardError()
            else:
                home=filesystem.native_home()
                candidates=[home/'AppData'/'Local'/'GDGoC-BME'/'CertificateGenerator',
                    home/'.local'/'share'/'GDGoC-BME'/'CertificateGenerator']
                if os.environ.get('LOCALAPPDATA'):candidates.append(Path(os.environ['LOCALAPPDATA'])/'GDGoC-BME'/'CertificateGenerator')
                if any(exists_safely(p) for p in candidates):raise LegacyGuardError()
                return None,roots  # Official mode unavailable; no known inventory.
        except (OSError,FilesystemError):raise LegacyGuardError() from None
        staging=journal_path.parent/'staged'
        try:
            profile=journal_path.parent
            journal_exists=exists_safely(journal_path)
            if not journal_exists and exists_safely(profile):
                # Frozen Google setup can create this directory before Official
                # mode has ever initialized. Anything else is unverified state.
                oauth=profile/'GoogleOAuth'
                with _directories(profile):
                    if set(profile.iterdir())!={oauth}:raise LegacyGuardError()
                    with _directories(oauth):pass
                roots.append(_path(profile))
            if exists_safely(staging):roots.append(_path(staging))
        except (FilesystemError,OSError):raise LegacyGuardError() from None
        return (_path(journal_path) if journal_exists else None),roots
    journal_path=_path(journal_path)
    return (journal_path if exists_safely(journal_path) else None),roots


class _Inventory:
    def __init__(self,journal_path,pins):
        self.journal_path,self.pins=journal_path,pins
        self.path=self.db=self.pin=self.version=self.snapshot=None

    def read(self):
        from recoveryJournal import RecoveryJournal,JournalError
        try:
            path,roots=_inventory_location(self.journal_path)
            if path is None:
                if self.db is not None:raise LegacyGuardError()
                return roots,[]
            if self.db is None:
                self.pins.enter_context(_directories(path.parent))
                self.pin=self.pins.enter_context(pinned_file(path,allow_writes=True))
                self.db=sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=.5)
                self.pins.callback(self.db.close)
                self.db.row_factory=sqlite3.Row
                self.path=path
            if self.path!=path:raise LegacyGuardError()
            db=self.db
            db.execute('BEGIN')
            try:
                info=path.stat()
                if info.st_nlink!=1 or (os.name!='nt' and not os.path.samestat(info,os.fstat(self.pin.fileno()))):
                    raise LegacyGuardError()
                version=(db.execute('PRAGMA data_version').fetchone()[0],info.st_size,info.st_mtime_ns)
                snapshot=self.snapshot
                if version!=self.version:
                    reader=RecoveryJournal.__new__(RecoveryJournal)
                    reader._check_schema(db)
                    if [r[0] for r in db.execute('PRAGMA quick_check')]!=['ok']:raise ValueError()
                    snapshot=self._project(db)
                db.commit()
            except BaseException:
                db.rollback()
                raise
            self.version,self.snapshot=version,snapshot
            return roots+snapshot[0],snapshot[1]
        except (OSError,sqlite3.Error,ValueError,JournalError,FilesystemError):
            raise LegacyGuardError() from None

    @staticmethod
    def _project(db):
        # Project metadata only, without selecting participant or issuer data.
        roots,files=[],[]
        version=db.execute('PRAGMA user_version').fetchone()[0]
        if version>=2:
            for staging,kind in db.execute("SELECT staging,json_type(artifacts) FROM render_runs"):
                if kind!='array':raise ValueError()
                roots.append(_metadata_path(staging))
            files += [tuple(r) for r in db.execute("SELECT json_extract(value,'$.path'),json_extract(value,'$.sha256'),json_extract(value,'$.byte_count') FROM render_runs,json_each(render_runs.artifacts)")]
        if version>=3:
            published=[tuple(r) for r in db.execute("SELECT target,json_extract(document,'$.sha256'),json_extract(document,'$.byte_count') FROM delivery_receipts WHERE kind='publication'")]
            roots += [_metadata_path(r[0]).parent for r in published]
            files += published
        indexed=[]
        for path,checksum,size in files:
            if not isinstance(checksum,str) or not re.fullmatch('[0-9a-f]{64}',checksum) or type(size) is not int or size<=0:
                raise ValueError()
            indexed.append((_metadata_path(path),checksum,size))
        return roots,indexed


_active_inventory=ContextVar('legacy_inventory',default=None)


@contextmanager
def legacy_inventory(journal_path=None):
    """Reuse metadata within one operation. Every check compares SQLite data_version
    and file metadata. The identity pin and read-only connection can span delivery,
    but each read transaction ends before returning to the caller.
    """
    current=_active_inventory.get()
    if journal_path is None and current is not None:
        yield current
        return
    with ExitStack() as pins:
        inventory=_Inventory(journal_path,pins)
        token=_active_inventory.set(inventory) if journal_path is None else None
        try:
            yield inventory
        finally:
            if token is not None:_active_inventory.reset(token)


def _inventory(journal_path):
    with legacy_inventory(journal_path) as inventory:
        return inventory.read()


@contextmanager
def _directories(path):
    from legacyFilesystem import directories
    try:
        with directories(_path(path)):yield
    except FilesystemError:raise LegacyGuardError() from None


def _classify(path,roots,files,*,recursive=False):
    if re.fullmatch(r'GDG-[0-9]{4}-[0-9]{4}(?:\..*)?',path.name,re.I):raise LegacyGuardError()
    if any(_within(path,root) or (recursive and _within(root,path)) for root in roots):raise LegacyGuardError()
    if any(p==path for p,_,_ in files):raise LegacyGuardError()


@contextmanager
def legacy_attachment(path,*,journal_path=None):
    path=_path(path);roots,files=_inventory(journal_path)
    _classify(path,roots,files)
    try:
        if not exists_safely(path):raise FileNotFoundError('Attachment not found')
        with _directories(path.parent),pinned_file(path) as source:
            size=os.fstat(source.fileno()).st_size
            candidates={h for _,h,s in files if s==size}
            if candidates:
                hash=sha256()
                for chunk in iter(lambda:source.read(8192),b''):hash.update(chunk)
                if hash.hexdigest() in candidates:raise LegacyGuardError()
                source.seek(0)
            yield source
    except FilesystemError:raise LegacyGuardError() from None


@contextmanager
def legacy_directory(path,*,journal_path=None,recursive=False):
    path=_path(path)
    _classify(path,*_inventory(journal_path),recursive=recursive)
    with _directories(path):
        yield path


def check_legacy(path,*,journal_path=None,recursive=True):
    path=_path(path)
    try:
        if exists_safely(path):
            if path.is_dir():
                with legacy_directory(path,journal_path=journal_path,recursive=recursive):pass
            else:
                with legacy_attachment(path,journal_path=journal_path):pass
        else:
            _classify(path,*_inventory(journal_path))
    except FilesystemError:raise LegacyGuardError() from None


def legacy_matches(function):
    @wraps(function)
    def guarded(matches,*args,**kwargs):
        with legacy_inventory(),ExitStack() as pins:
            for item in matches:
                if item.get('status')=='matched' and item.get('certificate_path'):
                    pins.enter_context(legacy_attachment(item['certificate_path']))
            return function(matches,*args,**kwargs)
    return guarded


