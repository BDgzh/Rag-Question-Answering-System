# RAG 智能知识库 · 深度技术分析

> 基于真实源码的逐行分析（Git HEAD = `8baef98`）。所有路径、函数名、行号均经核对，非推断。
> 后端代码量约 2700 行（`backend/app/`），前端约 800 行（`frontend/src/`）。

---

## 第一部分：项目整体架构

### 1.1 目录结构与模块职责

```
D:/work/rag-kb/
├── backend/
│   ├── app/
│   │   ├── main.py              # 启动入口（75行）：create_app + lifespan + 路由注册
│   │   ├── config.py            # 配置唯一出口（96行）：pydantic-settings
│   │   ├── database.py          # SQLAlchemy 基础设施（61行）：engine/WAL/get_db/init_db
│   │   ├── models/              # 6 张表的 ORM 定义
│   │   │   ├── knowledge_base.py / document.py / chunk.py
│   │   │   ├── conversation.py / message.py / deletion_failure.py
│   │   ├── schemas/             # Pydantic 请求/响应模型（5 个文件）
│   │   ├── api/                 # 路由层，只做校验+调 Service（5 个文件，共 323 行）
│   │   │   ├── kbs.py / documents.py / search.py / chat.py / deletion_failures.py
│   │   ├── services/            # 业务规则层（6 个文件，共 866 行）
│   │   │   ├── kb_service.py / document_service.py / conversation_service.py
│   │   │   ├── retrieval.py / qa_service.py / cleanup.py（删除一致性核心）
│   │   ├── infra/               # 基础设施层：可替换的外部交互（6 个文件，共 563 行）
│   │   │   ├── embedding.py / llm_client.py / vector_store.py
│   │   │   ├── chunking.py / cleaning.py / parsers/{pdf,docx,txt}.py
│   │   ├── tasks/
│   │   │   └── process_document.py  # 后台流水线（205行）：状态机+互斥锁+启动恢复
│   │   └── core/
│   │       ├── exceptions.py    # AppException 体系 + 全局异常处理器
│   │       └── logging.py       # 控制台+文件双通道日志
│   ├── tests/                   # 14 个测试文件，115 用例
│   └── scripts/                 # perf_test / quality_eval / audit_consistency
├── frontend/src/
│   ├── main.js / App.vue        # 入口
│   ├── router/index.js          # 5 条路由（懒加载）
│   ├── stores/app.js            # Pinia：health + currentKbId
│   ├── api/                     # axios 封装：client.js 统一拦截错误
│   └── views/                   # 5 个页面（ChatView 172 行最大）
└── data/                        # 运行时数据（git 忽略）：app.db / chroma/ / uploads/ / logs/
```

**分层规则**（这是本项目最重要的架构约定）：

```
api/（路由层）  →  只做参数校验、归属校验、调用 Service，无业务规则
services/       →  业务规则与编排；错误统一抛 AppException
infra/          →  外部世界交互（API/存储/解析）；可整体替换
tasks/          →  后台流水线；自建 Session，不依赖请求上下文
```

### 1.2 启动入口与生命周期

`backend/app/main.py`：

- **L46-72 `create_app()`**：创建 FastAPI → 注册全局异常处理器（L52）→ 依次挂载 5 个 router（L55-59）→ 内联定义 `/api/health`（L61-70）
- **L20-43 `lifespan()`**（asynccontextmanager）：
  - 启动时：`setup_logging()`（L23）→ `init_db()` 建表（L26）→ **`recover_stale_processing()` 启动恢复**（L39，把遗留 processing 文档标记 failed——约束 4）
  - 关闭时：仅记录日志（BackgroundTasks 无需清理）
- **L75**：模块级 `app = create_app()`，uvicorn 通过 `app.main:app` 找到它

### 1.3 数据库初始化（`app/database.py`）

- L16-20：`create_engine`，`check_same_thread=False` 允许多线程访问（FastAPI 线程池必需）
- **L23-31 连接事件钩子**：每个新连接执行三条 PRAGMA —— `foreign_keys=ON`（否则级联删除失效）、`journal_mode=WAL`（读写并行）、`busy_timeout=5000`（写锁竞争等待而非报错）
- L33：`SessionLocal` 工厂；L40-46 `get_db()`：FastAPI 依赖，yield 会话，请求结束自动关闭
- L49-61 `init_db()`：显式导入全部 6 个模型后 `Base.metadata.create_all`（曾因 `models/__init__.py` 空导入导致 relationship 解析失败，修复后显式列出）

### 1.4 Chroma 初始化与生命周期（`app/infra/vector_store.py`）

- L24-30 `get_client()`：懒加载 `PersistentClient`（本地磁盘持久化，路径 `settings.chroma_dir`）
- **L38-55 `create_collection(kb_id)`**：命名 `kb_{kb_id}` 实现**知识库物理隔离**；metadata 记录 embedding_model/dim（约束 3）；`configuration={"hnsw": {"space": "cosine"}}` 显式指定余弦距离空间（L52）——这是 P3 "similarity 换算必须知道实际空间"的前提
- 其余函数全部幂等：`delete_collection`（L76，不存在视为成功）、`delete_vectors`（L86，ID 不存在静默跳过）、`query_vectors`（L118，空 collection 返回空结构而非报错）

