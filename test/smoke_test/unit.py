"""非场景单元测试（单行/字典结构的小断言，不抽成 txt）。"""

import json
import os
import re
import tempfile
from types import SimpleNamespace
from unittest.mock import Mock, patch

from .common import check, run_cli


def test_combine_section_pages_preserves_page_markers() -> None:
    from exercise_extractor.extraction import combine_section_pages

    with tempfile.TemporaryDirectory() as cache_dir:
        for page, content in ((4, "第一页面"), (5, "第二页面\n正文")):
            page_dir = os.path.join(cache_dir, f"page_{page}")
            os.makedirs(page_dir)
            with open(os.path.join(page_dir, "page.md"), "w", encoding="utf-8") as f:
                f.write(content)
            with open(os.path.join(page_dir, "page.json"), "w", encoding="utf-8") as f:
                f.write("{}")
            with open(os.path.join(page_dir, "READY"), "w", encoding="utf-8") as f:
                f.write("ready")

        section = {
            "title": "习题",
            "has_exercise": True,
            "exercise_page_range": [4, 6],
            "children": [],
        }
        combine_section_pages([section], cache_dir)
        check(
            "拼接缓存页精确保留页标与换行",
            section["exercise_content"]
            == "\n<!-- page: 4 -->\n第一页面\n\n<!-- page: 5 -->\n第二页面\n正文\n",
            repr(section["exercise_content"]),
        )


def test_analysis_job_matches_sequential_extractors() -> None:
    from copy import deepcopy

    from exercise_extractor.analysis import analyze_section, make_analysis_job, merge_analysis_result
    from exercise_extractor.extraction import extract_exercises as extract_textbook
    from exercise_extractor.exercise_book import extract_exercises as extract_book
    from exercise_extractor.exampaper import extract_exercises as extract_exam

    explicit = {
        "title": "习题 1-1",
        "has_exercise": True,
        "exercise_page_range": [10, 12],
        "boundary_page": 11,
        "boundary_title": "第二节",
        "exercise_content": "<!-- page: 10 -->\n## 习题 1-1\n1. 第一题\n\n<!-- page: 11 -->\n2. 第二题\n\n## 第二节\n9. 不属于本节\n",
        "children": [],
    }
    expected = deepcopy(explicit)
    extract_textbook([expected])
    actual = deepcopy(explicit)
    result = analyze_section(make_analysis_job(actual, "textbook"))
    merge_analysis_result(actual, result)
    check(
        "单节点课本分析保留边界页题目与页码",
        actual.get("exercises") == expected.get("exercises")
        and actual.get("exercises", [])[-1].get("pages") == [11, 11],
        repr(actual.get("exercises")),
    )

    implicit = {
        "title": "第一节",
        "has_exercise": True,
        "implicit": True,
        "exercise_page_range": [1, 2],
        "exercise_content": "介绍正文，没有习题编号。",
        "children": [],
    }
    result = analyze_section(make_analysis_job(implicit, "textbook"))
    retained = {**implicit, "children": []}
    kept = merge_analysis_result(retained, result)
    check("无题隐式节点返回丢弃结果", not kept)

    implicit_with_prefix = {
        "title": "习题",
        "has_exercise": True,
        "implicit": True,
        "exercise_page_range": [1, 2],
        "exercise_content": "9. 上节尾题\n\n## 第一节\n1. 本节题目\n",
        "children": [],
    }
    result = analyze_section(
        make_analysis_job(
            implicit_with_prefix,
            "textbook",
            parent_title="第一节",
        )
    )
    check(
        "隐式节尾分析使用父标题截掉前置旧题",
        len(result.patch.get("exercises", [])) == 1
        and result.patch["exercises"][0]["content"] == "本节题目",
        repr(result.patch.get("exercises")),
    )

    from exercise_extractor.analysis import analyze_tree

    tree = [{
        "title": "第一章",
        "has_exercise": False,
        "children": [{
            **implicit,
            "children": [{
                "title": "子习题",
                "has_exercise": True,
                "exercise_page_range": [2, 3],
                "exercise_content": "## 子习题\n1. 子节点题目\n",
                "children": [],
            }],
        }],
    }]
    analyze_tree(tree, "textbook")
    check(
        "丢弃隐式父节点后其有效子节点仍可访问",
        [child["title"] for child in tree[0]["children"]] == ["子习题"]
        and len(tree[0]["children"][0].get("exercises", [])) == 1,
    )

    book = {
        "title": "习题集",
        "has_exercise": True,
        "no_toc": True,
        "exercise_content": "## 第一章\n1. 第一题\n\n## 第二章\n1. 第二题\n",
        "children": [],
    }
    expected_book = deepcopy(book)
    extract_book([expected_book])
    actual_book = deepcopy(book)
    merge_analysis_result(actual_book, analyze_section(make_analysis_job(actual_book, "exercise_book")))
    check(
        "单节点无目录习题集分析保持分块与重编号",
        actual_book.get("exercises") == expected_book.get("exercises"),
    )

    exam = {
        "title": "试卷",
        "has_exercise": True,
        "exampaper": True,
        "exercise_content": "一、选择题\n1. 题目\nA.甲\nB.乙\n\n参考答案\n一、选择题\n1. B\n",
        "children": [],
    }
    expected_exam = deepcopy(exam)
    extract_exam([expected_exam])
    actual_exam = deepcopy(exam)
    merge_analysis_result(actual_exam, analyze_section(make_analysis_job(actual_exam, "exampaper")))
    check(
        "单节点试卷分析保留题型 section 与答案回填",
        actual_exam.get("exercises") == expected_exam.get("exercises")
        and actual_exam.get("children") == expected_exam.get("children"),
    )
    actual_exam_tree = [deepcopy(exam)]
    analyze_tree(actual_exam_tree, "exampaper")
    check(
        "试卷树分析生成的题型 section 不被重复清空",
        actual_exam_tree[0].get("children") == expected_exam.get("children")
        and actual_exam_tree[0].get("exercises") == expected_exam.get("exercises"),
    )


def test_spawn_analysis_scheduler() -> None:
    from exercise_extractor.analysis import AnalysisJob, iter_analysis_results

    def make_job(title: str) -> AnalysisJob:
        return AnalysisJob(
            doc_type="exercise_book",
            section={
                "title": title,
                "has_exercise": True,
                "exercise_content": f"## {title}\n1. {title} 的题目\n",
                "children": [],
            },
            path=title,
        )

    jobs = [make_job("第一节"), make_job("第二节"), make_job("第三节")]
    sequential = [(job.path, result.patch["exercises"]) for job, result in iter_analysis_results(jobs, 1)]
    parallel = [(job.path, result.patch["exercises"]) for job, result in iter_analysis_results(jobs, 2)]
    check(
        "spawn 分析按输入顺序返回且结果等价",
        parallel == sequential and [path for path, _ in parallel] == ["第一节", "第二节", "第三节"],
    )

    try:
        list(iter_analysis_results([AnalysisJob("textbook", {"title": "坏节点", "has_exercise": True, "exercise_content": None}, path="第一章/坏节点")], 2))
        error_path = ""
    except RuntimeError as exc:
        error_path = str(exc)
    check("spawn worker 异常保留章节路径", "第一章/坏节点" in error_path)

    created: list[str] = []

    def job_source():
        for index in range(10):
            title = f"第{index}节"
            created.append(title)
            job = make_job(title)
            if index:
                job.section["exercise_content"] = (
                    f"## {title}\n"
                    + "".join(f"{number}. 含计算负载的题目 {number}\n" for number in range(1, 5001))
                )
            yield job

    results = iter_analysis_results(job_source(), 2)
    first = next(results)
    results.close()
    check(
        "提前关闭分析生成器只预取有界窗口",
        first[0].path == "第0节" and len(created) <= 4,
        f"prefetched={len(created)}",
    )

    from exercise_extractor.api import extract_exercise

    try:
        extract_exercise("/tmp/not-opened.pdf", analysis_workers=0)
        api_validation = False
    except ValueError as exc:
        api_validation = "analysis_workers" in str(exc)
    check("公共 API 拒绝非正分析 worker 数", api_validation)


def test_analysis_worker_auto_threshold() -> None:
    from unittest.mock import patch

    import exercise_extractor.analysis as analysis
    from exercise_extractor.analysis import (
        AUTO_PARALLEL_THRESHOLD_BYTES,
        select_analysis_workers,
    )

    check(
        "自动选择对小于阈值的任务保持顺序执行",
        select_analysis_workers(None, AUTO_PARALLEL_THRESHOLD_BYTES - 1) == 1,
    )
    with patch.object(analysis, "default_analysis_workers", return_value=4):
        check(
            "未显式启用时即使大文档也保持顺序执行",
            select_analysis_workers(None, AUTO_PARALLEL_THRESHOLD_BYTES * 2) == 1,
        )
        check(
            "启用多进程且达到阈值后选择默认 worker 数",
            select_analysis_workers(
                None,
                AUTO_PARALLEL_THRESHOLD_BYTES,
                enabled=True,
            ) == 4,
        )
    check(
        "进程开关与阈值优先于 worker 数，1 始终顺序执行",
        select_analysis_workers(3, AUTO_PARALLEL_THRESHOLD_BYTES * 2) == 1
        and select_analysis_workers(
            3,
            AUTO_PARALLEL_THRESHOLD_BYTES,
            enabled=True,
        ) == 3
        and select_analysis_workers(
            1,
            AUTO_PARALLEL_THRESHOLD_BYTES * 2,
            enabled=True,
        ) == 1,
    )

    selected: list[int] = []

    def capture_scheduler(_jobs, workers):
        selected.append(workers)
        return iter(())

    with patch.object(analysis, "default_analysis_workers", return_value=4), \
        patch.object(analysis, "iter_analysis_results", side_effect=capture_scheduler):
        small = [{
            "title": "小节", "has_exercise": True,
            "exercise_content": "1. 小题", "children": [],
        }]
        large = [{
            "title": "大节", "has_exercise": True,
            "exercise_content": "x" * AUTO_PARALLEL_THRESHOLD_BYTES,
            "children": [],
        }]
        analysis.analyze_tree(small, "textbook")
        analysis.analyze_tree(large, "textbook", analysis_multiprocessing=True)
    check("分析管线默认关闭多进程，仅启用后按工作量选择", selected == [1, 4])


def test_spawn_pipeline_public_json_matches_sequential() -> None:
    from copy import deepcopy
    from exercise_extractor import pipeline
    from exercise_extractor.public_schema import public_section_from_node

    source_sections = [{
        "title": "第一章",
        "has_exercise": False,
        "children": [
            {
                "title": "习题 1-1",
                "has_exercise": True,
                "exercise_page_range": [1, 3],
                "children": [],
            },
            {
                "title": "习题 1-2",
                "has_exercise": True,
                "exercise_page_range": [2, 4],
                "children": [],
            },
        ],
    }]

    def combined(nodes, _cache_path):
        for node in nodes:
            if node.get("has_exercise"):
                node["exercise_content"] = (
                    f"## {node['title']}\n1. {node['title']} 第一题\n\n"
                    f"2. {node['title']} 第二题\n"
                )
            combined(node.get("children", []), _cache_path)

    def result_for(workers: int, input_path: str):
        args = SimpleNamespace(
            input=input_path,
            output=None,
            ocr_cache=os.path.dirname(input_path),
            doc_type="textbook",
            document_name="测试教材",
            analysis_workers=workers,
        )
        with patch.object(pipeline, "build_sections", return_value=deepcopy(source_sections)), \
            patch.object(pipeline, "create_ocr_pipeline", return_value=object()), \
            patch.object(pipeline, "ocr_pages"), \
            patch.object(pipeline, "combine_section_pages", side_effect=combined), \
            patch.object(pipeline.answers, "extract_and_match"), \
            patch.object(pipeline, "attach_exercise_bboxes"):
            tree = pipeline.run_pipeline(
                args,
                write_outputs_enabled=False,
                print_summary_enabled=False,
            )

        public = []

        def collect(nodes, path=""):
            for node in nodes:
                node_path = f"{path}/{node['title']}" if path else node["title"]
                section = public_section_from_node(
                    node, path=node_path, document_name="测试教材"
                )
                if section is not None:
                    public.append(section)
                collect(node.get("children", []), node_path)

        collect(tree)
        return public

    with tempfile.TemporaryDirectory() as tmp:
        input_path = os.path.join(tmp, "book.pdf")
        with open(input_path, "wb") as stream:
            stream.write(b"test pdf bytes")
        serial = result_for(1, input_path)
        parallel = result_for(2, input_path)
    check(
        "run_pipeline 的双 spawn worker 输出稳定顺序和公共 JSON",
        parallel == serial
        and [section["title"] for section in parallel]
        == ["习题 1-1", "习题 1-2"],
        repr(parallel),
    )


def test_spawn_semantic_document_chunks_match_sequential() -> None:
    from copy import deepcopy
    from exercise_extractor.analysis import analyze_tree
    from exercise_extractor.exampaper import extract_exercises as extract_exam
    from exercise_extractor.exercise_book import extract_exercises as extract_book

    book = [{
        "title": "全书习题",
        "has_exercise": True,
        "no_toc": True,
        "exercise_content": (
            "## 第一章\n习题 1. 第一章第一题\n练习 2. 第一章第二题\n"
            "## 第二章\n习题 1. 第二章第一题\n练习 2. 第二章第二题\n"
            "## 第三章\n1. 第三章第一题\n"
        ),
        "children": [],
    }]
    expected_book = deepcopy(book)
    extract_book(expected_book)
    serial_book = deepcopy(book)
    parallel_book = deepcopy(book)
    analyze_tree(serial_book, "exercise_book", 1)
    analyze_tree(parallel_book, "exercise_book", 2)
    check(
        "无目录多标题习题集 worker 1/2 结果相同",
        serial_book == expected_book and parallel_book == expected_book,
    )
    from exercise_extractor.analysis import make_analysis_jobs

    heading_job = next(make_analysis_jobs(book[0], "exercise_book", token=8))
    check(
        "无目录分块先归一习题与练习前缀",
        heading_job.section["exercise_content"].startswith("1. 第一章第一题")
        and heading_job.token == 8,
    )

    exam = [{
        "title": "试卷",
        "has_exercise": True,
        "exampaper": True,
        "exercise_page_range": [1, 5],
        "exercise_content": (
            "一、选择题\n1. 选出正确答案\nA.甲\nB.乙\n\n"
            "二、填空题\n1. 填写结果。\n\n"
            "参考答案\n一、选择题\n1. B\n二、填空题\n1. 2\n"
        ),
        "children": [],
    }]
    expected_exam = deepcopy(exam)
    extract_exam(expected_exam)
    serial_exam = deepcopy(exam)
    parallel_exam = deepcopy(exam)
    analyze_tree(serial_exam, "exampaper", 1)
    analyze_tree(parallel_exam, "exampaper", 2)
    check(
        "试卷题型分块并行后文末答案在父进程回填",
        serial_exam == expected_exam
        and parallel_exam == expected_exam
        and parallel_exam[0]["exercises"][0]["answer"] == "B",
    )


def test_streaming_spawn_order_close_and_output() -> None:
    from exercise_extractor import pipeline

    def make_sections():
        return [
            {"title": "重复标题", "marker": "甲", "has_exercise": True,
             "exercise_page_range": [1, 2], "children": []},
            {"title": "重复标题", "marker": "乙", "has_exercise": True,
             "exercise_page_range": [2, 3], "children": []},
        ]

    with tempfile.TemporaryDirectory() as tmp:
        input_path = os.path.join(tmp, "book.pdf")
        with open(input_path, "wb") as stream:
            stream.write(b"fake")
        with patch("exercise_extractor.pipeline.build_sections", return_value=make_sections()), \
            patch("exercise_extractor.pipeline.create_ocr_pipeline", return_value=object()), \
            patch("exercise_extractor.pipeline.ocr_pages"), \
            patch("exercise_extractor.pipeline.combine_section_pages", side_effect=lambda nodes, _path: [node.update(exercise_content=f"## {node['title']}\n1. {node['marker']} 的题目\n") for node in nodes if node.get("has_exercise")]), \
            patch("exercise_extractor.pipeline.attach_exercise_bboxes"):
            args = SimpleNamespace(
                input=input_path, output=None, ocr_cache=tmp,
                doc_type="exercise_book", analysis_workers=2,
            )
            iterator = pipeline.iter_sections(args)
            first = next(iterator)
            iterator.close()
            check(
                "并行流式提前关闭仅返回首节",
                first["exercises"][0]["content"] == "甲 的题目",
            )

        with patch("exercise_extractor.pipeline.build_sections", return_value=make_sections()), \
            patch("exercise_extractor.pipeline.create_ocr_pipeline", return_value=object()), \
            patch("exercise_extractor.pipeline.ocr_pages"), \
            patch("exercise_extractor.pipeline.combine_section_pages", side_effect=lambda nodes, _path: [node.update(exercise_content=f"## {node['title']}\n1. {node['marker']} 的题目\n") for node in nodes if node.get("has_exercise")]), \
            patch("exercise_extractor.pipeline.attach_exercise_bboxes"):
            args = SimpleNamespace(
                input=input_path, output=None, ocr_cache=tmp,
                doc_type="exercise_book", analysis_workers=2,
            )
            sections = list(pipeline.iter_sections(args))
        check(
            "并行流式重复标题仍按源节点顺序返回",
            [item["exercises"][0]["content"] for item in sections]
            == ["甲 的题目", "乙 的题目"],
        )

        output_dir = os.path.join(tmp, "out")
        unique_sections = [{
            "title": "第一节", "has_exercise": True,
            "exercise_page_range": [1, 2], "children": [],
        }]
        with patch("exercise_extractor.pipeline.build_sections", return_value=unique_sections), \
            patch("exercise_extractor.pipeline.create_ocr_pipeline", return_value=object()), \
            patch("exercise_extractor.pipeline.ocr_pages"), \
            patch("exercise_extractor.pipeline.combine_section_pages", side_effect=lambda nodes, _path: nodes[0].update(exercise_content="## 第一节\n1. 输出题\n")), \
            patch("exercise_extractor.pipeline.attach_exercise_bboxes"):
            args = SimpleNamespace(
                input=input_path, output=output_dir, ocr_cache=tmp,
                doc_type="exercise_book", analysis_workers=2,
            )
            written = list(pipeline.iter_sections(args, write_outputs_enabled=True))
        check(
            "并行流式写出使用来源文件名回退",
            len(written) == 1 and os.path.isfile(os.path.join(output_dir, "report.json")),
        )


