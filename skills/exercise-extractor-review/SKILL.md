---
name: exercise-extractor-review
description: 用 exercise_extractor 和自托管 PaddleOCR-VL 从教材、习题集、试卷 PDF 提取习题，再由当前 Agent 对照原文校对题干、公式、配图和原有答案。也适用于复核已有的提取结果。
---

# 提取与校对习题

## 提取初稿

1. 根据用户指定的类型或文档结构选择 `textbook`（讲解与习题并存的教材）、`exercise_book`（以习题为主的书）或 `exampaper`（按题型组织的试卷）。用户已经提供该 PDF 的提取结果时，直接复用对应的 Markdown、section JSON 和 `report.json`。
2. 在已配置的 `exercise_extractor` 项目目录运行 CLI。使用项目虚拟环境、已配置的自托管 PaddleOCR-VL 服务和已有 OCR 缓存。输出目录须为空或尚未创建。

   ```bash
   .venv/bin/python -m exercise_extractor \
     --input "$source_pdf" --doc_type "$doc_type" \
     --output "$draft_dir" --ocr_cache "$ocr_cache"
   ```

   CLI 默认连接 `http://127.0.0.1:8081/v1`。若部署地址不同，使用 `--vl_server_url`。教材和习题集还会走 `toc_forge` 目录识别，沿用已配置的目录模型服务。试卷跳过目录。审校由当前 Agent 执行，因此命令保持 `--review` 和 `--review-with-tools` 关闭。服务失败时，报告失败阶段和缺失配置。更换为云端正文 OCR 或另付费的审校 API 须由用户决定。

## 按证据校对

1. 先读 `report.json` 的各节小结和 section JSON 中的题数、题号、页码、`answer_match`、`review_warnings`。结合文档结构判断异常题号、可疑缺页、题干与解答串段以及答案错位。报告只覆盖已定位的章节，题量统计可能包括答案区条目。检查漏题时要对照原 PDF 的目录、习题标题或目标页。
2. 按节读取提取结果。优先复核公式易错、图表缺失、题号跳跃、选项不全、答案错位或跨页的题目。有文字层时先取相关页文本，仍有疑点时只渲染相关 PDF 页，必要时加相邻页。`exercises[].pages` 是从 1 开始的 PDF 页码，包含首尾，和印刷页码可能不同。`exercise_page_range` 的结束页是开区间。题目有 `bbox` 时可用它缩小查找范围。
3. 按清晰的原文证据修正 OCR、LaTeX、选项、题图引用、拆题和答案归属。保留印刷原题号，跨页时确认题干、解答和答案的归属。题干、解答过程和答案分别保存在 `content`、`solution_steps`、`answer`。只有原文确有的解答或答案才可补回。遇到看不清的内容、答案冲突或疑似原书错误，保留当前内容，记录章节、题号、PDF 页码与待确认事项。
4. 用户要求逐题核对时检查每一道题。常规校对可按疑点定位和抽查，并记录实际覆盖范围。收到用户已编辑的稿件时，以用户稿为主，原始 OCR 可提供遗漏的原有答案线索。

## 交付

- 保留提取初稿，在单独目录交付校对后的逐节 Markdown 和配套 JSON，除非用户只要求其中一种。已有题目的 `number`、`original_number`、`pages`、`bbox` 和 `question_type` 随题保留。简单文字修正直接更新对应题目字段，并同步 Markdown、JSON 中的章节文本。显示题号按各产物现有约定保留。
- 发生补题、拆题或合题时，可用公开接口 `reparse_exercises(section, markdown, doc_type=doc_type)` 辅助切分。用 JSON `content.original` 中的题号约定编写传入的 Markdown。重切后逐项检查题号及元数据归属，因为接口以题号匹配已有元数据，并会重置答案匹配状态。新增内容的页码和 `bbox` 只记录经核实的位置。题量或题号变化时同步更新结果目录里的统计。
- 交付前核对题数、题号和题干／解答／答案在两种输出中的一致性，验证改动涉及的配图引用可用。缓存中的本地配图若需随交付物分享，应复制相关图片并更新引用。汇报已校对范围、修改项及待确认事项。
