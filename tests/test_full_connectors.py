import base64, hashlib, hmac, json, tempfile, unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch
from release import ReleaseSaaS
from core import Failure
from features import connectors as c

class ConnectorTests(unittest.TestCase):
    def setUp(self):
        self.dir=tempfile.TemporaryDirectory()
        self.s=ReleaseSaaS(Path(self.dir.name)/'connectors.db')
        self.s.bootstrap('brandx','Brandx','x'*32)
        self.s.bootstrap('outside','Outside','y'*32)
        self.settings={
            'PUBLIC_BASE_URL':'https://brandx.example',
            'BRANDX_GOOGLE_CLIENT_ID':'client',
            'BRANDX_GOOGLE_CLIENT_SECRET':'secret',
            'BRANDX_CONNECTOR_VAULT_KEY':base64.urlsafe_b64encode(bytes(range(32))).decode(),
            'BRANDX_ERP_BASE_URL':'https://erp.example/api',
            'BRANDX_ERP_SIGNING_KEY':'key'*12
        }
        self.setup=patch.object(c,'settings',lambda name:self.settings.get(name,''))
        self.setup.start();c.init(self.s)
    def tearDown(self):
        self.setup.stop();self.dir.cleanup()
    def test_oauth_is_pkce_state_bound_encrypted_and_readonly(self):
        if c.AESGCM is None:self.skipTest('cryptography not installed')
        start=c.google_start(self.s,'brandx','owner1',['calendar','drive'])
        parsed=parse_qs(urlsplit(start['authorization_url']).query)
        state=parsed['state'][0]
        self.assertEqual(parsed['code_challenge_method'],['S256'])
        self.assertNotIn('gmail',parsed['scope'][0])
        with patch.object(c,'request') as net:
            net.return_value={'refresh_token':'test-credential','scope':' '.join(c.SCOPES.values())}
            with self.assertRaises(Failure):c.google_callback(self.s,'brandx','owner2',state,'code')
            with self.assertRaises(Failure):c.google_callback(self.s,'outside','owner1',state,'code')
            self.assertEqual(c.google_callback(self.s,'brandx','owner1',state,'code')['services'],['calendar','drive'])
            args=parse_qs(net.call_args.args[3].decode())
            challenge=base64.urlsafe_b64encode(hashlib.sha256(args['code_verifier'][0].encode()).digest()).decode().rstrip('=')
            self.assertEqual(challenge,parsed['code_challenge'][0])
            with self.assertRaises(Failure):c.google_callback(self.s,'brandx','owner1',state,'code')
        with self.s.tx() as db:
            sealed=db.execute('SELECT sealed FROM connector_google WHERE tenant="brandx"').fetchone()['sealed']
            self.assertNotIn('test-credential',sealed)
            with self.assertRaises(Failure):c.unseal('outside',sealed)
        with patch.object(c,'request',side_effect=[{'access_token':'access'},{'files':[{'name':'test'}]}]) as net:
            self.assertNotIn('access',str(c.google_read(self.s,'brandx','drive')))
            self.assertEqual(net.call_args.kwargs['headers']['Authorization'],'Bearer access')
            with self.assertRaises(Failure):c.google_read(self.s,'brandx','gmail')
            with self.assertRaises(Failure):c.google_read(self.s,'outside','drive')
        c.google_disconnect(self.s,'brandx')
        with self.assertRaises(Failure):c.google_read(self.s,'brandx','drive')
    def test_erp_approval_signed_write_tenant_and_idempotency(self):
        agent=next(a for a in self.s.snapshot('brandx')['agents'] if a['role']=='sales')
        lead=self.s.demo('brandx',agent['id'],{'message':'Approved lead summary'})['lead']
        with self.assertRaises(Failure):c.erp_draft(self.s,'outside',lead)
        d=c.erp_draft(self.s,'brandx',lead)
        with self.assertRaises(Failure):c.erp_change(self.s,'brandx',d['id'],d['digest'],'execute')
        with self.assertRaises(Failure):c.erp_change(self.s,'brandx',d['id'],'wrong','approve')
        self.assertEqual(c.erp_change(self.s,'brandx',d['id'],d['digest'],'approve')['state'],'approved')
        with patch.object(c,'request',return_value={'id':'erp-1'}) as net:
            done=c.erp_change(self.s,'brandx',d['id'],d['digest'],'execute')
            self.assertEqual(done['state'],'submitted')
            url,method,headers,body=net.call_args.args
            self.assertEqual(url,'https://erp.example/api/brandx/v1/leads')
            self.assertEqual(json.loads(body),d['payload'])
            self.assertEqual(headers['Idempotency-Key'],d['id'])
            canonical='\n'.join(('brandx',headers['X-Brandx-Time'],headers['X-Brandx-Nonce'],method,'/api/brandx/v1/leads',hashlib.sha256(body).hexdigest(),d['id']))
            self.assertEqual(headers['X-Brandx-Signature'],hmac.new(('key'*12).encode(),canonical.encode(),hashlib.sha256).hexdigest())
            with self.assertRaises(Failure):c.erp_change(self.s,'brandx',d['id'],d['digest'],'execute')
            net.assert_called_once()
    def test_unconfirmed_provider_write_is_not_retried(self):
        a=next(a for a in self.s.snapshot('brandx')['agents'] if a['role']=='sales')
        lead=self.s.demo('brandx',a['id'],{'message':'Needs review'})['lead']
        d=c.erp_draft(self.s,'brandx',lead)
        c.erp_change(self.s,'brandx',d['id'],d['digest'],'approve')
        with patch.object(c,'request',side_effect=Failure('network timeout')) as net:
            self.assertEqual(c.erp_change(self.s,'brandx',d['id'],d['digest'],'execute')['state'],'needs_review')
            with self.assertRaises(Failure):c.erp_change(self.s,'brandx',d['id'],d['digest'],'execute')
            net.assert_called_once()
