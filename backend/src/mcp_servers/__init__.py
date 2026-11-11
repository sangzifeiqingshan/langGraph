"""MCP Server（协议层）：把 `mcp_client.tools` 的 11 个能力暴露为标准 MCP 工具。

设计边界（02 §7.2）：Server 只做协议适配与转发，**不含业务规则**；
每次调用仍经 Tool Gateway（策略/身份/审计），因此 MCP 不是"绕过服务的后门"。
"""
