# 调试日志（DEBUG_LOG）

## 评测进度总览

- **初始基线**：`7.00 / 22.00`（31.8%）——`metrics` 2/6、`retrieval` 5/15、`health` 0/1；自带单元测试全绿但业务结果大量出错。
- **第一轮修复后结果**：`22.00 / 22.00`（100.0%）——`metrics` 6/6、`retrieval` 15/15、`health` 1/1；单元测试 `24 passed`。
- **第二轮修复后结果**：补齐 1 项基础检索盲区（门店别名 + YAML `stores` 索引）与 3 项进阶边界（`doc_id` 冲突、零金额行清洗、历史时点 `as_of` 版本检索），单元测试增至 `28 passed`，公开评测保持 `22.00 / 22.00`（100.0%）。
- **互相遮挡说明**：算账线中“清洗误删多行订单”与“查询沿用旧版 v2 口径”叠加，单修一处指标仍对不上；检索线中“缓存键不感知内容变化”、“漏读 `.txt`/`.html`”、“按 `doc_id` 覆盖切片”和“仅按空格分词”四处层层遮挡，逐一解开后检索命中率从 5/15 跃升至 15/15。

---

## 问题 1：数据清洗仅按 `order_id` 去重，误删同单多商品合法行

- **现象**：初始评测 `N01` 报错 `valid_sales_rows` 期望 `18168`、实际 `17839`（少了 329 行）；`M06`（`/api/metrics/daily`）在 `2026-06-12` 净营业额差 `-22.00`、客单价差 `-0.82`。
- **假设**：
  - 假设 A（已排除）：日期格式解析失败或空金额处理与口径不符。核对 `/api/health` 的 `cleaning_report` 发现 `1_unparseable_date=8`、`2_empty_amount=150`，而 `6_duplicate_row` 高达 `429` 行，异常偏高。
  - 假设 B（已证实）：重复行判定逻辑过于宽松，只按 `order_id` 去重，导致同一订单点多个商品时后面的明细被误删。
- **验证**：核对 `knowledge_base/handbook/KB-001_指标口径手册_v3.md` §3.6，手册明确规定“只有七个字段规范化后完全一致才算重复行，共用订单号的不同商品行必须全部保留”。查看 `cleaning.py` 发现代码已构造七字段元组 `key`，但 `seen` 集合却只放了 `order_id`。
- **根因**：`starter/kbqa/cleaning.py` 中 `clean_rows` 函数（约第 134–138 行）使用 `if order_id in seen:` 与 `seen.add(order_id)` 而非七字段元组 `key`。
- **修复**：commit `3613f0d`（`fix(cleaning): deduplicate by all 7 normalized fields instead of order_id only`）。
- **回归测试**：`starter/tests/test_regressions.py::test_multi_item_same_order_kept`
  - 修复前为红的证据：`FAILED tests/test_regressions.py::test_multi_item_same_order_kept - AssertionError: assert 1 == 2`（同一订单两条不同商品明细被误删成 1 条）。

---

## 问题 2：`/api/metrics/summary` 沿用已废弃的 v2 口径，排除退款行并按明细行数算订单数

- **现象**：`M01`、`M02`、`M03` 全部未通过；其中 `M01`、`M02` 的 `refund_amount` 恒为 `0.0`（期望分别为 `711.0` 和 `214.0`），`net_revenue`、`orders`、`qty`、`aov` 均与期望不符。
- **假设**：
  - 假设 A（已排除）：清洗阶段把退款行全删了。检查 `/api/health` 发现 `kept_refund_rows: 37`，说明清洗表里存在退款行，问题出在查询层。
  - 假设 B（已证实）：汇总接口 SQL 过滤了退款行，且订单数与销量计算未按 `KB-001` v3 口径实现。
