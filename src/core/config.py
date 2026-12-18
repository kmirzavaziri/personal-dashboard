import os
import re
from dataclasses import dataclass
from pathlib import Path


USER_ENV_FILE = Path.home() / '.config' / 'dashboard' / 'env'


def _user_env_file() -> dict[str, str]:
    if not USER_ENV_FILE.exists():
        return {}
    pairs = (line.removeprefix('export ').split('=', 1) for line in USER_ENV_FILE.read_text().splitlines())
    return {key.strip(): value.strip().strip('"\'') for key, value in (pair for pair in pairs if len(pair) == 2)}


def _flag(value: str | None, default: bool) -> bool:
    if value is None:
        return default
    return value.strip().lower() in ('1', 'true', 'yes', 'on')


@dataclass(frozen=True)
class Config:
    repo_root: Path
    src: Path
    main: Path
    templates: Path
    db: Path
    storage: Path
    images: Path
    health_db: Path
    styling_db: Path
    expenses_db: Path

    data_dir: Path
    data_repo: str | None
    data_token: str | None
    data_branch: str
    enable_mac: bool
    mac_host: str | None
    allowed_email: str | None
    api_token: str | None
    oauth_client_id: str | None
    oauth_client_secret: str | None
    api_public_url: str | None
    telegram_bot_token: str | None
    webhook_secret: str | None
    cf_proxy_secret: str | None
    web_hosts: tuple[str, ...]
    git_sha: str | None
    dashboard_api_url: str | None
    dashboard_api_token: str | None

    @classmethod
    def default(cls) -> 'Config':
        return cls.from_env({**_user_env_file(), **os.environ})

    @classmethod
    def from_env(cls, env: dict | None = None) -> 'Config':
        env = os.environ if env is None else env
        src = Path(__file__).parent.parent
        repo_root = src.parent
        db = Path(env.get('DB_ROOT') or repo_root / 'db').expanduser()
        storage = Path(env.get('STORAGE_ROOT') or repo_root / 'storage').expanduser()
        data_repo = env.get('DATA_REPO') or None
        if data_repo and not re.fullmatch(r'[\w.-]+/[\w.-]+', data_repo):
            raise ValueError(f'DATA_REPO must be owner/name, got {data_repo!r}')
        if data_repo and not env.get('DATA_TOKEN'):
            raise ValueError('DATA_REPO is set but DATA_TOKEN is not')
        return cls(
            repo_root=repo_root,
            src=src,
            main=repo_root / 'main.py',
            templates=src / 'core' / 'web' / 'templates',
            db=db,
            storage=storage,
            images=storage / 'images',
            health_db=db / 'health',
            styling_db=db / 'styling',
            expenses_db=db / 'expenses',
            data_dir=Path(env.get('DATA_DIR') or db.parent).expanduser(),
            data_repo=data_repo,
            data_token=env.get('DATA_TOKEN') or None,
            data_branch=env.get('DATA_BRANCH') or 'main',
            enable_mac=_flag(env.get('ENABLE_MAC'), True),
            mac_host=env.get('MAC_HOST') or None,
            allowed_email=env.get('ALLOWED_EMAIL') or None,
            api_token=env.get('API_TOKEN') or None,
            oauth_client_id=env.get('OAUTH_CLIENT_ID') or None,
            oauth_client_secret=env.get('OAUTH_CLIENT_SECRET') or None,
            api_public_url=env.get('API_PUBLIC_URL') or None,
            telegram_bot_token=env.get('TELEGRAM_BOT_TOKEN') or None,
            webhook_secret=env.get('WEBHOOK_SECRET') or None,
            cf_proxy_secret=env.get('CF_PROXY_SECRET') or None,
            web_hosts=tuple(h.strip() for h in (env.get('WEB_HOSTS') or '').split(',') if h.strip()),
            git_sha=env.get('RENDER_GIT_COMMIT') or env.get('GIT_SHA') or None,
            dashboard_api_url=env.get('DASHBOARD_API_URL') or None,
            dashboard_api_token=env.get('DASHBOARD_API_TOKEN') or None,
        )
