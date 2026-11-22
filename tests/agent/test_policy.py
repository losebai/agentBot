import pytest

from agent_bot.agent.contracts import ExecutionAuthority, ToolDefinition
from agent_bot.agent.errors import AgentError
from agent_bot.agent.prompting import FINAL_INSTRUCTION, AgentPromptBuilder
from agent_bot.agent.tools.policy import ToolPolicy
from agent_bot.agent.tools.schema import ToolSchema


def definition(schema=None):
    return ToolDefinition(
        name="memory",
        source="chat",
        input_schema=schema
        or {
            "type": "object",
            "properties": {"key": {"type": "string"}},
            "required": ["key"],
            "additionalProperties": False,
        },
    )


def test_skill_dependencies_never_grant_tools():
    with pytest.raises(AgentError) as failure:
        ToolPolicy.select(
            configured=("memory",),
            requested=("memory",),
            authority=ExecutionAuthority(entry="admin"),
            available=(definition(),),
        )
    assert failure.value.code == "AGENT_TOOL_UNAUTHORIZED"


def test_local_builtin_tools_are_not_classified_as_qq_only():
    """本地标签记忆等工具不因管理入口而被 QQ 专属集合误删。"""
    local = definition().model_copy(update={"source": "builtin"})
    selected = ToolPolicy.select(
        configured=("memory",), requested=("memory",),
        authority=ExecutionAuthority(entry="admin", allowed_tools=("memory",)),
        available=(local,),
    )
    assert [tool.name for tool in selected] == ["memory"]


def test_empty_selection_disables_tools():
    assert (
        ToolPolicy.select(
            configured=("memory",),
            requested=(),
            authority=ExecutionAuthority(entry="qq", allowed_tools=("memory",)),
            available=(definition(),),
        )
        == ()
    )


@pytest.mark.parametrize(
    "schema",
    [
        {"type": "object", "$ref": "https://example.invalid/schema"},
        {"type": "object", "$defs": {"x": {"$ref": "#/$defs/x"}}, "$ref": "#/$defs/x"},
        {"type": "object", "patternProperties": {"(a+)+": {"type": "string"}}},
        {"type": "object", "surprise": True},
    ],
)
def test_schema_rejects_remote_ref_without_network(schema):
    with pytest.raises(AgentError):
        ToolSchema.validate_definition(definition(schema))


def test_schema_validates_arguments_without_coercion():
    ToolSchema.validate_definition(definition())
    assert ToolSchema.validate_arguments(definition(), {"key": "hello"}) == {"key": "hello"}
    for args in [{"key": 4}, {}, {"key": "ok", "extra": 1}]:
        with pytest.raises(AgentError):
            ToolSchema.validate_arguments(definition(), args)


def test_prompt_size_boundaries():
    prompt = AgentPromptBuilder.build("角色", (), (), final_only=True)
    assert prompt.endswith(FINAL_INSTRUCTION)
    with pytest.raises(AgentError):
        AgentPromptBuilder.build("x" * 32001, (), ())


def test_plugin_usage_prompt_is_system_rule_and_not_tool_protocol():
    tool = definition().model_copy(update={"usage_prompt": "需要查证时先调用记忆工具。"})
    prompt = AgentPromptBuilder.build(
        "角色", (), (tool,), usage_prompts=(tool.usage_prompt,)
    )
    assert "当前已授权插件的使用规则：" not in prompt
    assert "需要查证时先调用记忆工具。" not in prompt
    assert "usage_prompt" not in tool.model_dump()


def test_plugin_usage_prompt_is_omitted_in_final_turn():
    prompt = AgentPromptBuilder.build(
        "角色", (), (), final_only=True, usage_prompts=("不得再调用工具。",)
    )
    assert "当前已授权插件的使用规则：" not in prompt
