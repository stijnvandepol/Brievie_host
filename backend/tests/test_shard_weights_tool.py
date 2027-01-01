"""tools/dev/shard_weights.py: seconds per test file from the log of a CI run."""

import importlib.util
from pathlib import Path
from types import ModuleType

TOOL = Path(__file__).resolve().parents[2] / "tools" / "dev" / "shard_weights.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("shard_weights_under_test", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


tool = _load()


def line(shard: int, time: str, text: str) -> str:
    return f"backend-tests ({shard}/6)\tUNKNOWN STEP\t2026-12-27T{time}Z {text}\n"


def test_a_file_takes_the_time_since_the_line_before_it() -> None:
    log = [
        line(1, "11:40:00.0000000", "collected 9 items / 4 deselected / 5 selected"),
        line(1, "11:40:00.1000000", ""),
        line(1, "11:40:02.5000000", "tests/test_a.py ..s.          [ 80%]"),
        line(1, "11:40:03.0000000", "tests/perf/test_b.py .        [100%]"),
    ]
    assert tool.file_seconds(log) == {"tests/test_a.py": 2.5, "tests/perf/test_b.py": 0.5}


def test_a_long_file_goes_on_and_a_file_that_comes_back_is_added_up() -> None:
    log = [
        line(1, "11:40:00.0000000", "collected 9 items"),
        line(1, "11:40:02.0000000", "tests/test_a.py ............. [ 40%]"),
        line(1, "11:40:05.0000000", ".....                         [ 60%]"),
        line(1, "11:40:06.0000000", "                              [ 60%]"),
        line(1, "11:40:07.0000000", "tests/test_b.py .             [ 80%]"),
        line(1, "11:40:11.0000000", "tests/test_a.py .             [100%]"),
    ]
    assert tool.file_seconds(log) == {"tests/test_a.py": 10.0, "tests/test_b.py": 1.0}


def test_shards_are_timed_apart_and_other_lines_do_not_count() -> None:
    log = [
        line(1, "11:40:00.0000000", "collected 9 items"),
        line(2, "11:41:00.0000000", "collected 9 items"),
        line(1, "11:42:00.0000000", "tests/test_a.py .             [100%]"),
        line(2, "11:41:01.0000000", "tests/test_b.py .             [100%]"),
        line(1, "11:43:00.0000000", "1.65s call     tests/test_a.py::test_x[one]"),
        "web\tUNKNOWN STEP\t2026-12-27T11:44:00.0000000Z tests/test_c.py . [100%]\n",
    ]
    assert tool.file_seconds(log) == {"tests/test_a.py": 120.0, "tests/test_b.py": 1.0}


def test_several_runs_give_the_median_and_never_zero() -> None:
    runs = [
        {"tests/test_b.py": 1.0, "tests/test_a.py": 0.01},
        {"tests/test_b.py": 9.0},
        {"tests/test_b.py": 2.04},
    ]
    assert tool.weights(runs) == {"tests/test_a.py": 0.1, "tests/test_b.py": 2.0}
    assert list(tool.weights(runs)) == ["tests/test_a.py", "tests/test_b.py"]