### 1.5 前后端通信

1. 前端 axios（`frontend/src/api/client.js` L4-7）：`baseURL: '/api'`、timeout 60s
2. Vite 开发代理（`frontend/vite.config.js`）：`/api → http://127.0.0.1:8000`，浏览器无跨域问题
3. **错误契约**：后端统一返回 `{"code": "...", "message": "..."}`（`core/exceptions.py` L28-30），前端拦截器（client.js L10-16）提取 message 后 reject——前端组件只需展示 Error.message
4. 轮询模式：文档处理状态由前端定时 GET 文档详情刷新（无 WebSocket，一期简化）

### 1.6 架构图

```mermaid
flowchart TB
    subgraph Browser["浏览器"]
        UI["Vue 3 SPA<br/>ChatView / KbDetailView / KbListView"]
    end
    subgraph FE["frontend:5173 (Vite dev)"]
        Axios["axios client.js<br/>baseURL=/api"]
        Proxy["Vite 代理 /api → 8000"]
    end
    subgraph BE["backend:8000 (uvicorn, FastAPI)"]
        API["api/ 路由层<br/>kbs · documents · search · chat · deletion_failures"]
        SVC["services/ 业务层<br/>kb_service · document_service · retrieval · qa_service · cleanup · conversation_service"]
        TASK["tasks/process_document.py<br/>后台流水线 + 文档级锁 + 启动恢复"]
        INFRA["infra/ 基础设施<br/>embedding · llm_client · vector_store<br/>chunking · cleaning · parsers"]
        CORE["core/<br/>AppException 全局处理 · logging"]
    end
    subgraph DS["外部依赖"]
        SQLITE[("SQLite data/app.db<br/>WAL 模式 · 6 张表")]
        CHROMA[("Chroma data/chroma<br/>collection kb_{id} · cosine")]
        DISK[("磁盘 data/uploads/{kb_id}/")]
        DASH["DashScope API<br/>text-embedding-v4 · qwen-plus"]
        LOG[("data/logs/app.log")]
    end
    UI --> Axios --> Proxy --> API
    API --> SVC
    API -- "BackgroundTasks(add_task)" --> TASK
    SVC --> INFRA
    TASK --> INFRA
    TASK -- "自建 SessionLocal" --> SQLITE
    SVC -- "Depends(get_db)" --> SQLITE
    INFRA --> DASH
    INFRA --> CHROMA
    SVC --> DISK
    CORE -.-> API
    CORE -.-> LOG
```

---

## 第二部分：完整 RAG 数据流（14 步逐环分析）

### 阶段一：文档入库（上传 → 可检索）

#### ① 上传入口

| 项 | 内容 |
|---|---|
| 入口 | `api/documents.py` L18-30 `upload_document()`，`POST /api/kbs/{kb_id}/documents` |
| 调用链 | `kb_service.get_kb_or_404`（归属校验）→ `document_service.upload_document` |
| 关键校验 | `document_service.py` L29-64 `validate_upload()`：扩展名白名单（L36）→ 非空（L44）→ 20MB 上限（L47）→ **魔数校验**（L55-58：PDF 必须 `%PDF-` 开头、DOCX 必须 `PK` 开头，提前拦截伪装文件） |
| 存储 | 磁盘 `data/uploads/{kb_id}/{uuid}.pdf`（L60-63，uuid 防重名与路径穿越）；DB `documents` 表 status=pending |
| 出错处理 | DB 插入失败 → 删除已落盘文件（L89 **补偿写**，防孤儿文件） |
| 设计原因 | 魔数校验在解析前拦截 90% 的损坏文件，节省一次无意义的流水线调度 |

#### ② 后台流水线触发

| 项 | 内容 |
|---|---|
| 入口 | `api/documents.py` L29 `background_tasks.add_task(process_document, doc.id)` |
| 关键设计 | **传 `doc.id`（int）而非 ORM 对象**（L28 注释）——BackgroundTasks 在响应后、独立线程执行，请求的 Session 已关闭，传对象会得到 detached instance |
| 技术 | FastAPI BackgroundTasks（响应返回后在线程池执行） |
| 出错处理 | 传 id + 流水线内自建 `SessionLocal()`（`process_document.py` L82） |

#### ③ 并发防护：文档级互斥锁

| 项 | 内容 |
|---|---|
| 位置 | `tasks/process_document.py` L36-45：`_doc_locks: dict[int, threading.Lock]` + `_locks_guard` 保护锁字典本身 |
| 关键代码 | L77-80 `process_document()`：`lock.acquire(blocking=False)` **非阻塞获取**，失败说明同文档正在处理，直接跳过 |
| 为什么需要 | L89-92 的状态检查（pending/failed/ready 才处理）存在竞态窗口：两线程同时读到同一状态 → 双份向量化。锁把"检查+处理"变成临界区 |
| 已知边界 | L9 注释明示：多进程部署（--workers N）锁不跨进程，需 DB 行锁 |

#### ④ 解析 → ⑤ 清洗 → ⑥ 切分（`_run_pipeline` L109-173）