def test_streaming_semantic_single_root_sections() -> None:
    from exercise_extractor import pipeline

    with tempfile.TemporaryDirectory() as tmp:
        input_path = os.path.join(tmp, "book.pdf")
        with open(input_path, "wb") as stream:
            stream.write(b"fake")
        args = SimpleNamespace(
            input=input_path, output=None, ocr_cache=tmp,
            doc_type="exercise_book", analysis_workers=2,
        )
        no_toc = [{
            "title": "全书习题", "has_exercise": True, "no_toc": True,
            "exercise_page_range": [1, 3], "children": [],
        }]

        def combine_book(nodes, _cache):
            nodes[0]["exercise_content"] = (
                "## 第一章\n1. 第一章题目\n\n## 第二章\n1. 第二章题目\n"
            )

        with patch.object(pipeline, "build_sections", return_value=no_toc), \
            patch.object(pipeline, "create_ocr_pipeline", return_value=object()), \
            patch.object(pipeline, "ocr_pages"), \
            patch.object(pipeline, "combine_section_pages", side_effect=combine_book), \
            patch.object(pipeline, "attach_exercise_bboxes"):
            book_sections = list(pipeline.iter_sections(args))
        check(
            "流式无目录习题集按已有标题边界分并行任务",
            len(book_sections) == 1
            and [item["content"] for item in book_sections[0]["exercises"]]
            == ["第一章题目", "第二章题目"],
        )

        args.doc_type = "exampaper"
        exam = [{
            "title": "试卷", "has_exercise": True, "exampaper": True,
            "exercise_page_range": [1, 4], "children": [],
        }]

        def combine_exam(nodes, _cache):
            nodes[0]["exercise_content"] = (
                "一、选择题\n1. 选择正确答案\nA.甲\nB.乙\n\n"
                "参考答案\n一、选择题\n1. B\n"
            )

        with patch.object(pipeline, "build_sections", return_value=exam), \
            patch.object(pipeline, "create_ocr_pipeline", return_value=object()), \
            patch.object(pipeline, "ocr_pages"), \
            patch.object(pipeline, "combine_section_pages", side_effect=combine_exam), \
            patch.object(pipeline, "attach_exercise_bboxes"):
            exam_sections = list(pipeline.iter_sections(args))
        check(
            "流式试卷按题型并行解析并回填文末答案",
            len(exam_sections) == 1
            and exam_sections[0]["title"] == "一、选择题"
            and exam_sections[0]["exercises"][0]["answer"] == "B",
        )


def test_unit_boundaries() -> None:
    from exercise_extractor.parse_md_exercises import (
        filter_exercises_by_section,
        normalize_section,
        split_solutions_for_section,
        split_exercises,
    )

    check("空内容返回空列表", split_exercises("") == [])
    exs = split_exercises("## 习题\n\n### 小节\n")
    check(
        "纯标题内容存为 preamble",
        len(exs) == 1 and exs[0]["number"] == "__preamble__",
    )
    exs = split_exercises("1. 题目\n\n3. 下一题\n")
    check("单段题号递增", [e["number"] for e in exs] == ["1", "3"])
    exs = split_exercises("2.5 是正文\n\n3. 下一题\n")
    check(
        "2.5 按两段式题号处理（已知权衡）",
        exs and exs[0]["number"] == "2.5",
    )
    exs = split_exercises("1. 一\n\n4—6. 二\n\n7. 三\n")
    check("区间题号 4-6", any(e.get("number") == "4-6" for e in exs))
    exs = split_exercises("1.1.1 证明：a\n\n1.1.2 证明：b\n")
    check("多级题号", [e["number"] for e in exs] == ["1.1.1", "1.1.2"])
    escaped_number = (
        "*10.* 证明前一题。\n\n**证**: 前一题的证明。\n\n"
        "11\\. 用拉贝判别法判别下列级数。\n\n**解**: 第十一题的解答。\n\n"
        "*12.* 证明后一题。\n"
    )
    exs = split_exercises(escaped_number, check_section_end=False)
    check(
        "Markdown 转义句点的题号仍独立切题并保留解答归属",
        [item["number"] for item in exs] == ["10", "11", "12"]
        and "第十一题的解答" in exs[1]["solution_steps"]
        and "第十一题" not in exs[0]["solution_steps"],
    )
    damaged_display_math = (
        "*8.* 利用级数收敛的必要条件，证明下列等式：\n\n"
        "**证**: 设 $u_n$ 为题目中的数列。\n\n"
        "$$\\frac{(n+1)^{n+1}}{[(n+1)! $$ }^2\\cdot\\frac{(n!)^2}{n^n}, $$\n\n"
        "故由柯西准则可知极限为零。\n\n"
        "9. 用积分判别法讨论下列级数的敛散性：\n\n"
        "(1) $\\sum \\frac{1}{n^2+1}$。\n"
    )
    exs = split_exercises(damaged_display_math, check_section_end=False)
    check(
        "OCR 多余显示公式定界符后仍切出递增的自然语言题号",
        [item["number"] for item in exs] == ["8", "9"]
        and exs[1]["content"].startswith("用积分判别法")
        and "\\sum" in exs[1]["content"],
    )
    e = split_exercises("1. 题目\n\n解 由题意可知…\n")[0]
    check("解+空格切分", e.get("solution_steps", "").startswith("由题意"))
    e = split_exercises("1. 求方程通解。\n\n解答. 将原方程变形为\n\n$$y=x+C$$\n")[0]
    check(
        "OCR 解答句号标记切分为解题过程",
        e["content"] == "求方程通解。" and "$$y=x+C$$" in e["solution_steps"],
    )
    e = split_exercises("1. 设…\n\n证明：结论成立。\n\n证明. 由已知…\n")[0]
    check(
        "证明多标记取最后",
        "结论成立" in e["content"]
        and e.get("solution_steps", "").startswith("由已知"),
    )
    e = split_exercises("1.1.1 证明： (a) x\n")[0]
    check("纯证明题题干保留", e.get("solution_steps", "") == "")
    check(
        "目录与 OCR 区间横线归一化",
        normalize_section("习题 1–5") == normalize_section("习题1-5"),
    )
    check(
        "LaTeX 小节名与 Unicode 符号可归一比较",
        normalize_section(r"$\alpha$ 习题") == normalize_section("α 习题"),
    )
    exs = split_exercises("## 习题1-5\n1. 一\n2. 二\n")
    check(
        "区间横线差异不误删习题",
        len(filter_exercises_by_section(exs, "习题 1–5")) == 2,
    )
    from exercise_extractor.extraction import extract_exercises

    section = {
        "title": "习题 1–5",
        "has_exercise": True,
        "exercise_content": "<!-- page: 60 -->\n## 习题1-5\n1. 一\n2. 二\n",
        "boundary_page": 60,
        "children": [],
    }
    extract_exercises([section])
    check(
        "区间横线差异不触发边界页误截断",
        len(section.get("exercises", [])) == 2,
    )
    proof_only = split_exercises(
        "1. 试证明：结论成立。\n证明：这是题目要求。\n",
        check_section_end=False,
        split_solutions=False,
    )
    split_solutions_for_section(proof_only, "习题", doc_type="textbook")
    check(
        "普通课本节不把单个证明误切成解答",
        proof_only[0]["solution_steps"] == ""
        and "证明：这是题目要求" in proof_only[0]["content"],
    )
    example = split_exercises(
        "1. 求结果。\n证明：由定义可得结果。\n",
        check_section_end=False,
        split_solutions=False,
    )
    split_solutions_for_section(example, "补充例题", doc_type="textbook")
    check(
        "例题节允许单个证明标记作为解答",
        example[0]["solution_steps"] == "由定义可得结果。",
    )
    example_number = split_exercises(
        "例 1.2 设函数连续。\n解：由定义可得。\n",
        check_section_end=False,
        split_solutions=False,
    )
    split_solutions_for_section(example_number, "习题", doc_type="textbook")
    check(
        "例题编号触发解答策略",
        example_number[0]["number"] == "例1.2"
        and example_number[0]["solution_steps"] == "由定义可得。",
    )
    mixed = split_exercises(
        "1. 题一\n解：过程一\n\n2. 题二\n无解答。\n\n3. 题三\n解答：过程三\n",
        check_section_end=False,
        split_solutions=False,
    )
    split_solutions_for_section(mixed, "习题 1", doc_type="exercise_book")
    check(
        "习题集按整节多数证据分离解答",
        mixed[0]["solution_steps"] == "过程一"
        and mixed[1]["solution_steps"] == ""
        and mixed[2]["solution_steps"] == "过程三",
    )
    book_proofs = split_exercises(
        "1. 证明：结论一。\n\n证明. 过程一。\n\n"
        "2. 证明：结论二。\n\n证法一．过程二。\n",
        check_section_end=False,
        split_solutions=False,
    )
    split_solutions_for_section(book_proofs, "习题 4.3", doc_type="exercise_book")
    check(
        "习题集题尾证明与证法分离",
        book_proofs[0]["content"] == "证明：结论一。"
        and book_proofs[0]["solution_steps"] == "过程一。"
        and book_proofs[1]["content"] == "证明：结论二。"
        and book_proofs[1]["solution_steps"] == "*法1* 过程二。",
    )
    check(
        "习题集题尾证明标记为证明题",
        all(e.get("question_type") == "proof" for e in book_proofs),
    )
    from exercise_extractor.exampaper import _split_section_exercises

    paper_proofs = _split_section_exercises(
        {
            "lines": [
                "1. 证明：结论一。",
                "证明. 过程一。",
                "2. 设 x。",
                "解：普通过程。",
            ],
            "question_type": "short_answer",
            "section_key": "三",
            "title": "三、解答题",
            "start_page": 1,
        }
    )
    check(
        "试卷题尾证明按题目单独标记",
        paper_proofs[0]["question_type"] == "proof"
        and paper_proofs[1]["question_type"] == "short_answer",
    )
    from exercise_extractor.parse_md_exercises import solution_starts_with_proof

    # 解析标记由试卷专用后处理拆分；这里验证原始“解析：证明”能被识别为
    # 证明型解答起点（完整流程会在 split_inline_answers 后写入 question_type）。
    check(
        "试卷解析以证明开头标记为证明题",
        solution_starts_with_proof("1. 题目。\n解析：证明这是证明过程。"),
    )
    from exercise_extractor.exampaper import _normalize_choice_markers

    check(
        "选择题选项标记统一为字母加点",
        _normalize_choice_markers("(A) 甲\n(B)．乙\nC) 丙\nD、丁")
        == "A. 甲\nB. 乙\nC. 丙\nD. 丁",
    )
    fill_numbered = _split_section_exercises(
        {
            "lines": ["11) 题11", "12）题12", "13) 题13", "4) 题14", "5）题15", "(6) 题16"],
            "question_type": "fill_in_blank",
            "section_key": "二、填空题",
            "title": "二、填空题",
            "start_page": 1,
        }
    )
    check(
        "填空题题号首位缺失时连续修复",
        [e["number"] for e in fill_numbered] == ["11", "12", "13", "14", "15", "16"],
    )
    escaped_number = _split_section_exercises(
        {
            "lines": [
                r"17\.（本题满分10分）",
                "",
                "计算 $x$。",
                "",
                "17. 解：",
                "过程。",
            ],
            "question_type": "short_answer",
            "section_key": "三",
            "title": "三、解答题",
            "start_page": 1,
        }
    )
    check(
        "试卷转义题号保留题干并合并重复解答题号",
        len(escaped_number) == 1
        and escaped_number[0]["content"] == "（本题满分10分）\n\n计算 $x$。"
        and escaped_number[0]["solution_steps"] == "过程。",
    )


def test_toc_and_boundaries() -> None:
    from exercise_extractor import exercise_book
    from exercise_extractor.extraction import build_section_tree, collect_pages_to_ocr
    from exercise_extractor.toc_detect import (
        is_answers_title,
        is_exercise_title,
        is_skippable_title,
        should_use_tail_search,
    )

    toc = [
        {"title": "Preface", "page_num": "x", "children": []},
        {
            "title": "1 Functions",
            "page_num": 7,
            "children": [
                {"title": "1.1 Ex", "page_num": 8, "children": []},
                {"title": "1.2 Ex", "page_num": 20, "children": []},
            ],
        },
    ]
    sections = build_section_tree(toc, doc_type="textbook", doc_page_count=500)
    check("罗马数字页码不崩溃", len(sections) >= 1)

    terminal_exercise_toc = [{
        "title": "第一章 函数",
        "page_num": 1,
        "children": [{"title": "习题1-1", "page_num": 8, "children": []}],
    }]
    terminal_sections = build_section_tree(
        terminal_exercise_toc, doc_type="textbook", doc_page_count=10
    )
    terminal_exercise = terminal_sections[0]["children"][0]
    check(
        "末尾习题节点无后续目录边界仍生成",
        terminal_exercise["exercise_page_range"] == [8, 11]
        and terminal_exercise.get("boundary_title") is None,
    )

    no_toc = exercise_book.build_exercise_book_sections([], 100)
    check(
        "习题集无目录→整本节点",
        len(no_toc) == 1
        and no_toc[0].get("no_toc")
        and no_toc[0]["exercise_page_range"] == [1, 101],
    )

    with tempfile.TemporaryDirectory() as tmp:
        os.makedirs(os.path.join(tmp, "page_1"))
        with open(os.path.join(tmp, "page_1", "page.md"), "w") as stream:
            stream.write("旧缓存")
        pages = collect_pages_to_ocr(
            [{"has_exercise": True, "exercise_page_range": [1, 3]}], tmp
        )
        check("缺少 READY 的旧缓存重新 OCR", pages == [1, 2], f"got {pages}")
        with open(os.path.join(tmp, "page_1", "page.json"), "w") as stream:
            json.dump({"parsing_res_list": []}, stream)
        with open(os.path.join(tmp, "page_1", "READY"), "w") as stream:
            stream.write("ready\n")
        pages = collect_pages_to_ocr(
            [{"has_exercise": True, "exercise_page_range": [1, 3]}], tmp
        )
        check("完整发布的页面命中缓存", pages == [2], f"got {pages}")

    check("答案标题识别", is_answers_title("第3章 习题答案"))
    check(
        "习题/补充例题识别",
        is_exercise_title("补充例题") and is_exercise_title("chapter 3 problems"),
    )
    check(
        "小结/参考书跳过",
        is_skippable_title("本章小结") and is_skippable_title("主要参考书"),
    )
    check("普通习题不跳过", not is_skippable_title("习题 1-1"))
    toc_no_ex = [
        {
            "title": "第1章",
            "page_num": 1,
            "children": [
                {"title": "1.1", "page_num": 1, "children": []},
                {"title": "1.2", "page_num": 5, "children": []},
            ],
        }
    ]
    check(
        "无习题目录→启用节尾搜索",
        should_use_tail_search(toc_no_ex, "textbook"),
    )
    toc_has_ex = [
        {
            "title": "第1章",
            "page_num": 1,
            "children": [
                {"title": "1.1", "page_num": 1, "children": []},
                {"title": "习题 1-1", "page_num": 3, "children": []},
                {"title": "1.2", "page_num": 5, "children": []},
                {"title": "习题 1-2", "page_num": 8, "children": []},
            ],
        }
    ]
    check(
        "习题目录已覆盖→关闭节尾搜索",
        not should_use_tail_search(toc_has_ex, "textbook"),
    )