- **验证**：对照 `KB-001` §4 与 §6，v3 要求：净营业额含退款行、退款金额取退款行之和的绝对值、有效订单数按销售行去重 `order_id`、销量为销售行 `qty` 减退款行 `qty`。检查 `tools.py` 发现 `daily_metrics` 和 `payment_mix` 已按 v3 实现，唯独 `query_metrics` 仍在 SQL 中写死 `AND is_refund = 0`、退款返回 `0`、订单数用 `COUNT(*)`。
- **根因**：`starter/kbqa/tools.py` 中 `DataTools.query_metrics` 方法（第 90–101 行）的 SQL 仍使用旧版 v2 逻辑。
- **修复**：commit `72b144a`（`fix(tools): align query_metrics with KB-001 v3 refund, distinct orders, and qty rules`）。
- **回归测试**：`starter/tests/test_regressions.py::test_query_metrics_includes_refunds_and_distinct_orders`
  - 修复前为红的证据：`FAILED tests/test_regressions.py::test_query_metrics_includes_refunds_and_distinct_orders - assert 50.0 == 40.0`（未扣减 `-10.0` 退款）。

---

## 问题 3：知识库加载器遗漏 `.txt` 和 `.html` 格式文件

- **现象**：`R02`（KB-040）、`R03`（KB-062）等对应 `.txt`/`.html` 文档的检索题均未命中；尽管交接文档 `HANDOVER.md` 声称“md / txt / html 都支持了”。
- **假设**：
  - 假设 A（已排除）：HTML 解析器 `_VisibleText` 或 GB18030 解码逻辑损坏。读 `loader.py` 后发现 `_VisibleText` 和 `decode_bytes` 均已实现。
  - 假设 B（已证实）：扫描目录时的后缀白名单漏掉了 `.txt` 与 `.html`。
- **验证**：查看 `loader.py` 第 13 行，发现 `SUPPORTED_SUFFIXES = {".md", ".markdown"}`，导致 `load_knowledge_base` 在读取前就直接跳过了全部 `.txt` 和 `.html` 文件。
- **根因**：`starter/kbqa/loader.py` 第 13 行 `SUPPORTED_SUFFIXES` 缺少 `.txt`、`.html`、`.htm`。
- **修复**：commit `6eef5c9`（`fix(loader): support .txt and .html knowledge base files`）。
- **回归测试**：`starter/tests/test_regressions.py::test_loader_reads_txt_and_html`
  - 修复前为红的证据：`FAILED tests/test_regressions.py::test_loader_reads_txt_and_html - AssertionError: assert set() == {'KB-901', 'KB-902'}`。

---

## 问题 4：构建索引时按 `doc_id` 字典覆盖，每篇文档仅保留最后一个切片

- **现象**：初始 `/api/health` 中 `kb_chunks` 仅为 `25`（甚至少于文档数），大量位于文档前半段的规定（如退款时限、充值规则等）完全搜不到。
- **假设**：
  - 假设 A（已排除）：`chunker.py` 没把长文档切开。检查 `chunker.py` 发现其按 `MAX_CHARS = 420` 正常切分。
  - 假设 B（已证实）：`build_index` 在收集切片时误按 `doc_id` 去重，把同文档前面所有切片覆盖掉了。
- **验证**：检查 `index.py` 的 `build_index`，发现第 161 行写了 `{chunk.doc_id: chunk for chunk in chunk_documents(documents)}.values()`，每篇文档只留下最后一个 `Chunk`。
- **根因**：`starter/kbqa/index.py` 中 `build_index` 函数（第 161 行）误用 `doc_id` 作为字典键覆盖切片列表。
- **修复**：commit `33f9357`（`fix(index): keep all chunks per document instead of overwriting by doc_id`）。
- **回归测试**：`starter/tests/test_regressions.py::test_build_index_keeps_all_chunks_per_doc`
  - 修复前为红的证据：`FAILED tests/test_regressions.py::test_build_index_keeps_all_chunks_per_doc - AssertionError: assert 1 > 1`（长文档被覆盖成仅剩 1 个切片）。

---

## 问题 5：索引缓存键不哈希知识库内容，且 `kbqa.rebuild` 未强制重建

- **现象**：仓库自带的 `.cache/index.json` 在执行 `python -m kbqa.rebuild` 后没有重新生成，知识库文件变更后缓存仍被直接复用，违反 API 契约 §5“索引必须能感知知识库的变化”。
- **假设**：
  - 假设 A（已证实）：`content_key(kb_dir)` 没有读取 `kb_dir` 里的文件内容参与哈希，且 `rebuild.py` 调用 `load_index` 时未传 `rebuild=True`。
