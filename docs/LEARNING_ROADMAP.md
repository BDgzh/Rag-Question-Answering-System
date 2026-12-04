# 学习路线图：目标 = 初级 AI 应用开发岗位

> 依据你的现状制定：Python 基础尚不扎实（能理解函数/变量/列表/字典/类，读复杂项目找入口困难）；
> 已初步了解 RAG/Embedding/Chunk/Top-K/LLM/Agent 概念；项目 D:/work/rag-kb/ 就是你最好的教材。
> **原则：不从语法书第一页学起，而是以读懂自己的项目为牵引，缺什么补什么。**

---

## 分级总览

### A. 必须掌握（面试必问 + 维护项目必需）

| 顺序 | 知识点 | 项目中对应 | 学法 |
|---|---|---|---|
| A1 | **Python 函数与模块体系**：`import`、`__init__.py`、模块搜索路径 | 为什么 `from app.services import cleanup` 能跑通；为什么 `models/__init__.py` 曾致 relationship 失败 | 读懂 main.py 的 import 链，自己画一张 import 依赖图 |
| A2 | **Python 类与魔术方法**：`__init__`、`@property`、`@classmethod`、dataclass | `config.py` L61 的 6 个 `@property`；`chunking.py` L23 的 `@dataclass ChunkData`；`AppException.__init__` L21-25 | 对照源码逐个看"为什么用 property 不用方法" |
| A3 | **异常处理**：try/except/finally/raise from、自定义异常 | `core/exceptions.py` 全文；`process_document.py` L96-102 的 rollback+标记 | 关键概念：`raise X from e` 保留异常链（面试常问） |
| A4 | **类型注解**：`list[dict]`、`int \| None`、`Mapped[...]` | 全项目无处不在；`database.py` L36 `class Base(DeclarativeBase)` | 现代 Python 必备，面试官看到无注解代码会扣分 |
| A5 | **FastAPI 三件套**：路由装饰器、`Depends` 依赖注入、Pydantic 模型 | `api/kbs.py` L29-31 最简路由；`database.py` L40 `get_db` 是最典型的 yield 依赖 | 手写一个 20 行的最小 FastAPI demo |
| A6 | **SQLAlchemy 2.x ORM**：Mapped/mapped_column、Session、commit/rollback、relationship+cascade | `models/document.py` 的 FK+CASCADE；`qa_service.py` 的增删查 | 用 SQLite 手写建库脚本练习 commit/rollback |
| A7 | **RAG 核心链路概念落地**：不是背概念，而是能指着代码说"这一步在做什么" | 完整数据流（见 PROJECT_DEEP_ANALYSIS 第二部分） | 精读顺序见下方"推荐学习顺序" |
| A8 | **Git 基础操作**：add/commit/log/diff/checkout | 项目有 12+ 次真实提交记录可复习 | `git log --oneline` 看自己的提交，每条都能说出改了什么 |

### B. 重点理解（能解释原理，不要求手写）

| 顺序 | 知识点 | 项目中对应 |
|---|---|---|
| B1 | **并发基础**：threading.Lock、竞态条件、非阻塞 acquire | `process_document.py` L36-45、L77-80；先理解"为什么状态检查不够" |
| B2 | **数据库事务与 ACID**：rollback 的意义、补偿 | `process_document.py` L167-171 向量补偿；`document_service.py` L87-91 文件补偿 |
| B3 | **SQLite WAL 与锁** | `database.py` L29-30；理解读写并行/写仍串行 |
| B4 | **pytest 与 mock**：fixture、monkeypatch、参数化 | `tests/test_exception_injection.py` 的打桩手法；`conftest.py` 隔离环境 |
| B5 | **HTTP 语义**：状态码 201/207/409/422/502 的含义 | `api/documents.py` 的 207 部分成功、409 防重 |
| B6 | **Prompt 工程方法论**：约束注入、防注入、迭代验证 | `infra/prompts.py`；P5 引用编号 3/8→7/8 的真实迭代案例 |
| B7 | **Vue 3 最小集**：组件、响应式 ref、axios | `client.js` 19 行 + 任选一个 View 读懂 |
| B8 | **重试与指数退避** | `embedding.py` L68-71：`wait = 2 ** attempt` |

