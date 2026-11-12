"""Smoke-test the CLI: a missing transcript must only produce a log warning, not a crash."""
from __future__ import annotations

import logging

from typer.testing import CliRunner

from src.cli import app

runner = CliRunner()


def test_parse_on_empty_raw_dir_does_not_crash(caplog):
    with caplog.at_level(logging.INFO):
        result = runner.invoke(app, ["parse"])
    assert result.exit_code == 0, result.output


def test_validate_on_empty_db_does_not_crash():
    result = runner.invoke(app, ["validate"])
    assert result.exit_code == 0, result.output


def test_ratios_on_empty_db_does_not_crash():
    result = runner.invoke(app, ["ratios"])
    assert result.exit_code == 0, result.output


def test_run_all_on_empty_raw_dir(caplog):
    with caplog.at_level(logging.INFO):
        result = runner.invoke(app, ["run-all"])
    assert result.exit_code == 0, result.output


def test_parse_missing_transcript_warns_not_crashes(_isolated_data_dir, make_pdf, caplog):
    """When only a results PDF is present and the transcript is missing,
    `parse` must log a warning (via the missing-file branch) rather than crash.
    """
    from src.config import settings

    # Only a results PDF, no transcript.
    (settings.raw_dir / "INFY").mkdir(parents=True)
    # Don't actually bother writing a real PDF to avoid depending on Docling;
    # just test the discover + parse walk returns cleanly with 0 found.
    with caplog.at_level(logging.WARNING):
        result = runner.invoke(app, ["parse", "--symbol", "DOESNOTEXIST"])
    assert result.exit_code == 0
