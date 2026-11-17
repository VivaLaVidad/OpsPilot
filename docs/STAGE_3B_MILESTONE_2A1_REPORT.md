# Stage 3B / Milestone 2A.1 完成报告

日期：2026-11-17
分支：`feature/stage-3b-infrastructure`
范围：仅数据库资源生命周期、App配置隔离、Session依赖、Readiness异常分类及其测试；未开始Milestone 2B/2C。

## 修正原因

原实现从模块导入全局Engine，所有`create_app(settings)`共用它，且lifespan关闭会dispose共享Engine；自定义`Settings.database_url`未控制实际连接。`get_db_session`也绑定模块级SessionLocal。Ready捕获所有`Exception`并映射503，会把未知程序错误伪装成依赖不可用。

## 修正后的资源模型

- `create_app(settings, engine_factory=None)`在每个App lifespan启动时，按该实例Settings创建lazy Engine；模块导入和App创建本身不连接数据库。
- Engine和Session factory保存在当前`app.state`；依赖通过当前Request的App State取得factory，不存在全局Engine/SessionLocal。
- 每次依赖调用创建一个新Session，生成器`finally`中关闭；成功、SQLAlchemy异常和未知异常路径均有关闭测试。
- lifespan的`finally`始终dispose本实例Engine，并清理App State。Session factory创建失败或dispose抛错时也验证清理路径。
- shutdown dispose异常继续向外传播，不掩盖清理失败。

## Readiness与异常边界

`GET /api/v1/health`不访问数据库。`GET /api/v1/ready`通过Session执行`SELECT 1`；仅捕获`SQLAlchemyError`并返回503 `DEPENDENCY_UNAVAILABLE`。未知RuntimeError交给全局异常处理，返回安全500。对外HTTP错误只返回明确白名单消息或按状态码映射的通用消息；任意detail不回显。错误响应含request_id，DSN、密码、堆栈不发送给客户端。

## 变更文件

- `backend/app/main.py`：App专属Engine生命周期和测试工厂注入点。
- `backend/app/db/session.py`：Engine/Session factory构造器、Request级Session依赖。
- `backend/app/api/v1/health.py`：Readiness仅捕获SQLAlchemy异常。
- `backend/app/core/exceptions.py`：公开错误白名单和安全HTTP错误映射。
- `backend/tests/test_health_api.py`：实例隔离、资源释放、session关闭、异常分类、安全错误响应测试。
- `docs/STAGE_3B_MILESTONE_2A1_REPORT.md`：本报告。

代码搜索确认除迁移/test外没有残余全局Engine或SessionLocal引用；`create_engine`仅在构造函数/测试中出现。Alembic仍从`get_settings().database_url`读取URL，离线迁移配置未改。尚无LangGraph Checkpointer或后台任务，未来需单独建立进程级Session scope，不能复用HTTP Request依赖。

## 实际质量检查

执行命令及结果：

- `python -m ruff check backend`：通过。
- `python -m ruff format --check backend`：通过。
- `python -m pytest backend/tests -v`：14 passed。
- `python -m mypy backend/app`：通过。
- `python -m alembic upgrade head --sql`：Milestone 1已验证pgvector离线SQL生成；本次未变更迁移配置，未连接PostgreSQL执行迁移。
- `git diff --check`：通过（当前仓库尚无首个提交，Git报告文件均为未跟踪；检查没有报告已跟踪文件中的空白错误）。

测试细分：SQLite临时文件测试真实SQLAlchemy Engine/Session绑定与双App隔离；替身Session用于SQLAlchemyError和RuntimeError边界测试。真实PostgreSQL仍未运行，FakeSession/SQLite不等于PostgreSQL集成验证。Docker CLI仍不可用。

## 未完成/风险

- Docker/PostgreSQL容器、pgvector安装、真实PostgreSQL成功连接和真实迁移仍待有Docker环境验证。
- 2B的structlog、request_id Middleware、ContextVar、服务端异常堆栈日志和敏感日志过滤尚未实现；当前异常响应生成request_id兜底。
- HTTP Readiness错误转换依赖SQLAlchemyError；驱动连接/执行错误属于此基类。非SQLAlchemy程序异常不转换为503。

## 专业判断

针对本次重点，Engine/App绑定、配置隔离、Session关闭、异常分类及多实例资源隔离均有测试证据，**代码层面可提交给人工审查**。这不等于Milestone 2A的PostgreSQL运行验收完成。建议审查通过后再授权Milestone 2B；本报告生成后停止，不自动开始2B或提交Git。
