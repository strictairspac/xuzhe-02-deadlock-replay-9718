import os
import sys

# 测试不连接 docker 里的基础设施，先准备好 config.py 导入所需的环境变量。
# 仓储测试会把使用的 engine 替换成 SQLite 内存库，这里的数据库 URL 不会真正发起连接。
os.environ.setdefault("COMPOSE_PROJECT_NAME", "test-deadlock-replay")
os.environ.setdefault("JWT_SECRET", "test-only-signing-secret-at-least-32-characters")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")
os.environ.setdefault("DEMO_PASSWORD", "test-password-2026")
os.environ.setdefault("DB_DRIVER", "mysql+pymysql")
os.environ.setdefault("DB_USER", "scenario")
os.environ.setdefault("DB_PASSWORD", "test-password")
os.environ.setdefault("DB_NAME", "scenario")

# 让测试可以直接 import src.*，与容器内 WORKDIR=/app 行为一致。
BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND not in sys.path:
    sys.path.insert(0, BACKEND)
