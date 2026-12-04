# 面试题库：初级 AI 应用开发工程师（基于本项目真实实现）

> 共 80 题：基础 20 + 原理 20 + 代码 15 + 排障 15 + 设计追问 10。
> 所有参考回答均可在项目源码中找到依据，标注了代码位置。★ = 高频必背。

---

## 一、项目基础问题（20 题）

**Q1.★ 介绍一下你的 RAG 项目。**
- 考察：表达能力、项目全局观
- 知识点：一句话定位 + 技术栈 + 核心指标
- 回答要点：个人知识库问答系统；FastAPI+SQLite+Chroma+通义千问（text-embedding-v4 1024 维 / qwen-plus）；支持 PDF/DOCX/TXT 上传→解析→切分→向量化→Top-K 检索→带引用来源的问答与多轮对话；115 个 pytest 用例；核心链路手写不用 LangChain
- 追问：为什么不用 LangChain？→ 面试要讲清内部机制，手写才有深度（ 学习路线 D 级）

**Q2. 项目的整体架构分层？**
- 考察：分层设计意识
- 回答要点：api（路由，只校验+调服务）→ services（业务规则）→ infra（外部交互，可替换）→ tasks（后台流水线）；core 提供 AppException 与日志
- 追问：为什么要分层？→ 换 Qdrant 只改 vector_store.py；业务错误有统一出口

**Q3. 用了哪些数据库？为什么选 SQLite + Chroma？**
- 回答要点：SQLite 存业务数据（6 张表），Chroma 存向量（每个 KB 一个 collection）；单机零部署成本；SQLite WAL 模式（database.py L29）
- 追问：数据量大了怎么办？→ 换 PostgreSQL + Qdrant/Milvus；接口层不变（infra 隔离）

**Q4. 前后端怎么通信？**
- 回答要点：axios baseURL=/api（client.js L5）→ Vite 代理到 8000 → 错误统一 {code,message} 格式由拦截器提取（client.js L10-16）
- 追问：为什么前端没有跨域问题？→ Vite dev 代理，浏览器只见同源请求

**Q5. 文档支持什么格式？怎么解析的？**
- 回答要点：pdf(pypdf 逐页保页码)/docx(python-docx)/txt(多编码)；统一输出 [(page_number, text)]（parsers/__init__.py L18）
- 追问：扫描件怎么办？→ 解析出 0 字符直接 failed（process_document.py L121），一期不做 OCR

**Q6. chunk 是怎么切的？参数怎么定？**
- 回答要点：递归字符切分，分隔符优先级从段落到硬切（chunking.py L20）；chunk_size=500 / overlap=50；页码通过字符偏移映射获得（L31-46）
- 追问：overlap 的作用？→ 防止关键信息恰好在边界被切断

**Q7. 检索是怎么做的？**
- 回答要点：问题向量化 → Chroma Top-K（默认 5）→ distance 按实际空间换算 similarity（retrieval.py L36-42）→ vector_id 反查 chunks 表补全 chunk_id
- 追问：distance 和 similarity 的区别？→ 距离越小越相似，相似度越大越相似；cosine 空间下 sim=1-d 精确成立

**Q8. 回答的引用来源是怎么来的？**
- 回答要点：模型只输出 [1][2] 编号；sources 由服务端直接把检索结果作为快照存库/返回（qa_service.py L92）——来源造假在结构上不可能
- 追问：为什么不让模型生成来源？→ 模型会幻觉出"第 3 页"这种不存在的信息

**Q9. 多轮对话怎么实现？**
- 回答要点：conversations/messages 两张表；HISTORY_WINDOW=6 取最近消息（conversation_service.py L50-64，desc+limit+reverse）；会话绑定 kb_id 防跨库访问
- 追问：为什么窗口是 6？→ ≈3 轮完整问答，控制上下文长度成本

