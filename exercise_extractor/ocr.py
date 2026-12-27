"""目录识别与 OCR：把输入 PDF 变成各习题区域的 OCR markdown 缓存。

- build_sections：跑 toc_forge 目录识别（阿里云 vLLM 视觉 API）得到目录树，
  经 build_section_tree 筛出习题区域；
- create_ocr_pipeline / ocr_pages：用 PaddleOCR-VL（vllm-server）对
  未缓存的习题页做 OCR，结果按 PDF 哈希缓存并以 READY 标记原子发布。
"""

import argparse
from concurrent.futures import CancelledError
import json
import logging
import os
import re
import tempfile
import time
from typing import Callable

import pymupdf
import toc_forge
from paddleocr import PaddleOCRVL

from . import exampaper, exercise_book
from .answer_lines import is_repetition_garbage, mask_answer_lines
from .llm_usage import LlmUsage, UsageCallback, report_usage
from .extraction import SectionNode, build_section_tree, collect_pages_to_ocr
from .ocr_cache import (
    clear_page_failure,
    create_page_staging_dir,
    discard_page_staging,
    ocr_cache_lock,
    page_cache_is_ready,
    publish_page_cache,
    record_page_failure,
)
from .ocr_defaults import (
    DEFAULT_VL_REC_API_MODEL_NAME,
    DEFAULT_VL_REC_BACKEND,
    DEFAULT_VL_REC_MAX_CONCURRENCY,
    DEFAULT_VL_SERVER_URL,
    OCR_LAYOUT_MODEL_NAME,
    OCR_PIPELINE_VERSION,
)
from .utils import image_from_page

logger = logging.getLogger(__name__)

DEFAULT_TOC_VLLM_NAME = "qwen3.7-flash"
_TOC_API_KEY_DISABLED = "exercise-extractor-no-api-key"
OCR_PAGE_BATCH_SIZE = 4


def _toc_ocr_kwargs(args: argparse.Namespace) -> dict[str, str]:
    """目录 OCR 可单独配置；未指定时沿用正文 OCR 配置。"""
    ocr_device = getattr(args, "toc_ocr_device", None)
    if not ocr_device:
        ocr_device = getattr(args, "ocr_device", None)
    ocr_engine = getattr(args, "toc_ocr_engine", None)
    if not ocr_engine:
        ocr_engine = getattr(args, "ocr_engine", None)
    result: dict[str, str] = {}
    if ocr_device:
        result["device"] = ocr_device
    if ocr_engine:
        result["engine"] = ocr_engine
    return result


def _toc_llm_config(args: argparse.Namespace) -> tuple[str, str | None, str | None]:
    """读取目录识别 vLLM 配置；显式空值用于关闭环境变量回退。"""
    model = getattr(args, "toc_vllm_name", None) or DEFAULT_TOC_VLLM_NAME
    configured_url = getattr(args, "toc_api_base_url", None)
    if configured_url is None:
        api_base_url = (
            os.environ.get("TOC_FORGE_API_BASE_URL")
            or os.environ.get("ALIYUN_BASE_URL")
            or os.environ.get("OPENAI_BASE_URL")
        )
    else:
        api_base_url = str(configured_url).strip() or None

    configured_key = getattr(args, "toc_api_key", None)
    if configured_url is not None and not str(configured_url).strip():
        # An explicitly disabled endpoint must not leave any supplied or
        # environment key available to downstream toc_forge defaults.
        api_key = _TOC_API_KEY_DISABLED
    elif configured_key is None:
        api_key = (
            os.environ.get("TOC_FORGE_API_KEY")
            or os.environ.get("ALIYUN_API_KEY")
            or os.environ.get("OPENAI_API_KEY")
        )
    else:
        api_key = str(configured_key).strip() or _TOC_API_KEY_DISABLED
    return model, api_base_url, api_key


