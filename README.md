# 幕字后期·字幕母版死锁复盘

基础设施 / 数据库 · 等待图强连通分量与死锁牺牲者选择 · 小型纯后端服务

幕字后期 11 人交付组要在发片前生成多语种字幕母版。渲染任务分别锁定字体缓存、安全框模板与字幕轨；生产值班员从锁快照定位互等，选回滚代价较小的任务，向排片组交付重试顺序。过去从日志逐行拼接，常把无环连锁等待当死锁、漏看共享锁升级，还误撤即将交付的高优先级母版。

## 模块

1. 字幕事务快照
2. 母版锁队列
3. 死锁解环复盘
4. 回滚与重试交接

## 核心机制

按共享锁、独占锁与请求排队次序建立等待图，用 Tarjan 强连通分量定位环。优先回滚保护级较低、已完成渲染帧较少、启动较晚的任务，每次撤销后重建等待图。

### 可中断续跑的复盘动作日志

重放被拆成一个个确定的动作（授锁 `grant`、回滚 `rollback`），逐个先落库再应用：

- 每个动作按已确认动作数获得连续序号 `seq`，写入 `run_actions` 表，主键 `(run_id, seq)`。
- 复盘在任意动作后中断，接手方读回已确认动作、在内存重建锁状态后，从下一个动作续跑，无需等待租约超时的执行者退出。
- 升级尚未完成的事务仍持有原共享锁（自己的 S 不阻挡自己的 S→X 升级）；待授锁请求按 `(waiting_since_ms, transaction)` 保留原队列次序。
- 动作决策是纯函数，同一份锁状态永远得到同一动作。两个执行者并发续跑时，同一序号的后到写入被 `WHERE NOT EXISTS` 守卫与主键约束丢弃，不会重复记录授锁或回滚，已读到的动作和顺序也不会改变。
- `GET /api/runs/{id}` 在复盘结束前即可读到 `confirmed_actions`；成功后导出的证据里带完整、有序的 `actions`，并以权威动作日志重建最终结果。

有界的字幕调度快照重放，保留已获的锁；不读取生产锁表，不模拟 InnoDB 的间隙锁或恢复进度。

## 启动

```bash
cp .env.example .env
docker compose up --build -d --wait
docker compose exec -T backend python -m scripts.seed_demo
```

API 网关 `http://127.0.0.1:18471`。直接后端端口为 `19471`，数据库端口为 `17971`。
查看 `/health`、`/api/profile` 和 `/openapi.json`。各端口默认仅监听本地回环地址。

| 服务 | 职责 |
|---|---|
| gateway | NGINX API 反向代理 |
| backend | Python 3.11、FastAPI、Pydantic、SQLAlchemy |
| worker | SQL 持久队列、业务执行和运行证据 |
| db | MySQL 8.0 / 输入、任务、证据和审计 |
| redis | Worker 心跳与依赖健康 |

## 演示权限

三个账户共用本地演示密码 `Xuzhe-lab-2026`。关闭 `SEED_DEMO` 后启动时跳过演示种子。
如需接入其他客户端，使用实际配置覆盖示例签名密钥及数据库口令。

| 账户 | 能力 |
|---|---|
| `viewer@demo.local` | 读取输入、任务和下载已完成证据 |
| `operator@demo.local` | 读取并提交输入和执行任务 |
| `admin@demo.local` | 以上权限及读取审计记录 |

## 业务交班剧本

1. 访问 `http://127.0.0.1:18471/health`，确认数据库与 worker 就绪。
2. POST `/api/auth/login` 取得操作员 JWT。随后的鉴权请求使用 `Authorization: Bearer <access_token>`。
3. GET `/api/batches` 获取交班样本 ID，再 GET `/api/batches/{id}` 读取输入和校验和。
4. POST `/api/batches` 保存这次交班快照，请求示例如下。
5. POST `/api/runs` 携带 `{"input_id":"<新批次 ID>"}` 创建后台执行。
6. GET `/api/runs/{id}` 直到状态为 `succeeded`，检查证据。
7. GET `/api/runs/{id}/export` 下载 JSON。管理员可以从 `/api/audit` 查到创建、排队和完成记录。

```json
{
  "label": "交班验证",
  "data": {
    "renders": [
      {
        "transaction": "ZH-MASTER",
        "started_ms": 120,
        "protected_priority": 5,
        "rendered_frames": 280
      },
      {
        "transaction": "EN-TRAILER",
        "started_ms": 140,
        "protected_priority": 1,
        "rendered_frames": 35
      },
      {
        "transaction": "QC-READ",
        "started_ms": 165,
        "protected_priority": 4,
        "rendered_frames": 0
      },
      {
        "transaction": "FR-PATCH",
        "started_ms": 180,
        "protected_priority": 3,
        "rendered_frames": 5
      }
    ],
    "holdings": [
      {
        "transaction": "ZH-MASTER",
        "resource": "FONT-CJK",
        "mode": "S"
      },
      {
        "transaction": "ZH-MASTER",
        "resource": "TITLE-SAFE",
        "mode": "S"
      },
      {
        "transaction": "EN-TRAILER",
        "resource": "FONT-CJK",
        "mode": "S"
      },
      {
        "transaction": "EN-TRAILER",
        "resource": "TRACK-51",
        "mode": "X"
      },
      {
        "transaction": "QC-READ",
        "resource": "TITLE-SAFE",
        "mode": "S"
      }
    ],
    "requests": [
      {
        "transaction": "ZH-MASTER",
        "resource": "FONT-CJK",
        "mode": "X",
        "waiting_since_ms": 245
      },
      {
        "transaction": "EN-TRAILER",
        "resource": "TITLE-SAFE",
        "mode": "X",
        "waiting_since_ms": 250
      },
      {
        "transaction": "QC-READ",
        "resource": "TRACK-51",
        "mode": "S",
        "waiting_since_ms": 260
      },
      {
        "transaction": "FR-PATCH",
        "resource": "FONT-CJK",
        "mode": "S",
        "waiting_since_ms": 275
      }
    ]
  }
}
```

## 目录与配置

- `backend/src/domain/` 包含业务规格、输入、样本和机制实现；`engine.py` 提供纯决策 `next_action`、动作应用 `apply_action` 与可续跑的 `replay(payload, confirmed)`。
- `backend/src/repositories/action_log.py` 负责动作日志的幂等追加与按序号读回；`services/execution.py` 实现读回已确认动作、断点续跑的执行循环。
- `backend/src/routes/`、`services/`、`repositories/` 对应接口、执行和存取。
- `backend/src/models.py` 定义用户、批次、任务、运行证据、复盘动作与审计表。
- `backend/src/constants.py` 和 OpenAPI 定义角色与运行状态。任务状态依次为 queued、running、succeeded 或 failed。
- `.env.example` 包含回环端口、数据库驱动、Redis 地址、JWT 与 seed 配置。
- 开发时可以用 `docker compose up -d --build backend worker` 单独迭代 Python 服务。BI 或其他下游可读取导出的 JSON。
- 停止并清除本次演示数据使用 `docker compose down -v --remove-orphans`。

## 本地测试

纯领域与仓储测试使用 SQLite 内存库，不依赖 docker 基础设施：

```bash
pip install -r backend/requirements-test.txt
cd backend && python -m pytest tests/ -q
```

测试覆盖：死锁解环与牺牲者选择、S→X 共享锁升级、队列次序、断点续跑前缀稳定、动作日志幂等（并发同序号不重复）以及重复接手的幂等性。

## 许可证

本批项目使用 MIT License，见 LICENSE。
