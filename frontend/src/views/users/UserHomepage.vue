<template>
  <div class="container mt-4">
    <div v-if="!isAdmin" class="alert alert-danger">
<!--      您没有权限访问此页面。-->
<!--    </div>-->
<!--    <div v-else>-->
      <!-- 用户主页 -->
      <h2 class="mb-6">用户主页</h2>
      <div class="card mb-4">
        <div class="card-body">
          <h5 class="card-title">当前用户信息</h5>
          <table class="table">
            <thead>
            <tr>
              <th>用户ID</th>
              <th>用户名</th>
              <th>邮箱</th>
              <th>昵称</th>
              <th>头像</th>
            </tr>
            </thead>
            <tbody>
            <tr v-if="!currentUser">
              <td colspan="5" class="text-center">暂无用户数据</td>
            </tr>
            <tr v-else>
              <td>{{ currentUser.userId }}</td>
              <td>{{ currentUser.username }}</td>
              <td>{{ currentUser.email }}</td>
              <td>{{ currentUser.nickname }}</td>
              <td>
                <img v-if="currentUser.avatarUrl" :src="currentUser.avatarUrl" class="avatar" alt="用户头像" />
              </td>
            </tr>
            </tbody>
          </table>
        </div>
      </div>

      <!-- 添加文章表单 -->
      <div class="card mb-4">
        <div class="card-body">
          <form @submit.prevent="addArticle" class="row g-3">
            <h2 class="mb-3">日志</h2>
            <div class="col-md-12">
              <label class="form-label">标题</label>
              <input
                  type="text"
                  class="form-control form-control-lg"
                  v-model="newArticleForm.title"
                  required
                  placeholder="请输入标题"
              />
            </div>
            <div class="col-md-12">
              <label class="form-label">内容</label>
              <textarea
                  class="form-control form-control-lg"
                  v-model="newArticleForm.content"
                  required
                  placeholder="请输入内容"
                  rows="5"
              ></textarea>
            </div>
            <div class="col-md-12">
              <button type="submit" class="btn btn-primary">添加日记</button>
            </div>
          </form>
        </div>
      </div>

      <!-- 文章列表 -->
      <div class="card">
        <div class="card-body">
          <div class="d-flex justify-content-between align-items-center mb-3">
            <h5 class="card-title mb-0">我的日记</h5>
            <button
                class="btn btn-success"
                @click="exportUserArticles"
                :disabled="loading || articles.length === 0"
            >
              <i class="bi bi-download me-1"></i> 导出日记
            </button>
          </div>
          <div v-if="loading" class="text-center">
            <div class="spinner-border text-primary" role="status">
              <span class="visually-hidden">加载中...</span>
            </div>
          </div>
          <table v-else class="table">
            <thead>
            <tr>
              <th>日记ID</th>
              <th>标题</th>
              <th>操作</th>
            </tr>
            </thead>
            <tbody>
            <tr v-if="articles.length === 0">
              <td colspan="3" class="text-center">暂无文章数据</td>
            </tr>
            <tr v-else v-for="article in articles" :key="article.articleId">
              <td>{{ article.articleId }}</td>
              <td>{{ article.title }}</td>
              <td>
                <button
                    class="btn btn-sm btn-primary me-2"
                    @click="openEditModal(article)"
                >
                  修改
                </button>
                <button
                    class="btn btn-sm btn-danger"
                    @click="deleteArticle(article.articleId)"
                >
                  删除
                </button>
              </td>
            </tr>
            </tbody>
          </table>
        </div>
      </div>

      <!-- 编辑文章的模态框 -->
      <div class="modal fade" ref="modalRef" tabindex="-1" aria-hidden="true">
        <div class="modal-dialog">
          <div class="modal-content">
            <div class="modal-header">
              <h5 class="modal-title">修改文章</h5>
              <button type="button" class="btn-close" @click="hideModal" aria-label="Close"></button>
            </div>
            <div class="modal-body">
              <div class="mb-3">
                <label class="form-label">标题</label>
                <input
                    type="text"
                    class="form-control form-control-lg"
                    v-model="selectedArticle.title"
                />
              </div>
              <div class="mb-3">
                <label class="form-label">内容</label>
                <textarea
                    class="form-control form-control-lg"
                    v-model="selectedArticle.content"
                    rows="5"
                ></textarea>
              </div>
            </div>
            <div class="modal-footer">
              <button type="button" class="btn btn-secondary" @click="hideModal">取消</button>
              <button type="button" class="btn btn-primary" @click="updateArticle">保存</button>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script lang="ts">
import { defineComponent, ref, onMounted } from 'vue';
import { Modal } from 'bootstrap';
import { useAuthStore } from '@/stores/auth'; // 引入 auth store
import axios from 'axios';

interface Article {
  articleId: number;
  title: string;
  content: string;
}

interface User {
  userId: number;
  username: string;
  email: string;
  nickname: string;
  avatarUrl: string;
}

