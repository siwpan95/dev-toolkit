---
name: photo-crawler
description: Maintain the photo image crawler (本 SKILL.md 所在仓库根, v14.1.0). Tkinter desktop image downloader with rich docs.
agent_created: true
---

# photo（简易图片爬虫）维护

## 概述
Tkinter 桌面图片爬虫 v14.1.0：输入 URL 解析并下载页面图片。文档极其完整：docs/RUNBOOK、CONFIG、CONTRIBUTING、CHANGELOG、ADR——改动前先读对应文档。

## 关键约定
- CrawlerConfig 是配置单一真相源（CONFIG.md 对照）
- .crawlerrc 持久化用户配置/主题/窗口状态
- 下载/预览缓存均有上限保护；统计口径"仅成功落盘才累加"

## 常用命令
- 测试见 docs/RUNBOOK.md（跑测试章节）
- GUI：python main.py（受管 venv）

## 已知陷阱
- 多线程：UI 经队列回传日志/进度（线程安全约定勿破坏）
- 文件名去重 + 非法字符清理 + 防目录穿越
