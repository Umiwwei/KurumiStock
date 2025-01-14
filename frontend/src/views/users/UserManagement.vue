<template>
  <div class="container mt-4">
    <div v-if="!isAdmin" class="alert alert-danger">
<!--      您没有权限访问此页面。-->
<!--    </div>-->
<!--    <div v-else>-->
      <!-- 顶部操作栏 -->
      <div class="d-flex justify-content-between align-items-center mb-4">
        <h2>用户管理</h2>
        <div>
          <button class="btn btn-primary me-2" @click="openAddModal">新增用户</button>
          <button class="btn btn-secondary" @click="exportUsers">导出用户</button>
        </div>
      </div>

      <!-- 用户列表表格 -->
      <div class="table-responsive">
        <table class="table table-striped table-hover">
          <thead>
          <tr>
            <th>ID</th>
            <th>用户名</th>
            <th>昵称</th>
            <th>邮箱</th>
            <th>头像</th>
            <th>操作</th>
          </tr>
          </thead>
          <tbody>
          <tr v-if="loading">
            <td colspan="6" class="text-center">加载中...</td>
          </tr>
          <tr v-else-if="users.length === 0">
            <td colspan="6" class="text-center">暂无用户数据</td>
          </tr>
          <tr v-else v-for="user in users" :key="user.userId">
            <td>{{ user.userId }}</td>
            <td>{{ user.username }}</td>
            <td>{{ user.nickname }}</td>
            <td>{{ user.email }}</td>
            <td>
              <img v-if="user.avatarUrl" :src="user.avatarUrl" alt="avatar" class="avatar" />
              <span v-else>无</span>
            </td>
            <td>
              <button class="btn btn-sm btn-primary me-2" @click="openEditModal(user)">编辑</button>
              <button class="btn btn-sm btn-danger" @click="deleteUser(user.userId)">删除</button>
            </td>
          </tr>
          </tbody>
        </table>
      </div>

      <!-- 用户编辑模态框 -->
      <div class="modal fade" ref="modalRef" tabindex="-1" aria-hidden="true">
        <div class="modal-dialog">
          <div class="modal-content">
            <div class="modal-header">
              <h5 class="modal-title">{{ formData.userId ? '编辑用户' : '新增用户' }}</h5>
              <button type="button" class="btn-close" @click="hideModal" aria-label="Close"></button>
            </div>
            <div class="modal-body">
              <form @submit.prevent="handleSubmit">
                <div class="mb-3">
                  <label for="username" class="form-label">用户名</label>
                  <input
                      type="text"
                      class="form-control"
                      id="username"
                      v-model="formData.username"
                      required
                  >
                </div>
                <div class="mb-3">
                  <label for="email" class="form-label">邮箱</label>
                  <input
                      type="email"
                      class="form-control"
                      id="email"
                      v-model="formData.email"
                      required
                  >
                </div>
                <div class="mb-3">
                  <label for="password" class="form-label">密码</label>
                  <input
                      type="password"
                      class="form-control"
                      id="password"
                      v-model="formData.password"
                      :required="!formData.userId"
                      :placeholder="formData.userId ? '不修改请留空' : ''"
                  >
                </div>
                <div class="mb-3">
                  <label for="nickname" class="form-label">昵称</label>
                  <input
                      type="text"
                      class="form-control"
                      id="nickname"
                      v-model="formData.nickname"
                  >
                </div>
                <div class="mb-3">
                  <label for="avatarUrl" class="form-label">头像URL</label>
                  <input
                      type="url"
                      class="form-control"
                      id="avatarUrl"
                      v-model="formData.avatarUrl"
                  >
                </div>
              </form>
            </div>
            <div class="modal-footer">
              <button type="button" class="btn btn-secondary" @click="hideModal">取消</button>
              <button type="button" class="btn btn-primary" @click="handleSubmit">保存</button>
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

interface User {
  userId: number;
  username: string;
  email: string;
  password: string;
  nickname: string;
  avatarUrl: string;
}

export default defineComponent({
  name: 'UserManagement',
  setup() {
    const authStore = useAuthStore();
    const users = ref<User[]>([]);
    const loading = ref(false);
    const modalRef = ref<HTMLElement | null>(null);
    const modalInstance = ref<Modal | null>(null);
    const formData = ref<User>({
      userId: 17,
      username: '',
      email: '',
      password: '',
      nickname: '',
      avatarUrl: ''
    });
    const isAdmin = ref(true); // 是否为管理员

    // 初始化模态框
    const initModal = () => {
      if (modalRef.value) {
        modalInstance.value = new Modal(modalRef.value);
      }
    };

    // 显示/隐藏模态框
    const showModal = () => modalInstance.value?.show();
    const hideModal = () => modalInstance.value?.hide();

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

    // 获取所有用户
    const fetchUsers = async () => {
      loading.value = true;
      try {
        const response = await axios.get('http://localhost:8080/api/v1/user-management');
        users.value = response.data;
      } catch (error) {
        console.error('获取用户列表失败:', error);
      } finally {
        loading.value = false;
      }
    };

    // 打开新增用户模态框
    const openAddModal = () => {
      formData.value = {
        userId: 17,
        username: '',
        email: '',
        password: '',
        nickname: '',
        avatarUrl: ''
      };
      showModal();
    };

    // 打开编辑用户模态框
    const openEditModal = (user: User) => {
      formData.value = { ...user };
      showModal();
    };

    // 保存用户（新增或更新）
    const handleSubmit = async () => {
      try {
        if (formData.value.userId) {
          await axios.put(`http://localhost:8080/api/v1/user-management/${formData.value.userId}`, formData.value);
        } else {
          await axios.post('http://localhost:8080/api/v1/user-management', formData.value);
        }
        await fetchUsers();
        hideModal();
        alert('保存成功');
      } catch (error) {
        console.error('保存用户失败:', error);
        alert('保存用户失败');
      }
    };

    // 删除用户
    const deleteUser = async (userId: number) => {
      if (!confirm('确定要删除这个用户吗？')) return;

      try {
        await axios.delete(`http://localhost:8080/api/v1/user-management/${userId}`);
        await fetchUsers();
        alert('删除成功');
      } catch (error) {
        console.error('删除用户失败:', error);
        alert('删除用户失败');
      }
    };

    // 导出用户
    const exportUsers = async () => {
      try {
        const response = await axios.get('http://localhost:8080/api/v1/user-management/export');
        const blob = new Blob([response.data], { type: 'text/plain' });
        const url = window.URL.createObjectURL(blob);
        const link = document.createElement('a');
        link.href = url;
        link.download = 'users.txt';
        link.click();
        window.URL.revokeObjectURL(url);
      } catch (error) {
        console.error('导出用户失败:', error);
        alert('导出用户失败');
      }
    };

    onMounted(async () => {
      initModal();
      const roleId = await fetchUserRole(authStore.user.user_id); // 获取当前用户角色
      isAdmin.value = roleId === 1; // 判断是否为管理员
      if (isAdmin.value) {
        await fetchUsers(); // 只有管理员才能获取用户列表
      }
    });

    return {
      users,
      loading,
      modalRef,
      formData,
      deleteUser,
      exportUsers,
      openAddModal,
      openEditModal,
      handleSubmit,
      hideModal,
      isAdmin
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
