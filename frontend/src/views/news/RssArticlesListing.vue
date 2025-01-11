<script setup lang="ts">
import { ref, onMounted, reactive } from 'vue'
import { ElMessage, ElMessageBox, ElDialog } from 'element-plus'
import ApiService from "@/core/services/ApiService"
import axios from 'axios'
import { chat,chatStream } from "@/utils/openai"
import { useRouter } from 'vue-router'


enum SentimentAnalysisMethod {
  Local = 'local',
  OpenAI = 'openai'
}
// RSS文章接口定义
interface RssArticle {
  articleId: number
  sourceId: number
  title: string
  link: string
  description: string
  publishDate: string
  author: string
  category: string
  language: string
}
//情感分析
interface SentimentAnalysisResult {
  sentiment: string
  score: number
  details: Array<{label: string, score: number}>
}

interface StockRecommendation {
  stock_code: string
  stock_name: string
  reason: string
}
interface StockRecommendationResponse {
  recommended_stocks: StockRecommendation[]
}


interface ChatMessage {
  role: 'system' | 'user' | 'assistant';
  content: string;
}


const router = useRouter()

const jumpToStockAssistant = (stockCode: string) => {
  // 关闭当前对话框
  dialogVisible.value = false

  // 延迟跳转，确保对话框完全关闭
  setTimeout(() => {
    // 跳转到AI股票助手页面，并传递股票代码
    router.push({
      path: '/crafted/Financial/chat',
      query: {
        initialQuery: `介绍${stockCode}`
      }
    })
  }, 300)
}

// 弹窗状态
const dialogVisible = ref(false)
const currentArticle = ref<RssArticle | null>(null)

// 摘要和情感分析的状态
const summaryLoading = ref(false)
const sentimentLoading = ref(false)
const articleSummary = ref('')
const sentimentResult = ref<SentimentAnalysisResult | null>(null)
const stockRecommendations = ref<StockRecommendation[]>([])
const stockRecommendationLoading = ref(false)


// 搜索和过滤状态
const searchState = reactive({
  keyword: '',
  category: '',
  sourceId: null as number | null
})

// 响应式数据
const articleList = ref<RssArticle[]>([])
const loading = ref(false)
const pagination = reactive({
  currentPage: 1,
  pageSize: 10,
  total: 0
})

// 生成摘要的方法
const generateSummary = async () => {
  if (!currentArticle.value) return

  summaryLoading.value = true
  try {
    const messages = [
      {
        role: 'system',
        content: '你是一个专业的文章摘要助手。请简洁准确地总结以下文章的主要内容。'
      },
      {
        role: 'user',
        content: currentArticle.value.description || ''
      }
    ]

    const apiKey = import.meta.env.VITE_OPENAI_API_KEY // 从环境变量获取
    const summary = await chat(messages, apiKey)

    articleSummary.value = summary
  } catch (error) {
    ElMessage.error('生成摘要失败：' + error)
  } finally {
    summaryLoading.value = false
  }
}

