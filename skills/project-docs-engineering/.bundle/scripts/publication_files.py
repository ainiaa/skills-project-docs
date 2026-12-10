"""File locking and atomic publication shared by drawing and suite tools."""

import ctypes
import errno
import os
import stat
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path


def _cleanup_or_warn(operation, warnings):
    try:
        operation()
    except OSError as error:
        if warnings is None:
            raise
        warnings.append(str(error))


@contextmanager
def _record_lock(path, cleanup_warnings=None):
    lock = path.with_name(path.name + ".lock")
    if os.name != 'posix':
        descriptor = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(descriptor)
        try:
            yield
        finally:
            _cleanup_or_warn(lock.unlink, cleanup_warnings)
        return
    import fcntl
    descriptor = os.open(path.with_name(f'.{path.name}.writer.lock'), os.O_CREAT | os.O_RDWR, 0o600)
    marker = None
    acquired = False
    guard = b'project-docs-lifecycle-writer-v1\n'
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise FileExistsError(f'record writer is active: {path}') from error
        if lock.exists() or lock.is_symlink():
            if lock.is_symlink() or lock.read_bytes() != guard:
                raise FileExistsError(f'unknown legacy lock requires owner verification: {lock}')
            lock.unlink()
        # Publish a complete guard atomically; old O_EXCL writers still cannot enter.
        with tempfile.NamedTemporaryFile(mode='wb', dir=path.parent, delete=False) as output:
            marker = Path(output.name)
            output.write(guard)
            output.flush()
            os.fsync(output.fileno())
        os.link(marker, lock)
        acquired = True
        marker.unlink()
        marker = None
        yield
    finally:
        try:
            if acquired:
                _cleanup_or_warn(lock.unlink, cleanup_warnings)
            if marker is not None:
                _cleanup_or_warn(lambda: marker.unlink(missing_ok=True), cleanup_warnings)
        finally:
            _cleanup_or_warn(lambda: os.close(descriptor), cleanup_warnings)


def _directory_state(root):
    """Track writes and path changes without following links or hashing copied files."""
    top = root.lstat()
    entries = {}
    pending = [root]
    while pending:
        for path in pending.pop().iterdir():
            item = path.lstat()
            entries[path.relative_to(root)] = (item.st_dev, item.st_ino, item.st_mode, item.st_size,
                                               item.st_mtime_ns, item.st_ctime_ns)
            if stat.S_ISDIR(item.st_mode):
                pending.append(path)
    # An exchange itself changes the root's ctime.
    return (top.st_dev, top.st_ino, top.st_mode, top.st_mtime_ns), entries


def _exchange_directories(staged, destination):
    """Commit two populated directories with the filesystem's atomic swap."""
    libc = ctypes.CDLL(None, use_errno=True)
    left, right = os.fsencode(staged), os.fsencode(destination)
    if sys.platform == 'darwin' and hasattr(libc, 'renamex_np'):
        swap = libc.renamex_np
        swap.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
        result = swap(left, right, 2)  # RENAME_SWAP
    elif sys.platform == 'linux' and hasattr(libc, 'renameat2'):
        swap = libc.renameat2
        swap.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
        result = swap(-100, left, -100, right, 2)  # AT_FDCWD, RENAME_EXCHANGE
    else:
        raise OSError(errno.ENOTSUP, 'atomic directory swap unavailable; use a new output directory')
    if result != 0:
        code = ctypes.get_errno()
        message = os.strerror(code)
        if code in (errno.ENOTSUP, errno.ENOSYS, errno.EINVAL, errno.EXDEV):
            message += '; atomic directory swap unavailable; use a new output directory'
        raise OSError(code, message, destination)
