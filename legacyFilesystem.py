"""Legacy filesystem pins, independent of registry and rendering imports."""
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import stat
import sys

class FilesystemError(ValueError):
    def __init__(self,code='filesystem_unavailable'):
        self.code=code;super().__init__('Safe filesystem access unavailable: '+code)

def _normal(path):
    return os.path.normcase(os.path.abspath(str(path))).rstrip('\\/')

def _native(path):
    """Use Windows extended local paths without relying on a machine policy change."""
    return '\\\\?\\'+str(path) if os.name=='nt' else str(path)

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

def _handle(path,*,directory=False,exclusive=False,create=False,allow_writes=False):
    if os.name!='nt':
        raise FilesystemError('unsupported_staging_platform')
    # Metadata-only directory handles do not reliably block Windows directory
    # renames. A real read/list handle with no delete sharing is required.
    access=0x80000000 if directory else (0xC0000000 if exclusive else 0x80000000)
    share=3 if directory or allow_writes else (0 if exclusive else 1)
    flags=0x00200000 | (0x02000000 if directory else 0x80)
    handle=_kernel.CreateFileW(_native(path),access,share,None,4 if create else 3,flags,None)
    if handle==ctypes.c_void_p(-1).value:
        code=ctypes.get_last_error()
        raise FilesystemError('render_busy' if code in (32,33) else 'staging_unavailable')
    try:
        info=_Info()
        if not _kernel.GetFileInformationByHandle(handle,ctypes.byref(info)):
            raise FilesystemError('staging_unavailable')
        if info.attrs & 0x400 or bool(info.attrs & 0x10)!=directory or (not directory and info.links!=1):
            raise FilesystemError('filesystem_redirection')
        buf=ctypes.create_unicode_buffer(32768)
        length=_kernel.GetFinalPathNameByHandleW(handle,buf,len(buf),0)
        if not length or length>=len(buf):
            raise FilesystemError('filesystem_redirection')
        actual=buf.value
        if actual.startswith('\\\\?\\'):
            actual=actual[4:]
        if _normal(actual)!=_normal(path):
            raise FilesystemError('filesystem_redirection')
        return handle
    except BaseException:
        _kernel.CloseHandle(handle)
        raise


def windows():return sys.platform=='win32'


def native_data_root():
    """Windows Known Folder, independent of LOCALAPPDATA/USERPROFILE redirects."""
    if not windows():raise FilesystemError('unsupported_official_platform')
    return _known_folder('f1b32785-6fba-4fcf-9d55-7b8e7f157091')


def native_home():
    if os.name=='nt':return _known_folder('5e6c858f-0e22-4760-9afe-ea3317b67173')
    import pwd
    return Path(pwd.getpwuid(os.getuid()).pw_dir)


def _known_folder(identifier):
    import uuid
    folder=(ctypes.c_byte*16).from_buffer_copy(uuid.UUID(identifier).bytes_le)
    result=ctypes.c_wchar_p()
    shell=ctypes.WinDLL('shell32',use_last_error=True)
    ole=ctypes.WinDLL('ole32',use_last_error=True)
    shell.SHGetKnownFolderPath.argtypes=[ctypes.c_void_p,wintypes.DWORD,wintypes.HANDLE,ctypes.POINTER(ctypes.c_wchar_p)]
    shell.SHGetKnownFolderPath.restype=ctypes.c_long
    ole.CoTaskMemFree.argtypes=[ctypes.c_void_p]
    if shell.SHGetKnownFolderPath(ctypes.byref(folder),0,None,ctypes.byref(result))!=0:raise FilesystemError('inventory_location_unavailable')
    try:
        path=Path(result.value)
        if not path.is_absolute() or str(path).startswith('\\\\'):raise FilesystemError('inventory_location_unavailable')
        return path
    finally:ole.CoTaskMemFree(result)


@contextmanager
def directories(path):
    handles=[]
    try:
        path=Path(path)
        if os.name=='nt':
            current=Path(path.anchor);handles.append(_handle(current,directory=True))
            for part in path.parts[1:]:
                current/=part;handles.append(_handle(current,directory=True))
            yield None
        else:
            if not hasattr(os,'O_NOFOLLOW') or not hasattr(os,'O_DIRECTORY'):raise FilesystemError('unsupported_filesystem')
            handles.append(os.open(path.anchor,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW))
            for part in path.parts[1:]:
                handles.append(os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=handles[-1]))
            yield handles[-1]
    except OSError:raise FilesystemError() from None
    finally:
        for handle in reversed(handles):
            if os.name=='nt':_kernel.CloseHandle(handle)
            else:os.close(handle)


@contextmanager
def pinned_file(path,*,allow_writes=False):
    """Deny replacement on Windows. Permit shared writes only for SQLite inventory."""
    path=Path(path)
    if os.name=='nt':
        import msvcrt
        handle=_handle(path,allow_writes=allow_writes)
        try:fd=msvcrt.open_osfhandle(handle,os.O_RDONLY|os.O_BINARY)
        except BaseException:_kernel.CloseHandle(handle);raise
        with os.fdopen(fd,'rb') as source:yield source
    else:
        try:
            with directories(path.parent) as parent:
                fd=os.open(path.name,os.O_RDONLY|os.O_NOFOLLOW,dir_fd=parent)
                with os.fdopen(fd,'rb') as source:
                    info=os.fstat(fd)
                    if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1:raise FilesystemError('filesystem_redirection')
                    yield source
        except OSError:raise FilesystemError() from None


def exists_safely(path):
    """Permission errors and redirected ancestors are never treated as absence."""
    path=Path(path);current=Path(path.anchor)
    try:
        for part in path.parts[1:]:
            current/=part
            try:info=current.lstat()
            except FileNotFoundError:return False
            if stat.S_ISLNK(info.st_mode) or getattr(info,'st_file_attributes',0)&0x400:raise FilesystemError('filesystem_redirection')
        return True
    except OSError:raise FilesystemError() from None
