#!/usr/bin/env bash
# 恢复：scripts/restore_db.sh backups/smartsvc-XXX.dump
# 警告：覆盖现有数据库，必须先停写并确认备份文件有效！
set -e
FILE=${1:?用法: restore_db.sh <dump 文件>}
docker exec -i smartsvc-pg pg_restore -U app_rw -d smartsvc --clean --if-exists < "$FILE"
echo '恢复完成'