### C. 了解即可（知道作用与场景）

| 知识点 | 项目位置 | 需要到什么程度 |
|---|---|---|
| pydantic-settings 配置管理 | `config.py` | 知道优先级：系统环境变量 > .env > 默认值 |
| Chroma/HNSW 索引 | `vector_store.py` | 知道 cosine 空间、metadata、幂等删除即可 |
| OpenAI SDK 兼容接口 | `embedding.py`/`llm_client.py` | 知道 base_url 指向 DashScope 即可 |
| Pinia/Vue Router | `stores/app.js`、`router/index.js` | 知道状态共享与懒加载路由 |
| logging 模块 | `core/logging.py` | 知道 getLogger(__name__) 与 handler |
| Vite 代理 | `vite.config.js` | 知道 `/api → 8000` 转发原理 |

### D. 暂时不学（当前项目没涉及 / 短期收益低）

| 知识点 | 为什么暂缓 |
|---|---|
| LangChain/LangGraph | 本项目刻意手写核心链路（这正是你的优势：面试能讲清内部机制）；框架等入门后两周速成 |
| Agent/Function Calling/工具调用 | 初级岗极少深问；先把 RAG 讲透 |
| Reranker/RRF/混合检索 | 属于项目"未来扩展"（PROJECT_DEEP_ANALYSIS 5.3），了解概念即可，别现在实现 |
| Docker/K8s/微服务 | 初级岗加分项但非必需，先保证单机部署熟练 |
| 异步编程 asyncio 深入 | 项目几乎全同步代码；知道 async/await 语法即可 |
| 前端工程化（TS/构建优化） | 后端岗考察很浅 |

---

## 推荐学习顺序（4 周计划）

```
第 1 周【打地基】
  A1 → A2 → A4
  材料：项目源码 + 每天一个文件精读
  检验标准：不看文档能说清 config.py 每个 property 的作用

第 2 周【Web 层】
  A3 → A5 → A6 → B5
  材料：core/exceptions.py → api/kbs.py → database.py → models/
  检验标准：能手写"创建知识库"这条最小链路（路由→服务→ORM）

第 3 周【RAG 链路】★ 最重要的两周
  A7 为主线，按这个顺序精读（从简到繁）：
    ① infra/parsers/ → cleaning.py        （纯函数，最容易）
    ② chunking.py                          （算法思维）
    ③ embedding.py                         （外部 API + 重试）
    ④ vector_store.py                      （存储封装）
    ⑤ process_document.py                  （编排 + 状态机）
    ⑥ retrieval.py → prompts.py → qa_service.py（问答链路）
  检验标准：能画出完整数据流图（不看文档），能回答
  "上传一个 PDF 后端发生了什么"（面试最高频问题）

第 4 周【并发与测试 + 模拟面试】
  B1 → B2 → B3 → B4；然后读 cleanup.py（A 级难度最高文件）
  用 INTERVIEW_QUESTION_BANK.md 自测，错题回源码找答案
  检验标准：cleanup.py 的 207 语义能讲 3 分钟
```

---

## 找不到入口？通用读码三板斧

1. **从 `main.py` 开始**：任何 FastAPI 项目先找 `create_app`/路由注册，本项目 `main.py` L46-59 五行 include_router 就是全项目地图
2. **顺着 URL 找**：知道 `/api/kbs/{id}/chat` → 全局搜 `"/{kb_id}/chat"` → 定位 `api/chat.py` L25 → 看它调用谁 → 逐层深入。路由层永远只有几行，真正的逻辑在 services/
3. **画调用树再读细节**：先只读函数签名和 docstring 画树，第二轮才读函数体。本项目 api→service→infra 三层，树的深度不会超过 4

## 每日练习建议（30-60 分钟）

1. 精读 1 个文件（按上面顺序），写 3 行笔记：这个文件解决什么问题 / 最关键函数 / 我原来不懂的一点
2. 每周用 INTERVIEW_QUESTION_BANK.md 自测 10 题
3. 改一个"练习分支"：例如给 chunking.py 加一种分隔符、给 embedding 加一次额外重试——在 git 分支上做，不动主线
