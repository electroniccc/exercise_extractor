import {
  type UIEvent,
  memo,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { Document, Page, pdfjs } from "react-pdf";
import type { PDFPageProxy } from "pdfjs-dist";
import { createPostLayoutScroll } from "./postLayoutScroll";
import "react-pdf/dist/Page/AnnotationLayer.css";
import "react-pdf/dist/Page/TextLayer.css";
import "./PdfViewer.css";

pdfjs.GlobalWorkerOptions.workerSrc = new URL(
  "pdfjs-dist/build/pdf.worker.min.mjs",
  import.meta.url,
).toString();

const PAGE_GAP = 12;
const BASE_PAGE_HEIGHT = 1080;

interface ScaleAnchor {
  page: number;
  fraction: number;
}

interface Props {
  url: string;
  filename: string;
  jumpToPage?: number | null;
  extra?: React.ReactNode;
  hideToolbar?: boolean;
}

const PreviewPage = memo(function PreviewPage({
  page,
  scale,
  dpr,
  onSize,
}: {
  page: number;
  scale: number;
  dpr: number;
  onSize: (page: number, width: number, height: number) => void;
}) {
  const loadedPage = useRef<PDFPageProxy | null>(null);
  useEffect(
    () => () => {
      loadedPage.current?.cleanup();
    },
    [],
  );
  return (
    <Page
      pageNumber={page}
      scale={scale}
      devicePixelRatio={dpr}
      onLoadSuccess={(pdfPage) => {
        loadedPage.current = pdfPage;
        const viewport = pdfPage.getViewport({ scale: 1 });
        onSize(page, viewport.width, viewport.height);
      }}
      renderTextLayer={false}
      renderAnnotationLayer={false}
    />
  );
});

export default function PdfViewer({
  url,
  filename,
  jumpToPage,
  extra,
  hideToolbar,
}: Props) {
  const [numPages, setNumPages] = useState(0);
  const [pageSizes, setPageSizes] = useState<
    Array<{ width: number; height: number }>
  >([]);
  const [maxPageWidth, setMaxPageWidth] = useState(0);
  const [scale, setScale] = useState(0.95);
  const [range, setRange] = useState({ start: 1, end: 1 });
  const [version, setVersion] = useState(0);
  const [viewportWidth, setViewportWidth] = useState(0);
  const [currentPage, setCurrentPage] = useState(1);
  const [draftPage, setDraftPage] = useState("1");
  const [pendingAnchor, setPendingAnchor] = useState<ScaleAnchor | null>(null);
  const pageInputFocused = useRef(false);
  const scrollRef = useRef<HTMLDivElement>(null);
  const scrollOffsetRef = useRef(0);
  const scrollWriter = useMemo(() => createPostLayoutScroll(), []);
  const lastJumpToPageRef = useRef<number | null>(null);
  const fitWidthDoneRef = useRef(false);
  const heightsRef = useRef<Map<number, number>>(new Map());
  const widthsRef = useRef<Map<number, number>>(new Map());
  const viewportRef = useRef({ width: 0, height: 0 });
  const scrollFrameRef = useRef<number | null>(null);

  const documentOptions = useMemo(
    () => ({
      cMapUrl: "/assets/cmaps/",
      cMapPacked: true,
      standardFontDataUrl: "/assets/standard_fonts/",
      useSystemFonts: true,
    }),
    [],
  );
  const renderDevicePixelRatio = useMemo(
    () => Math.min(window.devicePixelRatio || 1, 1.25),
    [],
  );

  const pageLayout = useMemo(() => {
    const offsets = new Array<number>(numPages + 1).fill(0);
    const heights = new Array<number>(numPages + 1).fill(0);
    let total = 0;
    for (let page = 1; page <= numPages; page += 1) {
      offsets[page] = total;
      const height =
        (heightsRef.current.get(page) ?? BASE_PAGE_HEIGHT) * scale + PAGE_GAP;
      heights[page] = height;
      total += height;
    }
    return { offsets, heights, total };
  }, [numPages, scale, version]);

  const heightOf = useCallback(
    (page: number) => pageLayout.heights[page] ?? 0,
    [pageLayout],
  );
  const offsetOf = useCallback(
    (page: number) => pageLayout.offsets[page] ?? 0,
    [pageLayout],
  );

  const pageAtOffset = useCallback(
    (offset: number) => {
      let low = 1;
      let high = numPages;
      while (low <= high) {
        const mid = Math.floor((low + high) / 2);
        const top = pageLayout.offsets[mid];
        const bottom = top + pageLayout.heights[mid];
        if (offset < top) high = mid - 1;
        else if (offset >= bottom) low = mid + 1;
        else return mid;
      }
      return Math.max(1, Math.min(numPages, low));
    },
    [numPages, pageLayout],
  );

  const requestScroll = useCallback(
    (top: number) => {
      scrollOffsetRef.current = Math.max(0, top);
      if (scrollRef.current)
        scrollWriter.schedule(scrollRef.current, scrollOffsetRef.current);
    },
    [scrollWriter],
  );

  useEffect(() => () => scrollWriter.cancel(), [scrollWriter]);

  const updateRange = useCallback(() => {
    const element = scrollRef.current;
    if (!element || !numPages) return;
    const start = pageAtOffset(scrollOffsetRef.current);
    const current = pageAtOffset(
      scrollOffsetRef.current + viewportRef.current.height / 2,
    );
    const visible = Math.max(
      2,
      Math.ceil(
        viewportRef.current.height / (BASE_PAGE_HEIGHT * scale + PAGE_GAP),
      ) + 1,
    );
    const end = Math.min(numPages, start + visible - 1);
    setCurrentPage((previous) => (previous === current ? previous : current));
    setRange((previous) =>
      previous.start === start && previous.end === end
        ? previous
        : { start, end },
    );
  }, [numPages, pageAtOffset, scale]);

  const recordPageSize = useCallback(
    (page: number, width: number, height: number) => {
      if (
        height <= 0 ||
        width <= 0 ||
        !Number.isFinite(height) ||
        !Number.isFinite(width)
      )
        return;
      const widthChanged =
        Math.abs((widthsRef.current.get(page) ?? 0) - width) > 0.5;
      widthsRef.current.set(page, width);
      setMaxPageWidth((previous) => Math.max(previous, width));
      if (
        widthChanged ||
        Math.abs((heightsRef.current.get(page) ?? 0) - height) > 0.5
      ) {
        heightsRef.current.set(page, height);
        setVersion((value) => value + 1);
      }
    },
    [],
  );

  useEffect(() => {
    const element = scrollRef.current;
    if (!element) return;
    const observer = new ResizeObserver(([entry]) => {
      if (!entry) return;
      viewportRef.current = {
        width: entry.contentRect.width,
        height: entry.contentRect.height,
      };
      setViewportWidth(entry.contentRect.width);
      updateRange();
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, [updateRange]);

  const scheduleRangeUpdate = useCallback(
    (event: UIEvent<HTMLDivElement>) => {
      scrollOffsetRef.current = event.currentTarget.scrollTop;
      if (scrollFrameRef.current !== null) return;
      scrollFrameRef.current = requestAnimationFrame(() => {
        scrollFrameRef.current = null;
        updateRange();
      });
    },
    [updateRange],
  );

  useEffect(() => {
    updateRange();
  }, [numPages, updateRange]);

  useEffect(() => {
    scrollWriter.cancel();
    lastJumpToPageRef.current = null;
    fitWidthDoneRef.current = false;
    scrollOffsetRef.current = 0;
    heightsRef.current.clear();
    widthsRef.current.clear();
    setNumPages(0);
    setPageSizes([]);
    setMaxPageWidth(0);
    setScale(0.95);
    setRange({ start: 1, end: 1 });
    setCurrentPage(1);
    setVersion((value) => value + 1);
  }, [url, scrollWriter]);

  useEffect(() => {
    const fitPage = jumpToPage ?? 1;
    if (fitWidthDoneRef.current || viewportWidth <= 0) return;
    const width = widthsRef.current.get(fitPage);
    if (!width) return;
    fitWidthDoneRef.current = true;
    const fitted = Math.min(2, Math.max(0.2, (viewportWidth - 16) / width));
    if (Math.abs(fitted - scale) > 0.01) {
      setPendingAnchor({ page: fitPage, fraction: 0 });
      setScale(fitted);
    }
  }, [jumpToPage, viewportWidth, version, scale]);

  useEffect(() => {
    if (!jumpToPage || !numPages || lastJumpToPageRef.current === jumpToPage)
      return;
    lastJumpToPageRef.current = jumpToPage;
    requestScroll(offsetOf(Math.min(jumpToPage, numPages)));
    setCurrentPage(Math.min(jumpToPage, numPages));
    updateRange();
  }, [jumpToPage, numPages, offsetOf, updateRange, requestScroll]);

  useLayoutEffect(() => {
    if (!pendingAnchor || !numPages) return;
    const anchor = pendingAnchor;
    const page = Math.min(anchor.page, numPages);
    const target =
      offsetOf(page) +
      heightOf(page) * anchor.fraction -
      viewportRef.current.height / 2;
    requestScroll(target);
    setCurrentPage(page);
    updateRange();
    setPendingAnchor(null);
  }, [pendingAnchor, numPages, offsetOf, heightOf, updateRange, requestScroll]);

  useEffect(
    () => () => {
      if (scrollFrameRef.current !== null)
        cancelAnimationFrame(scrollFrameRef.current);
    },
    [],
  );

  const changeScale = (delta: number) => {
    const nextScale = Math.min(2, Math.max(0.2, scale + delta));
    if (nextScale === scale) return;
    if (numPages) {
      const center = scrollOffsetRef.current + viewportRef.current.height / 2;
      const page = pageAtOffset(center);
      const fraction = Math.min(
        1,
        Math.max(0, (center - offsetOf(page)) / heightOf(page)),
      );
      setPendingAnchor({ page, fraction });
    }
    setScale(nextScale);
    setVersion((value) => value + 1);
  };

  const commitPage = () => {
    const target = Math.min(numPages, Math.max(1, Number(draftPage) || 1));
    setDraftPage(String(target));
    setCurrentPage(target);
    requestScroll(offsetOf(target));
    updateRange();
  };

  useEffect(() => {
    if (!pageInputFocused.current) setDraftPage(String(currentPage));
  }, [currentPage]);

  const pages: number[] = [];
  for (let page = range.start; page <= range.end && page <= numPages; page += 1)
    pages.push(page);

  const pageLayoutHeight = pageLayout.total;
  return (
    <div className="pdf-viewer">
      {!hideToolbar && (
        <div className="pdf-toolbar">
          <span className="pdf-filename" title={filename}>
            {filename}
          </span>
          <div className="pdf-actions">{extra}</div>
        </div>
      )}
      <div className="pdf-controls">
        <div className="pdf-page-indicator">
          <input
            className="pdf-page-input"
            value={draftPage}
            disabled={!numPages}
            inputMode="numeric"
            onFocus={() => {
              pageInputFocused.current = true;
            }}
            onBlur={() => {
              pageInputFocused.current = false;
              commitPage();
            }}
            onChange={(event) =>
              setDraftPage(event.target.value.replace(/\D/g, ""))
            }
            onKeyDown={(event) => {
              if (event.key === "Enter") {
                pageInputFocused.current = false;
                commitPage();
                event.currentTarget.blur();
              }
            }}
          />
          <span className="pdf-total">/ {numPages || "-"}</span>
        </div>
        <button
          className="pdf-control-button"
          type="button"
          aria-label="缩小"
          onClick={() => changeScale(-0.1)}
        >
          −
        </button>
        <span className="pdf-total pdf-zoom-value" aria-live="polite">
          {Math.round(scale * 100)}%
        </span>
        <button
          className="pdf-control-button"
          type="button"
          aria-label="放大"
          onClick={() => changeScale(0.1)}
        >
          ＋
        </button>
      </div>
      <div
        ref={scrollRef}
        className="pdf-scroll"
        onScroll={scheduleRangeUpdate}
      >
        <div
          style={{
            position: "relative",
            width: Math.max(viewportWidth, Math.ceil(maxPageWidth * scale)),
            minWidth: "100%",
            height: pageLayoutHeight,
          }}
        >
          <Document
            key={url}
            file={url}
            options={documentOptions}
            onLoadSuccess={(pdf) => {
              setNumPages(pdf.numPages);
              setPageSizes(
                Array.from({ length: pdf.numPages }, () => ({
                  width: 800,
                  height: BASE_PAGE_HEIGHT,
                })),
              );
              setMaxPageWidth(0);
              setRange({ start: 1, end: Math.min(pdf.numPages, 3) });
            }}
            onLoadError={() => {
              setNumPages(0);
            }}
          >
            {pages.map((page) => (
              <div
                key={page}
                className="pdf-page-wrap"
                data-page-number={page}
                style={{ top: offsetOf(page) }}
              >
                <div
                  className="pdf-page-frame"
                  style={{
                    width: Math.floor(
                      (widthsRef.current.get(page) ??
                        pageSizes[page - 1]?.width ??
                        800) * scale,
                    ),
                    height: Math.max(0, Math.floor(heightOf(page) - PAGE_GAP)),
                    contain: "layout size",
                  }}
                >
                  <PreviewPage
                    page={page}
                    scale={scale}
                    dpr={renderDevicePixelRatio}
                    onSize={recordPageSize}
                  />
                </div>
              </div>
            ))}
          </Document>
        </div>
      </div>
    </div>
  );
}
