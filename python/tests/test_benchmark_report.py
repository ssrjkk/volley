"""Hermetic JSON-report checks: no benchmarks or workload are executed."""

import json
from pathlib import Path
import runpy
import subprocess
import sys
from typing import TextIO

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


@pytest.mark.parametrize("spell_alias", [False, True])
def test_save_baseline_preserves_source_report_on_path_collision(
    tmp_path: Path, spell_alias: bool
) -> None:
    script = Path(__file__).resolve().parents[2] / "scripts" / "benchmark_compare.py"
    source = tmp_path / "run.json"
    original = json.dumps(
        {
            "context": {"label": "preserve raw run details"},
            "benchmarks": [
                {
                    "name": "fixture_median",
                    "run_type": "aggregate",
                    "aggregate_name": "median",
                    "real_time": 5,
                    "time_unit": "ms",
                    "iterations": 3,
                }
            ],
        }
    ).encode()
    source.write_bytes(original)
    (tmp_path / "subdir").mkdir()
    destination = tmp_path / "subdir" / ".." / source.name if spell_alias else source
    result = subprocess.run(
        [
            sys.executable,
            str(script),
            "--current",
            str(source),
            "--save-baseline",
            str(destination),
        ],
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert result.returncode == 3, result.stdout + result.stderr
    assert "destination is the current report" in result.stderr
    assert source.read_bytes() == original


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
    ("arguments", "diagnostic"),
    [
        (["--min-ns", "-1"], "finite and nonnegative"),
        (["--tolerance", "invalid"], "--tolerance"),
        (["--min-typo", "1"], "unrecognized arguments"),
        (["--ignore-regex", "["], "--ignore-regex"),
    ],
)
def test_invalid_cli_options_never_request_baseline_regeneration_or_report_regression(
    tmp_path: Path, arguments: list[str], diagnostic: str
) -> None:
    result = _compare(tmp_path, 1_000_000, "ns", 1_000_000, *arguments)
    # The CI caller interprets 2 as permission to regenerate its baseline.
    # Exit 1 is reserved for an actual measured regression.
    assert result.returncode == 3, result.stdout + result.stderr
    assert diagnostic in result.stderr
    assert "Traceback" not in result.stderr
    assert "PASS:" not in result.stdout
    assert "REGRESS" not in result.stdout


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


@pytest.mark.parametrize("existing", [False, True])
@pytest.mark.parametrize("failure", ["encoding", "replace"])
def test_save_baseline_is_atomic_on_write_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, existing: bool, failure: str
) -> None:
    make_baseline = runpy.run_path(
        str(Path(__file__).resolve().parents[2] / "scripts" / "benchmark_compare.py")
    )["write_baseline"]
    destination = tmp_path / "baseline.json"
    original = b'{"benchmarks":{"existing":1000000}}'
    if existing:
        destination.write_bytes(original)

    def fail_dump(_obj: object, stream: TextIO, **_kwargs: object) -> None:
        stream.write('{"benchmarks":')
        raise OSError("disk full")

    def fail_replace(_path: Path, _target: Path) -> Path:
        raise OSError("replace failed")

    with monkeypatch.context() as context:
        if failure == "encoding":
            context.setattr(json, "dump", fail_dump)
        else:
            context.setattr(Path, "replace", fail_replace)
        with pytest.raises(OSError):
            make_baseline(str(destination), {"replacement": 2_000_000})

    if existing:
        assert destination.read_bytes() == original
        assert list(tmp_path.iterdir()) == [destination]
    else:
        assert not destination.exists()
        assert not list(tmp_path.iterdir())

    make_baseline(str(destination), {"replacement": 2_000_000})
    assert json.loads(destination.read_text(encoding="utf-8"))["benchmarks"] == {
        "replacement": 2_000_000
    }
    assert list(tmp_path.iterdir()) == [destination]