export default defineComponent({
  name: 'ArticleManagement',
  setup() {
    const authStore = useAuthStore();
    const articles = ref<Article[]>([]);
    const currentUser = ref<User>({
      userId: 17,
      username: 'admin',
      email: 'admin@demo.com',
      nickname: '示例用户',
      avatarUrl: 'https://example.com/avatar.jpg',
    });
    const loading = ref(false);
    const modalRef = ref<HTMLElement | null>(null);
    const modalInstance = ref<Modal | null>(null);
    const selectedArticle = ref<Article>({ articleId: 0, title: '', content: '' });
    const newArticleForm = ref({ title: '', content: '' });
    const isAdmin = ref(true); // 是否为管理员

    // 初始化模态框
    const initModal = () => {
      if (modalRef.value) {
        modalInstance.value = new Modal(modalRef.value);
      }
    };

    // 显示/隐藏模态框
    const showModal = () => {
      if (modalInstance.value) {
        modalInstance.value.show();
      }
    };
    const hideModal = () => {
      if (modalInstance.value) {
        modalInstance.value.hide();
      }
    };

    // 获取用户角色
    const fetchUserRole = async (userId: number) => {
      try {
        const response = await axios.get(`http://localhost:8080/api/v1/user-role/user/${userId}`);
        return response.data.roleId;
      } catch (error) {
        console.error('获取用户角色失败:', error);
        return null;
      }
    };

    // 获取当前用户信息
    const fetchCurrentUser = async () => {
      loading.value = true;
      try {
        const response = await axios.get(`http://localhost:8080/api/v1/users/${authStore.user.user_id}`);
        currentUser.value = response.data;
      } catch (error) {
        console.error('获取当前用户失败:', error);
      } finally {
        loading.value = false;
      }
    };

    // 获取用户文章
    const fetchUserArticles = async () => {
      loading.value = true;
      try {
        const response = await axios.get(`http://localhost:8080/api/v1/articles/user/${authStore.user.user_id}`);
        articles.value = response.data;
      } catch (error) {
        console.error('获取文章失败:', error);
      } finally {
        loading.value = false;
      }
    };

    // 添加新文章
    const addArticle = async () => {
      try {
        await axios.post('http://localhost:8080/api/v1/articles', {
          userId: authStore.user.user_id,
          title: newArticleForm.value.title,
          content: newArticleForm.value.content,
        });
        await fetchUserArticles();
        newArticleForm.value = { title: '', content: '' }; // 重置表单
        alert('添加成功');
      } catch (error) {
        console.error('添加文章失败:', error);
        alert('添加文章失败');
      }
    };

    // 打开编辑模态框
    const openEditModal = (article: Article) => {
      selectedArticle.value = { ...article };
      showModal(); // 确保模态框显示
    };

    // 更新文章
    const updateArticle = async () => {
      try {
        await axios.put(`http://localhost:8080/api/v1/articles/${selectedArticle.value.articleId}`, {
          title: selectedArticle.value.title,
          content: selectedArticle.value.content,
        });
        await fetchUserArticles();
        hideModal();
      } catch (error) {
        console.error('更新文章失败:', error);
        alert('更新文章失败');
      }
    };

    // 删除文章
    const deleteArticle = async (articleId: number) => {
      if (!confirm('确定要删除这篇文章吗？')) return;

      try {
        await axios.delete(`http://localhost:8080/api/v1/articles/${articleId}`);
        await fetchUserArticles();
        alert('删除成功');
      } catch (error) {
        console.error('删除文章失败:', error);
        alert('删除文章失败');
      }
    };

    // 导出用户文章
    const exportUserArticles = async () => {
      try {
        const response = await axios.get(`http://localhost:8080/api/v1/articles/export/${authStore.user.user_id}`, {
          responseType: 'blob',
        });

        const url = window.URL.createObjectURL(new Blob([response.data]));
        const link = document.createElement('a');
        link.href = url;
        link.setAttribute('download', 'user_articles.txt');
        document.body.appendChild(link);
        link.click();
        link.remove();
      } catch (error) {
        console.error('导出失败:', error);
        alert('导出失败');
      }
    };

    onMounted(async () => {
      initModal();
      const roleId = await fetchUserRole(authStore.user.user_id); // 获取当前用户角色
      isAdmin.value = roleId === 1; // 判断是否为管理员
      await fetchCurrentUser(); // 获取当前用户信息
      await fetchUserArticles(); // 获取用户文章
    });

    return {
      articles,
      currentUser, // 返回当前用户信息
      loading,
      newArticleForm,
      selectedArticle,
      openEditModal,
      updateArticle,
      addArticle,
      deleteArticle,
      exportUserArticles,
      hideModal,
      isAdmin,
    };
  }
});
</script>

<style scoped>
.avatar {
  width: 40px;
  height: 40px;
  border-radius: 50%;
  object-fit: cover;
}
</style>
