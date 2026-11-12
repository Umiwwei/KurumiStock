/* global BigInt */
/** Authenticated SSE with bounded framing, idle timeout, abort and reconnect. */
export async function streamQuotes(url, getToken, onQuotes, options = {}) {
  const {
    signal,
    fetchImpl = fetch,
    onState = () => {},
    baseDelayMs = 1000,
    idleMs = 45000,
  } = options;
  let delay = baseDelayMs;
  const sleep = (ms) =>
    new Promise((resolve) => {
      if (signal?.aborted) return resolve();
      const finish = () => {
        clearTimeout(timer);
        signal?.removeEventListener("abort", finish);
        resolve();
      };
      const timer = setTimeout(finish, ms);
      signal?.addEventListener("abort", finish, { once: true });
    });
  while (!signal?.aborted) {
    const connection = new AbortController();
    const abort = () => connection.abort();
    signal?.addEventListener("abort", abort, { once: true });
    let timer = setTimeout(abort, idleMs);
    let reader;
    try {
      onState("connecting");
      const response = await fetchImpl(url, {
        headers: {
          Accept: "text/event-stream",
          Authorization: `Bearer ${getToken() ?? ""}`,
        },
        cache: "no-store",
        signal: connection.signal,
      });
      if (response.status === 401 || response.status === 403) {
        onState("unauthorized");
        return;
      }
      if (response.status === 400) {
        onState("invalid");
        return;
      }
      if (!response.ok || !response.body)
        throw new Error(`HTTP ${response.status}`);
      reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      onState("live");
      for (;;) {
        const { value, done } = await reader.read();
        if (signal?.aborted) return;
        if (done) break;
        clearTimeout(timer);
        timer = setTimeout(abort, idleMs);
        buffer = (buffer + decoder.decode(value, { stream: true })).replace(
          /\r\n/g,
          "\n"
        );
        if (buffer.length > 262144) throw new Error("报价帧超过上限");
        let end;
        while ((end = buffer.indexOf("\n\n")) >= 0) {
          const block = buffer.slice(0, end);
          buffer = buffer.slice(end + 2);
          delay = baseDelayMs;
          const lines = block.split("\n");
          const event = lines
            .find((line) => line.startsWith("event:"))
            ?.slice(6)
            .trim();
          if (event !== "quotes") continue;
          const data = lines
            .filter((line) => line.startsWith("data:"))
            .map((line) => line.slice(5).trimStart());
          let quotes;
          try {
            quotes = JSON.parse(data.join("\n"));
          } catch {
            continue;
          }
          if (Array.isArray(quotes)) onQuotes(quotes.filter(validQuote));
        }
      }
    } catch {
      if (signal?.aborted) return;
    } finally {
      clearTimeout(timer);
      reader?.cancel().catch(() => undefined);
      signal?.removeEventListener("abort", abort);
      connection.abort();
    }
    if (signal?.aborted) return;
    onState("reconnecting");
    await sleep(delay);
    delay = Math.min(delay * 2, 30000);
  }
}

function validQuote(quote) {
  return (
    quote &&
    typeof quote.symbol === "string" &&
    typeof quote.seq === "string" &&
    /^-?\d+$/.test(quote.seq) &&
    typeof quote.ts === "string" &&
    Number.isFinite(Date.parse(quote.ts)) &&
    Number.isFinite(Number(quote.price)) &&
    Number(quote.price) > 0
  );
}

/** Compare Java Instant's full nanosecond precision before the int64 sequence. */
export function isNewerQuote(quote, previous) {
  if (!previous) return true;
  const nextTime = quoteTimeNanos(quote.ts);
  const previousTime = quoteTimeNanos(previous.ts);
  return (
    nextTime > previousTime ||
    (nextTime === previousTime && BigInt(quote.seq) > BigInt(previous.seq))
  );
}

function quoteTimeNanos(ts) {
  const fraction = ts.match(/\.(\d+)/)?.[1] ?? "";
  // Date.parse preserves the first three fraction digits; restore the remaining six.
  return (
    BigInt(Date.parse(ts)) * 1000000n +
    BigInt(fraction.padEnd(9, "0").slice(3, 9))
  );
}
