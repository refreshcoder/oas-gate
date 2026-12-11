import asyncio, json, time, sqlite3, os
from pathlib import Path

# 单容器部署把 DB 放到独立的 bind mount 目录，避免单文件 bind mount +
# overlay 上的 SQLite WAL 出现卡死；默认仍是 gateway/engine/cockpit.db。
DB = Path(os.environ.get("OAS_DB") or (Path(__file__).parent / "cockpit.db"))
# gateway 自己的一份 NDJSON 镜像（tap 写的是 OAS_EVENT_ROOT，那个才是权威来源）。
# 这里按天轮转，好让 retention 能一并清理 —— 之前是单文件 events.ndjson 无限追加。
NDJSON_DIR = Path(__file__).parent / "events"


def _connect() -> sqlite3.Connection:
    """统一连接：WAL 下读写并发时给一点锁等待，避免偶发 'database is locked'。"""
    con = sqlite3.connect(DB, timeout=5)
    con.execute("PRAGMA busy_timeout=5000")
    return con


def init_db():
    con = _connect()
    cur = con.cursor()
    # WAL 是**数据库文件级**的持久设置，设一次即可；所有连接自动生效。
    # 好处：tail 写 events 时，历史页 / 归因 / 快照的读不会被写锁阻塞。
    # 不改 synchronous（保持默认 FULL），不为了性能牺牲掉电 durability ——
    # 事件本来还有 NDJSON 兜底，不差这点 fsync。
    cur.execute("PRAGMA journal_mode=WAL")
    cur.executescript("""
    CREATE TABLE IF NOT EXISTS events (seq INTEGER, acc TEXT, ts TEXT, type TEXT, payload TEXT, PRIMARY KEY(acc,seq));
    CREATE TABLE IF NOT EXISTS accounts (id TEXT PRIMARY KEY, name TEXT, emu TEXT, state TEXT, last_seq INTEGER DEFAULT 0);
    """)
    # 不再预置演示账号：新用户 clone 后看到「大天狗/小号A/小号B」会误以为是自己的
    # 真实账号。账号改为从 OAS 的 config/*.json 自动发现（main.discover_accounts）。
    con.commit(); con.close()

def append_event(acc, evt):
    con = _connect()
    cur = con.cursor()
    cur.execute("INSERT OR REPLACE INTO events(seq,acc,ts,type,payload) VALUES(?,?,?,?,?)",
                (evt["seq"], acc, evt["ts"], evt["type"], json.dumps(evt, ensure_ascii=False)))
    cur.execute("UPDATE accounts SET last_seq=? WHERE id=?", (evt["seq"], acc))
    con.commit(); con.close()
    # also ndjson（按天轮转，retention 可清理）
    NDJSON_DIR.mkdir(exist_ok=True)
    d = NDJSON_DIR / acc; d.mkdir(exist_ok=True)
    day = str(evt.get("ts") or "")[:10] or time.strftime("%Y-%m-%d")
    (d / f"{day}.ndjson").open("a", encoding="utf-8").write(json.dumps(evt, ensure_ascii=False)+"\n")

init_db()
print("db ready", DB)