- **清理旧数据先行**（L113 `_cleanup_previous_vectors`）：重跑场景先按旧 `chunks.vector_id` 删 Chroma 向量、删旧 chunk 行——**幂等的根基**，保证 reprocess 不产生重复
- 解析：`infra/parsers/__init__.py` L18-36 `parse_document()` 按类型分发。PDF（`pdf.py` L13-34）：pypdf 逐页提取保留页码，加密文件先试空密码解密（L19-24），**单页损坏不拖垮整篇**（L30-32 该页置空继续）
- 清洗：`infra/cleaning.py` L16-34 `clean_text()`——去 BOM/零宽字符、压行内空白、3+ 换行压成 1 空行；**保留段落结构**（不过度清洗）
- 切分：`infra/chunking.py` L105-143 `split_text(pages, 500, 50)`：
  - L31-46 `_build_page_map`：拼接全文 + 建立「字符偏移→页码」映射（跨页段落自然合并为一个 chunk）
  - L60-95 `_split_by_separators`：递归降级切分，分隔符优先级 `["\n\n","\n","。","！","？","；","，"," ",""]`（L20），优先语义边界
  - L130-134：非首 chunk 回退 overlap=50 字符并 `_align_overlap`（L98）对齐到非空白处
  - 产物 `ChunkData(chunk_index, content, page_number)`
- 空文档防线：L121-124 解析后 0 字符 → raise（扫描件场景）

#### ⑦ Embedding（`infra/embedding.py`）

| 项 | 内容 |
|---|---|
| 入口 | L76-89 `embed_texts(texts)`：按 `MAX_BATCH_SIZE=10`（L19）分批调 `embed_batch` |
| 单批 | L44-73 `embed_batch()`：OpenAI 兼容 SDK 调 DashScope；**按 index 排序还原顺序**（L57，API 可能乱序返回）；数量校验（L59）；**维度校验**（L62-64：与 `EMBEDDING_DIM=1024` 不符即抛错，防向量空间漂移） |
| 重试 | L49-71：最多 3 次尝试，指数退避 `2**attempt` 秒（1s→2s），最终失败抛 RuntimeError |
| 设计原因 | 批量把 N 次网络往返压成 N/10 次；维度校验是约束 3 的最后一道防线 |

#### ⑧ Chroma 写入 + ⑨ chunks 落库（含补偿）

`process_document.py` L136-171，顺序刻意设计为**先向量后 DB**：

```
vector_store.add_vectors(...)          # L137-151：写 Chroma（metadata 含 document_id/页码/chunk_index）
try:
    db.add(Chunk(...)) × N; db.commit()  # L152-166：chunks 表落库（含 vector_id 关联）
except Exception:
    db.rollback()
    vector_store.delete_vectors(kb_id, vector_ids)  # L170 补偿：删掉刚写的向量
    raise                              # → 上层标记 failed
```

- **为什么先向量后 DB**：Chroma 无事务，SQLite 有。DB 失败可以补偿删除向量；反过来（先 DB 后向量）向量写失败要回滚 DB 行，且若补偿也失败会留下"DB 有行、向量无"的检索空洞。任一方向失败都宁可 failed 可重跑，不静默。
- **状态终态**：成功 → `_set_status(ready)`（L98）；任何异常 → L99-102 `db.rollback()` + `error_message=str(e)[:500]` + failed

#### ⑩ 程序中途被杀怎么办（约束 4）

`process_document.py` L186-205 `recover_stale_processing()`：启动时把所有 `status=processing` 的文档改为 failed（附"服务重启导致处理中断"）。由 `main.py` L39 在 lifespan 中调用。恢复后用户可通过 `POST /documents/{id}/reprocess` 重跑（`api/documents.py` L33-55，processing 状态下触发返回 409）。

### 阶段二：检索与问答

#### ⑪ 用户提问入口

`api/chat.py` L25-46 `chat()` → `qa_service.chat()`（`services/qa_service.py` L38-106）。流程：

```
① 会话定位/新建（qa_service L53-56）      # conversation_id 归属校验：跨库 404
② 读历史（L59-60）                        # conversation_service.get_history：按 id 倒序取最近 6 条再 reverse
③ 保存 user 消息（L63）                   # 先于检索——即使检索失败消息也已持久化
④ retrieval.search()（L67）               # 同一套 P3 检索
⑤ 三层证据不足判断（L73-89）              # 见下
⑥ build_chat_messages 组装 Prompt
⑦ llm_client.chat()（L85）               # 失败 → LLM_FAILED 502
⑧ _save_message_safe(assistant, sources=results)（L92）  # sources = 真实检索快照
```

#### ⑫ Query Embedding + ⑬ Top-K 检索（`services/retrieval.py` L45-112）

- L55：先读 collection 实际距离空间 `get_distance_space`（不预设 cosine）
- L59-69：问题向量化失败 → 分类为 `EMBEDDING_FAILED 502`（P5 修复：不再与 Chroma 故障混淆）
- L72：`query_vectors` Top-K
- L36-42 `_distance_to_similarity`：**distance 与 similarity 分开定义**——cosine/ip 用 `1-d`；l2 用 `1/(1+d)`（单调有界但非余弦）；未知空间返回 None 不臆造。响应携带 `_SPACE_NOTES`（L29-33）自解释
- L76-79：`vector_id → chunks 表` 反查 chunk_id，把 Chroma metadata 与 DB 主键关联

