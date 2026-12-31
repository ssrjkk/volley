"""Hermetic JSON-report checks: no benchmarks or workload are executed."""

import json
from pathlib import Path
import subprocess
import sys

import pytest


def _compare(
    tmp_path: Path,
    current_value: float | str,
    unit: str = "ns",
    baseline_value: float = 1_000_000,
    *extra_args: str,
) -> subprocess.CompletedProcess[str]:
    current = tmp_path / "current.json"
    baseline = tmp_path / "baseline.json"
    current.write_text(
        json.dumps(
            {
                "benchmarks": [
                    {
                        "name": "fixture_median",
                        "run_type": "aggregate",
                        "aggregate_name": "median",
                        "real_time": current_value,
                        "time_unit": unit,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    baseline.write_text(
        json.dumps({"benchmarks": {"fixture_median": baseline_value}}), encoding="utf-8"
    )
    script = Path(__file__).resolve().parents[2] / "scripts" / "benchmark_compare.py"
    return subprocess.run(
        [
            sys.executable,
            str(script),
            "--current",
            str(current),
            "--baseline",
            str(baseline),
            "--min-ns",
            "500000",
            *extra_args,
        ],
        capture_output=True,
        text=True,
        timeout=20,
    )


def test_current_milliseconds_are_compared_as_nanoseconds(tmp_path: Path) -> None:
    result = _compare(tmp_path, 2, "ms")
    assert result.returncode == 1, result.stdout + result.stderr
    assert "REGRESS" in result.stdout


@pytest.mark.parametrize("value", [float("nan"), float("inf"), 0, -1, True, "invalid"])
def test_invalid_duration_fails_the_report(tmp_path: Path, value: float | str) -> None:
    result = _compare(tmp_path, value)
    assert result.returncode == 3, result.stdout + result.stderr
    assert "invalid" in result.stderr.lower()


def test_unknown_time_unit_is_not_silently_accepted(tmp_path: Path) -> None:
    result = _compare(tmp_path, 1, "bogus")
    assert result.returncode == 3, result.stdout + result.stderr


def test_valid_microseconds_equal_nanosecond_baseline(tmp_path: Path) -> None:
    result = _compare(tmp_path, 1000, "us")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "PASS: 1 benchmark(s)" in result.stdout


def test_invalid_baseline_value_fails_the_report(tmp_path: Path) -> None:
    result = _compare(tmp_path, 1_000_000, baseline_value=float("nan"))
    assert result.returncode == 3, result.stdout + result.stderr


def test_save_baseline_normalizes_milliseconds(tmp_path: Path) -> None:
    current = tmp_path / "current.json"
    baseline = tmp_path / "baseline.json"
    current.write_text(
        json.dumps(
            [
                {
                    "name": "fixture_median",
                    "run_type": "aggregate",
                    "aggregate_name": "median",
                    "real_time": 2,
                    "time_unit": "ms",
                }
            ]
        ),
        encoding="utf-8",
    )
    script = Path(__file__).resolve().parents[2] / "scripts" / "benchmark_compare.py"
    result = subprocess.run(
        [sys.executable, str(script), "--current", str(current), "--save-baseline", str(baseline)],
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(baseline.read_text(encoding="utf-8"))["benchmarks"] == {
        "fixture_median": 2_000_000
    }


def test_no_eligible_comparisons_does_not_report_pass(tmp_path: Path) -> None:
    result = _compare(tmp_path, 1, "ns", baseline_value=1)
    assert result.returncode == 3, result.stdout + result.stderr
    assert "no comparable" in result.stderr.lower()
    assert "PASS:" not in result.stdout


@pytest.mark.parametrize("option", ["--min-ns", "--tolerance"])
@pytest.mark.parametrize("invalid", ["nan", "inf", "-1"])
def test_invalid_threshold_is_not_a_passing_report(
    tmp_path: Path, option: str, invalid: str
) -> None:
    result = _compare(tmp_path, 2_000_000, "ns", 1_000_000, option, invalid)
    assert result.returncode != 0, result.stdout + result.stderr
    assert "PASS:" not in result.stdout
    assert "finite" in result.stderr


@pytest.mark.parametrize(
    ("current", "tolerance", "expected"),
    [(1_000_000, "0", 0), (1_150_000, "15", 0), (1_150_001, "15", 1)],
)
def test_only_slowdowns_beyond_allowed_tolerance_fail(
    tmp_path: Path, current: int, tolerance: str, expected: int
) -> None:
    result = _compare(tmp_path, current, "ns", 1_000_000, "--tolerance", tolerance)
    assert result.returncode == expected, result.stdout + result.stderr


@pytest.mark.parametrize(
    ("document", "expected", "message"),
    [
        (None, 2, "not found"),
        ({"benchmarks": {}}, 2, "no benchmarks"),
        ({"benchmarks": {"unrelated_median": 1_000_000}}, 3, "no matching benchmarks"),
        ({}, 3, "invalid benchmark baseline"),
    ],
)
def test_only_missing_or_empty_baseline_requests_regeneration(
    tmp_path: Path, document: dict[str, dict[str, int]] | None, expected: int, message: str
) -> None:
    current = tmp_path / "current.json"
    baseline = tmp_path / "baseline.json"
    current.write_text(
        json.dumps(
            [
                {
                    "name": "fixture_median",
                    "run_type": "aggregate",
                    "aggregate_name": "median",
                    "real_time": 1_000_000,
                }
            ]
        ),
        encoding="utf-8",
    )
    if document is not None:
        baseline.write_text(json.dumps(document), encoding="utf-8")
    script = Path(__file__).resolve().parents[2] / "scripts" / "benchmark_compare.py"
    result = subprocess.run(
        [sys.executable, str(script), "--current", str(current), "--baseline", str(baseline)],
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert result.returncode == expected, result.stdout + result.stderr
    assert "PASS:" not in result.stdout
    assert message in result.stderr
