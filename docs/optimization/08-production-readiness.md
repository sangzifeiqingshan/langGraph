# 优化轮报告 08：生产就绪（部署/备份/恢复）

## 已具备

| 项 | 状态 |
| --- | --- |
| 健康检查 | healthz + readyz（DB/MCP 组件探测） |
| 启动即迁移 | docker-entrypoint.sh（alembic upgrade head） |
| 密钥管理 | 全部环境变量注入；prod 拒绝弱密钥；无硬编码 |
| 非 root | backend 容器非 root 用户运行 |
| 生产 Checkpointer | env=prod 初始化失败直接拒绝启动（禁止 MemorySaver） |
| **备份脚本** | scripts/backup_db.sh（pg_dump -Fc + 结构校验） |
| **恢复脚本** | scripts/restore_db.sh（--clean --if-exists） |

## 恢复演练步骤（文档）

1. `scripts/backup_db.sh ./backups` 生成带时间戳备份并校验
2. 演练：`docker compose down -v` → `up -d` → `scripts/restore_db.sh <dump>` → 验证业务数据
3. 完整演练 NOT_EXECUTED（需授权对现有库执行降级操作，建议在隔离环境进行）

## 待补（P2）

- 日志轮转（容器 stdout 由平台收集，文件日志需 logrotate）
- 资源限制（compose 加 deploy.resources）
- 网络隔离（mcp 服务限内网访问）
- 故障处理手册（另立文档）
