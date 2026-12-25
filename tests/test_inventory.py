import sqlite3

import pytest

import inventory as inv


@pytest.fixture
def db():
    return inv.connect(":memory:")


@pytest.fixture
def pid(db):
    return inv.add_product(db, "T-1", "測試品", safety_stock=5)


def test_stock_is_sum_of_movements(db, pid):
    inv.stock_in(db, pid, 10)
    inv.stock_out(db, pid, 3)
    assert inv.stock(db, pid) == 7


def test_cannot_ship_more_than_stock(db, pid):
    inv.stock_in(db, pid, 2)
    with pytest.raises(ValueError):
        inv.stock_out(db, pid, 3)
    assert inv.stock(db, pid) == 2


def test_quantity_must_be_positive(db, pid):
    for bad in (0, -1):
        with pytest.raises(ValueError):
            inv.stock_in(db, pid, bad)


def test_adjust_needs_reason(db, pid):
    with pytest.raises(ValueError):
        inv.adjust(db, pid, 4, "  ")
    inv.adjust(db, pid, 4, "盤點短少")
    assert inv.stock(db, pid) == 4


def test_low_stock_warning(db, pid):
    inv.stock_in(db, pid, 4)
    assert [p["sku"] for p in inv.low_stock(db)] == ["T-1"]
    inv.stock_in(db, pid, 1)
    assert inv.low_stock(db) == []


def test_report_totals(db, pid):
    inv.stock_in(db, pid, 10)
    inv.stock_out(db, pid, 4)
    inv.adjust(db, pid, 5, "損壞")
    row = inv.report(db, "2000-01-01", "2999-12-31")[0]
    assert (row["total_in"], row["total_out"], row["total_adjust"]) == (10, 4, -1)


def test_failed_write_rolls_back(db, pid):
    inv.stock_in(db, pid, 5)
    db.execute("""CREATE TRIGGER boom AFTER INSERT ON movements
                  BEGIN SELECT RAISE(ABORT, '模擬寫入失敗'); END""")
    with pytest.raises(sqlite3.IntegrityError):
        inv.stock_out(db, pid, 1)
    assert inv.stock(db, pid) == 5
    assert not db.in_transaction


def test_report_csv(db):
    pid = inv.add_product(db, "T-2", "=危險,品名")
    inv.stock_in(db, pid, 3)
    text = inv.report_csv(inv.report(db, "2000-01-01", "2999-12-31"))
    assert text.splitlines()[1] == 'T-2,"\'=危險,品名",0,3,0,0,3'


def _add_on(db, pid, kind, change, day):
    db.execute("INSERT INTO movements (product_id, kind, change, created_at) VALUES (?, ?, ?, ?)",
               (pid, kind, change, f"{day} 10:00:00"))


def test_report_opening_and_closing_balance(db, pid):
    _add_on(db, pid, "入庫", 20, "2026-11-30")
    _add_on(db, pid, "入庫", 5, "2026-12-01")   # 第一天要算在期間內
    _add_on(db, pid, "出庫", -8, "2026-12-31")  # 最後一天也要算
    _add_on(db, pid, "盤點調整", -1, "2026-12-15")
    _add_on(db, pid, "入庫", 100, "2027-01-01")  # 期間之後，不能算進來
    row = inv.report(db, "2026-12-01", "2026-12-31")[0]
    assert [row[k] for k in ("opening", "total_in", "total_out", "total_adjust", "closing")] == [20, 5, 8, -1, 16]


def test_report_keeps_products_without_movement(db, pid):
    _add_on(db, pid, "入庫", 20, "2026-11-30")
    row = inv.report(db, "2026-12-01", "2026-12-31")[0]
    assert (row["opening"], row["total_in"], row["closing"]) == (20, 0, 20)
    assert inv.report(db, "2026-10-01", "2026-10-31") == []


def test_reorder_suggests_up_to_double_safety_stock(db, pid):
    inv.stock_in(db, pid, 4)  # 安全庫存 5，補到 10 還差 6
    assert [(p["sku"], p["suggest"]) for p in inv.reorder_list(db)] == [("T-1", 6)]
    inv.stock_in(db, pid, 6)
    assert inv.reorder_list(db) == []
