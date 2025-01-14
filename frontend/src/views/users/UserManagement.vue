<template>
  <div class="container mt-4">
    <h2 class="mb-6">用户管理</h2>

    <div class="card mb-4">
      <div class="card-body">
        <form @submit.prevent="addUser" class="row g-3">
          <h5 class="mb-3">添加用户</h5>
          <div class="col-md-4">
            <label class="form-label">用户名</label>
            <input type="text" class="form-control" v-model="newUser.username" required />
          </div>
          <div class="col-md-4">
            <label class="form-label">邮箱</label>
            <input type="email" class="form-control" v-model="newUser.email" required />
          </div>
          <div class="col-md-4">
            <label class="form-label">密码</label>
            <input type="password" class="form-control" v-model="newUser.password" required />
          </div>
          <div class="col-md-4">
            <label class="form-label">昵称</label>
            <input type="text" class="form-control" v-model="newUser.nickname" required />
          </div>
          <div class="col-md-4">
            <label class="form-label">头像链接</label>
            <input type="text" class="form-control" v-model="newUser.avatarUrl" />
          </div>
          <div class="col-md-4">
            <button type="submit" class="btn btn-primary">添加用户</button>
          </div>
        </form>
      </div>
    </div>

    <div class="card">
      <div class="card-body">
        <div class="d-flex justify-content-between align-items-center mb-3">
          <h5 class="card-title mb-0">用户列表</h5>
          <button class="btn btn-success" @click="exportUsers" :disabled="loading || users.length === 0">
            导出用户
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
            <th>用户ID</th>
            <th>用户名</th>
            <th>邮箱</th>
            <th>昵称</th>
            <th>操作</th>
          </tr>
          </thead>
          <tbody>
          <tr v-if="users.length === 0">
            <td colspan="5" class="text-center">暂无用户数据</td>
          </tr>
          <tr v-else v-for="user in users" :key="user.userId">
            <td>{{ user.userId }}</td>
            <td>{{ user.username }}</td>
            <td>{{ user.email }}</td>
            <td>{{ user.nickname }}</td>
            <td>
              <button class="btn btn-sm btn-primary me-2" @click="openEditModal(user)">修改</button>
              <button class="btn btn-sm btn-danger" @click="deleteUser(user.userId)">删除</button>
            </td>
          </tr>
          </tbody>
        </table>
      </div>
    </div>

    <div class="modal fade" ref="modalRef" tabindex="-1" aria-hidden="true">
      <div class="modal-dialog">
        <div class="modal-content">
          <div class="modal-header">
            <h5 class="modal-title">修改用户</h5>
            <button type="button" class="btn-close" @click="hideModal" aria-label="Close"></button>
          </div>
          <div class="modal-body">
            <div class="mb-3">
              <label class="form-label">用户名</label>
              <input type="text" class="form-control" v-model="selectedUser.username" />
            </div>
            <div class="mb-3">
              <label class="form-label">邮箱</label>
              <input type="email" class="form-control" v-model="selectedUser.email" />
            </div>
            <div class="mb-3">
              <label class="form-label">密码</label>
              <input type="password" class="form-control" v-model="selectedUser.password" />
            </div>
            <div class="mb-3">
              <label class="form-label">昵称</label>
              <input type="text" class="form-control" v-model="selectedUser.nickname" />
            </div>
            <div class="mb-3">
              <label class="form-label">头像链接</label>
              <input type="text" class="form-control" v-model="selectedUser.avatarUrl" />
            </div>
          </div>
          <div class="modal-footer">
            <button type="button" class="btn btn-secondary" @click="hideModal">取消</button>
            <button type="button" class="btn btn-primary" @click="updateUser">保存</button>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script lang="ts">
import { defineComponent, ref, onMounted } from 'vue';
import { Modal } from 'bootstrap';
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
    const users = ref<User[]>([]);
    const loading = ref(false);
    const modalRef = ref<HTMLElement | null>(null);
    const modalInstance = ref<Modal | null>(null);
    const selectedUser = ref<User>({ userId: 0, username: '', email: '', password: '', nickname: '', avatarUrl: '' });
    const newUser = ref<User>({ userId: 0, username: '', email: '', password: '', nickname: '', avatarUrl: '' });

    const initModal = () => {
      if (modalRef.value) {
        modalInstance.value = new Modal(modalRef.value);
      }
    };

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

    const fetchUsers = async () => {
      loading.value = true;
      try {
        const response = await axios.get('http://localhost:8080/api/v1/user-management');
        users.value = response.data;
      } catch (error) {
        console.error('获取用户失败:', error);
      } finally {
        loading.value = false;
      }
    };

    const addUser = async () => {
      try {
        const response = await axios.post('http://localhost:8080/api/v1/user-management', newUser.value);
        users.value.push(response.data); // 添加新用户到列表
        newUser.value = { userId: 0, username: '', email: '', password: '', nickname: '', avatarUrl: '' }; // 重置表单
        alert('添加成功');
      } catch (error) {
        console.error('添加用户失败:', error);
        alert('添加用户失败');
      }
    };

    const openEditModal = (user: User) => {
      selectedUser.value = { ...user }; // 复制用户信息到 selectedUser
      showModal(); // 显示模态框
    };

    const updateUser = async () => {
      try {
        await axios.put(`http://localhost:8080/api/v1/user-management/${selectedUser.value.userId}`, selectedUser.value);

        // 更新本地用户列表
        const index = users.value.findIndex(user => user.userId === selectedUser.value.userId);
        if (index !== -1) {
          users.value[index] = { ...selectedUser.value }; // 更新用户信息
        }

        hideModal(); // 隐藏模态框
        alert('更新成功');
      } catch (error) {
        console.error('更新用户失败:', error);
        alert('更新用户失败');
      }
    };

    const deleteUser = async (userId: number) => {
      if (!confirm('确定要删除该用户吗？')) return;

      try {
        await axios.delete(`http://localhost:8080/api/v1/user-management/${userId}`);
        users.value = users.value.filter(user => user.userId !== userId); // 从列表中移除
        alert('删除成功');
      } catch (error) {
        console.error('删除用户失败:', error);
        alert('删除用户失败');
      }
    };

    const exportUsers = async () => {
      try {
        const response = await axios.get('http://localhost:8080/api/v1/user-management/export', { responseType: 'blob' });
        const url = window.URL.createObjectURL(new Blob([response.data]));
        const link = document.createElement('a');
        link.href = url;
        link.setAttribute('download', 'users.txt');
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
      await fetchUsers(); // 获取用户列表
    });

    return {
      users,
      loading,
      newUser,
      selectedUser,
      addUser,
      openEditModal,
      updateUser,
      deleteUser,
      exportUsers,
      hideModal,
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
