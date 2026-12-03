# 个人 RAG 智能知识库问答系统 —— 最终验收报告（P0–P5）

> 完成日期：2026-12-03 ｜ 全部 115 个 pytest 用例通过 ｜ 覆盖率 93%
> 详细报告：[架构](architecture.md)｜[性能](performance.md)｜[质量](quality_report.md)｜[Windows 部署](deployment-windows.md)

## 1. 项目目录结构

```
rag-kb/（87 个 Git 跟踪文件）
├── backend/
│   ├── app/
│   │   ├── api/            # 5 组路由：kbs / documents / search / chat / deletion_failures
│   │   ├── core/           # 统一配置 / AppException 体系 / 双通道日志
│   │   ├── models/         # 6 张表 ORM：knowledge_base / document / chunk / conversation / message / deletion_failure
│   │   ├── schemas/        # Pydantic 请求/响应模型
│   │   ├── infra/          # parsers(pdf,docx,txt) / cleaning / chunking / embedding / vector_store / llm_client / prompts
│   │   ├── services/       # kb / document / retrieval / qa / conversation / cleanup(删除一致性)
│   │   ├── tasks/          # process_document（后台流水线 + 启动恢复 + 文档级互斥锁）
│   │   ├── main.py         # FastAPI 入口 + lifespan（建表/启动恢复）
│   │   ├── config.py       # pydantic-settings 唯一配置出口
│   │   └── database.py     # engine/SessionLocal（SQLite WAL + busy_timeout）
│   ├── scripts/            # perf_test / quality_eval / audit_consistency / 2 个演示脚本
│   ├── tests/              # 11 个测试文件，115 个用例
│   ├── requirements.txt    # 14 个依赖，版本区间管理
│   └── .env.example        # 环境变量模板（密钥留空）
├── frontend/               # Vue 3 + Vite + Element Plus + Pinia
│   └── src/                # api/ views/ stores/ router/
├── docs/                   # architecture / performance / quality_report / deployment-windows + 两份原始数据 JSON
├── data/                   # 运行时数据（gitignore：app.db / chroma / uploads / logs）
└── README.md
```

## 2. 最终架构图

见 [docs/architecture.md](architecture.md)（Mermaid 图：三层架构图 + RAG 完整数据流图）。核心分层：

```
前端(Vue3:5173) → API层(FastAPI:8000) → 服务层(kb/document/retrieval/qa/cleanup) → 基础设施(parsers/chunking/embedding/vector_store/llm_client/prompts)
                                                                                        ↓
                                                存储：SQLite(6表) ⇄ Chroma(collection kb_{id}, cosine) ⇄ 磁盘(uploads)   ⇄  DashScope API
```

## 3. 技术栈及各模块作用

| 模块 | 技术 | 作用 |
|---|---|---|
| Web 框架 | FastAPI + uvicorn | 路由、依赖注入、BackgroundTasks、全局异常处理 |
| ORM | SQLAlchemy 2.0 + SQLite(WAL) | 6 张表持久化；启动时 create_all |
| 向量库 | Chroma persistent | 每 KB 一个 collection；显式 cosine；metadata 记录模型/维度 |
| 解析 | pypdf / python-docx | PDF 逐页保页码；DOCX 段落；TXT 多编码容错 |
| 向量化 | openai SDK → DashScope text-embedding-v4 | 1024 维；批≤10、重试 2 次指数退避、维度强校验 |
| 对话 | qwen-plus（60s 超时，重试 2 次） | 依据证据生成带 [n] 引用的回答 |
| 前端 | Vue 3 + Pinia | KB 管理、文档上传/状态、问答页（来源折叠面板）、失败记录重试 |

## 4. API 接口清单（14 个端点）

| 方法 | 路径 | 说明 | 特殊语义 |
|---|---|---|---|
| GET | /api/health | 健康检查 | 只报密钥布尔状态 |
| GET/POST | /api/kbs | 列表/创建 | 重名 409；Chroma 失败回滚 KB |
| GET/PUT/DELETE | /api/kbs/{kb_id} | 详情/改名/删除 | 删除 200/207 |
| POST | /api/kbs/{kb_id}/documents | 上传 | 201 pending；400/413 校验拒绝 |
| GET | /api/kbs/{kb_id}/documents(/​{doc_id}) | 列表/详情 | 跨库 404 |
| POST | .../documents/{doc_id}/reprocess | 重处理 | processing 时 409 |
| DELETE | .../documents/{doc_id} | 删除 | 207+失败记录可重试 |
| POST | /api/kbs/{kb_id}/search | Top-K 检索 | distance/similarity 分开返回 |
| POST | /api/kbs/{kb_id}/chat | 问答 | 空检索不调 LLM；LLM 失败 502 |
| GET | .../conversations(/​{id}/messages) | 会话/消息 | 跨库 404 |
| GET/POST | /api/deletion-failures(/​{id}/retry) | 失败记录/重试 | 幂等 |

