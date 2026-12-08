import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import forward_observation_ledger as fol


class ForwardObservationLedgerTests(unittest.TestCase):
    def test_append_and_read_round_trip(self):
        path = Path(__file__).resolve().parent / "_scratch_ledger.jsonl"
        if path.exists():
            path.unlink()
        try:
            e1 = fol.ObservationEvent(
                observed_at_utc="2026-12-09T00:00:00Z", source="meti_rss", code="13010",
                theme_tag="semiconductor_subsidy", official_announcement_time="2026-12-08T06:00:00Z",
                received_time="2026-12-08T06:03:00Z", actionable_time="2026-12-09T00:00:00Z",
                outcome="no_signal", outcome_detail="volume_threshold_not_met")
            e2 = fol.ObservationEvent(
                observed_at_utc="2026-12-09T00:01:00Z", source="tdnet", code="99990",
                theme_tag=None, official_announcement_time=None, received_time=None,
                actionable_time=None, outcome="pending")
            fol.append_event(path, e1)
            fol.append_event(path, e2)
            events = fol.read_all_events(path)
            self.assertEqual(len(events), 2)
            self.assertEqual(events[0].code, "13010")
            self.assertEqual(events[1].outcome, "pending")
        finally:
            if path.exists():
                path.unlink()

    def test_no_update_or_delete_api_exists(self):
        self.assertFalse(hasattr(fol, "update_event"))
        self.assertFalse(hasattr(fol, "delete_event"))


if __name__ == "__main__":
    unittest.main()