// JSON 验证函数
const extractValidJSON = (text: string): StockRecommendationResponse | null => {
  try {
    // 使用正则表达式提取 JSON 部分
    const jsonMatch = text.match(/```json\n([\s\S]*?)```|{[\s\S]*?}/);

    if (!jsonMatch) return null;

    const jsonString = jsonMatch[1] || jsonMatch[0];
    const parsedData = JSON.parse(jsonString);

    // 严格验证 JSON 结构
    if (
        parsedData &&
        Array.isArray(parsedData.recommended_stocks) &&
        parsedData.recommended_stocks.every(stock =>
            stock.stock_code &&
            stock.stock_name &&
            stock.reason
        )
    ) {
      return parsedData;
    }

    return null;
  } catch (error) {
    console.error('JSON解析错误:', error);
    return null;
  }
}
const generateStockRecommendations = async () => {
  if (!currentArticle.value) return;

  stockRecommendationLoading.value = true;
  try {
    const messages = [
      {
        role: 'system',
        content: `你是一个专业的金融分析助手。严格按照以下要求生成股票推荐：

1. 仅推荐中国A股上市公司
2. 根据文章内容选择最相关的股票
3. 返回格式必须是严格的 JSON 格式
4. 使用以下精确的 JSON 模板：
{
  "recommended_stocks": [
    {
      "stock_code": "股票代码（6位数字+.SH/.SZ）",
      "stock_name": "股票全称",
      "reason": "简洁明了的推荐理由"
    }
  ]
}
5. 确保 JSON 可以被直接解析
6. 推荐3-5只股票
7. 输出时必须包裹在 \`\`\`json 和 \`\`\` 中`
      },
      {
        role: 'user',
        content: `请根据以下文章内容推荐相关股票：
${currentArticle.value.description || ''}`
      }
    ];

    const apiKey = import.meta.env.VITE_OPENAI_API_KEY;

    // 多次重试机制
    const maxRetries = 3;
    let recommendationResponse = '';

    for (let attempt = 1; attempt <= maxRetries; attempt++) {
      try {
        recommendationResponse = await chat(messages, apiKey);

        // 尝试提取并验证 JSON
        const validRecommendation = extractValidJSON(recommendationResponse);

        if (validRecommendation) {
          stockRecommendations.value = validRecommendation.recommended_stocks;
          return;
        }
      } catch (error) {
        console.warn(`第 ${attempt} 次推荐生成失败`, error);
      }
    }

    // 兜底推荐
    stockRecommendations.value = [
      {
        stock_code: '000001.SZ',
        stock_name: '平安银行',
        reason: '通用金融股推荐'
      },
      {
        stock_code: '600519.SH',
        stock_name: '贵州茅台',
        reason: '蓝筹股推荐'
      }
    ];

    ElMessage.warning('无法生成精准的股票推荐，已使用默认推荐');
  } catch (error) {
    ElMessage.error('生成股票推荐失败：' + error);

    // 使用默认推荐
    stockRecommendations.value = [
      {
        stock_code: '000001.SZ',
        stock_name: '平安银行',
        reason: '通用金融股推荐'
      }
    ];
  } finally {
    stockRecommendationLoading.value = false;
  }
}



// 情感分析方法
const analyzeSentiment = async (method: SentimentAnalysisMethod = SentimentAnalysisMethod.Local) => {
  if (!currentArticle.value) return

  sentimentLoading.value = true
  try {
    let result: SentimentAnalysisResult

    // 根据分析方法选择不同的分析途径
    switch (method) {
      case SentimentAnalysisMethod.Local:
        // 本地Python服务分析
        const localResponse = await axios.post('http://localhost:5000/analyze', {
          text: currentArticle.value.description
        })
        result = localResponse.data
        break

      case SentimentAnalysisMethod.OpenAI:
        // OpenAI分析
        const  messages : ChatMessage[]= [
          {
            role: 'system',
            content: `你是一个专业的文本情感分析助手。请分析以下文本的情感倾向，并给出详细的分析结果。

            分析要求：
            1. 给出总体情感倾向（正面/负面/中性）
            2. 给出情感置信度（0-100%）
            3. 分析文本中的关键情感特征`
          },
          {
            role: 'user',
            content: currentArticle.value.description
          }
        ]

        const apiKey = import.meta.env.VITE_OPENAI_API_KEY
        const sentimentAnalysis = await chat(messages, apiKey)

        // 解析OpenAI的情感分析结果
        result = parseOpenAISentiment(sentimentAnalysis)
        break

      default:
        throw new Error('未知的情感分析方法')
    }

    sentimentResult.value = result
  } catch (error) {
    ElMessage.error(`${method === SentimentAnalysisMethod.Local ? '本地' : 'OpenAI'}情感分析失败：` + error)
  } finally {
    sentimentLoading.value = false
  }
}

