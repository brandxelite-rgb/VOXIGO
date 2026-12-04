"""Bounded, input-only engineering checks. Never loads or executes supplied code."""
import ast
import json
import re
from core import Failure

SKILLS = {
    'software_testing': {
        'title': 'Software Tester',
        'description': 'Derive a test matrix and check Python or JSON syntax without executing submitted code.',
    },
    'defensive_cybersecurity': {
        'title': 'Defensive Cybersecurity',
        'description': 'Flag likely exposed credentials and risky local configuration without returning secret values.',
    },
    'devops_readiness': {
        'title': 'DevOps Readiness',
        'description': 'Review supplied Dockerfile or deployment configuration and return a defensive release checklist.',
    },
    'server_triage': {
        'title': 'Server Triage',
        'description': 'Classify symptoms in supplied log text without accessing servers or taking action.',
    },
}

_MAX_INPUT = 48_000
_MAX_CONTEXT = 4_000
_MAX_LINES = 850
_MAX_CHECKS = 50
_FORMATS = {'auto', 'python', 'json', 'dockerfile', 'yaml', 'log', 'text'}
_SECRETS = (
    ('private_key', re.compile(r'-----BEGIN [A-Z ]{0,32}PRIVATE KEY-----'),
     'Private key material may be present. Revoke or rotate it if exposed.'),
    ('provider_token', re.compile(r'\b(?:sk-(?:proj-)?[A-Za-z0-9_-]{15,}|gh[pousr]_[A-Za-z0-9_]{15,}|'
                                  r'AKIA[A-Z0-9]{16}|xox[baprs]-[A-Za-z0-9-]{10,})\b'),
     'A provider credential pattern may be present. Replace it with an environment or vault reference.'),
    ('password_literal', re.compile(r'''\b(?:[A-Z_]*PASSWORD|[A-Z_]*TOKEN|[A-Z_]*SECRET|[A-Z_]*API_KEY)\s*[:=]\s*["'](?!(?:\$|<|EXAMPLE|REPLACE|CHANGEME|dummy|test-only))[^"']{8,}["']''', re.I),
     'A credential-like literal may be hard-coded. Move the value to a secret store.'),
    ('embedded_uri_credentials', re.compile(r'\b(?:https?|postgres(?:ql)?|redis|mysql)://[^\s:/@]{1,128}:[^\s/@]{1,128}@', re.I),
     'A connection URI appears to embed credentials. Remove them from source, logs and examples.'),
)
_DEPLOY_RULES = (
    ('privileged', r'^\s*(?:-\s*)?privileged\s*:\s*(?:true|yes|1)\b', 'high',
     'Privileged containers weaken isolation. Remove privileged mode.'),
    ('docker_socket', r'/(?:var/)?run/docker\.sock', 'high',
     'A Docker socket reference is present. Do not mount it into application or untrusted workers.'),
    ('host_network', r'^\s*network_mode\s*:\s*["\']?host\b', 'medium',
     'Host networking bypasses the normal container network boundary. Use a scoped network.'),
    ('host_pid', r'^\s*pid\s*:\s*["\']?host\b', 'medium',
     'The host PID namespace is referenced. Use an isolated namespace.'),
    ('wildcard_ports', r'["\']?0\.0\.0\.0:[0-9]{1,5}:', 'medium',
     'A port binds to all interfaces. Verify that only the reviewed public edge is exposed.'),
    ('latest_tag', r'(?:^\s*FROM\s+|^\s*image\s*:\s*)[^\s#]{1,200}:latest\b', 'medium',
     'A mutable latest image tag is used. Pin a reviewed immutable version or digest.'),
)
_LOG_RULES = (
    ('oom', r'\b(?:out of memory|OOMKilled|OOM killer|memory cgroup out of memory)\b', 'high',
     'Log pattern suggests memory exhaustion. Review worker memory limits and request volume.'),
    ('disk_full', r'\b(?:no space left on device|ENOSPC|disk quota exceeded)\b', 'high',
     'Log pattern suggests exhausted storage. Verify disk usage and retention before changing data.'),
    ('permissions', r'\b(?:permission denied|EACCES|operation not permitted)\b', 'medium',
     'Log pattern suggests an access or filesystem permission problem. Check the service identity and required paths.'),
    ('connection', r'\b(?:connection refused|ECONNREFUSED|upstream timed out|connection reset)\b', 'medium',
     'Log pattern suggests an upstream connectivity problem. Check the service dependency and its recent health.'),
    ('tls', r'\b(?:certificate expired|certificate verify failed|TLS handshake failed)\b', 'high',
     'Log pattern suggests a TLS or certificate problem. Verify hostname, chain and validity without bypassing TLS checks.'),
    ('database', r'\b(?:database is locked|too many connections|database connection failed)\b', 'medium',
     'Log pattern suggests database contention or connectivity. Review pool limits, long transactions and slow queries.'),
    ('auth', r'\b(?:authentication failed|invalid signature|unauthorized)\b', 'medium',
     'Log pattern suggests an authentication or signature issue. Verify sender identity, key rotation and clock synchronization.'),
)
_REDEPLOY = [(i, re.compile(pattern,re.I), level, msg) for i,pattern,level,msg in _DEPLOY_RULES]
_RELOG = [(i,re.compile(pattern,re.I),level,msg) for i,pattern,level,msg in _LOG_RULES]

