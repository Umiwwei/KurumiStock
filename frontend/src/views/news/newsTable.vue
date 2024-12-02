<script setup lang="ts">
import { ref, onMounted } from 'vue'
import apiService from "@/core/services/ApiService"

// 定义新闻类型接口
interface News {
  id: number
  title: string
  content: string
  source: string
  createTime: string
  recommendScore?: number
  imageUrl?: string // 添加可选的图片字段
}

// 响应式数据存储新闻列表
const newsList = ref<News[]>([])
const loading = ref(false)
const error = ref<string | null>(null)

// 获取新闻的方法
const fetchNews = async () => {
  loading.value = true
  error.value = null
  try {
    // 使用 ApiService 调用 /news/page 接口
    const response = await apiService.query('/news/page', {
      params: {
        pageNum: 1,
        pageSize: 10
      }
    })

    // 从响应中提取 records（假设是 MyBatis-Plus 的分页返回格式）
    newsList.value = response.data.records
  } catch (err) {
    error.value = '获取新闻失败'
    console.error('获取新闻错误:', err)
  } finally {
    loading.value = false
  }
}

// 组件挂载时获取新闻
onMounted(fetchNews)
</script>

<template>
  <div class="card bg-light shadow-sm">
    <div class="card-header">
      <h3 class="card-title">最新新闻</h3>
      <div class="card-toolbar">
        <button
            type="button"
            class="btn btn-sm btn-light"
            @click="fetchNews"
            :disabled="loading"
        >
          {{ loading ? '加载中...' : '刷新' }}
        </button>
      </div>
    </div>

    <div
        v-if="error"
        class="card-body text-danger"
    >
      {{ error }}
    </div>

    <div
        v-else-if="loading"
        class="card-body text-center"
    >
      加载中，请稍候...
    </div>

    <div
        v-else-if="newsList.length === 0"
        class="card-body text-muted"
    >
      暂无新闻
    </div>

    <div
        v-else
        class="card-body"
    >
      <div class="row g-4">
        <div
            v-for="news in newsList"
            :key="news.id"
            class="col-md-4 col-sm-6"
        >
          <div class="card h-100 shadow-sm">
            <!-- 如果有图片，显示图片 -->
            <img
                v-if="news.imageUrl"
                :src="news.imageUrl"
                class="card-img-top"
                :alt="news.title"
            />

            <div class="card-body">
              <h5 class="card-title">{{ news.title }}</h5>
              <p class="card-text text-muted small mb-2">
                <span class="me-2">
                  <i class="bi bi-building"></i> {{ news.source }}
                </span>
                <span>
                  <i class="bi bi-clock"></i> {{ news.createTime }}
                </span>
              </p>
              <p class="card-text text-truncate">
                {{ news.content }}
              </p>
            </div>

            <div class="card-footer">
              <a href="#" class="btn btn-sm btn-primary">
                阅读全文
              </a>
              <span
                  v-if="news.recommendScore"
                  class="float-end text-muted small"
              >
                推荐分数: {{ news.recommendScore }}
              </span>
            </div>
          </div>
        </div>
      </div>
    </div>

    <div class="card-footer d-flex justify-content-between align-items-center">
      <span>共 {{ newsList.length }} 条新闻</span>
      <button
          class="btn btn-sm btn-primary"
          @click="fetchNews"
      >
        加载更多
      </button>
    </div>
  </div>
</template>

<style scoped lang="scss">
.text-truncate {
  overflow: hidden;
  text-overflow: ellipsis;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
}

.card-img-top {
  height: 200px;
  object-fit: cover;
}
</style>
