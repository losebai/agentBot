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
    fixed = AgentPromptBuilder.build('角色', (skill,), tools, system_context='宿主规则')
    prompts = [AgentPromptBuilder.build(
        '角色', (skill,), tools, system_context='宿主规则', habits=habits,
        final_only=final_only,
    ) for habits in ('当前对象偏好简洁。', '当前对象偏好详细。')]
    assert all(prompt.startswith(fixed + '\n\n') for prompt in prompts)
    assert all(prompt.count(MEMORY_POLICY) == 1 for prompt in prompts)
    for prompt, habits in zip(prompts, ('当前对象偏好简洁。', '当前对象偏好详细。'), strict=True):
        assert prompt.endswith(habits + ('\n\n' + FINAL_INSTRUCTION if final_only else ''))
    assert prompts[0] != prompts[1]
