import { onBeforeUnmount, ref, watch, type Ref } from "vue";
import JwtService from "@/core/services/JwtService";
import {
  streamQuotes,
  type QuoteUpdate,
  type QuoteStreamState,
} from "@/api/quote-stream.mjs";

export function useQuoteStream(
  codes: Ref<string[]>,
  receive: (quote: QuoteUpdate) => void
) {
  const state = ref<QuoteStreamState>("connecting");
  let controller: AbortController | undefined;
  const latest = new Map<string, QuoteUpdate>();
  watch(
    () => [...new Set(codes.value)].sort().join(","),
    (symbols) => {
      controller?.abort();
      latest.clear();
      if (!symbols) return;
      controller = new AbortController();
      const base = import.meta.env.VITE_APP_API_URL || "";
      void streamQuotes(
        `${base}/api/market/quotes/stream?${new URLSearchParams({ symbols })}`,
        JwtService.getToken,
        (quotes) => {
          for (const quote of quotes) {
            const previous = latest.get(quote.symbol);
            if (
              previous &&
              (Date.parse(quote.ts) < Date.parse(previous.ts) ||
                (Date.parse(quote.ts) === Date.parse(previous.ts) &&
                  BigInt(quote.seq) <= BigInt(previous.seq)))
            )
              continue;
            latest.set(quote.symbol, quote);
            receive(quote);
          }
        },
        {
          signal: controller.signal,
          onState: (next) => {
            state.value = next;
          },
        }
      );
    },
    { immediate: true }
  );
  onBeforeUnmount(() => controller?.abort());
  const statusText = () =>
    ({
      connecting: "连接行情推送…",
      live: "行情推送已连接",
      reconnecting: "行情推送重连中",
      unauthorized: "登录已过期，请重新登录",
      invalid: "自动推送最多50只，请手动刷新报价",
    }[state.value]);
  return { state, statusText };
}
