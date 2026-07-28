import re
from html.parser import HTMLParser
from urllib.parse import unquote, urlsplit


class _SourceHTMLParser(HTMLParser):
    """提取 HTML 资源地址和资源 ID。"""

    RESOURCE_ATTRIBUTES = {
        "a": {"href"},
        "audio": {"src"},
        "img": {"src"},
        "source": {"src"},
        "video": {"poster", "src"},
    }

    def __init__(self) -> None:
        """初始化资源解析结果容器。"""
        super().__init__(convert_charrefs=True)
        self.urls: set[str] = set()
        self.source_ids: set[int] = set()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """
        处理 HTML 开始标签。

        :param tag: 标签名称。
        :param attrs: 标签属性。
        :return: None。
        """
        attr_map = dict(attrs)
        source_id = attr_map.get("data-source-id")
        if source_id and source_id.isdigit():
            self.source_ids.add(int(source_id))
        for attribute in self.RESOURCE_ATTRIBUTES.get(tag.lower(), set()):
            value = attr_map.get(attribute)
            if value and SourceReferenceUtil.is_remote_url(value):
                self.urls.add(value.strip())


class SourceReferenceUtil:
    """解析正文资源地址并规范化 OSS 对象路径。"""

    MARKDOWN_LINK_PATTERN = re.compile(
        r"!?\[[^\]]*]\(\s*(?:<(?P<angle>https?://[^>]+)>|(?P<plain>https?://[^\s)]+))",
        re.IGNORECASE,
    )
    DEFAULT_RESOURCE_MARKERS = (
        "/default-avatar.",
        "/default-background.",
        "/default_album_cover.",
        "/default-album-cover.",
    )

    @classmethod
    def extract_urls(cls, content: str | None) -> set[str]:
        """
        提取 Markdown 与 HTML 正文中的远程资源地址。

        :param content: Markdown 或 HTML 正文。
        :return: 去重后的远程资源 URL 集合。
        """
        normalized_content = str(content or "")
        parser = _SourceHTMLParser()
        parser.feed(normalized_content)
        urls = set(parser.urls)
        for match in cls.MARKDOWN_LINK_PATTERN.finditer(normalized_content):
            url = match.group("angle") or match.group("plain")
            if url and cls.is_remote_url(url):
                urls.add(url.strip())
        return urls

    @staticmethod
    def extract_source_ids(content: str | None) -> set[int]:
        """
        提取 HTML 节点的 ``data-source-id``。

        :param content: HTML 或 Markdown 正文。
        :return: 正整数资源 ID 集合。
        """
        parser = _SourceHTMLParser()
        parser.feed(str(content or ""))
        return parser.source_ids

    @classmethod
    def object_key(cls, url: str | None) -> str | None:
        """
        从资源 URL 中提取稳定对象路径。

        默认头像、默认背景及默认图册封面属于系统资源，不返回对象路径。

        :param url: 完整 URL 或站内绝对路径。
        :return: OSS 对象路径；无法识别或属于默认资源时返回 None。
        """
        normalized_url = str(url or "").strip()
        if not normalized_url:
            return None
        path = unquote(urlsplit(normalized_url).path).strip("/")
        if not path:
            return None
        normalized_path = f"/{path.lower()}"
        if any(marker in normalized_path for marker in cls.DEFAULT_RESOURCE_MARKERS):
            return None
        return path

    @staticmethod
    def is_remote_url(url: str | None) -> bool:
        """
        判断地址是否为可持久化的远程 HTTP 资源。

        :param url: 待判断地址。
        :return: HTTP 或 HTTPS 地址返回 True。
        """
        return urlsplit(str(url or "").strip()).scheme.lower() in {"http", "https"}
