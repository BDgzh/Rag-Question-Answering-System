# 系统架构与 RAG 数据流

## 一、系统架构图

```mermaid
graph TB
    subgraph Frontend["前端（Vue 3 + Vite，端口 5173）"]
        UI1["知识库列表 KbListView"]
        UI2["文档管理 KbDetailView"]
        UI3["问答对话 ChatView"]
        UI4["配置/失败记录 SettingsView"]
    end

    subgraph Backend["后端（FastAPI，端口 8000）"]
        subgraph APILayer["API 层（app/api）"]
            API1["kbs.py<br/>知识库 CRUD"]
            API2["documents.py<br/>上传/重处理/删除"]
            API3["search.py<br/>检索调试"]
            API4["chat.py<br/>问答与会话"]
            API5["deletion_failures.py<br/>失败记录与重试"]
        end
        subgraph ServiceLayer["服务层（app/services）"]
            SVC1["kb_service<br/>KB 业务规则"]
            SVC2["document_service<br/>上传校验/状态机"]
            SVC3["retrieval<br/>问题向量化+Top-K+换算"]
            SVC4["qa_service<br/>问答编排"]
            SVC5["conversation_service<br/>会话/消息"]
            SVC6["cleanup<br/>删除一致性流水线"]
        end
        subgraph InfraLayer["基础设施层（app/infra）"]
            INF1["parsers<br/>pypdf / python-docx / TXT"]
            INF2["cleaning + chunking<br/>清洗/递归切分(500/50)"]
            INF3["embedding<br/>text-embedding-v4(1024维)"]
            INF4["vector_store<br/>Chroma 封装(cosine)"]
            INF5["llm_client<br/>qwen-plus(60s超时,重试2次)"]
            INF6["prompts<br/>强约束/编号引用/不可信数据"]
        end
        TASK["tasks/process_document.py<br/>后台流水线 + 启动恢复 + 文档级互斥锁"]
        CORE["core: 统一配置 / 统一异常 / 双通道日志"]
    end

    subgraph Storage["存储层"]
        DB[("SQLite<br/>data/app.db<br/>6 张表")]
        CH[("Chroma<br/>data/chroma<br/>collection kb_{id}")]
        FS[("磁盘<br/>data/uploads/{kb_id}/")]
        LOG[("日志<br/>data/logs")]
    end

    DASH["DashScope API<br/>qwen-plus / text-embedding-v4"]

    Frontend -->|"/api 代理"| APILayer
    APILayer --> ServiceLayer
    SVC4 --> SVC3
    SVC4 --> SVC5
    SVC4 --> INF5
    SVC4 --> INF6
    SVC3 --> INF3
    SVC3 --> INF4
    SVC6 --> INF4
    SVC6 --> FS
    SVC2 --> FS
    TASK --> INF1
    TASK --> INF2
    TASK --> INF3
    TASK --> INF4
    INF3 --> DASH
    INF5 --> DASH
    ServiceLayer --> DB
    TASK --> DB
    INF4 --> CH
    CORE --- Backend
    ServiceLayer --- LOG
```

## 二、RAG 完整数据流图

