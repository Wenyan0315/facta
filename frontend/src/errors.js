// 面向用户的错误文案（外评 ER-20261220-16）：网络层错误与无详情/英文默认的
// 5xx 给可行动的中文句子；服务端的中文详情（4xx 与 5xx 均可，如「记忆文件
// 不可写：…Permission denied」）原样透出——丢详情会让用户少一条出路。
export function friendlyError(error, fallback) {
  const raw = (error?.message || "").trim();
  const status = error?.status;
  if (!status || !raw || raw === "Failed to fetch") {
    return `${fallback}：无法连接服务，请确认 Facta 正在运行。`;
  }
  if (raw === "Internal Server Error") {
    return `${fallback}：服务暂时不可用，请稍后重试。`;
  }
  return `${fallback}：${raw}`;
}
