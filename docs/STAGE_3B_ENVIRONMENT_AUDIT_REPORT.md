# Stage 3B 环境部署与审计报告

日期：2026-11-17
项目路径：`D:\Workspace\OpsPilot`
分支：`feature/stage-3b-infrastructure`

## 结论

已建立可复现的项目级 Python 环境和前端依赖环境，满足 Milestone 2B 开发与测试需要。当前环境没有可用的 Docker CLI 或 PostgreSQL 客户端/服务，因此不能证明 PostgreSQL/pgvector 或完整 Docker Compose 部署可运行；按本阶段授权边界，这不阻止 2B。没有修改系统级安装、Windows 功能、永久环境变量或全局 npm 配置。

## 主机与工具链

| 项目 | 实际核验结果 | 使用方式 |
|---|---|---|
| Windows | Windows 11 Education，Build 22621（本机信息核验） | 开发主机 |
| PowerShell | 7.6.9 | 当前终端 |
| Python | D:\Python1\Python 3.12.7 | 项目 venv 的基础解释器 |
| 项目 Python | `D:\Workspace\OpsPilot\.venv\Scripts\python.exe`，Python 3.12.7 | 后端唯一推荐入口 |
| uv | 0.11.8 | 锁定及安装 Python 依赖 |
| Node.js / npm | 24.14.0 / 11.9.0 | 前端依赖及脚本 |
| Git | 2.53.0.windows.2 | 版本控制 |
| Docker CLI | 未发现 | Docker Compose 尚不可验证 |
| PostgreSQL / psql | 未发现 | 本机数据库连接、迁移及 pgvector 尚不可验证 |

机器同时存在另一个用户级 uv Python 3.14.3，但项目没有使用它。明确选择 Python 3.12.7，防止开发时解释器漂移。

## 项目依赖与缓存

- Python 环境位于 `D:\Workspace\OpsPilot\.venv`，不依赖全局 site-packages。
- `uv.lock` 已生成，包含项目解析后的精确 Python 依赖版本；使用 `uv sync --extra dev` 可重建环境。
- 已核验项目环境中的 FastAPI 0.163.1、SQLAlchemy 2.1.9、Pydantic 2.14.3、structlog 25.5.0、Alembic 1.20.1、pgvector 0.5.1、pip 26.3。
- 前端通过 `npm ci --cache D:\Workspace\DevCaches\npm --no-audit --no-fund` 安装，`frontend/package-lock.json` 已存在，`npm --prefix frontend ls --depth=0` 通过。
- 使用目录：`D:\Workspace\DevTools`、`D:\Workspace\DevCaches\pip`、`D:\Workspace\DevCaches\uv`、`D:\Workspace\DevCaches\npm`、`D:\Workspace\DevData\PostgreSQL`、`D:\Workspace\DevData\Docker`。由于 `D:\DevTools` ACL 不允许创建目录，工具与缓存统一放入可写的 `D:\Workspace`，没有尝试绕过权限。
- Python 依赖由项目 venv 管理；npm 缓存由单次命令参数指定；没有更改持久用户/系统环境变量或全局 npm cache 配置。
- `.env.example` 是配置模板；真实密钥不写入仓库。无需 API Key 的基础后端和测试可在本地运行。

## 验证结果

| 检查 | 结果 |
|---|---|
| `uv sync --extra dev` | 通过，项目 venv 依赖已安装 |
| 后端完整 pytest | 通过，31 passed，1 条 Starlette/httpx 弃用提示 |
| Ruff lint | 通过 |
| Ruff format check | 通过，26 files unchanged |
| MyPy `backend/app` | 通过，19 source files |
| `git diff --check` | 通过 |
| 前端 `npm ci` / 依赖树 | 通过 |
| 前端 build | 未通过：当前骨架缺少 `frontend/tsconfig.json`（属于前端应用骨架建设，不属于本次 2B） |
| 前端 lint | 未通过：当前骨架缺少 ESLint 9 所需的 `eslint.config.*`（属于前端应用骨架建设，不属于本次 2B） |
| PostgreSQL/pgvector 实连及 Alembic 迁移 | 未执行：当前机器没有 PostgreSQL 服务/客户端 |
| Docker Compose 启动 | 未执行：当前机器没有 Docker CLI |

前端 build/lint 失败是仓库当前骨架缺少配置文件导致，依赖安装本身成功；不将其表述为前端验证通过。后端 SQLite 测试不等价于 PostgreSQL 集成验证。

## 系统变更边界

- 未安装 Docker Desktop、PostgreSQL、WSL 发行版或系统级 Python/Node。
- 未开启虚拟化或 Windows 可选功能；未执行管理员级操作。
- 未改永久 PATH、环境变量或全局 npm 配置。
- 未删除、移动或重置用户数据。
- 未创建 Git commit，也未 push。

## 可复现命令

从 PowerShell：

```powershell
Set-Location D:\Workspace\OpsPilot
uv sync --extra dev
npm ci --prefix frontend --cache D:\Workspace\DevCaches\npm --no-audit --no-fund
.venv\Scripts\python.exe -m pytest backend/tests -v
```

## 后续环境工作

在 PostgreSQL/Docker 环境可用后，再执行 PostgreSQL 实连、pgvector 扩展与 Alembic 迁移验证，并完整启动 Compose。前端阶段补全 TypeScript 与 ESLint 配置后再跑 build/lint。不要把这两项当前未验证内容算作 2B 成果。
