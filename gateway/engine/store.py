import asyncio, json, time, sqlite3, os
from pathlib import Path

DB = Path(__file__).parent / "cockpit.db"
NDJSON_DIR = Path(__file__).parent / "events"

def init_db():
    con = sqlite3.connect(DB)
    cur = con.cursor()
    cur.executescript("""
    CREATE TABLE IF NOT EXISTS events (seq INTEGER, acc TEXT, ts TEXT, type TEXT, payload TEXT, PRIMARY KEY(acc,seq));
    CREATE TABLE IF NOT EXISTS accounts (id TEXT PRIMARY KEY, name TEXT, emu TEXT, state TEXT, last_seq INTEGER DEFAULT 0);
    """)
    # seed accounts
    for aid,name,emu in [("datengu","大天狗","MuMu 12"),("xiaoA","小号A","MuMu 12"),("xiaoB","小号B","LDPlayer 9")]:
        cur.execute("INSERT OR IGNORE INTO accounts(id,name,emu,state,last_seq) VALUES(?,?,?,?,0)",(aid,name,emu,"IDLE"))
    con.commit(); con.close()

def append_event(acc, evt):
    con = sqlite3.connect(DB)
    cur = con.cursor()
    cur.execute("INSERT OR REPLACE INTO events(seq,acc,ts,type,payload) VALUES(?,?,?,?,?)",
                (evt["seq"], acc, evt["ts"], evt["type"], json.dumps(evt, ensure_ascii=False)))
    cur.execute("UPDATE accounts SET last_seq=? WHERE id=?", (evt["seq"], acc))
    con.commit(); con.close()
    # also ndjson
    NDJSON_DIR.mkdir(exist_ok=True)
    d = NDJSON_DIR / acc; d.mkdir(exist_ok=True)
    (d / "events.ndjson").open("a", encoding="utf-8").write(json.dumps(evt, ensure_ascii=False)+"\n")

init_db()
print("db ready", DB)
