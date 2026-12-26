"""`keymap-align update` and the update notice share one pyselfupdate config."""

from pyselfupdate import Config
from typer.testing import CliRunner

from keymap_align import cli


def test_update_check_flag_reaches_run_update_and_skips_the_notice_it_would_duplicate(monkeypatch):
    calls = []
    monkeypatch.setattr(cli, 'run_update', lambda config, **kwargs: calls.append(kwargs))
    notices: list[Config] = []
    monkeypatch.setattr(cli, 'notify', notices.append)

    result = CliRunner().invoke(cli.app, ['update', '--check'])
    CliRunner().invoke(cli.app, ['layouts', 'list'])

    assert result.exit_code == 0
    assert calls == [{'check_only': True}]
    assert notices == [cli.UPDATE_CONFIG]