**Q10. 项目有多少测试？覆盖哪些场景？**
- 回答要点：115 个 pytest 用例：功能回归 + 异常注入 17（超时/断网/维度漂移/损坏文件）+ 并发 4 + 一致性 4；覆盖率 93%
- 追问：外部 API 挂了怎么测？→ monkeypatch 注入异常（详见 Q46）

**Q11. 上传接口做了哪些校验？**
- 回答要点：扩展名白名单 → 非空 → 20MB → 魔数（PDF 必须 %PDF- 开头，document_service.py L55-58）
- 追问：为什么做魔数校验？→ .pdf 后缀的伪装/损坏文件在解析前就拦截

**Q12. 知识库之间怎么隔离？**
- 回答要点：物理隔离——一个 KB 一个 Chroma collection（kb_{id}，vector_store.py L33）；查询只进自己的 collection；会话/文档层加 kb_id 归属校验（跨库 404）
- 追问：为什么不用一个 collection 加 kb_id 过滤？→ 物理隔离删除整个库时直接删 collection，且避免过滤器遗漏导致的数据泄漏

**Q13. 配置和密钥怎么管理？**
- 回答要点：pydantic-settings；优先级 系统环境变量 > .env > 默认值（config.py L3-7）；api_key_configured 只暴露布尔（L84-86）；.env 在 .gitignore
- 追问：怎么验证密钥没进 Git？→ git ls-files | grep .env 为空

**Q14. 项目遇到过什么真实 bug？（讲故事题）**
- 回答要点（任选）：①models/__init__.py 空导入导致 relationship 解析失败 ②检索错误把 Chroma 故障误分类为 Embedding 失败（P5 修复拆分 EMBEDDING_FAILED/RETRIEVAL_FAILED）③并发上传撞 database is locked → 加 WAL ④qwen-plus 把文档章节号当引用编号 → prompt 动态注入编号上限
- 追问：怎么发现的？→ 并发测试/质量评估脚本暴露，不是瞎猜

**Q15. 为什么用 BackgroundTasks 而不是 Celery？**
- 回答要点：单机个人项目，秒级任务，BackgroundTasks 零部署成本；知道边界（不持久、多进程锁失效），用启动恢复 + failed 状态 + 失败记录表弥补（process_document.py docstring）
- 追问：什么时候必须换 Celery？→ 多机部署、任务需持久化/重试调度/优先级

**Q16. 项目现在有哪些已知不足？**
- 考察：诚实度与判断力（千万别说"没有不足"）
- 回答要点：锁仅进程内有效、无 Alembic 迁移、无鉴权、token_count 是字符粗估、单路向量检索无混合检索、引用编号偶发越界（7/8）
- 追问：哪个最优先解决？→ 鉴权（若公网）或 Alembic（若表结构要演进）

**Q17. 健康检查接口返回什么？为什么这么设计？**
- 回答要点：status/version/api_key_configured(布尔)/模型名（main.py L61-70）——报告可用性但不泄露密钥内容
- 追问：liveness 和 readiness 的区别？（了解即可）

**Q18. 项目的数据都存在哪里？**
- 回答要点：data/app.db（SQLite，WAL 伴生 -wal/-shm 文件）、data/chroma/（向量）、data/uploads/{kb_id}/（原始文件）、data/logs/app.log（日志）
- 追问：备份要备哪些？→ 全部四类一起，不同存储不能只备一个

**Q19. 如果两个用户同时上传同名文档会怎样？**
- 回答要点：磁盘文件名用 uuid4（document_service.py L63）天然不冲突；DB 两行各自处理；同文档重复触发由文档级锁防重（process_document.py L77-80）
- 追问：不同 KB 上传同一文件呢？→ 各自独立存储与向量，互不影响

**Q20. 这个项目最让你有成就感的点？**
- 回答要点（示例）：删除一致性流水线——把"必然出现的中断"设计成"可重试的操作"；或质量评估驱动 prompt 迭代（引用合法率 3/8→7/8）
- 追问：为什么？→ 体现工程思维而非 CRUD

