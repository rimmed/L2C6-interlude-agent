"""
The healing potions among the examples of the combat model (``l2_NN/tools/clean_playeractions.py``, stage 0b).

Run from ``l2_agent/``: ``python -m unittest tests.test_potion_examples``.
"""

import unittest

import numpy as np
import pandas as pd
import pyarrow as pa

from l2_NN.tools.clean_playeractions import CleaningConfig, CleaningReport, decide_rows, fill_potions, find_potions

ME, OTHER, KEY, HASTE = 1, 2, 6668, 734


def log(*rows):
    """(second, character, action, item id, effect id, hp) -> the table of the log and its light view."""
    frame = pd.DataFrame(rows, columns=["s", "character_id", "action_type", "entity_item_id", "effect_id", "hp"])
    frame["ts"] = pd.Timestamp("2026-12-01") + pd.to_timedelta(frame.pop("s"), unit="s")
    frame["action_raw"] = ""
    table = pa.table({
        "entity_item_id": pa.array(frame["entity_item_id"], pa.int64(), from_pandas=True),
        "hp": pa.array(frame["hp"], pa.float64(), from_pandas=True),
        "potions": pa.array(np.arange(len(frame)), pa.int64()),
        "nearby_objects": pa.array([None if h != h or h is None else [{"id": int(h)}] for h in frame["hp"]],
                                   pa.list_(pa.struct([("id", pa.int64())]))),
    })
    return table, frame


def run(*rows):
    table, light = log(*rows)
    report = CleaningReport()
    potions = find_potions(light, report)
    return fill_potions(table, potions).to_pylist(), potions, report


class PotionTest(unittest.TestCase):
    def test_the_state_of_the_record_before(self):
        rows, potions, report = run(
            (0.0, ME, "used_skill", None, None, 900.0), (1.0, OTHER, "attacked", None, None, 50.0),
            (1.5, ME, "effect_applied", None, 2037, 400.0), (1.5, ME, "used_item", 1539, None, None),
            (2.0, ME, "attacked", None, None, 450.0))
        self.assertEqual((rows[3]["hp"], rows[3]["nearby_objects"], rows[3]["potions"]), (400.0, [{"id": 400}], 3))
        self.assertEqual([r["hp"] for r in rows], [900.0, 50.0, 400.0, 400.0, 450.0], "the others keep their own")
        self.assertEqual(potions.keep.tolist(), [True, True, False, True, True], "its own effect would announce it")
        self.assertEqual((report.potions_total, report.dropped_own_effects), (1, 1))

    def test_an_item_without_a_name_is_known_by_its_effect(self):
        rows, potions, _ = run((0.0, ME, "effect_applied", None, 2032, 400.0), (0.0, ME, "used_item", None, None, None))
        self.assertEqual(rows[1]["entity_item_id"], 1061)
        self.assertEqual(potions.keep.tolist(), [False, True])

    def test_other_items_are_no_examples(self):
        _, potions, report = run(
            (0.0, ME, "used_skill", None, None, 900.0), (0.0, ME, "used_item", KEY, None, None),
            (5.0, ME, "effect_applied", None, 2011, 900.0), (5.0, ME, "used_item", HASTE, None, None),
            (9.0, ME, "used_item", None, None, None))
        self.assertEqual(potions.keep.tolist(), [True, False, True, False, False])
        self.assertEqual(report.dropped_other_items, 3)

    def test_only_a_record_near_it(self):
        rows, potions, report = run(
            (0.0, ME, "attacked", None, None, 900.0), (10.0, ME, "used_item", 1061, None, None),
            (10.5, ME, "moved", None, None, 300.0),
            (30.0, ME, "used_item", 1061, None, None), (40.0, ME, "moved", None, None, 800.0),
            (41.0, OTHER, "used_item", 1061, None, None))
        self.assertEqual(rows[1]["hp"], 300.0, "the one before is too old")
        self.assertEqual(potions.keep.tolist(), [True, True, True, False, True, False])
        self.assertEqual(report.potions_without_state, 2)

    def test_the_sessions_stay_as_they_were(self):
        _, light = log((0.0, ME, "selected_target", None, None, 900.0), (1.0, ME, "attacked", None, None, 800.0),
                       (2.0, ME, "used_item", KEY, None, None), (3.0, ME, "killed", None, None, 700.0))
        light.loc[0, "action_raw"] = "TARGET Venomous Spider#268451514(20038 L18) hp 476/476 | me"
        cfg, report = CleaningConfig(hostile_npc_ids=frozenset({20038})), CleaningReport()
        decisions = decide_rows(light, cfg, report, find_potions(light, report))
        self.assertEqual(decisions.keep.tolist(), [True, True, False, True])
        self.assertEqual(decisions.session_id[decisions.keep].tolist(), [0, 0, 0])


if __name__ == "__main__":
    unittest.main()
