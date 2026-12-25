# Distributed under the MIT License (http://opensource.org/licenses/MIT).

import logging

from ..router import router
from ..tasks.first_contribution import first_contribution

_logger = logging.getLogger(__name__)


@router.register("pull_request", action="opened")
async def on_pr_open_first_contribution(event, *args, **kwargs):
    """
    Whenever a PR is opened, label it and welcome the author
    if it is the first PR of the author in the repository.
    """
    org, repo = event.data["repository"]["full_name"].split("/")
    first_contribution.delay(org, repo, event.data["pull_request"]["number"])
