"""Private, non-overwriting Windows staging using pinned filesystem handles.

No permissions are changed. Directory handles deny rename/delete during use;
reparse points, path aliases and hardlinked files fail closed. OS locks disappear
on process death; lock files contain no personal data and are not deleted.
"""
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
from hashlib import sha256
import os
from pathlib import Path
from uuid import uuid4

from officialProfile import OfficialRenderError
from recoveryJournal import default_journal_path
from reservationIntent import uuid_value


def _normal(path):
    return os.path.normcase(os.path.abspath(str(path))).rstrip('\\/')


def _native(path):
    """Use Windows extended local paths without relying on a machine policy change."""
    return '\\\\?\\'+str(path) if os.name=='nt' else str(path)


def _safe_absolute(path):
    p=Path(path)
    if not p.is_absolute() or '..' in p.parts or str(p).startswith('\\\\'):
        raise OfficialRenderError('unsafe_staging_path')
    repo=Path(__file__).resolve().parent
    if p==repo or repo in p.parents:
        raise OfficialRenderError('unsafe_staging_path')
    return p


if os.name=='nt':
    _kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    _kernel.CreateFileW.argtypes=[wintypes.LPCWSTR,wintypes.DWORD,wintypes.DWORD,ctypes.c_void_p,wintypes.DWORD,wintypes.DWORD,wintypes.HANDLE]
    _kernel.CreateFileW.restype=wintypes.HANDLE
    _kernel.CloseHandle.argtypes=[wintypes.HANDLE]
    _kernel.CloseHandle.restype=wintypes.BOOL
    _kernel.GetFinalPathNameByHandleW.argtypes=[wintypes.HANDLE,wintypes.LPWSTR,wintypes.DWORD,wintypes.DWORD]
    _kernel.GetFinalPathNameByHandleW.restype=wintypes.DWORD
    class _Info(ctypes.Structure):
        _fields_=[('attrs',wintypes.DWORD),('created',wintypes.FILETIME),('accessed',wintypes.FILETIME),
            ('written',wintypes.FILETIME),('volume',wintypes.DWORD),('high',wintypes.DWORD),
            ('low',wintypes.DWORD),('links',wintypes.DWORD),('index_high',wintypes.DWORD),('index_low',wintypes.DWORD)]
    _kernel.GetFileInformationByHandle.argtypes=[wintypes.HANDLE,ctypes.POINTER(_Info)]
    _kernel.GetFileInformationByHandle.restype=wintypes.BOOL


def _handle(path,*,directory=False,exclusive=False,create=False):
    if os.name!='nt':
        raise OfficialRenderError('unsupported_staging_platform')
    # Metadata-only directory handles do not reliably block Windows directory
    # renames. A real read/list handle with no delete sharing is required.
    access=0x80000000 if directory else (0xC0000000 if exclusive else 0x80000000)
    share=3 if directory else (0 if exclusive else 1)
    flags=0x00200000 | (0x02000000 if directory else 0x80)
    handle=_kernel.CreateFileW(_native(path),access,share,None,4 if create else 3,flags,None)
    if handle==ctypes.c_void_p(-1).value:
        code=ctypes.get_last_error()
        raise OfficialRenderError('render_busy' if code in (32,33) else 'staging_unavailable')
    try:
        info=_Info()
        if not _kernel.GetFileInformationByHandle(handle,ctypes.byref(info)):
            raise OfficialRenderError('staging_unavailable')
        if info.attrs & 0x400 or bool(info.attrs & 0x10)!=directory or (not directory and info.links!=1):
            raise OfficialRenderError('filesystem_redirection')
        buf=ctypes.create_unicode_buffer(32768)
        length=_kernel.GetFinalPathNameByHandleW(handle,buf,len(buf),0)
        if not length or length>=len(buf):
            raise OfficialRenderError('filesystem_redirection')
        actual=buf.value
        if actual.startswith('\\\\?\\'):
            actual=actual[4:]
        if _normal(actual)!=_normal(path):
            raise OfficialRenderError('filesystem_redirection')
        return handle
    except BaseException:
        _kernel.CloseHandle(handle)
        raise


@contextmanager
def guarded_directory(path,*,create=False):
    path=_safe_absolute(path)
    handles=[]
    try:
        current=Path(path.anchor)
        handles.append(_handle(current,directory=True))
        for part in path.parts[1:]:
            current=current/part
            if create and not Path(_native(current)).exists():
                try:
                    Path(_native(current)).mkdir(mode=0o700)
                except FileExistsError:
                    pass
            handles.append(_handle(current,directory=True))
        yield path
    except OSError:
        raise OfficialRenderError('staging_io_failure') from None
    finally:
        for handle in reversed(handles):
            _kernel.CloseHandle(handle)


@contextmanager
def pinned_file(path):
    """Read-only handle denies replacement/modification until verification persists."""
    import msvcrt
    handle=_handle(path)
    try:
        fd=msvcrt.open_osfhandle(handle,os.O_RDONLY|os.O_BINARY)
    except BaseException:
        _kernel.CloseHandle(handle)
        raise
    try:
        with os.fdopen(fd,'rb') as source:
            yield source
    except OSError:
        raise OfficialRenderError('staging_io_failure') from None


@contextmanager
def batch_lock(journal,batch_id):
    uuid_value(batch_id)
    with guarded_directory(journal.path.parent):
        handle=_handle(journal.path.parent/('.official-'+batch_id+'.lock'),exclusive=True,create=True)
        try:
            yield
        finally:
            _kernel.CloseHandle(handle)


class ArtifactStaging:
    def __init__(self,root=None):
        self.root=_safe_absolute(Path(root) if root is not None else default_journal_path().parent/'staged')

    def directory(self,intent,attempt_id):
        uuid_value(intent.issuer);uuid_value(intent.batch_id);uuid_value(attempt_id)
        return self.root/sha256(intent.project.encode('utf-8')).hexdigest()/intent.issuer/intent.batch_id/attempt_id

    @contextmanager
    def attempt(self,intent,attempt_id,*,create=False):
        with guarded_directory(self.directory(intent,attempt_id),create=create) as directory:
            yield directory

    def write(self,directory,filename,data):
        # Caller holds attempt's pinned directory chain throughout this operation.
        import re
        if not re.fullmatch(r'GDG-[0-9]{4}-[0-9]{4}\.(jpg|pdf)',filename):
            raise OfficialRenderError('invalid_artifact_path')
        final=directory/filename
        temporary=directory/('.writing-'+str(uuid4()))
        try:
            with open(_native(temporary),'xb') as target:
                target.write(data);target.flush();os.fsync(target.fileno())
            # Windows rename fails if destination exists; never os.replace.
            os.rename(_native(temporary),_native(final))
            return final
        except OSError:
            # Leave task-created partial/orphan bytes for explicit inspection;
            # never erase or overwrite preexisting data to make a retry pass.
            raise OfficialRenderError('artifact_write_failed') from None