// OpenAI情感分析结果解析函数
const parseOpenAISentiment = (analysis: string): SentimentAnalysisResult => {
  let sentiment: string = '中性'
  let score: number = 0.5

  // 简单的情感判断逻辑
  if (analysis.includes('正面') || analysis.includes('积极')) {
    sentiment = '正面'
    score = 0.8
  } else if (analysis.includes('负面') || analysis.includes('消极')) {
    sentiment = '负面'
    score = 0.2
  }

  return {
    sentiment,
    score,
    details: [
      { label: '正面', score: sentiment === '正面' ? score : (1 - score) },
      { label: '负面', score: sentiment === '负面' ? score : (1 - score) },
      { label: '中性', score: sentiment === '中性' ? 1 : 0.5 }
    ]
  }
}

// 摘要情感分析方法
const analyzeSummary = async (method: SentimentAnalysisMethod = SentimentAnalysisMethod.Local) => {
  if (!articleSummary.value) {
    ElMessage.warning('请先生成摘要')
    return
  }

  sentimentLoading.value = true
  try {
    let result: SentimentAnalysisResult

    // 根据分析方法选择不同的分析途径
    switch (method) {
      case SentimentAnalysisMethod.Local:
        // 本地Python服务分析
        const localResponse = await axios.post('http://localhost:5000/analyze', {
          text: articleSummary.value
        })
        result = localResponse.data
        break

      case SentimentAnalysisMethod.OpenAI:
        // OpenAI分析
        const messages = [
          {
            role: 'system',
            content: `你是一个专业的文本情感分析助手。请分析以下文本的情感倾向，并给出详细的分析结果。

            分析要求：
            1. 给出总体情感倾向（正面/负面/中性）
            2. 给出情感置信度（0-100%）
            3. 分析文本中的关键情感特征`
          },
          {
            role: 'user',
            content: articleSummary.value
          }
        ]

        const apiKey = import.meta.env.VITE_OPENAI_API_KEY
        const sentimentAnalysis = await chat(messages, apiKey)

        // 解析OpenAI的情感分析结果
        result = parseOpenAISentiment(sentimentAnalysis)
        break

      default:
        throw new Error('未知的情感分析方法')
    }

    sentimentResult.value = result
  } catch (error) {
    ElMessage.error(`${method === SentimentAnalysisMethod.Local ? '本地' : 'OpenAI'}情感分析失败：` + error)
  } finally {
    sentimentLoading.value = false
  }
}
// 查看原文
const viewFullContent = async (article: RssArticle) => {
    currentArticle.value = article
    dialogVisible.value = true
    return

}

// 通用错误处理函数
const handleError = (error: unknown, defaultMessage: string = '操作失败') => {
  if (error instanceof Error) {
    ElMessage.error(`${defaultMessage}：${error.message}`)
  } else if (typeof error === 'string') {
    ElMessage.error(`${defaultMessage}：${error}`)
  } else {
    ElMessage.error(defaultMessage)
  }
}

// 获取RSS文章
const fetchRssArticles = async () => {
  loading.value = true
  try {
    const response = await ApiService.query('/rss/articles', {
      params: {
        pageNum: pagination.currentPage,
        pageSize: pagination.pageSize,
        keyword: searchState.keyword,
        category: searchState.category,
        sourceId: searchState.sourceId
      }
    })

    articleList.value = response.data.records
    pagination.total = response.data.total
  } catch (error: unknown) {
    handleError(error, '获取文章失败')
  } finally {
    loading.value = false
  }
}

// 删除文章
const deleteArticle = (articleId: number) => {
  ElMessageBox.confirm('确定要删除这篇文章吗？', '删除确认', {
    confirmButtonText: '确定',
    cancelButtonText: '取消',
    type: 'warning'
  }).then(async () => {
    try {
      await ApiService.delete(`/rss/articles/${articleId}`)
      ElMessage.success('删除成功')
      // 重新加载列表
      fetchRssArticles()
    } catch (error: unknown) {
      handleError(error, '删除失败')
    }
  }).catch(() => {
    // 取消操作
  })
}

// 打开外部链接
const openExternalLink = (article: RssArticle) => {
  window.open(article.link, '_blank')
}

