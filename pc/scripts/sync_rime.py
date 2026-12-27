import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from voice_pc.config import Settings
from voice_pc.rime_sync import sync_rime_snapshots


if __name__ == '__main__':
    print(json.dumps(sync_rime_snapshots(Settings()), ensure_ascii=False, indent=2))