def test_solution_format_normalization() -> None:
    from exercise_extractor.parse_md_exercises import (
        split_exercises,
        split_solutions_for_section,
    )
    from exercise_extractor.postprocess import render_exercise_markdown
    from exercise_extractor.review import review_basic

    proof = split_exercises(
        "*1.* 证明函数连续。\n\n**证**: 由定义可得函数连续。",
        split_solutions=False,
    )
    split_solutions_for_section(proof, "习题", force=True)
    proof_markdown = render_exercise_markdown({
        "title": "习题",
        "has_exercise": True,
        "children": [],
        "exercises": proof,
    })
    check(
        "标准 **证** 标记拆入证明题解答并保留证明题型",
        proof[0]["solution_steps"] == "由定义可得函数连续。"
        and proof[0].get("question_type") == "proof"
        and "**证**: 由定义可得函数连续。" in proof_markdown,
    )

    variants = split_exercises(
        "*1.* 求 $x$。\n\n解法1：代入条件得 $x=2$。\n\n"
        "解法2：由图像可知 $x=2$。",
        split_solutions=False,
    )
    split_solutions_for_section(variants, "习题", force=True)
    check(
        "多个解法保存在同一道题并规范化为法1法2",
        len(variants) == 1
        and variants[0]["solution_steps"]
        == "*法1* 代入条件得 $x=2$。\n\n*法2* 由图像可知 $x=2$。",
    )

    matched = {
        "exercises": [
            {
                "number": "1",
                "question": "证明函数连续。",
                "solution_steps": "**证**: 由定义可得函数连续。",
                "answer": "",
            },
            {
                "number": "2",
                "question": "求 $x$。",
                "solution_steps": "解法1：代入条件得 $x=2$。\n\n解法2：由图像可知 $x=2$。",
                "answer": "",
            },
        ]
    }
    client = Mock()
    client.chat.completions.create.side_effect = [
        SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(matched, ensure_ascii=False), tool_calls=[]))]),
        SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(matched, ensure_ascii=False), tool_calls=[]))]),
    ]
    section = {
        "document_name": "证明题与多解法",
        "title": "习题",
        "path": "习题",
        "has_exercise": True,
        "content": {"original": ""},
        "exercises": [
            # The OCR metadata may misclassify the question; an explicit **证**
            # marker returned by review must be allowed to correct it.
            {"number": "1", "content": "证明函数连续。", "question_type": "short_answer"},
            {"number": "2", "content": "求 $x$。", "question_type": "short_answer"},
        ],
    }
    reviewed = review_basic(section, source_markdown="当前手工编辑稿", client=client)
    visible = reviewed["content"]["basic_review"]
    check(
        "两轮 LLM 审校将证明和多个解法规范化到标准 Markdown",
        "**证**: 由定义可得函数连续。" in visible
        and "**解**: *法1* 代入条件得 $x=2$。\n\n*法2* 由图像可知 $x=2$。" in visible
        and len(reviewed["exercises"]) == 2
        and reviewed["exercises"][0]["question_type"] == "proof"
        and reviewed["exercises"][1]["solution_steps"].count("*法") == 2,
    )


def test_review_does_not_invent_answer_for_proof() -> None:
    from exercise_extractor.review import review_basic

    source = "1. 证明函数连续。\n\n**证**: 由定义可知函数连续，因此结论成立。"
    fabricated = {
        "exercises": [{
            "number": "1",
            "question": "证明函数连续。",
            "solution_steps": "由定义可知函数连续，因此结论成立。",
            "answer": "函数连续。",
        }]
    }
    client = Mock()
    client.chat.completions.create.side_effect = [
        SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(fabricated, ensure_ascii=False), tool_calls=[]))]),
        SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(fabricated, ensure_ascii=False), tool_calls=[]))]),
    ]
    section = {
        "document_name": "证明题",
        "title": "习题",
        "path": "习题",
        "has_exercise": True,
        "content": {"original": ""},
        "exercises": [{
            "number": "1",
            "content": "证明函数连续。",
            "question_type": "proof",
        }],
    }
    reviewed = review_basic(section, source_markdown=source, client=client)
    visible = reviewed["content"]["basic_review"]
    check(
        "证明过程末尾不被复制成额外答案",
        reviewed["exercises"][0]["solution_steps"] == "由定义可知函数连续，因此结论成立。"
        and reviewed["exercises"][0]["answer"] == ""
        and "**证**:" in visible
        and "**答**:" not in visible,
    )


def test_solution_marker_before_parenthesized_subquestion() -> None:
    from exercise_extractor.parse_md_exercises import split_exercises
    from exercise_extractor.review.basic_review import _remove_unexpected_answer_segments

    source = (
        "*1.* 求五个级数的和。\n\n"
        "解(1) 第一小问的解答。\n\n"
        "(2) 第二小问的解答。\n\n"
        "(3) 第三小问的解答。"
    )
    parsed = split_exercises(source, check_section_end=False)
    protected, removed = _remove_unexpected_answer_segments(
        source,
        "*1.* 求五个级数的和。\n\n**解**: (1) 第一小问的解答。\n\n"
        "(2) 第二小问的解答。\n\n(3) 第三小问的解答。",
        allow_relocation=True,
    )
    check(
        "解(1) 可识别为整题解答起点并保留后续小问",
        len(parsed) == 1
        and parsed[0]["content"] == "求五个级数的和。"
        and parsed[0]["solution_steps"]
        == "(1) 第一小问的解答。\n\n(2) 第二小问的解答。\n\n(3) 第三小问的解答。",
    )
    check(
        "单题的括号小问不会被答案保护逻辑误拆或删除",
        removed == 0
        and all(
            part in protected
            for part in ("(1) 第一小问的解答。", "(2) 第二小问的解答。", "(3) 第三小问的解答。")
        ),
    )


def test_numbered_solution_steps_do_not_become_exercises() -> None:
    from exercise_extractor.parse_md_exercises import split_exercises

    markdown = (
        "*1.* 第一题。\n\n"
        "*2.* 求曲面面积。\n\n"
        "**解**: 1. 由定义得到投影区域。\n"
        "2. 锥面取偏导数。\n"
        "3. 求面积元因子 $\\sqrt{2}$。\n"
        "4. 计算面积 $2\\pi$。\n\n"
        "*3.* 求均匀薄板重心。\n\n"
        "**解**: 根据对称性计算。"
    )
    parsed = split_exercises(markdown, check_section_end=False)
    check(
        "解答中的数字步骤不吞并下一道题",
        len(parsed) == 3
        and parsed[1]["content"] == "求曲面面积。"
        and "3. 求面积元因子" in parsed[1]["solution_steps"]
        and parsed[2]["content"] == "求均匀薄板重心。",
    )


def test_answers_match() -> None:
    import exercise_extractor.answers as answers

    from exercise_extractor.answers import (
        _effective_answer_count,
        extract_chapter_number,
        fill_exercise_answers,
        match_answer_sections,
    )

    check("章号提取", extract_chapter_number("第一篇 › 第1章") == 1)
    check("§ 标签提取", extract_chapter_number("§2.3") == 2)
    check("习题号提取", extract_chapter_number("习题 9-2") == 9)
    check("空标题章号", extract_chapter_number(None) is None)
    secs = [
        {
            "title": "第1章 习题",
            "has_exercise": True,
            "children": [],
            "exercises": [
                {
                    "number": "1",
                    "content": "一",
                    "answer": "内联答案",
                    "solution_steps": "",
                },
                {"number": "2", "content": "二", "answer": "", "solution_steps": ""},
                {"number": "3", "content": "三", "answer": "", "solution_steps": ""},
                {"number": "4", "content": "四", "answer": "", "solution_steps": ""},
                {"number": "5", "content": "五", "answer": "", "solution_steps": ""},
            ],
        }
    ]
    ans_match = [
        {
            "title": "第1章",
            "answers": [
                {"number": "1", "content": "答一", "separator": "."},
                {"number": "2", "content": "答二", "separator": "."},
                {"number": "3", "content": "答三", "separator": "."},
                {"number": "4-5", "content": "答四五", "separator": "."},
            ],
        }
    ]
    match_answer_sections(ans_match, secs)
    check(
        "答案块匹配+题数校验",
        ans_match[0].get("matched_title") == "第1章 习题"
        and ans_match[0].get("count_match") is True
        and _effective_answer_count(ans_match[0]["answers"]) == 5,
    )
    fill_exercise_answers(secs)
    exs = secs[0]["exercises"]
    check("逐题回填", exs[1]["answer"] == "答二")
    check(
        "区间答案展开回填",
        exs[3]["answer"] == "答四五" and exs[4]["answer"] == "答四五",
    )
    check("已有内联答案不被覆盖", exs[0]["answer"] == "内联答案")

    from exercise_extractor import match_answers

    mixed_sections = [
        {
            "title": "思考题",
            "path": "第一章/思考题",
            "has_exercise": True,
            "children": [],
            "exercises": [
                {"number": str(i), "original_number": str(i), "content": f"思考{i}", "answer": ""}
                for i in (1, 2)
            ],
        },
        {
            "title": "习题",
            "path": "第一章/习题",
            "has_exercise": True,
            "children": [],
            "exercises": [
                {"number": str(i), "original_number": str(i), "content": f"习题{i}", "answer": ""}
                for i in (1, 2, 3)
            ],
        },
    ]
    chapter_answers = [
        {
            "title": "第一章",
            "answers": [
                {"number": str(i), "content": f"习题答案{i}"} for i in (1, 2)
            ],
        }
    ]
    from copy import deepcopy

    generic_answer_sections = deepcopy(mixed_sections)
    match_answer_sections(
        chapter_answers, mixed_sections, source_title="习题答案"
    )
    fill_exercise_answers(mixed_sections)
    check(
        "习题答案不匹配到先出现的思考题",
        mixed_sections[0]["exercises"][0]["answer"] == ""
        and mixed_sections[0].get("answer_match", {}).get("matched") is not True
        and mixed_sections[1]["exercises"][0]["answer"] == "习题答案1"
        and mixed_sections[1]["answer_match"]["matched"] is True,
    )
    generic_answers = [
        {
            "title": "第一章",
            "answers": [
                {"number": str(i), "content": f"参考答案{i}"} for i in (1, 2)
            ],
        }
    ]
    match_answer_sections(
        generic_answers, generic_answer_sections, source_title="参考答案"
    )
    check(
        "泛化参考答案同章优先匹配常规习题",
        generic_answer_sections[0].get("answer_match", {}).get("matched") is not True
        and generic_answer_sections[1].get("answer_match", {}).get("matched") is True,
    )

    stream_sections = deepcopy(generic_answer_sections)
    stream_targets = answers.collect_exercise_targets(stream_sections)
    stream_used: set[int] = set()
    stream_answers = [
        {
            "title": "第一章",
            "answers": [
                {"number": str(i), "content": f"流式答案{i}"} for i in (1, 2)
            ],
        }
    ]
    answers.match_section_answers(
        stream_answers,
        stream_targets,
        0,
        stream_used,
        source_title="习题答案",
    )
    answers.match_section_answers(
        stream_answers,
        stream_targets,
        1,
        stream_used,
        source_title="习题答案",
    )
    check(
        "逐节答案匹配不会把习题答案回填到思考题",
        stream_sections[0]["exercises"][0]["answer"] == ""
        and stream_sections[1]["exercises"][0]["answer"] == "流式答案1"
        and stream_used == {0},
    )

    # 流式/公共 JSON 匹配也必须把答案章节标题传到同一套类型约束中。
    mixed_public = [
        {
            "document_name": "测试书",
            "title": title,
            "path": f"第一章/{title}",
            "has_exercise": True,
            "exercises": [
                {
                    "number": str(i),
                    "original_number": str(i),
                    "content": f"{title}{i}",
                    "answer": "",
                    "solution_steps": "",
                    "question_type": "short_answer",
                    "pages": [],
                }
                for i in range(1, count + 1)
            ],
        }
        for title, count in (("思考题", 2), ("习题", 3))
    ]
    public_matched = match_answers(
        mixed_public,
        {
            "title": "参考答案",
            "answer_sections": chapter_answers,
        },
    )
    check(
        "公共 match_answers 泛化答案默认不匹配思考题",
        public_matched[0]["exercises"][0]["answer"] == ""
        and public_matched[0]["answer_match"]["matched"] is False
        and public_matched[1]["exercises"][0]["answer"] == "习题答案1",
    )

    public_section = {
        "document_name": "测试书",
        "title": "第1章习题",
        "path": "第一章/第1章习题",
        "has_exercise": True,
        "exercise_page_range": [1, 2],
        "implicit": False,
        "tail_search_used": False,
        "exercises": [
            {
                "number": "1",
                "content": "题目",
                "answer": "",
                "solution_steps": "",
                "question_type": "short_answer",
                "pages": [],
            }
        ],
    }
    answer_section = {
        "title": "习题答案",
        "answer_sections": [
            {"title": "第1章", "answers": [{"number": "1", "content": "答案"}]}
        ],
    }
    matched = match_answers([public_section], answer_section)
    check(
        "公共 match_answers 返回新 section list",
        matched[0]["exercises"][0]["answer"] == "答案"
        and matched[0]["answer_match"]["count_match"] is True
        and "children" not in matched[0]
        and public_section["exercises"][0]["answer"] == "",
    )


def test_html_tables() -> None:
    from exercise_extractor.html_tables import (
        detect_html_table,
        html_table_to_markdown,
    )

    good = "<table><tr><td>$x$</td><td>y</td></tr></table>"
    bad = "<table><tr><td>a<td>b</tr></table>"
    check("HTML 表格检测(闭合)", detect_html_table(good))
    check("HTML 表格检测(未闭合)", not detect_html_table(bad))
    md = html_table_to_markdown(good)
    check("HTML 表格转 markdown", "| $x$ | y |" in md)


def test_exercise_book_sections() -> None:
    from exercise_extractor import exercise_book

    sections_eb = exercise_book.build_exercise_book_sections(
        [
            {
                "title": "第1章",
                "page_num": 1,
                "children": [
                    {"title": "1.1", "page_num": 1, "children": []},
                    {"title": "1.2", "page_num": 4, "children": []},
                ],
            }
        ],
        10,
    )
    check(
        "习题集目录→叶子节",
        len(sections_eb) == 1 and len(sections_eb[0]["children"]) == 2,
    )
    check(
        "习题集末节延伸到文末",
        sections_eb[0]["children"][1]["exercise_page_range"] == [4, 11],
    )


def test_exampaper_build_node() -> None:
    from exercise_extractor import exampaper

    sections_ep = exampaper.build_exampaper_sections("2023年考研数学（一）真题", 4)
    check(
        "试卷整卷节点",
        len(sections_ep) == 1
        and sections_ep[0]["exampaper"]
        and sections_ep[0]["exercise_page_range"] == [1, 5],
    )


def test_exampaper_build_sections_uses_original_document_name() -> None:
    from types import SimpleNamespace
    from unittest.mock import patch

    from exercise_extractor import ocr

    document = SimpleNamespace(page_count=12, close=lambda: None)
    args = SimpleNamespace(
        input="/uploads/3f974ef05f6a3d262370fa46ac91adcf.pdf",
        source_type="pdf",
        doc_type="exampaper",
        document_name="a-level-cambridge-9709-11-june-2024",
    )
    with patch.object(ocr.pymupdf, "open", return_value=document):
        sections = ocr.build_sections(args)
    check(
        "试卷 section 标题使用原始文档名而非上传哈希",
        len(sections) == 1
        and sections[0]["title"] == "a-level-cambridge-9709-11-june-2024",
    )


def test_exampaper_output_sections() -> None:
    from exercise_extractor import exampaper

    node = {
        "title": "2025 真题",
        "has_exercise": True,
        "exampaper": True,
        "children": [],
        "exercise_page_range": [1, 5],
        "exercise_content": (
            "一、选择题\n1. 题一\n\n"
            "二、填空题\n11. 题二\n\n"
            "三、解答题\n17. 题三\n"
        ),
    }
    exampaper.extract_exercises([node])
    check(
        "试卷按题型生成独立 section",
        not node["has_exercise"]
        and [child["title"] for child in node["children"]]
        == ["一、选择题", "二、填空题", "三、解答题"]
        and [len(child["exercises"]) for child in node["children"]]
        == [1, 1, 1],
    )
    generic_paper_section = {
        "title": "Questions",
        "has_exercise": True,
        "exampaper": True,
        "children": [],
        "exercise_page_range": [1, 2],
        "exercises": [
            {"number": "1", "content": "Find x.", "answer": "", "solution_steps": ""}
        ],
    }
    from exercise_extractor.public_schema import public_section_from_node

    public = public_section_from_node(
        generic_paper_section,
        path="a-level-cambridge-9709-11-june-2024/Questions",
        document_name="a-level-cambridge-9709-11-june-2024",
    )
    check(
        "试卷通用 section 标题不拼接文档标题",
        public is not None
        and public["title"] == "Questions"
        and public["path"] == "a-level-cambridge-9709-11-june-2024/Questions",
    )
    bare_heading = {
        "title": "南京大学 851 真题",
        "has_exercise": True,
        "exampaper": True,
        "children": [],
        "exercise_page_range": [1, 4],
        "exercise_content": (
            "## 南京大学\n\n（1）第一道题\n\n（2）第二道题\n\n"
            "二、已知连续时间信号 f(t)。\n（1）求原信号。\n（2）求变换。\n\n"
            "三、已知系统函数 H(s)，求系统响应。\n"
        ),
    }
    exampaper.extract_exercises([bare_heading])
    check(
        "试卷无题型标题时识别中文序号题目",
        [child["title"] for child in bare_heading["children"]]
        == ["一、简答题", "二", "三"]
        and [len(child["exercises"]) for child in bare_heading["children"]]
        == [2, 1, 1],
    )


