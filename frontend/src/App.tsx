import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Alert, Button, Popover, Tooltip } from "antd";
import { DownloadOutlined, SaveOutlined, SettingOutlined } from "@ant-design/icons";
import { CodeXml, Eye, Rows2 } from "lucide-react";
import MarkdownEditor from "./components/MarkdownEditor";
import MarkdownViewer from "./components/MarkdownViewer";
import SectionBar from "./components/SectionBar";
import ServiceSettingsModal from "./components/ServiceSettingsModal";
import UploadPanel from "./components/UploadPanel";
import type { SectionTab } from "./components/SectionBar";
import { readExtractionEvents } from "./extractionStream";
import { apiErrorDetail, httpError, requestApi } from "./apiErrors";

export type DocType = "textbook" | "exercise_book" | "exampaper";
type Exercise = {
  number?: string | number;
  original_number?: string | number | null;
  separator?: string;
  pages?: number[];
  bbox?: Array<{ page?: number }>;
  content?: string;
  answer?: string;
  solution_steps?: string;
  question_type?: string;
};
type Section = {
  title?: string;
  path?: string[] | string;
  exercises?: Exercise[];
  exercise_count?: number;
  content?: { original?: string };
  is_answers?: boolean;
  index?: number;
  document_name?: string;
};
type ExtractionResult = {
  sections: Section[];
  revision: string;
  image_base_url: string;
  download_url: string;
  storage: "local" | "oss";
};
type ExtractionPreview = Pick<ExtractionResult, "sections" | "image_base_url">;
type ServiceState = "online" | "offline" | "unconfigured" | "unknown";
type OcrStatus = { state: ServiceState; detail: string };
type OcrStatusResponse = { toc: OcrStatus; page: OcrStatus };
const resultViews = [
  { mode: "reading", label: "阅读", Icon: Eye },
  { mode: "source", label: "编辑源码", Icon: CodeXml },
  { mode: "split", label: "上下分栏", Icon: Rows2 },
] as const;
type ResultView = (typeof resultViews)[number]["mode"];

const initialOcrStatus: OcrStatusResponse = {
  toc: { state: "unknown", detail: "尚未探测服务状态" },
  page: { state: "unknown", detail: "尚未探测服务状态" },
};
const serviceLabel: Record<ServiceState, string> = {
  online: "可用",
  offline: "异常",
  unconfigured: "未配置",
  unknown: "未知",
};
const ocrServices = [
  { key: "toc", name: "目录 OCR" },
  { key: "page", name: "正文 OCR" },
] as const;

function firstPage(section: Section | undefined): number | null {
  const exercise = section?.exercises?.find(
    (item) => item.pages?.length || item.bbox?.length,
  );
  return exercise?.pages?.[0] ?? exercise?.bbox?.[0]?.page ?? null;
}
function markdownFor(section: Section | undefined): string {
  if (!section) return "";
  if (section.content?.original) return section.content.original;
  return (section.exercises || [])
    .map((item, index) => {
      const body = [
        `*${item.original_number || item.number || index + 1}${item.separator || "."}* ${item.content || ""}`,
      ];
      if (item.solution_steps) body.push(`**解：** ${item.solution_steps}`);
      if (item.answer) body.push(`**答：** ${item.answer}`);
      return body.join("\n\n");
    })
    .join("\n\n");
}

function matchingScrollTop(source: HTMLElement, target: HTMLElement): number {
  const sourceRange = source.scrollHeight - source.clientHeight;
  if (sourceRange <= 0) return 0;
  const progress = Math.max(0, Math.min(1, source.scrollTop / sourceRange));
  return progress * (target.scrollHeight - target.clientHeight);
}