def build_sections(
    args: argparse.Namespace,
    *,
    usage_callback: UsageCallback | None = None,
) -> list[SectionNode]:
    """跑 toc_forge 目录识别，返回习题区域小节树。

    toc_forge 内部自带缓存（目录页 layout 检测、toc 树 vllm 结果），
    重复跑只会命中缓存，不会重复调用 OCR/API。文件哈希与目录识别无关，
    由调用方（main.py）自行计算。

    exampaper 不走目录识别：整卷全量 OCR，直接返回整卷节点。
    """
    source_type = getattr(args, "source_type", None)
    if source_type is None:
        suffix = os.path.splitext(args.input)[1].lower()
        source_type = (
            "image"
            if suffix in {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}
            else "pdf"
        )
    if source_type == "image":
        # PyMuPDF 可以直接把常见图片打开为单页文档；图片没有目录可供
        # toc_forge 识别，因此三种模式都从一个整页的合成节点开始，后续
        # 仍复用同一套 OCR、题号切分和题型处理逻辑。
        doc = pymupdf.open(args.input)
        doc_page_count = doc.page_count
        doc.close()
        title = getattr(
            args, "document_name", os.path.splitext(os.path.basename(args.input))[0]
        )
        if args.doc_type == "exampaper":
            return exampaper.build_exampaper_sections(title, doc_page_count)
        return [{
            "title": title,
            "has_exercise": True,
            "exercise_page_range": [1, doc_page_count + 1],
            "children": [],
        }]
    if args.doc_type == "exampaper":
        doc = pymupdf.open(args.input)
        doc_page_count = doc.page_count
        doc.close()
        title = getattr(
            args, "document_name", os.path.splitext(os.path.basename(args.input))[0]
        )
        return exampaper.build_exampaper_sections(title, doc_page_count)
    # toc_forge 的目录页 OCR 与习题页 OCR 应使用同一套 Paddle 推理设备/引擎。
    toc_engine_kwargs = _toc_ocr_kwargs(args)
    # 目录识别改用 OpenAI-compatible vLLM API（视觉模型直接读目录页图片）。
    toc_vllm_name, toc_api_base_url, toc_api_key = _toc_llm_config(args)
    if not toc_api_key or toc_api_key == _TOC_API_KEY_DISABLED:
        logger.warning("未配置 toc_forge API key，目录识别 API 调用可能鉴权失败")
    if not toc_api_base_url:
        logger.warning("未配置 toc_forge API base URL，目录识别 API 调用可能失败")
    toc_started = time.perf_counter()
    logger.info("toc_forge 开始: input=%s", os.path.basename(args.input))
    bookmark_result = toc_forge.bookmark_pdf(
        args.input,
        "./temp",
        write_bookmarked_pdf=False,
        model_dir=args.model_dir,
        cache_dir=os.path.join(args.ocr_cache, "toc_forge"),
        toc_strategy="vllm",
        api_base_url=toc_api_base_url,
        api_key=toc_api_key,
        vllm_name=toc_vllm_name,
        **toc_engine_kwargs,
    )
    logger.info("toc_forge 完成: elapsed=%.1fs", time.perf_counter() - toc_started)
    # toc_forge 0.3+ 已聚合本次目录识别所有实际 LLM 请求的 usage。目录
    # 缓存命中时数字为零，仍报告该次操作，供宿主统一留痕。
    report_usage(
        usage_callback,
        LlmUsage(
            operation="toc_forge.vllm",
            model=toc_vllm_name,
            input_tokens=getattr(bookmark_result, "input_tokens", None),
            output_tokens=getattr(bookmark_result, "output_tokens", None),
        ),
    )
    # toc_forge 0.3+ 返回 BookmarkResult；这里直接取结构化目录树。
    toc_tree = bookmark_result.toc_tree
    # 文档总页数：习题答案节点没有 boundary 时用它收尾
    doc = pymupdf.open(args.input)
    doc_page_count = doc.page_count
    doc.close()
    if args.doc_type == "exercise_book":
        return exercise_book.build_exercise_book_sections(toc_tree, doc_page_count)
    generic_numbered = {}
    if args.doc_type == "textbook":
        from .textbook_regions import prepare_generic_numbered_sections
        with pymupdf.open(args.input) as document:
            toc_tree, generic_numbered = prepare_generic_numbered_sections(toc_tree, document)
    sections = build_section_tree(toc_tree, doc_type=args.doc_type, doc_page_count=doc_page_count)
    if args.doc_type == "textbook":
        from .textbook_regions import locate_text_exercise_regions
        with pymupdf.open(args.input) as document:
            locate_text_exercise_regions(sections, document, generic_numbered)
    return sections