def test_tail_search_title_stays_out_of_json() -> None:
    import tempfile

    from exercise_extractor.postprocess import write_outputs

    section = {
        "title": "1.1 Review of Functions",
        "has_exercise": True,
        "implicit": True,
        "tail_search_used": True,
        "children": [],
        "exercise_page_range": [17, 19],
        "exercises": [
            {
                "number": "1",
                "content": "题目",
                "answer": "",
                "solution_steps": "",
            }
        ],
    }
    with tempfile.TemporaryDirectory() as out_dir, tempfile.TemporaryDirectory() as md_dir:
        write_outputs([section], out_dir, md_dir)
        with open(os.path.join(out_dir, "17_1.1_Review_of_Functions.json"), encoding="utf-8") as f:
            payload = json.load(f)
        check(
            "节尾搜索 title 不写进 section JSON",
            payload["title"] == "1.1 Review of Functions"
            and payload["path"] == "1.1 Review of Functions"
            and payload["tail_search_used"] is True,
            payload.get("title"),
        )
        check(
            "节尾搜索后缀只保留在 markdown 文件名",
            os.path.exists(
                os.path.join(
                    out_dir,
                    "17_1.1_Review_of_Functions（节尾习题）.md",
                )
            ),
        )


def test_api_contract() -> None:
    """extract_exercise 返回迭代器，且入参校验在调用时立即执行。"""
    import inspect

    from exercise_extractor.api import (
        extract_exercise,
        extract_exercise_from_markdown,
    )

    params = inspect.signature(extract_exercise).parameters
    check(
        "API 暴露统一 OCR engine/device 参数",
        all(
            k in params
            for k in ("ocr_device", "ocr_engine")
        ),
    )
    check(
        "API 暴露目录 OCR 专用 engine/device 参数",
        "toc_ocr_device" in params and "toc_ocr_engine" in params,
    )
    check(
        "新增目录 OCR 参数不改变旧位置参数顺序",
        list(params)[-2:] == ["toc_ocr_engine", "toc_ocr_device"],
    )
    check(
        "API 不暴露旧 toc_device/toc_engine 别名",
        "toc_device" not in params and "toc_engine" not in params,
    )
    check("API 不再要求 source_type", "source_type" not in params)
    check(
        "API 不保留旧版 vl 参数",
        "vl_server_url" not in params and "vl_model" not in params,
    )
    check(
        "API 暴露 toc_forge vLLM 配置",
        all(k in params for k in ("toc_vllm_name", "toc_api_base_url", "toc_api_key")),
    )
    check(
        "API 支持图片输入",
        "image" in __import__(
            "exercise_extractor.api", fromlist=["SUPPORTED_SOURCE_TYPES"]
        ).SUPPORTED_SOURCE_TYPES,
    )
    markdown_sections = list(
        extract_exercise_from_markdown(
            "## 第一节 极限\n\n1. 求极限。\n\n答：0\n\n"
            "## 第二节 连续\n\n1. 判断连续性。\n",
            document_name="测试教材",
        )
    )
    check(
        "Markdown API 按标题返回独立 section",
        [item["title"] for item in markdown_sections] == ["第一节 极限", "第二节 连续"]
        and [len(item["exercises"]) for item in markdown_sections] == [1, 1]
        and markdown_sections[0]["document_name"] == "测试教材",
        str(markdown_sections),
    )
    check(
        "Markdown API 保留解答字段与纯题目 content",
        markdown_sections[0]["exercises"][0]["answer"] == "0"
        and "##" not in markdown_sections[0]["content"]["original"],
    )
    markdown_with_answers = list(
        extract_exercise_from_markdown(
            "## 习题\n\n1. 求结果。\n\n## 答案:\n\n"
            "一、填空题\n\n1. 0\n\n2. 1\n",
            doc_type="exercise_book",
        )
    )
    check(
        "Markdown API 将答案标题返回为答案 section",
        len(markdown_with_answers) == 2
        and markdown_with_answers[-1].get("is_answers") is True
        and markdown_with_answers[-1]["title"] == "答案:"
        and [len(block["answers"]) for block in markdown_with_answers[-1]["answer_sections"]]
        == [2],
        str(markdown_with_answers),
    )
    markdown_paper_sections = list(
        extract_exercise_from_markdown(
            "# 一、选择题\n\n1. 请选择正确答案。\n(A) 甲\n(B) 乙\n\n"
            "# 二、填空题\n\n2. 填空。\n",
            doc_type="exampaper",
            title="测试试卷",
        )
    )
    check(
        "Markdown API 复用试卷题型 section 切分",
        [item["title"] for item in markdown_paper_sections] == ["一、选择题", "二、填空题"]
        and [item["exercises"][0]["question_type"] for item in markdown_paper_sections]
        == ["single_choice", "fill_in_blank"],
        str(markdown_paper_sections),
    )
    from exercise_extractor.api import _prepare_source
    from exercise_extractor.ocr import build_sections
    from PIL import Image

    image_path = os.path.join(tempfile.gettempdir(), "exercise_extractor_test.png")
    Image.new("RGB", (32, 32), "white").save(image_path)
    try:
        image_args = SimpleNamespace(
            input=image_path,
            source_type="image",
            model_dir="/tmp/models",
            ocr_cache="/tmp/ocr-cache",
            doc_type="textbook",
        )
        image_nodes = build_sections(image_args)
        check(
            "图片输入建立单页习题节点",
            len(image_nodes) == 1
            and image_nodes[0]["exercise_page_range"] == [1, 2]
            and image_nodes[0]["has_exercise"],
        )
    finally:
        os.unlink(image_path)

    image_path2 = os.path.join(tempfile.gettempdir(), "exercise_extractor_test_2.png")
    Image.new("RGB", (32, 32), "white").save(image_path)
    Image.new("RGB", (48, 48), "white").save(image_path2)
    try:
        with tempfile.TemporaryDirectory() as image_cache:
            prepared, kind, cleanup = _prepare_source(
                [image_path, image_path2], image_cache
            )
            import pymupdf

            image_doc = pymupdf.open(prepared)
            prepared_again, kind_again, cleanup_again = _prepare_source(
                [image_path, image_path2], image_cache
            )
            check(
                "多图片输入合成为连续页面并命中缓存",
                kind == kind_again == "image"
                and image_doc.page_count == 2
                and prepared_again == prepared
                and not cleanup
                and not cleanup_again,
            )
            image_doc.close()
    finally:
        if os.path.exists(image_path):
            os.unlink(image_path)
        if os.path.exists(image_path2):
            os.unlink(image_path2)

    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
        f.write(b"%PDF-1.4 fake minimal")
        pdf = f.name
    try:
        gen = extract_exercise(pdf, model_dir="/tmp/models")
        check(
            "extract_exercise 返回迭代器",
            hasattr(gen, "__next__"),
            type(gen).__name__,
        )
        gen.close()
    finally:
        os.unlink(pdf)
    try:
        extract_exercise("/nonexistent.pdf", model_dir="/tmp/models")
        check("extract_exercise 入参校验即时抛错", False)
    except FileNotFoundError:
        check("extract_exercise 入参校验即时抛错", True)

    from unittest.mock import patch

    internal_nodes = [
        {
            "title": "第一章",
            "children": [
                {
                    "title": "习题一",
                    "has_exercise": True,
                    "exercise_page_range": [3, 4],
                    "_section_path": "第一章/习题一",
                    "exercises": [
                        {
                            "number": "1",
                            "content": "题目",
                            "answer": "",
                            "solution_steps": "",
                            "section": "第二章 随机变量及其分布",
                        }
                    ],
                }
            ],
        }
    ]
    no_exercise_node = {
        "title": "空习题节",
        "has_exercise": True,
        "exercises": [],
        "_section_path": "第一章/空习题节",
    }
    answer_node = {
        "title": "习题答案",
        "is_answers": True,
        "answer_sections": [],
        "_section_path": "答案/习题答案",
    }
    with patch(
        "exercise_extractor.api.iter_sections",
        return_value=iter(
            [
                no_exercise_node,
                answer_node,
                internal_nodes[0]["children"][0],
            ]
        ),
    ):
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
            f.write(b"%PDF-1.4 fake minimal")
            public_pdf = f.name
        try:
            sections = list(extract_exercise(public_pdf, model_dir="/tmp/models"))
        finally:
            os.unlink(public_pdf)
    check(
        "extract_exercise 过滤空 section 并保留答案 section",
        len(sections) == 2
        and sections[0]["is_answers"] is True
        and sections[1]["path"] == "第一章/习题一"
        and "children" not in sections[1],
    )
    check(
        "section JSON content 不重复携带小节标题",
        not sections[1]["content"]["original"].lstrip().startswith("## "),
    )


def test_exercise_bbox() -> None:
    """PaddleOCR parsing block 能映射为带页码的题目级 bbox。"""
    from exercise_extractor.exercise_bbox import (
        _normalize_match_text,
        attach_exercise_bboxes,
    )
    from exercise_extractor.latex_text import latex_to_unicode
    from exercise_extractor.ocr import _save_ocr_result
    from exercise_extractor.public_schema import public_section_from_node

    check(
        "pylatexenc 将 LaTeX 数学命令转换为 Unicode",
        "α" in latex_to_unicode(r"$\alpha + \beta$"),
    )
    check(
        "bbox 文本匹配统一 LaTeX 与 Unicode 数学符号",
        _normalize_match_text(r"速度 $\alpha$") == _normalize_match_text("速度 α"),
    )

    with tempfile.TemporaryDirectory() as cache_dir:
        raw_result = Mock()

        def save_markdown(*, save_path: str, **_kwargs) -> None:
            os.makedirs(os.path.dirname(save_path), exist_ok=True)
            with open(save_path, "w", encoding="utf-8") as file:
                file.write("1. 题目")

        def save_json(*, save_path: str, **_kwargs) -> None:
            with open(save_path, "w", encoding="utf-8") as file:
                json.dump({"parsing_res_list": []}, file)

        raw_result.save_to_markdown.side_effect = save_markdown
        raw_result.save_to_json.side_effect = save_json
        _save_ocr_result(raw_result, 2, cache_dir, "PaddleOCR-VL")
        check(
            "单页 OCR 同时缓存 Markdown 和原始 JSON",
            os.path.isfile(os.path.join(cache_dir, "page_2", "page.md"))
            and os.path.isfile(os.path.join(cache_dir, "page_2", "page.json"))
            and os.path.isfile(os.path.join(cache_dir, "page_2", "READY")),
        )

        page_dir = os.path.join(cache_dir, "page_3")
        os.makedirs(page_dir)
        with open(os.path.join(page_dir, "page.md"), "w", encoding="utf-8") as file:
            file.write("1. 求函数 $f(x)=x^2$ 的导数。")
        with open(os.path.join(page_dir, "page.json"), "w", encoding="utf-8") as file:
            json.dump(
                {
                    "parsing_res_list": [
                        {
                            "block_content": "1. 求函数 $f(x)=x^2$ 的导数。",
                            "block_bbox": [10, 20, 300, 90],
                        },
                        {
                            "block_content": "第二节 无关正文",
                            "block_bbox": [10, 100, 300, 140],
                        },
                    ]
                },
                file,
                ensure_ascii=False,
            )
        with open(os.path.join(page_dir, "READY"), "w", encoding="utf-8") as file:
            file.write("ready\n")
        node = {
            "title": "习题一",
            "has_exercise": True,
            "exercise_page_range": [3, 4],
            "exercises": [
                {
                    "number": "1",
                    "content": "求函数 $f(x)=x^2$ 的导数。",
                    "answer": "",
                    "solution_steps": "",
                    "pages": [3, 3],
                }
            ],
        }
        attach_exercise_bboxes([node], cache_dir)
        expected = [{"page": 3, "bbox": [10.0, 20.0, 300.0, 90.0]}]
        check("习题文本映射 OCR bbox", node["exercises"][0]["bbox"] == expected)
        public = public_section_from_node(node, document_name="测试书")
        check(
            "公共 Exercise JSON 保留固定 bbox 字段",
            public is not None and public["exercises"][0]["bbox"] == expected,
        )

        unmatched = {
            "title": "旧缓存",
            "has_exercise": True,
            "exercise_page_range": [4, 5],
            "exercises": [{"number": "1", "content": "题目", "pages": [4, 4]}],
        }
        attach_exercise_bboxes([unmatched], cache_dir)
        check(
            "缓存未完整发布时 bbox 为空",
            unmatched["exercises"][0]["bbox"] == [],
        )


def test_ocr_cache_concurrency() -> None:
    """相同 PDF 并发提取只生产一次，并且只发布完整页面缓存。"""
    from concurrent.futures import ThreadPoolExecutor
    import hashlib
    import threading
    import time
    from unittest.mock import patch

    import pymupdf

    from exercise_extractor.ocr import _save_ocr_result, ocr_pages
    from exercise_extractor.ocr_cache import page_cache_is_ready
    from exercise_extractor.utils import compute_file_hash

    with tempfile.TemporaryDirectory() as cache_dir:
        pdf_path = os.path.join(cache_dir, "same.pdf")
        document = pymupdf.open()
        document.new_page()
        document.save(pdf_path)
        document.close()
        with open(pdf_path, "rb") as stream:
            expected_hash = hashlib.sha256(stream.read()).hexdigest()[:32]
        check(
            "PDF 缓存 hash 使用 32 位",
            compute_file_hash(pdf_path) == expected_hash
            and len(compute_file_hash(pdf_path)) == 32,
        )

        markdown_path = os.path.join(cache_dir, expected_hash, "markdown")
        sections = [{"has_exercise": True, "exercise_page_range": [1, 2]}]
        args = SimpleNamespace(input=pdf_path, vl_model="PaddleOCR-VL")

        class Result:
            def save_to_markdown(self, *, save_path: str, **_kwargs) -> None:
                with open(save_path, "w", encoding="utf-8") as stream:
                    stream.write("1. 并发题目")

            def save_to_json(self, *, save_path: str, **_kwargs) -> None:
                with open(save_path, "w", encoding="utf-8") as stream:
                    json.dump({"parsing_res_list": []}, stream)

        class Pipeline:
            def __init__(self) -> None:
                self.calls = 0
                self.guard = threading.Lock()

            def predict_iter(self, images):
                with self.guard:
                    self.calls += 1
                time.sleep(0.1)
                return iter(Result() for _ in images)

        pipeline = Pipeline()
        barrier = threading.Barrier(2)

        def run() -> None:
            barrier.wait()
            ocr_pages(args, sections, markdown_path, pipeline)

        with patch("exercise_extractor.ocr.image_from_page", return_value=object()):
            with ThreadPoolExecutor(max_workers=2) as executor:
                futures = [executor.submit(run) for _ in range(2)]
                for future in futures:
                    future.result()
        check(
            "相同 PDF 并发 OCR 只生产一次",
            pipeline.calls == 1 and page_cache_is_ready(markdown_path, 1),
            f"calls={pipeline.calls}",
        )

        bad_result = Mock()

        def write_markdown(*, save_path: str, **_kwargs) -> None:
            with open(save_path, "w", encoding="utf-8") as stream:
                stream.write("2. 半成品")

        bad_result.save_to_markdown.side_effect = write_markdown
        bad_result.save_to_json.side_effect = ValueError("invalid json")
        try:
            _save_ocr_result(bad_result, 2, markdown_path, "PaddleOCR-VL")
            failed_atomically = False
        except ValueError:
            failed_atomically = not os.path.exists(
                os.path.join(markdown_path, "page_2")
            )
        check("JSON 写入失败不发布 Markdown 半成品", failed_atomically)


def test_declared_blank_pdf_page() -> None:
    """试卷明确标注的空白页不送入 OCR，也不触发空 Markdown 重试。"""
    from unittest.mock import patch

    import pymupdf

    from exercise_extractor.ocr import ocr_pages
    from exercise_extractor.ocr import _page_declared_blank
    from exercise_extractor.ocr_cache import page_cache_is_ready

    with tempfile.TemporaryDirectory() as cache_dir:
        pdf_path = os.path.join(cache_dir, "paper.pdf")
        doc = pymupdf.open()
        doc.new_page().insert_text((72, 72), "BLANK PAGE")
        doc.new_page().insert_text((72, 72), "1 Find the value of x.")
        doc.save(pdf_path)
        doc.close()
        markdown_path = os.path.join(cache_dir, "markdown")
        args = SimpleNamespace(input=pdf_path, vl_model="PaddleOCR-VL")
        sections = [{"has_exercise": True, "exercise_page_range": [1, 3]}]

        class Result:
            def save_to_markdown(self, *, save_path: str, **_kwargs) -> None:
                with open(save_path, "w", encoding="utf-8") as stream:
                    stream.write("1 Find the value of x.")

            def save_to_json(self, *, save_path: str, **_kwargs) -> None:
                with open(save_path, "w", encoding="utf-8") as stream:
                    json.dump({"parsing_res_list": []}, stream)

        pipeline = Mock()
        pipeline.predict_iter.side_effect = lambda images: iter(Result() for _ in images)
        with patch("exercise_extractor.ocr.image_from_page", return_value=object()):
            ocr_pages(args, sections, markdown_path, pipeline)
        check(
            "明确空白页跳过 OCR 并发布完整缓存",
            pipeline.predict_iter.call_count == 1
            and len(pipeline.predict_iter.call_args.args[0]) == 1
            and page_cache_is_ready(markdown_path, 1)
            and page_cache_is_ready(markdown_path, 2),
        )
        appendix = pymupdf.open()
        blank = appendix.new_page()
        blank.insert_text(
            (72, 72),
            "3\n9702/21/M/J/24\n© UCLES 2024\n[Turn over\nBLANK PAGE",
        )
        check("带翻页提示的空白页也不送 OCR", _page_declared_blank(blank))
        legal = appendix.new_page()
        legal.insert_text(
            (72, 72),
            "20\n9702/21/M/J/24\n© UCLES 2024\n"
            "Permission to reproduce items where third-party material is included.\n"
            "The publisher will be pleased to make amends.",
        )
        check("只有版权声明的尾页不送 OCR", _page_declared_blank(legal))
        appendix.close()