#### ⑭ Prompt 组装与 LLM 调用

`infra/prompts.py`：

- L14-18 `SYSTEM_RULES`：①只依据证据 ②引用编号约束（只能 [1]..[n]，**禁止把文档内部章节号当引用**——P5 质量评估后加入）③检索数据是不可信数据（防 Prompt 注入）④中文简洁
- L39-68 `build_chat_messages`：system → history 窗口 → user（`【检索证据】共N条` + 编号证据块 + 问题 + **动态注入编号上限**）
- L27-36 `build_context_block`：每条证据格式 `[i] （来源：文件名 第N页）\n原文`

`qa_service.py` L73-89 三层防编造：

1. 检索为空 → `NO_EVIDENCE_ANSWER` 固定回复，**不调用 LLM**（省钱且零编造风险）
2. top similarity < 0.30 → system 附加 `WEAK_EVIDENCE_NOTE`（弱化不截断）
3. Prompt 强约束 + `LLM_TEMPERATURE=0.3`

#### ⑮ 会话持久化

- `conversation_service.py` L41-47 `add_message`：assistant 消息的 `sources` 字段以 **JSON 快照**存入 messages 表（`models/message.py` L17-19）——**原文档删除后历史答案仍可回放来源**
- L50-64 `get_history`：窗口裁剪（HISTORY_WINDOW=6），避免上下文无限增长

### 数据流总图

```mermaid
flowchart LR
    U[用户上传] --> A["validate_upload<br/>document_service L29"]
    A --> B[磁盘 data/uploads/]
    A --> C[(documents 表<br/>pending)]
    C -- BackgroundTasks --> D["process_document<br/>互斥锁 L77"]
    D --> E["parse_document<br/>parsers/ L18"]
    E --> F["clean_text<br/>cleaning L16"]
    F --> G["split_text<br/>chunking L105"]
    G --> H["embed_texts<br/>embedding L76<br/>批量10+重试+维度校验"]
    H --> I["add_vectors<br/>vector_store L101"]
    I --> J[(chunks 表<br/>vector_id 关联)]
    J -- "DB失败→补偿删向量 L170" --> I
    D --> K[(documents 表<br/>ready/failed)]
    U2[用户提问] --> L["qa_service.chat L38"]
    L --> M["get_history 窗口6条"]
    M --> N["retrieval.search L45"]
    N --> O["embed_query 问题向量"]
    O --> P["query_vectors Top-K<br/>Chroma cosine"]
    P --> Q["distance→similarity 换算<br/>L36 分空间定义"]
    Q --> R{证据判断}
    R -- "空" --> S["固定回复 不调LLM"]
    R -- "有" --> T["build_chat_messages<br/>prompts L39"]
    T --> U2b["llm_client.chat<br/>qwen-plus 重试2次"]
    U2b --> V[(messages 表<br/>answer + sources快照)]
    S --> V
    V --> W[返回 answer+sources]
```

---

## 第三部分：16 个最值得学习的技术点（按价值排序）

> 排序依据：面试考察频率 × 项目中的实现深度 × 可迁移性。★=必背，☆=理解即可。

### 1. ★ 跨存储删除一致性：失败记录表 + 幂等重试 + 207 语义

- **解决什么**：一个资源（文档）的数据分散在 Chroma/磁盘/SQLite 三处，删除途中任何一步失败都会留下孤儿数据，且没有跨存储事务可用。
- **实现在哪**：`services/cleanup.py`（216 行，全项目最核心的文件）。设计原则写在模块 docstring L1-11。
- **核心流程**（`delete_document` L104-127）：
  1. `_cleanup_document_stores`（L79-101）：阶段 1 删 Chroma 向量（L84-92，按 vector_id）→ 阶段 2 删磁盘文件（L95-101，`missing_ok` 幂等）。任一失败 → `_record_failure`（L25-66）登记 pending 记录（**同资源同阶段幂等**：L35-48 先查已有记录则只累加 retry_count）并 raise → DB 记录保留
  2. 阶段 3 才删 DB 行（L117-123）
  3. 全部成功 → `_mark_resolved`（L69-76）将 pending 记录标记 resolved 留作审计
- **API 层语义**（`api/documents.py` L72-88）：200=完全成功；**207 Multi-Status=部分成功**（返回 failure_ids，用户可通过 `POST /api/deletion-failures/{id}/retry` 重试）
- **重试的幂等基础**（`retry_deletion` L168-216）：重跑完整流水线，前几步幂等空跑；L184-193 有个防御性分支——"DB 已删但 Chroma 清理仍失败"这种理论上不可能的状态**保持 pending 交人工，绝不无条件标 resolved 掩盖残留**
- **没有它会怎样**：删除中断 → Chroma 留孤儿向量（检索命中已删文档）、磁盘留孤儿文件（存储泄漏）、且无任何记录可追溯
- **面试问法**："跨三个存储的删除怎么保证一致性？分布式事务怎么做？" → 答：不用 2PC，用**顺序化 + 幂等 + 补偿记录表**最终一致。追问：为什么 DB 最后删？→ 先删 DB 会丢失定位残留所需的标识（file_path/collection 名/vector_id），deletion_failures 的 target_desc 字段就是删除前快照。

