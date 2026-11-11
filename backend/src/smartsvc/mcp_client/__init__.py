"""工具层：策略表 + Gateway + 11 个工具实现。"""
from smartsvc.mcp_client import tools  # noqa: F401  触发注册
from smartsvc.mcp_client.gateway import ToolContext, call, registered  # noqa: F401
from smartsvc.mcp_client.policy import TOOLS, ToolPolicy, assert_policies_consistent  # noqa: F401
