from pathlib import Path


def load_sql_statements(sql_path: Path) -> tuple[str, ...]:
    """
    读取 SQL 文件并拆分为可由 Alembic 逐条执行的语句。

    :param sql_path: SQL 文件路径。
    :return: 已移除建库、选库语句和单行注释的 SQL 语句。
    """
    sql_lines = []
    for line in sql_path.read_text(encoding="utf-8").splitlines():
        normalized_line = line.strip().lower()
        if (
            not normalized_line
            or normalized_line.startswith("--")
            or normalized_line.startswith("create database ")
            or normalized_line.startswith("use ")
        ):
            continue
        sql_lines.append(line)
    return tuple(statement.strip() for statement in "\n".join(sql_lines).split(";") if statement.strip())