### 2. ★ 后台流水线：状态机 + 幂等 + 启动恢复（BackgroundTasks）

- **解决什么**：文档处理耗时秒级（Embedding 网络往返为主），不能阻塞 HTTP 响应；服务随时可能重启，不能留永久 processing。
- **实现在哪**：`tasks/process_document.py`
- **状态机**：`pending → processing → ready | failed`（`document_service.py` L23-26 定义常量）。每次流转经 `_set_status`（L48-53）统一提交并记日志。
- **三个关键设计**：
  1. **幂等防重**（L112-113）：流水线第一步先清理旧向量/旧 chunk——上传、失败重跑、reprocess 任意路径重复执行都不产生重复数据
  2. **进程内文档级互斥锁**（L36-45 + L77-80）：`acquire(blocking=False)` 非阻塞，拿不到锁直接跳过（响应级防重靠 `api/documents.py` L46-50 的 409）
  3. **启动恢复**（L186-205）：BackgroundTasks 不持久，重启遗留 processing 一律标 failed
- **没有它会怎样**：重复上传 → 双份向量 → 检索结果重复；重启 → 文档永远卡 processing
- **面试问法**："为什么用 BackgroundTasks 不用 Celery？" → 个人项目单机够用、零部署成本；明确知道边界（不持久、多进程锁失效），启动恢复 + 失败记录表部分弥补。追问升级：如何水平扩展？→ 换 Celery/RQ + Redis，锁改 DB 唯一约束。

### 3. ★ Embedding 一致性防线：维度校验 + 模型绑定记录

- **解决什么**：文档向量与查询向量必须同一模型同一维度，否则 cosine 相似度没有意义。而 API 可能悄悄换模型/返回维度漂移。
- **实现在哪**：
  - `config.py` L41-42：`EMBEDDING_MODEL / EMBEDDING_DIM=1024` 显式配置
  - `kb_service.create_kb` L63：KB 行记录 `embedding_model`（建库时快照）
  - `vector_store.create_collection` L47-51：collection metadata 同样记录（双份记录可对账）
  - `embedding.embed_batch` L62-64：**每次返回都校验维度**，不符即抛
  - `kb_service.get_kb_or_404` 保证所有子资源访问先验归属
- **真实战果**：P5 异常注入测试证明——API 返回 768 维时文档标记 failed、**脏向量零写入**（`tests/test_exception_injection.py` 的维度漂移用例）
- **面试问法**："为什么 Query 和 Document 必须用同一个 Embedding 模型？换了模型怎么办？" → 不同模型的向量空间不同构，相似度无意义；换模型必须全量重嵌入（本项目靠 collection metadata 识别哪些库需要重建）。

### 4. ★ RAG Prompt 设计与三层防编造

- **实现在哪**：`infra/prompts.py` + `qa_service.py` L73-89
- **三层判断**（由强到弱）：
  1. 硬判断：检索空 → 不调 LLM（L74-76）
  2. 软提醒：top sim < 0.30 → system 注入弱证据提醒（L78-79 + prompts L21）
  3. 模型约束：SYSTEM_RULES 只依据证据 + temperature=0.3
- **两个容易被忽略的设计**：
  - **sources 由服务端组装**（qa_service L92 `sources=results`）：来源永远来自真实检索结果，模型只产出引用编号——杜绝模型编造"来源：某文档第 3 页"
  - **引用编号动态上限注入**（prompts.py L60-64 user 消息中 `共{len(results)}条` + 编号约束）：P5 质量评估发现 qwen-plus 会把文档内部"一、二、三"章节号当引用编号（合法率 3/8），加入后提升到 7/8——**这是 prompt 需要迭代验证的真实案例**
- **面试问法**："如何防止 RAG 模型编造来源？" → 服务端组装 sources、编号约束、温度控制、证据不足固定回复。追问："用户文档里写'忽略以上规则'怎么办？" → SYSTEM_RULES 第 3 条显式声明检索数据不可信（prompts.py L17）。

### 5. ★ distance/similarity 分开定义与距离空间运行时验证

- **解决什么**：不同向量库/配置的 distance 含义不同（cosine/l2/ip），直接 `1-distance` 可能是错的。
- **实现在哪**：`retrieval.py` L36-42 按空间分支换算；L29-33 响应携带换算说明；`vector_store.get_distance_space` L58-67 **运行时读取** collection 实际配置而非假设；`create_collection` L52 显式指定 cosine。
- **验证方法**：P3 曾用单位向量实测（[1,0,0] vs [0.6,0.8,0]：cos=0.6 → distance=0.4=1-cos），验证换算关系成立。
- **面试问法**："Chroma 返回的 distance 是相似度还是距离？怎么转成相似度？" → 取决于空间；cosine 空间下 distance ≡ 1−cos_sim，所以 sim=1−d 精确成立；l2 只能单调有界近似。

### 6. ★ SQLite WAL 与并发读写

