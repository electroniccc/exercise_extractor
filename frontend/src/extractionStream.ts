interface StreamEvent {
  event: string;
  data: unknown;
}

export async function* readExtractionEvents(response: Response): AsyncGenerator<StreamEvent> {
  if (!response.body || !response.headers.get("content-type")?.startsWith("text/event-stream")) {
    throw new Error("服务器返回的内容无法作为提取进度读取。请检查 Web 服务及反向代理是否正确转发提取接口。");
  }

  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  let scanFrom = 0;
  let event = "message";
  let data: string[] = [];
  try {
    while (true) {
      const { value, done } = await reader.read().catch(() => {
        throw new Error("读取提取进度时连接中断。请检查网络连接和 Web 服务后重新提取。");
      });
      if (done) return;

      buffer += value;
      let start = 0;
      let end = buffer.indexOf("\n", scanFrom);
      while (end !== -1) {
        const line = buffer.slice(start, end).replace(/\r$/, "");
        start = end + 1;
        if (line === "") {
          if (data.length) {
            let payload: unknown;
            try {
              payload = JSON.parse(data.join("\n"));
            } catch {
              throw new Error("服务器返回的提取进度格式无效。请检查 Web 服务日志后重新提取。");
            }
            yield { event, data: payload };
          }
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
