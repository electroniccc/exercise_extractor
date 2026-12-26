# 开发文档

[项目说明与安装](../README.md) · [English documentation](README_en.md) · [开发约定](../AGENTS.md)

| 文档 | 内容 |
|---|---|
| [模块结构与提取流程](architecture.md) | 模块职责、CLI 和流式管线、三类文档分支 |
| [题号切分、区域定位与答案规则](extraction-rules.md) | 题号、标题、公式、配图、表格、教材节尾与试卷、答案匹配 |
| [公共接口与数据结构](public-api.md) | Exercise/Section/Report、Python API、JSON 边界与 LLM 审校 |
| [OCR、缓存与图片存储](ocr-and-storage.md) | 后端、批处理补页、原子缓存、OSS/MinIO 与联调 |
| [运行与测试](development.md) | CLI、测试场景、输出保护、分析多进程与 UI 启动入口 |

## 专项设计记录

- [习题分析多进程设计](superpowers/specs/2026-11-13-parallel-exercise-analysis-design.md)
- [习题分析多进程实施计划](superpowers/plans/2026-11-13-parallel-exercise-analysis.md)

专项设计记录保留历史上下文；当前入口和行为以代码、README 与上述模块文档为准。