def create_ocr_pipeline(args: argparse.Namespace) -> PaddleOCRVL:
    """初始化 VL OCR pipeline。

    版面模型在本地加载，VL 识别在 ocr_pages 中执行。
    PaddleOCR-VL 的 genai 客户端默认把批大小设为 8192（整批页面合成一批），
    结果收集要等整批全部完成才输出；这里改为 8，ocr_pages 再按
    OCR_PAGE_BATCH_SIZE 分批送入，限制长卷的内存峰值。引擎参数由调用方
    通过 args 传入，CLI 与对外 API 共用同一套配置。
    """
    ocr_engine_kwargs = {}
    if getattr(args, "ocr_device", None):
        ocr_engine_kwargs["device"] = args.ocr_device
    if getattr(args, "ocr_engine", None):
        ocr_engine_kwargs["engine"] = args.ocr_engine
    vl_rec_api_key = getattr(args, "vl_rec_api_key", None)
    if vl_rec_api_key:
        ocr_engine_kwargs["vl_rec_api_key"] = vl_rec_api_key
    backend = getattr(args, "vl_rec_backend", DEFAULT_VL_REC_BACKEND)
    model_root = getattr(args, "model_dir", None)
    if model_root:
        layout_dir = os.path.join(model_root, OCR_LAYOUT_MODEL_NAME)
        engine = getattr(args, "ocr_engine", None)
        if engine == "onnxruntime":
            # toc_forge and PaddleX cache the official ONNX model by this name.
            # Also accept complete ONNX models in the legacy directory.
            for candidate in (f"{layout_dir}_onnx", layout_dir):
                if all(os.path.isfile(os.path.join(candidate, name)) for name in ("inference.yml", "inference.onnx")):
                    ocr_engine_kwargs["layout_detection_model_dir"] = candidate
                    break
        elif (
            engine in (None, "", "paddle", "paddle_static")
            and os.path.isfile(os.path.join(layout_dir, "inference.yml"))
            and os.path.isfile(os.path.join(layout_dir, "inference.pdiparams"))
            and (
                os.path.isfile(os.path.join(layout_dir, "inference.json"))
                or os.path.isfile(os.path.join(layout_dir, "inference.pdmodel"))
            )
        ):
            ocr_engine_kwargs["layout_detection_model_dir"] = layout_dir
        # Without a complete local override, PaddleX fetches the configured model.
        # PaddleOCR-VL's vllm-server backend runs recognition remotely; the
        # model directory is only useful to local recognition backends.
        if backend == "native":
            for model_name in (DEFAULT_VL_REC_API_MODEL_NAME, "PaddleOCR-VL-1.8"):
                vl_model_dir = os.path.join(model_root, model_name)
                if os.path.isdir(vl_model_dir):
                    ocr_engine_kwargs["vl_rec_model_dir"] = vl_model_dir
                    break
    pipeline = PaddleOCRVL(
        pipeline_version=OCR_PIPELINE_VERSION,
        vl_rec_backend=backend,
        vl_rec_server_url=getattr(
            args, "vl_rec_server_url",
            getattr(args, "vl_server_url", DEFAULT_VL_SERVER_URL),
        ),
        vl_rec_max_concurrency=getattr(
            args, "vl_rec_max_concurrency", DEFAULT_VL_REC_MAX_CONCURRENCY
        ),
        vl_rec_api_model_name=getattr(
            args, "vl_rec_api_model_name", DEFAULT_VL_REC_API_MODEL_NAME
        ),
        **ocr_engine_kwargs,
    )
    try:
        pipeline.paddlex_pipeline.vl_rec_model.batch_sampler.batch_size = 8
    except Exception as e:
        logger.warning("设置 VL 识别批大小失败（保持默认 8192）: %s", e)
    return pipeline


def _save_ocr_result(
    res, page_num: int, markdown_path: str, *, replace_ready: bool = False
) -> None:
    """把单页结果写到临时目录，校验 Markdown/JSON 后原子发布。"""
    if page_cache_is_ready(markdown_path, page_num) and not replace_ready:
        return
    staging_dir = create_page_staging_dir(markdown_path, page_num)
    try:
        res.save_to_markdown(
            save_path=os.path.join(staging_dir, "page.md"),
            show_formula_number=True,
        )
        # parsing_res_list 同时保留 block_content/block_bbox；Markdown 与 JSON
        # 必须作为同一页缓存一起成功，不能暴露其中任意一个半成品。
        res.save_to_json(
            save_path=os.path.join(staging_dir, "page.json"), ensure_ascii=False
        )
        publish_page_cache(staging_dir, markdown_path, page_num, replace_ready=replace_ready)
        clear_page_failure(markdown_path, page_num)
    finally:
        discard_page_staging(staging_dir)


def _ocr_result_markdown(res, markdown_path: str) -> str:
    """Read a result before publishing so bad generated text never enters the cache."""
    os.makedirs(markdown_path, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".ocr_probe.", dir=markdown_path) as directory:
        path = os.path.join(directory, "page.md")
        res.save_to_markdown(save_path=path, show_formula_number=True)
        with open(path, encoding="utf-8") as stream:
            return stream.read()