```mermaid
graph LR
    subgraph Ingest["离线入库流水线（BackgroundTasks）"]
        A["① 上传文档<br/>PDF/TXT/DOCX"] --> B["② 校验<br/>扩展名/非空/20MB/魔数"]
        B --> C["③ 落盘 + DB 记录<br/>status=pending"]
        C --> D["④ 解析<br/>PDF 逐页/DOCX/TXT 多编码"]
        D --> E["⑤ 清洗<br/>规范空白/保留段落"]
        E --> F["⑥ 递归切分<br/>500 字符/重叠 50<br/>字符偏移→页码"]
        F --> G["⑦ 批量向量化<br/>text-embedding-v4<br/>≤10条/批,重试2次"]
        G --> H["⑧ Chroma 写入<br/>kb_{id} / cosine / metadata"]
        H --> I["⑨ chunks 落库<br/>失败则补偿删向量"]
        I --> J["⑩ status=ready"]
    end

    subgraph Query["在线问答链路"]
        Q["用户问题"] --> Q1["问题向量化<br/>同一模型/维度"]
        Q1 --> Q2["Top-K 检索<br/>仅当前 kb collection"]
        Q2 --> Q3{"检索结果"}
        Q3 -->|"空"| Q4["固定回复<br/>不调用 LLM"]
        Q3 -->|"非空"| Q5{"top similarity<br/>< 0.30 ?"}
        Q5 -->|"是"| Q6["system 注入<br/>弱证据提醒"]
        Q5 -->|"否"| Q7["组装 Prompt<br/>系统强约束+编号证据+历史窗口"]
        Q6 --> Q7
        Q7 --> Q8["qwen-plus 生成<br/>[1] 编号引用"]
        Q8 --> Q9["持久化消息<br/>sources=真实检索快照"]
    end
```

## 三、模块职责表

| 模块 | 路径 | 职责 |
|---|---|---|
| 配置 | `app/config.py` | pydantic-settings 唯一配置出口；密钥优先级：系统环境变量 > .env > 默认值 |
| 异常 | `app/core/exceptions.py` | AppException 体系 → 统一 `{"code","message"}` JSON；未知异常 500 不泄露堆栈 |
| 日志 | `app/core/logging.py` | 控制台 + 文件双通道；绝不输出密钥 |
| 模型 | `app/models/` | knowledge_base / document / chunk / conversation / message / deletion_failure |
| 解析 | `app/infra/parsers/` | pypdf 逐页保页码、python-docx、TXT 多编码 |
| 切分 | `app/infra/chunking.py` | 递归字符切分（500/50），字符偏移映射页码，vector_id 生成 |
| 向量化 | `app/infra/embedding.py` | DashScope text-embedding-v4；批≤10、重试 2 次指数退避、维度校验 |
| 向量库 | `app/infra/vector_store.py` | Chroma 封装：collection 显式 cosine、metadata 记录模型/维度、幂等删除 |
| LLM | `app/infra/llm_client.py` | qwen-plus；60s 超时、重试 2 次；空内容视为失败 |
| Prompt | `app/infra/prompts.py` | 强约束（只依据证据/不足必说明/证据不可信）、动态编号上限、[i] 编号证据块 |
| 检索 | `app/services/retrieval.py` | 问题向量化 + Top-K + distance/similarity 按实际空间换算 + 来源组装 |
| 问答 | `app/services/qa_service.py` | 编排：会话→历史→检索→三层证据不足判断→LLM→sources 快照持久化 |
| 流水线 | `app/tasks/process_document.py` | 状态机 pending→processing→ready/failed；启动恢复；文档级互斥锁 |
| 删除一致性 | `app/services/cleanup.py` | 快照→Chroma→磁盘→DB 顺序；deletion_failures 登记；幂等重试 |
| API 层 | `app/api/` | 5 组路由，全部经 `get_kb_or_404` 归属校验，跨库一律 404 |

## 四、关键设计约定

1. **跨存储删除一致性**：DB 永远最后删（丢失 file_path/vector_id 便无法定位残留）；失败登记 `deletion_failures`，重试用同一快照幂等重跑；207 表示部分成功。
2. **Embedding 一致性**：collection metadata 记录 `embedding_model`/`embedding_dim`；`embed_batch` 强校验维度，模型/维度漂移直接 failed（脏向量零写入）。
3. **后台任务启动恢复**：BackgroundTasks 不持久，lifespan 启动时把遗留 processing 标记 failed（附原因），可 reprocess 重跑。
4. **并发**：SQLite WAL + busy_timeout=5000；流水线文档级进程内互斥锁（多进程部署需改 DB 行锁，见已知问题）。
5. **分数定义**：`distance` 为 Chroma 原始值；`similarity` 仅在数学关系成立时换算（cosine/ip: 1-d，l2: 1/(1+d)，未知: null）。
