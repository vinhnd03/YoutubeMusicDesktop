from __future__ import annotations

import random
from typing import Optional, Sequence


def shuffled_order(item_ids: Sequence[int], rng: Optional[random.Random] = None) -> list[int]:
    """Return a randomized copy of item_ids guaranteed to differ when >=2 unique items exist."""
    result = list(item_ids)
    if len(result) < 2:
        return result
    chooser = rng or random
    original = list(result)
    for _ in range(5):
        chooser.shuffle(result)
        if result != original:
            return result
    # Guaranteed fallback if RNG happened to reproduce the exact input order repeatedly.
    if result == original:
        return result[1:] + result[:1]
    return result


class ShuffleCycle:
    """Tracks played tracks in a shuffle cycle so no song repeats until the whole list finishes."""

    def __init__(self, rng: Optional[random.Random] = None) -> None:
        self._rng = rng
        self._played: set[str] = set()
        self._history: list[str] = []

    def reset(self) -> None:
        self._played.clear()
        self._history.clear()

    def mark_played(self, track_id: Optional[str]) -> None:
        if track_id:
            self._played.add(track_id)

    def prune(self, valid_ids: Sequence[str]) -> None:
        valid_set = set(valid_ids)
        self._played &= valid_set
        self._history = [tid for tid in self._history if tid in valid_set]

    def pick_prev(self, playlist_ids: Sequence[str]) -> Optional[str]:
        """Pop the most recent still-valid track from shuffle history."""
        valid_set = set(playlist_ids)
        while self._history:
            prev_id = self._history.pop()
            if prev_id in valid_set:
                return prev_id
        return None

    def pick_next(
        self,
        playlist_ids: Sequence[str],
        current_id: Optional[str],
        *,
        restart_if_exhausted: bool = True,
    ) -> Optional[str]:
        """Choose an unplayed track ID; returns None if exhausted and restart_if_exhausted is False."""
        if not playlist_ids:
            return None

        self.prune(playlist_ids)
        unique_ids = list(dict.fromkeys(playlist_ids))

        if len(unique_ids) == 1:
            only_id = unique_ids[0]
            if not restart_if_exhausted and current_id == only_id and only_id in self._played:
                return None
            self._played = {only_id}
            return only_id

        if current_id is not None and current_id in unique_ids:
            self._played.add(current_id)

        remaining = [tid for tid in unique_ids if tid not in self._played]
        if not remaining:
            if not restart_if_exhausted:
                return None
            # Start a fresh cycle, avoiding immediate back-to-back repeat of current_id.
            self._played.clear()
            candidates = [tid for tid in unique_ids if tid != current_id]
            remaining = candidates or unique_ids

        chooser = self._rng or random
        next_id = chooser.choice(remaining)
        if current_id is not None and current_id in unique_ids and current_id != next_id:
            self._history.append(current_id)
        self._played.add(next_id)
        return next_id

    @property
    def played_ids(self) -> frozenset[str]:
        return frozenset(self._played)

    @property
    def history(self) -> tuple[str, ...]:
        return tuple(self._history)
