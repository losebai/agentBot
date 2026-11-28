"""检查 wheel 包含所需模块及 SQL/UI 资源，不夹带凭据或运行数据。"""

import argparse
import ast
import re
from pathlib import Path
from zipfile import ZipFile

from agent_bot.sql_scripts import read_sql_section


def check(path: Path) -> None:
    """只读核对 wheel 资源与迁移版本归属，不安装、启动服务或执行 SQL。"""
    with ZipFile(path) as archive:
        names = archive.namelist()
        required = {
            'agent_bot/resources/UPGRADE-0.7.1.2.md',
            'agent_bot/resources/UPGRADE-0.7.3.md',
            'agent_bot/resources/mysql/v0.6.7.sql',
            'agent_bot/resources/sqlite/v0.6.7.sql',
            'agent_bot/resources/mysql/v0.7.1.sql',
            'agent_bot/resources/sqlite/v0.7.1.sql',
            'agent_bot/ai/providers/mossapi.py',
            'agent_bot/resources/mysql/v0.6.4.sql',
            'agent_bot/resources/sqlite/v0.6.4.sql',
            'agent_bot/resources/mysql/v0.6.5.sql',
            'agent_bot/resources/sqlite/v0.6.5.sql',
            'agent_bot/resources/mysql/v0.6.3.sql',
            'agent_bot/resources/sqlite/v0.6.3.sql',
            "agent_bot/updates.py",
            "agent_bot/desktop_updates.py",
            'agent_bot/resources/UPGRADE-0.6.3.md',
            'agent_bot/resources/UPGRADE-0.6.4.md',
            'agent_bot/resources/UPGRADE-0.6.6.md',
            'agent_bot/resources/UPGRADE-0.6.7.md',
            'agent_bot/resources/UPGRADE-0.7.0.md',
            'agent_bot/resources/UPGRADE-0.7.1.md',
            'agent_bot/autonomy/worker.py',
            'agent_bot/autonomy/store.py',
            'agent_bot/resources/mysql/v0.6.2.sql',
            'agent_bot/resources/sqlite/v0.6.2.sql',
            'agent_bot/jobs/worker.py',
            'agent_bot/evolution/__init__.py',
            'agent_bot/evolution/contracts.py',
            'agent_bot/evolution/rules.py',
            'agent_bot/evolution/service.py',
            'agent_bot/evolution/store.py',
            'agent_bot/plugins/stickers/__init__.py',
            'agent_bot/plugins/stickers/contracts.py',
            'agent_bot/plugins/stickers/images.py',
            'agent_bot/plugins/stickers/store.py',
            'agent_bot/plugins/stickers/service.py',
            'agent_bot/plugins/stickers/tools.py',
            'agent_bot/plugins/stickers/tool_contracts.py',
            'agent_bot/plugins/stickers/routes.py',
            'agent_bot/plugins/stickers/plugin.py',
            'agent_bot/resources/mysql/v0.5.10.sql',
            'agent_bot/resources/sqlite/v0.5.10.sql',
            'agent_bot/resources/mysql/v0.6.0.sql',
            'agent_bot/resources/sqlite/v0.6.0.sql',
            'agent_bot/database_upgrade.py',
            'agent_bot/resources/mysql/v0.5.9.sql',
            'agent_bot/resources/sqlite/v0.5.9.sql',
            'agent_bot/plugin_cli.py',
            'agent_bot/plugins/comfy/__init__.py',
            'agent_bot/plugins/comfy/plugin.py',
            'agent_bot/plugins/gpt_sovits/__init__.py',
            'agent_bot/plugins/gpt_sovits/plugin.py',
            'agent_bot/media/speech.py',
            'agent_bot/sql_scripts.py',
            'agent_bot/resources/mysql/v0.5.7.sql',
            'agent_bot/resources/sqlite/v0.5.7.sql',
            'agent_bot/resources/UPGRADE-AUTOMATIC.md',
            'agent_bot/plugins/bilibili/plugin.py',
            'agent_bot/plugins/bilibili/tools.py',
            'agent_bot/resources/UPGRADE-BILIBILI.md',
            "agent_bot/ai/model_reference.py",
            "agent_bot/integrations/model_identity_migration.py",
            "agent_bot/resources/script/mysql/v0.5.5.sql",
            "agent_bot/resources/script/sqlite/v0.5.5.sql",
            "agent_bot/resources/UPGRADE-MODEL-IDENTITY.md",
            "agent_bot/memory/contracts.py",
            "agent_bot/memory/embeddings.py",
            "agent_bot/integrations/memory_migration.py",
            "agent_bot/resources/UPGRADE-MEMORY-LIFECYCLE.md",
            "agent_bot/__main__.py",
            "agent_bot/application.py",
            "agent_bot/ai/service.py",
            "agent_bot/ai/call_records.py",
            "agent_bot/record_migration.py",
            "agent_bot/session_context.py",
            "agent_bot/session_delivery.py",
            "agent_bot/session_schema.py",
            "agent_bot/session_migration.py",
            "agent_bot/integrations/tagged_memory_migration.py",
            "agent_bot/agent/model_routing.py",
            "agent_bot/admin/streaming.py",
            "agent_bot/resources/agent_bot_init.sql",
            "agent_bot/resources/agent_bot_init.sqlite.sql",
            "agent_bot/resources/agent_bot_queue_init.sqlite.sql",
            "agent_bot/static_config.py",
            "agent_bot/database.py",
            "agent_bot/sqlite_database.py",
            "agent_bot/database_cli.py",
            "agent_bot/jobs/service.py",
            "agent_bot/jobs/store.py",
            "agent_bot/jobs/tools.py",
            "agent_bot/ai/auto_speak.py",
            "agent_bot/ai/auto_speak_records.py",
            "agent_bot/media/service.py",
            "agent_bot/media/store.py",
            "agent_bot/admin/media_routes.py",
            "agent_bot/agent/service.py",
            "agent_bot/static/index.html",
            "agent_bot/bot_cli.py",
            "agent_bot/runtime_fields.py",
            "agent_bot/napcat/payload.py",
            "agent_bot/napcat/supervisor.py",
            "agent_bot/napcat/node_entry.cjs",
            "agent_bot/napcat/webui.py",
            "agent_bot/resources/template.json",
        }
        missing = required - set(names)
        if missing:
            raise ValueError(f"wheel resources missing: {sorted(missing)}")
        source = archive.read('agent_bot/database_upgrade.py').decode('utf-8')
        catalog = next(node.value for node in ast.parse(source).body
                       if isinstance(node, ast.Assign)
                       and any(isinstance(target, ast.Name) and target.id == 'MIGRATIONS'
                               for target in node.targets))
        for item in catalog.elts:
            release = ast.literal_eval(item.args[0])
            if not re.fullmatch(r"\d+\.\d+\.\d+(?:\.\d+)?", release):
                raise ValueError(f"wheel migration version must be stable: {release}")
            for backend, index in (("mysql", 2), ("sqlite", 3)):
                relative, _, section = ast.literal_eval(item.args[index]).partition('#')
                if relative != f"{backend}/v{release}.sql":
                    raise ValueError(f"wheel migration resource version mismatch: {relative}")
                # 与运行时 Path.read_text 一致处理换行，Windows 打包不能误报片段缺失。
                script = archive.read('agent_bot/resources/' + relative).decode('utf-8').replace(
                    '\r\n', '\n',
                )
                read_sql_section(script, section)
        unexpected_sql = {name for name in names if name.endswith(".sql")} - required
        if unexpected_sql:
            raise ValueError(f"wheel contains unregistered SQL: {sorted(unexpected_sql)}")
        if any(name.startswith("dispatch_chat/") for name in names):
            raise ValueError("wheel contains the retired dispatch_chat package")
        if not any(
            name.startswith("agent_bot/static/assets/") and name.endswith(".js") for name in names
        ):
            raise ValueError("wheel has no built browser application")
        forbidden = {
            ".env", ".venv", "__pycache__", "node_modules", ".idea", "AGENTS.md",
            ".superpowers", "data", "logs", "tts", "qa-media", "qa-tts",
            "runtime",
        }
        if any(
            forbidden.intersection(Path(name).parts)
            or Path(name).suffix.lower() in {".log", ".wav", ".pcm", ".sqlite", ".sqlite3", ".db"}
            or Path(name).name.endswith(("-wal", "-shm", "-journal"))
            or Path(name).name.startswith(".env")
            for name in names
        ):
            raise ValueError("wheel contains excluded local artifacts")
        sql = archive.read("agent_bot/resources/agent_bot_init.sql").decode("utf-8")
        if re.search(r"\bDROP\b", sql, flags=re.IGNORECASE):
            raise ValueError("initialization SQL contains destructive statements")
        # 新库只使用统一建表脚本，禁止混入修改旧表或业务数据的历史迁移。
        statements = re.sub(r"--[^\n]*|'(?:''|[^'])*'", "", sql)
        if re.search(r"(?:^|;)\s*(ALTER|TRUNCATE|INSERT|UPDATE|DELETE)\b", statements, re.I):
            raise ValueError("unified initialization SQL contains migration statements")
        transition = archive.read("agent_bot/resources/script/mysql/v0.5.5.sql").decode(
            "utf-8",
        ).replace("\r\n", "\n")
        agent_sql = read_sql_section(transition, "agent_bot_agent_init")
        if re.search(r"\bDROP\b", agent_sql, flags=re.IGNORECASE):
            raise ValueError("agent initialization SQL contains destructive statements")
        for name in (
            "agent_bot_media_init", "agentbot-schema-comments", "python-jobs-auto-speak",
        ):
            media_sql = read_sql_section(transition, name)
            if re.search(r"\b(DROP|TRUNCATE|DELETE\s+FROM)\b", media_sql, flags=re.IGNORECASE):
                raise ValueError("media SQL contains destructive statements")
            if not re.search(r"COMMENT\s+'[^']*[\u4e00-\u9fff]", media_sql):
                raise ValueError("media SQL has no Chinese comments")
        print(
            f"Wheel verified: {len(names)} entries, "
            "unified agent_bot and runtime/UI resources present."
        )


def main() -> None:
    """从命令行读取待检查产物路径。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wheel", type=Path)
    check(parser.parse_args().wheel)


if __name__ == "__main__":
    main()
