<template>
  <div class="container mt-4">
    <!-- 顶部标题和添加表单 -->
    <div class="mb-4">
      <h2 class="mb-3">权限管理</h2>

      <!-- 添加新的表单部分 -->
      <div class="card mb-4">
        <div class="card-body">
          <h5 class="card-title mb-3">添加用户权限</h5>
          <form @submit.prevent="addUserPermission" class="row g-3 align-items-end">
            <div class="col-md-4">
              <label class="form-label">用户ID</label>
              <input
                  type="number"
                  class="form-control"
                  v-model="newPermissionForm.userId"
                  required
                  placeholder="请输入用户ID"
              >
            </div>
            <div class="col-md-4">
              <label class="form-label">权限</label>
              <select class="form-select" v-model="newPermissionForm.roleId">
                <option
                    v-for="option in permissionOptions"
                    :key="option.value"
                    :value="option.value"
                >
                  {{ option.label }}
                </option>
              </select>
            </div>
            <div class="col-md-4">
              <button type="submit" class="btn btn-primary">添加权限</button>
            </div>
          </form>
        </div>
      </div>
    </div>

    <!-- 用户权限列表 -->
    <div class="card">
      <div class="card-body">
        <div class="d-flex justify-content-between align-items-center mb-3">
          <h5 class="card-title mb-0">用户权限列表</h5>
          <button
              class="btn btn-success"
              @click="exportUserPermissions"
              :disabled="loading || userPermissions.length === 0"
          >
            <i class="bi bi-download me-1"></i> 导出权限表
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
            <th>当前权限</th>
            <th>操作</th>
          </tr>
          </thead>
          <tbody>
          <tr v-if="userPermissions.length === 0">
            <td colspan="3" class="text-center">暂无用户权限数据</td>
          </tr>
          <tr v-else v-for="permission in userPermissions" :key="permission.userId">
            <td>{{ permission.userId }}</td>
            <td>{{ permission.roleId === 1 ? '管理员' : '普通用户' }}</td>
            <td>
              <button
                  class="btn btn-sm btn-primary me-2"
                  @click="openEditModal(permission)"
              >
                修改权限
              </button>
              <button
                  class="btn btn-sm btn-danger"
                  @click="deleteUserPermission(permission.userId)"
              >
                删除
              </button>
            </td>
          </tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- 编辑权限的模态框 -->
    <div class="modal fade" id="editPermissionModal" tabindex="-1">
      <div class="modal-dialog">
        <div class="modal-content">
          <div class="modal-header">
            <h5 class="modal-title">修改用户权限</h5>
            <button type="button" class="btn-close" data-bs-dismiss="modal"></button>
          </div>
          <div class="modal-body">
            <div class="mb-3">
              <label class="form-label">用户ID</label>
              <input type="text" class="form-control" :value="selectedPermission?.userId" disabled>
            </div>
            <div class="mb-3">
              <label class="form-label">权限</label>
              <select class="form-select" v-model="selectedPermission.roleId">
                <option
                    v-for="option in permissionOptions"
                    :key="option.value"
                    :value="option.value"
                >
                  {{ option.label }}
                </option>
              </select>
            </div>
          </div>
          <div class="modal-footer">
            <button type="button" class="btn btn-secondary" data-bs-dismiss="modal">取消</button>
            <button type="button" class="btn btn-primary" @click="updatePermission">保存</button>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script lang="ts">
import { defineComponent, ref, onMounted } from 'vue'
import axios from 'axios'
import { Modal } from 'bootstrap'

export default defineComponent({
  name: 'PermissionManagement',
  setup() {
    const userPermissions = ref([])
    const loading = ref(false)
    const selectedPermission = ref({ userId: null, roleId: 0 })
    let editModal: any = null

    // 权限选项
    const permissionOptions = [
      { value: 0, label: '普通用户' },
      { value: 1, label: '管理员' }
    ]

    // 新的表单数据
    const newPermissionForm = ref({
      userId: '',
      roleId: 0
    })

    // 获取所有用户权限
    const fetchUserPermissions = async () => {
      loading.value = true
      try {
        const response = await axios.get('http://localhost:8080/api/v1/user-role/all')
        userPermissions.value = response.data
      } catch (error) {
        console.error('获取用户权限列表失败:', error)
        alert('获取用户权限列表失败')
      } finally {
        loading.value = false
      }
    }

    // 打开编辑模态框
    const openEditModal = (permission: any) => {
      selectedPermission.value = { ...permission }
      editModal?.show()
    }

    // 更新权限
    const updatePermission = async () => {
      try {
        await axios.post(`http://localhost:8080/api/v1/user-role/update`, null, {
          params: {
            userId: selectedPermission.value.userId,
            roleId: selectedPermission.value.roleId
          }
        })
        await fetchUserPermissions()
        editModal?.hide()
      } catch (error) {
        console.error('更新权限失败:', error)
        alert('更新权限失败')
      }
    }

    // 添加新用户权限
    const addUserPermission = async () => {
      try {
        await axios.post('http://localhost:8080/api/v1/user-role/add', null, {
          params: {
            userId: newPermissionForm.value.userId,
            roleId: newPermissionForm.value.roleId
          }
        })
        await fetchUserPermissions()
        newPermissionForm.value = { userId: '', roleId: 0 } // 重置表单
        alert('添加成功')
      } catch (error: any) {
        console.error('添加权限失败:', error)
        alert(error.response?.data || '添加权限失败')
      }
    }

    // 删除用户权限
    const deleteUserPermission = async (userId: number) => {
      if (!confirm('确定要删除这个用户的权限吗？')) {
        return
      }
      try {
        await axios.delete(`http://localhost:8080/api/v1/user-role/delete/${userId}`)
        await fetchUserPermissions()
        alert('删除成功')
      } catch (error) {
        console.error('删除权限失败:', error)
        alert('删除权限失败')
      }
    }

    // 导出用户权限列表
    const exportUserPermissions = async () => {
      try {
        const response = await fetch('http://localhost:8080/api/v1/user-role/export', {
          method: 'GET',
        });

        if (!response.ok) throw new Error('导出失败');

        // 获取文件内容
        const text = await response.text();

        // 创建 blob 并下载
        const blob = new Blob([text], { type: 'text/plain;charset=utf-8' });
        const url = window.URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = 'user_permissions.txt';
        document.body.appendChild(a);
        a.click();
        window.URL.revokeObjectURL(url);
        document.body.removeChild(a);
      } catch (error) {
        console.error('导出失败:', error);
        alert('导出失败');
      }
    };

    onMounted(() => {
      editModal = new Modal(document.getElementById('editPermissionModal'))
      fetchUserPermissions()
    })

    return {
      userPermissions,
      loading,
      selectedPermission,
      permissionOptions,
      newPermissionForm,
      openEditModal,
      updatePermission,
      addUserPermission,
      deleteUserPermission,
      exportUserPermissions
    }
  }
})
</script>