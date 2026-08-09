# AI 资讯定时生成文章草稿

需求：网站文章较少，希望定时获取 AI 等最新资讯并生成文章；默认必须进入草稿箱，人工审核后再发布。

实现：`apps/scheduler/tasks/ai_news_generation.py` 解析 RSS/Atom，按原文链接去重，抓取原文并转换为中文 Markdown，写入 `t_article` 的草稿状态（`status=1`、`is_original=false`）。原文链接由文章页面展示，不在正文追加“参考来源”区块。通过 `optimize-with-llm` 配置控制是否调用模型，默认关闭；模型优化最多读取 6000 字符，输出控制在 500～900 字，超时或失败时回退到原文草稿。任务只允许通过已有 scheduler 的 `apps.scheduler.tasks.*` 白名单执行，不自动发布。

增强：RSS 摘要不足时，任务会请求原文页面并把正文 HTML 转为 Markdown，保留标题、加粗、链接、列表、引用和图片；默认不调用模型，直接将格式化原文写入草稿，开启 `optimize-with-llm` 后才进行模型优化。生成草稿时复用 `PictureUtil.get_random_img_url(with_thumb=True)` 写入随机封面和缩略图，并保留原文链接便于审核和追溯。

调度优化：按 feed 顺序边抓边生成，达到 `items-per-run` 后不再请求后续 feed；仍保留最多扫描 50 条资讯的保护上限。

原文抓取兼容：请求使用常见浏览器头并限制连接超时，完整读取 HTML 后再限制提取正文长度；日志记录状态码、最终地址、Content-Type 和响应大小。正文解析支持常见内容容器及 JSON-LD `articleBody`，动态 JS 渲染页面仍需浏览器渲染服务。

引用修复：HTML 的 `<blockquote><p>...</p></blockquote>` 转 Markdown 时，首个段落复用引用前缀，避免生成只有 `>` 的空引用行。

版权过滤：版权清理始终开启，不受 `check-copyright` 配置值影响（该字段仅兼容历史 Nacos 配置）；先移除末尾“相关文章”“相关阅读”或“热门文章”推荐区块，再检查正文末尾约 3000 个字符，命中版权声明时从声明开始删除后续内容后继续生成。最终仍只保存最多 12000 字符。

正文质量过滤：正文清理后少于 500 字的文章直接跳过；计算长度时会去掉 Markdown/HTML 图片标记，避免图片 URL 造成误判；不调用模型、不保存草稿，也不计入本次生成数量。

正文容器修复：解析器为所有 `article/main/section/div` 维护布尔容器栈，普通嵌套 `div` 关闭时不再误关闭外层正文容器；QbitAI 页面等复杂 DOM 的正文不会在首个图片或信息块后提前结束。

结构重构：AI 资讯编排由 `AiNewsGenerationTask`（`@Component`）负责，通过 `Autowired` 注入 `PictureUtil` 和公共 `SourceService`；公开函数 `generate_news_articles` 保持 scheduler 调用目标不变。`SourceService` 已从 `apps/web/service` 迁移到 `apps/base/service`，草稿保存事务内同步正文和随机封面资源引用。

配置放在 scheduler 对应的 Nacos YAML：

```yaml
app:
  scheduler:
    ai-news:
      enabled: false
      feeds:
        - https://example.com/ai/rss.xml
      user-id: 1
      category-id: 1
      tag-ids: []
      items-per-run: 1
      optimize-with-llm: false
      check-copyright: true # 兼容历史配置，版权清理始终执行
      timeout-seconds: 60
      llm:
        base-url: https://api.openai.com/v1
        api-key: your-api-key-in-nacos
        model: your-model
```

后台“定时任务”中创建任务，调用目标填写 `apps.scheduler.tasks.ai_news_generation.generate_news_articles`，例如每天 08:30 执行的 Cron 为 `0 30 8 * * *`；首次建议保持任务暂停，先手动执行确认草稿质量。
