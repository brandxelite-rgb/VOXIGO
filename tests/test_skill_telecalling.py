import json
import unittest

from core import Failure
from features import skill_telecalling as tc

def execute(skill, **changes):
    return tc.run(skill,{'input':json.dumps({**tc.SKILLS[skill]['example'],**changes})})

class TelecallingSkills(unittest.TestCase):
    def test_all_examples_are_role_bound_deterministic_objects(self):
        self.assertEqual(len(tc.SKILLS),7)
        for skill,data in tc.SKILLS.items():
            with self.subTest(skill=skill):
                self.assertIn(data['role'],{'reception','sales','support'})
                self.assertEqual(data['input_type'],'json')
                self.assertIsInstance(data['example'],dict)
                self.assertIs(data['ai_refinement'],False)
                self.assertEqual(execute(skill),execute(skill))
    def test_opt_out_and_unsupported_marketing_basis(self):
        x=execute('call_consent_check',suppression='opted_out',owner_approved=True)
        self.assertEqual(x['disposition'],'suppress_contact')
        self.assertFalse(x['eligible_for_manual_review'])
        x=execute('call_consent_check',purpose='marketing')
        self.assertFalse(x['eligible_for_manual_review'])
        self.assertTrue(any('marketing opt-in' in b for b in x['blockers']))
        self.assertTrue(execute('call_consent_check')['eligible_for_manual_review'])
    def test_reception_discloses_ai_and_never_promises_human(self):
        x=execute('call_reception_script',context='approved_callback')
        self.assertIn('AI assistant',x['opening'])
        self.assertIn('cannot promise',x['handoff'])
    def test_sales_decline_drops_pitch_and_blocks_followup(self):
        x=execute('call_sales_objection',objection='not_interested')
        self.assertIsNone(x['question'])
        self.assertFalse(x['safe_to_continue'])
        self.assertFalse(execute('call_followup_plan',opted_out=True)['send_automatically'])
        self.assertIsNone(execute('call_followup_plan',disposition='declined')['draft_action'])
    def test_triage_and_qa_flag_critical_misses(self):
        self.assertEqual(execute('call_support_triage',sensitive_data_exposed=True)['queue'],'security_response')
        x=execute('call_qa_disposition',checks={'ai_disclosed':False,'security_respected':True,'optout_respected':True,'accurate_claims':True,'clear_next_step':True})
        self.assertEqual(x['score_percent'],80)
        self.assertFalse(x['passed'])
        self.assertEqual(x['disposition'],'supervisor_review')
    def test_invalid_json_is_rejected_not_guessed(self):
        for x in ('[]','{"purpose":true,"purpose":false}','{',1):
            with self.subTest(x=x),self.assertRaises(Failure):
                tc.run('call_consent_check',{'input':x})
        with self.assertRaises(Failure):execute('call_followup_plan',contact_allowed='yes')
