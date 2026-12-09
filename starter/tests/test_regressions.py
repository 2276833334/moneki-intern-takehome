from kbqa.cleaning import clean_rows
import sqlite3
from pathlib import Path
from kbqa.cleaning import _SCHEMA
from kbqa.tools import DataTools


def test_query_metrics_includes_refunds_and_distinct_orders(tmp_path: Path):
    db = tmp_path / "clean.db"
    conn = sqlite3.connect(db)
    conn.executescript(_SCHEMA)
    # 订单 O1 点了两个商品(30元+20元)，另有一笔退款(-10元, qty=1)
    conn.executemany(
        "INSERT INTO sales_clean VALUES (?,?,?,?,?,?,?,?)",
        [
            ("O1", "2026-06-01", "S01", "P01", 1, 3000, "微信", 0),
            ("O1", "2026-06-01", "S01", "P02", 2, 2000, "微信", 0),
            ("R1", "2026-06-01", "S01", "P01", 1, -1000, "微信", 1),
        ],
    )
    conn.commit()
    conn.close()

    tools = DataTools(db)
    try:
        m = tools.query_metrics("2026-06-01", "2026-06-01")
    finally:
        tools.close()

    assert m["net_revenue"] == 40.0
    assert m["refund_amount"] == 10.0
    assert m["orders"] == 1
    assert m["qty"] == 2
    assert m["aov"] == 40.0

def test_multi_item_same_order_kept():
    rows = [
        {"order_id": "O1", "date": "2026-06-01", "store_id": "S01", "product_id": "P01", "qty": "1", "amount": "20.00", "payment": "微信"},
        {"order_id": "O1", "date": "2026-06-01", "store_id": "S01", "product_id": "P02", "qty": "1", "amount": "15.00", "payment": "微信"},
        {"order_id": "O1", "date": "2026-06-01", "store_id": "S01", "product_id": "P02", "qty": "1", "amount": "15.00", "payment": "微信"},
    ]
    kept, report = clean_rows(rows, {"S01"}, {"P01", "P02"})
    assert len(kept) == 2
    assert report.removed["6_duplicate_row"] == 1


