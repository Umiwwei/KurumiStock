<template>
  <div class="forum-create-container">
    <el-card class="box-card">
      <template #header>
        <div class="card-header">
          <h3>发布新帖</h3>
        </div>
      </template>

      <el-form
          :model="postForm"
          label-width="100px"
          @submit.prevent="submitPost"
      >
        <el-form-item label="标题">
          <el-input v-model="postForm.title" placeholder="请输入帖子标题" />
        </el-form-item>

        <el-form-item label="分类">
          <el-select v-model="postForm.category" placeholder="选择帖子分类">
            <el-option label="交易" value="trading" />
            <el-option label="策略" value="strategy" />
            <el-option label="讨论" value="discussion" />
          </el-select>
        </el-form-item>

        <el-form-item label="标签">
          <el-input v-model="postForm.tags" placeholder="输入标签，多个标签用逗号分隔" />
        </el-form-item>

        <el-form-item label="内容">
          <el-input
              v-model="postForm.content"
              type="textarea"
              :rows="10"
              placeholder="请输入帖子内容"
          />
        </el-form-item>

        <el-form-item>
          <el-button type="primary" native-type="submit">
            发布帖子
          </el-button>
          <el-button @click="resetForm">重置</el-button>
        </el-form-item>
      </el-form>
    </el-card>
  </div>
</template>

<script setup lang="ts">
import JwtService from "@/core/services/JwtService";
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import axios from 'axios'
import { ElMessage } from 'element-plus'

const router = useRouter()

const postForm = ref({
  title: '',
  category: '',
  tags: '',
  content: ''
})

const submitPost = async () => {
  try {
    const token = String(JwtService.getUserId() ?? '')
    const response = await axios.post('/posts', postForm.value, {
      headers: { token }
    })

    ElMessage.success('帖子发布成功')
    router.push('/forum')
  } catch (error) {
    console.error('发布帖子失败', error)
    ElMessage.error('发布帖子失败')
  }
}

const resetForm = () => {
  postForm.value = {
    title: '',
    category: '',
    tags: '',
    content: ''
  }
}
</script>

<style scoped>
.forum-create-container {
  max-width: 800px;
  margin: 0 auto;
  padding: 20px;
}
</style>