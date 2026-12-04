import json
import unittest
from unittest.mock import patch
from core import Failure
from features.skill_engineering import SKILLS, run

class EngineeringSkillsTest(unittest.TestCase):
    def test_tester_never_executes_and_uses_matrix(self):
        snippet="raise RuntimeError('must not execute')\nif value:\n    save()"
        result=run('software_testing',{'input':snippet,'format':'python','context':'tenant authorization'})
        self.assertEqual(result['checks'][0]['status'],'pass')
        areas={r['area'] for r in result['matrix']}
        self.assertTrue({'Branches','Access controls','Duplicate requests'}<=areas)
        bad=run('software_testing',{'input':'def broken(\n','format':'python'})
        self.assertEqual(bad['checks'][0]['status'],'fail')
        self.assertNotIn('def broken',json.dumps(bad))
    def test_strict_json_detects_duplicates_and_constants(self):
        for invalid in ('{"a":1,"a":2}','{"a": NaN}','{"a": }'):
            with self.subTest(invalid=invalid):
                self.assertEqual(run('software_testing',{'input':invalid})['checks'][0]['status'],'fail')
        self.assertEqual(run('software_testing',{'input':'{"safe":[1,2,3]}'})['checks'][0]['status'],'pass')
    def test_secret_and_config_checks_never_echo_submitted_material(self):
        input_value='sk-proj-not-a-real-but-pattern1234567890'
        password='completely-fake-password'
        sample=f'OPENAI_API_KEY="{input_value}"\nPASSWORD="{password}"\nverify=False\nhttps://u:something-private@service.invalid\n'
        answer=run('defensive_cybersecurity',{'input':sample,'context':'some unrelated private material'})
        codes={x['id'] for x in answer['checks']}
        self.assertTrue({'provider_token','password_literal','tls_disabled','embedded_uri_credentials'}<=codes)
        for string in (input_value,password,'something-private','some unrelated private material'):
            self.assertNotIn(string,json.dumps(answer))
    def test_deployment_worker_is_read_only_and_server_logs_not_returned(self):
        with patch('builtins.open',side_effect=AssertionError('must not open paths')):
            docker=run('devops_readiness',{'input':'FROM python:latest\nUSER root','format':'dockerfile'})
            c={x['id'] for x in docker['checks']}
            self.assertTrue({'latest_tag','docker_healthcheck','docker_root'}<=c)
            compose=run('devops_readiness',{'input':'services:\n  app:\n    privileged: true\n    volumes:\n      - /var/run/docker.sock:/var/run/docker.sock'})
            self.assertEqual({x['id'] for x in compose['checks']},{'privileged','docker_socket'})
            logs=run('server_triage',{'input':'internal service confidential-name certificate expired\nworker no space left on device'})
            self.assertEqual({x['id'] for x in logs['checks']},{'disk_full','tls'})
            self.assertNotIn('confidential-name',json.dumps(logs))
    def test_input_is_bounded_and_errors_controlled(self):
        self.assertEqual(len(SKILLS),4)
        for payload in ([],{}, {'input':'x'*48_001},{'input':'x\n'*851},{'input':'x','format':[]},{'input':'x','context':9}):
            with self.subTest(payload=type(payload)):
                with self.assertRaises(Failure):run('server_triage',payload)
        with self.assertRaises(Failure) as caught:run('not-a-skill',{'input':'x'})
        self.assertEqual(caught.exception.status,404)
