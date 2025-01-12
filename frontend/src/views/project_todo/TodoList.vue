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
            placeholder="搜索待办事项标题"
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
            STYLE="margin-right: 20vmin"
            type="button"
            class="btn btn-light-primary me-auto"
            id="kt_create_new_custom_fields_add"
            @click="downloadData"
          >
            下载
          </button>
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
  <span @click="sort(tableHeader[0])" class="sortable">
    {{ project.id || "--" }}
    <span v-if="tableHeader[0].sortDirection === 'asc'" class="sort-icon">↑</span>
    <span v-if="tableHeader[0].sortDirection === 'desc'" class="sort-icon">↓</span>
  </span>
        </template>

        <template v-slot:title="{ row: project }">
  <span @click="sort(tableHeader[1])" class="sortable">
    {{ project.title || "--" }}
    <span v-if="tableHeader[1].sortDirection === 'asc'" class="sort-icon">↑</span>
    <span v-if="tableHeader[1].sortDirection === 'desc'" class="sort-icon">↓</span>
  </span>
        </template>

        <template v-slot:content="{ row: project }">
  <span @click="sort(tableHeader[2])" class="sortable">
    {{ project.content || "--" }}
    <span v-if="tableHeader[2].sortDirection === 'asc'" class="sort-icon">↑</span>
    <span v-if="tableHeader[2].sortDirection === 'desc'" class="sort-icon">↓</span>
  </span>
        </template>

        <template v-slot:type="{ row: project }">
  <span @click="sort(tableHeader[3])" class="sortable">
    {{ project.type || "--" }}
    <span v-if="tableHeader[3].sortDirection === 'asc'" class="sort-icon">↑</span>
    <span v-if="tableHeader[3].sortDirection === 'desc'" class="sort-icon">↓</span>
  </span>
        </template>

        <template v-slot:limit_Time="{ row: project }">
          {{ formatDate(project.limitTime) }}
        </template>

        <template v-slot:begin_Time="{ row: project }">
          {{ formatDate(project.beginTime) }}
        </template>

        <template v-slot:end_Time="{ row: project }">
          {{ formatDate(project.endTime) }}
        </template>

        <template v-slot:creator="{ row: project }">
          {{ project.creator || "--" }}
        </template>

        <template v-slot:create_Time="{ row: project }">
          {{ formatDate(project.createTime) }}
        </template>

        <template v-slot:status="{ row: source }">
          <span :class="source.status === 'waiting' ? 'badge-warning' : 'badge-success'" class="badge">
           {{ source.status === 'waiting' ? '等待' : '完成' }}
          </span>
        </template>

        <template v-slot:actions="{ row: source }">
          <div class="d-flex">
            <button class="btn btn-sm btn-light btn-active-primary me-2" @click="editSource(source)">
              编辑
            </button>
            <button class="btn btn-sm btn-light btn-active-danger me-2" @click="toggleSourceStatus(source)">
              {{ source.status === 'waiting' ? '完成' : '恢复' }}
            </button>
            <button class="btn btn-sm btn-light btn-active-danger" @click="deleteSource(source)">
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
import { saveAs } from "file-saver";
import {Modal} from "bootstrap";
import axios from "axios";

interface ProjectTodoList {
  id: number;
  parentId: string;
  objectId: string;
  title: string;
  content: string | null;
  type: string | null;
  limitTime: Date | null;
  endTag: number;
  beginTime: Date | null;
  endTime: Date | null;
  status: string;
  creator: string;
  creatorId: string | null;
  createTime: Date | null;
}


// 定义表头接口
interface TableHeader {
  columnName: string
  columnLabel: string
  sortEnabled: boolean
  sortDirection: string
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
        sortDirection: "asc", // 默认为升序
      },
      {
        columnName: "标题",
        columnLabel: "title",
        sortEnabled: true,
        sortDirection: "asc",
      },
      {
        columnName: "内容",
        columnLabel: "content",
        sortEnabled: true,
        sortDirection: "asc",
      },
      {
        columnName: "类型",
        columnLabel: "type",
        sortEnabled: true,
        sortDirection: "asc",
      },
      {
        columnName: "截止时间",
        columnLabel: "limit_Time",
        sortEnabled: true,
        sortDirection: "asc",
      },
      {
        columnName: "开始时间",
        columnLabel: "begin_Time",
        sortEnabled: true,
        sortDirection: "asc",
      },
      {
        columnName: "结束时间",
        columnLabel: "end_Time",
        sortEnabled: true,
        sortDirection: "asc",
      },
      {
        columnName: "状态",
        columnLabel: "status",
        sortEnabled: true,
        sortDirection: "asc",
      },
      {
        columnName: "创建者",
        columnLabel: "creator",
        sortEnabled: true,
        sortDirection: "asc",
      },
      {
        columnName: "创建时间",
        columnLabel: "create_Time",
        sortEnabled: true,
        sortDirection: "asc",
      },
      {
        columnName: "操作",
        columnLabel: "actions",
        sortEnabled: true,
        sortDirection: "asc",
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
      if (!search.value) {
        // 如果搜索框为空，恢复显示所有数据
        loadProjectList();
        return;
      }

      // 过滤出标题、内容、类型、创建者等字段包含搜索关键字的事项
      tableData.value = tableData.value.filter((project) => {
        return (
          project.title?.toLowerCase().includes(search.value.toLowerCase()) || // 标题
          project.content?.toLowerCase().includes(search.value.toLowerCase()) || // 内容
          project.type?.toLowerCase().includes(search.value.toLowerCase()) || // 类型
          project.creator?.toLowerCase().includes(search.value.toLowerCase()) || // 创建者
          project.status?.toLowerCase().includes(search.value.toLowerCase()) // 状态
        );
      });
    };


    // 排序功能
    const sort = (column) => {

      // 处理当前排序状态，反转排序顺序
      const isAsc = column.order === "asc"; // 判断当前排序是升序还是降序

      // 排序逻辑：根据字段名称进行排序
      tableData.value = tableData.value.sort((a, b) => {
        const aValue = a[column.label];
        const bValue = b[column.label];

        if (aValue === bValue) return 0; // 相等不排序
        if (aValue == null) return isAsc ? 1 : -1; // null 值排在最后
        if (bValue == null) return isAsc ? -1 : 1;

        if (typeof aValue === "string" && typeof bValue === "string") {
          // 字符串排序
          return isAsc
            ? aValue.localeCompare(bValue) // 升序
            : bValue.localeCompare(aValue); // 降序
        }

        // 数值排序（数字、日期等）
        return isAsc ? aValue - bValue : bValue - aValue;
      });

      // 切换排序方向
      column.order = isAsc ? "desc" : "asc";
    };

    //下载
    const downloadData = async () => {
      try {
        // 向后端请求文件数据
        const response = await axios.get('/projectTodo/download', {
          responseType: 'blob', // 以 blob 格式接收文件
        });

        // 使用 FileSaver.js 保存文件
        const contentDisposition = response.headers['content-disposition'];
        const filename = contentDisposition
          ? contentDisposition.split('filename=')[1]
          : 'todo_list.zip'; // 默认文件名

        saveAs(response.data, filename); // 使用 FileSaver.js 下载文件
      } catch (error) {
        console.error("下载失败", error);
      }
    };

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
      isLoading,
      downloadData
    }
  }
})
</script>