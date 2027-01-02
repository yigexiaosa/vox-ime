from pathlib import Path
import tarfile
import urllib.request

ROOT = Path(__file__).resolve().parents[1] / 'models'
MODELS = {
    'sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17': ['model.int8.onnx', 'tokens.txt'],
}


def download_with_progress(url, destination):
    with urllib.request.urlopen(url, timeout=60) as response, destination.open('wb') as output:
        total = int(response.headers.get('Content-Length') or 0)
        downloaded = 0
        last_percent = -1
        while chunk := response.read(512 * 1024):
            output.write(chunk)
            downloaded += len(chunk)
            if total > 0:
                percent = min(100, downloaded * 100 // total)
                if percent >= last_percent + 5 or percent == 100:
                    last_percent = percent
                    print(f'  {downloaded / (1024 * 1024):.1f} / {total / (1024 * 1024):.1f} MB ({percent}%)', flush=True)
            elif downloaded % (16 * 1024 * 1024) < len(chunk):
                print(f'  {downloaded / (1024 * 1024):.1f} MB', flush=True)


def fetch(name):
    directory = ROOT / name
    archive = ROOT / (name + '.tar.bz2')
    def complete():
        return all(any(f.stat().st_size for f in directory.glob(pattern)) for pattern in MODELS[name])
    if not complete():
        source = 'https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/' + archive.name
        for url in [source, 'https://gh-proxy.com/' + source]:
            try:
                print('Downloading', name, flush=True)
                download_with_progress(url, archive)
                print('Extracting', name, flush=True)
                with tarfile.open(archive, 'r:bz2') as package:
                    for member in package:
                        if member.isfile() and member.name.startswith(name + '/') and member.name.endswith(('.onnx', '.txt', '.wav')):
                            package.extract(member, ROOT, filter='data')
                if not complete():
                    raise ValueError('Required model files missing')
                break
            except urllib.error.HTTPError as error:
                if error.code in (401, 403, 407, 429) or url != source:
                    raise
                print('Download failed', error.code, flush=True)
            except (TimeoutError, ConnectionError, urllib.error.URLError, tarfile.TarError):
                if url != source:
                    raise
            finally:
                archive.unlink(missing_ok=True)
    print(name, [(f.name, f.stat().st_size) for f in directory.rglob('*') if f.is_file()], flush=True)


if __name__ == '__main__':
    ROOT.mkdir(exist_ok=True)
    for name in MODELS:
        fetch(name)
