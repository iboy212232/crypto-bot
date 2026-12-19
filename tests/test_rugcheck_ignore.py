"""RUGCHECK_IGNORE zdejmuje tylko zaznaczone flagi danger."""

from unittest.mock import patch

import dex_bot
import settings_admin


def test_only_ignored_risks_stop_blocking():
    report = {"risks": [{"name": "Top 10 holders high ownership", "level": "danger"},
                        {"name": "Single holder ownership", "level": "danger"}]}
    with patch.object(dex_bot, "get_json", return_value=report):
        check = dex_bot.LiveSource()._rugcheck
        for ignored, ok in ((set(), False), ({"top 10 holders high ownership"}, False),
                            ({"top 10 holders high ownership", "single holder ownership"}, True)):
            with patch.object(dex_bot, "RUGCHECK_IGNORE", ignored):
                assert check("m")[0] is ok, ignored


def test_setting_keys_match_the_bot():
    keys = ",".join(dex_bot.RUGCHECK_RISKS)
    assert settings_admin.validate("RUGCHECK_IGNORE", keys) == keys
    assert settings_admin.validate("RUGCHECK_IGNORE", "") == ""
