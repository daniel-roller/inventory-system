"""倉儲庫存的核心邏輯。庫存量不另外存，一律由進出紀錄加總。"""
import csv
import io
import sqlite3

REORDER_TIMES = 2  # 補貨時補到安全庫存的幾倍

SCHEMA = """
CREATE TABLE IF NOT EXISTS products (
    id INTEGER PRIMARY KEY,
    sku TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    safety_stock INTEGER NOT NULL DEFAULT 0 CHECK (safety_stock >= 0)
);
CREATE TABLE IF NOT EXISTS movements (
    id INTEGER PRIMARY KEY,
    product_id INTEGER NOT NULL REFERENCES products(id),
    kind TEXT NOT NULL CHECK (kind IN ('入庫', '出庫', '盤點調整')),
    change INTEGER NOT NULL,          -- 入庫是正數，出庫是負數
    reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
"""


def connect(path="inventory.db"):
    # isolation_level=None：交易由我們自己用 BEGIN / COMMIT 控制
    db = sqlite3.connect(path, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    db.executescript(SCHEMA)
    return db


def add_product(db, sku, name, safety_stock=0):
    if not sku.strip() or not name.strip():
        raise ValueError("料號和品名不能空白")
    cur = db.execute(
        "INSERT INTO products (sku, name, safety_stock) VALUES (?, ?, ?)",
        (sku.strip(), name.strip(), safety_stock),
    )
    return cur.lastrowid


def stock(db, product_id):
    row = db.execute(
        "SELECT COALESCE(SUM(change), 0) FROM movements WHERE product_id = ?",
        (product_id,),
    ).fetchone()
    return row[0]


def _record(db, product_id, kind, make_change, reason):
    """在同一個交易裡「檢查庫存」和「寫入紀錄」，中途失敗就全部復原。"""
    db.execute("BEGIN IMMEDIATE")  # 先鎖住寫入，避免兩人同時出同一批貨
    try:
        current = stock(db, product_id)
        change = make_change(current)
        if current + change < 0:
            raise ValueError(f"庫存不足：目前只有 {current}")
        db.execute(
            "INSERT INTO movements (product_id, kind, change, reason) VALUES (?, ?, ?, ?)",
            (product_id, kind, change, reason),
        )
        db.execute("COMMIT")
    except Exception:
        db.execute("ROLLBACK")
        raise


def _positive(qty):
    if qty <= 0:
        raise ValueError("數量必須大於 0")


def stock_in(db, product_id, qty, reason=""):
    _positive(qty)
    _record(db, product_id, "入庫", lambda current: qty, reason)


def stock_out(db, product_id, qty, reason=""):
    _positive(qty)
    _record(db, product_id, "出庫", lambda current: -qty, reason)


def adjust(db, product_id, counted, reason):
    """盤點：填實際數到的數量，系統自己算差額。"""
    if counted < 0:
        raise ValueError("盤點數量不能是負數")
    if not reason.strip():
        raise ValueError("盤點調整一定要寫原因")
    _record(db, product_id, "盤點調整", lambda current: counted - current, reason.strip())


def stock_list(db):
    return [dict(r) for r in db.execute("""
        SELECT p.id, p.sku, p.name, p.safety_stock,
               COALESCE(SUM(m.change), 0) AS qty
        FROM products p LEFT JOIN movements m ON m.product_id = p.id
        GROUP BY p.id ORDER BY p.sku
    """)]


def low_stock(db):
    return [p for p in stock_list(db) if p["qty"] < p["safety_stock"]]


def reorder_list(db):
    """低庫存的產品，加上建議補貨量：補到安全庫存的 REORDER_TIMES 倍。"""
    return [{**p, "suggest": p["safety_stock"] * REORDER_TIMES - p["qty"]} for p in low_stock(db)]


def report(db, start, end):
    """start、end 是 'YYYY-MM-DD'，兩天都算在內。期初＋入庫－出庫＋盤點增減＝期末。"""
    rows = [dict(r) for r in db.execute("""
        SELECT p.sku, p.name,
               SUM(CASE WHEN date(m.created_at) < :start THEN m.change ELSE 0 END) AS opening,
               SUM(CASE WHEN date(m.created_at) >= :start AND m.kind = '入庫' THEN m.change ELSE 0 END) AS total_in,
               SUM(CASE WHEN date(m.created_at) >= :start AND m.kind = '出庫' THEN -m.change ELSE 0 END) AS total_out,
               SUM(CASE WHEN date(m.created_at) >= :start AND m.kind = '盤點調整' THEN m.change ELSE 0 END) AS total_adjust
        FROM movements m JOIN products p ON p.id = m.product_id
        WHERE date(m.created_at) <= :end
        GROUP BY p.id ORDER BY p.sku
    """, {"start": start, "end": end})]
    for r in rows:
        r["closing"] = r["opening"] + r["total_in"] - r["total_out"] + r["total_adjust"]
    # 整段期間都是 0 的產品不用列
    return [r for r in rows if any(r[k] for k in ("opening", "total_in", "total_out", "total_adjust"))]


def report_csv(rows):
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["料號", "品名", "期初", "入庫", "出庫", "盤點增減", "期末"])
    for r in rows:
        # 避免 Excel 把 = 開頭的文字當公式執行
        text = ["'" + v if v.startswith(("=", "+", "-", "@")) else v for v in (r["sku"], r["name"])]
        writer.writerow(text + [r["opening"], r["total_in"], r["total_out"], r["total_adjust"], r["closing"]])
    return out.getvalue()


def history(db, product_id):
    return [dict(r) for r in db.execute(
        "SELECT created_at, kind, change, reason FROM movements WHERE product_id = ? ORDER BY id DESC",
        (product_id,),
    )]


def seed(db):
    """放虛構範例資料；已經有產品就不動。"""
    if db.execute("SELECT 1 FROM products").fetchone():
        return
    samples = [("NB-001", "商用筆電 14 吋", 5, 12), ("SW-024", "24 埠交換器", 3, 2),
               ("AP-006", "無線基地台", 4, 10), ("SV-100", "入門伺服器", 2, 3)]
    for sku, name, safety, qty in samples:
        stock_in(db, add_product(db, sku, name, safety), qty, "期初庫存（虛構資料）")
