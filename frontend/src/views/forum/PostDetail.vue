<template>
  <div class="post-detail-modal">
    <div class="post-content">
      <div class="post-meta">
        <div class="post-author">
          <el-avatar :src="authorAvatar" />
          <span>{{ username }}</span>
        </div>
        <div class="post-info">
          <span>{{ post?.createTime }}</span>
          <el-tag :type="getCategoryTagType(post?.category)">
            {{ getCategoryLabel(post?.category) }}
          </el-tag>
        </div>
      </div>

      <div class="post-body">
        <h2>{{ post?.title }}</h2>
        <div class="content">{{ post?.content }}</div>
      </div>

      <div class="post-interactions">
        <div class="interaction-buttons">
          <el-button
              :type="liked ? 'primary' : 'default'"
              @click="toggleLike"
          >
            <el-icon><Star /></el-icon>
            点赞 ({{ likeCount }})
          </el-button>

          <el-button @click="showCommentInput = !showCommentInput">
            <el-icon><ChatDotRound /></el-icon>
            评论 ({{ commentCount }})
          </el-button>
        </div>
      </div>

      <!-- 评论输入区 -->
      <div v-if="showCommentInput" class="comment-input">
        <el-input
            v-model="newComment"
            type="textarea"
            :rows="4"
            placeholder="发表你的评论"
        />
        <div class="comment-actions">
          <el-button type="primary" @click="submitComment">
            发布评论
          </el-button>
        </div>
      </div>

      <!-- 评论列表 -->
      <div class="comments-section">
        <h3>评论列表</h3>
        <template v-if="comments.length">
          <div
              v-for="comment in comments"
              :key="comment.commentId"
              class="comment-item"
          >
            <div class="comment-header">
              <div class="comment-user">
                <el-avatar :size="32" :src="getUserAvatar(comment.userId)" />
                <span>{{ getUsernameById(comment.userId) }}</span>
              </div>
              <div class="comment-meta">
                <span>{{ comment.createTime }}</span>
                <el-button
                    text
                    @click="replyToComment(comment)"
                >
                  回复
                </el-button>
              </div>
            </div>
            <div class="comment-content">
              {{ comment.content }}
            </div>
            <div class="comment-interactions">
              <el-button
                  text
                  @click="likeComment(comment.commentId)"
              >
                <el-icon><Star /></el-icon>
                点赞 ({{ comment.likeCount }})
              </el-button>
            </div>
          </div>
        </template>
        <el-empty v-else description="暂无评论" />
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import JwtService from "@/core/services/JwtService";
import { ref, onMounted, defineProps, defineEmits } from 'vue'
import axios from 'axios'
import { ElMessage } from 'element-plus'
import { Star, ChatDotRound } from '@element-plus/icons-vue'

// 定义接口
interface Post {
  postId: number
  userId: number
  title: string
  content: string
  category: string
  createTime: string
  viewCount: number
  commentCount: number
  likeCount: number
}

interface Comment {
  commentId: number
  postId: number
  userId: number
  content: string
  createTime: string
  likeCount: number
  parentCommentId?: number
}

// Props 和 Emits
const props = defineProps({
  postId: {
    type: Number,
    required: true
  }
})

const emit = defineEmits(['close'])

// 响应式变量
const post = ref<Post | null>(null)
const comments = ref<Comment[]>([])
const users = ref<any[]>([])
const newComment = ref('')
const showCommentInput = ref(false)
const liked = ref(false)
const likeCount = ref(0)
const commentCount = ref(0)
const authorAvatar = ref('')
const username = ref('')

// 获取帖子详情
const fetchPostDetails = async () => {
  try {
    const response = await axios.get(`/posts/${props.postId}`)
    post.value = response.data
    likeCount.value = response.data.likeCount
    commentCount.value = response.data.commentCount

    // 获取作者信息
    const userResponse = await axios.get(`/users/${response.data.userId}`)
    username.value = userResponse.data.username
    authorAvatar.value = userResponse.data.avatarUrl || '/default-avatar.png'
  } catch (error) {
    console.error('获取帖子详情失败', error)
  }
}

// 获取评论列表
const fetchComments = async () => {
  try {
    const response = await axios.get(`/comments/post/${props.postId}`)
    comments.value = response.data
  } catch (error) {
    console.error('获取评论失败', error)
  }
}