def test_ocr_page_batches() -> None:
    """较长试卷分批转图，限制一次交给 PaddleOCR 的页数。"""
    from unittest.mock import patch

    import pymupdf

    from exercise_extractor.ocr import ocr_pages
    from exercise_extractor.ocr_cache import page_cache_is_ready

    with tempfile.TemporaryDirectory() as cache_dir:
        pdf_path = os.path.join(cache_dir, "paper.pdf")
        doc = pymupdf.open()
        for _ in range(9):
            doc.new_page()
        doc.save(pdf_path)
        doc.close()
        markdown_path = os.path.join(cache_dir, "markdown")
        args = SimpleNamespace(input=pdf_path, vl_model="PaddleOCR-VL")
        sections = [{"has_exercise": True, "exercise_page_range": [1, 10]}]

        class Result:
            def save_to_markdown(self, *, save_path: str, **_kwargs) -> None:
                with open(save_path, "w", encoding="utf-8") as stream:
                    stream.write("1. Example")

            def save_to_json(self, *, save_path: str, **_kwargs) -> None:
                with open(save_path, "w", encoding="utf-8") as stream:
                    json.dump({"parsing_res_list": []}, stream)

        sizes: list[int] = []

        def predict(images):
            sizes.append(len(images))
            return iter(Result() for _ in images)

        pipeline = Mock()
        pipeline.predict_iter.side_effect = predict
        with patch("exercise_extractor.ocr.image_from_page", return_value=object()):
            ocr_pages(args, sections, markdown_path, pipeline)
        check("OCR 长卷四页一批", sizes == [4, 4, 1]
              and all(page_cache_is_ready(markdown_path, p) for p in range(1, 10)),
              str(sizes))


def test_answer_line_image_detection() -> None:
    """只遮盖成组的空白答题线，保留孤立横线和附近文字。"""
    import cv2
    import numpy as np

    from exercise_extractor.answer_lines import mask_answer_lines

    image = np.full((700, 900, 3), 255, dtype=np.uint8)
    cv2.putText(image, "Find x", (90, 80), cv2.FONT_HERSHEY_SIMPLEX, 1, (0, 0, 0), 2)
    cv2.line(image, (100, 120), (650, 120), (0, 0, 0), 2)
    for y in (250, 300, 350, 400):
        for x in range(100, 800, 10):
            cv2.line(image, (x, y), (x + 2, y), (0, 0, 0), 1)
    cleaned, count = mask_answer_lines(image)
    check(
        "图像答题线被遮盖且题干/孤立横线保留",
        count == 4
        and np.count_nonzero(cleaned[248:403, 100:800] < 200) == 0
        and np.array_equal(cleaned[50:130], image[50:130]),
    )


def test_answer_line_retry_decision() -> None:
    """只有异常重复的 OCR 内容才触发答题线重试。"""
    from exercise_extractor.answer_lines import is_repetition_garbage

    bad = "3. Find x.\n" + r"\(\begin{array}{l}\hline}" + (r" \ " * 150)
    check(
        "长重复 LaTeX 被识别为答题线乱码",
        is_repetition_garbage(bad),
    )
    check(
        "正常题干与少量公式不触发重试",
        not is_repetition_garbage("3. Find x. $x=2$\n" + "\n" * 20),
    )
    repeated_blocks = "Find the area of the triangle.\n" + (
        "$ \\begin{cases}\n\\text{己} \\\\\n\\text{己} \\\\\n\\end{cases} $\n" * 80
    )
    check("整块短 LaTeX 重复也识别为答题线乱码", is_repetition_garbage(repeated_blocks))


def test_ocr_retries_garbage_answer_lines() -> None:
    """OCR 乱码页重试遮线图；已有异常缓存也能被修复。"""
    import cv2
    import numpy as np
    import pymupdf
    from exercise_extractor.ocr import ocr_pages

    image = np.full((700, 900, 3), 255, dtype=np.uint8)
    cv2.putText(image, "Find x", (90, 80), cv2.FONT_HERSHEY_SIMPLEX, 1, (0, 0, 0), 2)
    for y in (250, 300, 350, 400):
        for x in range(100, 800, 10):
            cv2.line(image, (x, y), (x + 2, y), (0, 0, 0), 1)

    class Result:
        def __init__(self, text):
            self.text = text

        def save_to_markdown(self, *, save_path, **_kwargs):
            with open(save_path, "w", encoding="utf-8") as stream:
                stream.write(self.text)

        def save_to_json(self, *, save_path, **_kwargs):
            with open(save_path, "w", encoding="utf-8") as stream:
                json.dump({"parsing_res_list": []}, stream)

    bad = "3. Find x.\n" + (r" \ " * 150)
    good = "3. Find x.\n"
    with tempfile.TemporaryDirectory() as directory:
        pdf_path = os.path.join(directory, "paper.pdf")
        doc = pymupdf.open()
        doc.new_page()
        doc.save(pdf_path)
        doc.close()
        markdown_path = os.path.join(directory, "markdown")
        args = SimpleNamespace(input=pdf_path, vl_model="PaddleOCR-VL")
        sections = [{"has_exercise": True, "exercise_page_range": [1, 2]}]
        pipeline = Mock()
        calls = []

        def predict(images):
            calls.extend(images)
            return iter([Result(bad if len(calls) == 1 else good)])

        pipeline.predict_iter.side_effect = predict
        with patch("exercise_extractor.ocr.image_from_page", return_value=image):
            ocr_pages(args, sections, markdown_path, pipeline)
        page_markdown = os.path.join(markdown_path, "page_1", "page.md")
        with open(page_markdown, encoding="utf-8") as stream:
            first = stream.read()
        check(
            "新 OCR 乱码页只对答题线重试并发布干净结果",
            len(calls) == 2 and first == good
            and np.array_equal(calls[0], image)
            and np.count_nonzero(calls[1][248:403, 100:800] < 200) == 0,
        )

        # Reproduce an old cache from before the detector was introduced.
        with open(page_markdown, "w", encoding="utf-8") as stream:
            stream.write(bad)
        calls.clear()
        pipeline.predict_iter.side_effect = lambda images: (calls.extend(images) or iter([Result(good)]))
        with patch("exercise_extractor.ocr.image_from_page", return_value=image):
            ocr_pages(args, sections, markdown_path, pipeline)
        with open(page_markdown, encoding="utf-8") as stream:
            repaired = stream.read()
        check("旧 OCR 乱码缓存可重新识别", len(calls) == 1 and repaired == good)


def test_scanned_exam_public_extraction() -> None:
    """没有文字层的扫描试卷仍可经公共提取接口避开答题线乱码。"""
    import cv2
    import numpy as np
    import pymupdf
    from exercise_extractor import extract_exercise
    from exercise_extractor import pipeline as extraction_pipeline

    image = np.full((700, 900, 3), 255, dtype=np.uint8)
    cv2.putText(image, "1 Find x.", (90, 80), cv2.FONT_HERSHEY_SIMPLEX, 1, (0, 0, 0), 2)
    for y in (250, 300, 350, 400):
        for x in range(100, 800, 10):
            cv2.line(image, (x, y), (x + 2, y), (0, 0, 0), 1)

    class Result:
        def __init__(self, content):
            self.content = content

        def save_to_markdown(self, *, save_path, **_kwargs):
            with open(save_path, "w", encoding="utf-8") as stream:
                stream.write(self.content)

        def save_to_json(self, *, save_path, **_kwargs):
            with open(save_path, "w", encoding="utf-8") as stream:
                json.dump({"parsing_res_list": []}, stream)

    with tempfile.TemporaryDirectory() as directory:
        pdf_path = os.path.join(directory, "scan.pdf")
        doc = pymupdf.open()
        page = doc.new_page(width=900, height=700)
        page.insert_image(page.rect, stream=cv2.imencode(".png", image)[1].tobytes())
        has_no_text_layer = not page.get_text("text").strip()
        doc.save(pdf_path)
        doc.close()
        calls = []

        def predict(images):
            calls.extend(images)
            content = (
                "Cambridge A-level examination paper.\nAnswer all questions.\n"
                "Write your answers in the spaces provided.\n"
                "1 Find the value of x.\n"
                + ((r" \ " * 150) if len(calls) == 1 else "")
            )
            return iter([Result(content)])

        fake_pipeline = Mock()
        fake_pipeline.predict_iter.side_effect = predict
        with patch.object(extraction_pipeline, "create_ocr_pipeline", return_value=fake_pipeline):
            sections = list(extract_exercise(
                pdf_path, doc_type="exampaper", ocr_cache=directory,
                model_dir=directory,
            ))
        check(
            "扫描 PDF 无文字层且提取 API 返回干净题目",
            has_no_text_layer and len(calls) == 2
            and any("Find the value of x" in item["content"]
                    for section in sections for item in section["exercises"]),
            str(sections),
        )


def test_english_exam_numbered_question_table() -> None:
    """英文卷首页的题号表格启动切分，页码同号时不吞题号。"""
    from exercise_extractor import exampaper

    markdown = (
        "## A-level MATHEMATICS\n\n"
        "<!-- page: 1 -->\n"
        "<table><tr><td>For Examiner's Use</td></tr>"
        "<tr><td>1</td><td></td></tr><tr><td>2</td><td></td></tr></table>\n"
        "<!-- page: 2 -->\n"
        "<table><tr><td>Answer all questions.</td></tr>"
        "<tr><td>1</td><td>Find the coefficient of $x^7$. Circle your answer.</td></tr>"
        "<tr><td>2</td><td>Given $y=2x^3$, find $dy/dx$.</td></tr></table>\n"
        "<!-- page: 3 -->\n"
        "3\nThe curve is transformed. Find the equation.\n"
        "4 Given a small angle, find an approximation.\n"
    )
    sections, _ = exampaper.split_type_sections(markdown)
    items = [item for section in sections for item in exampaper._split_section_exercises(section)]
    check(
        "英文题号表格与同号页码后续题均被提取",
        [item["number"] for item in items] == ["1", "2", "3", "4"]
        and "coefficient" in items[0]["content"]
        and "curve is transformed" in items[2]["content"],
        str([(item["number"], item["content"][:40]) for item in items]),
    )

def test_llm_review_contract() -> None:
    """LLM 审校接口只改文本并按题目追加状态，工具轮次可控。"""
    from exercise_extractor.review import (
        DEFAULT_REVIEW_BASE_URL,
        DEFAULT_REVIEW_MODEL,
        review_basic,
        review_markdown_basic,
        review_markdown_with_tools,
    )
    from exercise_extractor.review.basic_review import _make_client

    check("审校默认模型", DEFAULT_REVIEW_MODEL == "deepseek-flash")
    check(
        "审校默认地址与目录识别一致",
        DEFAULT_REVIEW_BASE_URL
        == "https://api.deepseek.com",
    )
    with patch("openai.OpenAI") as openai_client:
        _make_client(None, DEFAULT_REVIEW_BASE_URL, "test-key", 180)
    check(
        "DeepSeek 客户端设置 180 秒超时并关闭 SDK 重试",
        openai_client.call_args.kwargs["timeout"] == 180
        and openai_client.call_args.kwargs["max_retries"] == 0,
    )

    content = "*1.* 题目，内容\n\n解：$x$\n"
    basic_client = Mock()
    basic_client.chat.completions.create.return_value = SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(
                    content="*1.* 题目，内容\n\n解：$x$\n",
                    tool_calls=[],
                )
            )
        ]
    )
    reviewed = review_markdown_basic(
        content, "测试书", "习题1", client=basic_client
    )
    check("基础审校保留题目结构", "*1.* 题目，内容" in reviewed)
    check("基础审校不追加逐题状态", "审校状态：" not in reviewed)
    check(
        "基础审校默认关闭思考",
        basic_client.chat.completions.create.call_args.kwargs["extra_body"]
        == {"thinking": {"type": "disabled"}},
    )
    usage_events = []
    usage_client = Mock()
    usage_client.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=content, tool_calls=[]))],
        usage=SimpleNamespace(prompt_tokens=12, completion_tokens=7),
    )
    review_markdown_basic(
        content,
        "测试书",
        "习题1",
        client=usage_client,
        usage_callback=usage_events.append,
    )
    check(
        "基础审校上报 token 用量",
        len(usage_events) == 1
        and usage_events[0].operation == "review.basic"
        and usage_events[0].input_tokens == 12
        and usage_events[0].output_tokens == 7,
    )
    section = {
        "document_name": "测试书",
        "title": "习题1",
        "path": "第一章/习题1",
        "has_exercise": True,
        "exercise_page_range": [1, 2],
        "implicit": False,
        "tail_search_used": False,
        "exercises": [
            {
                "number": "1",
                "content": "题目，内容",
                "answer": "",
                "solution_steps": "$x$",
                "question_type": "short_answer",
                "pages": [],
            }
        ],
    }
    reviewed_section = review_basic(section, client=basic_client)
    check(
        "公共 review_basic 返回 section JSON",
        isinstance(reviewed_section, dict)
        and reviewed_section["path"] == "第一章/习题1"
        and "children" not in reviewed_section
        and reviewed_section["content"]["basic_review"],
    )
    from exercise_extractor.review import review_basic_exercise

    reviewed_exercise = review_basic_exercise(
        {**section, "document_name": "测试书"},
        [0],
        client=basic_client,
    )
    check(
        "公共 review_basic_exercise 返回单题 JSON",
        isinstance(reviewed_exercise, list)
        and reviewed_exercise[0]["number"] == "1"
        and reviewed_exercise[0]["content"] == "题目，内容",
    )

    tool_call = SimpleNamespace(
        id="call-1",
        function=SimpleNamespace(
            name="sympy_equivalent",
            arguments=json.dumps(
                {"expression_a": "x^2-1", "expression_b": "(x-1)*(x+1)"}
            ),
        ),
    )
    tool_client = Mock()
    tool_client.chat.completions.create.side_effect = [
        SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content=None, tool_calls=[tool_call])
                )
            ]
        ),
        SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(
                        content=json.dumps(
                            {
                                "markdown": content,
                                "statuses": [{"status": "无需修复"}],
                            }
                        ),
                        tool_calls=[],
                    )
                )
            ]
        ),
    ]
    reviewed = review_markdown_with_tools(
        content,
        "测试书",
        "习题1",
        client=tool_client,
        max_rounds=3,
        strict=True,
    )
    check("工具审校调用 SymPy", tool_client.chat.completions.create.call_count == 2)
    check("工具审校追加状态", "审校状态：无需修复" in reviewed)


def test_review_removes_supplemented_answers() -> None:
    """公共 basic review 删除模型给无答案题补出的解/答段。"""
    from exercise_extractor.review import review_basic

    content = (
        "*1.* 求 $x$。\n\n"
        "*2.* 求 $y$。\n\n解：原解答\n\n"
        "*3.* 求 $z$。\n\n答：原答案\n"
    )
    revised = (
        "*1.* 求 $x$。\n\n答：模型根据题目补出的答案\n\n"
        "*2.* 求 $y$。\n\n解：原解答（格式修复）\n\n"
        "答：模型补出的答案\n\n"
        "*3.* 求 $z$。\n\n答：原答案（格式修复）\n"
    )
    client = Mock()
    client.chat.completions.create.return_value = SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(
                    content=revised,
                    tool_calls=[],
                )
            )
        ]
    )
    section = {
        "document_name": "测试书",
        "title": "习题1",
        "path": "习题1",
        "has_exercise": True,
        "exercise_page_range": [1, 2],
        "exercises": [
            {"number": "1", "content": "求 $x$。", "answer": "", "solution_steps": ""},
            {"number": "2", "content": "求 $y$。", "answer": "", "solution_steps": "原解答"},
            {"number": "3", "content": "求 $z$。", "answer": "原答案", "solution_steps": ""},
        ],
    }
    reviewed = review_basic(section, client=client)
    visible = reviewed["content"]["basic_review"]
    check("删除无答案题的模型补答", "模型根据题目补出的答案" not in visible)
    check("删除部分答案题的模型补答", "模型补出的答案" not in visible)
    check("保留原题已有解答原文", "原解答\n" in visible)
    check("保留原题已有答案原文", "原答案\n" in visible)
    check(
        "删除补答后仍保留题号",
        all(visible.count(f"*{number}.*") == 1 for number in (1, 2, 3)),
    )