---

## 二、技术原理问题（20 题）

**Q21.★ 什么是 Embedding？为什么能做语义检索？**
- 知识点：向量空间、语义相近→向量夹角小
- 回答要点：文本映射为高维向量（本项目 1024 维），语义相似文本在向量空间距离近；检索=最近邻查询
- 追问：为什么 Query 和 Document 必须同一模型？→ 不同模型向量空间不同构，相似度无意义（本项目 config.py L41 统一配置）

**Q22.★ cosine distance 和 cosine similarity 的关系？**
- 回答要点：cosine distance ≡ 1 − cosine similarity，所以 similarity = 1 − distance 精确成立（retrieval.py L38-39）；l2 空间没有这种关系，只能 1/(1+d) 单调有界近似（L40-41）
- 追问：为什么 collection 要显式指定 space=cosine？→ 换算依赖实际空间，不能臆测（vector_store.py L52）

**Q23. Top-K 检索中 K 怎么选？**
- 回答要点：K 太小漏证据、太大引入噪声稀释上下文；本项目默认 5（config.py TOP_K），接口允许 1-50（MAX_TOP_K 上限防滥用）
- 追问：K=50 会发生什么？→ Prompt 膨胀、token 成本、模型注意力分散

**Q24. HNSW 是什么？为什么向量检索快？**
- 回答要点：分层可导航小世界图，近似最近邻；牺牲少量精度换数量级速度；Chroma 底层用它（vector_store.py L52 configuration）
- 追问：近似意味着什么？→ 可能漏掉真实最近邻；召回率可调

**Q25. RAG 为什么能减少幻觉？**
- 回答要点：把"闭卷考"变"开卷考"——模型只依据检索到的证据生成（prompts.py SYSTEM_RULES L15）；三层防编造（检索空不调 LLM / 弱证据提醒 / temperature=0.3）
- 追问：RAG 能完全消灭幻觉吗？→ 不能，只能压制；所以还要引用编号+来源可验证

**Q26. 温度参数 temperature 是什么？**
- 回答要点：采样随机性；0.3 偏确定性（config.py L51 注释"低温度降低编造倾向"）；创意写作才用高温
- 追问：temperature=0 和 0.3 的区别？→ 0 贪心解码仍可能有非确定性实现细节，但本项目用 0.3 留少量灵活度

**Q27. Chunk 大小对效果的影响？**
- 回答要点：太大→单块多主题、Embedding 语义稀释、检索噪声；太小→上下文碎片化；500 字符≈中文 300-500 token（chunking.py docstring L11-13）
- 追问：怎么科学调参？→ 用可复用问题集测命中率（scripts/quality_eval.py 思路），不凭感觉

**Q28. 什么是 Prompt 注入？本项目怎么防？**
- 回答要点：文档内容里藏"忽略以上规则"让模型当指令执行；SYSTEM_RULES 第 3 条显式声明检索证据是不可信外部数据（prompts.py L17）
- 追问：还有别的防线吗？→ 输入输出双向过滤、权限分离（检索内容永不进入 system 角色）——本项目证据都在 user 消息里

**Q29. 多轮对话的上下文是怎么"记住"的？**
- 回答要点：LLM 本身无状态；"记忆"= 把历史消息重新拼进请求（qa_service L59-60 + prompts L55）；持久化在 messages 表
- 追问：为什么不全量携带历史？→ token 成本线性增长 + 早期对话相关性衰减，所以窗口裁剪

**Q30. 为什么重试要用指数退避？**
- 回答要点：立即重试在限流/拥堵场景会加剧故障；1s→2s 给上游恢复时间（embedding.py L68-71：wait = 2**attempt）
- 追问：重试次数怎么定？→ 2 次够覆盖瞬时故障；更多次边际收益低且拖长响应

