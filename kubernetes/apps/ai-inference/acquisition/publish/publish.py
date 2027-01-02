"""Copy opaque bytes to a private inode, verify, then atomically publish offline."""
from contextlib import ExitStack
import fcntl
import hashlib
import json
import os
import stat
import tempfile
from pathlib import Path

PIN = json.loads(Path("/code/model.json").read_bytes())
NAME, SIZE, SHA = PIN["filename"], PIN["bytes"], PIN["sha256"]
STAGE = ".incoming-" + SHA[:16]


def require(ok, message):
    if not ok:
        raise SystemExit(message)


def reader(directory, name, uid, mode):
    info = os.stat(name, dir_fd=directory, follow_symlinks=False)
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size == SIZE
            and (info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode)) == (uid, 10001, mode),
            "Unexpected file type, links, size, owner or permissions")
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    require(os.path.samestat(info, os.fstat(fd)), "File changed during open")
    return os.fdopen(fd, "rb")


def publish(root, stage):
    with reader(stage, "payload", 10002, 0o640) as src:
        with tempfile.NamedTemporaryFile(dir=".", prefix=".verify-") as dst:
            left = SIZE
            while left:
                chunk = src.read(min(left, 4 << 20))
                require(chunk, "Short staging file")
                dst.write(chunk)
                left -= len(chunk)
            require(not src.read(1), "Excess staging data")
            dst.flush()
            os.fchmod(dst.fileno(), 0o440)
            os.fsync(dst.fileno())
            dst.seek(0)
            require(hashlib.file_digest(dst, "sha256").hexdigest() == SHA,
                    "SHA-256 mismatch. Staging retained for inspection.")
            # link() fails if anything already occupies the final name.
            os.link(dst.name, NAME)
            os.fsync(root)
    os.fsync(root)


def main():
    os.chdir("/models")
    require(Path(NAME).name == NAME and NAME.endswith(".rad"), "Invalid filename")
    flags = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY
    with ExitStack() as stack:
        root = os.open(".", flags)
        stack.callback(os.close, root)
        fcntl.flock(root, fcntl.LOCK_EX | fcntl.LOCK_NB)
        stage = os.open(STAGE, flags, dir_fd=root)
        stack.callback(os.close, stage)
        if os.path.lexists(NAME):
            with reader(root, NAME, 10001, 0o440) as existing:
                require(hashlib.file_digest(existing, "sha256").hexdigest() == SHA,
                        "Conflicting model. Refusing to replace.")
        else:
            publish(root, stage)
        print("Verified", NAME, SIZE, SHA)
        if os.path.lexists(STAGE + "/payload"):
            os.unlink("payload", dir_fd=stage)
            os.fsync(stage)
        print("Staging payload cleared")


if __name__ == "__main__":
    main()
