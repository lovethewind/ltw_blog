import asyncio
import json
import re
from dataclasses import dataclass, replace
from html import unescape
from html.parser import HTMLParser
from json import JSONDecodeError
from typing import Any
from urllib.parse import urljoin
from xml.etree import ElementTree

import aiohttp
from sqlalchemy import select

from apps.base.core.depend_inject import Autowired, Component, GetBean, GetValue, logger
from apps.base.core.sqlalchemy.db_helper import db
from apps.base.enum.article import ArticleStatusEnum
from apps.base.enum.source import SourceOwnerTypeEnum
from apps.base.models.article import Article
from apps.base.service.source_service import SourceService
from apps.base.utils.picture_util import PictureUtil

DEFAULT_TIMEOUT_SECONDS = 60
DEFAULT_ITEMS_PER_RUN = 1
MAX_ITEMS_TO_SCAN = 50
MIN_SOURCE_CONTENT_CHARS = 500
MAX_SOURCE_CONTENT_CHARS = 12_000
MAX_LLM_SOURCE_CONTENT_CHARS = 6_000
REPRINT_NOTICE_TAIL_CHARS = 3_000
MAX_SOURCE_CONNECT_TIMEOUT_SECONDS = 15
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)
ARTICLE_REQUEST_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    "Cache-Control": "no-cache",
    "Pragma": "no-cache",
    "Upgrade-Insecure-Requests": "1",
    "User-Agent": USER_AGENT,
}


@dataclass(frozen=True, slots=True)
class NewsItem:
    """资讯源中的一条摘要。"""

    title: str
    link: str
    summary: str
    published_at: str
    source: str
    source_content: str = ""


@dataclass(frozen=True, slots=True)
class GeneratedArticle:
    """模型返回的文章主体。"""

    title: str
    content: str


@dataclass(frozen=True, slots=True)
class NewsGenerationSettings:
    """资讯文章生成任务配置。"""

    enabled: bool
    feed_urls: tuple[str, ...]
    user_id: int
    category_id: int
    tag_ids: tuple[int, ...]
    items_per_run: int
    llm_base_url: str
    llm_api_key: str
    llm_model: str
    timeout_seconds: int
    optimize_with_llm: bool = False
    # 兼容历史 Nacos 配置；版权清理由任务强制执行，不受此字段控制。
    check_copyright: bool = True

    @classmethod
    def from_mapping(cls, data: dict[str, Any]) -> "NewsGenerationSettings":
        """将 Nacos 配置转换为任务配置。"""
        llm = data.get("llm") or {}
        feed_urls = tuple(str(url).strip() for url in data.get("feeds", []) if isinstance(url, str) and url.strip())
        tag_ids = tuple(int(tag_id) for tag_id in data.get("tag-ids", []) if str(tag_id).strip())
        return cls(
            enabled=bool(data.get("enabled", False)),
            feed_urls=feed_urls,
            user_id=int(data.get("user-id", 0) or 0),
            category_id=int(data.get("category-id", 0) or 0),
            tag_ids=tag_ids,
            items_per_run=max(int(data.get("items-per-run", DEFAULT_ITEMS_PER_RUN) or DEFAULT_ITEMS_PER_RUN), 1),
            llm_base_url=str(llm.get("base-url", "")).strip(),
            llm_api_key=str(llm.get("api-key", "")).strip(),
            llm_model=str(llm.get("model", "")).strip(),
            timeout_seconds=max(
                int(data.get("timeout-seconds", DEFAULT_TIMEOUT_SECONDS) or DEFAULT_TIMEOUT_SECONDS), 5
            ),
            optimize_with_llm=bool(data.get("optimize-with-llm", False)),
            check_copyright=bool(data.get("check-copyright", True)),
        )