def _check(i,status,severity,message,line=None, count=None):
    result={'id':i,'status':status,'severity':severity,'message':message}
    if isinstance(line,int) and line>0:result['line']=line
    if count is not None:result['count']=count
    return result

def _format(raw,fmt):
    if fmt!='auto':return fmt
    tight=raw.lstrip()
    if tight.startswith(('{','[')):return 'json'
    if re.search(r'^\s*FROM\s+\S',raw,re.I|re.M):return 'dockerfile'
    if re.search(r'^\s*(?:services|apiVersion|kind)\s*:',raw,re.M):return 'yaml'
    if re.search(r'^\s*(?:def\s+\w+\s*\(|async\s+def\s+\w+\s*\(|class\s+\w+|import\s+\w+|from\s+\w+\s+import\s+)',raw,re.M):return 'python'
    return 'text'

def _matrix_case(area,scenario,expected):
    return {'area':area,'scenario':scenario,'expected':expected}

def _test(raw,fmt,context):
    checks=[];names=set()
    if fmt=='python':
        try:
            tree=ast.parse(raw,filename='<submitted>',mode='exec')
            names={type(node).__name__ for node in ast.walk(tree)}
            checks.append(_check('python_syntax','pass','info','Python syntax parsed; no code was imported or executed.'))
        except SyntaxError as e:
            checks.append(_check('python_syntax','fail','medium','Python syntax could not be parsed. Inspect the reported line.',e.lineno))
        except (ValueError, RecursionError):
            checks.append(_check('python_syntax','fail','medium','Python input exceeded parser constraints or contained invalid characters.'))
    elif fmt=='json':
        def strict(pairs):
            d={}
            for k,v in pairs:
                if k in d:raise ValueError('duplicate key')
                d[k]=v
            return d
        def constants(_):
            raise ValueError('non-standard constant')
        try:
            json.loads(raw,object_pairs_hook=strict,parse_constant=constants)
            checks.append(_check('json_syntax','pass','info','Strict JSON parsed, including unique object keys.'))
        except json.JSONDecodeError as e:
            checks.append(_check('json_syntax','fail','medium','Invalid JSON. Inspect the reported line.',e.lineno))
        except (ValueError,RecursionError):
            checks.append(_check('json_syntax','fail','medium','Invalid JSON structure, duplicate key, non-standard constant, or parser limit.'))
    else:
        checks.append(_check('syntax_unavailable','review','info','No syntax parser is enabled for this format; use the test matrix to guide validation.'))
    matrix=[
      _matrix_case('Happy path','Provide representative valid input.','The documented response or state change occurs once.'),
      _matrix_case('Validation','Supply empty, omitted and wrong-type values.','Invalid input is handled consistently without exposing internals.'),
      _matrix_case('Boundaries','Try minimum, maximum and just-outside allowed values.','Accepted ranges and reported limits agree.'),
      _matrix_case('Regression','Repeat a previously failing but legitimate case.','The corrected behavior remains stable.'),
    ]
    signs=(raw+'\n'+context).casefold()
    if 'If' in names or 'Match' in names:
        matrix.append(_matrix_case('Branches','Exercise each business-rule branch with controlled fixtures.','Each branch produces its documented behavior, including default handling.'))
    if 'Try' in names or re.search(r'\b(?:api|request|database|network|storage)\b',signs):
        matrix.append(_matrix_case('Dependencies','Use local dummy services to simulate a timeout or unavailable dependency.','The application remains controlled and reports an actionable failure.'))
    if re.search(r'\b(?:tenant|authentication|authorization|signed-in|permission)\b',signs):
        matrix.append(_matrix_case('Access controls','Use ordinary staging accounts with permitted and unpermitted roles.','Only authorized actions succeed; tenant data remains isolated.'))
    if re.search(r'\b(?:create|save|payment|quote|event|send|write)\b',signs):
        matrix.append(_matrix_case('Duplicate requests','Repeat one approved business operation in an isolated fixture.','The operation is applied at most once or clearly reports a prior result.'))
    return checks,matrix,[
        'Review the matrix against documented acceptance criteria before converting it to test cases.',
        'Run the approved tests in an isolated staging environment; no runtime tests were run here.',
    ]

def _hits(lines,rules,status='warning'):
    result=[]
    for i,pattern,level,msg in rules:
        matches=[n for n,line in enumerate(lines,1) if pattern.search(line)]
        if matches:result.append(_check(i,status,level,msg,matches[0],len(matches)))
    return result

