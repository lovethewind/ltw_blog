from typing import Annotated

from pydantic import AfterValidator

MAX_NOTE_CONTENT_BYTES = 15 * 1024 * 1024


def validate_note_content_size(value: str) -> str:
    """
    按 UTF-8 字节数校验笔记正文大小。

    :param value: 笔记 Markdown 正文。
    :return: 已通过大小校验的正文。
    :raises ValueError: 正文超过 15 MiB 时抛出。
    """
    if len(value.encode("utf-8")) > MAX_NOTE_CONTENT_BYTES:
        raise ValueError("笔记正文不能超过 15 MiB")
    return value


NoteContent = Annotated[str, AfterValidator(validate_note_content_size)]
