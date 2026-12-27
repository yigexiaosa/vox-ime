import json
from pathlib import Path

import aiosqlite


class HistoryStore:
    def __init__(self, root: Path):
        self.path = root / 'hub.db'

    async def init(self):
        async with aiosqlite.connect(self.path) as db:
            await db.execute('''CREATE TABLE IF NOT EXISTS history (
                id INTEGER PRIMARY KEY, created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                draft_text TEXT, asr_text TEXT, text TEXT, mode TEXT, asr_source TEXT, llm_status TEXT)''')
            await db.commit()

    async def add_entry(self, **entry):
        async with aiosqlite.connect(self.path) as db:
            await db.execute('''INSERT INTO history(draft_text,asr_text,text,mode,asr_source,llm_status)
                             VALUES(:draft_text,:asr_text,:text,:mode,:asr_source,:llm_status)''', entry)
            await db.commit()

    async def list_entries(self, limit=30):
        async with aiosqlite.connect(self.path) as db:
            db.row_factory = aiosqlite.Row
            rows = await db.execute_fetchall('SELECT * FROM history ORDER BY id DESC LIMIT ?', (limit,))
            return [dict(row) for row in rows]


class HotwordStore:
    def __init__(self, root: Path):
        self.path = root / 'hotwords.json'
        self.data = {'manual_terms': [], 'rime_terms': [], 'corrections': {}}
        if self.path.exists():
            self.data.update(json.loads(self.path.read_text('utf-8')))

    def update(self, **changes):
        data = self.data | changes
        temporary = self.path.with_suffix('.tmp')
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        temporary.replace(self.path)
        self.data = data
        return self.read()

    def read(self):
        merged = self.data['manual_terms'] + self.data['rime_terms']
        return self.data | {'terms': list(dict.fromkeys(merged))}
