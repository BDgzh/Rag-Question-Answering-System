# Windows 从零部署指南

## 一、前置条件

| 软件 | 版本要求 | 检查命令 |
|---|---|---|
| Python | ≥ 3.11（推荐 3.12/3.13） | `python --version` |
| Node.js | ≥ 18 | `node --version` |
| npm | 随 Node | `npm --version` |
| 通义千问 API Key | 有效 | 在[阿里云百炼控制台](https://bailian.console.aliyun.com/)获取 |

## 二、获取代码

```powershell
git clone <仓库地址> D:\work\rag-kb
cd D:\work\rag-kb
```

## 三、配置 API Key（敏感操作，密钥绝不入 Git）

推荐方式——**系统环境变量**（PowerShell，永久生效需重开终端）：

```powershell
[Environment]::SetEnvironmentVariable("DASHSCOPE_API_KEY", "<你的Key>", "User")
```

密钥读取优先级：系统环境变量 > `backend/.env` > 默认空。
`.env` 已被 `.gitignore` 排除；仅在系统变量不可用时才填写 `backend/.env`。

## 四、部署后端

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt -i https://mirrors.aliyun.com/pypi/simple/
```

> chromadb 依赖包体积较大，国内网络建议使用阿里云镜像（官方源可能 403/超时）。

复制环境变量模板（所有非敏感项已配好默认值）：

```powershell
Copy-Item .env.example .env
```

## 五、部署前端

```powershell
cd ..\frontend
npm install
```

## 六、启动

后端（窗口 1）：

```powershell
cd backend
.\.venv\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

前端（窗口 2）：

```powershell
cd frontend
npm run dev
```

浏览器访问 **http://localhost:5173**（Vite 已把 `/api` 代理到 8000，无需跨域配置）。

## 七、验证部署

```powershell
curl http://127.0.0.1:8000/api/health
# 期望返回 {"status":"ok", ...,"api_key_configured":true}
```

在前端创建知识库 → 上传一个 TXT → 状态变 ready → 进入问答页提问。

## 八、停止服务

- 后端：在运行窗口按 `Ctrl+C`（或 `taskkill /F /PID <进程号>`）。
- 前端：`Ctrl+C`。
- 数据安全：SQLite/Chroma/上传文件都在 `data/` 目录，停止服务不会丢数据。
  重启后遗留的 processing 文档会被自动标记 failed（启动恢复），可在前端点"重新处理"。

## 九、常用命令汇总

```powershell
# 后端测试（115 个用例，独立临时数据目录，不污染真实 data/）
cd backend
.\.venv\Scripts\python -m pytest tests\ -v

# 性能测试（真实 API，产出 docs/perf_results.json）
.\.venv\Scripts\python scripts\perf_test.py

# RAG 质量评估（真实 API，产出 docs/quality_results.json）
.\.venv\Scripts\python scripts\quality_eval.py

# 删除一致性演示（需后端已启动）
.\.venv\Scripts\python scripts\demo_deletion_consistency.py

# 跨存储孤儿数据审计（对真实 data/ 只读检查）
.\.venv\Scripts\python scripts\audit_consistency.py
```

## 十、常见问题排查（FAQ）

| 现象 | 原因 | 处理 |
|---|---|---|
| `/api/health` 返回 `api_key_configured: false` | 系统环境变量与 .env 都未配置 Key | 按"三"配置后**重启后端**（配置在启动时读取） |
| Embedding/问答报 502 `EMBEDDING_FAILED`/`LLM_FAILED` | Key 无效/欠费、断网、DashScope 超时 | 检查 Key 余额与网络；查看 `data/logs/` 中错误详情 |
| 上传报 413 | 单文件超过 20MB | 调大 `backend/.env` 的 `MAX_UPLOAD_SIZE_MB` 或拆分文件 |
| 上传报 400 `UNSUPPORTED_FILE_TYPE` | 仅支持 pdf/txt/docx | 转换格式后重传 |
| 文档卡在 failed，提示"无有效文本" | 扫描版 PDF 无文本层 | 用 OCR 工具转换后重传（本项目不做 OCR） |
| 端口 8000 被占用 | 残留旧进程 | `netstat -ano | findstr :8000` 找 PID → `taskkill /F /PID <pid>` |
| pip 安装 403/超时 | 镜像/网络问题 | 换 `-i https://mirrors.aliyun.com/pypi/simple/`（官方清华源在本项目实测会 403） |
| 并发上传偶发 `database is locked` | 旧版本未开 WAL | 本项目已在 `database.py` 开启 WAL+busy_timeout，确认代码为最新版本 |
| 重启后前端文档一直 processing | 上次进程被强杀中断 | 启动恢复会自动标记 failed；点"重新处理"即可 |
| 删除接口返回 207 | 部分存储清理失败（文件被占用等） | 前端"设置"页查看失败记录 → 点"重试"；关闭占用文件的程序（如杀毒软件扫描）后重试 |
| Chroma 报 collection 损坏 | 进程中途被强杀写坏索引 | 备份后删除 `data/chroma`，在界面上对每个文档点"重新处理"重建索引（DB 记录保留） |
| 前端页面空白/接口 404 | Vite 代理未生效或后端未启动 | 确认后端已启动、访问的是 5173 而非直接打开 dist 文件 |

## 十一、环境变量说明（backend/.env 或系统环境变量）

| 变量 | 默认值 | 说明 |
|---|---|---|
| `DASHSCOPE_API_KEY` | 空 | **敏感**。模型 API 密钥，优先用系统环境变量 |
| `DASHSCOPE_BASE_URL` | DashScope 兼容地址 | 非敏感 |
| `LLM_MODEL` | `qwen-plus` | 对话模型 |
| `EMBEDDING_MODEL` | `text-embedding-v4` | 向量模型（更换后必须重建全部向量） |
| `EMBEDDING_DIM` | `1024` | 必须与模型输出一致，强校验 |
| `HOST` / `PORT` | 127.0.0.1 / 8000 | 后端监听 |
| `LOG_LEVEL` | INFO | 日志级别 |
| `CHUNK_SIZE` / `CHUNK_OVERLAP` | 500 / 50 | 切分参数（修改后需重处理已有文档） |
| `TOP_K` / `MAX_TOP_K` | 5 / 50 | 检索返回条数 / 接口允许上限 |
| `HISTORY_WINDOW` | 6 | 多轮对话历史消息条数 |
| `LLM_TEMPERATURE` | 0.3 | 低温度降低编造倾向 |
| `EVIDENCE_MIN_SIMILARITY` | 0.30 | 弱证据提醒阈值（P5 数据验证：维持合理） |
| `MAX_UPLOAD_SIZE_MB` | 20 | 单文件上限 |
| `DATA_DIR` | 项目根 data/ | 全部运行时数据的根目录 |
