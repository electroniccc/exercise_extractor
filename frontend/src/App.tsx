import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Alert, Button, Tooltip } from "antd";
import { DownloadOutlined, SettingOutlined } from "@ant-design/icons";
import MarkdownViewer from "./components/MarkdownViewer";
import SectionBar from "./components/SectionBar";
import ServiceSettingsModal from "./components/ServiceSettingsModal";
import UploadPanel from "./components/UploadPanel";
import type { SectionTab } from "./components/SectionBar";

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
  image_base_url: string;
  download_url: string;
  storage: "local" | "oss";
};
type ServiceState = "online" | "offline" | "unconfigured" | "unknown";
type OcrStatus = { state: ServiceState; detail: string };
type OcrStatusResponse = { toc: OcrStatus; page: OcrStatus };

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

export default function App() {
  const [uploading, setUploading] = useState(false);
  const [ossAvailable, setOssAvailable] = useState(false);
  const [result, setResult] = useState<ExtractionResult | null>(null);
  const [selectedIndex, setSelectedIndex] = useState<number | null>(null);
  const [jumpToPage, setJumpToPage] = useState<number | null>(null);
  const [showSource, setShowSource] = useState(false);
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
  const resizeState = useRef<{
    pointerId: number;
    startX: number;
    startWidth: number;
  } | null>(null);
  const [extractButtonHost, setExtractButtonHost] =
    useState<HTMLDivElement | null>(null);
  const statusPromiseRef = useRef<Promise<void> | null>(null);

  const refreshOcrStatus = useCallback(() => {
    if (statusPromiseRef.current) return statusPromiseRef.current;
    setProbing(true);
    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort(), 9_000);
    const request = (async () => {
      try {
        const response = await fetch("/api/ocr-status", {
          signal: controller.signal,
        });
        if (!response.ok) throw new Error(`状态接口返回 ${response.status}`);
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

  const sections = useMemo(
    () =>
      (result?.sections || []).map((section, index) => ({
        ...section,
        index: section.index ?? index,
        title: section.title || `章节 ${index + 1}`,
        exercise_count:
          section.exercise_count ?? section.exercises?.length ?? 0,
      })),
    [result],
  );
  const currentSection = sections.find(
    (section) => section.index === selectedIndex,
  );
  const markdown = markdownFor(currentSection);

  const handleUpload = async (
    files: File[],
    docType: DocType,
    useOss: boolean,
  ) => {
    setUploading(true);
    setError("");
    setResult(null);
    setShowSource(false);
    const body = new FormData();
    files.forEach((file) => body.append("files", file));
    body.append("doc_type", docType);
    body.append("use_oss", String(useOss));
    try {
      const response = await fetch("/api/extract", { method: "POST", body });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok)
        throw new Error(
          payload.detail || payload.error || `提取失败（${response.status}）`,
        );
      const next = {
        ...payload,
        sections: Array.isArray(payload.sections) ? payload.sections : [],
      } as ExtractionResult;
      setResult(next);
      const first = next.sections[0];
      setSelectedIndex(first ? (first.index ?? 0) : null);
      setJumpToPage(firstPage(first));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "提取失败，请重试。");
    } finally {
      setUploading(false);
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
    setResult(null);
    setSelectedIndex(null);
    setJumpToPage(null);
    setError("");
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
              extractButtonHost={extractButtonHost}
              extracted={Boolean(result)}
              jumpToPage={jumpToPage}
              onReset={resetUpload}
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
                {result && (
                  <div className="result-toolbar-actions">
                    <div
                      className="result-view-toggle"
                      role="group"
                      aria-label="结果视图"
                    >
                      <button
                        type="button"
                        className={!showSource ? "active" : ""}
                        onClick={() => setShowSource(false)}
                      >
                        阅读
                      </button>
                      <button
                        type="button"
                        className={showSource ? "active" : ""}
                        onClick={() => setShowSource(true)}
                      >
                        源码
                      </button>
                    </div>
                    <Button
                      className="result-download"
                      size="small"
                      href={result.download_url}
                      download
                      title={`下载 ZIP · 图片存储：${result.storage === "oss" ? "OSS" : "本地"}`}
                      icon={<DownloadOutlined />}
                    >
                      下载 ZIP
                    </Button>
                  </div>
                )}
                <div className="ocr-status-group" aria-label="OCR 服务状态">
                  {(["toc", "page"] as const).map((kind) => {
                    const status = ocrStatus[kind];
                    const title = `${kind === "toc" ? "目录 OCR" : "正文 OCR"}：${serviceLabel[status.state]}\n${status.detail}\n上次探测：${lastProbeAt || "等待探测"}`;
                    return (
                      <Tooltip key={kind} title={title}>
                        <span className="ocr-status-item" aria-label={title}>
                          <i className={`ocr-status-dot ${status.state}`} />
                          <span>
                            {kind === "toc" ? "目录 OCR" : "正文 OCR"}
                          </span>
                        </span>
                      </Tooltip>
                    );
                  })}
                  <Tooltip
                    title={probing ? "正在探测 OCR 服务" : "OCR 与 OSS 设置"}
                  >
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
              </div>
            </div>
            <div className="right-bottom">
              {!result && (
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
              {result ? (
                showSource ? (
                  <pre className="markdown-source-view">{markdown}</pre>
                ) : (
                  <MarkdownViewer
                    key={`section:${selectedIndex}`}
                    markdown={markdown}
                    exercises={currentSection?.exercises || []}
                    imageBaseUrl={result.image_base_url}
                    onPageSelect={setJumpToPage}
                  />
                )
              ) : uploading ? (
                <div className="extract-running" role="status">
                  正在识别并整理习题…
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
