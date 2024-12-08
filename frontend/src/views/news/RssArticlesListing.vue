<template>
  <div class="card">
    <div class="card-header border-0 pt-6">
      <div class="card-title">
        <div class="d-flex align-items-center position-relative my-1">
          <KTIcon icon-name="magnifier" icon-class="fs-1 position-absolute ms-6" />
          <input
              type="text"
              v-model="search"
              @input="searchArticles"
              class="form-control form-control-solid w-250px ps-15"
              placeholder="搜索文章"
          />
        </div>
      </div>
      <div class="card-toolbar">
        <div class="d-flex justify-content-end">
          <select
              v-model="selectedCategory"
              @change="filterArticles"
              class="form-select form-select-solid w-150px me-3"
          >
            <option value="">所有分类</option>
            <option
                v-for="category in categories"
                :key="category"
                :value="category"
            >
              {{ category }}
            </option>
          </select>
          <button
              type="button"
              class="btn btn-primary"
              @click="refreshArticles"
          >
            <KTIcon icon-name="refresh" icon-class="fs-2" />
            刷新
          </button>
        </div>
      </div>
    </div>
    <div class="card-body pt-0">
      <Datatable
          :data="tableData"
          :header="tableHeader"
          :pagination="pagination"
          @page-change="loadArticles"
      >
        <template v-slot:title="{ row: article }">
          <a @click="showArticleDetail(article)" class="text-hover-primary">
            {{ article.title }}
          </a>
        </template>
        <template v-slot:category="{ row: article }">
          {{ article.category }}
        </template>
        <template v-slot:author="{ row: article }">
          {{ article.author }}
        </template>
        <template v-slot:publishDate="{ row: article }">
          {{ formatDate(article.publishDate) }}
        </template>
      </Datatable>
    </div>
  </div>

  <!-- 文章详情模态框 -->
  <ArticleDetailModal
      ref="articleDetailModal"
  />
</template>

<script lang="ts">
import { defineComponent, ref, onMounted, computed } from 'vue'
import Datatable from "@/components/kt-datatable/KTDataTable.vue"
import ApiService from '@/core/services/ApiService'
import ArticleDetailModal from './ArticleDetailModal.vue'
import { formatDate } from '@/core/helpers/date-helper'

interface RssArticle {
  articleId: number
  title: string
  category: string
  author: string
  publishDate: string
  content?: string
}

export default defineComponent({
  name: 'RssArticlesListing',
  components: {
    Datatable,
    ArticleDetailModal
  },
  setup() {
    const tableData = ref<RssArticle[]>([])
    const search = ref('')
    const selectedCategory = ref('')
    const articleDetailModal = ref<InstanceType<typeof ArticleDetailModal> | null>(null)

    const pagination = ref({
      page: 1,
      pageSize: 10,
      total: 0
    })

    const tableHeader = ref([
      { columnName: "标题", columnLabel: "title", sortEnabled: true },
      { columnName: "分类", columnLabel: "category", sortEnabled: true },
      { columnName: "作者", columnLabel: "author", sortEnabled: true },
      { columnName: "发布时间", columnLabel: "publishDate", sortEnabled: true }
    ])

    const categories = ref<string[]>([])

    const loadArticles = async (page = 1) => {
      try {
        const params = {
          page,
          size: pagination.value.pageSize,
          category: selectedCategory.value || undefined
        }
        const response = await ApiService.query('/rss/articles', { params })

        tableData.value = response.records
        pagination.value.total = response.total
        pagination.value.page = page
      } catch (error) {
        console.error('加载文章失败', error)
      }
    }

    const fetchCategories = async () => {
      try {
        const response = await ApiService.query('/rss/stats')
        categories.value = response.categoryStats.map((item: any) => item.category)
      } catch (error) {
        console.error('获取分类失败', error)
      }
    }

    const showArticleDetail = async (article: RssArticle) => {
      try {
        const detail = await ApiService.get(`/rss/article/${article.articleId}`)
        articleDetailModal.value?.show(detail)
      } catch (error) {
        console.error('获取文章详情失败', error)
      }
    }

    const refreshArticles = () => {
      loadArticles(pagination.value.page)
    }

    const filterArticles = () => {
      loadArticles(1)
    }

    const searchArticles = () => {
      // TODO: 实现搜索逻辑
    }

    onMounted(() => {
      loadArticles()
      fetchCategories()
    })

    return {
      tableData,
      tableHeader,
      pagination,
      search,
      selectedCategory,
      categories,
      articleDetailModal,
      loadArticles,
      showArticleDetail,
      refreshArticles,
      filterArticles,
      searchArticles,
      formatDate
    }
  }
})
</script>
