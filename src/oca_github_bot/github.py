# Copyright (c) ACSONE SA/NV 2018-2019
# Distributed under the MIT License (http://opensource.org/licenses/MIT).

import functools
import logging
import os
import shutil
import tempfile
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

import appdirs
import github3
import jwt
import requests
from celery.exceptions import Retry

from . import config
from .process import CalledProcessError, call, check_call, check_output
from .utils import retry_on_exception

_logger = logging.getLogger(__name__)


_GITHUB_API = "https://api.github.com"
# Renew installation tokens when they expire in less than this many seconds
_TOKEN_REFRESH_MARGIN = 300

_installation_tokens = {}  # org (lower case) -> (token, expires_at timestamp)
_installation_tokens_lock = threading.Lock()


def _app_private_key():
    if config.GITHUB_APP_PRIVATE_KEY:
        return config.GITHUB_APP_PRIVATE_KEY.replace("\\n", "\n")
    if config.GITHUB_APP_PRIVATE_KEY_PATH:
        return Path(config.GITHUB_APP_PRIVATE_KEY_PATH).read_text()
    return None


def is_app_mode():
    """True if the bot must authenticate as a GitHub App."""
    return bool(config.GITHUB_APP_ID and _app_private_key())


def _app_jwt():
    now = int(time.time())
    payload = {"iat": now - 60, "exp": now + 9 * 60, "iss": str(config.GITHUB_APP_ID)}
    return jwt.encode(payload, _app_private_key(), algorithm="RS256")


def _app_request(method, path, **kwargs):
    headers = {
        "Authorization": f"Bearer {_app_jwt()}",
        "Accept": "application/vnd.github+json",
    }
    return requests.request(
        method, _GITHUB_API + path, headers=headers, timeout=30, **kwargs
    )


def _fetch_installation_token(org):
    """Return (token, expires_at) for the App installation of ``org``."""
    for kind in ("orgs", "users"):
        r = _app_request("GET", f"/{kind}/{org}/installation")
        if r.status_code != 404:
            break
    r.raise_for_status()
    installation_id = r.json()["id"]
    r = _app_request("POST", f"/app/installations/{installation_id}/access_tokens")
    r.raise_for_status()
    data = r.json()
    expires_at = datetime.fromisoformat(data["expires_at"].replace("Z", "+00:00"))
    return data["token"], expires_at.timestamp()


def get_token(org):
    """Return a GitHub token valid for ``org``.

    With a GitHub App, this is a (cached) installation token, otherwise
    the personal access token.
    """
    if not is_app_mode():
        return config.GITHUB_TOKEN
    key = org.lower()
    with _installation_tokens_lock:
        cached = _installation_tokens.get(key)
        if cached and cached[1] - time.time() > _TOKEN_REFRESH_MARGIN:
            return cached[0]
        token, expires_at = _fetch_installation_token(org)
        _installation_tokens[key] = (token, expires_at)
        return token


def known_tokens():
    """All the tokens currently in use, to be hidden from logs."""
    tokens = [config.GITHUB_TOKEN]
    with _installation_tokens_lock:
        tokens.extend(t for t, _ in _installation_tokens.values())
    return [t for t in tokens if t]


def git_url_with_token(org, repo, token=None):
    token = token or get_token(org)
    return f"https://x-access-token:{token}@github.com/{org}/{repo}"


@contextmanager
def login(org):
    """GitHub login as decorator so a pool can be implemented later."""
    yield github3.login(token=get_token(org))


@contextmanager
def repository(org, repo):
    with login(org) as gh:
        yield gh.repository(org, repo)


def gh_call(func, *args, **kwargs):
    """Intercept GitHub call to wait when the API rate limit is reached."""
    try:
        return func(*args, **kwargs)
    except github3.exceptions.ForbiddenError as e:
        if not e.response.headers.get("X-RateLimit-Remaining", 1):
            raise Retry(
                message="Retry task after rate limit reset",
                exc=e,
                when=e.response.headers.get("X-RateLimit-Reset"),
            ) from e
        raise


