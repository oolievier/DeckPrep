import unittest

import numpy as np

from app.services.club_mix import (
    SR,
    _geometry,
    _render_transition,
    camelot_compatibility,
    choose_overlap_bars,
)


def _meta(camelot: str, bpm: float, energy: float = 0.6, duration: float = 200.0) -> dict:
    beat = 60.0 / bpm
    beats = np.arange(0.0, duration, beat)
    downbeats = beats[::4]
    return {
        "id": 1,
        "title": "Test",
        "camelot": camelot,
        "bpm": bpm,
        "energy": energy,
        "duration": duration,
        "beats": beats,
        "downbeats": downbeats,
        "mix_in": float(downbeats[min(len(downbeats) // 4, 40)]),
        "mix_out": float(downbeats[-12]),
        "load": 0.0,
    }


def _noise_deck(meta: dict) -> dict:
    deck = dict(meta)
    deck["y"] = (0.2 * np.random.default_rng(deck["id"]).standard_normal(int(meta["duration"] * SR))).astype(np.float32)
    return deck


class ClubMixTests(unittest.TestCase):
    def test_camelot_compatibility(self):
        a = {"camelot": "8A"}
        self.assertEqual(camelot_compatibility(a, {"camelot": "8A"})[0], 1.0)
        self.assertEqual(camelot_compatibility(a, {"camelot": "8B"})[0], 0.95)
        self.assertGreaterEqual(camelot_compatibility(a, {"camelot": "9A"})[0], 0.9)
        self.assertLess(camelot_compatibility(a, {"camelot": "3A"})[0], 0.3)

    def test_overlap_bar_selection(self):
        bar = 4.0 * 60.0 / 128.0
        a = _meta("8A", 128.0)
        b = _meta("9A", 128.0)
        bars, notes = choose_overlap_bars(a, b, bar)
        self.assertEqual(bars, 24)
        self.assertTrue(any("24-bar" in n for n in notes))

        clash = _meta("3A", 150.0)
        bars, notes = choose_overlap_bars(a, clash, bar)
        self.assertLessEqual(bars, 4)
        self.assertTrue(any("Quick cut" in n for n in notes))

    def test_geometry_snaps_to_downbeats(self):
        bar = 4.0 * 60.0 / 128.0
        a = _meta("8A", 128.0)
        b = _meta("8A", 128.0)
        geom = _geometry(a, b, 16, bar)
        self.assertAlmostEqual(geom["overlap"], 16 * bar, places=2)
        self.assertIn(geom["a_start"], a["downbeats"].tolist())
        self.assertIn(geom["b_start"], b["downbeats"].tolist())

    def test_render_transition_with_third_deck_layer(self):
        bar = 0.5
        a = _noise_deck(_meta("8A", 128.0, duration=60.0))
        b = _noise_deck(_meta("8A", 128.0, duration=60.0))
        c = _noise_deck(_meta("8A", 128.0, duration=60.0))
        geom = _geometry(a, b, 8, bar)
        mix, meta = _render_transition(a, b, c, geom, bar, layer_bars=4)
        self.assertEqual(mix.size, int(geom["overlap"] * SR))
        self.assertIsNotNone(meta["layer"])
        self.assertEqual(meta["layer"]["bars"], 4)
        self.assertGreater(float(np.max(np.abs(mix))), 0.01)


if __name__ == "__main__":
    unittest.main()
