import importlib.util

import pytest

from featurequake.check import explore, run, shrink
from featurequake.cli import main
from featurequake.history import FAULTS, Event, Publish, Read, generate
from featurequake.platforms import PLATFORMS, Mini, make

HAS_FEAST = importlib.util.find_spec("feast") is not None
LATE = [
    Event(60, "ann", 1, 60),
    Publish(61),
    Event(70, "ann", 2, 55),
    Event(71, "bob", 3, 50),
    Publish(72),
    Read(73, "ann"),
    Read(74, "bob"),
]


def kinds(platform, history):
    return {a.kind for a in run(platform, history)}


def test_histories_are_repeatable_and_ordered():
    assert generate(7) == generate(7) != generate(8)
    for seed in range(50):
        times = [a.now for a in generate(seed)]
        assert times == sorted(times)


def test_faults_can_be_switched_off():
    for seed in range(50):
        history = generate(seed, faults=())
        assert all(a.happened == a.now for a in history if isinstance(a, Event))
        assert not any(a.crash for a in history if isinstance(a, Publish))
    assert any(a.crash for a in generate(3, 200) if isinstance(a, Publish))
    with pytest.raises(ValueError, match="unknown fault"):
        generate(0, faults=["earthquake"])


def test_a_correct_platform_passes():
    assert explore(Mini, 400)["failed"] == 0


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("watermark", {"lost"}),
        ("last-write-wins", {"lost", "backwards"}),
        ("marks-done-early", {"lost"}),
        ("event-time-join", {"future"}),
    ],
)
def test_each_planted_bug_is_found_and_nothing_else(name, expected):
    assert set(explore(make(name), 200)["examples"]) == expected


def test_bugs_stay_hidden_without_faults():
    for name in ("watermark", "last-write-wins", "marks-done-early", "event-time-join"):
        assert explore(make(name), 100, faults=())["failed"] == 0, name


def test_late_event_example():
    assert kinds(Mini(), LATE) == set()
    assert kinds(Mini(watermark=True), LATE) == {"lost"}


def test_lag_alone_is_not_an_anomaly():
    assert kinds(Mini(), [Event(60, "ann", 1, 60), Read(61, "ann")]) == set()


def test_invented_values_are_reported():
    class Liar(Mini):
        def read(self, entity, now):
            return 999

    assert kinds(Liar(), [Read(60, "ann")]) == {"phantom"}


def test_shrinking_keeps_the_failure_and_cannot_go_further():
    def buggy():
        return Mini(watermark=True)

    seed = next(s for s in range(100) if "lost" in kinds(buggy(), generate(s)))
    small = shrink(buggy, generate(seed), "lost")
    assert "lost" in kinds(buggy(), small)
    assert len(small) == 4  # publish, late event, publish, read
    for i in range(len(small)):
        assert "lost" not in kinds(buggy(), small[:i] + small[i + 1 :])


def test_cli(tmp_path, capsys):
    assert main(["test", "correct", "--cases", "20"]) == 0
    assert main(["test", "watermark", "--cases", "50"]) == 1
    assert "smallest story" in capsys.readouterr().out
    assert main(["test", "nope"]) == 2
    file = tmp_path / "mine.py"
    file.write_text("from featurequake.platforms import Mini\nclass Mine(Mini):\n    pass\n")
    assert main(["test", f"{file}:Mine", "--cases", "20"]) == 0


@pytest.mark.skipif(not HAS_FEAST, reason="needs the feast extra")
@pytest.mark.filterwarnings("ignore")
@pytest.mark.parametrize(
    ("name", "expected"),
    [("feast-incremental", {"lost"}), ("feast-full", set()), ("feast-full-arrival", set())],
)
def test_feast_with_late_events(name, expected):
    platform = make(name)()
    try:
        assert kinds(platform, LATE) - {"future"} == expected
    finally:
        platform.close()


@pytest.mark.skipif(not HAS_FEAST, reason="needs the feast extra")
@pytest.mark.filterwarnings("ignore")
def test_feast_recovers_from_a_crash():
    platform = make("feast-full")()
    try:
        history = [
            Event(60, "ann", 1, 60),
            Publish(61),
            Event(62, "ann", 2, 62),
            Publish(63, crash=True),
        ]
        run(platform, history)
        assert platform.read("ann", 64) == 1  # the injected crash really stopped the write
        platform.publish(65, crash=False)
        assert platform.read("ann", 66) == 2
    finally:
        platform.close()


def test_every_fault_and_platform_is_documented():
    assert len(FAULTS) == 3
    assert all(what for what, _ in PLATFORMS.values())