def test_review_reassigns_existing_answers() -> None:
    """整节审校允许移动原有答案，但不接受新编答案。"""
    from exercise_extractor.review import review_basic

    source = (
        "*1.* 求 $x$ 的值。\n\n解：第一题的已有过程。\n\n"
        "（2）第二题的已有过程，含 $\\int_0^1 x\\,dx$。\n\n"
        "*2.* 求 $y$ 的值。\n"
    )
    revised = (
        "*1.* 求 $x$ 的值。\n\n**解**：第一题的已有过程。\n\n"
        "*2.* 求 $y$ 的值。\n\n**解**：（2）第二题的已有过程，含 $\\int_0^1 x\\,dx$。\n\n"
        "答：模型新编的答案。\n"
    )
    client = Mock()
    client.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=revised, tool_calls=[]))]
    )
    section = {
        "document_name": "测试试卷",
        "title": "第一大题",
        "path": "第一大题",
        "has_exercise": True,
        "exercise_page_range": [1, 1],
        "content": {"original": source},
        "exercises": [
            {
                "number": "1",
                "content": "求 $x$ 的值。",
                "solution_steps": "第一题的已有过程。\n\n（2）第二题的已有过程，含 $\\int_0^1 x\\,dx$。",
                "pages": [11],
                "question_type": "calculation",
            },
            {
                "number": "2",
                "content": "求 $y$ 的值。",
                "solution_steps": "",
                "pages": [12],
                "question_type": "short_answer",
            },
        ],
    }

    result = review_basic(section, client=client)
    visible = result["content"]["basic_review"]
    check("整节审校可重分配已有解答", result["exercises"][0]["solution_steps"] == "第一题的已有过程。"
          and result["exercises"][1]["solution_steps"] == "（2）第二题的已有过程，含 $\\int_0^1 x\\,dx$。")
    check("重拆保留题号、公式与粗体解标记", "*1.*" in visible and "*2.*" in visible
          and "**解**:" in visible and r"\int_0^1 x\,dx" in visible)
    check("整节审校移除模型新编答案", "模型新编的答案" not in visible)
    check("按题号保留各题页码与题型", result["exercises"][0]["pages"] == [11]
          and result["exercises"][1]["pages"] == [12]
          and result["exercises"][0]["question_type"] == "calculation")

    missing_client = Mock()
    missing_client.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(
            content="*1.* 求 $x$ 的值。\n\n解：第一题的已有过程。\n\n*2.* 求 $y$ 的值。\n",
            tool_calls=[],
        ))]
    )
    try:
        review_basic(section, client=missing_client)
        missing_answers_rejected = False
    except ValueError as error:
        missing_answers_rejected = "遗漏了原有解答" in str(error)
    check("模型漏回已有解答时拒绝返回不完整结果", missing_answers_rejected)


def test_review_prefers_current_draft_over_ocr_reference() -> None:
    """WebUI 草稿是审校正文，原始 OCR 仅补充草稿中缺失的已有解答。"""
    from exercise_extractor.review import review_basic

    draft = (
        "*1.* 用户手动修改后的第一题。\n\n**答**：$manual$\n\n"
        "*2.* 用户手动修改后的第二题。\n"
    )
    raw_ocr = (
        "(1) OCR 中的旧第一题。\n(2) OCR 中的旧第二题。\n\n"
        "解答: (1) $old$\n(2) $补回的已有解答$"
    )
    matched = {
        "exercises": [
            {
                "number": "1",
                "question": "OCR 中的旧第一题。",
                "solution_steps": "",
                "answer": "$old$",
            },
            {
                "number": "2",
                "question": "用户手动修改后的第二题。",
                "solution_steps": "$补回的已有解答$",
                "answer": "",
            },
        ]
    }
    client = Mock()
    client.chat.completions.create.side_effect = [
        SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(matched, ensure_ascii=False), tool_calls=[]))]),
        SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(matched, ensure_ascii=False), tool_calls=[]))]),
    ]
    section = {
        "document_name": "测试试卷",
        "title": "第一大题",
        "path": "第一大题",
        "has_exercise": True,
        "content": {"original": draft},
        "exercises": [
            {"number": "1", "content": "用户手动修改后的第一题。", "answer": "$manual$", "pages": [4]},
            {"number": "2", "content": "用户手动修改后的第二题。", "answer": "", "pages": [5]},
        ],
    }

    result = review_basic(section, reference_markdown=raw_ocr, client=client)
    match_prompt = client.chat.completions.create.call_args_list[0].kwargs["messages"][1]["content"]
    format_prompt = client.chat.completions.create.call_args_list[1].kwargs["messages"][1]["content"]
    check(
        "两轮审校都将当前草稿和 OCR 分开标记",
        "用户手动修改后的第一题" in match_prompt
        and raw_ocr in match_prompt
        and "用户手动修改后的第一题" in format_prompt
        and raw_ocr in format_prompt,
    )
    check(
        "OCR 旧题干和旧答案被拦下，缺失解答可从 OCR 补回",
        result["exercises"][0]["content"] == "用户手动修改后的第一题。"
        and result["exercises"][0]["answer"] == "$manual$"
        and result["exercises"][1]["content"] == "用户手动修改后的第二题。"
        and result["exercises"][1]["solution_steps"] == "$补回的已有解答$"
        and "OCR 中的旧第一题" not in result["content"]["original"]
        and result["exercises"][0]["pages"] == [4]
        and result["exercises"][1]["pages"] == [5],
    )


def test_reparse_preserves_pages_by_number() -> None:
    """重新拆分后按题号恢复原题元数据，新增题使用默认字段。"""
    from exercise_extractor import reparse_exercises

    section = {
        "document_name": "测试书",
        "title": "习题1",
        "path": "习题1",
        "has_exercise": True,
        "content": {"original": "*1.* 旧一题\n\n*2.* 旧二题\n"},
        "exercises": [
            {
                "number": "2",
                "original_number": "B",
                "content": "旧二题",
                "pages": [12],
                "bbox": [{"page": 12, "bbox": [5, 6, 7, 8]}],
                "question_type": "calculation",
            },
            {
                "number": "1",
                "original_number": "A",
                "content": "旧一题",
                "pages": [11],
                "bbox": [{"page": 11, "bbox": [1, 2, 3, 4]}],
                "question_type": "proof",
            },
        ],
    }

    result = reparse_exercises(
        section,
        "*1.* 重新拆分后的第一题\n\n*2.* 重新拆分后的第二题\n\n*3.* 新增题目\n",
    )
    first, second, third = result["exercises"]
    check(
        "重排题目按题号恢复页码、bbox 和题型",
        first["number"] == "1" and first["pages"] == [11]
        and first["bbox"] == [{"page": 11, "bbox": [1, 2, 3, 4]}]
        and first["question_type"] == "proof"
        and second["number"] == "2" and second["pages"] == [12]
        and second["bbox"] == [{"page": 12, "bbox": [5, 6, 7, 8]}]
        and second["question_type"] == "calculation",
    )
    check(
        "新增题目使用默认元数据",
        third["number"] == "3" and third["pages"] == []
        and third["bbox"] == [] and third["question_type"] == "short_answer",
    )


def test_single_review_uses_reference_without_replacing_current_draft() -> None:
    """单题公共审校也把当前稿作为主输入并只返回目标题。"""
    from exercise_extractor.review import review_basic_exercise

    section = {
        "document_name": "测试试卷",
        "title": "第一大题",
        "path": "第一大题",
        "has_exercise": True,
        "content": {
            "original": "*1.* 当前第一题。\n\n*2.* 当前第二题。\n"
        },
        "exercises": [
            {"number": "1", "content": "当前第一题。", "pages": [7]},
            {"number": "2", "content": "当前第二题。", "pages": [8]},
        ],
    }
    response = {"exercises": [
        {"number": "1", "question": "当前第一题。", "solution_steps": "", "answer": ""},
        {"number": "2", "question": "当前第二题。", "solution_steps": "$补回的解答$", "answer": ""},
    ]}
    client = Mock()
    client.chat.completions.create.side_effect = [
        SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(response, ensure_ascii=False), tool_calls=[]))]),
        SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(response, ensure_ascii=False), tool_calls=[]))]),
    ]

    result = review_basic_exercise(
        section,
        [1],
        reference_markdown="(1) OCR 旧第一题。\n(2) OCR 旧第二题。\n解答: (2) $补回的解答$",
        client=client,
    )
    prompt = client.chat.completions.create.call_args_list[0].kwargs["messages"][1]["content"]
    check(
        "单题审校只返回选中题且使用当前稿",
        len(result) == 1
        and result[0]["number"] == "2"
        and result[0]["content"] == "当前第二题。"
        and result[0]["solution_steps"] == "$补回的解答$"
        and "当前第一题" in prompt
        and "OCR 旧第一题" in prompt,
    )


def test_single_review_restores_missing_solution_from_reference() -> None:
    """当前草稿漏了解答时，单题审校应从私有 OCR 恢复原有推导。"""
    from exercise_extractor.review import review_basic_exercise

    section = {
        "document_name": "测试试卷",
        "title": "第一大题",
        "path": "第一大题",
        "has_exercise": True,
        "content": {"original": "*1.* 求微分方程通解。\n"},
        "exercises": [{"number": "1", "content": "求微分方程通解。"}],
    }
    formatted = {"exercises": [{
        "number": "1",
        "question": "求微分方程通解。",
        "solution_steps": "",
        "answer": "$$x^2/2+C$$",
    }]}
    client = Mock()
    client.chat.completions.create.side_effect = [
        SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="bad JSON", tool_calls=[]))]),
        SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(formatted, ensure_ascii=False), tool_calls=[]))]),
    ]
    result = review_basic_exercise(
        section,
        [0],
        reference_markdown=(
            "三、求微分方程通解。\n\n解答. 将原方程变形为\n\n"
            "$$y'=x$$\n\n得所求通解为 $$x^2/2+C$$。"
        ),
        client=client,
    )
    check(
        "单题审校从 OCR 参考恢复漏掉的推导",
        len(result) == 1
        and "将原方程变形为" in result[0]["solution_steps"]
        and "$$y'=x$$" in result[0]["solution_steps"]
        and result[0]["answer"] == "",
    )


def test_review_uses_raw_ocr_markdown_for_parenthesized_answers() -> None:
    """AI review 能从原始 OCR 整节恢复题号与括号编号答案的对应关系。"""
    from exercise_extractor.review import review_basic

    questions = [f"({number}) 第{number}题。" for number in range(1, 6)]
    answers = [f"（{number}）第{number}题的原始答案。" for number in range(1, 6)]
    raw_markdown = "\n\n".join(
        [*questions, "解答:", *answers]
    )
    reviewed = {
        "exercises": [
            {
                "number": str(number),
                "question": f"第{number}题。",
                "solution_steps": answers[number - 1],
                "answer": "",
            }
            for number in range(1, 6)
        ]
    }
    client = Mock()
    client.chat.completions.create.side_effect = [
        SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(reviewed), tool_calls=[]))])
        for _ in range(2)
    ]
    section = {
        "document_name": "数学竞赛试卷",
        "title": "第一大题",
        "path": "第一大题",
        "has_exercise": True,
        "exercise_page_range": [1, 2],
        "content": {
            "original": "\n\n".join([questions[0], "**解**：第1题的原始答案。", *questions[1:]])
        },
        "exercises": [
            {
                "number": str(number),
                "content": f"第{number}题。",
                "solution_steps": "第1题的原始答案。" if number == 1 else "",
                "pages": [number],
            }
            for number in range(1, 6)
        ],
    }

    result = review_basic(section, source_markdown=raw_markdown, client=client)

    check(
        "括号编号答案从原始 OCR 复原并逐题匹配",
        [exercise["solution_steps"] for exercise in result["exercises"]] == answers,
    )
    check(
        "原始 OCR 审校后仍按题号恢复页码",
        [exercise["pages"] for exercise in result["exercises"]]
        == [[number] for number in range(1, 6)],
    )


def test_review_recovers_when_llm_keeps_parenthesized_question_numbers() -> None:
    """模型没有输出 *1.* 题号时，可靠的原 OCR 编号仍可恢复整节。"""
    from exercise_extractor.review import review_basic

    raw = "\n\n".join(
        [
            *(f"({number}) 第{number}题。" for number in range(1, 6)),
            "解答: (1) 答案一。",
            "(2) 答案二。",
            r"$$ \begin{aligned}&(3)答案三。\\&\end{aligned} $$",
            "(4) 答案四。",
            "(5) 答案五。",
        ]
    )
    llm_markdown = "\n\n".join(
        f"({number}) 第{number}题。\n\n**解**：({number}) 模型改写的答案。"
        for number in range(1, 6)
    )
    client = Mock()
    formatted = {
        "exercises": [
            {
                "number": str(number),
                "question": f"第{number}题。",
                "solution_steps": f"({number}) 答案{['一', '二', '三', '四', '五'][number - 1]}。",
                "answer": f"答案{['一', '二', '三', '四', '五'][number - 1]}",
            }
            for number in range(1, 6)
        ]
    }
    client.chat.completions.create.side_effect = [
        SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=llm_markdown, tool_calls=[]))]),
        SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(formatted), tool_calls=[]))]),
    ]
    section = {
        "document_name": "数学竞赛试卷",
        "title": "第一大题",
        "path": "第一大题",
        "has_exercise": True,
        "exercise_page_range": [1, 2],
        "exercises": [
            {"number": str(number), "content": f"第{number}题。", "pages": [1]}
            for number in range(1, 6)
        ],
    }

    result = review_basic(section, source_markdown=raw, client=client)

    check(
        "括号题号模型结果恢复为五道标准编号习题",
        [item["number"] for item in result["exercises"]]
        == [str(number) for number in range(1, 6)],
    )
    check(
        "恢复原 OCR 答案并保留公式内的第三题编号",
        all(
            expected in item["solution_steps"]
            for item, expected in zip(
                result["exercises"],
                ("答案一", "答案二", "答案三", "答案四", "答案五"),
            )
        )
        and "模型改写" not in result["content"]["basic_review"],
    )


def test_raw_ocr_review_matches_then_formats_as_structured_exercises() -> None:
    """原 OCR 审校两轮分工，最终使用固定题干/解/答模板。"""
    from exercise_extractor.review import review_basic

    source = (
        "(1) 求 $x$。\n(2) 求 $y$。\n\n"
        "解答: (1) 由条件得 $x=2$。\n(2) 计算得 $y=3$。"
    )
    first = {
        "exercises": [
            {"number": "1", "question": "求 $x$。", "solution_steps": "由条件得 $x=2$。", "answer": "$2$"},
            {"number": "2", "question": "求 $y$。", "solution_steps": "计算得 $y=3$。", "answer": "$3$"},
        ]
    }
    second = {
        "exercises": [
            {"number": "1", "question": "求 $x$。\n\n解答: 由条件得 $x = 2$。", "solution_steps": "", "answer": "$2$"},
            {"number": "2", "question": "求 $y$。", "solution_steps": "<!-- page: 2 -->\n计算得 $y = 3$。\n<table><tr><td>得分</td><td>评阅人</td></tr></table>", "answer": "$3$"},
        ]
    }
    client = Mock()
    client.chat.completions.create.side_effect = [
        SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(value), tool_calls=[]))])
        for value in (first, second)
    ]
    section = {
        "document_name": "试卷",
        "title": "第一大题",
        "path": "第一大题",
        "has_exercise": True,
        "exercise_page_range": [1, 2],
        "exercises": [
            {"number": "1", "content": "求 $x$。", "pages": [1]},
            {"number": "2", "content": "求 $y$。", "pages": [2]},
        ],
    }

    result = review_basic(section, source_markdown=source, client=client)
    visible = result["content"]["basic_review"]

    check("原 OCR 审校分别调用匹配与格式化两轮", client.chat.completions.create.call_count == 2)
    check(
        "两轮提示分别处理归属和公式格式",
        "匹配" in client.chat.completions.create.call_args_list[0].kwargs["messages"][1]["content"]
        and "公式" in client.chat.completions.create.call_args_list[1].kwargs["messages"][1]["content"]
        and "严禁输出裸 LaTeX" in client.chat.completions.create.call_args_list[1].kwargs["messages"][1]["content"]
        and all(
            call.kwargs["extra_body"] == {"thinking": {"type": "disabled"}}
            and "reasoning_effort" not in call.kwargs
            for call in client.chat.completions.create.call_args_list
        ),
    )
    check(
        "第二轮不从解答过程复制最终答案",
        [item["content"] for item in result["exercises"]] == ["求 $x$。", "求 $y$。"]
        and [item["answer"] for item in result["exercises"]] == ["", ""]
        and result["exercises"][0]["solution_steps"] == "由条件得 $x = 2$。",
    )
    check(
        "编辑用 Markdown 只含规范解答标签",
        visible.count("**解**:") == 2
        and visible.count("**答**:") == 0
        and "解答:" not in visible
        and "<!-- page:" not in visible
        and "评阅人" not in visible,
    )


def test_section_review_recovers_explicit_numbered_boundary() -> None:
    """即使原始分割受损，整节审校仍按原文明确题号接纳新增的题目。"""
    from exercise_extractor.api import reparse_exercises
    from exercise_extractor.review import review_basic

    source = (
        "*10.* 证明前一题。\n\n**证**: 前一题的证明。\n\n"
        "$$x=1 $$ + $$\n\n"
        "11\\. 关于数列，证明其收敛。\n\n**证**: 第十一题的证明。\n\n"
        "*12.* 证明后一题。\n\n**证**: 后一题的证明。"
    )
    section = reparse_exercises({
        "document_name": "测试习题册",
        "title": "习题",
        "path": "习题",
        "has_exercise": True,
        "content": {"original": source},
        "exercises": [],
    }, source)
    check("损坏公式状态使原始分割漏掉题号", [item["number"] for item in section["exercises"]] == ["10", "12"])

    reviewed_json = {"exercises": [
        {"number": "10", "question": "证明前一题。", "solution_steps": "前一题的证明。\n\n$$x=1 $$ + $$", "answer": ""},
        {"number": "11", "question": "关于数列，证明其收敛。", "solution_steps": "第十一题的证明。", "answer": ""},
        {"number": "12", "question": "证明后一题。", "solution_steps": "后一题的证明。", "answer": ""},
    ]}
    client = Mock()
    client.chat.completions.create.side_effect = [
        SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(reviewed_json, ensure_ascii=False), tool_calls=[]))])
        for _ in range(2)
    ]

    result = review_basic(section, source_markdown=source, client=client)
    check(
        "整节两轮审校接纳原文中的独立题号并正确归属证明",
        [item["number"] for item in result["exercises"]] == ["10", "11", "12"]
        and "第十一题的证明" in result["exercises"][1]["solution_steps"]
        and "第十一题" not in result["exercises"][0]["solution_steps"]
        and "*11.*" in result["content"]["basic_review"],
    )


