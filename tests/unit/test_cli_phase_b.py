"""Unit tests for Phase B CLI commands (`export` and `regression-check`)."""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import uuid4

from typer.testing import CliRunner

from evalbench import cli
from evalbench.schemas.comparison import RegressionGateResult

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

    from evalbench.config import Settings
    from evalbench.schemas.export import ExportFormat

runner = CliRunner()


def test_cli_export_validation_and_file_output(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@localhost:5432/db")
    bad = runner.invoke(cli.app, ["export"])
    assert bad.exit_code == 2

    async def _fake_export(
        *,
        run_id: object,
        comparison_id: object,
        export_format: ExportFormat,
        settings: Settings,
    ) -> str:
        _ = (run_id, comparison_id, export_format, settings)
        return '{"ok":true}'

    monkeypatch.setattr(cli, "_run_export", _fake_export)
    out_file = tmp_path / "run.json"
    res = runner.invoke(
        cli.app,
        ["export", "--run-id", str(uuid4()), "--format", "json", "--output", str(out_file)],
    )
    assert res.exit_code == 0
    assert out_file.read_text(encoding="utf-8") == '{"ok":true}'


def test_cli_regression_check_exit_codes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@localhost:5432/db")

    async def _fail_gate(**_kwargs: object) -> tuple[bool, str]:
        gate = RegressionGateResult(
            passed=False,
            comparison_id=uuid4(),
            regressed_total=2,
            max_pass_rate_drop=0.25,
            breaches=("Exceeded regression limit",),
        )
        return False, gate.model_dump_json()

    monkeypatch.setattr(cli, "_run_regression_check", _fail_gate)
    res_fail = runner.invoke(
        cli.app,
        [
            "regression-check",
            "--baseline",
            str(uuid4()),
            "--candidate",
            str(uuid4()),
            "--max-regressions",
            "0",
        ],
    )
    assert res_fail.exit_code == 1
    assert '"passed":false' in res_fail.stdout.replace(" ", "")

    async def _pass_gate(**_kwargs: object) -> tuple[bool, str]:
        gate = RegressionGateResult(
            passed=True,
            comparison_id=uuid4(),
            regressed_total=0,
            max_pass_rate_drop=0.0,
            breaches=(),
        )
        return True, gate.model_dump_json()

    monkeypatch.setattr(cli, "_run_regression_check", _pass_gate)
    res_pass = runner.invoke(
        cli.app,
        ["regression-check", "--baseline", str(uuid4()), "--candidate", str(uuid4())],
    )
    assert res_pass.exit_code == 0
