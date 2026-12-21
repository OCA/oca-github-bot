# Distributed under the MIT License (http://opensource.org/licenses/MIT).

from .. import config, github
from ..config import switchable
from ..queue import getLogger, task

_logger = getLogger(__name__)

MESSAGE_PATH = ".github/FIRST_CONTRIBUTION.md"


def _read_message(gh, org, repo, branch=None):
    try:
        gh_repo = gh.repository(org, repo)
        if gh_repo is None:
            return None
        branch = branch or gh_repo.default_branch
        file_contents = gh_repo.file_contents(MESSAGE_PATH, ref=branch)
    except Exception as e:  # noqa: BLE001
        _logger.debug("Could not read %s of %s/%s: %s", MESSAGE_PATH, org, repo, e)
        return None
    if file_contents is None:
        return None
    return file_contents.decoded.decode("utf-8").strip() or None


def get_message(gh, org, repo, branch):
    """Message from the repo, falling back to the one of the org `.github` repo."""
    return _read_message(gh, org, repo, branch) or _read_message(gh, org, ".github")


def is_first_contribution(gh, org, repo, author):
    """True if `author` has no other PR than the current one in the repository."""
    query = f"repo:{org}/{repo} type:pr author:{author}"
    prs = github.gh_call(lambda: list(gh.search_issues(query, number=2)))
    return len(prs) <= 1


@task()
@switchable("first_contribution")
def first_contribution(org, repo, pr, dry_run=False):
    with github.login() as gh:
        gh_pr = github.gh_call(gh.pull_request, org, repo, pr)
        if not is_first_contribution(gh, org, repo, gh_pr.user.login):
            return
        if config.FIRST_CONTRIBUTION_LABEL:
            if dry_run:
                _logger.info(f"DRY-RUN add {config.FIRST_CONTRIBUTION_LABEL} label")
            else:
                gh_issue = github.gh_call(gh_pr.issue)
                github.gh_call(gh_issue.add_labels, config.FIRST_CONTRIBUTION_LABEL)
        message = get_message(gh, org, repo, gh_pr.base.ref)
        if not message:
            return
        message = message.replace("{author}", gh_pr.user.login)
        if dry_run:
            _logger.info(f"DRY-RUN Comment {message}")
        else:
            github.gh_call(gh_pr.create_comment, message)