class _HTMLTextParser(HTMLParser):
    """将摘要中的 HTML 标签转换为纯文本。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


class _ArticleMarkdownParser(HTMLParser):
    """将文章正文 HTML 转换为 Markdown，并忽略页面外围内容。"""

    _CONTAINER_TAGS = frozenset({"article", "main", "section", "div"})
    _IGNORED_TAGS = frozenset({"aside", "footer", "form", "head", "nav", "noscript", "script", "style", "svg"})
    _CONTENT_MARKERS = frozenset({"article", "content", "entry", "main", "post", "story", "正文"})
    _BLOCK_TAGS = frozenset({"blockquote", "div", "h1", "h2", "h3", "h4", "h5", "h6", "li", "p", "pre", "section"})

    def __init__(self, source_url: str = "", require_container: bool = True) -> None:
        super().__init__(convert_charrefs=True)
        self.source_url = source_url
        self.require_container = require_container
        self.parts: list[str] = []
        self._ignored_depth = 0
        self._container_tags: list[bool] = []
        self._list_stack: list[tuple[str, int]] = []
        self._link_stack: list[str] = []
        self._pre_depth = 0
        self._blockquote_depth = 0

    @property
    def active(self) -> bool:
        return not self.require_container or any(self._container_tags)

    def _is_content_container(self, tag: str, attrs: list[tuple[str, str | None]]) -> bool:
        if tag in {"article", "main"}:
            return True
        if tag not in self._CONTAINER_TAGS:
            return False
        values = [value or "" for key, value in attrs if key.lower() in {"class", "id"}]
        attributes = " ".join(values).lower()
        return any(marker in attributes for marker in self._CONTENT_MARKERS)

    def _append(self, value: str) -> None:
        if self.active and not self._ignored_depth:
            self.parts.append(value)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        normalized_tag = tag.lower()
        if normalized_tag in self._IGNORED_TAGS:
            self._ignored_depth += 1
            return
        if self._ignored_depth:
            return
        if normalized_tag in self._CONTAINER_TAGS:
            # 普通 div 也要入栈，否则关闭它时会误关掉外层正文容器。
            self._container_tags.append(self._is_content_container(normalized_tag, attrs))
        if not self.active:
            return
        attributes = {key.lower(): value or "" for key, value in attrs}
        if normalized_tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            self._append(f"\n\n{'#' * int(normalized_tag[1])} ")
        elif normalized_tag in {"p", "div", "section"}:
            if self._blockquote_depth:
                # blockquote 已先写入引用前缀；首个段落直接接在前缀后，后续段落重新补前缀。
                if self.parts and self.parts[-1].endswith("> "):
                    return
                self._append("\n\n> ")
            else:
                self._append("\n\n")
        elif normalized_tag == "blockquote":
            self._blockquote_depth += 1
            self._append("\n\n> ")
        elif normalized_tag == "strong" or normalized_tag == "b":
            self._append("**")
        elif normalized_tag == "em" or normalized_tag == "i":
            self._append("*")
        elif normalized_tag == "br":
            self._append("\n")
        elif normalized_tag == "ul":
            self._list_stack.append(("ul", 0))
            self._append("\n")
        elif normalized_tag == "ol":
            self._list_stack.append(("ol", 1))
            self._append("\n")
        elif normalized_tag == "li":
            self._append("\n" + "  " * max(len(self._list_stack) - 1, 0))
            if self._list_stack and self._list_stack[-1][0] == "ol":
                kind, number = self._list_stack[-1]
                self._list_stack[-1] = (kind, number + 1)
                self._append(f"{number}. ")
            else:
                self._append("- ")
        elif normalized_tag == "pre":
            self._pre_depth += 1
            self._append("\n\n```\n")
        elif normalized_tag == "code" and not self._pre_depth:
            self._append("`")
        elif normalized_tag == "a":
            href = attributes.get("href", "")
            if href.lower().startswith(("javascript:", "data:")):
                href = ""
            href = urljoin(self.source_url, href) if href else ""
            self._link_stack.append(href)
            if href:
                self._append("[")
        elif normalized_tag == "img":
            src = attributes.get("src") or attributes.get("data-src")
            if src:
                src = urljoin(self.source_url, src)
                alt = attributes.get("alt", "").strip()
                self._append(f"\n\n![{alt}]({src})\n\n")

    def handle_data(self, data: str) -> None:
        if not self.active or self._ignored_depth:
            return
        if self._pre_depth:
            self._append(data)
            return
        text = re.sub(r"\s+", " ", unescape(data))
        if text.strip():
            self._append(text)

    def handle_endtag(self, tag: str) -> None:
        normalized_tag = tag.lower()
        if normalized_tag in self._IGNORED_TAGS:
            self._ignored_depth = max(self._ignored_depth - 1, 0)
            return
        if self._ignored_depth or not self.active:
            return
        if normalized_tag in {"strong", "b"}:
            self._append("**")
        elif normalized_tag in {"em", "i"}:
            self._append("*")
        elif normalized_tag == "a":
            href = self._link_stack.pop() if self._link_stack else ""
            if href:
                self._append(f"]({href})")
        elif normalized_tag == "code" and not self._pre_depth:
            self._append("`")
        elif normalized_tag == "pre":
            self._pre_depth = max(self._pre_depth - 1, 0)
            self._append("\n```\n")
        elif normalized_tag == "blockquote":
            self._blockquote_depth = max(self._blockquote_depth - 1, 0)
            self._append("\n\n")
        elif normalized_tag in {"ul", "ol"}:
            if self._list_stack:
                self._list_stack.pop()
            self._append("\n")
        elif normalized_tag in self._BLOCK_TAGS:
            self._append("\n\n")
        if normalized_tag in self._CONTAINER_TAGS and self._container_tags:
            self._container_tags.pop()

    def markdown(self) -> str:
        value = "".join(self.parts)
        value = re.sub(r"[ \t]+\n", "\n", value)
        value = re.sub(r"\n{3,}", "\n\n", value)
        return value.strip()


def _clean_text(value: str | None) -> str:
    """清理 HTML、实体和多余空白。"""
    parser = _HTMLTextParser()
    parser.feed(unescape(str(value or "")))
    return re.sub(r"\s+", " ", " ".join(parser.parts)).strip()


def _find_reprint_restriction_start(content: str) -> int | None:
    """返回正文末尾版权限制声明的起始位置。"""
    tail_start = max(0, len(content) - REPRINT_NOTICE_TAIL_CHARS)
    tail = content[tail_start:]
    patterns = (
        r"版权所有[\s\S]{0,160}(?:未经授权|未经许可)[\s\S]{0,160}(?:转载|使用)",
        r"(?:未经授权|未经许可)[\s\S]{0,160}(?:转载|使用)[\s\S]{0,80}(?:违者必究|追究|侵权)",
        r"(?:禁止转载|严禁转载|不得转载|谢绝转载)",
        r"违者必究",
        r"侵权必究",
    )
    for pattern in patterns:
        match = re.search(pattern, tail, flags=re.IGNORECASE)
        if match:
            return tail_start + match.start()
    return None


def _has_reprint_restriction_notice(content: str) -> bool:
    """判断正文末尾是否包含禁止转载或未经授权使用的声明。"""
    return _find_reprint_restriction_start(content) is not None


def _trim_reprint_restriction_content(content: str) -> str:
    """删除版权限制声明及其后面的内容。"""
    start = _find_reprint_restriction_start(content)
    if start is None:
        return content.strip()
    prefix = re.sub(r"[ \t*_`~]+\Z", "", content[:start])
    return prefix.rstrip()


def _trim_related_content(content: str) -> str:
    """删除正文末尾的相关文章、相关阅读或热门文章推荐区块。"""
    marker = re.compile(
        r"(?mi)^[ \t]*(?:#{1,6}[ \t]*)?(?:相关文章|相关阅读|热门文章)(?:推荐|列表|专区)?(?:[ \t：:、].*)?[ \t]*$"
    )
    match = marker.search(content)
    return content[: match.start()].rstrip() if match else content.strip()


def _content_length_without_images(content: str) -> int:
    """计算去除 Markdown/HTML 图片标记后的正文长度。"""
    text = re.sub(r"!\[[^\]]*\]\([^\n)]*\)", "", content)
    text = re.sub(r"!\[[^\]]*\]\[[^\]]*\]", "", text)
    text = re.sub(r"<img\b[^>]*>", "", text, flags=re.IGNORECASE)
    return len(text.strip())


def _extract_json_ld_article_body(html_text: str) -> str:
    """从 JSON-LD 中读取 articleBody。"""
    pattern = re.compile(
        r'<script\b[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
        flags=re.IGNORECASE | re.DOTALL,
    )
    bodies: list[str] = []

    def collect(value: Any) -> None:
        if isinstance(value, dict):
            article_body = value.get("articleBody")
            if isinstance(article_body, str) and article_body.strip():
                bodies.append(article_body)
            for child in value.values():
                collect(child)
        elif isinstance(value, list):
            for child in value:
                collect(child)

    for raw_json in pattern.findall(html_text):
        try:
            collect(json.loads(unescape(raw_json)))
        except JSONDecodeError:
            continue
    return max((_clean_text(body) for body in bodies), key=len, default="")


def extract_article_text(
    html_text: str,
    max_chars: int | None = MAX_SOURCE_CONTENT_CHARS,
    source_url: str = "",
) -> str:
    """提取正文并尽量保留标题、加粗、链接、列表和图片等 Markdown 格式。"""
    parser = _ArticleMarkdownParser(source_url=source_url, require_container=True)
    parser.feed(html_text)
    markdown = parser.markdown()
    if len(markdown) < 120:
        fallback_parser = _ArticleMarkdownParser(source_url=source_url, require_container=False)
        fallback_parser.feed(html_text)
        markdown = max(markdown, fallback_parser.markdown(), key=len)
    if len(markdown) < 120:
        markdown = max(markdown, _extract_json_ld_article_body(html_text), key=len)
    return markdown if max_chars is None else markdown[:max_chars].rstrip()


def _local_name(tag: str) -> str:
    """获取带命名空间 XML 标签的本地名。"""
    return tag.rsplit("}", 1)[-1].lower()


def _direct_child_text(element: ElementTree.Element, names: set[str]) -> str:
    """读取 XML 元素的直接子节点文本。"""
    for child in element:
        if _local_name(child.tag) in names:
            value = _clean_text("".join(child.itertext()))
            if value:
                return value
    return ""


def _entry_link(element: ElementTree.Element) -> str:
    """读取 RSS 文本链接或 Atom link href。"""
    links = [child for child in element if _local_name(child.tag) == "link"]
    for link in links:
        rel = (link.attrib.get("rel") or "alternate").lower()
        value = link.attrib.get("href") or _clean_text("".join(link.itertext()))
        if value and rel == "alternate":
            return value.strip()
    guid = _direct_child_text(element, {"guid", "id"})
    return guid.strip()


def parse_feed(xml_text: str, feed_url: str) -> list[NewsItem]:
    """解析 RSS 2.0 或 Atom 资讯源。"""
    root = ElementTree.fromstring(xml_text)
    source = _direct_child_text(root, {"title"})
    if not source:
        for child in root:
            if _local_name(child.tag) == "channel":
                source = _direct_child_text(child, {"title"})
                break
    entries = [element for element in root.iter() if _local_name(element.tag) in {"item", "entry"}]
    items: list[NewsItem] = []
    for entry in entries:
        title = _direct_child_text(entry, {"title"})
        link = _entry_link(entry)
        if not title or not link:
            continue
        summary = _direct_child_text(entry, {"description", "summary", "content"})
        published_at = _direct_child_text(entry, {"pubdate", "published", "updated"})
        items.append(
            NewsItem(
                title=title,
                link=link,
                summary=summary,
                published_at=published_at,
                source=source or feed_url,
            )
        )
    return items


def parse_llm_article(raw_content: str) -> GeneratedArticle:
    """解析模型返回的 JSON 文章。"""
    content = raw_content.strip()
    fenced = re.search(r"```(?:json)?\s*(.*?)```", content, flags=re.IGNORECASE | re.DOTALL)
    if fenced:
        content = fenced.group(1).strip()
    try:
        payload = json.loads(content)
    except JSONDecodeError:
        start, end = content.find("{"), content.rfind("}")
        if start < 0 or end <= start:
            raise ValueError("AI 返回内容不是有效 JSON") from None
        try:
            payload = json.loads(content[start : end + 1])
        except JSONDecodeError as exc:
            raise ValueError("AI 返回内容不是有效 JSON") from exc
    if not isinstance(payload, dict):
        raise ValueError("AI 返回内容必须是 JSON 对象")
    title = str(payload.get("title") or "").strip()
    article_content = str(payload.get("content") or "").strip()
    if not title or not article_content:
        raise ValueError("AI 返回内容缺少标题和正文")
    return GeneratedArticle(title=title, content=article_content)


def build_prompt(item: NewsItem) -> str:
    """构建资讯改写提示词。"""
    source_content = item.source_content[:MAX_LLM_SOURCE_CONTENT_CHARS]
    return f"""你是一名严谨的中文科技资讯编辑。请根据下面抓取到的原文正文和 RSS/Atom 摘要，写一篇适合博客发布的中文资讯文章。

