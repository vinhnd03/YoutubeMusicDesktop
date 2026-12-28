from __future__ import annotations

import random

from src.core.shuffle import ShuffleCycle, shuffled_order


def test_shuffled_order_changes_order_for_multiple_items() -> None:
    assert shuffled_order([]) == []
    assert shuffled_order([1]) == [1]

    pair = [10, 20]
    assert shuffled_order(pair, rng=random.Random(1)) == [20, 10]

    items = [1, 2, 3, 4, 5, 6]
    result = shuffled_order(items, rng=random.Random(42))
    assert sorted(result) == items
    assert result != items


def test_shuffle_cycle_never_repeats_until_all_played() -> None:
    ids = ["a", "b", "c", "d", "e"]
    cycle = ShuffleCycle(rng=random.Random(123))

    current = "a"
    cycle.mark_played(current)
    seen = [current]

    for _ in range(len(ids) - 1):
        nxt = cycle.pick_next(ids, current, restart_if_exhausted=False)
        assert nxt is not None
        assert nxt not in seen
        seen.append(nxt)
        current = nxt

    assert set(seen) == set(ids)
    assert len(seen) == len(ids)

    # Exhausted with restart_if_exhausted=False returns None
    assert cycle.pick_next(ids, current, restart_if_exhausted=False) is None

    # Restarting cycle avoids immediate back-to-back repeat of last track
    next_cycle_first = cycle.pick_next(ids, current, restart_if_exhausted=True)
    assert next_cycle_first is not None
    assert next_cycle_first != current


def test_shuffle_cycle_prev_history_and_prune() -> None:
    ids = ["t1", "t2", "t3"]
    cycle = ShuffleCycle(rng=random.Random(7))

    n1 = cycle.pick_next(ids, "t1")
    assert n1 in ("t2", "t3")
    n2 = cycle.pick_next(ids, n1)
    assert n2 not in ("t1", n1)

    assert cycle.pick_prev(ids) == n1
    # Removing track from playlist prunes it from history cleanly
    cycle.prune(["t2", "t3"])
    assert "t1" not in cycle.history
    assert "t1" not in cycle.played_ids
