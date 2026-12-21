# Distributed under the MIT License (http://opensource.org/licenses/MIT).

from unittest import mock

import pytest

from oca_github_bot.tasks import first_contribution as fc
from oca_github_bot.webhooks import on_pr_open_first_contribution as webhook

from .common import EventMock


def _gh(files):
    """GitHub mock where `files` maps 'org/repo' to the message file content."""

    def repository(org, repo):
        content = files.get(f"{org}/{repo}")
        gh_repo = mock.Mock(default_branch="main")
        if content is None:
            gh_repo.file_contents.side_effect = Exception("404")
        else:
            gh_repo.file_contents.return_value.decoded = content.encode()
        return gh_repo

    gh = mock.Mock()
    gh.repository.side_effect = repository
    return gh


def test_get_message_repo():
    gh = _gh({"OCA/repo": "Hi {author}", "OCA/.github": "org"})
    assert fc.get_message(gh, "OCA", "repo", "16.0") == "Hi {author}"


def test_get_message_org_fallback():
    gh = _gh({"OCA/.github": "org"})
    assert fc.get_message(gh, "OCA", "repo", "16.0") == "org"


def test_get_message_none():
    assert fc.get_message(_gh({}), "OCA", "repo", "16.0") is None


def _run(mocker, files, prs=1):
    gh = _gh(files)
    gh.search_issues.return_value = [mock.Mock()] * prs
    gh.pull_request.return_value.user.login = "jane"
    gh.pull_request.return_value.base.ref = "16.0"
    login = mocker.patch("oca_github_bot.github.login")
    login.return_value.__enter__.return_value = gh
    fc.first_contribution("OCA", "repo", 1)
    return gh.pull_request.return_value


def test_label_and_comment(mocker):
    gh_pr = _run(mocker, {"OCA/repo": "Hi @{author}"})
    gh_pr.issue.return_value.add_labels.assert_called_once_with(
        "First Time Contribution"
    )
    gh_pr.create_comment.assert_called_once_with("Hi @jane")


def test_not_first_contribution(mocker):
    gh_pr = _run(mocker, {"OCA/repo": "Hi"}, prs=2)
    gh_pr.issue.return_value.add_labels.assert_not_called()
    gh_pr.create_comment.assert_not_called()


def test_label_without_message(mocker):
    gh_pr = _run(mocker, {})
    gh_pr.issue.return_value.add_labels.assert_called_once()
    gh_pr.create_comment.assert_not_called()


@pytest.mark.asyncio
async def test_webhook(mocker):
    delay = mocker.patch(
        "oca_github_bot.webhooks.on_pr_open_first_contribution.first_contribution.delay"
    )
    event = EventMock(
        data={
            "repository": {"full_name": "OCA/repo"},
            "pull_request": {"number": 5},
        }
    )
    await webhook.on_pr_open_first_contribution(event, None)
    delay.assert_called_once_with("OCA", "repo", 5)
