"""The benchmark runner's own safety: what it may delete, where it may write, and what it may resume."""
import json
import os
import subprocess
import sys
from contextlib import nullcontext
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import pytest

BENCH = Path(__file__).resolve().parents[1] / "bench"
with pytest.MonkeyPatch.context() as imports:
    imports.syspath_prepend(str(BENCH))
    import run_step1

RUN = {"product_commit": "a" * 40, "manifest_product_commit": "b" * 40, "manifest_sha256": "c" * 64, "mode": "full",
       "procedure": run_step1.PROCEDURE}


def arguments(out, results="", data=""):
    return SimpleNamespace(out=str(out), results=str(results), data=str(data))


def test_only_a_run_disables_model_keys(monkeypatch):
    # Simulate a separate runner environment. Never remove credentials from the test process.
    environment = {"DUMMY_API_KEY": "synthetic", "SETTING": "preserved"}
    monkeypatch.setattr(os, "environ", environment)
    run_step1.discard_model_keys()
    assert environment == {"SETTING": "preserved"}


def test_results_must_be_named_and_hold_nothing_yet(tmp_path):
    with pytest.raises(SystemExit, match="--results is required"):
        run_step1.results_directory(arguments(tmp_path / "out"))

    target = tmp_path / "results"
    assert run_step1.results_directory(arguments(tmp_path / "out", target)) == target  # Not there yet.
    target.mkdir()
    assert run_step1.results_directory(arguments(tmp_path / "out", target)) == target  # Empty.

    (target / "summary.json").write_text('{"step": 1}')
    with pytest.raises(SystemExit, match="already holds files"):
        run_step1.results_directory(arguments(tmp_path / "out", target))
    assert (target / "summary.json").read_text() == '{"step": 1}'


def test_the_committed_step_1_results_are_never_a_report_target(tmp_path):
    with pytest.raises(SystemExit, match="already holds files"):
        run_step1.results_directory(arguments(tmp_path / "out", BENCH / "results-step1"))


@pytest.mark.parametrize("results", ["out", "out/rows", "data", "data/inner", "."])
def test_results_may_not_overlap_the_run_directory_or_the_datasets(tmp_path, results):
    for name in ("out/rows", "data"):
        (tmp_path / name).mkdir(parents=True)

    with pytest.raises(SystemExit, match="separate directories"):
        run_step1.results_directory(arguments(tmp_path / "out", tmp_path / results, tmp_path / "data"))


def test_results_may_not_be_the_bench_directory_or_the_repository(tmp_path):
    for holder in (BENCH, BENCH.parent):
        with pytest.raises(SystemExit, match="directory of its own"):
            run_step1.results_directory(arguments(tmp_path / "out", holder))


@pytest.mark.parametrize("change", [{"product_commit": "d" * 40}, {"mode": "pilot"}, {"procedure": 1},
                                    {"manifest_sha256": "e" * 64}])
def test_a_run_directory_is_never_resumed_as_another_commit_mode_or_procedure(tmp_path, change):
    (tmp_path / "model-cache").mkdir()  # A downloaded model may be there already.
    run_step1.claim_run(tmp_path, RUN)
    (tmp_path / "rows").mkdir()
    (tmp_path / "rows" / "done-1000-r1").write_text("{}")

    run_step1.claim_run(tmp_path, dict(RUN))  # The same run resumes.
    with pytest.raises(SystemExit, match="Use a new --out"):
        run_step1.claim_run(tmp_path, {**RUN, **change})

    kept = json.loads((tmp_path / run_step1.RUN_FILE).read_text())
    assert {name: value for name, value in kept.items() if name != "run_id"} == RUN and len(kept["run_id"]) == 32
    assert (tmp_path / "rows" / "done-1000-r1").exists()


def test_rows_with_no_record_of_what_they_measured_are_not_adopted(tmp_path):
    (tmp_path / "rows").mkdir()
    (tmp_path / "rows" / "done-1000-r1").write_text("{}")

    with pytest.raises(SystemExit, match="Use a new --out"):
        run_step1.claim_run(tmp_path, RUN)

    assert not (tmp_path / run_step1.RUN_FILE).exists()


