# RAG 智能知识库问答系统

个人本地部署的 RAG 知识库问答系统：上传 PDF/TXT/DOCX 文档，解析、切分、向量化后入库，通过 Top-K 检索 + Qwen 大模型生成带引用来源的回答。

> 当前进度：**P4 LLM 问答已完成**（P0–P3 见 Git 历史）。
> 已实现：知识库/文档管理、删除一致性、处理流水线、Top-K 检索，
> **RAG 问答**（`POST /api/kbs/{kb_id}/chat`：Prompt 强约束只依据证据、
> 检索为空不调 LLM、证据不足明确说明不编造、[1] 编号引用、sources 来自真实检索、
> 多轮对话历史窗口 HISTORY_WINDOW=6、会话绑定知识库防跨库访问）。
> 前端问答页支持新建/继续对话与来源折叠面板。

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

P3 新增接口：`POST /api/kbs/{kb_id}/search`，请求 `{"query": "问题", "top_k": 5}`。
分数说明：collection 使用 cosine 距离空间；`distance` 为 Chroma 原始 cosine distance，
`similarity = 1 - distance`（数学上精确，范围约 [0,1]，越大越相似）。
两字段分开返回并附 `distance_space`/`similarity_note`，l2 旧空间使用 `1/(1+d)` 换算（非余弦相似度）。

P4 新增接口：`POST /api/kbs/{kb_id}/chat`（请求 `{"question", "conversation_id?", "top_k?"}`）；
`GET /api/kbs/{kb_id}/conversations`；`GET /api/kbs/{kb_id}/conversations/{id}/messages`。
问答约束：只依据检索证据回答，检索为空直接返回固定回复（不调用 LLM），
证据不足（top similarity < 0.30 时额外注入弱证据提醒）模型必须明确说明。

### 删除一致性演示

```bash
cd backend
.venv/Scripts/python scripts/demo_deletion_consistency.py
```

演示跨存储（SQLite/磁盘/Chroma）删除流水线：故障注入 → 207 部分删除 → 失败记录登记 → 幂等重试 → 三层全部清理。
