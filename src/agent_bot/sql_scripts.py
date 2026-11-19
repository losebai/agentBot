"""读取版本 SQL 的指定迁移片段，并分割保留字符串语义的普通语句。"""

from pathlib import Path


def read_sql_file(path: Path) -> str:
    """按文件名后的 #片段名读取原始 SQL，保持已登记迁移的校验和。"""
    filename, separator, section = str(path).partition("#")
    script = Path(filename).read_text(encoding="utf-8")
    if not separator:
        return script
    return read_sql_section(script, section)


def read_sql_section(script: str, section: str) -> str:
    """从源码或发布归档的版本正文提取唯一片段，拒绝缺失和损坏边界。"""
    begin, end = f"-- BEGIN {section}\n", f"\n-- END {section}\n"
    if not section or script.count(begin) != 1 or script.count(end) != 1:
        raise ValueError(f"SQL 迁移片段缺失或重复：{section}")
    content, found, _ = script.partition(begin)[2].partition(end)
    if not found:
        raise ValueError(f"SQL 迁移片段边界顺序错误：{section}")
    return content


def split_sql(script: str) -> list[str]:
    """仅处理已登记的不含存储过程/触发器的增量，不扫描任意 SQL 目录。"""
    statements, current = [], []
    quote = None
    index = 0
    while index < len(script):
        char = script[index]
        following = script[index : index + 2]
        if quote:
            current.append(char)
            if char == "\\" and index + 1 < len(script):
                index += 1
                current.append(script[index])
            elif char == quote:
                if index + 1 < len(script) and script[index + 1] == quote:
                    index += 1
                    current.append(script[index])
                else:
                    quote = None
        elif following == "--":
            end = script.find("\n", index)
            index = len(script) if end < 0 else end
            current.append(" ")
        elif following == "/*":
            end = script.find("*/", index + 2)
            if end < 0:
                raise ValueError("unterminated SQL comment")
            index = end + 1
            current.append(" ")
        elif char in "'\"`":
            quote = char
            current.append(char)
        elif char == ";":
            if "".join(current).strip():
                statements.append("".join(current).strip())
            current = []
        else:
            current.append(char)
        index += 1
    if quote:
        raise ValueError("unterminated SQL string")
    if "".join(current).strip():
        statements.append("".join(current).strip())
    return statements