def test_the_baseline_is_given_exactly_the_write_probes_the_installation_holds(tmp_path):
    probes = [{"text": f"probe {number}"} for number in range(400)]
    run_step1.plan_write(tmp_path, "1000-r1", 0)
    run_step1.plan_write(tmp_path, "1000-r2", 50)
    (tmp_path / "write-1000-r1.jsonl").write_text(
        "\n".join(json.dumps({"n": number, "accepted": number != 1}) for number in range(3)) + "\n")
    (tmp_path / "write-1000-r2.jsonl").write_text(json.dumps({"n": 0, "accepted": True}) + "\n")

    assert [probe["text"] for probe in run_step1.held_probes(tmp_path, probes)] == ["probe 0", "probe 2", "probe 50"]

    run_step1.plan_write(tmp_path, "1000-r2", 50)  # A resumed pass keeps its probes.
    with pytest.raises(SystemExit, match="other probes"):
        run_step1.plan_write(tmp_path, "1000-r2", 150)


def test_a_nearly_full_disk_stops_without_an_extra_pass(tmp_path, monkeypatch):
    monkeypatch.setattr(run_step1.shutil, "disk_usage", lambda path: SimpleNamespace(free=run_step1.FREE_BYTES - 1))

    with pytest.raises(run_step1.LowDisk):
        run_step1.enough_space(tmp_path)

    assert issubclass(run_step1.LowDisk, run_step1.Stop)


def test_indexing_counters_add_up_across_calls(tmp_path):
    kept = tmp_path / "stored-10000.json"
    kept.write_text(json.dumps({"stored_at": 1.0}))

    run_step1.add_to(kept, index_calls=1, index_wait_seconds=10.26)

    assert run_step1.add_to(kept, index_calls=1, index_wait_seconds=5) == {
        "stored_at": 1.0, "index_calls": 2, "index_wait_seconds": 15.3}


def test_a_run_directory_keeps_its_sequence_of_sizes(tmp_path):
    run_step1.bind_sizes(tmp_path, [1000, 10000])
    run_step1.bind_sizes(tmp_path, [1000])  # A resumed call may stop earlier ...
    run_step1.bind_sizes(tmp_path, [1000, 10000, 100000])  # ... or go further.

    for other in ([10000], [1000, 5000], [500, 1000, 10000]):
        with pytest.raises(SystemExit, match="another sequence"):
            run_step1.bind_sizes(tmp_path, other)

    assert json.loads((tmp_path / "sizes.json").read_text()) == [1000, 10000, 100000]


def test_a_size_is_not_measured_once_the_installation_holds_a_larger_one(tmp_path):
    (tmp_path / "progress-core.txt").write_text("1422")
    (tmp_path / "progress-1000.txt").write_text("1000")
    assert run_step1.grown_past(tmp_path, 1000) is None

    (tmp_path / "progress-10000.txt").write_text("0")  # Named, nothing stored yet.
    assert run_step1.grown_past(tmp_path, 1000) is None

    (tmp_path / "progress-10000.txt").write_text("500")  # An --ingest-only call went on to the next size.
    assert run_step1.grown_past(tmp_path, 1000) == 10000
    assert run_step1.grown_past(tmp_path, 10000) is None


def test_every_extra_pass_of_a_stopped_size_gets_rows_of_its_own(tmp_path):
    assert run_step1.extra_pass_tag(tmp_path, 10000) == "10000-partial"

    (tmp_path / "evidence-10000-partial.jsonl").write_text("{}")  # Even a pass that never finished owns its name.
    assert run_step1.extra_pass_tag(tmp_path, 10000) == "10000-partial-2"

    (tmp_path / "partial-10000-partial-2.json").write_text("{}")
    assert run_step1.extra_pass_tag(tmp_path, 10000) == "10000-partial-3"
    assert run_step1.extra_pass_tag(tmp_path, 88500) == "88500-partial"


