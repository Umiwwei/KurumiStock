declare module "@/api/quote-stream.mjs" {
  export interface QuoteUpdate {
    symbol: string;
    ts: string;
    seq: string;
    price: number;
    size: number;
  }
  export type QuoteStreamState =
    | "connecting"
    | "live"
    | "reconnecting"
    | "unauthorized"
    | "invalid";
  export function isNewerQuote(
    quote: QuoteUpdate,
    previous?: QuoteUpdate
  ): boolean;
  export function streamQuotes(
    url: string,
    getToken: () => string | null,
    onQuotes: (quotes: QuoteUpdate[]) => void,
    options?: {
      signal?: AbortSignal;
      fetchImpl?: typeof fetch;
      onState?: (state: QuoteStreamState) => void;
      baseDelayMs?: number;
      idleMs?: number;
    }
  ): Promise<void>;
}