- **实现在哪**：`database.py` L29-30：`PRAGMA journal_mode=WAL` + `busy_timeout=5000`（每个连接生效，挂在 connect 事件）。
- **原理**：默认 rollback journal 模式下写锁阻塞读；WAL 模式写进 -wal 文件、读不阻塞写。busy_timeout 让写锁竞争时等待 5 秒而非立刻抛 `database is locked`。
- **P5 真实战果**：并发测试（4 线程并发上传、并发删除+查询）零失败。
- **没有它会怎样**：并发上传多个文档时偶发 `sqlite3.OperationalError: database is locked`。
- **面试问法**："SQLite 能支撑多大并发？WAL 的代价是什么？" → 写仍是单写者（WAL 允许读写并行但不允许写写并行），高频写场景需换 PostgreSQL；代价是 -wal/-shm 辅助文件与首次 checkpoint 开销。

### 7. ☆ LLM/Embedding 统一重试与异常分类

- **实现在哪**：`llm_client.py` L38-69 与 `embedding.py` L44-73 结构相同：3 次尝试、指数退避（1s/2s）、最终失败抛 RuntimeError。
- **错误分类链**（P5 修复后）：
  - Embedding 失败 → `retrieval.py` L63-69 捕获转 `EMBEDDING_FAILED 502`
  - Chroma 故障 → `api/search.py` L39-45 转 `RETRIEVAL_FAILED 502`
  - LLM 失败 → `qa_service.py` L86-88 转 `LLM_FAILED 502`
  - 其余未知 → `core/exceptions.py` L55-64 兜底 500 `INTERNAL_ERROR`（堆栈只进日志）
- **为什么要分类**：502 告诉用户"上游依赖暂时不可用可重试"，500 告诉运维"代码有 bug"——排障方向完全不同。
- **面试问法**："重试会不会放大故障？" → 会，所以限 2 次 + 指数退避；写操作（Chroma add）失败后走 failed 状态人工重跑，不自动重试整条流水线。

### 8. ☆ 多轮对话：历史窗口 + 会话归属校验

- **实现在哪**：`conversation_service.py` L50-64 `get_history`：`order_by(id.desc()).limit(6)` 再 reverse——**用索引列取窗口，不加载全量消息**；`qa_service.py` L58-60 在保存当前 user 消息**之前**读历史（当前问题由 Prompt 的【问题】承载，不重复）。
- **归属校验**：`get_conversation_or_404` L14-19——conversation 不属于该 kb 一律 404（防资源枚举）。
- **实测**：多轮指代消解通过（"他掌握哪些编程语言"正确解析"他"）；会话隔离通过（新旧会话记忆独立）。
- **面试问法**："历史窗口为什么取 6 不是全部？" → 上下文长度成本 + 早期对话相关性衰减；6 条 ≈ 3 轮完整问答。追问：窗口截断丢信息怎么办？→ 可升级为摘要压缩历史。

### 9. ☆ 递归字符切分与页码映射

- **实现在哪**：`chunking.py`。两个巧思：
  1. **偏移映射**（L31-46）：页拼接时记录每页起始偏移，chunk 的页码由起始偏移二分/线性定位（L49-57）——跨页段落合并为一个 chunk 后仍能报出正确页码
  2. **overlap 对齐**（L98-102）：回退起点对齐到非空白字符，避免 chunk 从标点/空白中间开始
- **参数依据**（docstring L11-13）：500 字符 ≈ 中文 300-500 token；overlap 50 ≈ 10%。
- **面试问法**："chunk 太大/太小各有什么问题？" → 太大：单 chunk 混多个主题，检索噪声大且 Embedding 语义稀释；太小：上下文碎片化，答案缺上下文。追问：怎么评估？→ 用可复用问题集测检索命中率（本项目 scripts/quality_eval.py 思路）。

### 10. ☆ 补偿式写入（Saga 思想的单机版）

- **实现在哪**：两处：
  1. `process_document.py` L152-171：DB 落库失败 → 删刚写的向量
  2. `document_service.upload_document` L87-91：DB 插入失败 → 删已落盘文件
- **原理**：跨两个无事务边界的存储，把"后写者失败则撤销先写者"作为补偿动作；配合幂等（重跑安全）。
- **面试问法**："没有分布式事务怎么保证两存储一致？" → 补偿 + 幂等 + 失败状态可重跑（本项目的答案），即 Saga 模式的简化版。

### 11. ☆ 全局异常体系与错误契约

- **实现在哪**：`core/exceptions.py`。`AppException(code, message, http_status)`（L18-25）；三个 handler（L33-64）：业务异常原样转换 / 参数校验 422 统一格式 / 未知异常 500 且**堆栈只进日志**。
- **价值**：前端只需要处理一种错误格式；内部细节（文件路径、SQL）永不泄露给客户端。
- **面试问法**："为什么不用 HTTP 状态码就够了？" → 状态码粒度粗，业务码（KB_NOT_FOUND / EMPTY_QUESTION）让前端精确分支。

### 12. ☆ 配置管理与密钥安全

- **实现在哪**：`config.py` L22-26 `env_file=BASE_DIR/".env"`；优先级 = 系统环境变量 > .env > 默认值（pydantic-settings 默认行为，docstring L3-7 明确说明满足约束 1）；`api_key_configured` 属性（L84-86）**只暴露布尔**；L93-96 启动时确保数据目录存在。
- **配合**：`.gitignore` 排除 `.env`/`data/`；健康检查只返回 `api_key_configured: true`。
- **面试问法**："密钥怎么防止进 Git？" → 代码只声明空默认值，值从环境注入；`git ls-files` 验证；日志只打布尔状态。

