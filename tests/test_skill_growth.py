import unittest
from unittest.mock import patch

from features.skill_growth import SKILLS, run


class GrowthSkills(unittest.TestCase):
    def test_sales_keeps_evidence_and_consent_separate(self):
        a=run('sales_playbook',{'input':'Client asked for a quote; budget unknown and owner must approve.', 'goal':'Agree on scope','audience':'Shop owner'})
        self.assertEqual(a['stage_suggestion'],'proposal follow-up')
        self.assertEqual(a['objective'],'Agree on scope')
        self.assertEqual(a['qualification'][1]['state'],'verify')
        self.assertIs(a['draft']['approval_required'],True)
        self.assertNotIn('budget unknown',a['draft']['body'])
        self.assertEqual(a,run('sales_playbook',{'input':'Client asked for a quote; budget unknown and owner must approve.', 'goal':'Agree on scope','audience':'Shop owner'}))

    def test_marketing_outputs_drafts_not_external_actions(self):
        result=run('marketing_campaign',{'input':'A quote-tracking tool for small retailers.','audience':'Small retailers','goal':'Book demos'})
        self.assertEqual(result['objective'],'Book demos')
        self.assertIn('Opt-in email',[x['channel'] for x in result['channels']])
        self.assertTrue(any('spending' in x for x in result['review_checklist']))
        self.assertIn('personal data',result['tracking']['rule'])

    @patch('urllib.request.urlopen', side_effect=AssertionError('No network permitted'))
    def test_seo_audits_html_without_network(self, no_network):
        html="""<!doctype html><html><head>
        <title>Appointment system</title>
        <meta name="googlebot" content="noindex, follow">
        <link rel="canonical" href="https://other.test/">
        <link rel="alternate" hreflang="en" href="https://shop.test/">
        <script type="application/ld+json">{"@graph":[{"@type":["Organization","LocalBusiness"]}]}</script>
        <script type="application/ld+json">{not json}</script>
        </head><body><main><h1>Book a visit</h1><h3>Hours and directions</h3>
        <a href="#missing">Hours</a><a href="http://other.test/">External</a>
        <a href="/prices" aria-label="Prices"></a><a href="javascript:alert(1)">More</a>
        <img src="https://shop.test/a.jpg" alt=""><img src="http://shop.test/b.jpg">
        </main></body></html>"""
        a=run('seo_audit',{'input':html,'url':'https://shop.test/'})
        flags={f['code'] for f in a['findings']}
        self.assertTrue({'noindex','canonical_cross_host','heading_level_skip','missing_fragments',
                         'non_http_link_schemes','https_insecure_images','jsonld_invalid'} <= flags)
        self.assertNotIn('unnamed_links',flags)
        self.assertEqual(a['metrics']['images_missing_alt'],1)
        self.assertEqual(a['metrics']['links_external_known_host'],1)
        self.assertEqual(a['structured_types'],['LocalBusiness','Organization'])
        self.assertEqual(a['findings'][0]['severity'],'high')
        no_network.assert_not_called()

    def test_bad_links_are_bounded_and_plain_text_has_no_fake_missing_metadata(self):
        a=run('seo_audit',{'input':'A clear web page about a bakery.'})
        self.assertEqual(a['mode'],'text')
        self.assertEqual({f['code'] for f in a['findings']},{'text_only'})
        a=run('seo_audit',{'input':'<a href="http://[">Bad link</a><a href="#ok">OK</a><h1 id="ok">Heading</h1>','url':'https://shop.test'})
        self.assertNotIn('missing_fragments',{f['code'] for f in a['findings']})
        with self.assertRaises(ValueError):
            run('seo_audit',{'input':'<h1>Store</h1>','url':'https://:pw@shop.test'})

    def test_scope_and_size_validation(self):
        self.assertEqual(set(SKILLS),{'sales_playbook','marketing_campaign','seo_audit'})
        for label,payload in [('unknown',{}),('seo_audit',{'input':'x'*180001}),('sales_playbook',{'input':'  '}),('marketing_campaign',{'input':True}),('marketing_campaign',{'input':'ok','context':42})]:
            with self.subTest(label=label), self.assertRaises(ValueError):
                run(label,payload)


if __name__=='__main__':
    unittest.main()
