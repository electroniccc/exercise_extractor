import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Button, Select, Switch, Upload } from "antd";
import { FilePdfOutlined, InboxOutlined } from "@ant-design/icons";
import PdfViewer from "./PdfViewer";
import type { DocType } from "../App";

type Props = {
  uploading: boolean;
  ossAvailable: boolean;
  onUpload: (files: File[], docType: DocType, useOss: boolean) => void;
  onFilesChange?: (files: File[]) => void;
  extractButtonHost?: HTMLElement | null;
  initialFiles?: File[];
  extracted?: boolean;
  jumpToPage?: number | null;
  onReset?: () => void;
};

const isPdf = (file: File) =>
  file.type === "application/pdf" || file.name.toLowerCase().endsWith(".pdf");
const isImage = (file: File) =>
  file.type.startsWith("image/") ||
  /\.(png|jpe?g|webp|bmp|tiff?)$/i.test(file.name);
const docTypes: { value: DocType; label: string }[] = [
  { value: "textbook", label: "教材习题" },
  { value: "exercise_book", label: "习题集" },
  { value: "exampaper", label: "试卷" },
];

export default function UploadPanel({
  uploading,
  ossAvailable,
  onUpload,
  onFilesChange,
  extractButtonHost,
  initialFiles = [],
  extracted = false,
  jumpToPage,
  onReset,
}: Props) {
  const [files, setFiles] = useState<File[]>(initialFiles);
  const filesRef = useRef<File[]>(initialFiles);
  const [docType, setDocType] = useState<DocType>("textbook");
  const [useOss, setUseOss] = useState(false);
  const [zoom, setZoom] = useState(1);
  const [pdfIndex, setPdfIndex] = useState(0);
  const [dragIndex, setDragIndex] = useState<number | null>(null);
  const [error, setError] = useState("");
  const imageScrollRef = useRef<HTMLDivElement>(null);
  const [imageWidth, setImageWidth] = useState(0);
  const [urls, setUrls] = useState<string[]>([]);
  useEffect(() => {
    const next = files.map((file) => URL.createObjectURL(file));
    setUrls(next);
    return () => next.forEach((url) => URL.revokeObjectURL(url));
  }, [files]);

  const commitFiles = (next: File[]) => {
    filesRef.current = next;
    setFiles(next);
    setPdfIndex((index) => Math.min(index, Math.max(0, next.length - 1)));
    onFilesChange?.(next);
    setError("");
  };
  const addFiles = (incoming: File[]) => {
    const accepted = incoming.filter((file) => isPdf(file) || isImage(file));
    if (!accepted.length) {
      setError("请选择 PDF 或常见图片文件。");
      return;
    }
    const pdfs = accepted.filter(isPdf);
    if (pdfs.length) {
      if (pdfs.length !== accepted.length || filesRef.current.some(isImage)) {
        setError("PDF 和图片请分开上传。");
        return;
      }
      const next = filesRef.current.some(isPdf)
        ? [...filesRef.current, ...pdfs]
        : pdfs;
      if (next.length > 1) {
        setError("一次只能上传一个 PDF 文件。");
        return;
      }
      commitFiles(next);
      return;
    }
    if (filesRef.current.some(isPdf)) {
      setError("请先移除 PDF，再上传图片。");
      return;
    }
    const next = [...filesRef.current, ...accepted];
    if (next.length > 20) {
      setError("最多上传 20 张图片。");
      return;
    }
    commitFiles(next);
  };
  const beforeUpload = (file: File, batch: File[]) => {
    if (batch.length > 1) {
      if (batch[0] === file) addFiles(batch);
    } else addFiles([file]);
    return Upload.LIST_IGNORE;
  };
  useEffect(() => {
    const element = imageScrollRef.current;
    if (!element) return;
    const update = () => setImageWidth(Math.max(0, element.clientWidth - 36));
    update();
    const observer = new ResizeObserver(update);
    observer.observe(element);
    return () => observer.disconnect();
  }, [files.length]);

  const picker = (
    <Upload.Dragger
      accept="image/*,application/pdf,.pdf"
      multiple
      disabled={uploading}
      showUploadList={false}
      beforeUpload={beforeUpload}
    >
      <p className="ant-upload-drag-icon">
        <InboxOutlined />
      </p>
      <p className="ant-upload-text">点击或拖入 PDF / 图片</p>
      <p className="ant-upload-hint">可选择一个 PDF，或多张图片</p>
    </Upload.Dragger>
  );
  const extractionActions = (
    <div className="extract-preview-actions">
      <Select
        aria-label="资料类型"
        className="upload-type-select"
        value={docType}
        options={docTypes}
        disabled={uploading}
        onChange={setDocType}
      />
      <label
        className={`oss-control${ossAvailable ? "" : " is-disabled"}`}
        title={
          ossAvailable ? "将图片上传至公开可读的对象存储" : "服务端尚未配置 OSS"
        }
      >
        <Switch
          size="small"
          checked={useOss && ossAvailable}
          disabled={!ossAvailable || uploading}
          onChange={setUseOss}
        />
        <span>上传图片到 OSS</span>
        <small>{ossAvailable ? "可用" : "未配置"}</small>
      </label>
      <Button
        className="extract-center-button"
        type="primary"
        loading={uploading}
        disabled={!files.length || uploading}
        onClick={() => onUpload(files, docType, useOss && ossAvailable)}
      >
        {uploading ? "正在提取…" : "开始提取"}
      </Button>
      <p className="extract-action-hint">自动识别章节、题号与数学公式</p>
    </div>
  );
  const toolbar = (
    <div className="upload-extraction-toolbar">
      <span className="upload-extraction-heading">
        {files.length
          ? files.some(isPdf)
            ? files.find(isPdf)?.name
            : `${files.length} 张图片`
          : "导入资料"}
      </span>
      <div className="upload-toolbar-actions">
        {files.some(isPdf) && (
          <Button
            size="small"
            icon={<FilePdfOutlined />}
            onClick={() => setPdfIndex((pdfIndex + 1) % files.length)}
            disabled={files.length < 2 || uploading}
          >
            {files.length} PDF
          </Button>
        )}
        {files.length > 0 && (
          <Button
            size="small"
            onClick={() => commitFiles([])}
            disabled={uploading}
          >
            重新选择
          </Button>
        )}
      </div>
    </div>
  );
  const portal =
    !extracted && extractButtonHost
      ? createPortal(extractionActions, extractButtonHost)
      : null;
  const rootClass = "upload-panel upload-panel-workspace";

  if (!files.length) {
    return (
      <div className={rootClass}>
        {portal}
        {toolbar}
        <div className="upload-empty-preview">{picker}</div>
        {error && (
          <div className="upload-panel-error" role="alert">
            {error}
          </div>
        )}
      </div>
    );
  }
  if (files.some(isPdf)) {
    const index = Math.min(pdfIndex, files.length - 1);
    return (
      <div className={rootClass}>
        {portal}
        {extracted ? null : toolbar}
        {urls[index] && (
          <PdfViewer
            key={urls[index]}
            url={urls[index]}
            filename={files[index].name}
            jumpToPage={jumpToPage}
            hideToolbar={!extracted}
            extra={
              extracted ? (
                <Button size="small" onClick={onReset}>
                  重新选择
                </Button>
              ) : undefined
            }
          />
        )}
        {!extracted && picker}
        {!extracted && error && (
          <div className="upload-panel-error" role="alert">
            {error}
          </div>
        )}
      </div>
    );
  }
  return (
    <div className={rootClass}>
      {portal}
      {extracted ? (
        <div className="upload-extraction-toolbar">
          <span className="upload-extraction-heading">
            {files.length} 张图片
          </span>
          <div className="upload-toolbar-actions">
            <Button size="small" onClick={onReset}>
              重新选择
            </Button>
          </div>
        </div>
      ) : (
        toolbar
      )}
      <div className="pdf-controls upload-workspace-controls">
        <span className="pdf-total">{files.length} 张图片</span>
        <div className="upload-image-zoom-controls">
          <button
            className="pdf-control-button"
            aria-label="缩小"
            disabled={zoom <= 0.4}
            onClick={() => setZoom((value) => Math.max(0.4, value - 0.1))}
          >
            −
          </button>
          <span className="pdf-total upload-image-zoom-value">
            {Math.round(zoom * 100)}%
          </span>
          <button
            className="pdf-control-button"
            aria-label="放大"
            disabled={zoom >= 2}
            onClick={() => setZoom((value) => Math.min(2, value + 0.1))}
          >
            ＋
          </button>
        </div>
      </div>
      <div className="upload-image-preview-scroll" ref={imageScrollRef}>
        {files.map((file, index) => {
          const width = imageWidth ? Math.round(imageWidth * zoom) : undefined;
          return (
            <div
              key={`${file.name}-${index}`}
              className={`upload-image-page${dragIndex === index ? " is-dragging" : ""}`}
              style={width ? { width, maxWidth: "none" } : undefined}
              draggable={!uploading}
              onDragStart={() => {
                if (!uploading) setDragIndex(index);
              }}
              onDragOver={(event) => event.preventDefault()}
              onDrop={(event) => {
                event.preventDefault();
                if (uploading || dragIndex === null || dragIndex === index)
                  return;
                const next = [...filesRef.current];
                const [moved] = next.splice(dragIndex, 1);
                next.splice(index, 0, moved);
                commitFiles(next);
                setDragIndex(null);
              }}
              onDragEnd={() => setDragIndex(null)}
            >
              <span className="upload-image-index">{index + 1}</span>
              {!uploading && (
                <button
                  className="upload-image-remove"
                  aria-label={`移除 ${file.name}`}
                  onClick={() =>
                    commitFiles(
                      files.filter((_, itemIndex) => itemIndex !== index),
                    )
                  }
                >
                  ×
                </button>
              )}
              <img
                src={urls[index]}
                alt={file.name}
                className="upload-image-full-preview"
                draggable={false}
              />
            </div>
          );
        })}
        {!extracted && picker}
      </div>
      {!extracted && error && (
        <div className="upload-panel-error" role="alert">
          {error}
        </div>
      )}
    </div>
  );
}
