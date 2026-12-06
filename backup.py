"""Create a consistent, independent SQLite snapshot, including committed WAL data."""
import argparse
import os
import sqlite3
from pathlib import Path


def snapshot(database, destination):
    source=Path(database).resolve(strict=True)
    target=Path(destination).resolve()
    target.parent.mkdir(parents=True,exist_ok=True)
    fd=os.open(target,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600);os.close(fd)
    a=b=None
    try:
        a=sqlite3.connect(source.as_uri()+'?mode=ro',uri=True);b=sqlite3.connect(target)
        a.backup(b)
        if b.execute('PRAGMA integrity_check').fetchone()[0]!='ok':raise RuntimeError('Snapshot did not pass integrity check.')
    except BaseException:
        if b:b.close()
        target.unlink(missing_ok=True)
        raise
    finally:
        if a:a.close()
        if b:b.close()

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('destination');args=parser.parse_args()
    snapshot(Path(os.getenv('TRACEFIELD_DATA',Path(__file__).parent/'instance'))/'study.db',args.destination)
    print('Verified database snapshot created.')
