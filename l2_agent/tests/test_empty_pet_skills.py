"""
The orders for the summon's skills among the examples (``l2_NN/tools/clean_playeractions.py``, stage 4a).

Run from ``l2_agent/``: ``python -m unittest tests.test_empty_pet_skills``.
"""

import unittest

import numpy as np
import pandas as pd

from l2_NN.tools.clean_playeractions import CleaningConfig, CleaningReport, decide_rows, drop_empty_pet_skills

ME, OTHER = 1, 2
ELDER, BUGBEAR = "Formor Elder#268465960(20569 L46)", "Tarlk Bugbear#268465968(20570 L47)"
#: Soulless: the game reference does not know its orders; 14391 is known to cast Hydro Screw[4137] on skill43
SOULLESS, KNOWN = 14577, 14391


def pet(command, target=ELDER, npc=SOULLESS):
    """The text of an order (``skill36``, ``attack``) or of a cast (``Toxic Smoke[4259]``)."""
    event = "PETSKILL" if "[" in command else "PETCMD"
    return f"{event} {command} -> {target} hp 1943/1943 | me L49 hp 1/1 | pet Soulless#268780962(summon {npc} L50) hp 1/1 | env -"


def light(*rows):
    """(clock, text[, character]) -> the light view of the log."""
    kinds = {"PETCMD": "pet_command", "PETSKILL": "pet_used_skill", "SKILL": "used_skill"}
    frame = pd.DataFrame([(ME if len(r) < 3 else r[2], kinds[r[1].split()[0]], r[1]) for r in rows],
                         columns=["character_id", "action_type", "action_raw"])
    frame["ts"] = pd.to_datetime(["2026-12-28 " + r[0] for r in rows])
    return frame


def kept(*rows):
    """The numbers of the rows that stay."""
    return np.flatnonzero(drop_empty_pet_skills(light(*rows), np.ones(len(rows), dtype=bool))).tolist()


class EmptyPetSkillTest(unittest.TestCase):
    """The clock times and texts are of playeraction10015.log."""

    def test_the_burst_on_a_living_target_goes(self):
        self.assertEqual(kept(
            ("08:22:37.735", pet("skill39")), ("08:22:40.346", pet("skill39")), ("08:22:41.169", pet("skill39")),
            ("08:22:41.940", pet("skill36")), ("08:22:41.940", pet("Toxic Smoke[4259]")),
            ("08:22:44.452", pet("skill39")), ("08:22:45.326", pet("skill39")), ("08:22:49.988", pet("skill39"))), [3, 4])

    def test_presses_during_the_reuse_go(self):
        self.assertEqual(kept(
            ("08:34:52.897", pet("skill36", BUGBEAR)), ("08:34:52.897", pet("Toxic Smoke[4259]", BUGBEAR)),
            ("08:34:54.473", pet("skill36", BUGBEAR)), ("08:34:56.138", pet("skill36", BUGBEAR))), [0, 1])

    def test_the_summon_walks_to_its_target_first(self):
        self.assertEqual(kept(("08:38:28.211", pet("skill36")), ("08:38:29.581", pet("Toxic Smoke[4259]"))), [0, 1])
        self.assertEqual(kept(("08:38:28.211", pet("skill36")), ("08:38:34.000", pet("Toxic Smoke[4259]"))), [1])

    def test_of_several_presses_the_last_before_the_cast_stays(self):
        rows = (("08:00:01.000", pet("skill36")), ("08:00:02.000", pet("skill36")), ("08:00:02.500", pet("Toxic Smoke[4259]")))
        self.assertEqual(kept(*rows), [1, 2])

    def test_an_order_for_another_skill_is_not_confirmed(self):
        cast = ("08:00:02.000", pet("Hydro Screw[4137]", npc=KNOWN))
        self.assertEqual(kept(("08:00:01.000", pet("skill43", npc=KNOWN)), ("08:00:01.500", pet("skill45", npc=KNOWN)), cast)[0], 0)

    def test_everyone_for_themselves(self):
        self.assertEqual(kept(("08:00:01.000", pet("skill36")), ("08:00:01.100", pet("Toxic Smoke[4259]"), OTHER)), [1])

    def test_nothing_else_is_touched(self):
        rows = (("08:00:01.000", pet("attack")), ("08:00:01.100", pet("attack")), ("08:00:02.000", pet("follow")),
                ("08:00:03.000", "SKILL Aura Burn[1172] -> x"))
        self.assertEqual(kept(*rows), [0, 1, 2, 3])

    def test_a_dropped_order_does_not_come_back(self):
        frame = light(("08:00:01.000", pet("skill36")), ("08:00:01.100", pet("Toxic Smoke[4259]")))
        self.assertEqual(drop_empty_pet_skills(frame, np.array([False, True])).tolist(), [False, True])

    def test_the_whole_cleaning_keeps_the_press_that_worked(self):
        """The first press of a row used to stay as the example and the one that worked was "spam"."""
        frame = light(*(("08:00:0%d.000" % k, pet("skill36")) for k in range(1, 4)), ("08:00:03.100", pet("Toxic Smoke[4259]")))
        target = frame.iloc[[0]].assign(action_type="selected_target", ts=pd.Timestamp("2026-12-28 08:00:00"),
                                        action_raw=f"TARGET {ELDER} hp 1943/1943 | me L49")
        hit = frame.iloc[[0]].assign(action_type="inflicted_damage", ts=pd.Timestamp("2026-12-28 08:00:04"), action_raw="DMG")
        frame = pd.concat([target, frame, hit], ignore_index=True)
        frame["entity_item_id"], frame["effect_id"], frame["hp"] = np.nan, np.nan, 1.0
        report = CleaningReport()
        decisions = decide_rows(frame, CleaningConfig(hostile_npc_ids=frozenset({20569})), report)
        self.assertEqual((report.dropped_empty_pet_skills, report.dropped_pet_command_spam), (2, 0))
        self.assertEqual([k for k in range(1, 4) if decisions.keep[k]], [3])


if __name__ == "__main__":
    unittest.main()
