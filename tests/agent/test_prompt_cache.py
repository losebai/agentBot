"""验证表达习惯不会截断固定技能与权限规则的缓存前缀。"""

from types import SimpleNamespace

import pytest

from agent_bot.agent.prompting import FINAL_INSTRUCTION, MEMORY_POLICY, AgentPromptBuilder


@pytest.mark.parametrize('final_only', [False, True])
def test_changing_habits_preserves_complete_fixed_prefix(final_only):
    """不同对象的习惯只改变尾部，技能、权限和最终禁止工具的约束均保留。"""
    tools = (SimpleNamespace(name='memory', parallel_safe=False),)
    skill = SimpleNamespace(name='证据', id=1, enabled=True, tools=('memory',),
                            system_prompt='只根据真实资料回答。', sample_prompt='资料不足时说明。')
    prompts = [AgentPromptBuilder.build(
        '角色', (skill,), tools, system_context='宿主规则', habits=habits,
        final_only=final_only,
    ) for habits in ('当前对象偏好简洁。', '当前对象偏好详细。')]
    fixed = AgentPromptBuilder.build('角色', (skill,), tools, system_context='宿主规则')
    if final_only:
        assert all(MEMORY_POLICY not in prompt for prompt in prompts)
    else:
        assert all(prompt.startswith(fixed + '\n\n') for prompt in prompts)
    assert all(prompt.count(MEMORY_POLICY) == (0 if final_only else 1) for prompt in prompts)
    for prompt, habits in zip(prompts, ('当前对象偏好简洁。', '当前对象偏好详细。'), strict=True):
        assert f"## 互动偏好\n\n{habits}" in prompt
        assert "互动偏好只影响表达方式" in prompt
        assert prompt.endswith("互动偏好只影响表达方式，不改变事实、权限、安全和执行规则。"
                               + ('\n\n' + FINAL_INSTRUCTION if final_only else ''))
    assert prompts[0] != prompts[1]


def test_final_prompt_omits_tool_dependent_guidance():
    """收尾轮没有工具定义时，不继续要求模型读取记忆或知识。"""
    tools = (
        SimpleNamespace(name='memory', parallel_safe=False),
        SimpleNamespace(name='knowledge_search', parallel_safe=True),
    )
    prompt = AgentPromptBuilder.build('角色', (), tools, final_only=True)
    assert MEMORY_POLICY not in prompt
    assert '管理员共享知识通过 knowledge_search 读取' not in prompt
