// 服务使用单行 JSON data；只解析工具结果，兼容 SSE 的 LF 与 CRLF 换行。
export function toolResults(body) {
  return String(body).replace(/\r\n/g, '\n').split('\n\n')
    .filter((frame) => frame.startsWith('event: tool_result\n'))
    .map((frame) => JSON.parse(frame.slice(frame.indexOf('data: ') + 6)));
}
