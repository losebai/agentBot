"""人格迁移必须随两种发布包收集，wheel 缺任一后端脚本时明确失败。"""

import ast
import importlib.util
from pathlib import Path
from zipfile import ZipFile

import pytest
import tomllib

from agent_bot.database_upgrade import MIGRATIONS

ROOT = Path(__file__).resolve().parents[2]
RESOURCES = ('mysql/v0.5.10.sql', 'sqlite/v0.5.10.sql')


def test_personality_resources_explicitly_included_in_release():
    """人格迁移随版本合集交付；源码包由同一资源清单构建钩子收集。"""
    project = tomllib.loads((ROOT / 'pyproject.toml').read_text('utf-8'))
    targets = project['tool']['hatch']['build']['targets']
    for name in RESOURCES:
        assert (ROOT / 'sql' / name).is_file()
        assert targets['wheel']['force-include'][f'sql/{name}'] == f'agent_bot/resources/{name}'
    assert targets['sdist']['hooks']['custom']['path'] == 'tools/build_hook.py'


@pytest.mark.parametrize('missing', RESOURCES)
def test_package_checker_rejects_missing_personality_resource(tmp_path, missing):
    """从实际检查器获取其余必需项，执行真实检查以验证缺资源的具体错误。"""
    source = ROOT / 'tools/check_package.py'
    required = next(
        ast.literal_eval(node.value)
        for node in ast.walk(ast.parse(source.read_text('utf-8')))
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == 'required' for target in node.targets)
    )
    wheel = tmp_path / 'missing.whl'
    catalog = 'agent_bot/database_upgrade.py'
    migrations = {ref.partition('#')[0] for item in MIGRATIONS for ref in (item.mysql, item.sqlite)}
    with ZipFile(wheel, 'w') as archive:
        for name in required - {catalog}:
            archive.writestr(name, '')
        archive.write(ROOT / 'src' / catalog, catalog)
        for relative in sorted(migrations - {missing}):
            archive.write(ROOT / 'sql' / relative, f'agent_bot/resources/{relative}')
    spec = importlib.util.spec_from_file_location('personality_package_checker', source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with pytest.raises(ValueError, match=missing):
        module.check(wheel)
