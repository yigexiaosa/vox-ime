import asyncio
import json
import secrets
from contextlib import asynccontextmanager
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Query, Request
from pydantic import BaseModel, Field, ValidationError

from .asr_router import AsrRouter
from .config import HubSettings
from .inline_guard import visible
from .llm_refiner import LlmRefiner
from .rime_extractor import extract_rime_hotwords
from .storage import HistoryStore, HotwordStore


class Context(BaseModel):
    app_name: str = ''
    window_title: str = ''
    before_cursor: str = Field('', max_length=300)
    selected_text: str = Field('', max_length=10000)
    screen_context: str = Field('', max_length=1200)
    screen_terms: list[str] = Field(default_factory=list, max_length=64)


class Dictation(BaseModel):
    draft_text: str = ''
    asr_text: str = ''
    mode: Literal['dictation', 'rewrite', 'raw'] | None = None
    context: Context = Field(default_factory=Context)


class Vocabulary(BaseModel):
    manual_terms: list[str] = Field(max_length=1000)
    corrections: dict[str, str] = Field(max_length=1000)


def speech(text: str) -> str:
    cleaned = visible(text)
    return cleaned if any(ch.isalnum() for ch in cleaned) else ''


async def parse_request(request):
    kind = request.headers.get('content-type', '').split(';')[0]
    try:
        if kind == 'application/json':
            return Dictation.model_validate(await request.json()), None
        if kind == 'multipart/form-data':
            async with request.form(max_files=1, max_fields=8) as form:
                fields = dict(form)
                audio = fields.pop('audio', None)
                fields['context'] = json.loads(fields.get('context', '{}'))
                if not hasattr(audio, 'read'):
                    raise HTTPException(422, 'Missing audio file')
                content = await audio.read(16 * 1024 * 1024 + 1)
                if len(content) > 16 * 1024 * 1024:
                    raise HTTPException(413, 'Audio too large')
                return Dictation.model_validate(fields), (content, audio.filename or 'voice.wav',
                                                          audio.content_type or 'audio/wav')
    except (ValidationError, ValueError, TypeError) as error:
        raise HTTPException(422, 'Invalid dictation or context') from error
    raise HTTPException(415, 'Use JSON or multipart/form-data')


def create_app(config=None, transport=None):
    config = config or HubSettings()
    store = HotwordStore(config.data_dir)
    history = HistoryStore(config.data_dir)

    async def refresh():
        terms = await asyncio.to_thread(extract_rime_hotwords, config.data_dir / 'webdav' / 'rime')
        return store.update(rime_terms=terms)

    @asynccontextmanager
    async def lifespan(app):
        config.prepare_webdav()
        await history.init()
        await refresh()
        async with httpx.AsyncClient(transport=transport, trust_env=False) as client:
            app.state.asr = AsrRouter(config, client)
            app.state.refiner = LlmRefiner(config, client)
            yield

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    async def authorize(authorization: str = Header('')):
        if config.hub_auth_token and not secrets.compare_digest(
                authorization.encode(), f'Bearer {config.hub_auth_token}'.encode()):
            raise HTTPException(401, 'Invalid bearer token')

    api = APIRouter(prefix='/v1', dependencies=[Depends(authorize)])

    @app.get('/health')
    async def health():
        return {'status': 'ok', 'llm_configured': bool(config.llm_api_key),
                'asr_configured': bool(config.dashscope_api_key or config.fallback_asr_api_key)}

    @api.get('/hotwords')
    async def hotwords():
        return store.read()

    @api.put('/hotwords')
    async def update(vocabulary: Vocabulary):
        return store.update(**vocabulary.model_dump())

    api.add_api_route('/hotwords/refresh-rime', refresh, methods=['POST'])

    @api.get('/history')
    async def recent(limit: int = Query(30, ge=1, le=200)):
        return await history.list_entries(limit)

    @api.post('/voice/finalize')
    async def finalize(request: Request):
        item, audio = await parse_request(request)
        vocabulary = store.read()
        text = item.asr_text.strip()
        source = 'local' if text else 'draft_fallback'
        item.context.screen_context = visible(item.context.screen_context)[:1200]
        item.context.screen_terms = [term[:40] for raw in item.context.screen_terms if (term := visible(raw))][:60]
        if audio:
            asr_terms = list(dict.fromkeys([
                *item.context.screen_terms[:24],
                *vocabulary['manual_terms'],
                *vocabulary['corrections'].values(),
                *vocabulary['rime_terms'],
            ]))
            text, source = await app.state.asr.transcribe(*audio, asr_terms)
        text = speech(text or '') or speech(item.draft_text)
        item.context.selected_text = visible(item.context.selected_text)
        if not text:
            raise HTTPException(422, 'No speech recognized')
        mode = item.mode or ('rewrite' if item.context.selected_text else 'dictation')
        if mode == 'rewrite' and not item.context.selected_text:
            raise HTTPException(422, 'Rewrite requires a selection')
        final, status, tier = await app.state.refiner.refine(text, mode, item.context.model_dump(), vocabulary)
        result = dict(text=final, asr_text=text, mode=mode, asr_source=source, llm_status=status)
        await history.add_entry(draft_text=item.draft_text, **result)
        return {**result, 'polish_tier': tier}

    app.include_router(api)
    return app


app = create_app()