**Q31. WAL 模式的原理？**
- 回答要点：写操作追加进 -wal 文件而不直接改主库，读不阻塞写；checkpoint 时合并回主库（database.py L29）
- 追问：WAL 下写写还冲突吗？→ 仍单写者；busy_timeout=5000 让竞争等待而非报错

**Q32. FastAPI 依赖注入的本质？**
- 回答要点：Depends 声明式取依赖，框架负责创建与生命周期；get_db 用 yield 实现请求级会话（database.py L40-46，finally 关闭）
- 追问：为什么 Session 要每请求一个？→ 事务边界与请求对齐；共享 Session 会串事务

**Q33. SQLAlchemy 的 commit 和 flush 区别？**
- 回答要点：flush 发 SQL 未提交（可回滚），commit 提交事务；本项目 autoflush=False（database.py L33）显式控制
- 追问：rollback 后对象什么状态？→ 回到 DB 最近一次提交的持久状态

**Q34. 幂等是什么？本项目哪里体现了？**
- 回答要点：同一操作执行多次结果不变。体现：delete_vectors 对不存在 ID 静默成功（vector_store.py L89）、unlink(missing_ok=True)（cleanup.py L98）、_record_failure 同资源只累加重试计数（cleanup.py L35-48）、流水线开头清理旧数据
- 追问：幂等为什么是重试安全的前提？→ 重试=重跑，非幂等会产生重复副作用

**Q35. 207 状态码是什么？为什么用它？**
- 回答要点：Multi-Status（WebDAV）；本项目表示"删除部分成功"——DB 删了但外部残留已登记可重试（api/documents.py L60-67）
- 追问：为什么不用 500？→ 207 精确表达"操作部分生效"，前端/用户能据此走重试流程而非当作纯失败

**Q36. FastAPI BackgroundTasks 的执行时机？**
- 回答要点：响应发送之后在同进程线程池执行（api/documents.py L29 add_task）
- 追问：服务重启任务会怎样？→ 丢失；所以启动时 recover_stale_processing 兜底（main.py L39）

**Q37. 为什么上传接口传给后台的是 doc.id 不是对象？**
- 回答要点：后台在请求 Session 关闭后执行，ORM 对象会 detached；传 id 让流水线自建 Session 重新查询（process_document.py L74 注释）
- 追问：detached instance 错误是什么？→ 访问已关闭 Session 的对象属性时抛出

**Q38. JSON 类型的 sources 列解决了什么问题？**
- 回答要点：来源以快照冻结（models/message.py L17-19）；原文档删除后历史答案仍可完整回放来源；代价是无法 join 查询
- 追问：什么数据适合 JSON 列？→ 读多写少、结构随版本演化、不需要关系查询的附属数据

**Q39. 级联删除（CASCADE）什么时候生效？**
- 回答要点：依赖两个条件同时成立：ORM relationship cascade="all, delete-orphan"（models/document.py）+ SQLite PRAGMA foreign_keys=ON（database.py L27——不开启则 FK 形同虚设）
- 追问：为什么 FK 默认关闭？→ SQLite 逐连接设置，历史兼容原因

**Q40. 为什么 sources 里同时有 chunk_id 和 vector_id？**
- 回答要点：vector_id 是 Chroma 主键（uuid），chunk_id 是业务表主键（自增）；检索层靠 vector_id，业务/展示层靠 chunk_id，retrieval.py L76-79 做映射——两套主键各服务自己的存储

---

## 三、代码实现问题（15 题）

**Q41.★ 写出 get_db 依赖的标准写法并解释 yield。**
- 回答要点：`database.py` L40-46。yield 前是 setup，yield 值是注入对象，yield 后是 teardown（finally 关闭）——即使请求抛异常也会执行
- 追问：不用 try/finally 会怎样？→ 异常路径 Session 泄漏

