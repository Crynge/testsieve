from testsieve.flaky import analyse
from testsieve.history import History, TestRun, read_junit


def runs(test, outcomes, commits=None):
    commits = commits or [f"c{i}" for i in range(len(outcomes))]
    return [TestRun(test, o, commits[i], f"r{i}", f"2026-01-01T00:00:{i:02d}", 0.5) for i, o in enumerate(outcomes)]


def test_same_commit_conflict_is_flaky():
    rep = analyse(runs("t::a", ["passed", "failed", "passed"], ["x", "x", "x"]))
    t = rep.get("t::a")
    assert t.status == "flaky" and t.score >= 0.85
    assert "same commit" in t.evidence[0]


def test_flip_rate_across_commits():
    rep = analyse(runs("t::b", ["passed", "failed", "passed", "failed", "passed", "passed"]))
    t = rep.get("t::b")
    assert t.status == "flaky"
    assert t.flips == 4 and t.fails == 2


def test_broken_and_healthy_and_new():
    history = runs("t::broken", ["passed", "passed", "failed", "failed", "failed"])
    history += runs("t::ok", ["passed"] * 5)
    history += runs("t::new", ["failed"])
    history += runs("t::fixed", ["failed", "passed", "passed", "passed"])
    rep = analyse(history)
    assert rep.get("t::broken").status == "failing"
    assert rep.get("t::ok").status == "healthy"
    assert rep.get("t::new").status == "new"
    assert rep.get("t::fixed").status == "healthy"  # one fix is not flakiness
    assert rep.flaky == []


def test_passed_on_retry_counts_as_flaky():
    history = [
        TestRun("t::r", "failed", "c1", "run1", attempt=1),
        TestRun("t::r", "passed", "c1", "run1", attempt=2),
        TestRun("t::r", "passed", "c2", "run2"),
    ]
    t = analyse(history).get("t::r")
    assert t.status == "flaky" and t.passed_on_retry == 1 and t.runs == 2


def test_skips_do_not_count():
    t = analyse(runs("t::s", ["passed", "skipped", "passed", "skipped", "passed"])).get("t::s")
    assert t.status == "healthy" and t.skips == 2 and t.flips == 0


def test_quarantine_list():
    history = runs("t::a", ["passed", "failed"], ["x", "x"]) + runs("t::b", ["passed"] * 4)
    assert analyse(history).quarantine() == ["t::a"]


def test_history_file_roundtrip_and_compact(tmp_path):
    h = History(tmp_path / "h.jsonl")
    assert h.read() == []
    h.append(runs("t::a", ["passed", "failed", "passed"]))
    (tmp_path / "h.jsonl").open("a").write('{"broken": \n')
    rows = h.read()
    assert [r.outcome for r in rows] == ["passed", "failed", "passed"]
    assert rows[0].duration == 0.5 and rows[0].attempt == 1
    assert h.compact(2) == 1
    assert [r.run for r in h.read()] == ["r1", "r2"]


JUNIT = """<?xml version="1.0"?>
<testsuites>
  <testsuite name="unit" timestamp="2026-05-01T10:00:00">
    <testcase classname="com.acme.CartTest" name="addsItem" time="0.12"/>
    <testcase classname="com.acme.CartTest" name="checkout" time="1.5">
      <flakyFailure message="timeout"/>
      <flakyFailure message="timeout"/>
    </testcase>
    <testcase classname="com.acme.CartTest" name="refund" time="0.3"><failure message="boom"/></testcase>
    <testcase classname="com.acme.CartTest" name="legacy"><skipped/></testcase>
    <testcase classname="" file="src/app.test.ts" name="renders" time="0.01"><error message="x"/></testcase>
  </testsuite>
</testsuites>"""


def test_read_junit(tmp_path):
    p = tmp_path / "junit.xml"
    p.write_text(JUNIT)
    rows = read_junit(p, commit="abc")
    by = [(r.test, r.outcome, r.attempt) for r in rows]
    assert ("com.acme.CartTest::addsItem", "passed", 1) in by
    assert [b for b in by if b[0].endswith("checkout")] == [
        ("com.acme.CartTest::checkout", "failed", 1),
        ("com.acme.CartTest::checkout", "failed", 2),
        ("com.acme.CartTest::checkout", "passed", 3),
    ]
    assert ("com.acme.CartTest::refund", "failed", 1) in by
    assert ("com.acme.CartTest::legacy", "skipped", 1) in by
    assert ("src/app.test.ts::renders", "error", 1) in by
    assert analyse(rows).get("com.acme.CartTest::checkout").status == "flaky"
