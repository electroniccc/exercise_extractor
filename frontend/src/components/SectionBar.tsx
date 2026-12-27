import { useEffect, useRef } from "react";
import { ChevronLeft, ChevronRight } from "lucide-react";
import "./SectionBar.css";

export interface SectionTab {
  index: number;
  title: string;
  exercise_count?: number;
  document_name?: string;
  path?: string | string[];
}

interface Props {
  sections: SectionTab[];
  selectedIndex: number | null;
  onSelect: (index: number) => void;
  /** Kept optional for callers that share section metadata with editable views. */
  onDelete?: (index: number) => void;
  onRename?: (index: number, title: string) => void;
}

export default function SectionBar({ sections, selectedIndex, onSelect }: Props) {
  const barRef = useRef<HTMLDivElement>(null);
  const tabRefs = useRef<Map<number, HTMLButtonElement>>(new Map());
  const hasSections = sections.length > 0;

  useEffect(() => {
    const element = barRef.current;
    if (!element) return;
    const onWheel = (event: WheelEvent) => {
      if (Math.abs(event.deltaY) <= Math.abs(event.deltaX)) return;
      event.preventDefault();
      element.scrollLeft += event.deltaY;
    };
    element.addEventListener("wheel", onWheel, { passive: false });
    return () => element.removeEventListener("wheel", onWheel);
  }, []);

  useEffect(() => {
    if (selectedIndex === null) return;
    const frame = requestAnimationFrame(() => {
      const bar = barRef.current;
      const tab = tabRefs.current.get(selectedIndex);
      if (!bar || !tab) return;
      const barRect = bar.getBoundingClientRect();
      const tabRect = tab.getBoundingClientRect();
      if (tabRect.left < barRect.left) bar.scrollLeft += tabRect.left - barRect.left;
      else if (tabRect.right > barRect.right) bar.scrollLeft += tabRect.right - barRect.right;
    });
    return () => cancelAnimationFrame(frame);
  }, [sections.length, selectedIndex]);

  const scroll = (amount: number) => barRef.current?.scrollBy({ left: amount, behavior: "smooth" });

  return (
    <nav className={`section-tabs${hasSections ? "" : " is-waiting"}`} aria-label="提取章节">
      {hasSections && (
        <button type="button" className="section-scroll-button" onClick={() => scroll(-320)} aria-label="向左滚动章节">
          <ChevronLeft size={16} aria-hidden="true" />
        </button>
      )}
      <div ref={barRef} className={hasSections ? "section-bar" : "section-waiting-bar"}>
        {!hasSections && <span className="section-empty">提取后将在这里显示章节</span>}
        {sections.map((section) => {
          const isHashTitle = /^[a-f0-9]{16,}$/i.test(section.title.trim());
          const title = isHashTitle ? section.document_name || section.title : section.title;
          const path = Array.isArray(section.path) ? section.path.join(" / ") : section.path;
          return (
            <button
              type="button"
              ref={(element) => {
                if (element) tabRefs.current.set(section.index, element);
                else tabRefs.current.delete(section.index);
              }}
              className={`section-chip${selectedIndex === section.index ? " active" : ""}`}
              key={section.index}
              onClick={() => onSelect(section.index)}
              title={path || title}
              aria-current={selectedIndex === section.index ? "page" : undefined}
            >
              <span>{title}</span>
              <small>{section.exercise_count ?? 0}</small>
            </button>
          );
        })}
      </div>
      {hasSections && (
        <button type="button" className="section-scroll-button" onClick={() => scroll(320)} aria-label="向右滚动章节">
          <ChevronRight size={16} aria-hidden="true" />
        </button>
      )}
    </nav>
  );
}
