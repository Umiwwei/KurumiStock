<template>
  <div class="card">
    <div class="card-header border-0 pt-6">
      <div class="card-title">
        <div class="d-flex align-items-center position-relative my-1">
          <KTIcon icon-name="magnifier" icon-class="fs-1 position-absolute ms-6" />
          <input
            type="text"
            v-model="search"
            @input="searchItems"
            class="form-control form-control-solid w-250px ps-15"
            placeholder="搜索待办事项"
          />
        </div>
      </div>

      <div v-if="isLoading" class="loader-wrapper">
        <span class="loader"></span>
        <span class="loading-text">Loading...</span>
      </div>

      <div class="card-toolbar">
        <div class="d-flex justify-content-end">
          <button
            type="button"
            class="btn btn-primary"
            @click="showAddProjectModal"
          >
            <KTIcon icon-name="plus" icon-class="fs-2" />
            添加待办事项
          </button>
        </div>
      </div>
    </div>
    <div class="card-body pt-0">
      <Datatable
        @on-sort="sort"
        :data="tableData"
        :header="tableHeader"
      >
        <template v-slot:id="{ row: project }">
          {{ project.id ||"--"}}
        </template>
        <template v-slot:title="{ row: project }">
          {{ project.title ||"--" }}
        </template>
        <template v-slot:content="{ row: project }">
          {{ project.content ||"--"}}
        </template>
        <template v-slot:type="{ row: project }">
          {{ project.type ||"--"}}
        </template>
        <template v-slot:limit_Time="{row:project}">
          {{ formatDate(project.limit_Time) }}
        </template>
        <template v-slot:begin_Time="{row:project}">
          {{ formatDate(project.begin_Time) }}
        </template>
        <template v-slot:end_Time="{row:project}">
          {{ formatDate(project.end_Time) }}
        </template>
        <template v-slot:creator="{row:project}">
          {{ project.creator||"--"}}
        </template>
        <template v-slot:create_Time="{row:project}">
          {{ formatDate(project.create_Time) }}
        </template>
        <template v-slot:status="{ row: source }">
    <span :class="source.status === 'waiting' ? 'badge-warning' : 'badge-success'" class="badge">
      {{ source.status === 'waiting' ? '等待' : '完成' }}
    </span>
        </template>
        <template v-slot:actions="{ row: source }">
          <div class="d-flex">
            <button
              class="btn btn-sm btn-light btn-active-primary me-2"
              @click="editSource(source)"
            >
              编辑
            </button>
            <button
              class="btn btn-sm btn-light btn-active-danger me-2"
              @click="toggleSourceStatus(source)"
            >
              {{ source.status === 'waiting' ? '完成' : '恢复' }}
            </button>
            <button
              class="btn btn-sm btn-light btn-active-danger"
              @click="deleteSource(source)"
            >
              删除
            </button>
          </div>
        </template>
      </Datatable>

    </div>
  </div>

  <!-- 添加/编辑RSS源模态框 -->
  <addTodoModal
    ref="sourceModal"
    @save="saveProject"
  />
  <!-- 确认删除的模态框 -->
  <div
    class="modal fade"
    id="deleteConfirmModal"
    tabindex="-1"
    aria-hidden="true"
  >
    <div class="modal-dialog">
      <div class="modal-content">
        <div class="modal-header">
          <h5 class="modal-title">确认删除</h5>
          <button
            type="button"
            class="btn-close"
            data-bs-dismiss="modal"
            aria-label="Close"
          ></button>
        </div>
        <div class="modal-body">
          确定要删除事项 "{{ projectToDelete?.title }}" 吗？
        </div>
        <div class="modal-footer">
          <button
            type="button"
            class="btn btn-secondary"
            data-bs-dismiss="modal"
          >
            取消
          </button>
          <button
            type="button"
            class="btn btn-danger"
            @click="confirmDelete"
          >
            删除
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<script lang="ts">
import { defineComponent, ref, onMounted } from 'vue'
import Datatable from "@/components/kt-datatable/KTDataTable.vue"
import addTodoModal from './TodoModel.vue'
import ApiService from '@/core/services/ApiService'
import {Modal} from "bootstrap";
import axios from "axios";

interface ProjectTodoList {
  id: number;
  parent_Id: string;
  object_Id: string;
  title: string;
  content: string | null;
  type: string | null;
  limit_Time: Date | null;
  end_Tag: number;
  begin_Time: Date | null;
  end_Time: Date | null;
  status: string;
  creator: string;
  creator_Id: string | null;
  create_Time: Date | null;
}


// 定义表头接口
interface TableHeader {
  columnName: string
  columnLabel: string
  sortEnabled: boolean
}

