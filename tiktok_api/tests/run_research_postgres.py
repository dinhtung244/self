"""Run all tests against disposable local PostgreSQL and the real scan_tiktok dataset."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    if not (ROOT / 'scan_tiktok/research_prepared/ads.jsonl').exists():
        raise SystemExit('Missing real scan_tiktok dataset; no mock replacement is used.')
    try:
        import embedded_postgres
        import fasteners
    except ImportError:
        raise SystemExit('Install optional local test dependency: embedded-postgres==18.6.3') from None
    # PostgreSQL Unix socket paths are length-limited (macOS TMPDIR is often long).
    with tempfile.TemporaryDirectory(prefix='lr-', dir='/tmp' if Path('/tmp').is_dir() else None) as tmp:
        folder = Path(tmp)
        # Keep test runtime/locks in the temporary directory, including on macOS.
        embedded_postgres.PostgresServer.runtime_path = folder
        embedded_postgres.PostgresServer._lock = fasteners.InterProcessLock(folder / 'postgres.lock')
        with embedded_postgres.get_server(folder / 'data', cleanup_mode='delete') as pg:
            os.environ['RESEARCH_TEST_DATABASE_URL'] = pg.get_uri()
            suite = unittest.defaultTestLoader.discover(str(ROOT / 'tests'))
            result = unittest.TextTestRunner(verbosity=1).run(suite)
            return not result.wasSuccessful()


if __name__ == '__main__':
    raise SystemExit(main())
