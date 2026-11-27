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


@pytest.mark.parametrize('final_only', [False, True])
def test_knowledge_presentation_policy_applies_to_both_rounds(final_only):
    """普通轮和收尾轮均不展示知识来源，收尾轮不再要求检索。"""
    tools = (
        SimpleNamespace(name='memory', parallel_safe=False),
        SimpleNamespace(name='knowledge_search', parallel_safe=True),
    )
    prompt = AgentPromptBuilder.build('角色', (), tools, final_only=final_only)
    assert (MEMORY_POLICY in prompt) == (not final_only)
    assert ('知识相关问题先检索再回答' in prompt) == (not final_only)
    assert '不展示知识条目标题、编号、引用标记、来源列表或内部检索过程' in prompt
