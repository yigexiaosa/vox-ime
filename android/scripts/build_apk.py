"""Build and verify the ARM64 companion with Android SDK command-line tools."""
import argparse
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.request import urlopen
from zipfile import ZipFile, ZIP_STORED

ROOT = Path(__file__).resolve().parents[2]
MAIN = ROOT / 'android/app/src/main'
BUILD = ROOT / 'android/build'
CACHE = ROOT / 'downloads/android/official'
PACKAGE = 'com.crossime.companion'
ANDROID_ONLY = {'MainActivity', 'SecretPrefs', 'RimeSyncJobService', 'SafSyncStorage',
                'LocalSenseVoiceEngine', 'VoiceInputMethodService', 'VoiceEngineService',
                'LocalOcrEngine', 'ScreenContextService', 'ScreenContextCollector',
                'PipelineLiveBus', 'VoxUi', 'PipelineBannerView'}
SHERPA = ('https://github.com/k2-fsa/sherpa-onnx/releases/download/v2.0.4/sherpa-onnx-2.0.4.aar',
          '1a0408dd0b315e20c2f7a340476c56e5581e923f44e0dc38e9f7750640905efc')
KOTLIN = ('https://repo1.maven.org/maven2/org/jetbrains/kotlin/kotlin-stdlib/1.7.22/kotlin-stdlib-1.7.22.jar',
          'f98505f50a6a1c1dc002d6102e4b419af93d011d5a10696e75a38935a96ea92f')
OCR = ('https://github.com/RapidAI/RapidOcrAndroidNcnn/releases/download/1.1.0/OcrLibrary-1.1.0-cpu-release.aar',
       '8a1dcf81badce64bf085915fe0d3c6f076a4833d6f743324dbc579c1cb68807e')


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def dependency(spec):
    url, expected = spec
    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE / url.rsplit('/', 1)[1]
    if path.exists():
        if digest(path) != expected:
            raise ValueError(f'Unexpected SHA-256 for cached {path.name}')
        return path
    print(f'Downloading {path.name}', flush=True)
    with tempfile.TemporaryDirectory(dir=CACHE) as temp:
        download = Path(temp) / path.name
        with urlopen(url, timeout=120) as response, download.open('wb') as out:
            shutil.copyfileobj(response, out)
        if digest(download) != expected:
            raise ValueError(f'Unexpected SHA-256 for {path.name}')
        download.replace(path)
    return path


def run(*command, capture=False, env=None):
    # Windows SDK tools can misread non-ASCII characters in absolute project paths.
    arguments = [str(item.relative_to(ROOT)) if isinstance(item, Path) and item.is_relative_to(ROOT)
                 else str(item) for item in command]
    result = subprocess.run(arguments, check=True, cwd=ROOT,
                            env=env, stdout=subprocess.PIPE if capture else None)
    return result.stdout.decode('utf-8', errors='replace') if capture else None


def jdk(tool):
    home = os.environ.get('JAVA_HOME')
    suffix = '.exe' if os.name == 'nt' else ''
    return Path(home) / 'bin' / (tool + suffix) if home else tool


def tests():
    tests_dir = BUILD / 'tests'
    if tests_dir.is_symlink() or tests_dir.is_junction():
        raise ValueError('Refusing linked test output')
    if tests_dir.exists():
        shutil.rmtree(tests_dir)
    tests_dir.mkdir()
    core = [p for p in (MAIN / 'java').rglob('*.java') if p.stem not in ANDROID_ONLY]
    sources = sorted((MAIN.parent / 'test/java').rglob('*.java'))
    run(jdk('javac'), '--release', '11', '-encoding', 'UTF-8', '-d', tests_dir, *core, *sources)
    for suite, integration in [('RimeSyncEngineTest', 'test_webdav.py'), ('VoicePipelineTest', 'test_voice_hub.py')]:
        run(jdk('java'), '-cp', tests_dir, f'{PACKAGE}.{suite}')
        run(sys.executable, ROOT / 'android/scripts' / integration, jdk('java'))


def unpack(aar, dest, name):
    jar = dest / f'{name}.jar'
    with ZipFile(aar) as package:
        jar.write_bytes(package.read('classes.jar'))
        for entry in package.namelist():
            if re.fullmatch(r'jni/arm64-v8a/[\w.-]+\.so', entry):
                (dest / 'native' / Path(entry).name).write_bytes(package.read(entry))
            if name == 'rapidocr' and re.fullmatch(r'assets/[^/\\]+', entry):
                (dest / entry).write_bytes(package.read(entry))
    return jar


