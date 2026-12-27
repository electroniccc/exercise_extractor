interface StreamEvent {
  event: string;
  data: unknown;
}

export async function* readExtractionEvents(response: Response): AsyncGenerator<StreamEvent> {
  if (!response.body || !response.headers.get("content-type")?.startsWith("text/event-stream")) {
    throw new Error("服务器未返回提取进度流。");
  }

  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  let scanFrom = 0;
  let event = "message";
  let data: string[] = [];
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) return;

      buffer += value;
      let start = 0;
      let end = buffer.indexOf("\n", scanFrom);
      while (end !== -1) {
        const line = buffer.slice(start, end).replace(/\r$/, "");
        start = end + 1;
        if (line === "") {
          if (data.length) yield { event, data: JSON.parse(data.join("\n")) };
          event = "message";
          data = [];
        } else if (line.startsWith("event:")) {
          event = line.slice(6).trimStart();
        } else if (line.startsWith("data:")) {
          data.push(line.slice(5).replace(/^ /, ""));
        }
        end = buffer.indexOf("\n", start);
      }
      buffer = buffer.slice(start);
      scanFrom = buffer.length;
    }
  } finally {
    void reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}
