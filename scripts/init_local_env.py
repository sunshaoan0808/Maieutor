"""Create first-run Docker settings. Never replace an existing encryption key."""
from pathlib import Path
import os
import secrets


def initialize(root: Path) -> bool:
    path = root / '.env'
    keys = {'SECRET_KEY', 'AI_KEY_ENCRYPTION_SECRET', 'DB_PASSWORD'}
    lines = (root / '.env.example').read_text(encoding='utf-8').splitlines()
    for index, line in enumerate(lines):
        key, _, _ = line.partition('=')
        if key in keys:
            lines[index] = f'{key}={secrets.token_urlsafe(48)}'
            keys.remove(key)
    if keys:
        raise RuntimeError('Missing fields in .env.example: ' + ', '.join(sorted(keys)))
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return False
    with os.fdopen(fd, 'w', encoding='utf-8') as output:
        output.write('\n'.join(lines) + '\n')
    return True


if __name__ == '__main__':
    created = initialize(Path(__file__).resolve().parents[1])
    print('Created private .env for local Docker.' if created else 'Kept existing .env unchanged.')
