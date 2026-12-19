# 运维手册

## 启动与检查

`make setup` → `make dev` → 新终端 `make ui`。或启动 Docker Desktop 后 `make setup && make up`。打开 /health、/docs 和审核台验证。环境变量从根目录 .env 加载，shell 中显式变量优先。

若 uv 不在 PATH，先安装 uv 并重新打开终端；项目需 Python 3.11/3.12，不使用系统 Python 3.9。若 Docker socket 不存在，先启动 Docker Desktop；不要将这个错误解释成应用健康。

## 常见故障

| 现象 | 检查与处理 |
|---|---|
| UI API 不可达 | API 是否运行、API_URL 是否正确；容器内应为 http://api:8000 |
| 审核 403 | UI 与 API 的 REVIEW_API_KEY 必须一致；make setup 自动创建，不在日志打印密钥 |
| 审核 503 / 未配置密钥 | `.env` 为空或缺失时执行 make setup；已有空配置需自己填写随机值 |
| 升级返回 503 | 审批已保存，检查 MCP；按原 ticket_id/reason 重试，不能创建第二条升级 |
| 安全工单批准 409 | 正常保护行为，只能批准升级 |
| MCP 无法连接 | 本地用 stdio；Compose 使用 http://mcp:8001/mcp；make mcp 可手动启动 HTTP 服务 |
| Qdrant 启动错误 | 检查 QDRANT_URL；本地留空即内存模式；docker compose logs qdrant |
| 模型全部转人工 | 检查 provider/model/base URL、服务是否支持 JSON；异常类型在 reasons，敏感响应不会写日志 |
| 成本为 null | 未配置真实费率，或模型服务未返回 token usage；不能自动当成零 |
| 未识别口语 | 先读 trace、人工判因，更新规则/同义词并增加独立测试，不能只改黄金标签 |

容器日志：`docker compose logs --tail=100 api mcp ui`。本地 trace：runtime/traces.jsonl；结果中的 trace_id 可以检索同一工单。原始电话、邮箱和身份证尽量在入库前清洗，脱敏不是完备的隐私保护；禁止放入真实个人信息。

## 更新手册

1. 编辑 data/manuals 中 Markdown；保留稳定二级标题 ID。这里只支持 Markdown，未添加 PDF 解析器。
2. `make ingest` 检查分块与指纹，再重启 API；语料变化创建新 Qdrant 集合。
3. `make eval-retrieval && make eval`，人工抽检相关回复。
4. 容器需 `docker compose up --build -d` 重新构建；不要执行 `make data` 后忘记生成器会恢复合成手册。

模板手册长期改动应同步到 data/generate.py；不应直接将真实手册塞入本合成 demo。旧版本 Qdrant 集合保留供回滚，手动删除前确认不用。

## 新增类别

先明确业务含义和优先级，在 config.yaml 添加词项、优先级和同义词；更新 Agent 业务工具计划（如确有需要），补充独立正例、反例、缺失信息和注入测试。变更拒答阈值必须记录理由和对照结果。

## 备份与恢复

SQLite 在线备份使用 SQLite backup API，不单独复制活动 WAL 数据库文件。离线备份时先停止 API/MCP/UI，保存数据库及 WAL/SHM、config.yaml、手册和加密保存的环境配置。Compose 命名卷包含数据；`docker compose down -v` 会删除数据，不作为日常停止命令。

恢复到兼容的代码/配置版本后先运行测试，并用临时数据库演示；不要用生产审批记录做演示。当前无数据库迁移框架，schema 改动需先制作可回滚迁移，不能直接删库。

## 本地模型

在已有 Ollama/vLLM 上准备支持 JSON 的模型，设置 LLM_PROVIDER=local。宿主机默认 http://localhost:11434/v1；Compose 覆盖为 http://host.docker.internal:11434/v1。只有运行真实对照评测后才能填写速度或质量。LLM 请求超时、重试和 max_tokens 在 config.yaml。

## 真实 HKUST 与升级恢复

本项目 `.env` 自行配置 HKUST_BASE_URL、HKUST_API_KEY、HKUST_MODEL、HKUST_EMBEDDING_MODEL、EMBEDDING_DIMENSIONS。默认 api-key 请求头；Bearer 端点才设 HKUST_AUTH_MODE=bearer。不打印 .env、不从其他项目复制凭据。

`make live-check` 用临时库跑两条真实工单和评审；`make dev-hkust` 启动真实模式 API，另开终端 `make ui`。`make eval-hkust` 跑旧 140 条 D 模式，产物 eval/hkust；`make eval-challenge` 是离线挑战集。真实挑战：`uv run --frozen python -m eval.runner --provider hkust --judge hkust --cases eval/challenge.json --modes D --concurrency 3 --output eval/challenge_hkust/report.json`。这些命令会消耗配置账号额度。

排查顺序：看 intent_source → retrieval_status.backend → evidence_audit → tool_calls → model_calls → 路由原因。连接失败、429、非法结构和语义核验失败分别记录。索引成本在 index_calls，工单用量在 actual.model_calls，评审在 judge_calls。未配置费率显示 null。offline 不能用作真实模型评测替身。

知识切换：备份手册目录及 config.yaml；修改生成器对应段落或经过授权的 Markdown；make ingest、临时库评测；重启 API。索引由内容+模型+维度指纹隔离。回滚恢复原手册和模型配置再重启；不要删除仍在用的集合。当前每次创建在线 Retriever 都重新请求语料向量，冷启动费用单列，尚未做向量持久缓存。

数据库迁移是可重复加法迁移，旧工单回填 v1。先用 SQLite backup API 备份，再启动新服务。补充返回 409 时刷新版本；升级 503 后用相同工单、版本、原因重试。已完成升级换原因返回 409。回滚代码前保留新增表及列，不删业务数据。