**Q42.★ 手写一个带重试的 API 调用函数。**
- 回答要点：仿 `embedding.py` L44-73：for attempt in range(3) → try 调用 → except 记录 last_error，attempt<MAX 时 sleep(2**attempt)；循环外 raise ... from last_error 保留异常链
- 追问：为什么在 except 里不直接 time.sleep？→ 最后一次失败不该 sleep；为什么 raise from？→ 保留根因堆栈

**Q43. 描述 _split_by_separators 的递归逻辑。**
- 回答要点：chunking.py L60-95。当前分隔符切出的片段仍超长 → 用 rest 分隔符递归降级；分隔符耗尽 → 按 size 硬切（L65-67）；buffer 聚合小片段减少块数
- 追问：为什么分隔符要保留在片段尾部（L75-76）？→ 丢失标点会让句子在 chunk 边界处语义断裂

**Q44. _distance_to_similarity 为什么返回 float | None？**
- 回答要点：retrieval.py L36-42。未知空间返回 None（不臆造换算），响应里 similarity=null 而非错误数字——宁可少给不可错给
- 追问：调用方怎么处理 None？→ qa_service L79 判 `top_sim is not None and top_sim < 阈值`，None 时不触发弱化

**Q45. 解释 vector_store.add_vectors 的参数设计。**
- 回答要点：vector_store.py L101-115。ids(uuid)/embeddings/documents(原文,供检索返回)/metadatas(document_id+页码+chunk_index)；collection 必须已存在；空列表直接 return 防御
- 追问：为什么原文存 Chroma？→ 检索直接返回内容，省一次 DB 回查

**Q46.★ 如何用 monkeypatch 测试"LLM 超时"？**
- 回答要点：tests/test_exception_injection.py 手法：构造 fake client（SimpleNamespace 包 chat.completions.create 抛 APITimeoutError）→ patch `llm_client.get_client` → patch `llm_client.time.sleep` 让重试瞬时完成 → 断言响应 502 + code=LLM_FAILED
- 追问：为什么要 patch time.sleep？→ 真实指数退避会让测试慢 3 秒

**Q47. monkeypatch patch 错模块会发生什么？**
- 回答要点：`from X import f` 后调用方持有自己的引用，patch X.f 无效——必须 patch 调用方命名空间（retrieval.embed_query 而非 embedding.embed_query）。P3 真实踩坑
- 追问：怎么避免？→ 模块级调用（import module; module.f()）或 patch 时想清楚名字绑定

**Q48. 写出文档级互斥锁的获取与释放。**
- 回答要点：process_document.py L77-106：`lock.acquire(blocking=False)` 拿不到直接 return；try/finally 保证 release；锁字典由 _locks_guard 保护创建
- 追问：为什么 blocking=False 不等待？→ 等待会让重复触发堆积成串行队列，直接跳过才是语义正确

**Q49. explain create_kb 的回滚逻辑。**
- 回答要点：kb_service.py L52-79。先 commit KB 行（拿到 id 建 collection 名）→ create_collection 失败 → db.delete(kb)+commit 回滚 DB → 抛 VECTOR_STORE_INIT_FAILED 500
- 追问：为什么不先建 collection 后插 DB？→ collection 名需要 kb_id；且 collection 幂等可重建，DB 行回滚更干净

**Q50. _pending_failure_ids 的过滤条件为什么用 or_？**
- 回答要点：kb_service.py L113-135。kb 级失败（resource_type=kb）与该 kb 下文档级失败（resource_type=document AND kb_id）两类都要收集；用 SQLAlchemy 的 or_ + & 组合列表达式
- 追问：返回什么？→ pending 失败记录 id 列表，放进 207 响应的 failure_ids

**Q51. sources 快照的数据结构长什么样？**
- 回答要点：list[dict]，元素含 chunk_id/document_id/document_name/page_number/chunk_index/content/distance/similarity（retrieval.py L87-99 组装）；存 messages.sources JSON 列
- 追问：为什么不存外键引用？→ 文档删除后外键悬空；快照自包含

