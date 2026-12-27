import subprocess
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'hub'))
from app.config import HubSettings
from app.webdav_server import create_server


def main():
    build_dir = ROOT / 'android' / 'build'
    with tempfile.TemporaryDirectory(dir=build_dir) as temp:
        config = HubSettings(_env_file=None, data_dir=Path(temp), webdav_host='127.0.0.1',
                             webdav_port=0, webdav_user='u', webdav_password='p')
        server = create_server(config)
        server.prepare()
        runner = threading.Thread(target=server.serve, daemon=True)
        runner.start()
        try:
            subprocess.run([sys.argv[1], '-cp', str(build_dir / 'tests'),
                            'com.crossime.companion.RimeSyncEngineTest', str(server.bind_addr[1])],
                           check=True, timeout=45)
            phone = Path(temp) / 'webdav' / 'rime' / 'android_phone'
            assert sorted(p.name for p in phone.iterdir()) == ['phone.userdb.txt']
            assert (phone / 'phone.userdb.txt').read_bytes() == b'local'
        finally:
            server.stop()
            runner.join(timeout=5)


if __name__ == '__main__':
    main()
