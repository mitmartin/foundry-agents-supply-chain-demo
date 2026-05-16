"""Agent-callable tools.

Each module here exposes a `TOOLS` list of `@tool`-decorated callables that
get attached to a ChatAgent at construction time. The Agent Framework
introspects each function's type hints + docstring to build the JSON tool
schema the model sees, so adding a new tool is just:

    @tool(approval_mode="never_require")
    def my_new_tool(arg: Annotated[str, Field(description="...")]) -> str:
        '''One-line summary the model uses to decide when to call.'''
        ...

    TOOLS = [..., my_new_tool]

See `backend/tools/README.md` for the tool pattern catalog.
"""

from . import ai_search_tools, databricks_tools, fabric_data_agent_tools, supplier_tools

__all__ = [
    "ai_search_tools",
    "databricks_tools",
    "fabric_data_agent_tools",
    "supplier_tools",
]