错误格式统一 `{"code","message"}`；未知异常 500 不泄露堆栈。

## 5. 数据库表结构（真实 introspection）

- **knowledge_bases**：id PK / name / description / embedding_model / created_at / updated_at
- **documents**：id PK / kb_id / filename / file_path / file_type / file_size / status(状态机) / chunk_count / error_message / 时间戳×2
- **chunks**：id PK / document_id / kb_id / chunk_index / content / token_count / page_number / vector_id / created_at
- **conversations**：id PK / kb_id / title / 时间戳×2
- **messages**：id PK / conversation_id / role(user|assistant) / content / **sources JSON** / created_at
- **deletion_failures**：id PK / resource_type(kb|document) / resource_id / kb_id / target(chroma|disk|sqlite) / target_desc / error_message / retry_count / status(pending|resolved) / 时间戳×2

## 6. 文档处理完整流程（离线流水线）

上传校验（扩展名白名单→非空→20MB→PDF/DOCX 魔数）→ uuid 落盘 + pending 记录（DB 失败回滚磁盘）→ BackgroundTasks：**文档级互斥锁** → 状态 processing → 清理旧数据（幂等防重）→ 解析（PDF 逐页/DOCX/TXT 多编码）→ 清洗 → 递归切分（500/50，字符偏移→页码）→ 批量向量化（≤10/批，维度校验，失败重试 2 次）→ Chroma 写入 → chunks 落库（**失败补偿删向量**）→ ready。任一步失败 → failed + error_message，可 reprocess。服务重启遗留 processing → 启动恢复标记 failed。

## 7. RAG 检索与问答完整流程

问题向量化（与文档同一模型/维度，约束 3）→ 读取 collection 实际距离空间 → Top-K 检索（仅当前 kb，空库返回空）→ chunk_id 反查 → distance/similarity 按实际空间换算（cosine: 1−d）→ 三层证据不足判断：①检索为空→固定回复不调 LLM；②top similarity<0.30→system 注入弱证据提醒；③Prompt 强约束（只依据证据/不足必说明/证据不可信/引用编号上限动态注入）→ qwen-plus 生成 → sources=真实检索快照随 assistant 消息持久化。多轮：HISTORY_WINDOW=6，会话绑定 KB，跨库 404。

## 8. 测试统计

| 项目 | 结果 |
|---|---|
| pytest 总用例 | **115**（P0–P4 基线 90 + P5 新增 25） |
| 通过率 | **100%**（115/115，约 43s） |
| **关键模块覆盖率** | 总计 **93%**；qa_service 96% / retrieval 98% / process_document 97% / cleanup 72%（未覆盖行均为防御性分支）/ vector_store 85% / parsers 63–77%（异常分支） |
| 异常注入 | 17 例：API 超时/断网/维度漂移/数量不符/空内容、损坏与空白 PDF、空文件 400/超大文件 413、Chroma 不可用（建库回滚/检索 502/删除 207+重试）、SQLite 写失败（**向量补偿回滚**）、处理中 SystemExit 崩溃→启动恢复→重跑成功 |
| 并发 | 4 例：4 线程并发上传（数据零丢失零重复）、3 线程并发重处理（互斥锁生效）、并发删除+查询（无 500 泄露、无孤儿 collection）、同会话并发问答（10 条消息完整持久化） |
| 数据一致性 | 4 例：全生命周期三层对账无孤儿、多文档重处理互不干扰、SQLite 阶段删除失败重试、重启持久化+状态恢复 |

## 9. 性能测试（摘要，完整见 docs/performance.md）

- 环境：Windows 11 / 8 核 / Python 3.13.14；方法：进程内 TestClient（上传耗时≈完整流水线）
- 文档处理：2.6KB→0.61s；25.5KB→1.06s；101.7KB→3.57s（稳定 ~25 KB/s，瓶颈=Embedding API 批次）
- 批量上传：10×5.2KB 共 3.23s，10/10 ready
- 检索：Top-K 1→50 平均 165–209ms，**被 Embedding 网络往返主导**（Top-K 本身影响 <10ms）
- 问答：端到端 0.87–2.47s，**LLM 占 70–90%**
- 内存：60 次检索+5 次问答后 RSS +37.1MB（一次性初始化开销，未见线性增长/泄漏）