def _retry_answer_lines(res, image, markdown_path: str, pipeline: PaddleOCRVL):
    """Retry a garbled page once after masking high-confidence writing lines."""
    if not is_repetition_garbage(_ocr_result_markdown(res, markdown_path)):
        return res
    cleaned, line_count = mask_answer_lines(image)
    if not line_count:
        return res
    try:
        retry = next(pipeline.predict_iter([cleaned]))
        if not is_repetition_garbage(_ocr_result_markdown(retry, markdown_path)):
            logger.info("OCR 答题线乱码重试成功，遮盖 %d 条线", line_count)
            return retry
    except Exception as error:
        logger.warning("OCR 答题线重试失败，保留初次结果: %s", error)
    return res


def _repair_cached_answer_lines(
    doc, sections: list[SectionNode], markdown_path: str,
    pipeline: PaddleOCRVL, *, skip_pages: set[int], check_cancelled: Callable[[], None],
) -> None:
    """Revisit old bad caches without invalidating every healthy OCR page."""
    if not os.path.isdir(markdown_path):
        return
    wanted_pages: set[int] = set()

    def visit(node: SectionNode) -> None:
        if node.get("has_exercise") or node.get("is_answers"):
            start, end = node["exercise_page_range"]
            wanted_pages.update(range(start, end))
        for child in node.get("children", []):
            visit(child)

    for section in sections:
        visit(section)
    for entry in os.scandir(markdown_path):
        check_cancelled()
        if not entry.is_dir() or not re.fullmatch(r"page_\d+", entry.name):
            continue
        page_num = int(entry.name[5:])
        if (page_num in skip_pages or page_num not in wanted_pages
                or page_num < 1 or page_num > doc.page_count
                or not page_cache_is_ready(markdown_path, page_num)):
            continue
        with open(os.path.join(entry.path, "page.md"), encoding="utf-8") as stream:
            if not is_repetition_garbage(stream.read()):
                continue
        image = image_from_page(doc[page_num - 1])
        cleaned, line_count = mask_answer_lines(image)
        if not line_count:
            continue
        check_cancelled()
        try:
            result = next(pipeline.predict_iter([cleaned]))
            if is_repetition_garbage(_ocr_result_markdown(result, markdown_path)):
                continue
            _save_ocr_result(result, page_num, markdown_path, replace_ready=True)
            logger.info("修复第 %d 页旧 OCR 答题线乱码缓存（%d 条线）", page_num, line_count)
        except Exception as error:
            logger.warning("第 %d 页旧 OCR 缓存修复失败，保留原结果: %s", page_num, error)


def _page_declared_blank(page) -> bool:
    """只跳过 PDF 文字层明确标出的空白或版权尾页。"""
    lines = [line.strip() for line in page.get_text("text").splitlines()]
    lines = [line for line in lines if line]
    if any(line.lower() == "there are no questions printed on this page"
           for line in lines):
        return True
    non_header = [
        line for line in lines
        if not re.fullmatch(
            r"\d{1,3}|\d{4}/\d{1,2}/[A-Z]/[A-Z]/\d{2}|©\s*UCLES\s*\d{4}",
            line,
        )
    ]
    if non_header and non_header[0].lower().startswith("permission to reproduce"):
        return True
    if "BLANK PAGE" not in lines:
        return False
    return all(
        line == "BLANK PAGE"
        or re.fullmatch(
            r"\d{1,3}|\d{4}/\d{1,2}/[A-Z]/[A-Z]/\d{2}"
            r"|©\s*UCLES\s*\d{4}|\[Turn over\]?",
            line,
            re.IGNORECASE,
        )
        for line in lines
    )


def _cache_declared_blank_page(markdown_path: str, page_num: int) -> None:
    """为明确空白页发布可复用缓存，不向视觉模型发送无题内容。"""
    staging_dir = create_page_staging_dir(markdown_path, page_num)
    try:
        with open(os.path.join(staging_dir, "page.md"), "w", encoding="utf-8") as stream:
            stream.write("BLANK PAGE\n")
        with open(os.path.join(staging_dir, "page.json"), "w", encoding="utf-8") as stream:
            json.dump({"parsing_res_list": []}, stream)
        publish_page_cache(staging_dir, markdown_path, page_num)
        clear_page_failure(markdown_path, page_num)
    finally:
        discard_page_staging(staging_dir)