- **验证**：查看 `index.py` 第 23–27 行，`content_key(kb_dir)` 仅对三个版本常量做 SHA-256，完全忽略参数 `kb_dir`；查看 `rebuild.py` 第 22 行，调用 `load_index(settings.kb_dir, settings.index_path)` 未开启强制重建。
- **根因**：`starter/kbqa/index.py` 的 `content_key`（第 23–27 行）未将知识库文件列表及内容纳入哈希；`starter/kbqa/rebuild.py` 第 22 行未传入 `rebuild=True`。
- **修复**：commit `595c2aa`（`fix(index): hash kb_dir files in content_key and force rebuild in kbqa.rebuild`）。
- **回归测试**：`starter/tests/test_regressions.py::test_content_key_changes_when_kb_changes`
  - 修复前为红的证据：`FAILED tests/test_regressions.py::test_content_key_changes_when_kb_changes - AssertionError: assert key1 != key2`（修改文档内容后缓存键不变，读回的仍是旧文本）。

---

## 问题 6：分词器仅按空格切分，纯中文查询无法匹配任何文档

- **现象**：初始评测中 `R01`、`R04`、`R05`、`R08`、`R11`、`R13`、`R15` 等所有纯中文问句全部返回完全相同的 `["KB-001", "KB-003", "KB-020", "KB-021", "KB-023"]`（0 分并列按字典序补齐），只有含英文词或编号（如 `poke`、`Super Souper`、`S04`）的题目能匹配到部分文档。
- **假设**：
  - 假设 A（已证实）：`tokenizer.py` 只按空白字符切词，没有对中文文本做切分，导致中文问句整句变成一个无法命中的 token。
- **验证**：查看 `tokenizer.py` 第 20–22 行，`tokenize` 仅为 `normalise(text).split()`；而 `retriever.py` 中定义了 `SINGLE_CHAR_WEIGHT = 0.3`，`tokenizer.py` 中也定义了中文单字停用表 `STOP_CHARS`，说明检索器原本预期接收中文单字 + 二元词组（bigram）与英文/数字词的混合 token。修改分词逻辑并升级 `TOKENIZER_VERSION = "tokenizer-3"` 后，重建索引并运行评测，`R01–R15` 全部通过（15/15）。
- **根因**：`starter/kbqa/tokenizer.py` 的 `tokenize` 函数（第 20–22 行）仅按空格分词，不支持中文及中英文混排切分。
- **修复**：commit `6018a3d`（`fix(tokenizer): add Chinese unigram/bigram and mixed alphanumeric tokenization`）。
- **回归测试**：`starter/tests/test_regressions.py::test_tokenize_chinese_and_mixed_text`
  - 修复前为红的证据：`FAILED tests/test_regressions.py::test_tokenize_chinese_and_mixed_text - AssertionError: assert '外卖' in ['外卖订单多久内可以申请退款']`。

---

## 问题 7：`/api/health` 的 `kb_docs` 直接统计目录文件数，把非文档文件 `README.md` 算了进去

- **现象**：前 6 个问题修完后，评测总分达到 `21.00 / 22.00`，唯独 `N01` 仍失败：`kb_docs` 期望 `35`、实际 `36`（而 `valid_sales_rows` 已正确变为 `18168`，`kb_chunks` 为 `186`）。
- **假设**：
  - 假设 A（已排除）：最初怀疑是 `loader.py` 没有跳过无 `KB-xxx` 编号的 `README.md`，或旧缓存 `.cache/index.json` 仍残留 36 篇。但在 `kb_warnings` 中已看到 `"跳过没有 KB 编号的文件：README.md"`，且彻底重建索引后 `kb_docs` 仍为 36，因此排除加载与缓存原因。
  - 假设 B（已证实）：`/api/health` 接口实现里没有读取索引中的实际文档数，而是直接遍历统计了 `kb_dir` 目录下的文件总数。
