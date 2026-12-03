# RAG 智能知识库问答系统

个人本地部署的 RAG 知识库问答系统：上传 PDF/TXT/DOCX 文档，解析、切分、向量化后入库，通过 Top-K 检索 + 通义千问生成带引用来源的回答。**核心 RAG 链路全部手写，不使用 LangChain。**

> 当前状态：**P0–P5 全部完成**（工程骨架 → KB/文档管理 → 处理流水线 → 检索 → 问答 → 测试与工程化）。
> 测试：**115 个 pytest 用例全部通过**（含异常注入 17 / 并发 4 / 一致性 4）。

## 技术栈

| 层 | 技术 |
|---|---|
| 后端 | Python 3.13 + FastAPI + SQLAlchemy 2 + SQLite |
| 前端 | Vue 3 + Vite + Element Plus + Pinia |
| 模型 | 通义千问 qwen-plus（对话）/ text-embedding-v4 1024 维（向量），DashScope OpenAI 兼容接口 |
| 向量库 | Chroma（本地持久化，每库一个 collection `kb_{id}`，显式 cosine 距离空间） |

## 快速开始（Windows）

完整从零部署见 **[docs/deployment-windows.md](docs/deployment-windows.md)**。速览：

```powershell
# 后端
cd backend
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt -i https://mirrors.aliyun.com/pypi/simple/
Copy-Item .env.example .env          # API Key 建议配系统环境变量 DASHSCOPE_API_KEY
.\.venv\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port 8000

# 前端（另开窗口）
cd frontend
npm install
npm run dev                           # http://localhost:5173
```

## 架构与数据流

见 **[docs/architecture.md](docs/architecture.md)**（系统架构图、RAG 完整数据流图、模块职责表、关键设计约定）。

核心链路：
- **入库**：上传校验（扩展名/非空/20MB/魔数）→ 解析（pypdf 逐页保页码 / python-docx / TXT 多编码）→ 清洗 → 递归切分（500/50，字符偏移映射页码）→ 批量向量化（≤10 条/批，重试 2 次）→ Chroma 写入 → chunks 落库（失败自动补偿删向量）
- **问答**：问题向量化（与文档同一模型/维度）→ Top-K 检索 → 三层证据不足判断（检索为空不调 LLM / top similarity < 0.30 注入弱证据提醒 / Prompt 强约束）→ qwen-plus 生成 [1] 编号引用 → sources 以真实检索快照持久化（杜绝编造来源）
- **删除一致性**：快照 → Chroma → 磁盘 → SQLite（DB 最后删）；失败登记 `deletion_failures` 幂等重试；207=部分成功
- **启动恢复**：重启后遗留 processing 自动标记 failed，可一键重处理

## API 接口清单

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 健康检查（含密钥配置状态布尔值，不泄露密钥） |
| GET/POST | `/api/kbs` | 知识库列表 / 创建（重名 409） |
| GET/PUT/DELETE | `/api/kbs/{kb_id}` | 详情 / 改名 / 删除（删除走一致性流水线，207=部分成功） |
| POST | `/api/kbs/{kb_id}/documents` | 上传文档（multipart），201 返回 pending |
| GET | `/api/kbs/{kb_id}/documents` | 文档列表 |
| GET | `/api/kbs/{kb_id}/documents/{doc_id}` | 文档详情（状态机字段） |
| POST | `/api/kbs/{kb_id}/documents/{doc_id}/reprocess` | 重新处理（failed/ready 均可，processing 时 409） |
| DELETE | `/api/kbs/{kb_id}/documents/{doc_id}` | 删除文档（200/207） |
| POST | `/api/kbs/{kb_id}/search` | Top-K 检索：`{"query", "top_k"}`，返回 distance/similarity（分开定义并附换算说明） |
| POST | `/api/kbs/{kb_id}/chat` | 问答：`{"question", "conversation_id?", "top_k?"}` |
| GET | `/api/kbs/{kb_id}/conversations` | 会话列表 |
| GET | `/api/kbs/{kb_id}/conversations/{id}/messages` | 会话消息（含 sources 快照） |
| GET | `/api/deletion-failures` | 删除失败记录（可按 status 过滤） |
| POST | `/api/deletion-failures/{id}/retry` | 幂等重试删除失败记录 |

错误响应统一为 `{"code": "...", "message": "..."}`；跨知识库访问一律 404。

## 测试与质量

```powershell
cd backend
.\.venv\Scripts\python -m pytest tests\ -v        # 115 用例
.\.venv\Scripts\python scripts\perf_test.py        # 性能测试（真实 API）
.\.venv\Scripts\python scripts\quality_eval.py     # RAG 质量评估（真实 API）
.\.venv\Scripts\python scripts\audit_consistency.py # 跨存储孤儿数据审计（只读）
```

- 测试使用独立临时数据目录，不污染真实 `data/`
- 异常注入覆盖：API 超时/断网/维度漂移/空内容、损坏与空白 PDF、空文件/超大文件、Chroma 不可用、SQLite 写入失败、处理中途崩溃+启动恢复
- 并发覆盖：多文档并发上传、同一文档并发重处理、并发删除+查询、同会话并发问答
- 性能报告：**[docs/performance.md](docs/performance.md)**；质量报告：**[docs/quality_report.md](docs/quality_report.md)**

## 环境变量

完整说明见 **[docs/deployment-windows.md](docs/deployment-windows.md)** 第十一节。要点：

- 密钥：优先系统环境变量 `DASHSCOPE_API_KEY`；`.env` 已被 gitignore，绝不入 Git
- `EMBEDDING_MODEL`/`EMBEDDING_DIM` 更换后必须重建全部向量（collection metadata 记录建库模型，可对账）
- `EVIDENCE_MIN_SIMILARITY=0.30`：经 11 问质量评估验证（可回答簇 0.66–0.76 / 不可回答簇 0.10–0.15，0 误判），维持合理

## 项目结构

```
rag-kb/
├── backend/
│   ├── app/            # config / core / models / schemas / infra / services / tasks / api
│   ├── scripts/        # 演示与运维脚本（perf_test / quality_eval / audit_consistency）
│   └── tests/          # 115 个 pytest 用例
├── frontend/           # Vue 3 前端（KbList / KbDetail / Chat / Settings）
├── docs/               # 架构 / 部署 / 性能 / 质量 报告
└── data/               # 运行时数据（gitignore：app.db / chroma / uploads / logs）
```
