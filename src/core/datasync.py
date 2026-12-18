import shutil
import threading
import time
from datetime import datetime
from pathlib import Path

from pkg.github import Blob, Change, Commit, GitHub, GitHubError, NotFastForward, RateLimited, blob_sha

QUIET_SECONDS = 10.0
CEILING_SECONDS = 30.0
RETRY_SECONDS = 60.0
MERGE_ATTEMPTS = 3
MARKER = '.datasync'


def _sha(blob: Blob | None) -> str | None:
    return blob.sha if blob else None


def _union(base: bytes, theirs: bytes, ours: bytes) -> bytes:
    seen = set(base.splitlines()) | set(theirs.splitlines())
    lines = theirs.splitlines() + [line for line in ours.splitlines() if line not in seen]
    return b''.join(line + b'\n' for line in lines if line.strip())


class DataSync:
    def __init__(self, root: Path, github: GitHub, branch: str):
        self.root = root
        self.github = github
        self.branch = branch
        self._base: Commit | None = None
        self._snapshot: dict[str, Blob] = {}
        self._seen: dict[str, tuple[int, int, str]] = {}
        self._sync_lock = threading.Lock()
        self._timer_lock = threading.Lock()
        self._timer: threading.Timer | None = None
        self._first_dirty: float | None = None

    def checkout(self) -> str:
        if self.root.exists() and any(self.root.iterdir()) and not (self.root / MARKER).exists():
            raise RuntimeError(f'{self.root} is not empty and not a synced working copy; refusing to overwrite it')
        head = self.github.head(self.branch)
        snapshot = self.github.tree(head.tree)
        archive = self.github.archive(head.sha)
        files = {path: archive[path] if path in archive and blob_sha(archive[path]) == blob.sha
                 else self.github.blob(blob.sha) for path, blob in snapshot.items()}
        self.root.mkdir(parents=True, exist_ok=True)
        for child in self.root.iterdir():
            shutil.rmtree(child) if child.is_dir() else child.unlink()
        for path, data in files.items():
            self._write(path, data)
        (self.root / MARKER).write_text(head.sha)
        self._base, self._snapshot, self._seen = head, snapshot, {}
        self._scan()
        return f'checked out {len(files)} files at {head.sha[:7]}'

    def mark_dirty(self) -> None:
        with self._timer_lock:
            now = time.monotonic()
            self._first_dirty = self._first_dirty or now
            self._schedule(min(QUIET_SECONDS, self._first_dirty + CEILING_SECONDS - now))

    def sync(self) -> str:
        with self._timer_lock:
            self._first_dirty = None
            self._schedule(None)
        with self._sync_lock:
            try:
                return self._sync()
            except RateLimited as error:
                with self._timer_lock:
                    self._schedule(error.reset_at - time.time())
                return f'sync deferred, GitHub rate limit resets at {datetime.fromtimestamp(error.reset_at):%H:%M:%S}'
            except (GitHubError, OSError) as error:
                with self._timer_lock:
                    self._schedule(RETRY_SECONDS)
                return f'sync FAILED, retrying in {RETRY_SECONDS:.0f} s: {error}'

    def shutdown(self) -> str:
        with self._timer_lock:
            self._schedule(None)
        return self.sync()

    def _schedule(self, delay: float | None) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        if delay is not None:
            self._timer = threading.Timer(max(delay, 0.0), self.sync)
            self._timer.daemon = True
            self._timer.start()

    def _sync(self) -> str:
        base = self._base
        observed = self._scan()
        local = self._local_changes(observed)
        remote = self.github.head(self.branch)
        if not local:
            if remote.sha == base.sha:
                return f'up to date at {base.sha[:7]}'
            self._adopt(remote, self.github.tree(remote.tree), {}, observed)
            return f'pulled {base.sha[:7]}..{remote.sha[:7]}'
        changes = [Change(path, data, _mode(self._snapshot.get(path))) for path, data in sorted(local.items())]
        ours = self.github.commit(base, changes, f'data: {datetime.now():%Y-%m-%d %H:%M:%S}', [base.sha])
        for _ in range(MERGE_ATTEMPTS):
            if remote.sha == base.sha:
                try:
                    self.github.move(self.branch, ours.sha)
                except NotFastForward:
                    remote = self.github.head(self.branch)
                    continue
                self._adopt(ours, _apply(self._snapshot, changes), local, observed)
                return f'pushed {len(changes)} file(s) as {ours.sha[:7]}'
            theirs = self.github.tree(remote.tree)
            merged, conflicts = self._merge(theirs, local)
            commit = self.github.commit(remote, merged, f'data: merge server changes onto {remote.sha[:7]}',
                                        [remote.sha, ours.sha])
            try:
                self.github.move(self.branch, commit.sha)
            except NotFastForward:
                remote = self.github.head(self.branch)
                continue
            self._adopt(commit, _apply(theirs, merged), {c.path: c.data for c in merged}, observed)
            kept = f'; both sides changed {", ".join(conflicts)}, kept the remote version (server version in {ours.sha[:7]})'
            return f'merged {len(changes)} file(s) onto {remote.sha[:7]} as {commit.sha[:7]}' + (kept if conflicts else '')
        raise GitHubError(409, f'{self.branch} kept moving during {MERGE_ATTEMPTS} merge attempts')

    def _merge(self, theirs: dict[str, Blob], local: dict[str, bytes | None]) -> tuple[list[Change], list[str]]:
        merged, conflicts = [], []
        for path, data in sorted(local.items()):
            base, their = self._snapshot.get(path), theirs.get(path)
            if _sha(their) == _sha(base):
                merged.append(Change(path, data, _mode(base)))
            elif data is not None and _sha(their) == blob_sha(data):
                continue
            elif data is not None and their is not None and path.endswith('.jsonl'):
                old = self.github.blob(base.sha) if base else b''
                merged.append(Change(path, _union(old, self.github.blob(their.sha), data), their.mode))
            else:
                conflicts.append(path)
        return merged, conflicts

    def _adopt(self, commit: Commit, final: dict[str, Blob], known: dict[str, bytes | None],
               observed: dict[str, str]) -> None:
        current = self._scan()
        untouched = {path for path in current.keys() | observed.keys() | final.keys()
                     if current.get(path) == observed.get(path)}
        for path, blob in final.items():
            if path in untouched and current.get(path) != blob.sha:
                data = known.get(path)
                self._write(path, data if data is not None and blob_sha(data) == blob.sha else self.github.blob(blob.sha))
        for path in (current.keys() & untouched) - final.keys():
            (self.root / path).unlink()
        (self.root / MARKER).write_text(commit.sha)
        self._base, self._snapshot = commit, final
        self._scan()

    def _local_changes(self, observed: dict[str, str]) -> dict[str, bytes | None]:
        changed = {path: (self.root / path).read_bytes() for path, sha in observed.items()
                   if sha != _sha(self._snapshot.get(path))}
        return {**changed, **{path: None for path in self._snapshot.keys() - observed.keys()}}

    def _scan(self) -> dict[str, str]:
        current = {}
        for file in self.root.rglob('*'):
            if not file.is_file() or file.name == MARKER and file.parent == self.root:
                continue
            path = file.relative_to(self.root).as_posix()
            stat = file.stat()
            cached = self._seen.get(path)
            if cached is None or cached[:2] != (stat.st_mtime_ns, stat.st_size):
                cached = (stat.st_mtime_ns, stat.st_size, blob_sha(file.read_bytes()))
                self._seen[path] = cached
            current[path] = cached[2]
        self._seen = {path: self._seen[path] for path in current}
        return current

    def _write(self, path: str, data: bytes) -> None:
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


def _mode(blob: Blob | None) -> str:
    return blob.mode if blob else '100644'


def _apply(tree: dict[str, Blob], changes: list[Change]) -> dict[str, Blob]:
    result = dict(tree)
    for change in changes:
        if change.data is None:
            result.pop(change.path, None)
        else:
            result[change.path] = Blob(sha=blob_sha(change.data), mode=change.mode)
    return result
