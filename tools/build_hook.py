"""为源码及外置资源提供标准 editable 包映射，普通 wheel 沿用发布路径配置。"""

import ast
import re
from pathlib import Path
from typing import Any

import tomllib
from editables import EditableProject
from hatchling.builders.hooks.plugin.interface import BuildHookInterface


class CustomBuildHook(BuildHookInterface):
    """开发入口保留已安装资源路径，业务子模块仍直接从源码目录导入。"""

    def initialize(self, version: str, build_data: dict[str, Any]) -> None:
        """核验迁移按版本归档，并为源码包和 editable 安装准备资源映射。"""
        root = Path(self.root)
        project_config = tomllib.loads((root / 'pyproject.toml').read_text(encoding='utf-8'))
        wheel_inputs = project_config['tool']['hatch']['build']['targets']['wheel']['force-include']
        source = (root / 'src/agent_bot/database_upgrade.py').read_text(encoding='utf-8')
        catalog = next(node.value for node in ast.parse(source).body
                       if isinstance(node, ast.Assign)
                       and any(isinstance(target, ast.Name) and target.id == 'MIGRATIONS'
                               for target in node.targets))
        for item in catalog.elts:
            release = ast.literal_eval(item.args[0])
            if not re.fullmatch(r"\d+\.\d+\.\d+(?:\.\d+)?", release):
                raise ValueError(f"database migration version must be stable: {release}")
            # 片段名不增加文件；同版本必须收纳到对应后端的唯一版本文件。
            for backend, index in (("mysql", 2), ("sqlite", 3)):
                filename = ast.literal_eval(item.args[index]).partition('#')[0]
                if filename != f"{backend}/v{release}.sql":
                    raise ValueError(f"database migration resource version mismatch: {filename}")
                if wheel_inputs.get(f"sql/{filename}") != f"agent_bot/resources/{filename}":
                    raise ValueError(f"wheel database resource mapping missing: {filename}")
        for relative_path in wheel_inputs:
            source = root / relative_path
            if not source.exists():
                raise FileNotFoundError(f'required wheel resource missing: {relative_path}')
            if self.target_name == 'sdist':
                # 保留原路径供源码包重建 wheel，避免整目录收集本地草稿和缓存。
                build_data['force_include'][str(source)] = relative_path
        if version != "editable":
            return
        project = EditableProject(self.metadata.core.name, self.root)
        # 标准包入口位于安装目录，资源读取与正式 wheel 一致；__path__ 只重定向业务源码。
        project.add_to_subpackage("agent_bot", "src/agent_bot")
        source_init = str(Path(self.root) / "src/agent_bot/__init__.py")
        self._editable_paths: list[Path] = []
        for filename, content in project.files():
            # 执行原入口保留实时版本等包属性，不复制业务模块或增加仓库资源回退路径。
            content += (
                "\nfrom pathlib import Path as _Path\n"
                f"_source_init = _Path({source_init!r})\n"
                "exec(compile(_source_init.read_text(encoding='utf-8'), "
                "str(_source_init), 'exec'))\n"
                "del _Path, _source_init\n"
            )
            path = Path(self.directory) / filename.replace("/", "_")
            path.write_text(content, encoding="utf-8")
            build_data["force_include"][str(path)] = filename
            self._editable_paths.append(path)
        build_data["dependencies"].extend(project.dependencies())

    def finalize(self, version: str, build_data: dict[str, Any], artifact_path: str) -> None:
        """打包完成后移除本钩子生成的临时文件，保留 wheel 和源码。"""
        if version == "editable":
            for path in self._editable_paths:
                path.unlink()
