import { reactive } from "vue";
import { getLatestPrice, getStockInfo } from "@/api/trading";

// 股票名称和最新价的页面级缓存：多个卡片、表格要的同一只股票只请求一次。
// 名称基本不变，整个会话缓存；最新价每次 refresh 时重新取。

export interface Quote {
  name?: string;
  price?: number | null;
}

const quotes = reactive(new Map<string, Quote>());
const nameRequests = new Map<string, Promise<void>>();

function entry(code: string): Quote {
  if (!quotes.has(code)) quotes.set(code, {});
  return quotes.get(code)!;
}

function loadName(code: string): Promise<void> {
  if (!nameRequests.has(code)) {
    nameRequests.set(
      code,
      getStockInfo(code)
        .then((info) => {
          entry(code).name = info?.stockName;
        })
        .catch(() => {
          nameRequests.delete(code); // 失败的下次再试
        })
    );
  }
  return nameRequests.get(code)!;
}

async function loadPrice(code: string): Promise<void> {
  try {
    entry(code).price = await getLatestPrice(code);
  } catch {
    entry(code).price = null;
  }
}

export function useQuotes() {
  /** 取一批股票的名称和最新价；withPrice=false 时只取名称 */
  async function refresh(codes: string[], withPrice = true): Promise<void> {
    const unique = [...new Set(codes.filter(Boolean))];
    await Promise.all(
      unique.flatMap((c) =>
        withPrice ? [loadName(c), loadPrice(c)] : [loadName(c)]
      )
    );
  }

  const nameOf = (code: string) => quotes.get(code)?.name;
  const priceOf = (code: string) => quotes.get(code)?.price ?? null;

  const updatePrice = (code: string, price: number) => {
    entry(code).price = price;
  };
  return { refresh, nameOf, priceOf, updatePrice };
}
