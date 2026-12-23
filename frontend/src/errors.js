// 面向用户的错误文案（外评 ER-20261220-16）：网络层错误与 5xx 给可行动的
// 中文句子，4xx 的服务端详情本来就是中文（如「状态 xx 不可恢复」）原样透出。
export function friendlyError(error, fallback) {
  const raw = (error?.message || "").trim();
  const status = error?.status;
  if (status && status >= 500) {
    return `${fallback}：服务暂时不可用，请稍后重试。`;
  }
  if (!status || !raw || raw === "Failed to fetch") {
    return `${fallback}：无法连接服务，请确认 Facta 正在运行。`;
  }
  return `${fallback}：${raw}`;
}