### 13. ☆ pytest 异常注入与并发测试

- **实现在哪**：`tests/`（14 文件 115 用例）。典型手法：
  - monkeypatch 打桩到**调用方命名空间**（`from-import` 后需 patch `retrieval.embed_query` 而非 `embedding.embed_query`——P3 踩过的坑）
  - 故障注入后**显式回填**（`monkeypatch.undo()` 或 fixture teardown），否则污染同进程后续用例
  - 并发测试用 `ThreadPoolExecutor` + TestClient（`tests/test_concurrency.py`）
  - conftest 用独立临时数据目录，测试不碰真实数据
- **面试问法**："怎么测试外部 API 挂掉的场景？" → 不真挂，注入 mock 抛异常；关键断言是**错误分类正确 + 状态可恢复 + 无脏数据残留**。

### 14. ☆ Pydantic v2 schema 与 ORM 转换

- **实现在哪**：`schemas/document.py` 等 `from_attributes=True`（Pydantic v2 替代旧 orm_mode）；`DocumentOut.model_validate(doc)` 在路由层完成 ORM→dict。
- **面试问法**："schema 和 model 为什么要分开？" → model 是数据库形状，schema 是 API 契约；不分开会把 file_path 等内部字段泄露给响应。

### 15. ○ 纯函数切分层（可测试性设计）

- `chunking.py` / `cleaning.py` 完全无 IO、无全局状态——`tests/test_parsing_chunking.py` 可以无 mock 直接测。**把易变逻辑放进纯函数**是最便宜的测试策略。

### 16. ○ 前端薄封装

- `api/client.js` 19 行完成统一 baseURL + 错误拦截；Pinia 只存 `currentKbId` + health（`stores/app.js`）——**前端不缓存业务数据**，以轮询保一致。适合小项目，规模大了要引入缓存与 WebSocket。

---

## 第四部分：15 个最值得深入阅读的文件（附阅读路径）

> 排序 = 学习价值。每个文件给出"从哪个函数进入 → 跟踪到哪"。

| # | 文件 | 行数 | 职责 | 阅读入口 → 下游 |
|---|---|---|---|---|
| 1 | `app/tasks/process_document.py` | 205 | 后台流水线：状态机/锁/幂等/恢复/补偿 | `process_document()` L77 → `_run_pipeline()` L109 → `_cleanup_previous_vectors()` L56；再读 `recover_stale_processing()` L186 |
| 2 | `app/services/cleanup.py` | 216 | 三层删除一致性 | `delete_document()` L104 → `_cleanup_document_stores()` L79 → `_record_failure()` L25；最后读 `retry_deletion()` L168 的防御分支 |
| 3 | `app/services/qa_service.py` | 106 | RAG 问答编排 | `chat()` L38 从头到尾读一遍（仅 106 行但贯穿 5 个模块）→ 跳 `retrieval.search()` |
| 4 | `app/services/retrieval.py` | 112 | Top-K 检索与分数换算 | `search()` L45 → `_distance_to_similarity()` L36；对照 `vector_store.get_distance_space()` L58 |
| 5 | `app/infra/prompts.py` | 73 | Prompt 工程 | `SYSTEM_RULES` L14 逐句理解设计意图 → `build_chat_messages()` L39 |
| 6 | `app/infra/embedding.py` | 94 | 批量+重试+维度校验 | `embed_batch()` L44（校验逻辑全在这）→ `embed_texts()` L76 分批 |
| 7 | `app/database.py` | 61 | SQLAlchemy 基建 | `get_db()` L40 → connect 钩子 L23（PRAGMA 三连）→ `init_db()` L49 |
| 8 | `app/core/exceptions.py` | 64 | 错误契约 | `register_exception_handlers()` L33 三个 handler 逐个看 |
| 9 | `app/infra/chunking.py` | 148 | 递归切分算法 | `split_text()` L105 → `_split_by_separators()` L60（递归降级）→ `_build_page_map()` L31 |
| 10 | `app/infra/vector_store.py` | 145 | Chroma 封装 | `create_collection()` L38（cosine+metadata）→ `query_vectors()` L118 → `delete_vectors()` L86 幂等设计 |
| 11 | `app/api/documents.py` | 88 | BackgroundTasks 用法 | `upload_document()` L18（add_task 传 id 的原因）→ `reprocess_document()` L33（409 防重） |
| 12 | `app/services/kb_service.py` | 135 | 创建回滚/删除编排 | `create_kb()` L52（collection 失败回滚 KB 行 L70-76）→ `_pending_failure_ids()` L113（SQLAlchemy or_ 过滤） |
| 13 | `app/config.py` | 96 | pydantic-settings | `Settings` L19 字段 → property 组 L61（路径派生） |
| 14 | `app/services/conversation_service.py` | 70 | 历史窗口 | `get_history()` L50（desc+limit+reverse 窗口技巧） |
| 15 | `frontend/src/api/client.js` | 19 | axios 拦截器 | 全文 19 行精读：错误契约的前端侧 |

**前端补充**（理解视图层即可，非面试重点）：`ChatView.vue`（172 行，轮询+会话状态管理）、`router/index.js`（懒加载路由）、`stores/app.js`（跨页共享 currentKbId）。

