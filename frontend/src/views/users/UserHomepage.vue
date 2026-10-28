<template>
  <div class="container mt-4">
    <h2 class="mb-6">用户主页</h2>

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
        <h5 class="card-title">我的日记</h5>
        <table class="table">
          <thead>
          <tr>
            <th>日记ID</th>
            <th>标题</th>
            <th>操作</th>
          </tr>
          </thead>
          <tbody>
          <tr v-for="article in articles" :key="article.articleId">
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
              <button
                  class="btn btn-sm btn-secondary"
                  @click="exportArticle(article)"
              >
                导出
              </button>
            </td>
          </tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- 编辑文章的模态框 -->
    <div v-if="showEditModal" class="modal">
      <div class="modal-content">
        <span class="close" @click="showEditModal = false">&times;</span>
        <h2>修改文章</h2>
        <form @submit.prevent="updateArticle">
          <div class="mb-3">
            <label class="form-label">标题</label>
            <input
                type="text"
                class="form-control"
                v-model="selectedArticle.title"
                required
            />
          </div>
          <div class="mb-3">
            <label class="form-label">内容</label>
            <textarea
                class="form-control"
                v-model="selectedArticle.content"
                required
                rows="5"
            ></textarea>
          </div>
          <button type="submit" class="btn btn-primary">保存</button>
        </form>
      </div>
    </div>
  </div>
</template>

<script lang="ts">
import { defineComponent, ref, onMounted } from 'vue';
import axios from 'axios';
import JwtService from '@/core/services/JwtService';

export default defineComponent({
  name: 'ArticleManagement',
  setup() {
    const articles = ref([]);
    const newArticleForm = ref({ title: '', content: '' });
    const showEditModal = ref(false);
    const selectedArticle = ref({ articleId: 0, title: '', content: '' });

    const fetchUserArticles = async () => {
      try {
        const response = await axios.get(`/api/v1/articles/user/${JwtService.getUserId()}`);
        articles.value = response.data;
      } catch (error) {
        console.error('获取文章失败:', error);
      }
    };

    const addArticle = async () => {
      try {
        await axios.post('http://localhost:8080/api/v1/articles', {
          title: newArticleForm.value.title,
          content: newArticleForm.value.content,
        });
        await fetchUserArticles();
        newArticleForm.value = { title: '', content: '' };
      } catch (error) {
        console.error('添加文章失败:', error);
      }
    };

    const openEditModal = (article) => {
      selectedArticle.value = { ...article };
      showEditModal.value = true;
    };

    const updateArticle = async () => {
      try {
        await axios.put(`http://localhost:8080/api/v1/articles/${selectedArticle.value.articleId}`, {
          title: selectedArticle.value.title,
          content: selectedArticle.value.content,
        });
        await fetchUserArticles();
        showEditModal.value = false;
      } catch (error) {
        console.error('更新文章失败:', error);
      }
    };

    const deleteArticle = async (articleId) => {
      if (!confirm('确定要删除这篇文章吗？')) return;
      try {
        await axios.delete(`http://localhost:8080/api/v1/articles/${articleId}`);
        await fetchUserArticles();
      } catch (error) {
        console.error('删除文章失败:', error);
      }
    };

    const exportArticle = (article) => {
      const blob = new Blob([`标题: ${article.title}\n内容: ${article.content}`], { type: 'text/plain' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `${article.title}.txt`;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      URL.revokeObjectURL(url);
    };

    onMounted(fetchUserArticles);

    return {
      articles,
      newArticleForm,
      showEditModal,
      selectedArticle,
      addArticle,
      openEditModal,
      updateArticle,
      deleteArticle,
      exportArticle,
    };
  }
});
</script>

<style scoped>
.modal {
  display: flex;
  justify-content: center;
  align-items: center;
  position: fixed;
  top: 0;
  left: 0;
  right: 0;
  bottom: 0;
  background: rgba(0, 0, 0, 0.5);
  z-index: 1050;
}

.modal-content {
  background: white;
  padding: 20px;
  border-radius: 5px;
  width: 400px;
  max-width: 90%;
}

.close {
  color: #aaa;
  float: right;
  font-size: 28px;
  font-weight: bold;
  cursor: pointer;
  border: none;
  background: none;
  padding: 0;
}

.close:hover,
.close:focus {
  color: black;
  text-decoration: none;
}
</style>


