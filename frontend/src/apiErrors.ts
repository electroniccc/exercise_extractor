export async function requestApi(url: string, init?: RequestInit): Promise<Response> {
  try {
    return await fetch(url, init);
  } catch (reason) {
    if (reason instanceof TypeError) {
      throw new Error("无法连接提取服务。请检查网络连接，并确认 Web 服务正在运行。");
    }
    throw reason;
  }
}

export function apiErrorDetail(payload: unknown): string | undefined {
  if (!payload || typeof payload !== "object") return;
  const { detail, error } = payload as { detail?: unknown; error?: unknown };
  if (typeof detail === "string" && detail.trim()) return detail;
  if (Array.isArray(detail)) {
    const fields = detail.flatMap((issue) => {
      if (!issue || !Array.isArray(issue.loc)) return [];
      const field = issue.loc.slice(1).join(".");
      if (!field) return [];
      return [`${field} ${issue.type === "missing" ? "未提供" : "格式无效"}`];
    });
    if (fields.length) return `请求字段有误：${fields.join("、")}。`;
  }
  if (typeof error === "string" && error.trim()) return error;
}

export function httpError(response: Response, payload: unknown): Error {
  const hints: Record<number, string> = {
    400: "服务器无法解析请求，请刷新页面后重试。",
    401: "请求需要登录，请检查访问凭据。",
    403: "服务器拒绝访问，请检查权限。",
    404: "服务器找不到请求的接口或结果，请刷新页面后重试。",
    413: "上传内容超过服务器大小限制，请缩小文件或分批上传。",
    415: "服务器不支持该文件格式，请检查文件类型。",
    422: "服务器无法处理请求，请检查输入内容。",
    502: "提取服务或上游服务无响应，请检查服务状态。",
    503: "服务暂时不可用，请稍后重试。",
    504: "请求等待超时，请检查服务状态或分批处理。",
  };
  const detail = apiErrorDetail(payload) ?? hints[response.status] ?? "服务器未返回具体原因，请检查 Web 服务日志。";
  return new Error(`HTTP ${response.status} · ${detail}`);
}
