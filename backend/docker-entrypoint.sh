#!/bin/sh
# 容器入口：可选先跑迁移，再启动主进程。
# 生产建议把迁移作为独立 Job（部署顺序见 06-部署与运行手册），这里保留开关便于单机 compose 一键起。
set -e

if [ "${SVC_RUN_MIGRATIONS:-0}" = "1" ]; then
  echo "[entrypoint] running alembic upgrade head ..."
  python -m alembic upgrade head
  echo "[entrypoint] migration done"
fi

exec "$@"