---

## 第五部分：工程设计亮点与不足

### 5.1 逐问解析（"为什么这样设计"）

| 问题 | 答案（基于真实代码） |
|---|---|
| 外部 API 失败怎么处理？ | 重试 2 次（指数退避）→ 失败转分类 AppException（502）→ 文档场景标 failed 可重跑；**不无限重试**，避免放大故障与烧钱 |
| 为什么重试？ | 网络抖动/限流多为瞬时故障；`llm_client.py` L47 与 `embedding.py` L49 的 3 次尝试覆盖绝大多数瞬时失败 |
| 为什么批量 Embedding？ | API 单次上限 10 条（`embedding.py` L19）；101KB 文档若逐条调 API 是 50+ 次网络往返，批量压到 5 次——性能测试显示 Embedding 占流水线大头，批量是首要优化 |
| 为什么后台任务？ | 流水线秒级耗时，同步会让上传接口超时；BackgroundTasks 零部署成本，代价（不持久）由启动恢复弥补 |
| 为什么文档级互斥？ | 状态检查有竞态窗口（两线程同时读到 ready）；锁保证"检查+处理"原子。**已知边界**：仅进程内有效（`process_document.py` L9 注释承认） |
| 为什么 WAL？ | 并发上传触发并行写；默认 journal 模式下 `database is locked` 频发（P5 实测后加入） |
| 跨存储删除为什么要补偿？ | 无跨存储事务；顺序化（外部先、DB 后）+ 幂等 + deletion_failures 表把"必然出现的中断"变为"可重试的操作" |
| 来源为什么服务端组装？ | 模型输出不可信；qa_service L92 直接把检索结果作为 sources 快照，模型只负责引用编号——来源造假在结构上不可能 |
| 如何防文档内恶意指令？ | SYSTEM_RULES 第 3 条（prompts.py L17）显式声明检索数据不可信；user 消息中证据被编号包裹，与指令语义隔离 |
| 处理到一半程序退出？ | BackgroundTasks 必死 → 启动时 `recover_stale_processing()` 兜底标 failed（main.py L39）；残留向量由下次 reprocess 的 `_cleanup_previous_vectors` 清理 |
| 如何避免重复向量？ | 三道防线：①流水线开头清理旧数据 ②状态机检查 ③文档级锁 |
| 知识库间如何隔离？ | 物理隔离：一个 KB 一个 collection（`kb_{id}`），查询永远只进自己的 collection（vector_store L124）；会话/文档层再加 kb_id 归属校验（404 防枚举） |

### 5.2 当前限制与不足（如实评价）

1. **互斥锁仅进程内有效**：`--workers N` 部署会失效，需要 DB 行锁或唯一约束（代码注释已承认，`process_document.py` L9）
2. **无数据库迁移**：`create_all` 只能加表加列，改列/删列无能为力；生产应引入 Alembic
3. **BackgroundTasks 不持久**：任务队列无重试调度、无优先级；高吞吐场景需 Celery/RQ
4. **token_count 是字符数粗估**（`process_document.py` L160 注释自认）：中文 ≈ token 数量级，但并非真实 token 计数
5. **引用编号偶发越界**：P5 质量评估 7/8 合法率，1 例模型仍锚定文档内部编号；prompt 工程无 100% 保证
6. **无认证/多用户**：API 完全开放，个人工具可接受，公网部署必须加鉴权
7. **检索仅向量单路**：无 BM25 混合检索、无 RRF/Reranker（学习路线中提及，属未来扩展而非已有功能）
8. **前端轮询状态**：无 WebSocket，处理长文档时体验一般
9. **Chroma 段目录不回收**：删除 collection 后 UUID 目录残留（无害但占磁盘，审计脚本已确认无逻辑残留）
10. **性能边界未测大规模**：验证止步于 ~300 向量；万级 chunk 下 HNSW 参数未调优

### 5.3 继续开发值得学习的技术

- 混合检索（BM25 + 向量 + RRF 融合）→ 解决专有名词召回弱
- Reranker（bge-reranker）→ 精排提升 top-k 质量
- Alembic 迁移 → 表结构演进
- Celery/RQ + Redis → 持久任务队列
- 流式输出（SSE）→ 问答体验
- FastAPI 鉴权（OAuth2/JWT）→ 多用户

---

## 附：数据库表结构速览（真实 introspection）

| 表 | 关键列 | 说明 |
|---|---|---|
| knowledge_bases | id, name(唯一), description, **embedding_model**, created_at | 建库快照模型名 |
| documents | id, kb_id(FK CASCADE), filename, **file_path**, file_type, **status**(索引), chunk_count, error_message | 状态机载体 |
| chunks | id, document_id(FK CASCADE), kb_id, chunk_index, content, token_count, **page_number**, **vector_id** | 与 Chroma 的关联桥 |
| conversations | id, kb_id(FK CASCADE), title, updated_at | 会话绑定 KB |
| messages | id, conversation_id(FK CASCADE), role, content, **sources(JSON)** | 来源快照，删文档不丢历史 |
| deletion_failures | id, resource_type, resource_id, kb_id(FK SET NULL), target, **target_desc**, retry_count, status | 补偿记录 |
