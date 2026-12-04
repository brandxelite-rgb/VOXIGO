from datetime import date
import json,tempfile,unittest
from pathlib import Path
from sales_gate import REQUIRED,evidence_errors

class SalesGate(unittest.TestCase):
    def test_template_blocks_automatic_launch(self):
        errors=evidence_errors('deploy/evidence.example.json')
        self.assertEqual(len(errors),len(REQUIRED))
    def test_manifest_requires_actual_fields_and_current_dates(self):
        with tempfile.TemporaryDirectory() as d:
            f=Path(d)/'evidence.json'
            rows={k:{'result':'pass','reviewer':'Test Reviewer','evidence':'synthetic test record','date':date.today().isoformat()} for k in REQUIRED}
            f.write_text(json.dumps({'environment':'production','release':'synthetic fixture','checks':rows}))
            self.assertEqual(evidence_errors(f),[])
            rows['telephony']['date']='2000-01-01'
            rows['billing']['evidence']=''
            f.write_text(json.dumps({'environment':'production','release':'synthetic fixture','checks':rows}))
            self.assertEqual(len(evidence_errors(f)),2)
