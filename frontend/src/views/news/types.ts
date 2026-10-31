// 和后端 model 对应的字段（RssSources、RssArticles、RssFetchLogs）

export interface RssSource {
  sourceId?: number;
  name: string;
  url: string;
  category?: string;
  isActive?: boolean;
  lastFetchTime?: string;
}

export interface RssArticle {
  articleId: number;
  sourceId: number;
  title: string;
  link: string;
  description?: string;
  publishDate?: string;
  author?: string;
  category?: string;
}

export interface RssFetchLog {
  logId: number;
  sourceId: number;
  fetchTime?: string | null;
  status: string;
  articlesFetched?: number;
  errorMessage?: string;
  executionTimeMs?: number;
}

/** MyBatis-Plus 的分页结果 */
export interface PageResult<T> {
  records: T[];
  total: number;
}
