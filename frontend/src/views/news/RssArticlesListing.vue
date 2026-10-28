<script setup lang="ts">
import { ref, onMounted, reactive } from 'vue'
import { ElMessage, ElMessageBox, ElDialog } from 'element-plus'
import ApiService from "@/core/services/ApiService"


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


// 弹窗状态
const dialogVisible = ref(false)
const currentArticle = ref<RssArticle | null>(null)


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
        <!-- 文章分析（摘要、情感、相关股票）改由后端 Agent 在入库时生成，P2 上线 -->
        <el-alert class="mt-4" type="info" :closable="false" show-icon
                  title="AI 文章分析正在升级，暂时不可用。" />


      </div>

      <template #footer>
        <div class="dialog-footer">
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


