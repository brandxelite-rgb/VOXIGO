"""Validate an operator-recorded sales launch evidence manifest, without performing any live action."""
import json, os, sys
from datetime import date
from pathlib import Path

REQUIRED={
 'identity':'Real HTTPS, identity sign-in, MFA policy, and access revocation',
 'isolation':'Tenant boundaries, agent permissions, and production security review',
 'whatsapp':'Registered senders, signed callbacks, and approval-to-delivery test',
 'telephony':'Live inbound normal call, two-way voice, and human transfer',
 'agent_computers':'Isolated provisioned computers and safe access controls',
 'restore':'Off-host backup restore drill and rollback verification',
 'billing':'Real test customer purchase/contract review, invoicing and cancellation',
 'operations':'Support ownership, data retention, incident alerts and load test',
}
def evidence_errors(path):
    if not path:return ['No launch evidence manifest configured']
    try:
        p=Path(path)
        if p.stat().st_size>65000:return ['Launch evidence manifest is too large']
        root=json.loads(p.read_text(encoding='utf8'))
        if not isinstance(root,dict):return ['Launch evidence must be a JSON object']
    except (OSError,ValueError):return ['Launch evidence manifest is not readable']
    errors=[]
    if root.get('environment')!='production':errors.append('Evidence must name the production environment')
    if not isinstance(root.get('release'),str) or not root['release'].strip():errors.append('Evidence must identify the exact release under review')
    expected=os.environ.get('BRANDX_RELEASE_ID','').strip()
    if expected and root.get('release')!=expected:errors.append('Launch evidence belongs to another release')
    checks=root.get('checks',{})
    if not isinstance(checks,dict):return errors+['Checks must be a JSON object']
    for key,description in REQUIRED.items():
        r=checks.get(key,{})
        if not isinstance(r,dict) or r.get('result')!='pass':
            errors.append(f'{key}: {description}');continue
        if any(not isinstance(r.get(k),str) or not r[k].strip() for k in ('reviewer','evidence','date')):
            errors.append(f'{key}: reviewer, evidence, and ISO date are required')
            continue
        try:
            age=(date.today()-date.fromisoformat(r['date'])).days
            if age<0 or age>60:errors.append(f'{key}: evidence must not be future-dated or more than 60 days old')
        except ValueError:errors.append(f'{key}: invalid ISO date')
    return errors

def main():
    p=sys.argv[1] if len(sys.argv)==2 else None
    errors=evidence_errors(p)
    for e in errors: print('BLOCKED:',e)
    if errors: raise SystemExit(1)
    print('Evidence checklist populated. This does not independently certify any external service.')
if __name__=='__main__':main()
