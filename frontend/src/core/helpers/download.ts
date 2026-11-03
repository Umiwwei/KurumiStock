/** 把接口返回的文件内容存到本地 */
export function saveBlob(data: Blob | string, filename: string): void {
  const blob =
    data instanceof Blob
      ? data
      : new Blob([data], { type: "text/plain;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  // 等浏览器读完 Blob 再释放，释放太早大文件会下载失败（FileSaver.js 也是延迟 40 秒）
  setTimeout(() => URL.revokeObjectURL(url), 40_000);
}