export default function App() {
  const [uploading, setUploading] = useState(false);
  const [extractionStopped, setExtractionStopped] = useState(false);
  const extractionRequestRef = useRef<AbortController | null>(null);
  const [ossAvailable, setOssAvailable] = useState(false);
  const [result, setResult] = useState<ExtractionResult | null>(null);
  const [preview, setPreview] = useState<ExtractionPreview | null>(null);
  const [selectedIndex, setSelectedIndex] = useState<number | null>(null);
  const [jumpToPage, setJumpToPage] = useState<number | null>(null);
  const [resultView, setResultView] = useState<ResultView>("reading");
  const [sourceDrafts, setSourceDrafts] = useState<Record<number, string>>({});
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const saveRequestRef = useRef<AbortController | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [ocrStatus, setOcrStatus] =
    useState<OcrStatusResponse>(initialOcrStatus);
  const [lastProbeAt, setLastProbeAt] = useState("");
  const [probing, setProbing] = useState(false);
  const [error, setError] = useState("");
  const [leftPaneWidth, setLeftPaneWidth] = useState<number | null>(null);
  const [resizing, setResizing] = useState(false);
  const workspaceRef = useRef<HTMLDivElement>(null);
  const leftPaneRef = useRef<HTMLElement>(null);
  const resultViewRef = useRef<HTMLDivElement>(null);
  const pendingPreviewScrollTop = useRef<number | null>(null);
  const syncedScrollPositions = useRef(new WeakMap<HTMLElement, number>());
  const resizeState = useRef<{
    pointerId: number;
    startX: number;
    startWidth: number;
  } | null>(null);
  const [extractButtonHost, setExtractButtonHost] =
    useState<HTMLDivElement | null>(null);
  const statusPromiseRef = useRef<Promise<void> | null>(null);

  const setSyncedScrollTop = useCallback((target: HTMLElement, scrollTop: number) => {
    const previousTop = target.scrollTop;
    target.scrollTop = scrollTop;
    if (target.scrollTop !== previousTop) {
      syncedScrollPositions.current.set(target, target.scrollTop);
    }
  }, []);

  useLayoutEffect(() => {
    const scrollTop = pendingPreviewScrollTop.current;
    pendingPreviewScrollTop.current = null;
    const view = resultViewRef.current;
    const preview = view?.querySelector<HTMLElement>(".markdown-viewer-content");
    if (!preview || scrollTop === null) return;

    setSyncedScrollTop(preview, scrollTop);
    if (resultView === "split") {
      const editor = view?.querySelector<HTMLElement>(".markdown-source-view");
      if (editor) setSyncedScrollTop(editor, matchingScrollTop(preview, editor));
    }
  }, [resultView, setSyncedScrollTop]);

  const refreshOcrStatus = useCallback(() => {
    if (statusPromiseRef.current) return statusPromiseRef.current;
    setProbing(true);
    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort(), 9_000);
    const request = (async () => {
      try {
        const response = await requestApi("/api/ocr-status", {
          signal: controller.signal,
        });
        if (!response.ok) throw httpError(response, await response.json().catch(() => null));
        const payload = (await response.json()) as Partial<OcrStatusResponse>;
        const normalize = (
          value: Partial<OcrStatus> | undefined,
        ): OcrStatus => {
          const state = value?.state;
          if (
            state !== "online" &&
            state !== "offline" &&
            state !== "unconfigured" &&
            state !== "unknown"
          ) {
            return { state: "unknown", detail: "状态响应格式无效" };
          }
          return {
            state,
            detail:
              typeof value?.detail === "string"
                ? value.detail
                : serviceLabel[state],
          };
        };
        setOcrStatus({
          toc: normalize(payload.toc),
          page: normalize(payload.page),
        });
      } catch (reason) {
        const detail =
          reason instanceof Error && reason.name === "AbortError"
            ? "探测超时"
            : reason instanceof Error
              ? `无法查询状态：${reason.message}`
              : "无法查询服务状态";
        setOcrStatus({
          toc: { state: "unknown", detail },
          page: { state: "unknown", detail },
        });
      } finally {
        window.clearTimeout(timeout);
        setLastProbeAt(new Date().toLocaleTimeString());
        setProbing(false);
      }
    })();
    statusPromiseRef.current = request.finally(() => {
      statusPromiseRef.current = null;
    });
    return statusPromiseRef.current;
  }, []);
  const refreshOcrStatusAfterCurrent = useCallback(async () => {
    const current = statusPromiseRef.current;
    if (current) await current;
    await refreshOcrStatus();
  }, [refreshOcrStatus]);

  useEffect(() => {
    fetch("/api/config")
      .then((response) => (response.ok ? response.json() : null))
      .then((config) => setOssAvailable(Boolean(config?.oss_available)))
      .catch(() => setOssAvailable(false));
  }, []);

  useEffect(() => () => {
    const request = extractionRequestRef.current;
    extractionRequestRef.current = null;
    request?.abort();
  }, []);

  useEffect(() => {
    void refreshOcrStatus();
    const interval = window.setInterval(() => void refreshOcrStatus(), 30_000);
    const onVisibilityChange = () => {
      if (document.visibilityState === "visible") void refreshOcrStatus();
    };
    document.addEventListener("visibilitychange", onVisibilityChange);
    return () => {
      window.clearInterval(interval);
      document.removeEventListener("visibilitychange", onVisibilityChange);
    };
  }, [refreshOcrStatus]);

  const displayedResult = result ?? preview;
  const sections = useMemo(
    () =>
      (displayedResult?.sections || []).map((section, index) => ({
        ...section,
        index: section.index ?? index,
        title: section.title || `章节 ${index + 1}`,
        exercise_count:
          section.exercise_count ?? section.exercises?.length ?? 0,
      })),
    [displayedResult],
  );
  const currentSection = sections.find(
    (section) => section.index === selectedIndex,
  );
  const originalMarkdown = markdownFor(currentSection);
  const sectionIndex = currentSection?.index;
  const markdown = sectionIndex === undefined
    ? originalMarkdown
    : sourceDrafts[sectionIndex] ?? originalMarkdown;
  const hasDrafts = Object.keys(sourceDrafts).length > 0;
  const saveTooltip = saving ? "正在保存校对…"
    : hasDrafts ? "保存校对并更新题目和下载文件"
      : saved ? "校对已保存" : "暂无需要保存的修改";
  const onlineCount = ocrServices.filter(({ key }) => ocrStatus[key].state === "online").length;
  const ocrState = onlineCount === ocrServices.length ? "online" : onlineCount ? "partial" : "offline";
  const ocrSummary = ocrState === "online" ? "全部可用" : ocrState === "partial" ? "部分可用" : "均不可用";

  const ocrToolbarActions = (
    <div className="ocr-status-group">
      <Popover
        title="OCR 服务状态"
        placement="bottomRight"
        trigger={["hover", "focus", "click"]}
        content={
          <div className="ocr-status-card">
            {ocrServices.map(({ key, name }) => (
              <div key={key}>
                <strong>{name} · {serviceLabel[ocrStatus[key].state]}</strong>
                <div>{ocrStatus[key].detail}</div>
              </div>
            ))}
            <small>{probing ? "正在探测…" : `上次探测：${lastProbeAt || "等待探测"}`}</small>
          </div>
        }
      >
        <button className="ocr-status-item" type="button" aria-label={`OCR 服务状态：${ocrSummary}`}>
          <span className={`ocr-status-dot ${ocrState}`} aria-hidden="true" />
          OCR
        </button>
      </Popover>
      <Tooltip title="OCR 与 OSS 设置">
        <Button
          className="settings-open-button"
          size="small"
          type="text"
          aria-label="OCR 与 OSS 设置"
          icon={<SettingOutlined />}
          onClick={() => setSettingsOpen(true)}
        />
      </Tooltip>
    </div>
  );

  const handleUpload = async (
    files: File[],
    docType: DocType,
    useOss: boolean,
  ) => {
    if (extractionRequestRef.current) return;
    const controller = new AbortController();
    extractionRequestRef.current = controller;
    setUploading(true);
    setExtractionStopped(false);
    setError("");
    setResult(null);
    setPreview(null);
    setSelectedIndex(null);
    setJumpToPage(null);
    setResultView("reading");
    setSourceDrafts({});
    setSaved(false);
    const body = new FormData();
    files.forEach((file) => body.append("files", file));
    body.append("doc_type", docType);
    body.append("use_oss", String(useOss));
    try {
      const response = await requestApi("/api/extract/stream", {
        method: "POST", body, signal: controller.signal,
      });
      if (!response.ok) {
        throw httpError(response, await response.json().catch(() => null));
      }
      let receivedSection = false;
      for await (const { event, data } of readExtractionEvents(response)) {
        if (extractionRequestRef.current !== controller) return;
        if (event === "section") {
          const { section, image_base_url } = data as { section: Section; image_base_url: string };
          setPreview((previous) => ({ sections: [...(previous?.sections ?? []), section], image_base_url }));
          if (!receivedSection) {
            receivedSection = true;
            setSelectedIndex(section.index ?? 0);
            setJumpToPage(firstPage(section));
          }
        } else if (event === "complete") {
          const next = data as ExtractionResult;
          setResult(next);
          setPreview(null);
          return;
        } else if (event === "error") {
          throw new Error(apiErrorDetail(data) ?? "提取服务报告了错误，请检查 OCR 服务状态和 Web 服务日志。");
        }
      }
      throw new Error("连接在收到完整提取结果前关闭。请检查网络或 Web 服务是否重启，再重新提取。");
    } catch (reason) {
      if (extractionRequestRef.current === controller) {
        setPreview(null);
        setError(reason instanceof Error ? reason.message : "提取失败。请检查 Web 服务日志。");
      }
    } finally {
      if (extractionRequestRef.current === controller) {
        extractionRequestRef.current = null;
        setUploading(false);
      }
    }
  };

  const stopExtraction = () => {
    const controller = extractionRequestRef.current;
    if (!controller) return;
    extractionRequestRef.current = null;
    controller.abort();
    setUploading(false);
    setPreview(null);
    setSelectedIndex(null);
    setJumpToPage(null);
    setExtractionStopped(true);
  };

  const saveDrafts = async () => {
    if (!result || !hasDrafts || saveRequestRef.current) return;

    const edits = sections.flatMap((section, index) => {
      const draft = sourceDrafts[section.index];
      return draft === undefined ? [] : [{ index, markdown: draft }];
    });
    const controller = new AbortController();
    saveRequestRef.current = controller;
    setSaving(true);
    setError("");
    try {
      const response = await requestApi(result.image_base_url.replace(/\/$/, ""), {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ revision: result.revision, sections: edits }),
        signal: controller.signal,
      });
      const payload = await response.json().catch(() => null);
      if (!response.ok) throw httpError(response, payload);
      if (!Array.isArray(payload?.sections) || typeof payload.revision !== "string") {
        throw new Error("服务器返回的保存结果缺少章节或版本信息。");
      }
      if (saveRequestRef.current === controller) {
        setResult(payload as ExtractionResult);
        setSourceDrafts({});
        setSaved(true);
      }
    } catch (reason) {
      if (saveRequestRef.current === controller) {
        setError(`保存校对失败，草稿仍在当前页面。${reason instanceof Error ? reason.message : "请检查 Web 服务日志。"}`);
      }
    } finally {
      if (saveRequestRef.current === controller) {
        saveRequestRef.current = null;
        setSaving(false);
      }
    }
  };

  const startResize = (event: React.PointerEvent<HTMLDivElement>) => {
    if (event.button !== 0 || !leftPaneRef.current) return;
    event.preventDefault();
    resizeState.current = {
      pointerId: event.pointerId,
      startX: event.clientX,
      startWidth: leftPaneRef.current.getBoundingClientRect().width,
    };
    event.currentTarget.setPointerCapture(event.pointerId);
    setResizing(true);
  };
  const moveResize = (event: React.PointerEvent<HTMLDivElement>) => {
    const drag = resizeState.current;
    const workspace = workspaceRef.current;
    if (!drag || drag.pointerId !== event.pointerId || !workspace) return;
    const minLeft = 320;
    const minRight = 360;
    const divider = 6;
    const maxLeft = Math.max(
      minLeft,
      workspace.clientWidth - minRight - divider,
    );
    setLeftPaneWidth(
      Math.min(
        maxLeft,
        Math.max(minLeft, drag.startWidth + event.clientX - drag.startX),
      ),
    );
  };
  const endResize = (event: React.PointerEvent<HTMLDivElement>) => {
    if (resizeState.current?.pointerId !== event.pointerId) return;
    resizeState.current = null;
    if (event.currentTarget.hasPointerCapture(event.pointerId))
      event.currentTarget.releasePointerCapture(event.pointerId);
    setResizing(false);
  };
  const resetUpload = () => {
    saveRequestRef.current?.abort();
    saveRequestRef.current = null;
    setSaving(false);
    setSaved(false);
    setExtractionStopped(false);
    setResult(null);
    setPreview(null);
    setSourceDrafts({});
    setSelectedIndex(null);
    setJumpToPage(null);
    setError("");
  };
  const syncSplitScroll = (event: React.UIEvent<HTMLDivElement>) => {
    const source = event.target;
    if (!(source instanceof HTMLElement)) return;

    // Programmatic scrolling also fires a scroll event. Ignore that echo only.
    const previousSync = syncedScrollPositions.current.get(source);
    syncedScrollPositions.current.delete(source);
    if (previousSync === source.scrollTop) return;

    const editor = event.currentTarget.querySelector<HTMLElement>(".markdown-source-view");
    const preview = event.currentTarget.querySelector<HTMLElement>(".markdown-viewer-content");
    const target = source === editor ? preview : source === preview ? editor : null;
    if (!target || source.scrollHeight <= source.clientHeight) return;
    setSyncedScrollTop(target, matchingScrollTop(source, target));
  };
  const changeResultView = (mode: ResultView) => {
    if (mode === resultView) return;
    const preview = resultViewRef.current?.querySelector<HTMLElement>(".markdown-viewer-content");
    pendingPreviewScrollTop.current = preview?.scrollTop ?? null;
    setResultView(mode);
  };

  return (
    <div className="app">
      <main className="main-pane">
        <div
          ref={workspaceRef}
          className={`extract-workspace${resizing ? " is-resizing" : ""}`}
        >
          <section
            ref={leftPaneRef}
            className="left-pane"
            style={
              leftPaneWidth === null
                ? undefined
                : { width: `${leftPaneWidth}px`, flex: "0 0 auto" }
            }
          >
            <UploadPanel
              uploading={uploading}
              ossAvailable={ossAvailable}
              onUpload={handleUpload}
              onStopExtraction={stopExtraction}
              onFilesChange={() => setExtractionStopped(false)}
              extractButtonHost={extractButtonHost}
              extracted={Boolean(result)}
              jumpToPage={jumpToPage}
              onReset={resetUpload}
              toolbarActions={ocrToolbarActions}
            />
          </section>
          <div
            className="extract-pane-resizer"
            role="separator"
            aria-orientation="vertical"
            aria-label="调整左右预览宽度"
            onPointerDown={startResize}
            onPointerMove={moveResize}
            onPointerUp={endResize}
            onPointerCancel={endResize}
          />
          <section className="right-pane">
            <div className="right-top">
              <div className="right-section-toolbar">
                <SectionBar
                  sections={sections as SectionTab[]}
                  selectedIndex={selectedIndex}
                  onSelect={(index) => {
                    const section = sections.find(
                      (item) => item.index === index,
                    );
                    setSelectedIndex(index);
                    setJumpToPage(firstPage(section));
                  }}
                />
                {uploading && sections.length > 0 && (
                  <span className="extraction-section-progress" role="status">
                    已提取 {sections.length} 节，仍在提取…
                  </span>
                )}
                {result && (
                  <div className="result-toolbar-actions">
                    <div
                      className="result-view-toggle"
                      role="group"
                      aria-label="结果视图"
                    >
                      {resultViews.map(({ mode, label, Icon }) => (
                        <Tooltip key={mode} title={label} trigger={["hover", "focus"]}>
                          <button
                            type="button"
                            aria-label={label}
                            aria-pressed={resultView === mode}
                            onClick={() => changeResultView(mode)}
                          >
                            <Icon size={15} aria-hidden="true" />
                          </button>
                        </Tooltip>
                      ))}
                    </div>
                    <Tooltip title={saveTooltip} trigger={["hover", "focus"]}>
                      <span>
                        <Button
                          size="small"
                          aria-label="保存校对"
                          disabled={!hasDrafts}
                          loading={saving}
                          icon={<SaveOutlined />}
                          onClick={() => void saveDrafts()}
                        />
                      </span>
                    </Tooltip>
                    <Tooltip
                      title={hasDrafts ? "保存校对后下载 ZIP" : `下载 ZIP · 图片存储：${result.storage === "oss" ? "OSS" : "本地"}`}
                      trigger={["hover", "focus"]}
                    >
                      <span className="result-download">
                        <Button
                          size="small"
                          href={hasDrafts ? undefined : result.download_url}
                          disabled={hasDrafts}
                          download
                          aria-label="下载 ZIP"
                          icon={<DownloadOutlined />}
                        />
                      </span>
                    </Tooltip>
                  </div>
                )}
              </div>
            </div>
            <div className="right-bottom">
              {!displayedResult && (
                <div
                  ref={setExtractButtonHost}
                  className="extract-center-action"
                />
              )}
              {error && (
                <Alert
                  className="extract-error"
                  type="error"
                  showIcon
                  message={error}
                  closable
                  onClose={() => setError("")}
                />
              )}
              {displayedResult ? (
                <div
                  ref={resultViewRef}
                  className={`result-view-content result-view-${resultView}`}
                  onScrollCapture={resultView === "split" ? syncSplitScroll : undefined}
                >
                  {result && resultView !== "reading" && (
                    <MarkdownEditor
                      key={`editor:${sectionIndex}`}
                      value={markdown}
                      disabled={sectionIndex === undefined || saving}
                      onChange={(value) => {
                        if (sectionIndex === undefined) return;
                        setSourceDrafts((drafts) => {
                          const next = { ...drafts };
                          if (value === originalMarkdown) delete next[sectionIndex];
                          else next[sectionIndex] = value;
                          return next;
                        });
                      }}
                    />
                  )}
                  <MarkdownViewer
                    key={`section:${sectionIndex}`}
                    markdown={markdown}
                    exercises={markdown === originalMarkdown ? currentSection?.exercises || [] : []}
                    imageBaseUrl={displayedResult.image_base_url}
                    onPageSelect={setJumpToPage}
                  />
                </div>
              ) : uploading ? (
                <div className="extract-running" role="status">
                  正在识别并整理习题…
                </div>
              ) : extractionStopped ? (
                <div className="extract-running" role="status">
                  已终止提取。可以使用当前文件重新开始。
                </div>
              ) : (
                <div className="extract-empty-hint">
                  导入资料后，选择类型并开始提取
                </div>
              )}
            </div>
          </section>
        </div>
      </main>
      <ServiceSettingsModal
        open={settingsOpen}
        onClose={() => setSettingsOpen(false)}
        onSaved={setOssAvailable}
        onRefreshStatus={refreshOcrStatusAfterCurrent}
        ocrStatus={ocrStatus}
        lastProbeAt={lastProbeAt}
        probing={probing}
      />
    </div>
  );
}
