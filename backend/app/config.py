"""统一配置管理（模块 13）。

所有配置的唯一出口。加载优先级（pydantic-settings 默认行为，满足约束 1）：
    系统环境变量 > .env 文件 > 代码默认值

因此系统环境变量 DASHSCOPE_API_KEY 永远优先于项目 .env 文件中的同名变量，
系统密钥不会被复制进项目文件。
"""
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/ 目录绝对路径（所有相对路径都基于它解析，避免受启动目录影响）
BASE_DIR = Path(__file__).resolve().parent.parent
# 项目根目录 D:/work/rag-kb/
PROJECT_ROOT = BASE_DIR.parent


class Settings(BaseSettings):
    """应用配置对象。字段名即环境变量名（不区分大小写）。"""

    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ---- 应用 ----
    APP_NAME: str = "RAG Knowledge Base"
    APP_VERSION: str = "0.1.0"
    HOST: str = "127.0.0.1"
    PORT: int = 8000
    LOG_LEVEL: str = "INFO"

    # ---- 模型 API ----
    # 密钥：默认空。真实值来自系统环境变量或 .env，绝不硬编码。
    DASHSCOPE_API_KEY: str = ""
    DASHSCOPE_BASE_URL: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    LLM_MODEL: str = "qwen-plus"
    # 约束 3：Embedding 模型与维度必须显式记录，文档与问题共用同一配置
    EMBEDDING_MODEL: str = "text-embedding-v4"
    EMBEDDING_DIM: int = 1024

    # ---- RAG 参数 ----
    CHUNK_SIZE: int = 500
    CHUNK_OVERLAP: int = 50
    TOP_K: int = 5
    MAX_TOP_K: int = 50  # 检索接口允许的最大 Top-K
    # 问答（P4）
    HISTORY_WINDOW: int = 6          # 送入 Prompt 的最近历史消息条数（≈3 轮）
    LLM_TEMPERATURE: float = 0.3     # 低温度降低编造倾向
    EVIDENCE_MIN_SIMILARITY: float = 0.30  # top similarity 低于此值时注入"证据较弱"提醒

    # ---- 上传限制 ----
    MAX_UPLOAD_SIZE_MB: int = 20
    ALLOWED_EXTENSIONS: str = "pdf,txt,docx"

    # ---- 数据目录 ----
    DATA_DIR: Path = PROJECT_ROOT / "data"

    @property
    def uploads_dir(self) -> Path:
        return self.DATA_DIR / "uploads"

    @property
    def chroma_dir(self) -> Path:
        return self.DATA_DIR / "chroma"

    @property
    def database_url(self) -> str:
        """SQLite 连接串（绝对路径，避免受启动工作目录影响）。"""
        return f"sqlite:///{(self.DATA_DIR / 'app.db').as_posix()}"

    @property
    def logs_dir(self) -> Path:
        return self.DATA_DIR / "logs"

    @property
    def allowed_extensions(self) -> set[str]:
        """允许上传的扩展名集合（小写）。"""
        return {e.strip().lower() for e in self.ALLOWED_EXTENSIONS.split(",") if e.strip()}

    @property
    def api_key_configured(self) -> bool:
        """密钥是否已配置（只报告布尔状态，任何地方都不得输出密钥内容）。"""
        return bool(self.DASHSCOPE_API_KEY.strip())


# 全局单例：各模块统一从这里读取配置
settings = Settings()

# P0 阶段确保运行时数据目录存在
settings.DATA_DIR.mkdir(parents=True, exist_ok=True)
settings.uploads_dir.mkdir(parents=True, exist_ok=True)
settings.chroma_dir.mkdir(parents=True, exist_ok=True)
settings.logs_dir.mkdir(parents=True, exist_ok=True)
