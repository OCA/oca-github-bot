# Copyright 2026 Moduon Team S.L.
# Distributed under the MIT License (http://opensource.org/licenses/MIT).

import pytest

from oca_github_bot.webhooks import on_pr_open_mention_maintainer

from .common import EventMock


def _event(draft):
    return EventMock(
        data={
            "repository": {"full_name": "OCA/some-repo"},
            "pull_request": {"number": 1, "draft": draft},
        }
    )


@pytest.mark.asyncio
async def test_mention_maintainer_ready_pr(mocker):
    delay = mocker.patch(
        "oca_github_bot.webhooks.on_pr_open_mention_maintainer.mention_maintainer.delay"
    )
    await on_pr_open_mention_maintainer.on_pr_open_mention_maintainer(_event(False))
    delay.assert_called_once_with("OCA", "some-repo", 1)


@pytest.mark.asyncio
async def test_no_mention_maintainer_draft_pr(mocker):
    delay = mocker.patch(
        "oca_github_bot.webhooks.on_pr_open_mention_maintainer.mention_maintainer.delay"
    )
    await on_pr_open_mention_maintainer.on_pr_open_mention_maintainer(_event(True))
    delay.assert_not_called()