- **验证**：全局搜索 `kb_docs`，定位到 `starter/kbqa/service.py` 第 70 行为 `sum(1 for path in self.settings.kb_dir.rglob("*") if path.is_file())`，正好把 `knowledge_base/README.md` 也计入，导致 `35 + 1 = 36`，违反 API 契约 §1。
- **根因**：`starter/kbqa/service.py` 第 70 行直接统计目录文件数而非 `len(self.index.docs_meta)`。
- **修复**：commit `ee828b6`（`fix(service): report indexed kb_docs count instead of raw file count in /api/health`）。
- **回归测试**：`starter/tests/test_regressions.py::test_health_kb_docs_excludes_non_kb_files`
  - 修复前为红的证据：修复前 `/api/health` 返回 `kb_docs = 36`，与实际加载的有效知识库文档数 `35` 不等（`N01` 报错 `kb_docs 差了 1.00`）；改为 `len(self.index.docs_meta)` 后测试通过且评测达到 `22.00 / 22.00`。

---

## 问题 8（第二轮 / 进阶）：文件名 `doc_id` 与 YAML 头冲突时错误采信 YAML 头

- **现象**：当知识库中出现文件名以 `KB-074` 开头、但 YAML front matter 写着 `doc_id: KB-047` 的文档时，系统返回了 `KB-047` 而非 `KB-074`；若目录中恰好已有 `KB-047`，还会触发 `seen` 去重导致整篇文档被静默丢弃。
- **复现用例构造方法**：不改动 `knowledge_base/`，在 `pytest` 的 `tmp_path` 临时目录中创建 `KB-074_conflict.md`（YAML 头写 `doc_id: KB-047`）以及无编号文件 `notes.md`（YAML 头写 `doc_id: KB-099`），调用 `load_knowledge_base(tmp_path)` 断言返回 ID 集合严格等于 `{"KB-074"}`。
- **假设**：
  - 假设 A（已证实）：`load_document` 在确定 `doc_id` 时优先读取了 `meta.get("doc_id")`，违反了 `docs/API_CONTRACT.md` §0“以文件名开头的编号为准”和 §1“无 `KB-xxx` 编号的文件不算文档”的契约。
- **验证**：查看 `starter/kbqa/loader.py` 第 239–242 行，发现原逻辑为 `doc_id = str(meta.get("doc_id") or (match.group(1) if match else "")).strip()`，确实把 YAML 头优先级放在文件名之前。
- **根因**：`starter/kbqa/loader.py` 中 `load_document` 未强制以文件名正则 `_DOC_ID` 为唯一 `doc_id` 来源。
- **修复**：commit `39d76b2`（`fix(loader): always derive doc_id from filename per API contract`），仅按文件名 `_DOC_ID` 提取 `doc_id`，不匹配直接返回 `None`，并在 YAML `doc_id` 与文件名不一致时写入 `warnings`。
- **回归测试**：`starter/tests/test_regressions.py::test_doc_id_prefers_filename_over_front_matter`
  - 修复前为红的证据：`FAILED tests/test_regressions.py::test_doc_id_prefers_filename_over_front_matter - AssertionError: assert {'KB-047'} == {'KB-074'}`。

---

## 问题 9（第二轮 / 进阶）：金额为 0 的明细被误保留为销售行，污染行数与各项指标

- **现象**：当 `sales` 数据中出现金额为 `0.00`、`¥0.00`、`0`、`-0.00` 的行时，被算进了 `valid_sales_rows`，并污染了 `/api/metrics/summary` 和 `/api/metrics/daily` 的订单数、销量与客单价。
- **复现用例构造方法**：在单测中构造包含 1 条正常销售行（`20.00`）、1 条正常退款行（`-10.00`）以及 4 条不同格式的零金额行（`0.00`、`¥0.00`、`0`、`-0.00`）的输入列表，调用 `clean_rows` 断言仅保留 2 条且 `report.removed["7_zero_amount"] == 4`。
- **假设**：
  - 假设 A（已证实）：`parse_amount` 对零金额返回 `(0, "ok")`，后续清洗流程未拦截 `cents == 0`，导致 `1 if cents < 0 else 0` 将其标记为 `is_refund = 0`（销售行）。
