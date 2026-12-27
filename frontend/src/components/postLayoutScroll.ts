/** A fresh observer delivers after layout even when dimensions are unchanged.
 * The callback must finish its measurements before changing DOM geometry. */
export function createPostLayoutTask() {
  let observer: ResizeObserver | null = null;
  let target: HTMLElement | null = null;
  let pending: ((element: HTMLElement) => void) | null = null;
  const cancel = () => { observer?.disconnect(); observer = null; target = null; pending = null; };
  return {
    schedule(element: HTMLElement, work: (element: HTMLElement) => void) {
      pending = work;
      if (observer && target === element) return;
      observer?.disconnect();
      target = element;
      const nextObserver = new ResizeObserver(() => {
        if (observer !== nextObserver) return;
        const element = target;
        const work = pending;
        cancel();
        if (element?.isConnected) work?.(element);
      });
      observer = nextObserver;
      observer.observe(element);
    },
    cancel,
  };
}

/** Scroll setters can flush layout too; defer them until layout is complete. */
export function createPostLayoutScroll(write = (element: HTMLElement, top: number) => { element.scrollTop = top; }) {
  const task = createPostLayoutTask();
  return {
    schedule(element: HTMLElement, top: number) { task.schedule(element, (target) => write(target, Math.max(0, top))); },
    cancel: task.cancel,
  };
}
