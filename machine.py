"""Operator-only launcher for optional persistent, headless per-agent containers."""
import argparse, json, re, subprocess
from core import Store, Failure

def command(tenant, agent, action):
    if not re.fullmatch(r'[a-z0-9][a-z0-9-]{1,49}',tenant) or not re.fullmatch(r'[a-f0-9]{32}',agent):
        raise ValueError('Invalid workspace or agent identifier')
    key='brandx-'+tenant+'-'+agent
    if action=='start': return ['docker','run','--detach','--name',key,'--label','brandx.tenant='+tenant,
       '--label','brandx.agent='+agent,'--network','none','--read-only','--cap-drop','ALL',
       '--security-opt','no-new-privileges','--pids-limit','64','--memory','256m','--cpus','0.5',
       '--tmpfs','/tmp:rw,noexec,nosuid,size=16m','--mount',f'type=volume,source={key}-work,target=/work','brandx-agent-machine:pilot']
    if action=='status': return ['docker','inspect','--format','{{.State.Status}}',key]
    if action=='stop': return ['docker','stop',key]
    if action=='resume': return ['docker','start',key]
    if action=='terminal': return ['docker','exec','-it',key,'/bin/sh']
    raise ValueError('Invalid action')

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--db',default='brandx.sqlite3');p.add_argument('--dry-run',action='store_true')
    p.add_argument('tenant');p.add_argument('agent');p.add_argument('action',choices=['start','status','stop','resume','terminal'])
    a=p.parse_args()
    store=Store(a.db)
    try: store.workspace(a.tenant,a.agent)
    except Failure as exc: p.error(str(exc))
    argv=command(a.tenant,a.agent,a.action)
    if a.dry_run: print(json.dumps(argv));return
    subprocess.run(argv,check=True)
if __name__=='__main__': main()