- **验证**：对照 `KB-001` §4（销售行 `amount > 0`、退款行 `amount < 0`）和契约 §1（`valid_sales_rows` 仅为销售行 + 退款行），查看 `starter/kbqa/cleaning.py` 第 147 行确认零金额行被直接追加进 `kept`。
- **根因**：`starter/kbqa/cleaning.py` 中 `clean_rows` 在通过 §3 规则后未剔除 `cents == 0` 的行。
- **修复**：commit `9545683`（`fix(cleaning): exclude zero-amount rows per KB-001 section 4`），在 `REMOVAL_REASONS` 新增 `"7_zero_amount"`，并在 `clean_rows` 写入 `kept` 前拦截 `cents == 0`。
- **回归测试**：`starter/tests/test_regressions.py::test_clean_rows_excludes_zero_amount`
  - 修复前为红的证据：`FAILED tests/test_regressions.py::test_clean_rows_excludes_zero_amount - AssertionError: assert 6 == 2`（4 条零金额行全部混入 `kept`）。

---

## 问题 10（第二轮 / 基础）：门店别名查询无法命中仅在 YAML 头声明 `stores` 的专属通知

- **现象**：在 `KB-003` 给 `S04` 增加别名“三明治店”并新增只适用于 `S04` 的通知（YAML 头 `stores: [S04]`，正文写自 2026-08-22 起周五、周六营业至 22:00，但正文未出现门店名）后，检索“三明治店周五开到几点”前 5 条未返回该通知。
- **复现用例构造方法**：将 `knowledge_base/` 完整复制到 `tmp_path/kb`，仅在临时副本中给 `KB-003` 的 `S04` 追加别名“三明治店”并新增 `notices/KB-075_延长营业通知.md`（`stores: [S04]`），用 `build_index` + `Retriever.search("三明治店周五开到几点", top_k=5)` 断言 `KB-075` 进入前 5。
- **假设**：
  - 假设 A（已证实）：`BM25Index._tokens_of` 未把 YAML 显式声明的 `stores`（及其对应门店标准名）加入切片索引；同时 `/api/retrieve` 直接调用 `Retriever.search` 时未从问句识别 `store_id`，导致既无法排除其他门店专属文档，也未触发门店专属加权。
- **验证**：检查 `index.py`（`_tokens_of` 仅分词 `chunk.text`）与 `retriever.py`（`search` 在 `store_id=None` 时未做门店推断）；此外修复测试时还发现 `starter/tests/conftest.py` 的 `session` 级 `client` fixture 全局替换了 `Retriever.search` 且未恢复，顺手改为 `module` 级并在 `finally` 还原。
- **根因**：`starter/kbqa/index.py` 未索引 YAML `stores` 元数据，`starter/kbqa/retriever.py` 未从查询别名推断唯一 `store_id` 并对 `stores_explicit` 文档充分加权。
- **修复**：commit `a14d7d7`（`fix(retriever): infer store_id from query aliases and index YAML stores`），升级 `INDEX_VERSION = "bm25-4"` 并在 `_tokens_of` 中注入 `stores_explicit` 对应的门店编号与标准名；在 `Retriever` 中新增 `_infer_store_id`（仅命中唯一门店时生效）、`_concept_scores` 补入门店编号变体，并对 `stores_explicit` 专属文档施加 `STORE_EXPLICIT_BOOST = 2.0`。
- **回归测试**：`starter/tests/test_regressions.py::test_retrieve_store_alias_matches_yaml_stores_notice`
  - 修复前为红的证据：`AssertionError: assert 'KB-075' in ['KB-040', 'KB-029', 'KB-033', 'KB-003', 'KB-042']`（`KB-075` 落出前 5）。

---

## 问题 11（第二轮 / 进阶）：询问过去某时间的规定时，未按历史时点 `as_of` 返回当时有效版本

