import unittest

from app.services.transitions import (
    build_transition_plan,
    pick_mix_points,
    tempo_lock,
)


def _track(id: int, bpm: float, duration: float, cue_kind: str, cue_time: float) -> dict:
    beat = 60.0 / bpm
    beats = [round(i * beat, 4) for i in range(int(duration / beat))]
    return {
        "id": id,
        "title": f"Track {id}",
        "artist": "Test",
        "bpm": bpm,
        "duration": duration,
        "camelot": "8A",
        "energy": 0.6,
        "beats": beats,
        "cues": [{"kind": cue_kind, "time": cue_time}],
        "segments": [],
    }


class BeatLockTests(unittest.TestCase):
    def setUp(self):
        self.a = _track(1, 120.0, 120.0, "mix_out", 90.1)
        self.b = _track(2, 150.0, 120.0, "mix_in", 8.1)

    def test_tempo_lock_matches_b_beatgrid_to_a(self):
        alignment = tempo_lock(self.a, self.b)
        self.assertAlmostEqual(alignment["beat_interval_a"], 0.5, places=3)
        self.assertAlmostEqual(alignment["beat_interval_b"], 0.4, places=3)
        self.assertAlmostEqual(alignment["rate"], 0.8, places=3)
        self.assertAlmostEqual(alignment["pitch_percent"], -20.0, places=2)
        self.assertAlmostEqual(alignment["target_bpm"], 120.0, places=1)

    def test_mix_points_snap_to_downbeats(self):
        points = pick_mix_points(self.a, self.b)
        self.assertTrue(points["beat_aligned"])
        self.assertAlmostEqual(points["a_mix_out"], 90.0, places=2)
        self.assertAlmostEqual(points["b_mix_in"], 8.0, places=2)
        # cues were 100 ms off a bar; the badge must report that residual
        self.assertAlmostEqual(points["phase_error_ms"], 100.0, places=0)
        # windows are derived from the snapped downbeats, not the raw cue times
        self.assertLess(points["a_window_start"], points["a_mix_out"])
        self.assertLess(points["b_window_start"], points["b_mix_in"])

    def test_stale_half_time_grid_is_used_for_pitch_guidance(self):
        # Older analyses stored a doubled BPM but kept a half-time beatgrid.
        stale = _track(3, 129.2, 120.0, "mix_out", 90.0)
        stale["beats"] = [round(i * 0.93, 3) for i in range(129)]
        alignment = tempo_lock(stale, self.b)
        self.assertAlmostEqual(alignment["target_bpm"], 60.0 / 0.93, places=1)
        points = pick_mix_points(stale, self.b)
        # the 4-bar pre-roll follows the real grid (~14.9 s), not the stale
        # doubled BPM (~7.4 s)
        self.assertGreater(points["a_mix_out"] - points["a_window_start"], 12.0)

    def test_plan_exposes_beat_alignment(self):
        plan = build_transition_plan(self.a, self.b)
        self.assertIn("beat_alignment", plan)
        self.assertTrue(plan["points"]["beat_aligned"])
        self.assertIsInstance(plan["warnings"], list)
        self.assertIn("BPM", plan["steps"][2]["detail"])


if __name__ == "__main__":
    unittest.main()