// 提交评论
const submitComment = async () => {
  if (!newComment.value.trim()) {
    ElMessage.warning('评论内容不能为空')
    return
  }

  try {
    const token = String(JwtService.getUserId() ?? '')
    await axios.post('/comments', {
      postId: props.postId,
      content: newComment.value
    }, {
      headers: { token }
    })

    ElMessage.success('评论发布成功')
    newComment.value = ''
    showCommentInput.value = false
    fetchComments()
    commentCount.value++
  } catch (error) {
    console.error('发布评论失败', error)
    ElMessage.error('发布评论失败')
  }
}

// 点赞帖子
const toggleLike = async () => {
  try {
    const token = String(JwtService.getUserId() ?? '')
    await axios.post(`/posts/${props.postId}/like`, {}, {
      headers: { token }
    })

    liked.value = !liked.value
    likeCount.value += liked.value ? 1 : -1

    ElMessage.success(liked.value ? '点赞成功' : '取消点赞')
  } catch (error) {
    console.error('点赞失败', error)
    ElMessage.error('点赞操作失败')
  }
}

// 点赞评论
const likeComment = async (commentId: number) => {
  try {
    const token = String(JwtService.getUserId() ?? '')
    await axios.post(`/comments/${commentId}/like`, {}, {
      headers: { token }
    })

    // 更新对应评论的点赞数
    const comment = comments.value.find(c => c.commentId === commentId)
    if (comment) {
      comment.likeCount++
    }

    ElMessage.success('评论点赞成功')
  } catch (error) {
    console.error('评论点赞失败', error)
    ElMessage.error('评论点赞失败')
  }
}

// 回复评论
const replyToComment = (comment: Comment) => {
  newComment.value = `@${getUsernameById(comment.userId)} `
  showCommentInput.value = true
}

// 工具方法
const getUsernameById = (userId: number) => {
  const user = users.value.find(u => u.userId === userId)
  return user ? user.username : '未知用户'
}

const getUserAvatar = (userId: number) => {
  const user = users.value.find(u => u.userId === userId)
  return user?.avatarUrl || '/default-avatar.png'
}

const getCategoryTagType = (category?: string) => {
  switch(category) {
    case 'trading': return 'success'
    case 'strategy': return 'warning'
    case 'discussion': return 'info'
    default: return 'info'
  }
}

const getCategoryLabel = (category?: string) => {
  switch(category) {
    case 'trading': return '交易'
    case 'strategy': return '策略'
    case 'discussion': return '讨论'
    default: return '未分类'
  }
}

// 生命周期钩子
onMounted(() => {
  fetchPostDetails()
  fetchComments()

  // 获取用户列表（用于显示用户名和头像）
  axios.get('/users').then(response => {
    users.value = response.data
  }).catch(error => {
    console.error('获取用户列表失败', error)
  })
})
</script>

<style scoped>
.post-detail-modal {
  max-height: 70vh;
  overflow-y: auto;
}

.post-meta {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 20px;
}

.post-author {
  display: flex;
  align-items: center;
  gap: 10px;
}

.post-info {
  display: flex;
  align-items: center;
  gap: 10px;
}

.post-body {
  margin-bottom: 20px;
}

.post-body .content {
  white-space: pre-wrap;
  line-height: 1.6;
}

.post-interactions {
  display: flex;
  justify-content: space-between;
  margin-bottom: 20px;
}

.interaction-buttons {
  display: flex;
  gap: 10px;
}

.comment-input {
  margin-bottom: 20px;
}

.comment-actions {
  display: flex;
  justify-content: flex-end;
  margin-top: 10px;
}

.comments-section {
  border-top: 1px solid #eee;
  padding-top: 20px;
}

.comment-item {
  margin-bottom: 20px;
  padding: 15px;
  background-color: #f5f5f5;
  border-radius: 8px;
}

.comment-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 10px;
}

.comment-user {
  display: flex;
  align-items: center;
  gap: 10px;
}

.comment-meta {
  display: flex;
  align-items: center;
  gap: 10px;
}

.comment-content {
  margin-bottom: 10px;
}

.comment-interactions {
  display: flex;
  justify-content: flex-end;
}
</style>