def build(args, work):
    tools = args.sdk / 'build-tools/35.0.1'
    platform = args.sdk / 'platforms/android-35/android.jar'
    if not tools.is_dir() or not platform.is_file():
        raise SystemExit('Install Android SDK platform 35 and build-tools 35.0.1, then set ANDROID_HOME.')

    def tool(name):
        suffix = ('.bat' if name in ('d8', 'apksigner') else '.exe') if os.name == 'nt' else ''
        return tools / (name + suffix)

    for directory in ('assets', 'native', 'gen', 'classes', 'dex'):
        (work / directory).mkdir()
    sherpa = unpack(dependency(SHERPA), work, 'sherpa')
    kotlin = dependency(KOTLIN)
    rapidocr = unpack(dependency(OCR), work, 'rapidocr')
    res = work / 'res.zip'
    base = work / 'base.apk'
    run(tool('aapt2'), 'compile', '--dir', MAIN / 'res', '-o', res)
    run(tool('aapt2'), 'link', '-I', platform, '--manifest', MAIN / 'AndroidManifest.xml',
        '--java', work / 'gen', '-A', work / 'assets', '-o', base, res)
    sources = [*sorted((MAIN / 'java').rglob('*.java')), *sorted((work / 'gen').rglob('*.java'))]
    libs = [sherpa, kotlin, rapidocr]
    run(jdk('javac'), '--release', '11', '-encoding', 'UTF-8', '-classpath',
        os.pathsep.join(map(str, [platform, *libs])), '-d', work / 'classes', *sources)
    run(jdk('jar'), '--create', '--file', work / 'app.jar', '-C', work / 'classes', '.')
    run(tool('d8'), '--release', '--min-api', '29', '--lib', platform, '--output', work / 'dex', work / 'app.jar', *libs)
    with ZipFile(base, 'a', compression=ZIP_STORED) as apk:
        for dex in sorted((work / 'dex').glob('classes*.dex')):
            apk.write(dex, dex.name)
        for lib in sorted((work / 'native').glob('*.so')):
            apk.write(lib, f'lib/arm64-v8a/{lib.name}')
    aligned = work / 'aligned.apk'
    run(tool('zipalign'), '-f', '-P', '16', '4', base, aligned)
    output = aligned
    if not args.unsigned:
        output = work / 'signed.apk'
        run(tool('apksigner'), 'sign', '--ks', args.keystore, '--ks-key-alias', args.alias,
            '--ks-pass', 'env:' + args.keystore_pass_env, '--v4-signing-enabled', 'false',
            '--out', output, aligned, env=args.signing_env)
        cert = run(tool('apksigner'), 'verify', '--print-certs', output, capture=True)
        fingerprints = re.findall(r'(?m)^Signer #\d+ certificate SHA-256 digest: ([0-9a-fA-F]{64})\s*$', cert)
        if len(fingerprints) != 1 or (args.expected_cert_sha256 and fingerprints[0].lower() != args.expected_cert_sha256.lower()):
            raise ValueError('Unexpected signing certificate')
        print('Signing certificate verified')
    run(tool('zipalign'), '-c', '-P', '16', '4', output)
    badging = run(tool('aapt'), 'dump', 'badging', output, capture=True)
    if not all(item in badging for item in (f"package: name='{PACKAGE}' versionCode='5' versionName='0.4.0'",
                                            'android.permission.RECORD_AUDIO', "native-code: 'arm64-v8a'")):
        raise ValueError('Unexpected package identity, permission or architecture')
    for filename, required in {
        'AndroidManifest.xml': ['VoiceEngineService', PACKAGE + '.permission.VOICE_ENGINE', 'ScreenContextService',
                                'BIND_ACCESSIBILITY_SERVICE', 'VoiceInputMethodService', 'BIND_INPUT_METHOD'],
        'res/xml/screen_context_service.xml': ['canTakeScreenshot.*0xffffffff', 'canRetrieveWindowContent.*0xffffffff'],
        'res/xml/voice_method.xml': ['imeSubtypeMode.*"voice"'],
    }.items():
        xml = run(tool('aapt'), 'dump', 'xmltree', output, filename, capture=True)
        if not all(re.search(item, xml) for item in required):
            raise ValueError(f'Invalid {filename}')
    with ZipFile(output) as apk:
        files = ['classes.dex', 'assets/ppocr_keys_v1.txt', 'assets/ch_PP-OCRv3_rec_infer.bin',
                 'lib/arm64-v8a/libsherpa-onnx-jni.so', 'lib/arm64-v8a/libonnxruntime.so', 'lib/arm64-v8a/libRapidOcr.so']
        files.extend(f'assets/{p.name}' for p in (work / 'assets').iterdir())
        if any(not apk.getinfo(item).file_size for item in files):
            raise ValueError('Empty APK component')
        for name in apk.namelist():
            if re.fullmatch(r'classes\d*\.dex', name) and re.search(rb'(?<![A-Za-z0-9])sk-(?:ws-|[a-f0-9]{30,})', apk.read(name)):
                raise ValueError('Possible embedded credential')
    kind = 'unsigned' if args.unsigned else 'release'
    dest = ROOT / 'downloads/android/self-signed' / f'{PACKAGE}-{kind}.apk'
    dest.parent.mkdir(parents=True, exist_ok=True)
    output.replace(dest)
    print(f'{dest.name} SHA-256 {digest(dest)}')


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--test-only', action='store_true')
    mode.add_argument('--unsigned', action='store_true')
    mode.add_argument('--keystore', type=Path)
    parser.add_argument('--alias', default='voxime')
    parser.add_argument('--keystore-pass-env', default='ANDROID_KEYSTORE_PASS')
    parser.add_argument('--expected-cert-sha256')
    parser.add_argument('--sdk', type=Path, default=os.getenv('ANDROID_HOME') or os.getenv('ANDROID_SDK_ROOT')
                        or Path.home() / 'AppData/Local/Android/Sdk')
    args = parser.parse_args()
    if args.keystore:
        args.keystore = args.keystore.resolve(strict=True)
        password = os.environ.pop(args.keystore_pass_env, None)
        if not password:
            parser.error('Missing signing password environment variable')
        args.signing_env = {**os.environ, args.keystore_pass_env: password}
    if BUILD.is_symlink() or BUILD.is_junction():
        raise ValueError('Refusing linked build output')
    BUILD.mkdir(exist_ok=True)
    tests()
    if not args.test_only:
        args.sdk = args.sdk.resolve()
        with tempfile.TemporaryDirectory(dir=BUILD) as tmp:
            build(args, Path(tmp))


if __name__ == '__main__':
    main()
