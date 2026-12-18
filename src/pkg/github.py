import base64
import hashlib
import io
import json
import tarfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import PurePosixPath


class GitHubError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(f'GitHub API {status}: {message}')
        self.status = status


class RateLimited(GitHubError):
    def __init__(self, status: int, message: str, reset_at: float):
        super().__init__(status, message)
        self.reset_at = reset_at


class NotFastForward(GitHubError):
    pass


@dataclass(frozen=True)
class Blob:
    sha: str
    mode: str


@dataclass(frozen=True)
class Change:
    path: str
    data: bytes | None
    mode: str = '100644'


@dataclass(frozen=True)
class Commit:
    sha: str
    tree: str


def blob_sha(data: bytes) -> str:
    return hashlib.sha1(b'blob %d\0' % len(data) + data).hexdigest()


def _rate_limit_reset(error: urllib.error.HTTPError) -> float | None:
    headers = error.headers
    if headers.get('Retry-After'):
        return time.time() + float(headers['Retry-After'])
    if headers.get('X-RateLimit-Remaining') == '0' and headers.get('X-RateLimit-Reset'):
        return float(headers['X-RateLimit-Reset'])
    return None


class GitHub:
    def __init__(self, repo: str, token: str, api: str = 'https://api.github.com', timeout: float = 20.0):
        self.repo = repo
        self.token = token
        self.api = api.rstrip('/')
        self.timeout = timeout

    def _send(self, method: str, path: str, body: dict | None = None, raw: bool = False):
        request = urllib.request.Request(
            f'{self.api}/repos/{self.repo}/{path}',
            data=None if body is None else json.dumps(body).encode(),
            method=method,
            headers={
                'Authorization': f'Bearer {self.token}',
                'Accept': 'application/vnd.github+json',
                'X-GitHub-Api-Version': '2022-11-28',
                'User-Agent': 'dashboard-datasync',
                **({} if body is None else {'Content-Type': 'application/json'}),
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                payload = response.read()
        except urllib.error.HTTPError as error:
            message = error.read().decode(errors='replace')[:300]
            reset_at = _rate_limit_reset(error)
            if error.code in (403, 429) and reset_at is not None:
                raise RateLimited(error.code, message, reset_at) from None
            if error.code == 422 and method == 'PATCH' and path.startswith('git/refs/'):
                raise NotFastForward(error.code, message) from None
            raise GitHubError(error.code, message) from None
        return payload if raw else json.loads(payload)

    def head(self, branch: str) -> Commit:
        sha = self._send('GET', f'git/ref/heads/{branch}')['object']['sha']
        return Commit(sha=sha, tree=self._send('GET', f'git/commits/{sha}')['tree']['sha'])

    def tree(self, tree_sha: str) -> dict[str, Blob]:
        tree = self._send('GET', f'git/trees/{tree_sha}?recursive=1')
        if tree.get('truncated'):
            raise GitHubError(200, f'tree {tree_sha} is too large to list in one call')
        return {entry['path']: Blob(sha=entry['sha'], mode=entry['mode'])
                for entry in tree['tree'] if entry['type'] == 'blob'}

    def blob(self, sha: str) -> bytes:
        return base64.b64decode(self._send('GET', f'git/blobs/{sha}')['content'])

    def archive(self, commit_sha: str) -> dict[str, bytes]:
        files = {}
        with tarfile.open(fileobj=io.BytesIO(self._send('GET', f'tarball/{commit_sha}', raw=True)), mode='r:gz') as tar:
            for member in tar:
                if member.isfile():
                    files[str(PurePosixPath(*PurePosixPath(member.name).parts[1:]))] = tar.extractfile(member).read()
        return files

    def _entry(self, change: Change) -> dict:
        entry = {'path': change.path, 'mode': change.mode, 'type': 'blob'}
        if change.data is None:
            return {**entry, 'sha': None}
        try:
            return {**entry, 'content': change.data.decode('utf-8')}
        except UnicodeDecodeError:
            sha = self._send('POST', 'git/blobs', {'content': base64.b64encode(change.data).decode(), 'encoding': 'base64'})['sha']
            return {**entry, 'sha': sha}

    def commit(self, base: Commit, changes: list[Change], message: str, parents: list[str]) -> Commit:
        tree = (self._send('POST', 'git/trees', {'base_tree': base.tree, 'tree': [self._entry(c) for c in changes]})['sha']
                if changes else base.tree)
        sha = self._send('POST', 'git/commits', {'message': message, 'tree': tree, 'parents': parents})['sha']
        return Commit(sha=sha, tree=tree)

    def move(self, branch: str, sha: str) -> None:
        self._send('PATCH', f'git/refs/heads/{branch}', {'sha': sha, 'force': False})