def _ocr_single_page(
    doc, page_num: int, markdown_path: str, pipeline: PaddleOCRVL,
    check_cancelled: Callable[[], None],
) -> None:
    """单页 OCR；失败时记录 FAILED 标记并跳过，不让整本中断。"""
    if page_cache_is_ready(markdown_path, page_num):
        return
    try:
        img = image_from_page(doc[page_num - 1])
        check_cancelled()
        res = next(pipeline.predict_iter([img]))
        check_cancelled()
        res = _retry_answer_lines(res, img, markdown_path, pipeline)
        _save_ocr_result(res, page_num, markdown_path)
    except CancelledError:
        raise
    except Exception as e:
        logger.error("第 %d 页 OCR 失败，跳过: %s", page_num, e)
        record_page_failure(markdown_path, page_num, e)


def ocr_pages(
    args: argparse.Namespace,
    sections: list[SectionNode],
    markdown_path: str,
    pipeline: PaddleOCRVL,
) -> None:
    """在 PDF hash 文件锁内补齐 OCR 页面，避免相同文档并发写缓存。"""
    with ocr_cache_lock(markdown_path, getattr(args, "check_cancelled", None)):
        _ocr_pages_locked(args, sections, markdown_path, pipeline)


def _ocr_pages_locked(
    args: argparse.Namespace,
    sections: list[SectionNode],
    markdown_path: str,
    pipeline: PaddleOCRVL,
) -> None:
    """锁内重新检查缺页并生产缓存；调用方不得绕过 ``ocr_pages``。"""
    # 缺页必须在取得锁之后计算：等待锁期间，另一个请求可能已经完成 OCR。
    check_cancelled = getattr(args, "check_cancelled", None) or (lambda: None)
    pages_to_ocr = collect_pages_to_ocr(sections, markdown_path)
    new_pages = set(pages_to_ocr)
    if not pages_to_ocr:
        logger.info("所有习题页均已有缓存，检查历史答题线乱码")
        if not args.input:
            return
    if pages_to_ocr and not args.input:
        raise SystemExit(
            f"还有 {len(pages_to_ocr)} 页未缓存（如第 {pages_to_ocr[0]} 页），"
            "补 OCR 需要 --input"
        )
    logger.info("待 OCR 页面 %d 个: %s", len(pages_to_ocr), pages_to_ocr[:30])
    doc = pymupdf.open(args.input)
    try:
        blank_pages = []
        for page_num in pages_to_ocr:
            check_cancelled()
            if _page_declared_blank(doc[page_num - 1]):
                blank_pages.append(page_num)
        for page_num in blank_pages:
            check_cancelled()
            _cache_declared_blank_page(markdown_path, page_num)
        if blank_pages:
            logger.info("跳过 PDF 明确标注的空白页: %s", blank_pages)
            pages_to_ocr = [
                page_num for page_num in pages_to_ocr
                if page_num not in blank_pages
            ]
        for start in range(0, len(pages_to_ocr), OCR_PAGE_BATCH_SIZE):
            check_cancelled()
            batch_pages = pages_to_ocr[start:start + OCR_PAGE_BATCH_SIZE]
            try:
                imgs = [image_from_page(doc[page_num - 1]) for page_num in batch_pages]
                check_cancelled()
                batch_results = list(pipeline.predict_iter(imgs))
                for idx, res in enumerate(batch_results):
                    if idx >= len(batch_pages):
                        break
                    check_cancelled()
                    res = _retry_answer_lines(res, imgs[idx], markdown_path, pipeline)
                    _save_ocr_result(res, batch_pages[idx], markdown_path)
                # 服务端可能正常结束却少返回页面；只补本批的缺页。
                missing = [
                    p for p in batch_pages
                    if not page_cache_is_ready(markdown_path, p)
                ]
                if missing:
                    check_cancelled()
                    logger.warning(
                        "批量 OCR 后仍有 %d 页未产出结果，逐页补跑: %s",
                        len(missing), missing,
                    )
                    fallback_pipeline = create_ocr_pipeline(args)
                    for page_num in missing:
                        check_cancelled()
                        _ocr_single_page(
                            doc, page_num, markdown_path,
                            fallback_pipeline, check_cancelled,
                        )
            except CancelledError:
                raise
            except Exception as e:
                check_cancelled()
                logger.warning("批量 OCR 失败，重建 pipeline 逐页处理并跳过失败页: %s", e)
                # 批量异常后 paddlex 的异步状态可能已损坏，重建 pipeline。
                fallback_pipeline = create_ocr_pipeline(args)
                pipeline = fallback_pipeline
                for page_num in batch_pages:
                    check_cancelled()
                    _ocr_single_page(
                        doc, page_num, markdown_path,
                        fallback_pipeline, check_cancelled,
                    )
        _repair_cached_answer_lines(
            doc, sections, markdown_path, pipeline,
            skip_pages=new_pages, check_cancelled=check_cancelled,
        )
    finally:
        doc.close()
