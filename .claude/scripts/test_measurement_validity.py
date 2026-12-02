import datetime as dt
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import score


class MeasurementValidityTests(unittest.TestCase):
    def test_failed_low_metric_cannot_turn_into_ten(self):
        with patch.object(score,'METRICS',[('probe','L5','probe','low',[(0,10)],lambda *_:1/0)]):
            with self.assertLogs(level='ERROR'):raw=score.collect()
        result=score.score(raw)
        self.assertIsNone(raw['probe']['value'])
        self.assertEqual(result['rows'][0]['score'],0)
        self.assertEqual(result['measurement_status'],'incomplete')
        self.assertFalse(result['nine_gate'])
        state=score.build_state(result,'2026-10-07T12:00:00+00:00')
        self.assertEqual(state['unknown'],['probe'])
        self.assertIn('alt sinir',score.render_report(result,state['generated']))

    def test_nonfinite_measurements_are_unknown(self):
        for value in [float('nan'),float('inf'),True]:
            with patch.object(score,'METRICS',[('probe','L5','probe','low',[(0,10)],lambda *_:(value,'probe'))]):
                with self.assertLogs(level='ERROR'):raw=score.collect()
            self.assertEqual(raw['probe']['status'],'error')

    def test_unreadable_health_panel_is_not_zero_failures(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(score,'COMMAND_CENTER',Path(folder)):
            with self.assertRaises(ValueError):score.metric_l5_health(Path(folder),0)

    def test_meter_requires_real_count_and_timestamp(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(score,'STATE',Path(folder)):
            path=Path(folder)/'injection-meter.json'
            for data in [{},{'total':0},{'total':True,'generated':'2026-10-07T12:00:00+00:00'}]:
                path.write_text(json.dumps(data))
                with self.assertRaises((ValueError,KeyError)):score.metric_l5_context(Path(folder),dt.datetime.now().timestamp())
            path.write_text(json.dumps({'total':1515,'generated':dt.datetime.now(dt.timezone.utc).isoformat()}))
            self.assertEqual(score.metric_l5_context(Path(folder),dt.datetime.now().timestamp())[0],1515)


if __name__=='__main__':unittest.main()