要求：
1. 只使用给定材料中的事实，不要补造数字、人物、产品能力或发布日期；材料不足时使用谨慎表述。
2. 输出 500 至 900 字左右，简洁解释事件背景、核心信息和影响，不要扩写无关内容。
3. 结构包含“发生了什么”“为什么值得关注”“接下来关注什么”三个部分，必要时增加小标题。
4. 用 Markdown 正文，重新组织表达，不要整段照抄原文，不要声称这是原创研究。
5. 只能返回 JSON，不要 Markdown 代码围栏，格式必须是：{{"title":"文章标题","content":"Markdown 正文"}}。

资讯标题：{item.title}
资讯来源：{item.source}
发布时间：{item.published_at or "未知"}
资讯摘要：{item.summary or "暂无摘要，请仅根据标题进行谨慎概述。"}
原文正文：{source_content or "未能抓取到原文正文，请仅根据标题和摘要谨慎写作。"}
原文链接：{item.link}
"""


def build_article_content(article_content: str, item: NewsItem) -> str:
    """清理生成正文；原文链接由文章页面单独展示。"""
    return article_content.strip()


def build_direct_article(item: NewsItem) -> GeneratedArticle:
    """不调用模型，直接使用抓取到的原文正文生成文章主体。"""
    content = item.source_content.strip() or _clean_text(item.summary)
    if not content:
        content = "原文正文暂未获取，请通过页面中的原文链接查看完整内容。"
    return GeneratedArticle(title=item.title.strip(), content=content)


def _completion_url(base_url: str) -> str:
    """将 OpenAI 兼容 Base URL 转换为 chat completions 地址。"""
    normalized = base_url.rstrip("/")
    return normalized if normalized.endswith("/chat/completions") else f"{normalized}/chat/completions"


def _message_content(response_data: dict[str, Any]) -> str:
    """从 OpenAI 兼容响应中读取文本内容。"""
    choices = response_data.get("choices")
    if not isinstance(choices, list) or not choices:
        raise ValueError("AI 响应缺少 choices")
    message = choices[0].get("message") if isinstance(choices[0], dict) else None
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, list):
        content = "".join(str(item.get("text", "")) for item in content if isinstance(item, dict))
    if not isinstance(content, str) or not content.strip():
        raise ValueError("AI 响应缺少正文")
    return content


async def _fetch_feed(session: aiohttp.ClientSession, feed_url: str, timeout_seconds: int) -> list[NewsItem]:
    """请求并解析单个资讯源。"""
    try:
        async with session.get(
            feed_url,
            headers={"User-Agent": USER_AGENT},
            timeout=aiohttp.ClientTimeout(total=timeout_seconds),
        ) as response:
            if response.status >= 400:
                logger.warning(f"资讯源请求失败：{feed_url}，状态码 {response.status}")
                return []
            return parse_feed(await response.text(errors="replace"), feed_url)
    except Exception as exc:
        logger.warning(f"资讯源解析失败：{feed_url}，原因：{exc}")
        return []


async def _fetch_article_content(
    session: aiohttp.ClientSession,
    item: NewsItem,
    timeout_seconds: int,
) -> str:
    """抓取资讯原文正文；失败时返回空字符串并继续使用 RSS 摘要。"""
    try:
        async with session.get(
            item.link,
            headers=ARTICLE_REQUEST_HEADERS,
            allow_redirects=True,
            timeout=aiohttp.ClientTimeout(
                total=timeout_seconds,
                connect=min(timeout_seconds, MAX_SOURCE_CONNECT_TIMEOUT_SECONDS),
                sock_connect=min(timeout_seconds, MAX_SOURCE_CONNECT_TIMEOUT_SECONDS),
                sock_read=timeout_seconds,
            ),
        ) as response:
            if response.status >= 400:
                logger.warning(f"原文页面请求失败：{item.link}，最终地址={response.url}，状态码={response.status}")
                return ""
            raw_html = await response.read()
            html_text = raw_html.decode(response.charset or "utf-8", errors="replace")
            content = extract_article_text(html_text, max_chars=None, source_url=str(response.url))
            if not content:
                logger.warning(
                    f"原文页面未提取到正文：{item.link}，最终地址={response.url}，"
                    f"content-type={response.headers.get('Content-Type', '')}，响应字节数={len(raw_html)}"
                )
            content = _trim_related_content(content)
            content = _trim_reprint_restriction_content(content)
            return content[:MAX_SOURCE_CONTENT_CHARS].rstrip()
    except asyncio.TimeoutError:
        logger.warning(f"原文页面请求超时：{item.link}，超时时间={timeout_seconds}s")
        return ""
    except aiohttp.ClientError as exc:
        logger.warning(f"原文页面网络请求失败：{item.link}，原因={exc}")
        return ""
    except Exception as exc:
        logger.warning(f"原文页面抓取失败：{item.link}，原因：{exc}")
        return ""


async def _generate_article(
    session: aiohttp.ClientSession,
    item: NewsItem,
    settings: NewsGenerationSettings,
) -> GeneratedArticle:
    """调用 OpenAI 兼容接口生成文章。"""
    request_body = {
        "model": settings.llm_model,
        "temperature": 0.2,
        "messages": [
            {"role": "system", "content": "你只负责严谨的科技资讯编辑，不得编造事实。"},
            {"role": "user", "content": build_prompt(item)},
        ],
    }
    async with session.post(
        _completion_url(settings.llm_base_url),
        headers={
            "Authorization": f"Bearer {settings.llm_api_key}",
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
        },
        json=request_body,
        timeout=aiohttp.ClientTimeout(total=settings.timeout_seconds),
    ) as response:
        try:
            raw_response = await response.text(errors="replace")
            if response.status >= 400:
                raise RuntimeError(f"AI 接口请求失败，状态码 {response.status}")
            response_data = json.loads(raw_response)
        except Exception as exc:
            raise ValueError(f"AI 接口响应超时: {exc}")
        return parse_llm_article(_message_content(response_data))


async def _article_exists(source_link: str) -> bool:
    """按原文链接判断文章是否已经生成过。"""
    article_id = await db.model_first(
        select(Article.id).where(Article.original_url == source_link, Article.is_deleted.is_(False))
    )
    return article_id is not None


def _load_settings() -> NewsGenerationSettings:
    """读取任务配置；缺少配置时返回禁用状态。"""
    raw_config = GetValue("app.scheduler.ai-news") or {}
    if not isinstance(raw_config, dict):
        logger.warning("app.scheduler.ai-news 配置必须是对象")
        return NewsGenerationSettings.from_mapping({})
    return NewsGenerationSettings.from_mapping(raw_config)


@Component()
class AiNewsGenerationTask:
    """AI 资讯抓取、清理和文章草稿生成任务。"""

    picture_util: PictureUtil = Autowired()
    source_service: SourceService = Autowired()

    async def execute(self) -> int:
        """定时获取资讯并生成文章草稿。"""
        settings = _load_settings()
        if not settings.enabled:
            logger.info("AI 资讯文章任务未启用")
            return 0
        if not settings.feed_urls:
            logger.warning("AI 资讯文章任务未配置 feeds")
            return 0
        if not settings.user_id or not settings.category_id:
            logger.warning("AI 资讯文章任务缺少 user-id 或 category-id")
            return 0
        seen_links: set[str] = set()
        generated_count = 0
        scanned_count = 0
        async with aiohttp.ClientSession() as session:
            for feed_url in settings.feed_urls:
                if generated_count >= settings.items_per_run or scanned_count >= MAX_ITEMS_TO_SCAN:
                    break
                items = await _fetch_feed(session, feed_url, settings.timeout_seconds)
                for item in items:
                    if generated_count >= settings.items_per_run or scanned_count >= MAX_ITEMS_TO_SCAN:
                        break
                    scanned_count += 1
                    link = item.link.strip()
                    if not link or link in seen_links:
                        continue
                    seen_links.add(link)
                    if await _article_exists(link):
                        continue
                    try:
                        source_content = await _fetch_article_content(session, item, settings.timeout_seconds)
                        source_content = _trim_reprint_restriction_content(source_content)
                        content_length = _content_length_without_images(source_content)
                        if content_length < MIN_SOURCE_CONTENT_CHARS:
                            logger.info(f"AI 资讯正文少于 {MIN_SOURCE_CONTENT_CHARS} 字，跳过：{link}")
                            continue
                        generation_item = replace(item, source_content=source_content)
                        generated_article = build_direct_article(generation_item)
                        if settings.optimize_with_llm:
                            if not all((settings.llm_base_url, settings.llm_api_key, settings.llm_model)):
                                logger.warning(f"AI 资讯模型优化配置不完整，回退原文：{link}")
                            else:
                                try:
                                    generated_article = await _generate_article(session, generation_item, settings)
                                except Exception as exc:
                                    logger.warning(f"AI 资讯模型优化失败，回退原文：{link}，原因：{exc}")
                        article_id = await self._save_draft(generation_item, generated_article, settings)
                        generated_count += 1
                        logger.info(f"AI 资讯文章已保存为草稿：article_id={article_id}, source={link}")
                    except Exception as exc:
                        logger.warning(f"AI 资讯文章生成失败：{link}，原因：{exc}")
        logger.info(f"AI 资讯文章任务完成，本次生成草稿 {generated_count} 篇")
        return generated_count

    async def _save_draft(
        self,
        item: NewsItem,
        article: GeneratedArticle,
        settings: NewsGenerationSettings,
    ) -> int:
        """保存一篇生成文章草稿，并同步文章资源引用。"""
        cover, cover_thumb = await self._get_random_cover()
        record = Article(
            user_id=settings.user_id,
            title=article.title[:100],
            cover=cover,
            cover_thumb=cover_thumb,
            category_id=settings.category_id,
            tag_list=list(settings.tag_ids),
            attach_list=[],
            content=build_article_content(article.content, item),
            is_markdown=True,
            is_original=False,
            original_url=item.link[:512],
            status=ArticleStatusEnum.DRAFT.value,
        )
        async with db.atomic() as session:
            session.add(record)
            await session.flush()
            await self.source_service.sync_owner_references(
                SourceOwnerTypeEnum.ARTICLE,
                record.id,
                settings.user_id,
                SourceService.collect_reference_urls(
                    content=record.content,
                    explicit_references={"cover": [record.cover, record.cover_thumb]},
                ),
                session=session,
            )
        return record.id

    async def _get_random_cover(self) -> tuple[str, str]:
        """为自动生成的文章获取随机封面，失败时返回空地址。"""
        try:
            result = await self.picture_util.get_random_img_url(with_thumb=True)
        except Exception as exc:
            logger.warning(f"AI 资讯随机封面获取失败：{exc}")
            return "", ""
        if isinstance(result, tuple):
            cover, cover_thumb = result
            return str(cover or ""), str(cover_thumb or cover or "")
        cover = str(result or "")
        return cover, cover


async def generate_news_articles() -> int:
    """定时任务公开入口；具体编排由可注入任务类执行。"""
    return await GetBean(AiNewsGenerationTask).execute()


if __name__ == "__main__":
    from apps.scheduler.config.server_config import init_container_config

    init_container_config()

    asyncio.run(generate_news_articles())
