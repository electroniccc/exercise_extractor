import { useMemo } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import rehypeKatex from "rehype-katex";
import type { Nodes, Root } from "mdast";
import "katex/dist/katex.min.css";
import "./MarkdownViewer.css";

export interface MarkdownExercise {
  number?: string | number;
  original_number?: string | number | null;
  separator?: string;
  pages?: number[];
  bbox?: Array<{ page?: number }>;
  content?: string;
  question_type?: string;
  answer?: string;
  solution_steps?: string;
}

interface Props {
  markdown: string;
  exercises: MarkdownExercise[];
  imageBaseUrl?: string;
  onPageSelect: (page: number) => void;
}

function removeHtmlComments() {
  function visit(node: Nodes) {
    if (node.type === "html") {
      node.value = node.value.replace(/<!--[\s\S]*?-->/g, "");
    } else if ("children" in node) {
      node.children.forEach(visit);
    }
  }

  return (tree: Root) => visit(tree);
}

const previewRemarkPlugins = [remarkGfm, remarkMath, removeHtmlComments];

function imageUrl(src: string, base: string): string {
  if (/^(?:https?:|data:|blob:|\/)/i.test(src)) return src;
  const root = base.endsWith("/") ? base : `${base}/`;
  return new URL(src.replace(/^\.\//, ""), `${window.location.origin}${root}`).toString();
}

function withImageBase(markdown: string, base: string): string {
  const markdownImages = markdown.replace(
    /(!\[[^\]]*\]\()([^\s)]+)(\))/g,
    (_all, prefix: string, src: string, suffix: string) => `${prefix}${imageUrl(src, base)}${suffix}`,
  );
  const normalizedImages = markdownImages.replace(
    /<img\b[^>]*\bsrc=["']([^"']+)["'][^>]*>/gi,
    (_tag, src: string) => `![题目配图](${imageUrl(src, base)})`,
  );
  // Keep image-only OCR blocks out of Markdown's raw HTML block parsing.
  return normalizedImages.replace(
    /^[ \t]{0,3}<div\s+style\s*=\s*(["'])\s*text-align\s*:\s*center\s*;?\s*\1\s*>\s*(!\[[^\]\r\n]*\]\([^\s)]+\))\s*<\/div>[ \t]*\r?$/gim,
    (_block, _quote: string, image: string) => `\n\n${image}\n\n`,
  );
}

function exercisePages(exercise: MarkdownExercise): number[] {
  const pages = [
    ...(Array.isArray(exercise.pages) ? exercise.pages : []),
    ...(Array.isArray(exercise.bbox) ? exercise.bbox.map((item) => item?.page) : []),
  ];
  return [...new Set(pages.filter((page): page is number => Number.isInteger(page) && Number(page) > 0))];
}

function withLabel(label: string, content: string): string {
  const gap = content.startsWith("$$\n") ? "\n\n" : " ";
  return `${label}${gap}${content}`;
}

export default function MarkdownViewer({ markdown, exercises, imageBaseUrl = "", onPageSelect }: Props) {
  const renderedMarkdown = useMemo(
    () => imageBaseUrl ? withImageBase(markdown, imageBaseUrl) : withImageBase(markdown, "/"),
    [markdown, imageBaseUrl],
  );
  const hasExerciseCards = exercises.length > 0;

  return (
    <section className="markdown-viewer" aria-label="习题 Markdown 预览">
      <article className="markdown-viewer-content">
        {hasExerciseCards ? exercises.map((exercise, index) => {
          const pages = exercisePages(exercise);
          const number = exercise.original_number || exercise.number || index + 1;
          const body = [
            withLabel(`*${number}${exercise.separator || "."}*`, exercise.content || ""),
            exercise.solution_steps ? withLabel(`**${exercise.question_type === "proof" ? "证" : "解"}**:`, exercise.solution_steps) : "",
            exercise.answer ? withLabel("**答**:", exercise.answer) : "",
          ].filter(Boolean).join("\n\n");
          return (
            <section
              className={`markdown-exercise-card${pages.length ? " is-page-linked" : ""}`}
              key={`${number}-${index}`}
              role={pages.length ? "button" : undefined}
              tabIndex={pages.length ? 0 : undefined}
              aria-label={pages.length ? `第 ${number} 题，跳转到原文第 ${pages[0]} 页` : undefined}
              onClick={() => pages[0] && onPageSelect(pages[0])}
              onKeyDown={(event) => {
                if (pages.length && (event.key === "Enter" || event.key === " ")) {
                  event.preventDefault();
                  onPageSelect(pages[0]);
                }
              }}
            >
              {pages.length > 0 && (
                <div className="markdown-exercise-pages" aria-label="题目原文页码">
                  {pages.map((page) => (
                    <button
                      className="markdown-exercise-page"
                      key={page}
                      type="button"
                      onClick={(event) => {
                        event.stopPropagation();
                        onPageSelect(page);
                      }}
                    >p.{page}</button>
                  ))}
                </div>
              )}
              <div className="markdown-exercise-body">
                <ReactMarkdown
                  remarkPlugins={previewRemarkPlugins}
                  rehypePlugins={[rehypeKatex]}
                  components={{
                    img: ({ src, alt, ...props }) => <img {...props} src={src} alt={alt || "题目配图"} loading="lazy" />,
                  }}
                >
                  {imageBaseUrl ? withImageBase(body, imageBaseUrl) : withImageBase(body, "/")}
                </ReactMarkdown>
              </div>
            </section>
          );
        }) : (
          <ReactMarkdown remarkPlugins={previewRemarkPlugins} rehypePlugins={[rehypeKatex]}>
            {renderedMarkdown}
          </ReactMarkdown>
        )}
      </article>
    </section>
  );
}
