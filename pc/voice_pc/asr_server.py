import io
import secrets
import threading

import numpy as np
import soundfile as sf
import uvicorn
from fastapi import Depends, FastAPI, Header, HTTPException, UploadFile
from starlette.concurrency import run_in_threadpool

from .asr_engine import OfflineAsrEngine
from .config import Settings


def decode_audio(content):
    with sf.SoundFile(io.BytesIO(content)) as audio:
        rate = audio.samplerate
        if not (8000 <= rate <= 96000 and 1 <= audio.channels <= 2 and 0 < audio.frames <= rate * 120):
            raise ValueError('Bad format or duration')
        samples = audio.read(dtype='float32', always_2d=True).mean(axis=1)
    if rate != 16000:
        positions = np.arange(round(len(samples) * 16000 / rate)) * (rate / 16000)
        samples = np.interp(positions, np.arange(len(samples)), samples).astype('float32')
    if not samples.size or not np.isfinite(samples).all():
        raise ValueError('Invalid samples')
    return samples


def create_app(engine, settings):
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.get('/health')
    async def health():
        return {'status': 'ok', 'provider': engine.provider}

    async def authorize(authorization: str = Header('')):
        token = settings.pc_asr_auth_token
        if not token or not secrets.compare_digest(authorization.encode(), f'Bearer {token}'.encode()):
            raise HTTPException(401, 'Invalid bearer token')

    @app.post('/v1/transcribe', dependencies=[Depends(authorize)])
    async def transcribe(audio: UploadFile):
        if not audio.size or audio.size > 16 * 1024 * 1024:
            raise HTTPException(413, 'Missing or oversized audio')
        try:
            samples = await run_in_threadpool(decode_audio, await audio.read())
        except (sf.LibsndfileError, ValueError, RuntimeError) as error:
            raise HTTPException(422, 'Invalid audio') from error
        return {'text': await run_in_threadpool(engine.transcribe, samples)}

    return app


def server_for(engine, settings):
    return uvicorn.Server(uvicorn.Config(create_app(engine, settings), host=settings.pc_asr_host,
                                         port=settings.pc_asr_port, access_log=False, log_config=None))


def start_worker(engine, settings):
    server = server_for(engine, settings)
    thread = threading.Thread(target=server.run, daemon=True, name='asr-worker')
    thread.start()
    return server


if __name__ == '__main__':
    config = Settings()
    server_for(OfflineAsrEngine(config.asr_provider), config).run()
