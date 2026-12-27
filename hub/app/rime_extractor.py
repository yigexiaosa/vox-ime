import re
from pathlib import Path


def extract_rime_hotwords(rime_dir: Path, min_commits: int = 2, max_terms: int = 500) -> list[str]:
    counts = {}
    for path in rime_dir.rglob('*.userdb.txt'):
        if not path.is_file() or path.is_symlink():
            continue
        with path.open(encoding='utf-8-sig', errors='replace') as entries:
            for entry in entries:
                if entry.startswith('#'):
                    continue
                fields = entry.rstrip().split('\t')
                if len(fields) != 3:
                    continue
                term, code, metadata = fields
                # librime 的部分导出版本将编码放在第一列。
                if term.endswith(' ') and not code.endswith(' '):
                    term = code
                term = term.strip()
                commits = re.search(r'(?:^|\s)c=(-?\d+)(?:\s|$)', metadata)
                if commits and 2 <= len(term) <= 12:
                    count = int(commits[1])
                    if count > 0 and count >= min_commits:
                        counts[term] = max(count, counts.get(term, 0))
    return sorted(counts, key=lambda word: (-counts[word], word))[:max_terms]
