#requires -Version 7.3
param(
    [Parameter(Mandatory)][ValidatePattern('^[a-zA-Z0-9_][a-zA-Z0-9_.@-]*$')][string]$TargetHost,
    [ValidatePattern('^(?:~/|/)[a-zA-Z0-9_-]+(?:/[a-zA-Z0-9_-]+)*$')][string]$RemoteDir = '~/voxime-hub'
)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
Push-Location (Join-Path $PSScriptRoot '..')
try {
    ssh -o BatchMode=yes $TargetHost "umask 077; mkdir -p $RemoteDir/app $RemoteDir/scripts"
    scp -q requirements.txt .env.example ${TargetHost}:$RemoteDir/
    scp -q (Get-ChildItem app/*.py).FullName ${TargetHost}:$RemoteDir/app/
    scp -q scripts/run_hub.sh ${TargetHost}:$RemoteDir/scripts/
    $bootstrap = @'
set -eu
umask 077
cd __REMOTE_DIR__
sed -i 's/\r$//' scripts/run_hub.sh
chmod 700 scripts/run_hub.sh
if [ ! -f .env ]; then
python3 - <<'PY'
import secrets
from pathlib import Path
config = Path('.env.example').read_text()
for name in ['HUB_AUTH_TOKEN', 'PC_ASR_AUTH_TOKEN', 'WEBDAV_PASSWORD']:
    config = config.replace(name + '=\n', name + '=' + secrets.token_urlsafe(36) + '\n')
with Path('.env').open('x') as output:
    output.write(config)
PY
fi
chmod 600 .env
[ -x .venv/bin/python ] || python3 -m venv .venv
.venv/bin/python -m pip install --disable-pip-version-check -q -r requirements.txt
scripts/run_hub.sh restart
.venv/bin/python - <<'PY'
import time, httpx
from app.config import HubSettings
c = HubSettings()
with httpx.Client(trust_env=False, timeout=2) as client:
    for attempt in range(30):
        try:
            assert client.get(f'http://{c.hub_host}:{c.hub_port}/health').json()['status'] == 'ok'
            r = client.request('PROPFIND', f'http://{c.webdav_host}:{c.webdav_port}/rime/', headers={'Depth':'0'}, auth=(c.webdav_user,c.webdav_password))
            assert r.status_code == 207, r.status_code
            print('Hub OK, WebDAV',r.status_code)
            break
        except (httpx.HTTPError, AssertionError):
            if attempt == 29: raise
            time.sleep(.2)
PY
scripts/run_hub.sh status
'@
    $bootstrap.Replace('__REMOTE_DIR__', $RemoteDir).Replace("`r", '') | ssh -o BatchMode=yes $TargetHost 'sed "s/\r$//" | bash -se'
} finally { Pop-Location }
