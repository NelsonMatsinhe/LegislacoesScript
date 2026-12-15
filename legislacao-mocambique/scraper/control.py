"""Estado operacional partilhado entre processos, separado do catálogo."""
from contextlib import contextmanager, closing
from hashlib import sha256
import fcntl
import random
import sqlite3
import time


class PortalUnavailable(RuntimeError):
    pass


class Control:
    def __init__(self, base):
        import os
        self.folder = base/'cache'/'controlo'
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path = self.folder.parent/'pausas.sqlite3'
        self.jitter = max(0.0,min(2.0,float(os.getenv('REQUEST_JITTER','0.35'))))
        with self.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS pauses(host TEXT PRIMARY KEY, until REAL);
                CREATE TABLE IF NOT EXISTS health(
                    host TEXT PRIMARY KEY, state TEXT, reason TEXT, updated REAL,
                    held INTEGER DEFAULT 0, last_collection REAL,
                    failures INTEGER DEFAULT 0, last_success REAL, last_error TEXT);
                CREATE TABLE IF NOT EXISTS history(
                    host TEXT, stamp REAL, state TEXT, reason TEXT, status INTEGER);
                CREATE INDEX IF NOT EXISTS history_time ON history(host,stamp);
                CREATE TABLE IF NOT EXISTS traffic(host TEXT, stamp REAL);
                CREATE INDEX IF NOT EXISTS traffic_time ON traffic(host,stamp);
            """)

    @contextmanager
    def db(self):
        with closing(sqlite3.connect(self.path, timeout=15)) as db, db:
            db.row_factory = sqlite3.Row
            yield db

    @contextmanager
    def lock(self, host):
        path = self.folder/(sha256(host.encode()).hexdigest()+'.lock')
        with path.open('a') as stream:
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise PortalUnavailable(f'{host} ocupado') from None
            yield

    def status(self, host):
        with self.db() as db:
            row = db.execute('SELECT * FROM health WHERE host=?',(host,)).fetchone()
            pause = db.execute('SELECT until FROM pauses WHERE host=?',(host,)).fetchone()
        result = dict(row) if row else dict(host=host, held=0, failures=0, state='UNKNOWN')
        result['remaining'] = max(0, pause[0]-time.time()) if pause else 0
        return result

    def event(self, host, state, reason, code=None, *, hold=False, delay=0, failure=False):
        now = time.time()
        with self.db() as db:
            db.execute('INSERT OR IGNORE INTO health(host) VALUES(?)',(host,))
            db.execute("""UPDATE health SET state=?,reason=?,updated=?,held=max(held,?),
                failures=CASE WHEN ? THEN failures+1 WHEN ?='HEALTHY' THEN 0 ELSE failures END,
                last_success=CASE WHEN ?='HEALTHY' THEN ? ELSE last_success END,
                last_error=CASE WHEN ?='HEALTHY' THEN last_error ELSE ? END
                WHERE host=? AND held=0""",
                (state,reason,now,hold,failure,state,state,now,state,reason,host))
            db.execute('INSERT INTO history VALUES(?,?,?,?,?)',(host,now,state,reason,code))
            db.execute('DELETE FROM history WHERE host=? AND stamp<?',(host,now-30*86400))
            if delay:
                db.execute("""INSERT INTO pauses VALUES(?,?) ON CONFLICT(host)
                    DO UPDATE SET until=max(until,excluded.until)""",(host,now+delay))

    def collected(self,host):
        with self.db() as db:
            db.execute("UPDATE health SET last_collection=? WHERE host=?",(time.time(),host))

    def resume(self, host):
        with self.lock(host), self.db() as db:
            changed = db.execute("""UPDATE health SET held=0,state='DEGRADED',reason='manual_resume',
                updated=?,failures=0 WHERE host=? AND held=1""",(time.time(),host)).rowcount
            if changed:
                db.execute("INSERT INTO history VALUES(?,?,'DEGRADED','manual_resume',NULL)",(host,time.time()))
            return bool(changed)

    def expire(self, host):
        now = time.time()
        with self.lock(host), self.db() as db:
            pause = db.execute('SELECT until FROM pauses WHERE host=?',(host,)).fetchone()
            held = db.execute('SELECT held FROM health WHERE host=?',(host,)).fetchone()
            if not pause or pause[0] > now or (held and held[0]):
                return False
            db.execute('DELETE FROM pauses WHERE host=?',(host,))
            changed = db.execute("""UPDATE health SET state='DEGRADED',reason='pause_expired',updated=?
                WHERE host=? AND held=0""",(now,host)).rowcount
            if changed:
                db.execute("INSERT INTO history VALUES(?,?,'DEGRADED','pause_expired',NULL)",(host,now))
            return bool(changed)

    def reserve(self, host, interval, limit, window):
        # Chamado sob exclusão por domínio. Não manter transacções durante a espera.
        now = time.time()
        with self.db() as db:
            db.execute('DELETE FROM traffic WHERE host=? AND stamp<=?',(host,now-window))
            n,first,last = db.execute('SELECT count(*),min(stamp),max(stamp) FROM traffic WHERE host=?',(host,)).fetchone()
        if n >= limit:
            delay = (first+window-now) * (1+random.uniform(0,self.jitter))
            self.event(host,'RATE_LIMITED','local_budget',delay=delay)
            raise PortalUnavailable(f'Limite local de {host}')
        if last is not None and last+interval>now:
            time.sleep(max(0,(last+interval-now) * (1+random.uniform(0,self.jitter))))
        with self.db() as db:
            db.execute('INSERT INTO traffic VALUES(?,?)',(host,time.time()))