## 10. RAG 答案质量（摘要，完整见 docs/quality_report.md）

- 检索有效性 8/8；事实支持（关键词级）8/8；来源一致性 8/8；拒绝编造 3/3；引用编号合法 **7/8**
- 发现并修复真实缺陷：模型误用文档内部编号作引用 → Prompt 动态注入证据条数上限 → 合法率 3/8→7/8（剩余 1 例偶发，记录为已知问题）
- 阈值 0.30 数据验证：可回答簇 similarity 0.656–0.758（均值 0.716），不可回答簇 0.105–0.155（均值 0.124），**0 误弱化、0 误自信**，阈值位于间隔中央——维持现值

## 11. Git 提交记录（完整，P0–P4 历史未改写）

```
b0c775e  P0: 工程骨架
1df6847  P1: 知识库与文档管理 + 跨存储删除一致性
396c612  P2: 文档处理与向量化 + 后台流水线
ee61eab  P3: RAG 检索（distance/similarity 分离）
ca0d66f  P4: LLM 问答 + 多轮对话
6f50913  chore: 移除误提交演示文件
6a9a39b  P5-part1: 异常注入/并发/一致性测试 + WAL + 互斥锁 + 错误分类修复
ab52525  P5-part2: 性能/质量脚本 + 引用编号修复 + 阈值验证
<final>  P5-part3: 最终验收报告与工程化文档（见本次提交）
```

## 12. 已知问题与改进建议

**已知问题（如实记录）**
1. 引用编号合法率 7/8：qwen-plus 偶发仍回锚文档内部编号；根治需证据编号改写或更强指令遵循模型。
2. 文档级互斥锁仅进程内有效：`uvicorn --workers N` 多进程部署下防重失效，需改 DB 行锁/唯一约束。
3. pytest-cov 未入 requirements（本次临时安装）；cleanup.py 72% 覆盖率的未覆盖行是防御性分支。
4. sqlite3 建表用 create_all，无迁移工具（Alembic）；改表结构需手工处理。
5. 性能为单机小规模数据（~300 向量）；万级向量以上未测。

**改进建议（按优先级）**
1. LLM 流式输出（端到端延迟体验优化收益最大）
2. 查询向量缓存/本地 Embedding（检索延迟 180ms→~10ms）
3. Alembic 迁移；多进程锁方案；文档级删除审计日志
4. 语义级质量评估（LLM-as-judge）与边界相似度样本补充后再复核 0.30 阈值
5. 长时运行内存监控（纳入日志/指标）

## 13. Windows 从零部署步骤（摘要，完整见 docs/deployment-windows.md）

1. 安装 Python ≥3.11、Node ≥18
2. 配置系统环境变量 `DASHSCOPE_API_KEY`
3. 后端：`python -m venv .venv` → pip 安装（阿里云镜像）→ 复制 `.env.example` 为 `.env`
4. 前端：`npm install`
5. 启动：`uvicorn app.main:app --port 8000` + `npm run dev` → 访问 http://localhost:5173
6. 验证：`curl http://127.0.0.1:8000/api/health` 返回 `api_key_configured: true`
7. 停止：Ctrl+C；数据在 `data/` 目录持久保存，重启自动恢复中断状态
8. FAQ 排查表（12 项）：Key 未生效/502/413/扫描件 PDF/端口占用/pip 403/database is locked/processing 遗留/207 重试/Chroma 损坏等

## 14. 工程化检查结果

| 检查项 | 结果 |
|---|---|
| .env 是否被 Git 跟踪 | ✅ 未跟踪（仅 .env.example），已 `git check-ignore` 验证 |
| 密钥泄露扫描 | ✅ 代码/日志/错误消息/health 接口均无密钥内容，仅布尔状态 |
| 临时文件/演示数据误提交 | ✅ 无（P4 已清理，本次 `git status` 全程干净） |
| 依赖版本 | ✅ 14 项区间约束 + 注释说明用途；psutil 仅性能脚本使用 |
| 日志 | ✅ 双通道（控制台+文件）、等级可配、不输出密钥 |
| 异常响应 | ✅ 统一 `{"code","message"}`，未知异常不泄露堆栈；P5 补齐检索错误分类 |
| 配置安全 | ✅ pydantic-settings 优先级正确；Data 目录自动创建 |