def test_save_baseline_reports_output_error_without_success(tmp_path: Path) -> None:
    current = tmp_path / "current.json"
    baseline = tmp_path / "missing_directory" / "baseline.json"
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
    script = Path(__file__).resolve().parents[2] / "scripts" / "benchmark_compare.py"
    result = subprocess.run(
        [sys.executable, str(script), "--current", str(current), "--save-baseline", str(baseline)],
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert result.returncode == 3, result.stdout + result.stderr
    assert "could not save benchmark baseline" in result.stderr
    assert "baseline written" not in result.stdout
    assert not baseline.exists()


@pytest.mark.parametrize("option", ["--baseline", "--save-baseline"])
@pytest.mark.parametrize("failed", [False, True])
def test_failed_iteration_cannot_certify_a_partial_report(
    tmp_path: Path, option: str, failed: bool
) -> None:
    current = tmp_path / "current.json"
    baseline = tmp_path / "baseline.json"
    original = b'{"benchmarks":{"ok_median":1000,"other_median":2000}}'
    baseline.write_bytes(original)
    current.write_text(
        json.dumps(
            [
                {
                    "name": "ok_median",
                    "run_type": "aggregate",
                    "aggregate_name": "median",
                    "real_time": 1000,
                },
                {
                    "name": "other",
                    "run_type": "iteration",
                    **(
                        {"error_occurred": True, "error_message": "failed fixture"}
                        if failed
                        else {"skipped": True, "skip_message": "optional fixture"}
                    ),
                },
            ]
        ),
        encoding="utf-8",
    )
    script = Path(__file__).resolve().parents[2] / "scripts" / "benchmark_compare.py"
    result = subprocess.run(
        [sys.executable, str(script), "--current", str(current), option, str(baseline)],
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert result.returncode == (3 if failed else 0), result.stdout + result.stderr
    if failed:
        assert "other" in result.stderr
        assert "PASS:" not in result.stdout
        assert "baseline written" not in result.stdout
        assert baseline.read_bytes() == original


@pytest.mark.parametrize(
    ("duplicate", "option", "expected"),
    [
        ("current", "--baseline", 3),
        ("current", "--save-baseline", 3),
        ("baseline", "--baseline", 3),
        ("none", "--baseline", 0),
        ("none", "--save-baseline", 0),
    ],
)
def test_ambiguous_json_report_keys_cannot_certify_comparison(
    tmp_path: Path, duplicate: str, option: str, expected: int
) -> None:
    current = tmp_path / "current.json"
    baseline = tmp_path / "baseline.json"
    duration = '"real_time": 1000000'
    baseline_duration = '"fixture_median": 1000000'
    if duplicate == "current":
        # Last-value JSON parsing silently hides a different sample.
        duration = '"real_time": 2000000, ' + duration
    if duplicate == "baseline":
        baseline_duration = '"fixture_median": 500000, ' + baseline_duration
    current.write_text(
        '[{"name":"fixture_median","run_type":"aggregate",'
        '"aggregate_name":"median",' + duration + "}]",
        encoding="utf-8",
    )
    original = ('{"benchmarks":{' + baseline_duration + "}}").encode("utf-8")
    baseline.write_bytes(original)
    script = Path(__file__).resolve().parents[2] / "scripts" / "benchmark_compare.py"
    result = subprocess.run(
        [sys.executable, str(script), "--current", str(current), option, str(baseline)],
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert result.returncode == expected, result.stdout + result.stderr
    if expected != 0:
        assert "duplicate" in result.stderr
        assert "PASS:" not in result.stdout
        assert "baseline written" not in result.stdout
        assert baseline.read_bytes() == original
    elif option == "--baseline":
        assert "PASS: 1 benchmark(s)" in result.stdout
    else:
        assert json.loads(baseline.read_text(encoding="utf-8"))["benchmarks"] == {
            "fixture_median": 1_000_000
        }


@pytest.mark.parametrize("option", ["--baseline", "--save-baseline"])
@pytest.mark.parametrize(
    ("aggregate_unit", "expected"), [(None, 0), ("time", 0), ("percentage", 3), ("unknown", 3)]
)
def test_median_is_not_a_latency_sample_when_aggregate_unit_is_non_time(
    tmp_path: Path, option: str, aggregate_unit: str | None, expected: int
) -> None:
    current = tmp_path / "current.json"
    baseline = tmp_path / "baseline.json"
    original = b'{"benchmarks":{"fixture_median":50}}'
    baseline.write_bytes(original)
    row = {
        "name": "fixture_median",
        "run_type": "aggregate",
        "aggregate_name": "median",
        "real_time": 50,
        "time_unit": "ns",
    }
    if aggregate_unit is not None:
        row["aggregate_unit"] = aggregate_unit
    current.write_text(json.dumps({"benchmarks": [row]}), encoding="utf-8")
    script = Path(__file__).resolve().parents[2] / "scripts" / "benchmark_compare.py"
    result = subprocess.run(
        [sys.executable, str(script), "--current", str(current), option, str(baseline)],
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert result.returncode == expected, result.stdout + result.stderr
    if expected == 3:
        assert "aggregate unit" in result.stderr
        assert "PASS:" not in result.stdout
        assert "baseline written" not in result.stdout
        assert baseline.read_bytes() == original
    elif option == "--baseline":
        assert "PASS: 1 benchmark(s)" in result.stdout
    else:
        assert json.loads(baseline.read_text(encoding="utf-8"))["benchmarks"] == {
            "fixture_median": 50
        }