def measured_run(path, core):
    path.mkdir()
    run_step1.claim_run(path, RUN)
    (path / "rows").mkdir()
    (path / "rows" / "environment.json").write_text("{}")
    (path / "rows" / "ingest-core.json").write_text(json.dumps(core))
    return path


def test_a_report_writes_a_complete_new_directory_and_records_its_run(tmp_path, capsys):
    out, target = measured_run(tmp_path / "run", {"delivered": 1}), tmp_path / "results"

    run_step1.report(arguments(out, target))

    listing = json.loads((target / run_step1.REPORT_FILES).read_text())
    assert listing["files"] == ["environment.json", "ingest-core.json", "summary.json", "tables.md"]
    assert listing["run"] == json.loads((out / run_step1.RUN_FILE).read_text())
    assert sorted(path.name for path in target.iterdir()) == sorted([*listing["files"], run_step1.REPORT_FILES])
    assert sorted(path.name for path in tmp_path.iterdir()) == ["results", "run"]  # No staging directory is left.


@pytest.mark.parametrize("who", ["the same run", "another run of the same commit", "a run without run.json"])
def test_no_report_replaces_an_earlier_one(tmp_path, capsys, who):
    first, target = measured_run(tmp_path / "one", {"delivered": 1}), tmp_path / "results"
    run_step1.report(arguments(first, target))
    kept = {path.name: path.read_bytes() for path in target.iterdir()}
    later = first if who == "the same run" else measured_run(tmp_path / "two", {"delivered": 2})
    if who == "a run without run.json":
        (later / run_step1.RUN_FILE).unlink()  # As step 1's own run directory is.

    with pytest.raises(SystemExit, match="already holds files"):
        run_step1.report(arguments(later, target))

    assert {path.name: path.read_bytes() for path in target.iterdir()} == kept
    run_step1.report(arguments(later, tmp_path / "results-2"))  # Its place is a directory of its own.
    assert (tmp_path / "results" / "ingest-core.json").read_bytes() == kept["ingest-core.json"]


@pytest.mark.parametrize("failing", ["copyfile", "rename"])
def test_a_report_that_fails_leaves_nothing_behind_and_removes_nothing(tmp_path, monkeypatch, capsys, failing):
    out, target = measured_run(tmp_path / "run", {"delivered": 1}), tmp_path / "results"
    bystander = tmp_path / ".results.staging-1234"  # A name an earlier version would have removed first.
    bystander.mkdir()
    (bystander / "keep.txt").write_text("mine")

    def refuse(*arguments, **options):
        raise OSError("No space left on device" if failing == "copyfile" else "The file is in use")

    with monkeypatch.context() as patch:
        patch.setattr(run_step1.shutil if failing == "copyfile" else run_step1.os, failing, refuse)
        with pytest.raises(OSError):
            run_step1.report(arguments(out, target))

    assert not target.exists()
    assert sorted(path.name for path in tmp_path.iterdir()) == [".results.staging-1234", "run"]
    assert (bystander / "keep.txt").read_text() == "mine"

    run_step1.report(arguments(out, target))  # Nothing was half-done: the same call then works.
    assert json.loads((target / "ingest-core.json").read_text()) == {"delivered": 1}


def test_a_directory_that_gains_files_while_the_report_is_written_is_left_alone(tmp_path, monkeypatch, capsys):
    out, target = measured_run(tmp_path / "run", {"delivered": 1}), tmp_path / "results"
    target.mkdir()
    copy = run_step1.shutil.copyfile

    def copy_then_interfere(source, destination):
        (target / "theirs.json").write_text("{}")  # Someone writes into the empty target meanwhile.
        return copy(source, destination)

    monkeypatch.setattr(run_step1.shutil, "copyfile", copy_then_interfere)
    with pytest.raises(OSError):
        run_step1.report(arguments(out, target))

    assert sorted(path.name for path in target.iterdir()) == ["theirs.json"]
    assert sorted(path.name for path in tmp_path.iterdir()) == ["results", "run"]


