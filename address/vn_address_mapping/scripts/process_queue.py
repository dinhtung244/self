"""Process checkpoints while the separate collector drains its public URL queue."""
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
while True:
    for args in [('parse','--ocr'),('extract',)]:
        subprocess.run([sys.executable,'-m','pipeline',*args],cwd=ROOT,check=True)
    db=sqlite3.connect(ROOT/'work/state.sqlite3')
    pending=db.execute("SELECT COUNT(*) FROM documents WHERE state IN ('queued','downloaded')").fetchone()[0]
    db.close()
    print('Processor checkpoint; pending collection/parsing:',pending,flush=True)
    if not pending: break
    time.sleep(20)
subprocess.run([sys.executable,'-m','pipeline','export'],cwd=ROOT,check=True)
