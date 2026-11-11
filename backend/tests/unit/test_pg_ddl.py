"""PostgreSQL DDL 编译校验（离线，不连库）。

作用：证明模型生成的 **PG 方言 DDL** 语法合法（JSONB / Computed STORED / 部分索引谓词），
并据此收敛"只在 SQLite 验过"的风险。
**注意**：这不是"在 PG 上跑过"，只是编译期校验；真实行锁与并发仍需 PG 实例验证。
"""
from __future__ import annotations

from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex, CreateTable

from smartsvc.models import Base

PG = postgresql.dialect()


def _compile_all() -> dict[str, str]:
    out: dict[str, str] = {}
    for name, table in Base.metadata.tables.items():
        out[name] = str(CreateTable(table).compile(dialect=PG))
    return out


def test_all_tables_compile_for_postgres():
    ddl = _compile_all()
    # 26 张原始表 + 2 张客服工单表（support_tickets / support_ticket_events）
    assert len(ddl) == 28
    for name, sql in ddl.items():
        assert sql.strip().startswith("CREATE TABLE"), name


def test_support_ticket_tables_compile():
    """工单表 PG 编译与关键约束（交付冲刺新增）。"""
    ddl = _compile_all()
    st = ddl["support_tickets"]
    assert "ck_st_priority" in st and "ck_st_status" in st
    ev = ddl["support_ticket_events"]
    assert "ck_ste_type" in ev and "ck_ste_operator" in ev
    assert "internal" in ev


def test_jsonb_is_used_on_postgres():
    ddl = _compile_all()
    assert "JSONB" in ddl["after_sales_requests"]
    assert "JSONB" in ddl["audit_logs"]


def test_generated_column_is_stored():
    sql = _compile_all()["after_sales_requests"]
    assert "item_scope" in sql
    assert "GENERATED ALWAYS AS (COALESCE(order_item_id, 0)) STORED" in sql


def test_partial_unique_indexes_compile_with_where():
    """6 条部分唯一索引必须带 PG 谓词。"""
    names = {
        "uq_asr_active_per_scope", "uq_refund_success_per_request", "uq_msg_client",
        "uq_kb_one_effective", "uq_rule_active", "uq_users_phone_active",
    }
    compiled = {}
    for table in Base.metadata.tables.values():
        for idx in table.indexes:
            if idx.name in names:
                compiled[idx.name] = str(CreateIndex(idx).compile(dialect=PG))
    missing = names - set(compiled)
    assert not missing, f"缺索引: {missing}"
    for name, sql in compiled.items():
        assert "WHERE" in sql.upper(), f"{name} 缺谓词: {sql}"


def test_check_constraints_present_on_postgres():
    sql = _compile_all()["after_sales_requests"]
    assert "ck_asr_status" in sql
    assert "CHECK" in sql.upper()


def test_bigint_identity_style_primary_keys():
    """PG 上主键必须是 BIGINT（不是 SQLite 变体 INTEGER）。"""
    sql = _compile_all()["orders"]
    assert "BIGINT" in sql