- **现象**：检索“2026年5月的时候外卖订单的退款期限是多久”未返回 `KB-012`、“2026年6月的时候充500送多少”未返回 `KB-010”；在 `KB-013` 被后续新版本取代废止后，问“今年7月的时候…”也未返回当时仍有效的 `KB-013`。
- **复现用例构造方法**：复制 `knowledge_base/` 到 `tmp_path/kb`，先用原版本链测试前两个问句（断言命中 `KB-012`/`KB-010` 且排除尚未生效的 `KB-013`/`KB-011`）；再在临时副本中将 `KB-013` 标记为 `status: 已废止` + `superseded_by: KB-076` 并新增 `effective_from: 2026-08-15` 的 `KB-076`，断言问“今年7月的时候外卖订单的退款期限是多久”时命中 `KB-013` 且排除 `KB-012` 与 `KB-076`。
- **假设**：
  - 假设 A（已证实）：`/api/retrieve` 不经过 `Planner`，直接调用 `Retriever.search(query, top_k)`；而 `Retriever.search` 直接用 `as_of = as_of or self.today`，没有调用 `timeparse.parse_time` 解析问句中的过去时间，导致 `_eligible` 始终按“今天（2026-09-01）”把已废止版本全部过滤。
- **验证**：查看 `starter/kbqa/retriever.py` 第 240 行与 `_eligible`（第 106–125 行），发现 `_eligible` 本身已具备按 `as_of` 与版本链 `effective_from`/`_effective_to` 过滤的能力，唯独 `search` 入口未解析 `as_of`、`year`、`window`；同时若问句含“当时”等词且已指定具体过去日期（`as_of < today`），应关闭模糊 `historical` 放行，避免把晚于 `as_of` 的新版本一并放进来。
- **根因**：`starter/kbqa/retriever.py` 的 `search` 方法未调用 `timeparse.parse_time` 自动解析 `as_of`（及 `year`/`window`），且未区分“无具体日期的模糊历史问句”与“指定过去时点的精确版本查询”。
- **修复**：commit `a7d5c54`（`fix(retriever): parse historical as_of time from query for version filtering`）。
- **回归测试**：`starter/tests/test_regressions.py::test_retrieve_historical_as_of_returns_version_valid_at_time`
  - 修复前为红的证据：`AssertionError: assert 'KB-012' in ['KB-013', 'KB-001', 'KB-050', 'KB-061', 'KB-060']`。

---

## AI 用法

- **使用的工具**：Gemini（对话式辅助阅读代码、拆解评测报告与排查思路）、VS Code（编辑代码与运行本地测试/评测）。
- **AI 出现过的错误诊断/代码及发现过程**：
  1. **猜测未核对的类名导致导入报错**：在编写问题 7 的回归测试时，AI 在没有先读完 `service.py` 类定义的情况下，直接假设服务类名为 `QAService` 并生成了 `from kbqa.service import QAService`。我在本地运行 `pytest` 时立刻触发 `ImportError: cannot import name 'QAService' from 'kbqa.service'`，随即发现并改为通过 `fastapi.testclient.TestClient(app)` 调用真实的 `/api/health` 接口进行端到端验证。
  2. **早期对 `kb_docs=36` 的归因偏差**：在看到初始报告 `kb_docs=36` 时，最初一度归因为旧缓存 `.cache/index.json` 锁死。实际上修完缓存键与 `rebuild` 后 `kb_docs` 依然是 36，通过用 `Select-String` 直接检索 `kb_docs` 源码，才定位到真正根因在 `service.py` 第 70 行直接统计目录文件数。
  3. **代码粘贴中的缩进与环境差异**：在应用 AI 给出的 `tools.py` SQL 替换片段时，曾因复制缩进不一致导致 `IndentationError`，通过跑 `pytest` 报错定位到第 91 行并修正；此外 README 中的 `make` 与 `.venv/bin/python` 针对类 Unix 环境，我在 Windows PowerShell 下将其对应调整为 `.venv\Scripts\python` 并全部实测通过。
- **个人验证与把关**：每一处改动都先对照 `KB-001` 与 `docs/API_CONTRACT.md` 确认口径，按“先写红测试 → 修改代码 → 跑绿全量 `pytest` → 单独 commit”的顺序推进，并在每次关键节点重新执行 `kbqa.rebuild` 与 `eval/run_eval.py` 核对真实输出。