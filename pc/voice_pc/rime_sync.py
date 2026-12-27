import os
import re
import subprocess
from contextlib import ExitStack
from pathlib import Path, PureWindowsPath
from tempfile import NamedTemporaryFile
from urllib.parse import quote, unquote, urlsplit
from xml.etree import ElementTree

import httpx

from .hub_client import HubClient


def safe_segment(name: str) -> bool:
    return bool(re.fullmatch(r'[\w-][\w .+-]*', name) and '..' not in name
                and not name.endswith((' ', '.')) and not PureWindowsPath(name).is_reserved())


def is_snapshot(name: str) -> bool:
    return safe_segment(name) and name.endswith('.userdb.txt')


def is_device(name: str) -> bool:
    return safe_segment(name) and name.casefold() != 'lock' and not name.casefold().endswith(('.userdb', '.userdb.txt'))


def parse_propfind_children(xml_text: str, base_path: str) -> list[tuple[str, bool]]:
    base = base_path.rstrip('/') + '/'
    children = set()
    for response in ElementTree.fromstring(xml_text).findall('{DAV:}response'):
        href = response.findtext('{DAV:}href')
        if not href:
            continue
        path = urlsplit(href).path
        directory = path.endswith('/') or response.find('.//{DAV:}resourcetype/{DAV:}collection') is not None
        parts = path.removesuffix('/').split('/')
        if unquote('/'.join(parts[:-1]) + '/') != base:
            continue
        name = unquote(parts[-1])
        if (is_device(name) if directory else is_snapshot(name)):
            children.add((name, directory))
    return sorted(children)


def weasel_roots(weasel_dir: str):
    if weasel_dir:
        yield Path(weasel_dir)
    if os.name == 'nt':
        import winreg

        for hive, key in ((winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\WOW6432Node\Rime\Weasel'),
                          (winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\Rime\Weasel'),
                          (winreg.HKEY_CURRENT_USER, r'Software\Rime\Weasel')):
            try:
                with winreg.OpenKey(hive, key) as handle:
                    root, _ = winreg.QueryValueEx(handle, 'WeaselRoot')
            except OSError:
                continue
            if isinstance(root, str) and root:
                yield Path(os.path.expandvars(root))
    for key in ('ProgramFiles(x86)', 'ProgramFiles'):
        if root := os.environ.get(key):
            yield Path(root) / 'Rime'


def find_weasel_deployer(weasel_dir: str = '') -> Path | None:
    for root in weasel_roots(weasel_dir):
        if not root.is_absolute():
            continue
        direct = root / 'WeaselDeployer.exe'
        if direct.is_file():
            return direct
        versions = sorted(root.glob('weasel-*/WeaselDeployer.exe'),
                          key=lambda p: tuple(map(int, re.findall(r'\d+', p.parent.name))), reverse=True)
        for path in versions:
            if path.is_file():
                return path
    return None


def list_children(client, path):
    response = client.request('PROPFIND', quote(path), headers={'Depth': '1'})
    response.raise_for_status()
    return parse_propfind_children(response.text, path)


def save_snapshot(path: Path, data: bytes) -> bool:
    if path.is_symlink() or path.parent.is_symlink() or path.parent.is_junction():
        raise ValueError('Refusing linked snapshot path')
    if path.is_file() and path.read_bytes() == data:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, suffix='.tmp', delete=False) as stream:
        temp = Path(stream.name)
        try:
            stream.write(data)
            stream.close()
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)
    return True


def sync_rime_snapshots(settings, client=None, hub_client=None, trigger_weasel: bool = True) -> dict:
    device = settings.rime_device_id
    if not is_device(device):
        raise ValueError('Invalid Rime device ID')
    root = Path(settings.rime_sync_dir) if settings.rime_sync_dir else Path(os.environ['APPDATA']) / 'Rime' / 'sync'
    local_dir = root / device
    if local_dir.is_symlink() or local_dir.is_junction():
        raise ValueError('Refusing linked device directory')
    local_dir.mkdir(parents=True, exist_ok=True)
    deployer = find_weasel_deployer(settings.weasel_dir) if trigger_weasel else None
    uploaded, downloaded = [], []
    hotword_count = None
    with ExitStack() as resources:
        if client is None:
            if not settings.webdav_url or not settings.webdav_user or not settings.webdav_password:
                raise ValueError('Missing WebDAV URL or credentials')
            client = resources.enter_context(httpx.Client(base_url=settings.webdav_url,
                auth=(settings.webdav_user, settings.webdav_password), trust_env=False, timeout=30))
        if deployer:
            subprocess.run([str(deployer), '/sync'], check=True, timeout=30)
        for path in ('/rime/', f'/rime/{device}/'):
            response = client.request('MKCOL', quote(path))
            if response.status_code not in (200, 201, 301, 405):
                response.raise_for_status()
        for snapshot in sorted(local_dir.glob('*.userdb.txt')):
            if not is_snapshot(snapshot.name) or snapshot.is_symlink() or not snapshot.is_file():
                continue
            remote = f'{device}/{snapshot.name}'
            client.put(quote('/rime/' + remote), content=snapshot.read_bytes()).raise_for_status()
            uploaded.append(remote)
        for peer, directory in list_children(client, '/rime/'):
            if not directory or peer.casefold() == device.casefold():
                continue
            peer_path = f'/rime/{peer}/'
            for name, directory in list_children(client, peer_path):
                if directory:
                    continue
                data = client.get(quote(peer_path + name)).raise_for_status().content
                if save_snapshot(root / peer / name, data):
                    downloaded.append(f'{peer}/{name}')
        if hub_client is None and settings.hub_url.strip() and settings.hub_auth_token:
            hub_client = HubClient(settings)
            resources.callback(hub_client.close)
        if hub_client is not None:
            response = hub_client.client.post('/v1/hotwords/refresh-rime', timeout=15)
            hotword_count = len(response.raise_for_status().json()['rime_terms'])
        if downloaded and deployer:
            subprocess.run([str(deployer), '/sync'], check=True, timeout=30)
    return {'uploaded': uploaded, 'downloaded': downloaded, 'weasel_synced': bool(deployer),
            'hotwords_refreshed': hotword_count is not None, 'hotword_count': hotword_count}
