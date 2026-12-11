from kbqa.cleaning import clean_rows
import sqlite3
from pathlib import Path
from kbqa.cleaning import _SCHEMA
from kbqa.tools import DataTools
from kbqa.loader import load_knowledge_base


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





def test_loader_reads_txt_and_html(tmp_path: Path):
    (tmp_path / "KB-901_notice.txt").write_text("测试通知正文", encoding="utf-8")
    (tmp_path / "KB-902_page.html").write_text("<html><body><p>测试网页正文</p></body></html>", encoding="utf-8")
    docs, _ = load_knowledge_base(tmp_path)
    ids = {d.doc_id for d in docs}
    assert ids == {"KB-901", "KB-902"}

from kbqa.index import build_index


def test_build_index_keeps_all_chunks_per_doc(tmp_path: Path):
    long_doc = "# 第一节\n" + ("外卖退款规则说明。" * 80) + "\n\n# 第二节\n" + ("会员充值规则说明。" * 80)
    (tmp_path / "KB-903_long.md").write_text(long_doc, encoding="utf-8")
    idx = build_index(tmp_path)
    assert len(idx.chunks) > 1

from kbqa.index import content_key, load_index


def test_content_key_changes_when_kb_changes(tmp_path: Path):
    doc = tmp_path / "KB-904_rule.md"
    doc.write_text("版本一：满 100 减 10", encoding="utf-8")
    key1 = content_key(tmp_path)
    cache = tmp_path / "index.json"
    idx1 = load_index(tmp_path, cache)
    assert "满 100 减 10" in idx1.texts["KB-904"]

    doc.write_text("版本二：满 100 减 20", encoding="utf-8")
    key2 = content_key(tmp_path)
    assert key1 != key2
    idx2 = load_index(tmp_path, cache)
    assert "满 100 减 20" in idx2.texts["KB-904"]

from kbqa.tokenizer import tokenize


def test_tokenize_chinese_and_mixed_text():
    tokens = tokenize("外卖订单多久内可以申请退款")
    assert "外卖" in tokens
    assert "退款" in tokens
    mixed = tokenize("牛肉poke")
    assert "牛肉" in mixed
    assert "poke" in mixed

from fastapi.testclient import TestClient
from kbqa.config import load_settings
from kbqa.server import app


def test_health_kb_docs_excludes_non_kb_files():
    docs, _ = load_knowledge_base(load_settings().kb_dir)
    with TestClient(app) as client:
        resp = client.get("/api/health")
        assert resp.status_code == 200
        assert resp.json()["kb_docs"] == len(docs)

def test_doc_id_prefers_filename_over_front_matter(tmp_path: Path):
    (tmp_path / "KB-074_conflict.md").write_text(
        "---\n"
        "doc_id: KB-047\n"
        "title: 冲突测试文档\n"
        "---\n"
        "正文内容\n",
        encoding="utf-8",
    )
    (tmp_path / "notes.md").write_text(
        "---\n"
        "doc_id: KB-099\n"
        "---\n"
        "非 KB 编号文件不应被加载\n",
        encoding="utf-8",
    )
    docs, _ = load_knowledge_base(tmp_path)
    ids = {d.doc_id for d in docs}
    assert ids == {"KB-074"}

def test_clean_rows_excludes_zero_amount():
    rows = [
        {"order_id": "O1", "date": "2026-06-01", "store_id": "S01", "product_id": "P01", "qty": "1", "amount": "20.00", "payment": "微信"},
        {"order_id": "R1", "date": "2026-06-01", "store_id": "S01", "product_id": "P01", "qty": "1", "amount": "-10.00", "payment": "微信"},
        {"order_id": "Z1", "date": "2026-06-01", "store_id": "S01", "product_id": "P01", "qty": "1", "amount": "0.00", "payment": "微信"},
        {"order_id": "Z2", "date": "2026-06-01", "store_id": "S01", "product_id": "P01", "qty": "1", "amount": "¥0.00", "payment": "微信"},
        {"order_id": "Z3", "date": "2026-06-01", "store_id": "S01", "product_id": "P01", "qty": "1", "amount": "0", "payment": "微信"},
        {"order_id": "Z4", "date": "2026-06-01", "store_id": "S01", "product_id": "P01", "qty": "1", "amount": "-0.00", "payment": "微信"},
    ]
    kept, report = clean_rows(rows, {"S01"}, {"P01"})
    assert len(kept) == 2
    assert report.kept_sales_rows == 1
    assert report.kept_refund_rows == 1
    assert {r[0] for r in kept} == {"O1", "R1"}
    assert report.removed["7_zero_amount"] == 4