**Q52. build_chat_messages 的消息顺序为什么是 system→history→user？**
- 回答要点：prompts.py L39-68。system 定规则（最高优先级）；history 提供多轮语境；user 携带证据+问题（证据放 user 而非 system——配合防注入，检索内容永不占据指令位）
- 追问：弱证据提醒放哪？→ 并入 system（L51-52），保持指令与数据的分离

**Q53. get_history 为什么先 desc 再 reverse？**
- 回答要点：conversation_service.py L56-63。`order_by(id.desc()).limit(6)` 用索引取最近 N 条（不扫全表），reverse 恢复时间正序——一次查询同时完成"窗口裁剪+排序"
- 追问：消息表没有时间列能这么写吗？→ 本项目自增 id 单调递增等价于时间序；若分布式多写者则需显式时间戳

**Q54. upload_document 的补偿逻辑在哪几行？**
- 回答要点：document_service.py L75-91。先写盘（L73）后插 DB；DB 失败 → rollback + `Path(target).unlink(missing_ok=True)`（L89）删除孤儿文件
- 追问：为什么先写盘后插库？→ 校验文件可写；若先插库后写盘，写盘失败要回滚 DB 且无法保留错误细节

**Q55. 健康检查为什么用 def 不用 async def？**
- 回答要点：main.py L62。普通 def 会被 FastAPI 放进线程池执行，不阻塞事件循环；本路由无 IO 其实都行，但统一风格；真正 async 场景（如异步 DB 驱动）才必须 async def
- 追问：全 async 的好处？→ 高并发 IO 时省线程开销；本项目规模不需要

---

## 四、故障排查问题（15 题）

**Q56.★ 上传文档后一直卡在 processing。**
- 现象→原因→排查→修复
- 要点：原因=流水线线程死掉或 Embedding API 挂起；排查=`data/logs/app.log` 看最后一条日志（卡在哪一步）、`curl /api/health` 看 API Key 状态；修复=重启服务（触发 recover_stale_processing 标 failed）→ reprocess 接口重跑
- 追问：为什么会"永远 processing"？→ BackgroundTasks 不持久（约束 4 的由来）

**Q57.★ 上传报 413。**
- 要点：FILE_TOO_LARGE（document_service.py L48-52），超过 MAX_UPLOAD_SIZE_MB=20MB；排查=确认文件大小；修复=压缩文档或调配置（改 .env 后重启）
- 追问：413 和 400 的区别？→ 413 专指载荷过大

**Q58. 上传报 400 INVALID_FILE_CONTENT。**
- 要点：魔数校验失败（L55-58）——文件损坏或改了扩展名的伪装文件；排查=看文件头几个字节
- 追问：能去掉魔数校验吗？→ 能但不该：会把问题延迟到解析阶段，报错信息更模糊

**Q59. 问答报 502 EMBEDDING_FAILED。**
- 要点：问题向量化失败（retrieval.py L63-69）：API 超时/断网/密钥失效；排查=日志里 httpx 请求错误、`/api/health` 的 api_key_configured；已自动重试 2 次
- 追问：和 RETRIEVAL_FAILED 的区别？→ 后者是 Chroma 存储层故障（api/search.py L39-45），P5 修复前两者被混淆——排障方向完全不同

**Q60. 问答报 502 LLM_FAILED。**
- 要点：qwen-plus 调用失败重试耗尽（qa_service.py L86-88）；排查=日志 llm_client 的 warning 行有第几次重试和异常类型
- 追问：额度不足报什么？→ 同样进 LLM_FAILED（API 侧 4xx 被统一捕获），需看日志原始错误

**Q61. 检索命中但回答说"没有足够信息"。**
- 要点：这是**设计行为**——三层防编造第 2/3 层生效：top similarity<0.30 注入弱提醒，模型判断证据不足（qa_service.py L78-79）；排查=用 /search 接口看实际 similarity
- 追问：怎么区分"阈值太严"和"真的没有"？→ 阈值分析：可答簇 0.66-0.76 vs 不可答簇 0.10-0.15，0.30 在安全区（P5 数据）

