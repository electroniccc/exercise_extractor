import { useLayoutEffect, useMemo, useRef } from "react";

interface Props {
  value: string;
  disabled: boolean;
  onChange: (value: string) => void;
}

export default function MarkdownEditor({ value, disabled, onChange }: Props) {
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const guideRef = useRef<HTMLDivElement>(null);
  const guideContentRef = useRef<HTMLDivElement>(null);
  const lines = useMemo(() => value.split(/\r\n?|\n/), [value]);

  useLayoutEffect(() => {
    const textarea = textareaRef.current;
    const guide = guideRef.current;
    if (!textarea || !guide) return;

    const syncWidth = () => {
      guide.style.setProperty("--markdown-editor-client-width", `${textarea.clientWidth}px`);
    };
    syncWidth();
    const observer = new ResizeObserver(syncWidth);
    observer.observe(textarea);
    return () => observer.disconnect();
  }, []);

  return (
    <div className="markdown-editor-shell">
      <div ref={guideRef} className="markdown-line-guide" aria-hidden="true">
        <div ref={guideContentRef} className="markdown-line-guide-content">
          {lines.map((line, index) => (
            <div className="markdown-line-guide-row" key={index}>
              <span className="markdown-line-number">{index + 1}</span>
              <span className="markdown-line-wrap-measure">{line}</span>
            </div>
          ))}
        </div>
      </div>
      <textarea
        ref={textareaRef}
        className="markdown-source-view"
        aria-label="Markdown 源码"
        value={value}
        disabled={disabled}
        spellCheck={false}
        wrap="soft"
        onChange={(event) => onChange(event.currentTarget.value)}
        onScroll={(event) => {
          if (guideContentRef.current) {
            guideContentRef.current.style.transform = `translateY(${-event.currentTarget.scrollTop}px)`;
          }
        }}
      />
    </div>
  );
}