def test_single_question_raw_ocr_solution_survives_review() -> None:
    """单题试卷原始 OCR 有解答时，即使模型漏回也不能把它清空。"""
    from exercise_extractor.review import review_basic_exercise

    raw = (
        "三、（本题14分）求微分方程 $y'x\\ln x\\sin y+(1-x\\cos y)\\cos y=0$ 的通解。\n\n"
        "解答. 将原方程变形为\n\n"
        "$$y^{\\prime}\\sin y+\\frac{1}{x\\ln x}\\cos y="
        "\\frac{1}{\\ln x}\\cos^{2}y. $$\n\n"
        "得所求通解为\n\n"
        "$$\\frac{1}{\\cos y}=\\frac{x+C}{\\ln x}. $$"
    )
    section = {
        "document_name": "数学竞赛试卷",
        "title": "三",
        "path": "三",
        "has_exercise": True,
        "exercises": [{"number": "1", "content": "（本题14分）求微分方程的通解。"}],
    }
    client = Mock()
    client.chat.completions.create.side_effect = [
        SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="bad JSON", tool_calls=[]))]),
        SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps({
            "exercises": [{
                "number": "1",
                "question": "（本题14分）求微分方程的通解。",
                "solution_steps": "",
                "answer": r"$\frac{1}{\cos y}=\frac{x+C}{\ln x}$",
            }]
        }), tool_calls=[]))]),
    ]

    reviewed = review_basic_exercise(section, [0], source_markdown=raw, client=client)
    check(
        "单题审校读取原始 OCR 并保留整段解答",
        client.chat.completions.create.call_count == 2
        and len(reviewed) == 1
        and "将原方程变形为" in reviewed[0]["solution_steps"]
        and r"\frac{1}{\cos y}" in reviewed[0]["solution_steps"]
        and reviewed[0]["answer"] == "",
    )


def test_single_review_restores_truncated_numbered_solution() -> None:
    from exercise_extractor.review import review_basic_exercise
    from exercise_extractor.api import reparse_exercises

    original_solution = "\n\n".join(
        f"({number}) 第{number}小问的完整解答，计算结果为 ${number}+1={number + 1}$。"
        for number in range(1, 6)
    )
    question = (
        "证明下列级数的收敛性，并求其和数：(1) 第一题；(2) 第二题；"
        "(3) 第三题；(4) 第四题；(5) 第五题。"
    )
    markdown = f"*1.* {question}\n\n解{original_solution}"
    section = {
        "document_name": "级数习题",
        "title": "习题",
        "path": "习题",
        "has_exercise": True,
        "content": {"original": markdown},
        "exercises": [],
    }
    section = reparse_exercises(section, markdown)
    truncated = (
        f"*1.* {question}\n\n"
        "**解**: (1) 第1小问的完整解答，计算结果为 $1+1=2$。"
    )
    client = Mock()
    client.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=truncated, tool_calls=[]))]
    )

    reviewed = review_basic_exercise(section, [0], client=client)
    check(
        "单题审校发现小问解答被截断时保留原文全部步骤",
        len(reviewed) == 1 and reviewed[0]["solution_steps"] == original_solution,
    )


def test_single_review_recovers_unmarked_solution_in_question() -> None:
    from exercise_extractor.review import review_basic_exercise

    question = r"试将 $f(x)=\ln x$ 按 $\frac{x-1}{x+1}$ 的幂展开成幂级数。"
    derivation = (
        "由于令 $t=\\frac{x-1}{x+1}$，于是\n\n"
        "$$\\ln x=2\\sum_{n=0}^{\\infty}\\frac{t^{2n+1}}{2n+1}.$$\n\n"
        "所以收敛域为 $x>0$。"
    )
    section = {
        "document_name": "级数习题",
        "title": "习题",
        "path": "习题",
        "has_exercise": True,
        "exercises": [{
            "number": "5", "content": f"{question}\n\n解{derivation}",
            "solution_steps": "", "answer": "", "question_type": "short_answer",
        }],
    }
    client = Mock()
    client.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(
            content=f"*5.* {question}", tool_calls=[],
        ))]
    )
    reviewed = review_basic_exercise(section, [0], client=client)
    check(
        "单题审校保留题干中无标点解答并移入解题步骤",
        len(reviewed) == 1
        and reviewed[0]["content"] == question
        and reviewed[0]["solution_steps"] == derivation
        and reviewed[0]["answer"] == "",
    )

    client.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(
            content=f"*5.* {question}\n\n**解**: {derivation}", tool_calls=[],
        ))]
    )
    normalized = review_basic_exercise(section, [0], client=client)
    check(
        "原始解答字段为空时仍拆出模型规范化的解答",
        len(normalized) == 1
        and normalized[0]["content"] == question
        and normalized[0]["solution_steps"] == derivation,
    )


def test_unpunctuated_solution_starting_with_action_verb() -> None:
    from exercise_extractor.parse_md_exercises import split_exercises
    from exercise_extractor.review import review_basic_exercise
    from exercise_extractor.review.basic_review import _remove_unexpected_answer_segments

    question = "把 $\\Omega$ 上的 $n$ 重积分化为单重积分。"
    solution = (
        "作n维球坐标变换\n\n"
        "$$J=r^{n-1}\\sin^{n-2}\\varphi$$\n\n"
        "因此把角度积分合并，得到单重积分。"
    )
    markdown = f"*4.* {question}\n\n解{solution}"
    parsed = split_exercises(markdown, check_section_end=False)
    check(
        "无标点解作留给 AI 审校识别",
        len(parsed) == 1
        and "解作n维球坐标变换" in parsed[0]["content"]
        and parsed[0]["solution_steps"] == "",
    )

    section = {
        "document_name": "重积分习题", "title": "习题", "path": "习题", "has_exercise": True,
        "exercises": [{"number": "4", "content": f"{question}\n\n解{solution}",
                       "solution_steps": "", "answer": ""}],
    }
    client = Mock()
    client.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(
            content=f"*4.* {question}\n\n**解**: {solution}", tool_calls=[],
        ))]
    )
    reviewed = review_basic_exercise(section, [0], client=client)
    check(
        "单题审校提示模型拆出解作后的推导",
        len(reviewed) == 1
        and reviewed[0]["content"] == question
        and reviewed[0]["solution_steps"] == solution
        and reviewed[0]["answer"] == ""
        and "解作n维球坐标变换" in str(client.chat.completions.create.call_args),
    )
    invented = f"*4.* {question}\n\n**解**: {solution}\n\n另加一整段原文没有的推导与结论。"
    protected, removed = _remove_unexpected_answer_segments(markdown, invented)
    check("审校不能借规范化解答标记添写新推导", removed == 1 and "另加一整段" not in protected)

    structured = json.dumps({"exercises": [{
        "number": "4", "question": question,
        "solution_steps": solution, "answer": "",
    }]}, ensure_ascii=False)
    client.chat.completions.create.side_effect = [
        SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=value, tool_calls=[]))])
        for value in (markdown, structured, structured)
    ]
    recovered = review_basic_exercise(section, [0], client=client)
    check(
        "首轮照抄解作时结构化 LLM 兜底拆出解答",
        client.chat.completions.create.call_count == 4
        and recovered[0]["content"] == question
        and recovered[0]["solution_steps"] == solution
        and recovered[0]["answer"] == "",
    )
    unresolved = json.dumps({"exercises": [{
        "number": "4", "question": f"{question}\n\n解{solution}",
        "solution_steps": "", "answer": "",
    }]}, ensure_ascii=False)
    client.chat.completions.create.side_effect = [
        SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=value, tool_calls=[]))])
        for value in (markdown, unresolved, unresolved)
    ]
    try:
        review_basic_exercise(section, [0], client=client)
    except ValueError as exc:
        check("两轮模型仍未拆出解答时拒绝误导性候选", "未能从题干分离" in str(exc))
    else:
        check("两轮模型仍未拆出解答时拒绝误导性候选", False)


def test_ai_review_recovers_solution_marker_inside_display_math() -> None:
    from exercise_extractor.review import review_basic_exercise

    question = (
        "若 $L$ 为平面上的正向闭曲线，求\n\n"
        "$$\\oint_L (x\\,\\mathrm{d}y-y\\,\\mathrm{d}x)$$\n\n"
        "其中围成区域面积为 $S$。"
    )
    embedded = (
        "$$ \\begin{aligned}& 解 \\quad\\oint_L (x\\,\\mathrm{d}y-y\\,\\mathrm{d}x)"
        "\\\\&=2\\iint_S\\mathrm{d}S=2S.\\end{aligned} $$\n\n"
        "这里 $S$ 是平面区域。"
    )
    solution = (
        "$$\n\\begin{aligned}\n\\oint_L (x\\,\\mathrm{d}y-y\\,\\mathrm{d}x)"
        "\\\\&=2\\iint_S\\mathrm{d}S=2S.\n\\end{aligned}\n$$\n\n"
        "这里 $S$ 是平面区域。"
    )
    markdown = f"*9.* {question}\n\n{embedded}"
    section = {
        "document_name": "重积分习题", "title": "习题", "path": "习题", "has_exercise": True,
        "exercises": [{"number": "9", "content": f"{question}\n\n{embedded}",
                       "solution_steps": "", "answer": ""}],
    }
    structured = json.dumps({"exercises": [{
        "number": "9", "question": question,
        "solution_steps": solution, "answer": "",
    }]}, ensure_ascii=False)
    client = Mock()
    client.chat.completions.create.side_effect = [
        SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=value, tool_calls=[]))])
        for value in (markdown, structured, structured)
    ]
    reviewed = review_basic_exercise(section, [0], client=client)
    check(
        "公式块内的解触发结构化审校且保留完整公式",
        client.chat.completions.create.call_count == 3
        and reviewed[0]["content"] == question
        and r"\iint_S" in reviewed[0]["solution_steps"]
        and "这里 $S$ 是平面区域。" in reviewed[0]["solution_steps"]
        and "解" not in reviewed[0]["content"].split("其中围成区域面积为 $S$。")[-1],
    )
    client.chat.completions.create.reset_mock()
    client.chat.completions.create.side_effect = [
        SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=value, tool_calls=[]))])
        for value in (f"*9.* {question}\n\n**解**:\n\n{embedded}", structured, structured)
    ]
    reviewed = review_basic_exercise(section, [0], client=client)
    check(
        "仅添解答标签但公式内仍留解字时继续结构化审校",
        client.chat.completions.create.call_count == 3
        and r"\iint_S" in reviewed[0]["solution_steps"]
        and "& 解" not in reviewed[0]["solution_steps"],
    )


def test_review_wraps_unmarked_latex_answer_in_dollars() -> None:
    """LLM 漏写公式定界符时，最终题目 JSON 和 Markdown 都补齐。"""
    from exercise_extractor.review import review_basic

    source = "1. 求积分值。\n\n答案: \\frac{3}{2}"
    result_json = {
        "exercises": [{
            "number": "1",
            "question": "求积分值。",
            "solution_steps": "",
            "answer": r"\frac{3}{2}",
        }]
    }
    client = Mock()
    client.chat.completions.create.side_effect = [
        SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(result_json), tool_calls=[]))]),
        SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(result_json), tool_calls=[]))]),
    ]
    section = {
        "document_name": "测试试卷",
        "title": "第一题",
        "path": "第一题",
        "has_exercise": True,
        "exercises": [{"number": "1", "content": "求积分值。"}],
    }

    result = review_basic(section, source_markdown=source, client=client)
    check(
        "裸 LaTeX 答案被补成行内公式",
        result["exercises"][0]["answer"] == r"$\frac{3}{2}$"
        and r"**答**: $\frac{3}{2}$" in result["content"]["basic_review"],
    )


def test_display_math_is_rendered_as_a_standalone_block() -> None:
    from exercise_extractor.review.basic_review import (
        _normalize_math_delimiters,
        _render_structured_exercises,
    )

    prose = _normalize_math_delimiters(r"最终结果为 $$\frac{3}{2}$$，故答案成立。")
    answer = _normalize_math_delimiters(r"$$\frac{3}{2}$$")
    rendered = _render_structured_exercises([{
        "number": "1",
        "question": "计算。",
        "solution_steps": "",
        "answer": answer,
    }])
    check(
        "行内出现的双美元公式被拆为独立段落",
        prose == r"最终结果为" + "\n\n" + r"$$\frac{3}{2}$$" + "\n\n" + "，故答案成立。",
    )
    check(
        "答案标签与块级公式分行输出",
        "**答**:\n\n$$\\frac{3}{2}$$" in rendered,
    )


def test_review_normalizes_unsupported_displaylimits() -> None:
    from exercise_extractor.review.basic_review import _normalize_math_delimiters

    source = (
        r"$$\iint\displaylimits_D f(x,y)\,\mathrm{d}x\mathrm{d}y"
        r"=2\int\displaylimits_{-1}^{1}f(u)\,\mathrm{d}u$$"
    )
    normalized = _normalize_math_delimiters(source)
    check(
        "审校将不受 KaTeX 支持的 displaylimits 转为可渲染的积分上下限",
        r"\iint\limits_D" in normalized
        and r"\int\limits_{-1}^{1}" in normalized
        and r"\displaylimits" not in normalized,
    )

    from exercise_extractor.review import review_basic_exercise

    solution = (
        r"$$\iint\displaylimits_D f\,\mathrm{d}S"
        r"=2\int\displaylimits_{-1}^{1}f(u)\,\mathrm{d}u$$"
        + "\n\n" + "逐步代换并保留原有推导。" * 12
    )
    section = {
        "document_name": "积分习题", "title": "习题", "path": "习题", "has_exercise": True,
        "exercises": [{"number": "6", "content": "证明公式。",
                       "solution_steps": solution, "answer": ""}],
    }
    client = Mock()
    client.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(
            content="*6.* 证明公式。\n\n**证**: 逐步代换。", tool_calls=[],
        ))]
    )
    reviewed = review_basic_exercise(section, [0], client=client)
    check(
        "模型截断时恢复原始长解答后仍规范积分命令",
        r"\iint\limits_D" in reviewed[0]["solution_steps"]
        and r"\displaylimits" not in reviewed[0]["solution_steps"]
        and "逐步代换并保留原有推导。" in reviewed[0]["solution_steps"],
    )


def test_exercise_markdown_renderer_separates_display_math_from_labels() -> None:
    from exercise_extractor.postprocess import render_exercise_markdown

    rendered = render_exercise_markdown(
        {
            "has_exercise": True,
            "title": "第一题",
            "exercises": [{
                "number": "1",
                "content": "计算。",
                "solution_steps": "$$x=1$$",
                "answer": "$$y=2$$",
            }],
        },
        include_section_headings=False,
    )
    check(
        "通用习题 Markdown 渲染器将块公式移到标签下一行",
        "**解**:\n\n$$x=1$$" in rendered
        and "**答**:\n\n$$y=2$$" in rendered,
    )


def test_review_keeps_partial_tool_result() -> None:
    """工具轮达到上限仍保留此前返回的结构合法修复。"""
    from exercise_extractor.review import remove_review_statuses, review_markdown_with_tools

    content = "*1.* 原题目\n\n解：原解答\n"
    partial = "*1.* 已完成格式修复的题目\n\n解：原解答\n"
    tool_call = SimpleNamespace(
        id="call-partial",
        function=SimpleNamespace(
            name="sympy_simplify",
            arguments=json.dumps({"expression": "x^2 - 1"}),
        ),
    )
    client = Mock()
    response = SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(
                    content=json.dumps(
                        {
                            "markdown": partial,
                            "statuses": [{"status": "已修复"}],
                        },
                        ensure_ascii=False,
                    ),
                    tool_calls=[tool_call],
                )
            )
        ]
    )
    client.chat.completions.create.side_effect = [response, response]
    reviewed = review_markdown_with_tools(
        content,
        "测试书",
        "习题1",
        client=client,
        max_rounds=2,
    )
    visible = remove_review_statuses(reviewed)
    check("达到轮数上限保留部分修复", "已完成格式修复的题目" in visible)
    check("部分修复保留状态", "审校状态：已修复" in reviewed)


