<template>
  <div class="forum-list-container">
    <el-card class="box-card">
      <template #header>
        <div class="card-header">
          <h3>论坛帖子列表</h3>
          <div class="header-actions">
            <el-button type="primary" @click="goToCreatePost">
              <el-icon><Plus /></el-icon>发布新帖
            </el-button>

            <el-select v-model="sortCriteria" placeholder="排序标准" @change="sortPosts">
              <el-option label="最新发布" value="createTime" />
              <el-option label="最多点赞" value="likeCount" />
              <el-option label="最多评论" value="commentCount" />
              <el-option label="最多浏览" value="viewCount" />
            </el-select>

            <el-select v-model="pageSize" @change="fetchPosts">
              <el-option label="10条/页" :value="10" />
              <el-option label="20条/页" :value="20" />
              <el-option label="50条/页" :value="50" />
            </el-select>
          </div>
        </div>
      </template>

      <el-table
          :data="paginatedPosts"
          stripe
          style="width: 100%"
          @row-click="openPostDetail"
      >
        <el-table-column prop="title" label="标题" width="300">
          <template #default="{ row }">
            <div class="post-title">
              {{ row.title }}
              <el-tag v-if="row.status === 'top'" type="warning" size="small">置顶</el-tag>
              <el-tag v-if="row.status === 'essence'" type="success" size="small">精华</el-tag>
            </div>
          </template>
        </el-table-column>
        <el-table-column prop="category" label="分类" width="100" />
        <el-table-column label="作者" width="120">
          <template #default="{ row }">
            {{ getUsernameById(row.userId) }}
          </template>
        </el-table-column>
        <el-table-column prop="createTime" label="发布时间" width="180" />
        <el-table-column label="互动" width="150">
          <template #default="{ row }">
            <div class="post-interactions">
              <span><el-icon><View /></el-icon> {{ row.viewCount }}</span>
              <span><el-icon><ChatDotRound /></el-icon> {{ row.commentCount }}</span>
              <span><el-icon><Star /></el-icon> {{ row.likeCount }}</span>
            </div>
          </template>
        </el-table-column>
      </el-table>

      <div class="pagination-container">
        <el-pagination
            background
            layout="total, sizes, prev, pager, next"
            :total="posts.length"
            :page-sizes="[10, 20, 50]"
            :page-size="pageSize"
            @size-change="handleSizeChange"
            @current-change="handlePageChange"
        />
      </div>
    </el-card>

    <!-- 帖子详情弹出组件 -->
    <el-dialog
        v-model="postDetailDialogVisible"
        :title="currentPost?.title"
        width="70%"
        top="5vh"
    >
      <PostDetailContent
          v-if="currentPost"
          :post-id="currentPost.postId"
          @close="postDetailDialogVisible = false"
      />
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import axios from 'axios'
import {
  Plus, View, ChatDotRound, Star
} from '@element-plus/icons-vue'
import PostDetailContent from './PostDetail.vue'
import router from "@/router";
import { fetchProfiles } from "@/core/services/ProfileService";

interface ForumPost {
  postId: number
  userId: number
  title: string
  category: string
  createTime: string
  viewCount: number
  commentCount: number
  likeCount: number
  status?: 'normal' | 'top' | 'essence'
}

const posts = ref<ForumPost[]>([])
const users = ref<any[]>([])
const pageSize = ref(10)
const currentPage = ref(1)
const sortCriteria = ref('createTime')

// 弹出详情相关
const postDetailDialogVisible = ref(false)
const currentPost = ref<ForumPost | null>(null)

const paginatedPosts = computed(() => {
  const start = (currentPage.value - 1) * pageSize.value
  const end = start + pageSize.value
  return posts.value.slice(start, end)
})

const fetchPosts = async () => {
  try {
    const response = await axios.get('/posts/all')
    posts.value = response.data
  } catch (error) {
    console.error('获取帖子列表失败', error)
  }
}

// 只取帖子作者的公开资料
const fetchUsers = async () => {
  try {
    users.value = await fetchProfiles(posts.value.map(p => p.userId))
  } catch (error) {
    console.error('获取用户列表失败', error)
  }
}

const getUsernameById = (userId: number) => {
  const user = users.value.find(u => u.userId === userId)
  return user ? user.username : '未知用户'
}

const sortPosts = () => {
  posts.value.sort((a, b) => {
    switch (sortCriteria.value) {
      case 'createTime':
        return new Date(b.createTime).getTime() - new Date(a.createTime).getTime()
      case 'likeCount':
        return b.likeCount - a.likeCount
      case 'commentCount':
        return b.commentCount - a.commentCount
      case 'viewCount':
        return b.viewCount - a.viewCount
      default:
        return 0
    }
  })
}

const openPostDetail = (row: ForumPost) => {
  currentPost.value = row
  postDetailDialogVisible.value = true
}

const handlePageChange = (page: number) => {
  currentPage.value = page
}

const handleSizeChange = (size: number) => {
  pageSize.value = size
}

const goToCreatePost = () => {
  router.push({
    path: '/forum/create',
  })
}

onMounted(async () => {
  await fetchPosts()
  await fetchUsers()
})
</script>

<style scoped>
.header-actions {
  display: flex;
  gap: 15px;
  align-items: center;
}

/* 其他样式保持不变 */
</style>