def gh_date(d):
    return d.isoformat()


def gh_datetime(utc_dt):
    return utc_dt.isoformat()[:19] + "+00:00"


class BranchNotFoundError(RuntimeError):
    pass


@contextmanager
def temporary_clone(org, repo, branch):
    """context manager that clones a git branch into a tremporary directory,
    and yields the temp dir name, with cache"""
    # init cache directory
    cache_dir = appdirs.user_cache_dir("oca-mqt")
    repo_cache_dir = os.path.join(cache_dir, "github.com", org.lower(), repo.lower())
    if not os.path.isdir(repo_cache_dir):
        os.makedirs(repo_cache_dir)
        check_call(["git", "init", "--bare"], cwd=repo_cache_dir)
    repo_url = f"https://github.com/{org}/{repo}"
    repo_url_with_token = git_url_with_token(org, repo)
    # fetch all branches into cache
    fetch_cmd = [
        "git",
        "fetch",
        "--quiet",
        "--force",
        "--prune",
        repo_url,
        "refs/heads/*:refs/heads/*",
    ]
    retry_on_exception(
        functools.partial(check_call, fetch_cmd, cwd=repo_cache_dir),
        "error: cannot lock ref",
        sleep_time=10.0,
    )
    # check if branch exist
    branches = check_output(["git", "branch"], cwd=repo_cache_dir)
    branches = [b.strip() for b in branches.split()]
    if branch not in branches:
        raise BranchNotFoundError()
    # clone to temp dir, with --reference to cache
    tempdir = tempfile.mkdtemp()
    try:
        clone_cmd = [
            "git",
            "clone",
            "--quiet",
            "--reference",
            repo_cache_dir,
            "--branch",
            branch,
            "--",
            repo_url,
            tempdir,
        ]
        check_call(clone_cmd, cwd=".")
        if config.GIT_NAME:
            check_call(["git", "config", "user.name", config.GIT_NAME], cwd=tempdir)
        if config.GIT_EMAIL:
            check_call(["git", "config", "user.email", config.GIT_EMAIL], cwd=tempdir)
        check_call(
            ["git", "remote", "set-url", "--push", "origin", repo_url_with_token],
            cwd=tempdir,
        )
        yield tempdir
    finally:
        shutil.rmtree(tempdir)


def git_push_if_needed(remote, branch, cwd=None):
    """
    Push current HEAD to remote branch.

    Return True if push succeeded, False if there was nothing to push.
    Raises a celery Retry exception in case of non-fast-forward push.
    """
    r = call(["git", "diff", "--quiet", "--exit-code", remote + "/" + branch], cwd=cwd)
    if r == 0:
        return False
    try:
        check_call(["git", "push", remote, branch], cwd=cwd, log_error=False)
    except CalledProcessError as e:
        if "non-fast-forward" in e.output:
            raise Retry(
                exc=e,
                message="Retrying because a non-fast-forward git push was attempted.",
            ) from e
        else:
            _logger.error(
                f"command {e.cmd} failed with return code {e.returncode} "
                f"and output:\n{e.output}"
            )
            raise
    return True


def github_user_can_push(gh_repo, username):
    for collaborator in gh_call(gh_repo.collaborators):
        if username == collaborator.login and collaborator.permissions.get("push"):
            return True
    return False


def git_get_head_sha(cwd):
    """Get the sha of the git HEAD in current directory"""
    return check_output(["git", "rev-parse", "HEAD"], cwd=cwd).strip()


def git_get_current_branch(cwd):
    return check_output(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=cwd).strip()


def git_commit_if_needed(glob_pattern, msg, cwd):
    files = [p.absolute() for p in Path(cwd).glob(glob_pattern)]
    if not files:
        return  # no match nothing to commit
    check_call(["git", "add", *files], cwd=cwd)
    if call(["git", "diff", "--cached", "--quiet", "--exit-code"], cwd=cwd) == 0:
        return  # nothing added
    return check_call(["git", "commit", "-m", msg], cwd=cwd)