def test_retrieve_store_alias_matches_yaml_stores_notice(tmp_path: Path):
    import shutil
    from datetime import date
    from kbqa.retriever import Retriever

    kb_copy = tmp_path / "kb"
    shutil.copytree(load_settings().kb_dir, kb_copy)
    kb003 = kb_copy / "handbook" / "KB-003_商品与门店别名词典.md"
    kb003_text = kb003.read_text(encoding="utf-8")
    assert "Arigato Sando" in kb003_text
    kb003.write_text(
        kb003_text.replace("Arigato Sando | S04 |", "Arigato Sando | S04 | 三明治店、"),
        encoding="utf-8",
    )
    (kb_copy / "notices" / "KB-075_延长营业通知.md").write_text(
        "---\n"
        "doc_id: KB-075\n"
        "title: 周末营业时间延长通知\n"
        "type: 通知\n"
        "status: 现行\n"
        "effective_from: 2026-08-22\n"
        "stores: [S04]\n"
        "---\n\n"
        "# 周末营业时间延长通知\n\n"
        "自 2026-08-22 起，周五、周六营业至 22:00。\n",
        encoding="utf-8",
    )
    idx = build_index(kb_copy)
    retriever = Retriever(idx, date(2026, 9, 1))
    res = retriever.search("三明治店周五开到几点", top_k=5)
    top_docs = [h.doc_id for h in res.hits]
    assert "KB-075" in top_docs


def test_retrieve_historical_as_of_returns_version_valid_at_time(tmp_path: Path):
    import shutil
    from datetime import date
    from kbqa.retriever import Retriever

    kb_copy = tmp_path / "kb"
    shutil.copytree(load_settings().kb_dir, kb_copy)

    # 场景 1 & 2：使用原知识库版本链（KB-012->KB-013 于 2026-06-15 切换，KB-010->KB-011 于 2026-07-01 切换）
    idx1 = build_index(kb_copy)
    retriever1 = Retriever(idx1, date(2026, 9, 1))

    res_may = retriever1.search("2026年5月的时候外卖订单的退款期限是多久", top_k=5)
    may_docs = [h.doc_id for h in res_may.hits]
    assert "KB-012" in may_docs
    assert "KB-013" not in may_docs

    res_jun = retriever1.search("2026年6月的时候充500送多少", top_k=5)
    jun_docs = [h.doc_id for h in res_jun.hits]
    assert "KB-010" in jun_docs
    assert "KB-011" not in jun_docs

    # 场景 3：KB-013 被新版本 KB-076（2026-08-15 生效）取代废止，问今年 7 月仍应返回 KB-013
    kb013 = kb_copy / "policies" / "KB-013_退款政策_v2.md"
    kb013_text = kb013.read_text(encoding="utf-8")
    kb013.write_text(
        kb013_text.replace("status: 现行", "status: 已废止\nsuperseded_by: KB-076"),
        encoding="utf-8",
    )
    (kb_copy / "policies" / "KB-076_退款政策_v3.md").write_text(
        "---\n"
        "doc_id: KB-076\n"
        "title: 退款政策 v3\n"
        "type: 政策\n"
        "status: 现行\n"
        "effective_from: 2026-08-15\n"
        "---\n\n"
        "# 退款政策 v3\n\n"
        "自 2026-08-15 起，外卖订单在订单送达后 48 小时内可以申请退款。\n",
        encoding="utf-8",
    )
    idx2 = build_index(kb_copy)
    retriever2 = Retriever(idx2, date(2026, 9, 1))

    res_jul = retriever2.search("今年7月的时候外卖订单的退款期限是多久", top_k=5)
    jul_docs = [h.doc_id for h in res_jul.hits]
    assert "KB-013" in jul_docs
    assert "KB-012" not in jul_docs
    assert "KB-076" not in jul_docs




