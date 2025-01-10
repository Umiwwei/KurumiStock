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
              placeholder="搜索RSS源"
          />
        </div>
      </div>
      <div class="card-toolbar">
        <div class="d-flex justify-content-end">
          <button
              type="button"
              class="btn btn-primary"
              @click="showAddSourceModal"
          >
            <KTIcon icon-name="plus" icon-class="fs-2" />
            添加RSS源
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
        <template v-slot:name="{ row: source }">
          {{ source.name }}
        </template>
        <template v-slot:url="{ row: source }">
          <a :href="source.url" target="_blank">{{ source.url }}</a>
        </template>
        <template v-slot:category="{ row: source }">
          {{ source.category }}
        </template>
        <template v-slot:isActive="{ row: source }">
          <span :class="source.isActive ? 'badge-success' : 'badge-danger'" class="badge">
            {{ source.isActive ? '启用' : '禁用' }}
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
              {{ source.isActive ? '禁用' : '启用' }}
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
  <RssSourceModal
      ref="sourceModal"
      @save="saveSource"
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
          确定要删除RSS源 "{{ sourceToDelete?.name }}" 吗？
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
import RssSourceModal from './RssSourceModal.vue'
import ApiService from '@/core/services/ApiService'
import {Modal} from "bootstrap";

// 定义 RssSource 接口
interface RssSource {
  sourceId?: number
  name: string
  url: string
  category?: string
  isActive: boolean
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
    RssSourceModal
  },
  setup() {

    // 响应式数据
    const tableData = ref<RssSource[]>([])
    const search = ref<string>('')
    const sourceModal = ref<InstanceType<typeof RssSourceModal> | null>(null)

    // 表头配置
    const tableHeader = ref<TableHeader[]>([
      {
        columnName: "名称",
        columnLabel: "name",
        sortEnabled: true,
      },
      {
        columnName: "URL",
        columnLabel: "url",
        sortEnabled: true,
      },
      {
        columnName: "分类",
        columnLabel: "category",
        sortEnabled: true,
      },
      {
        columnName: "状态",
        columnLabel: "isActive",
        sortEnabled: true,
      },
      {
        columnName: "操作",
        columnLabel: "actions",
        sortEnabled: false,
      }
    ])

    // 加载RSS源列表
    const loadRssSources = async () => {
      try {
        const response = await ApiService.query('/rss/sources',{})
        tableData.value = response.data
      } catch (error) {
        console.error('加载RSS源失败', error)
      }
    }

    // 显示添加RSS源模态框
    const showAddSourceModal = () => {
      sourceModal.value?.show()
    }

    // 编辑RSS源
    const editSource = (source: RssSource) => {
      sourceModal.value?.show(source)
    }

    // 保存RSS源
    const saveSource = async (source: RssSource) => {
      try {
        if (source.sourceId) {
          // 更新
          await ApiService.put(`/rss/source/${source.sourceId}`, source)
          console.info('RSS源更新成功')
        } else {
          // 创建
          await ApiService.post('/rss/source', source)
          console.info('RSS源添加成功')
        }
        // 重新加载列表
        await loadRssSources()
      } catch (error) {
        console.error('保存RSS源失败', error)
      }
    }

    // 切换RSS源状态
    const toggleSourceStatus = async (source: RssSource) => {
      try {
        // 切换状态
        const updatedSource = { ...source, isActive: !source.isActive }
        await ApiService.put(`/rss/source/${source.sourceId}`, updatedSource)
        console.info(`RSS源已${updatedSource.isActive ? '启用' : '禁用'}`)

        // 更新本地数据
        const index = tableData.value.findIndex(s => s.sourceId === source.sourceId)
        if (index !== -1) {
          tableData.value[index].isActive = updatedSource.isActive
        }
      } catch (error) {
        console.error('切换RSS源状态失败', error)
      }
    }

    // 要删除的RSS源
    const sourceToDelete = ref<RssSource | null>(null)

    // 删除RSS源
    const deleteSource = (source: RssSource) => {
      sourceToDelete.value = source
      // 使用Bootstrap Modal
      const deleteModal = new Modal(document.getElementById('deleteConfirmModal')!)
      deleteModal.show()
    }

    // 确认删除
    const confirmDelete = async () => {
      if (!sourceToDelete.value) return

      try {
        // 调用删除接口
        await ApiService.delete(`/rss/source/${sourceToDelete.value.sourceId}`)

        // 从本地数据中移除
        tableData.value = tableData.value.filter(
            source => source.sourceId !== sourceToDelete.value?.sourceId
        )

        console.info('RSS源删除成功')

        // 关闭模态框
        const deleteModal = Modal.getInstance(document.getElementById('deleteConfirmModal')!)
        deleteModal?.hide()

        // 重置要删除的源
        sourceToDelete.value = null
      } catch (error) {
        console.error('删除RSS源失败', error)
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
      loadRssSources()
    })

    return {
      tableData,
      tableHeader,
      search,
      sourceModal,
      showAddSourceModal,
      editSource,
      saveSource,
      toggleSourceStatus,
      sourceToDelete,
      deleteSource,
      confirmDelete,
      searchItems,
      sort
    }
  }
})
</script>
