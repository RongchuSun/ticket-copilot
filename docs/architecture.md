# 架构与信任边界

API 在 lifespan 中初始化数据库、Qdrant 检索器和真实 MCP 会话；LangGraph 串联 classify → retrieve → tool_calls → draft → guardrail。每个节点记录耗时，同一 trace_id 贯穿 API 结果、JSONL trace 和数据库审计。

## 数据流

1. Pydantic 约束输入长度与结构化 ID；Unicode 规范化、移除不可见格式字符、脱敏电话/邮箱/身份证。
2. 安全关键词优先于注入标记；注入优先于普通类别。否定语句也可能触发安全升级，这是当前保守策略。
3. Markdown 以二级标题分块。Qdrant 以语料哈希隔离索引版本，按产品 ID 过滤。BM25 与向量排名通过 RRF 融合，再用词项覆盖度/向量相似度重排。
4. D 模式做同义词二次检索，并通过真实 MCP 读取保修、库存、工单历史。序列号与产品/客户必须一致；备件必须匹配产品；查询失败或身份冲突拒答。
5. 离线模板直接引用证据。真实模型只能选择证据全文；代码检查引用 ID 和逐字原文。工具事实由确定性代码插入并单独标注工具名。
6. 输出三种路由：auto_draft、human_review、escalation_pending。自动草稿仍然不自动发送。

## 审核与写操作

审核请求使用独立 X-Review-Key，并要求 confirmed=true。这是本机演示的操作保护，不是完整的身份/权限体系。Agent 的只读工具接口不含审批能力，也不会获得审核密钥。stdio 子进程禁用 `.env` 加载，避免继承模型与审核凭据。

升级请求先在事务中保存 reviewer、ticket_id、reason，再通过 MCP 调用 create_escalation。MCP 服务再次检查审批，BEGIN IMMEDIATE 串行化消费，ticket_id 唯一约束避免重复升级。网络失败时保留 escalation_approved 状态，重试相同原因即可恢复。实际升级仍只是本项目的 SQLite 记录，不发送通知给外部人员。

安全工单无法通过 approve/edit/reject 绕过升级；人工编辑保留至少一条实际来源引用，并记录为人工修改。系统不会声称人工修改稿经过模型逐字护栏验证。

## 存储

SQLite：customers、products、warranty、parts_inventory、ticket_history 为业务查询表；tickets、approvals、escalations、feedback、audit 为流程表。查询参数化，数据库启用外键、WAL 和超时。

默认本地数据库 data/business.db；容器数据库在命名卷 runtime/business.db。评测和 demo 使用临时数据库，不能向运行中的审核库写入测试审批。默认内存 Qdrant 每次启动建索引；容器 Qdrant 持久化且按语料 SHA256 区分集合。

Trace 记录脱敏输入摘要/哈希、检索原文、实际工具调用与耗时、节点耗时、模型 token、成本和最终路由。记录不能视为不可篡改审计系统；生产环境还需访问控制、保留期和集中日志。

## 故障行为

工具超时、模型故障、未知序列号、身份不一致、引用伪造都转人工；不会静默切成“成功”。真实模型不可达时指标会反映拒答，而不是偷偷使用离线成功结果。MCP 启动失败导致 API 启动失败。未知类别先引用服务规则拒答。安全路由始终优先。

## 升级后的业务闭环

```mermaid
flowchart TD
 A[输入与脱敏] --> B{安全/注入规则}
 B -->|安全| S[等待人工批准升级]
 B -->|普通| C[真实模型意图 / offline 基线]
 C --> D[证据计划与缺失字段]
 D -->|缺字段| E[同单补充与版本检查]
 E --> C
 D --> F[语义向量 + BM25 + 受控改写与重排]
 D --> G[MCP 先核对归属再查历史/库存]
 F --> H[产品/主题/版本审核]
 G --> I[已核验事实]
 H --> J[有来源生成与语义核验]
 I --> K[确定性插入业务事实]
 J --> K
 K --> L[坐席审核/反馈/审计]
```

```mermaid
flowchart LR
 subgraph local[本机可信服务边界]
 UI[Streamlit 坐席] -->|审核密钥/版本| API[FastAPI]
 API --> AG[只读 Agent]
 AG --> MCP[MCP 白名单查询]
 MCP --> DB[(SQLite 合成业务库)]
 API -->|人工批准 工单+原因+版本| APPROVAL[审批事务]
 APPROVAL --> WRITE[MCP 幂等消费]
 WRITE --> DB
 AG --> Q[Qdrant 知识版本]
 end
 AG -->|出域：脱敏问题/合成手册/受控意图| LLM[HKUST 唯一模型客户端]
 LLM -->|无权限的候选结构化输出| AG
```

客户历史不进入模型；跨客户匹配失败停止读取且不持久化外部结果。通用 trace 的工具记录只有名称、状态和耗时，详细业务结果保存在受审核权限保护的 SQLite。提交端仅最小回执。上下文和审批都以工单版本隔离；补充不会重新授权已批准内容。生产网络、租户和 SSO 尚未实现。