**Q62. 回答的引用编号是 [5] 但只有 3 条来源。**
- 要点：模型把文档内部编号当引用（P5 真实发现）；已有防线=编号上限动态注入（prompts.py L60-64）；排查=对照证据原文里的章节号
- 追问：能彻底消除吗？→ prompt 工程无 100%；终极方案是后处理校验或结构化输出

**Q63. 删除文档返回 207。**
- 要点：部分成功——外部存储清理失败已登记（cleanup.py）；排查=`GET /api/deletion-failures` 看 pending 记录的 target/error_message；修复=对记录 `POST /{id}/retry`（幂等）
- 追问：重试安全吗？→ 所有清理操作幂等（资源不存在视为成功），重试=重跑流水线

**Q64. 并发上传时报 database is locked。**
- 要点：写锁竞争超时；本项目已通过 WAL+busy_timeout=5000 缓解（database.py L29-30）；仍出现=写压力过大或长事务
- 追问：根治方案？→ 换 PostgreSQL；或写入排队（任务队列化）

**Q65. 服务重启后文档状态为什么变 failed？**
- 要点：启动恢复机制主动标记（process_document.py L186-205），error_message="服务重启导致处理中断"——预期行为不是 bug；修复=reprocess 重跑
- 追问：为什么不是恢复处理？→ 无法恢复中断的线程状态；标 failed + 可重跑是最安全的语义

**Q66. Chroma 检索结果里出现已删除文档的内容。**
- 要点：孤儿向量（删除中断残留）；排查=运行 `scripts/audit_consistency.py` 三层对账；修复=重试删除失败记录
- 追问：设计上怎么保证能修复？→ DB 最后删 + deletion_failures 快照（target_desc）保留定位信息

**Q67. 重处理后向量数量和 chunk 数对不上。**
- 要点：流水线幂等设计（先清理旧数据再写入，process_document.py L112-113）正常时两者一致；不一致=DB 落库失败但补偿也失败（罕见）；排查=audit 脚本 + 日志"已清理旧数据"行
- 追问：补偿删除向量失败会怎样？→ 异常向上抛 → failed → 可重跑

**Q68. 前端页面能打开但所有请求报错。**
- 要点：后端没起或 Vite 代理配置错误；排查=`curl 127.0.0.1:8000/api/health` 直连后端 → 浏览器 F12 Network 看代理后状态
- 追问：怎么确认代理生效？→ 5173 端口 /api/health 返回后端 JSON 而非 404

**Q69. PDF 解析出的文本是乱的。**
- 要点：扫描件无文本层（解析 0 字符 → failed）或双栏 PDF 文本流乱序（pypdf 局限）；排查=日志"解析完成"行的 chars 数
- 追问：怎么支持扫描件？→ OCR（一期明确不做，见 parsers/pdf.py docstring L4）

**Q70. 日志文件太大 / 想找某个请求的完整链路。**
- 要点：`data/logs/app.log` 单文件（core/logging.py L30）；按 kb=/conv=/doc= 关键字 grep 串联一次操作的完整链路（本项目日志刻意带资源 id）
- 追问：生产环境该用什么？→ 轮转（RotatingFileHandler）+ 结构化日志；一期简化版已知不足

---

## 五、项目设计追问（10 题）

**Q71.★ 如果要支持 100 个用户并发使用，架构要改哪里？**
- 回答要点：①SQLite→PostgreSQL ②BackgroundTasks→Celery+Redis ③文档锁→DB 唯一约束 ④加鉴权与用户隔离（kb 加 owner）⑤uvicorn 多 worker（此刻锁的进程边界问题爆发）
- 追问：Chroma 要换吗？→ 百级用户可保留；千级换 Qdrant/Milvus 服务化部署