export default defineComponent({
  name: 'RssSourcesListing',
  components: {
    Datatable,
    addTodoModal
  },
  setup() {

    // 格式化日期为 'yyyy-MM-dd'
    const formatDate = (dateStr,emptySymbol: string = "--") => {
      if (!dateStr) return emptySymbol;
      const date = new Date(dateStr);
      return date.toLocaleDateString('en-CA');  // 使用 'en-CA' 格式输出 yyyy-MM-dd
    };
    // 响应式数据
    const isLoading = ref(false);
    const tableData = ref<ProjectTodoList[]>([])
    const search = ref<string>('')
    const projectModal = ref<InstanceType<typeof addTodoModal> | null>(null)

    // 表头配置
    const tableHeader = ref<TableHeader[]>([
      {
        columnName: "ID",
        columnLabel: "id",
        sortEnabled: true,
      },
      {
        columnName: "标题",
        columnLabel: "title",
        sortEnabled: true,
      },
      {
        columnName: "内容",
        columnLabel: "content",
        sortEnabled: true,
      },
      {
        columnName: "类型",
        columnLabel: "type",
        sortEnabled: true,
      },
      {
        columnName: "截止时间",
        columnLabel: "limit_Time",
        sortEnabled: true,
      },
      {
        columnName: "开始时间",
        columnLabel: "begin_Time",
        sortEnabled: true,
      },
      {
        columnName: "结束时间",
        columnLabel: "end_Time",
        sortEnabled: true,
      },
      {
        columnName: "状态",
        columnLabel: "status",
        sortEnabled: true,
      },
      {
        columnName: "创建者",
        columnLabel: "creator",
        sortEnabled: true,
      },
      {
        columnName: "创建时间",
        columnLabel: "create_Time",
        sortEnabled: true,
      },
      {
        columnName: "操作",
        columnLabel: "actions",
        sortEnabled: true,
      },
    ])


    // 加载事项列表
    const loadProjectList = async () => {
      try {
        isLoading.value = true; // 开始加载
        const response = await axios.get('/projectTodo/query')
        tableData.value = response.data
        console.log(tableData.value)
      } catch (error) {
        console.error('加载列表失败', error)
      }finally {
        isLoading.value = false; // 加载结束
      }
    }

    // 显示添加代办事项模态框
    const showAddProjectModal = () => {
      projectModal.value?.show()
    }

    // 编辑代办事项
    const editSource = (source: ProjectTodoList) => {
      projectModal.value?.show(source)
    }

    // 保存事项
    const saveProject = async (project: ProjectTodoList) => {
      try {
        isLoading.value = true; // 开始加载
        if (project.id) {
          // 更新
          await axios.put(`/projectTodo/update`, project)
          console.info('事项更新成功')
        } else {
          // 创建
          await axios.put('/projectTodo/update', project)
          console.info('事项添加成功')
        }
        // 重新加载列表
        await loadProjectList()
      } catch (error) {
        console.error('保存事项失败', error)
      }finally {
        isLoading.value = false; // 加载结束
      }
    }

    // 切换事项状态
    const toggleSourceStatus = async (project: ProjectTodoList) => {
      try {
        isLoading.value = true; // 开始加载
        // 切换状态
        const updatedSource = { ...project, status: project.status === 'finished' ? 'waiting' : 'finished' }
        await axios.put(`/projectTodo/update`, updatedSource)
        // 更新本地数据
        const index = tableData.value.findIndex(s => s.id === project.id)
        if (index !== -1) {
          tableData.value[index].status = updatedSource.status
        }
      } catch (error) {
        console.error('切换状态失败', error)
      }finally {
        isLoading.value = false; // 加载结束
      }
    }

    // 要删除的事项
    const projectToDelete = ref<ProjectTodoList | null>(null)

    // 删除事项
    const deleteSource = (project: ProjectTodoList) => {
      projectToDelete.value = project
      // 使用Bootstrap Modal
      const deleteModal = new Modal(document.getElementById('deleteConfirmModal')!)
      deleteModal.show()
    }

    // 确认删除
    const confirmDelete = async () => {
      if (!projectToDelete.value) return

      try {
        isLoading.value = true; // 开始加载
        // 调用删除接口
        await axios.delete(`/projectTodo/delete/${projectToDelete.value.id}`)

        // 从本地数据中移除
        tableData.value = tableData.value.filter(
          project => project.id !== projectToDelete.value?.id
        )

        console.info('事项删除成功')

        // 关闭模态框
        const deleteModal = Modal.getInstance(document.getElementById('deleteConfirmModal')!)
        deleteModal?.hide()

        // 重置要删除的源
        projectToDelete.value = null
      } catch (error) {
        console.error('删除事项失败', error)
      }finally {
        isLoading.value = false; // 加载结束
      }
    }

    // 搜索功能
    const searchItems = () => {
      // TODO: 实现搜索逻辑
    }

    // 排序功能
    const sort = () => {
      // TODO: 实现排序逻辑
    }

    // 组件挂载时加载数据
    onMounted(() => {
      loadProjectList()
    })

    return {
      tableData,
      tableHeader,
      search,
      sourceModal: projectModal,
      showAddProjectModal,
      editSource,
      saveProject,
      toggleSourceStatus,
      projectToDelete,
      deleteSource,
      confirmDelete,
      searchItems,
      sort,
      formatDate,
      isLoading
    }
  }
})
</script>
