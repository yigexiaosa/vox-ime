from pathlib import Path
import shutil
import tarfile
import urllib.request

ROOT = Path(__file__).resolve().parents[1] / 'models'
MODELS = {
    'sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17': ['model.int8.onnx', 'tokens.txt'],
}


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
                with urllib.request.urlopen(url, timeout=60) as response, archive.open('wb') as output:
                    shutil.copyfileobj(response, output, 1024 * 1024)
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
