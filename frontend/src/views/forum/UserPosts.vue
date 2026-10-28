<template>
  <div class="user-posts-container">
    <el-card class="box-card">
      <template #header>
        <div class="card-header">
          <h3>我的帖子</h3>
        </div>
      </template>

      <el-table
          :data="userPosts"
          stripe
          style="width: 100%"
          @row-click="goToPostDetail"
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
        <el-table-column label="操作" width="120">
          <template #default="{ row }">
            <el-button type="text" @click.stop="editPost(row)">编辑</el-button>
            <el-button type="text" @click.stop="deletePost(row)" style="color: red;">删除</el-button>
          </template>
        </el-table-column>
      </el-table>

      <div class="pagination-container">
        <el-pagination
            background
            layout="prev, pager, next"
            :total="total"
            :page-size="pageSize"
            @current-change="handlePageChange"
        />
      </div>
    </el-card>
  </div>
</template>

<script setup lang="ts">
import JwtService from "@/core/services/JwtService";
import { ref, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import axios from 'axios'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  View, ChatDotRound, Star
} from '@element-plus/icons-vue'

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

const router = useRouter()
const userPosts = ref<ForumPost[]>([])
const total = ref(0)
const pageSize = ref(10)
const currentPage = ref(1)

const fetchUserPosts = async () => {
  try {
    const token = String(JwtService.getUserId() ?? '')
    const response = await axios.get(`/posts/user/${token}`)
    userPosts.value = response.data
    total.value = response.data.length
  } catch (error) {
    console.error('获取用户帖子列表失败', error)
  }
}

const goToPostDetail = (row: ForumPost) => {
  router.push(`/forum/post/${row.postId}`)
}

const editPost = (row: ForumPost) => {
  router.push(`/forum/edit/${row.postId}`)
}

const deletePost = (row: ForumPost) => {
  ElMessageBox.confirm('确定要删除这篇帖子吗？', '删除确认', {
    confirmButtonText: '确定',
    cancelButtonText: '取消',
    type: 'warning'
  }).then(async () => {
    try {
      await axios.delete(`/posts/${row.postId}`)
      ElMessage.success('帖子删除成功')
      fetchUserPosts()
    } catch (error) {
      console.error('删除帖子失败', error)
      ElMessage.error('删除帖子失败')
    }
  }).catch(() => {
    // 取消删除
  })
}

const handlePageChange = (page: number) => {
  currentPage.value = page
}

onMounted(() => {
  fetchUserPosts()
})
</script>

<style scoped>
.user-posts-container {
  padding: 20px;
}

.post-title {
  display: flex;
  align-items: center;
  gap: 10px;
}

.post-interactions {
  display: flex;
  gap: 15px;
  align-items: center;
}

.post-interactions span {
  display: flex;
  align-items: center;
  gap: 5px;
}
</style>