// 重置搜索
const resetSearch = () => {
  searchState.keyword = ''
  searchState.category = ''
  searchState.sourceId = null
  fetchRssArticles()
}

// 分页变化
const handlePageChange = (page: number) => {
  pagination.currentPage = page
  fetchRssArticles()
}

// 初始化
onMounted(() => {
  fetchRssArticles()
})
</script>

<template>
  <div class="card">
    <!-- 搜索区域 -->
    <div class="card-header">
      <div class="row g-3 align-items-center">
        <div class="col-md-3">
          <input
              v-model="searchState.keyword"
              placeholder="输入关键词"
              class="form-control"
          />
        </div>
        <div class="col-md-3">
          <select
              v-model="searchState.category"
              class="form-select"
          >
            <option value="">全部分类</option>
            <option value="tech">技术</option>
            <option value="finance">财经</option>
          </select>
        </div>
        <div class="col-md-3">
          <div class="btn-group">
            <button
                class="btn btn-primary"
                @click="fetchRssArticles"
            >
              搜索
            </button>
            <button
                class="btn btn-outline-secondary"
                @click="resetSearch"
            >
              重置
            </button>
          </div>
        </div>
      </div>
    </div>

    <!-- 文章列表 -->
    <div class="card-body">
      <div
          v-if="loading"
          class="text-center"
      >
        加载中...
      </div>
      <div
          v-else-if="articleList.length === 0"
          class="text-center text-muted"
      >
        暂无文章
      </div>
      <div
          v-else
          class="row g-4"
      >
        <div
            v-for="article in articleList"
            :key="article.articleId"
            class="col-md-4"
        >
          <div class="card h-100 shadow-sm">
            <div class="card-body">
              <h5 class="card-title">{{ article.title }}</h5>
              <p class="card-text text-muted small mb-2">
                <span class="me-2">
                  <i class="bi bi-person"></i> {{ article.author }}
                </span>
                <span>
                  <i class="bi bi-clock"></i> {{ article.publishDate }}
                </span>
              </p>
              <p class="card-text text-truncate">
                {{ article.description }}
              </p>
            </div>
            <div class="card-footer d-flex justify-content-between">
              <div>
                <button
                    class="btn btn-sm btn-primary me-2"
                    @click="viewFullContent(article)"
                >
                  查看原文
                </button>
                <button
                    class="btn btn-sm btn-outline-secondary me-2"
                    @click="openExternalLink(article)"
                >
                  原始链接
                </button>
                <button
                    class="btn btn-sm btn-danger"
                    @click="deleteArticle(article.articleId)"
                >
                  删除
                </button>
              </div>
              <span class="text-muted small">
                {{ article.category }}
              </span>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- 模态框 -->
    <el-dialog
        v-model="dialogVisible"
        :before-close="() => dialogVisible = false"
    >
      <div v-if="currentArticle" class="article-detail">
        <div class="article-header mb-4">
          <h2>{{ currentArticle.title }}</h2>
          <div class="article-meta text-muted">
            <span class="me-3">
              <i class="bi bi-person"></i> 作者：{{ currentArticle.author || '未知' }}
            </span>
            <span class="me-3">
              <i class="bi bi-clock"></i> 发布时间：{{ currentArticle.publishDate }}
            </span>
            <span>
              <i class="bi bi-link-45deg"></i>
              <a
                  :href="currentArticle.link"
                  target="_blank"
                  class="text-primary"
              >
                原始链接
              </a>
            </span>
          </div>
        </div>

        <div class="article-content">
          <!-- 显示原文内容，使用 v-html 来渲染 HTML 内容 -->
          <div
              v-if="currentArticle.description"
              v-html="currentArticle.description"
              class="rich-text-content"
          ></div>
          <div v-else class="text-muted text-center">
            暂无详细内容
          </div>
        </div>
        <!-- 新增的摘要和情感分析区域 -->
        <div class="analysis-section mt-4">
          <div class="d-flex justify-content-between align-items-center mb-3">
            <h4>文章分析</h4>
            <div>
              <!-- 摘要生成 -->
              <el-button
                  type="primary"
                  :loading="summaryLoading"
                  @click="generateSummary"
              >
                生成摘要
              </el-button>
              <el-button
                  type="info"
                  :loading="stockRecommendationLoading"
                  @click="generateStockRecommendations"
              >
                股票推荐
              </el-button>
              <el-dropdown
                  split-button
                  type="success"
                  :loading="sentimentLoading"
                  @click="analyzeSentiment"
              >
                情感分析
                <template #dropdown>
                  <el-dropdown-menu>
                    <el-dropdown-item @click="() => analyzeSentiment(SentimentAnalysisMethod.Local)">
                      本地分析
                    </el-dropdown-item>
                    <el-dropdown-item @click="() => analyzeSentiment(SentimentAnalysisMethod.OpenAI)">
                      OpenAI分析
                    </el-dropdown-item>
                  </el-dropdown-menu>
                </template>
              </el-dropdown>
            </div>
          </div>

          <!-- 摘要展示区 -->
          <div v-if="articleSummary" class="summary-container">
            <h5>文章摘要：</h5>
            <p>{{ articleSummary }}</p>
          </div>

          <!-- 情感分析结果展示 -->
          <div v-if="sentimentResult" class="sentiment-container">
            <h5>情感分析结果：</h5>
            <div class="sentiment-details">
              <p>
                主导情感：
                <el-tag
                    :type="sentimentResult.sentiment === '正面' ? 'success' :
                        sentimentResult.sentiment === '负面' ? 'danger' : 'warning'"
                >
                  {{ sentimentResult.sentiment }}
                </el-tag>
                (置信度：{{ (sentimentResult.score * 100).toFixed(2) }}%)
              </p>
              <div class="sentiment-breakdown">
                <div
                    v-for="(detail, index) in sentimentResult.details"
                    :key="index"
                    class="sentiment-bar"
                >
                  <span>{{ detail.label }}</span>
                  <el-progress
                      :percentage="detail.score * 100"
                      :status="
                    detail.label === '正面' ? 'success' :
                    detail.label === '负面' ? 'exception' : 'warning'
                  "
                  />
                </div>
              </div>
            </div>
          </div>

          <div v-if="stockRecommendations.length" class="stock-recommendation-container mt-3">
            <h5>相关股票推荐：</h5>
            <el-table :data="stockRecommendations" stripe>
              <el-table-column prop="stock_code" label="股票代码" />
              <el-table-column prop="stock_name" label="股票名称" />
              <el-table-column prop="reason" label="推荐理由" />
              <el-table-column label="操作">
                <template #default="{ row }">
                  <el-button
                      type="primary"
                      size="small"
                      @click="jumpToStockAssistant(row.stock_code)"
                  >
                    详细介绍
                  </el-button>
                </template>
              </el-table-column>
            </el-table>
          </div>

        </div>


      </div>

      <template #footer>
        <div class="dialog-footer">
          <!-- 摘要情感分析 -->
          <el-dropdown
              split-button
              type="warning"
              @click="() => analyzeSummary()"
          >
            摘要情感分析
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item @click="() => analyzeSummary(SentimentAnalysisMethod.Local)">
                  本地分析
                </el-dropdown-item>
                <el-dropdown-item @click="() => analyzeSummary(SentimentAnalysisMethod.OpenAI)">
                  OpenAI分析
                </el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
          <el-button @click="dialogVisible = false">关闭</el-button>
          <el-button
              type="primary"
              @click="openExternalLink(currentArticle!)"
          >
            浏览器打开
          </el-button>
        </div>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.rich-text-content {
  line-height: 1.6;
  max-height: 500px;
  overflow-y: auto;
  padding: 15px;
  background-color: #f9f9f9;
  border-radius: 4px;
}

.rich-text-content img {
  max-width: 100%;
  height: auto;
}

.article-meta {
  display: flex;
  align-items: center;
  font-size: 0.9rem;
}

.article-meta i {
  margin-right: 5px;
}
</style>


