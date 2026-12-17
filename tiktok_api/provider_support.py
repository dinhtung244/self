"""Server-only credential loading and redaction."""
import os
from pathlib import Path

def keys():
    result={}
    path=Path(__file__).resolve().parent/'.env'
    if not os.environ.get('VERCEL') and path.is_file():
        for line in path.read_text().splitlines():
            if '=' not in line or line.lstrip().startswith('#'):continue
            key,value=line.split('=',1)
            key=key.strip().removeprefix('export ').strip()
            if key in ('SANDBASE_API_KEY','SEARCHAPI_API_KEY'):result[key]=value.strip().strip('"'+"'")
    for key in ('SANDBASE_API_KEY','SEARCHAPI_API_KEY'):
        if os.environ.get(key):result[key]=os.environ[key]
    return result

def redact(obj, secrets):
    if isinstance(obj, str):
        for secret in secrets:
            if secret:
                obj = obj.replace(secret, '[REDACTED]')
        return obj
    if isinstance(obj, list):
        return [redact(x, secrets) for x in obj]
    if isinstance(obj, dict):
        return {k:redact(v, secrets) for k,v in obj.items() if k.lower() not in ('api_key','authorization','token')}
    return obj