def test_product_identity_skips_tests_and_ci_but_tracks_runtime_inputs(tmp_path, monkeypatch):
    # A synthetic history also works in shallow CI checkouts without the original benchmark commits.
    def git(*args):
        return subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args],
                              cwd=tmp_path, capture_output=True, check=True, text=True).stdout.strip()

    git("init", "--bare", "--quiet")
    monkeypatch.setattr(run_step1.common, "REPO", tmp_path)
    blob = git("hash-object", "-w", __file__)

    def commit(path, *parents):
        git("update-index", "--add", "--cacheinfo", f"100644,{blob},{path}")
        revision = git("commit-tree", git("write-tree"), *parents, "-m", path)
        git("update-ref", "HEAD", revision)
        return revision

    original = head = commit("src/membrain/host.py")
    for path in ("bench/common.py", "tests/test_bench_runner.py", "tests/test_lifecycle.py",
                 ".github/workflows/verify.yml"):
        head = commit(path, "-p", head)
        assert run_step1.common.product_commit() == original
    for path in ("src/membrain/jobs.py", "migrations/037_jobs.sql", "uv.lock", "evaluations/locomo/run_locomo.py"):
        head = commit(path, "-p", head)
        assert run_step1.common.product_commit() == head


def test_pilot_reaches_run_setup_without_a_report_directory(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["bench", "--pilot", "--out", str(tmp_path / "run"),
                                      "--data", str(tmp_path / "data")])
    monkeypatch.setattr(run_step1, "discard_model_keys", lambda: None)
    monkeypatch.setattr(run_step1, "verified_plan", lambda *args: ({}, RUN))
    monkeypatch.setattr(run_step1.common, "product_commit", lambda: RUN["product_commit"])

    def stop_at_setup(out, identity):
        assert identity["mode"] == "pilot"
        raise SystemExit("pilot reached setup")

    monkeypatch.setattr(run_step1, "claim_run", stop_at_setup)
    with pytest.raises(SystemExit, match="pilot reached setup"):
        run_step1.main()


def test_write_observes_index_during_slow_recall_and_rejects_a_late_match(tmp_path, monkeypatch):
    from membrain import host

    observed = Event()
    now = 0.0

    def idle(deadline_client, deadline):
        result = original_observer(deadline_client, deadline)
        observed.set()
        return result

    def slow_match(*args, **kwargs):
        nonlocal now
        assert observed.wait(5)
        now = run_step1.SEARCHABLE_TIMEOUT + 1
        return "synthetic probe"

    original_observer = run_step1.observe_index
    monkeypatch.setattr(run_step1, "observe_index", idle)
    monkeypatch.setattr(run_step1, "time", SimpleNamespace(perf_counter=lambda: now))
    client = SimpleNamespace(memory_status=lambda: {"pending_jobs": 0, "index_lag": 0})
    monkeypatch.setattr(host, "ready_client", lambda directory: nullcontext(client))
    monkeypatch.setattr(host, "deliver", lambda *args: True)
    monkeypatch.setattr(host, "recall_context", slow_match)
    rows = tmp_path / "write.jsonl"
    run_step1.write_pass(tmp_path, [{"text": "synthetic probe"}], rows, "test")
    row, = run_step1.rows_of(rows)
    assert row["indexed_ms"] == 0 and row["searchable_ms"] is None and row["polls"] == 1


def test_late_index_status_does_not_extend_the_shared_deadline(monkeypatch):
    clock = iter([59.9, 60.1])
    monkeypatch.setattr(run_step1, "time", SimpleNamespace(perf_counter=lambda: next(clock)))
    client = SimpleNamespace(memory_status=lambda: {"pending_jobs": 0, "index_lag": 0})
    assert run_step1.observe_index(client, 60.0) is None
