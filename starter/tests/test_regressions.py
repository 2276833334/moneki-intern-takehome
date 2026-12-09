from kbqa.cleaning import clean_rows


def test_multi_item_same_order_kept():
    rows = [
        {"order_id": "O1", "date": "2026-06-01", "store_id": "S01", "product_id": "P01", "qty": "1", "amount": "20.00", "payment": "微信"},
        {"order_id": "O1", "date": "2026-06-01", "store_id": "S01", "product_id": "P02", "qty": "1", "amount": "15.00", "payment": "微信"},
        {"order_id": "O1", "date": "2026-06-01", "store_id": "S01", "product_id": "P02", "qty": "1", "amount": "15.00", "payment": "微信"},
    ]
    kept, report = clean_rows(rows, {"S01"}, {"P01", "P02"})
    assert len(kept) == 2
    assert report.removed["6_duplicate_row"] == 1