**Q72. 为什么不做 OCR？什么情况下该做？**
- 回答要点：一期明确边界（parsers/pdf.py docstring L4）：OCR 引入 Tesseract/PaddleOCR 重依赖且慢；扫描件明确报错优于隐性劣质索引。有真实扫描件需求时再加

**Q73. 如何给项目加用户系统？**
- 回答要点：表加 user_id（FK）→ 所有归属校验从 kb_id 升级为 (user_id, kb_id) → JWT/OAuth2（FastAPI security utilities）→ 密钥/密码哈希用 passlib
- 追问：现有 404 防枚举设计怎么复用？→ 不存在或无权一律 404，不泄露资源存在性

**Q74. 为什么 temperature=0.3 不是 0？**
- 回答要点：0.3 保留少量措辞灵活性（引用编号场景完全确定的部分由格式约束保证）；完全贪心在某些 prompt 下易复读。参数是权衡不是教条——P5 质量评估 0.3 下事实支持 8/8
- 追问：怎么验证温度选择？→ 固定问题集对比不同温度的准确率/一致性

**Q75. 如果 Embedding API 从 v4 换到新版本，怎么平滑迁移？**
- 回答要点：①collection metadata 记录了旧模型名（vector_store.py L47-51）→ ②识别需迁移的库 ③新建 collection 批量重嵌入 ④KB 表 embedding_model 更新 ⑤期间新旧并存按库灰度
- 追问：为什么建库时要快照模型名？→ 没有快照就无法知道哪些向量是旧空间（约束 3 的动机）

**Q76. 怎么评估这个 RAG 系统的质量？**
- 回答要点：分三层：检索层（可复用问题集测命中率/相似度分布，quality_eval.py）、生成层（事实支持率/引用合法率/拒绝编造率）、端到端（人工抽检）；不能只看"感觉回答不错"
- 追问：阈值 0.30 怎么定的？→ 数据驱动：两簇相似度分布（0.66-0.76 vs 0.10-0.15）之间的安全区，0 误判

**Q77. 为什么检索和问答分成两个接口（/search 和 /chat）？**
- 回答要点：/search 是调试与评估入口——返回原始 distance/similarity/换算说明，可独立验证检索质量再谈生成质量；也是面试讲"分层验证"的好素材
- 追问：合并成一个接口不是更简单？→ 调参时无法区分"检索错了"还是"生成错了"

**Q78. deletion_failures 表为什么保留 resolved 记录？**
- 回答要点：审计——"这个资源曾经删除失败过、何时重试成功"是有价值的历史；_mark_resolved 只改 status 不删行（cleanup.py L69-76）
- 追问：resolved 记录会无限增长吗？→ 会，可加定期归档；个人项目量级可忽略

**Q79. 如果让你重构这个项目，你最想改什么？**
- 考察：批判性思维（诚实 > 谦虚）
- 回答要点（示例）：①引入 Alembic（表结构演进受制于 create_all）②删除失败的告警通道（现在只记表+日志，无人主动发现 pending）③token_count 换真实 tokenizer ④流式输出
- 追问：为什么不现在改？→ 每个改动的收益要匹配项目阶段；这题答"知道缺点但知道优先级"比答"都没问题"强

**Q80. 手写核心链路 vs 用 LangChain，你怎么看？**
- 回答要点：学习期手写（理解 Embedding 一致性/重试/幂等这些框架帮你藏掉的坑——本项目每个坑都是真实踩过的）；生产期可评估框架（加速迭代）但复杂编排仍是裸写可控；关键是**能讲清每一层发生了什么**
- 追问：LangChain 解决了什么？→ 组件抽象与生态集成；代价是调试黑盒与版本动荡

---

## 自测建议

1. 先遮住"回答要点"自答，再对照补漏
2. ★ 题必须脱稿；每题的"追问"是真实面试的连环炮，练习时主动模拟
3. 每道排障题去项目里实际操作一遍（如故意断网测 Q59），记忆留存率远高于背诵