def _security(lines):
    checks=[]
    for i,pattern,description in _SECRETS:
        matches=[n for n,line in enumerate(lines,1) if pattern.search(line)]
        if matches:
            checks.append(_check(i,'warning','high',description,matches[0],len(matches)))
    rules=(
        ('tls_disabled',re.compile(r'\b(?:verify\s*=\s*False|NODE_TLS_REJECT_UNAUTHORIZED\s*[=:]\s*["\']?0\b|rejectUnauthorized\s*:\s*false)',re.I),'high',
         'TLS certificate validation appears disabled. Restore verified TLS.'),
        ('debug_enabled',re.compile(r'\b(?:debug|FLASK_DEBUG)\s*[:=]\s*["\']?(?:true|1)\b',re.I),'medium',
         'Debug behavior appears enabled. Disable debug mode in production.'),
        ('open_cors',re.compile(r'''\b(?:access-control-allow-origin|allow_origins|cors_origins)\b.{0,24}?["']\*["']''',re.I),'medium',
         'Wildcard CORS may exceed the intended access scope. Restrict trusted origins.'),
    )
    checks.extend(_hits(lines,rules))
    checks.extend(_hits(lines,_REDEPLOY))
    if not checks:
        checks.append(_check('no_matches','review','info','No configured patterns matched. This is not a security certification.'))
    return checks,[
        'Review environment variables and repository history for secrets; do not paste live values into review tools.',
        'Verify authentication, authorization, tenant isolation, input validation and retention with authorized staging fixtures.',
        'Rotate any exposed credentials before public deployment and avoid copying secret values to tickets or logs.',
    ]

def _readiness(raw,fmt,lines):
    checks=_hits(lines,_REDEPLOY)
    if fmt=='dockerfile':
        directives=re.findall(r'^\s*(?:FROM|USER|HEALTHCHECK)\s+[^\n#]+',raw,re.M|re.I)
        stages=[line.strip() for line in directives]
        for prefix in ('FROM','USER','HEALTHCHECK'):
            if not any(line.upper().startswith(prefix+' ') for line in stages):
                msg={
                    'FROM':'No base-image directive was found in the supplied Dockerfile.',
                    'USER':'No explicit runtime USER was found. Verify the final image runs as non-root.',
                    'HEALTHCHECK':'No image health check was found. Verify health is defined by the image or orchestrator.',
                }[prefix]
                checks.append(_check('docker_'+prefix.lower(),'review','medium',msg))
        if re.search(r'^\s*USER\s+(?:root|0)(?:\W|$)',raw,re.I|re.M):
            checks.append(_check('docker_root','warning','high','A root USER directive is present. Verify the final runtime stage uses an unprivileged identity.'))
    if not checks:
        checks.append(_check('no_direct_matches','review','info','No configured risk patterns matched. Review the remaining deployment checks manually.'))
    return checks,[
        'Verify health and readiness probes, resource limits, log redaction and restart policy against the deployment target.',
        'Keep the application and database private behind the approved TLS edge or private network.',
        'Confirm runtime secret injection, scheduled encrypted backups, and a tested restore and rollback procedure.',
        'Validate the final deployment with reviewed CI or staging tools; no runtime deployment was attempted.',
    ]

def _triage(lines):
    checks=_hits(lines,_RELOG)
    if not checks:
        checks.append(_check('no_recognized_symptoms','review','info','No known symptom pattern matched in the supplied excerpt.'))
    return checks,[
        'Compare the first relevant symptom with deployment, restart and dependency timestamps.',
        'Review health, metrics and recent configuration in an authorized console before changing anything.',
        'Redact credentials, customer data and private identifiers before sharing additional log excerpts.',
    ]

def run(skill_id,payload):
    if not isinstance(skill_id,str) or skill_id not in SKILLS:
        raise Failure('Unknown engineering skill',404)
    if not isinstance(payload,dict):
        raise Failure('Expected an input object')
    raw=payload.get('input'); context=payload.get('context',''); requested=payload.get('format','auto')
    if not isinstance(raw,str) or not raw.strip() or len(raw)>_MAX_INPUT:
        raise Failure(f'Provide nonempty input up to {_MAX_INPUT} characters')
    if not isinstance(context,str) or len(context)>_MAX_CONTEXT:
        raise Failure(f'Context must be text up to {_MAX_CONTEXT} characters')
    if not isinstance(requested,str) or requested not in _FORMATS:
        raise Failure('Unsupported input format')
    lines=raw.splitlines()
    if len(lines)>_MAX_LINES:
        raise Failure(f'Limit input to {_MAX_LINES} lines')
    fmt=_format(raw,requested)
    result={'skill':skill_id,'format':fmt,'mode':'static_input_only'}
    if skill_id=='software_testing':
        checks,result['matrix'],steps=_test(raw,fmt,context)
    elif skill_id=='defensive_cybersecurity':
        checks,steps=_security(lines)
    elif skill_id=='devops_readiness':
        checks,steps=_readiness(raw,fmt,lines)
    else:
        checks,steps=_triage(lines)
    result.update(checks=checks[:_MAX_CHECKS],next_steps=steps)
    return result