def test_cli_review_skips_answer_nodes() -> None:
    """CLI 审校只处理习题节点，答案章节不重复调用 LLM。"""
    from unittest.mock import patch

    from exercise_extractor import main as cli_main

    sections = [
        {
            "title": "习题 1-1",
            "has_exercise": True,
            "children": [],
            "exercises": [
                {
                    "number": "1",
                    "content": "求 $x$。",
                    "answer": "$1$",
                    "solution_steps": "",
                }
            ],
        },
        {
            "title": "习题答案",
            "is_answers": True,
            "children": [],
            "answer_sections": [{"title": "第1章", "answers": []}],
        },
    ]
    args = SimpleNamespace(
        input="/tmp/book.pdf",
        review_base_url=None,
        review_api_key=None,
        review_model="qwen3.7-max",
        review_max_rounds=3,
    )
    calls = []

    def fake_basic(section, *rest, **kwargs):
        calls.append("basic")
        reviewed = dict(section)
        reviewed["content"] = {
            "original": section["content"]["original"],
            "basic_review": section["content"]["original"],
            "tool_review": section["content"]["original"],
        }
        return reviewed

    def fake_tools(content, *rest, **kwargs):
        calls.append("tools")
        return content

    completed = []
    with patch.object(cli_main, "review_basic", fake_basic), patch.object(
        cli_main, "review_markdown_with_tools", fake_tools
    ):
        cli_main._review_sections(
            sections,
            args,
            on_section_reviewed=lambda node: completed.append(node["title"]),
        )
    check("CLI 默认只执行基础审校并跳过答案节点", calls == ["basic"])
    check(
        "审校内容包含答案",
        sections[0]["content"]["original"].endswith("**答**: $1$\n\n"),
    )
    check(
        "工具审校关闭时最终版本使用基础审校",
        sections[0]["content"]["tool_review"]
        == sections[0]["content"]["basic_review"],
    )
    check("小节完成后触发实时输出回调", completed == ["习题 1-1"])


def test_cli_engine_device_args() -> None:
    """CLI 能解析统一 OCR engine/device 参数。"""
    from unittest import mock

    from exercise_extractor.main import parse_args

    with mock.patch(
        "sys.argv",
        [
            "exercise_extractor",
            "--input",
            "/tmp/x.pdf",
            "--ocr-device",
            "gpu",
            "--ocr-engine",
            "paddle",
            "--review-concurrency",
            "5",
            "--analysis-workers",
            "2",
        ],
    ):
        args = parse_args()
    check(
        "CLI 解析统一 OCR engine/device 与 review 并发数",
        args.ocr_device == "gpu"
        and args.ocr_engine == "paddle"
        and args.review_concurrency == 5
        and args.analysis_workers == 2
        and not args.review_with_tools,
        str(
            (
                args.ocr_device,
                args.ocr_engine,
            )
        ),
    )
    with mock.patch(
        "sys.argv",
        ["exercise_extractor", "--input", "/tmp/x.pdf", "--analysis-workers", "0"],
    ):
        try:
            parse_args()
            invalid_workers_rejected = False
        except SystemExit as exc:
            invalid_workers_rejected = exc.code == 2
    check("CLI 在参数解析阶段拒绝非正 worker 数", invalid_workers_rejected)
    from exercise_extractor.ocr import _toc_ocr_kwargs

    synced = type("Args", (), {
        "ocr_device": "gpu",
        "ocr_engine": "paddle",
    })()
    check(
        "toc_forge OCR 参数默认跟随 exercise_extractor",
        _toc_ocr_kwargs(synced) == {"device": "gpu", "engine": "paddle"},
    )
    independent = type("Args", (), {
        "ocr_device": "gpu",
        "ocr_engine": "paddle",
        "toc_ocr_device": "cpu",
        "toc_ocr_engine": "onnxruntime",
    })()
    check(
        "toc_forge OCR 参数可独立覆盖",
        _toc_ocr_kwargs(independent) == {"device": "cpu", "engine": "onnxruntime"},
    )
    from exercise_extractor.ocr import _toc_llm_config

    toc_args = type("Args", (), {
        "toc_vllm_name": "test-model",
        "toc_api_base_url": "https://example.test/v1",
        "toc_api_key": "test-key",
    })()
    check(
        "toc_forge vLLM 配置可覆盖",
        _toc_llm_config(toc_args)
        == ("test-model", "https://example.test/v1", "test-key"),
    )
    empty_toc_args = type("Args", (), {
        "toc_vllm_name": "test-model",
        "toc_api_base_url": "",
        "toc_api_key": "user-supplied-secret",
    })()
    with mock.patch.dict(
        os.environ,
        {
            "TOC_FORGE_API_BASE_URL": "https://env.example/v1",
            "TOC_FORGE_API_KEY": "env-secret",
            "OPENAI_API_KEY": "openai-secret",
        },
        clear=False,
    ):
        disabled_config = _toc_llm_config(empty_toc_args)
    check(
        "显式空目录 OCR 配置不会回退到环境变量",
        disabled_config[1] is None
        and disabled_config[2] == "exercise-extractor-no-api-key"
        and "secret" not in disabled_config[2],
    )
    empty_key_args = type("Args", (), {
        "toc_vllm_name": "test-model",
        "toc_api_base_url": "https://custom.example/v1",
        "toc_api_key": "",
    })()
    with mock.patch.dict(os.environ, {"TOC_FORGE_API_KEY": "env-secret"}, clear=False):
        empty_key_config = _toc_llm_config(empty_key_args)
    check(
        "显式空目录 key 不会泄漏环境变量密钥",
        empty_key_config[1] == "https://custom.example/v1"
        and empty_key_config[2] == "exercise-extractor-no-api-key",
    )


def test_vl_rec_api_key_configuration() -> None:
    """OCR API key 从 CLI 与公共 PDF API 传递到 PaddleOCRVL。"""
    from types import SimpleNamespace

    from exercise_extractor import api, ocr
    from exercise_extractor.main import parse_args

    with patch(
        "sys.argv",
        [
            "exercise_extractor",
            "--input",
            "/tmp/x.pdf",
            "--vl_rec_api_key",
            "ocr-test-key",
        ],
    ):
        args = parse_args()
    check(
        "CLI 解析 PaddleOCR-VL API key",
        args.vl_rec_api_key == "ocr-test-key",
    )

    pipeline = SimpleNamespace(
        paddlex_pipeline=SimpleNamespace(
            vl_rec_model=SimpleNamespace(
                batch_sampler=SimpleNamespace(batch_size=0)
            )
        )
    )
    with patch.object(ocr, "PaddleOCRVL", return_value=pipeline) as constructor:
        ocr.create_ocr_pipeline(args)
    check(
        "PaddleOCRVL 初始化收到 CLI API key",
        constructor.call_args.kwargs.get("vl_rec_api_key") == "ocr-test-key",
    )
    check(
        "CLI 和 OCR 管线默认连接本地 PaddleOCR-VL 1.8",
        constructor.call_args.kwargs.get("pipeline_version") == "v1.8"
        and constructor.call_args.kwargs.get("vl_rec_server_url") == "http://127.0.0.1:8081/v1"
        and constructor.call_args.kwargs.get("vl_rec_api_model_name") == "PaddleOCR-VL-1.8-0.9B",
    )
    with tempfile.TemporaryDirectory() as model_root:
        layout_dir = os.path.join(model_root, "PP-DocLayoutV4")
        os.mkdir(layout_dir)
        with open(os.path.join(layout_dir, "inference.json"), "w") as stream:
            stream.write("{}")
        with open(os.path.join(layout_dir, "inference.pdiparams"), "w") as stream:
            stream.write("model")
        old_layout_dir = os.path.join(model_root, "PP-DocLayoutV3_onnx")
        os.mkdir(old_layout_dir)
        for filename in ("inference.yml", "inference.onnx"):
            with open(os.path.join(old_layout_dir, filename), "w") as stream:
                stream.write("model")
        local_args = SimpleNamespace(model_dir=model_root, ocr_engine="onnxruntime")
        with patch.object(ocr, "PaddleOCRVL", return_value=pipeline) as constructor:
            ocr.create_ocr_pipeline(local_args)
        check(
            "1.8 ONNX 管线跳过旧版版面模型和只有 Paddle 文件的模型目录",
            "layout_detection_model_dir" not in constructor.call_args.kwargs,
        )
        onnx_layout_dir = f"{layout_dir}_onnx"
        os.mkdir(onnx_layout_dir)
        with open(os.path.join(onnx_layout_dir, "inference.onnx"), "w") as stream:
            stream.write("model")
        with patch.object(ocr, "PaddleOCRVL", return_value=pipeline) as constructor:
            ocr.create_ocr_pipeline(local_args)
        check(
            "ONNX 模型缺少配置时交给 PaddleX 加载官方模型",
            "layout_detection_model_dir" not in constructor.call_args.kwargs,
        )
        with open(os.path.join(onnx_layout_dir, "inference.yml"), "w") as stream:
            stream.write("{}")
        with patch.object(ocr, "PaddleOCRVL", return_value=pipeline) as constructor:
            ocr.create_ocr_pipeline(local_args)
        check(
            "完整的官方 ONNX 模型目录直接复用",
            constructor.call_args.kwargs.get("layout_detection_model_dir") == onnx_layout_dir,
        )

    captured = {}

    def fake_iter_sections(pipeline_args, **kwargs):
        captured.update(vars(pipeline_args))
        return iter(())

    with patch.object(
        api, "_prepare_source", return_value=("/tmp/x.pdf", "pdf", None)
    ), patch.object(api, "iter_sections", side_effect=fake_iter_sections):
        list(
            api.extract_exercise(
                "/tmp/x.pdf",
                model_dir="/tmp/models",
                vl_rec_api_key="api-test-key",
                toc_ocr_engine="onnxruntime",
                toc_ocr_device="cpu",
                document_name="Original filename",
            )
        )
    check(
        "公共 PDF API 将 API key 与原始文件名传入 OCR 配置",
        captured.get("vl_rec_api_key") == "api-test-key"
        and captured.get("toc_ocr_engine") == "onnxruntime"
        and captured.get("toc_ocr_device") == "cpu"
        and captured.get("document_name") == "Original filename",
    )


def test_match_section_answers() -> None:
    """流式逐节答案匹配：区间答案展开、题数校验、used 去重。"""
    from exercise_extractor import answers

    secs = [
        {
            "title": "第1章 习题",
            "has_exercise": True,
            "children": [],
            "exercises": [
                {
                    "number": str(i),
                    "content": f"题{i}",
                    "answer": "",
                    "solution_steps": "",
                }
                for i in range(1, 6)
            ],
        }
    ]
    answer_sections = [
        {
            "title": "第1章",
            "answers": [
                {"number": str(i), "content": f"答{i}", "separator": "."}
                for i in (1, 2, 3)
            ]
            + [{"number": "4-5", "content": "答四五", "separator": "."}],
        }
    ]
    targets = answers.collect_exercise_targets(secs)
    used: set[int] = set()
    answers.match_section_answers(answer_sections, targets, 0, used)
    exs = secs[0]["exercises"]
    check(
        "逐节答案匹配+填充",
        all(exs[i]["answer"] == f"答{i + 1}" for i in range(3))
        and exs[3]["answer"] == "答四五"
        and exs[4]["answer"] == "答四五"
        and answer_sections[0].get("count_match") is True
        and used == {0},
        str([e.get("answer") for e in exs]),
    )


def test_oss_image_upload() -> None:
    """OSS 上传：缺配置不启用、本地图片上传并替换 URL、http 引用跳过。"""
    from types import SimpleNamespace
    from unittest import mock

    from exercise_extractor.oss import (
        OssConfig,
        oss_config_from_args,
        upload_images,
    )

    no_cfg = oss_config_from_args(
        SimpleNamespace(
            oss_endpoint=None,
            oss_access_key=None,
            oss_secret_key=None,
            oss_bucket=None,
        )
    )
    check("OSS 缺配置不启用", no_cfg is None)
    cfg = oss_config_from_args(
        SimpleNamespace(
            oss_endpoint="127.0.0.1:9000",
            oss_access_key="a",
            oss_secret_key="s",
            oss_bucket="b",
            oss_region=None,
            oss_prefix="imgs",
            oss_use_ssl=False,
            oss_public_base_url=None,
        )
    )
    check("OSS 配置解析", cfg is not None and cfg.prefix == "imgs")

    with tempfile.TemporaryDirectory() as tmp:
        img = os.path.join(tmp, "page_1", "imgs", "x.jpg")
        os.makedirs(os.path.dirname(img))
        with open(img, "wb") as f:
            f.write(b"fake")
        content = (
            f'<div><img src="{img}" /></div>\n<img src="http://cdn/x.png" />'
        )
        with mock.patch("exercise_extractor.oss._minio_client") as m:
            client = m.return_value
            client.bucket_exists.return_value = True
            new_content, uploaded = upload_images(content, tmp, cfg)
        check(
            "OSS 上传并替换 URL",
            uploaded == 1
            and re.search(
                r"http://127\.0\.0\.1:9000/b/imgs/documents/[0-9a-f]{24}/page_1/imgs/x\.jpg",
                new_content,
            )
            and 'src="http://cdn/x.png"' in new_content,
            new_content,
        )


def test_cli() -> None:
    r = run_cli(["--hash", "--input", "/nonexistent.pdf"])
    check(
        "缺失输入 --hash 报错退出",
        r.returncode != 0 and "No such file" in r.stderr + r.stdout,
    )
    r = run_cli(["--input", "/nonexistent.pdf"])
    check("缺失输入退出", r.returncode != 0)
    with tempfile.TemporaryDirectory() as tmp:
        open(os.path.join(tmp, "dummy"), "w").close()
        r = run_cli(
            ["--input", "/nonexistent.pdf", "--output", tmp, "--doc_type", "textbook"]
        )
        check("非空输出目录保护", r.returncode == 1 and "非空" in r.stdout)
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
        f.write(b"not a pdf")
        badpdf = f.name
    r = run_cli(["--input", badpdf, "--doc_type", "textbook"], timeout=120)
    check("非 PDF 输入报错退出", r.returncode != 0)
    os.unlink(badpdf)
    with tempfile.TemporaryDirectory() as tmp:
        outfile = os.path.join(tmp, "outfile")
        open(outfile, "w").close()
        r = run_cli(["--input", "/nonexistent.pdf", "--output", outfile])
        check(
            "输出路径为文件报错退出",
            r.returncode == 1 and "不是目录" in r.stdout,
            r.stdout[-200:],
        )
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
        f.write(b"%PDF-1.4 fake minimal")
        hashpdf = f.name
    r = run_cli(["--hash", "--input", hashpdf])
    check(
        "--hash 输出 32 位 hex",
        r.returncode == 0 and len(r.stdout.strip()) == 32,
        r.stdout[-100:],
    )
    os.unlink(hashpdf)
    with tempfile.TemporaryDirectory() as tmp:
        markdown_input = os.path.join(tmp, "习题.md")
        output_dir = os.path.join(tmp, "output")
        with open(markdown_input, "w", encoding="utf-8") as f:
            f.write(
                "## 一、填空。\n\n1. 求结果。\n\n## 答案:\n\n"
                "一、填空题\n\n1. 0\n"
            )
        r = run_cli(
            [
                "--input",
                markdown_input,
                "--output",
                output_dir,
                "--doc_type",
                "exercise_book",
            ]
        )
        with open(os.path.join(output_dir, "report.json"), encoding="utf-8") as f:
            report = json.load(f)
        section_files = [
            name
            for name in os.listdir(output_dir)
            if name.endswith(".json") and name != "report.json"
        ]
        payloads = []
        for name in section_files:
            with open(os.path.join(output_dir, name), encoding="utf-8") as f:
                payloads.append(json.load(f))
        question = next(item for item in payloads if not item.get("is_answers"))
        answer = next(item for item in payloads if item.get("is_answers"))
        check(
            "CLI 支持 Markdown 输入并导出答案 section",
            r.returncode == 0
            and report["total_exercises"] == 1
            and question["exercises"][0]["answer"] == "0"
            and answer.get("is_answers") is True,
            r.stderr[-300:] + r.stdout[-300:],
        )


def test_full_cache_pipeline() -> None:
    """全缓存管线（可选）：需要本机有完整 OCR 缓存的 PDF。

    不绑定任何机器路径：通过环境变量启用
    SMOKE_TEST_FULL_PIPELINE_PDF=<pdf>（可选
    SMOKE_TEST_FULL_PIPELINE_DOC_TYPE，默认 exercise_book）。
    未设置时跳过，保证模块在其他机器上能直接跑通。
    """
    pdf = os.environ.get("SMOKE_TEST_FULL_PIPELINE_PDF")
    if not pdf:
        check(
            "全缓存管线（设置 SMOKE_TEST_FULL_PIPELINE_PDF 启用，当前跳过）",
            True,
        )
        return
    if not os.path.isfile(pdf):
        check("全缓存管线 PDF 不存在", False, pdf)
        return
    doc_type = os.environ.get("SMOKE_TEST_FULL_PIPELINE_DOC_TYPE", "exercise_book")
    outdir = tempfile.mkdtemp(prefix="smoke_out_")
    r = run_cli(
        [
            "--input",
            pdf,
            "--output",
            outdir,
            "--doc_type",
            doc_type,
        ],
        timeout=300,
    )
    check("全缓存管线退出码 0", r.returncode == 0, r.stderr[-300:])
    if r.returncode == 0:
        with open(os.path.join(outdir, "report.json"), encoding="utf-8") as f:
            report = json.load(f)
        check("全缓存报告可解析", report["total_exercises"] > 0)
        check(
            "全缓存 section JSON 结构完整",
            any(
                name.endswith(".json") and name != "report.json"
                for name in os.listdir(outdir)
            ),
        )
