import time
from unittest import mock

from oca_github_bot import github
from oca_github_bot.utils import hide_secrets

from .common import set_config


def _clear():
    github._installation_tokens.clear()


def test_pat_mode():
    _clear()
    with set_config(GITHUB_TOKEN="pat", GITHUB_APP_ID=None):
        assert not github.is_app_mode()
        assert github.get_token("OCA") == "pat"


def test_app_token_cached_and_refreshed():
    _clear()
    with (
        set_config(GITHUB_APP_ID="1", GITHUB_APP_PRIVATE_KEY="key"),
        mock.patch.object(github, "_fetch_installation_token") as fetch,
    ):
        fetch.return_value = ("tok1", time.time() + 3600)
        assert github.get_token("OCA") == "tok1"
        assert github.get_token("oca") == "tok1"
        assert fetch.call_count == 1
        # about to expire: renewed
        github._installation_tokens["oca"] = ("old", time.time() + 10)
        assert github.get_token("OCA") == "tok1"
        assert fetch.call_count == 2


def test_hide_installation_tokens():
    _clear()
    with set_config(GITHUB_TOKEN=None):
        github._installation_tokens["oca"] = ("secret", time.time() + 3600)
        assert hide_secrets("https://x-access-token:secret@github.com") == (
            "https://x-access-token:***@github.com"
        )
    _clear()
