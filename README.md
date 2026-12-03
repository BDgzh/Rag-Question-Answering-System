# RAG 智能知识库问答系统

个人本地部署的 RAG 知识库问答系统：上传 PDF/TXT/DOCX 文档，解析、切分、向量化后入库，通过 Top-K 检索 + Qwen 大模型生成带引用来源的回答。

> 当前进度：**P2 文档处理与向量化已完成**（P0 骨架、P1 知识库与文档管理见 Git 历史）。
> 已实现：知识库 CRUD + Chroma collection 隔离、文档上传/列表/删除（PDF/TXT/DOCX）、
> 跨存储删除一致性（失败记录 + 幂等重试）、**文档处理流水线**（解析→清洗→切分→
> Embedding→Chroma 入库，状态机 pending/processing/ready/failed，失败可重跑，
> 启动时自动恢复遗留 processing 状态，重处理自动清理旧向量防重复）。

## 技术栈

- 后端：Python 3.13 + FastAPI + SQLAlchemy + SQLite
- 前端：Vue 3 + Vite + Element Plus + Pinia
- 模型：通义千问（qwen-plus 对话 / text-embedding-v4 向量），经 DashScope OpenAI 兼容接口
- 向量库：Chroma（本地持久化，后续阶段接入）
- 核心原则：不使用 LangChain，核心 RAG 链路自研

## 目录结构

```
rag-kb/
├── backend/          # FastAPI 后端
│   ├── app/          # 应用代码（config/core/models/api/services/infra）
│   └── tests/        # pytest 测试
├── frontend/         # Vue 3 前端
├── data/             # 运行时数据（gitignore：app.db / chroma / uploads / logs）
└── docs/
```

## 启动方式

### 后端（端口 8000）

```bash
cd backend
python -m venv .venv                    # 首次
.venv/Scripts/pip install -r requirements.txt   # 首次（Windows）
.venv/Scripts/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端（端口 5173，/api 自动代理到 8000）

```bash
cd frontend
npm install        # 首次
npm run dev
```

浏览器访问：http://localhost:5173

## 环境变量

- 复制 `backend/.env.example` 为 `backend/.env`（模板中所有非密钥项已配好默认值）。
- **API Key**：优先使用系统环境变量 `DASHSCOPE_API_KEY`；系统变量存在时 `.env` 无需填写。
- `.env` 已被 `.gitignore` 排除，真实密钥绝不进入 Git。

## 测试

```bash
cd backend
.venv/Scripts/python -m pytest tests/ -v
```

测试使用独立临时 SQLite，不污染真实数据。

P2 新增接口：`POST /api/kbs/{kb_id}/documents/{doc_id}/reprocess`（重新处理 failed/ready 文档）。
流水线演示：`cd backend && .venv/Scripts/python scripts/demo_p2_pipeline.py`（需先启动后端）。

### 删除一致性演示

```bash
cd backend
.venv/Scripts/python scripts/demo_deletion_consistency.py
```

演示跨存储（SQLite/磁盘/Chroma）删除流水线：故障注入 → 207 部分删除 → 失败记录登记 → 幂等重试 → 三层全部清理。
