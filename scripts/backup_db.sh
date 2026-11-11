#!/usr/bin/env bash
# PG 数据库备份（compose 场景）：scripts/backup_db.sh [输出目录]
set -e
OUT=${1:-./backups}
mkdir -p "$OUT"
STAMP=$(date +%Y%m%d-%H%M%S)
docker exec smartsvc-pg pg_dump -U app_rw -d smartsvc -Fc > "$OUT/smartsvc-$STAMP.dump"
echo "备份完成: $OUT/smartsvc-$STAMP.dump"
# 校验：能列出归档内容即结构有效
docker run --rm -v "$(pwd)/$OUT:/backup" postgres:16   pg_restore --list /backup/smartsvc-$STAMP.dump > /dev/null && echo '备份校验: OK'
