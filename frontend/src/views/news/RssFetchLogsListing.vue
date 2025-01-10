<template>
  <div class="card">
    <div class="card-header border-0 pt-6">
      <div class="card-title">
        <div class="d-flex align-items-center position-relative my-1">
          <KTIcon icon-name="magnifier" icon-class="fs-1 position-absolute ms-6" />
          <input
              type="text"
              v-model="search"
              @input="searchRecords"
              class="form-control form-control-solid w-250px ps-15"
              placeholder="搜索获取记录"
          />
        </div>
      </div>
      <div class="card-toolbar">
        <div class="d-flex justify-content-end">
          <button
              type="button"
              class="btn btn-primary me-3"
              @click="triggerRssFetch"
          >
            <KTIcon icon-name="plus" icon-class="fs-2" />
            手动抓取
          </button>
          <select
              v-model="selectedStatus"
              @change="filterRecords"
              class="form-select form-select-solid w-150px"
          >
            <option value="">所有状态</option>
            <option value="SUCCESS">成功</option>
            <option value="ERROR">失败</option>
          </select>
        </div>
      </div>
    </div>
    <div class="card-body pt-0">
      <Datatable
          :data="tableData"
          :header="tableHeader"
          :pagination="pagination"
          @page-change="loadFetchRecords"
      >
        <template v-slot:sourceName="{ row: record }">
          {{ getSourceName(record.sourceId) }}
        </template>
        <template v-slot:status="{ row: record }">
          <span
              :class="record.status === 'SUCCESS' ? 'badge-success' : 'badge-danger'"
              class="badge"
          >
            {{ record.status === 'SUCCESS' ? '成功' : '失败' }}
          </span>
        </template>
        <template v-slot:articleCount="{ row: record }">
          {{ record.articlesFetched || 0 }}
        </template>
        <template v-slot:fetchTime="{ row: record }">
          {{record.fetchTime}}
        </template>
        <template v-slot:actions="{ row: record }">
          <button
              v-if="record.status === 'ERROR'"
              class="btn btn-sm btn-light btn-active-danger"
              @click="showErrorDetails(record)"
          >
            查看错误
          </button>
        </template>
      </Datatable>
    </div>
  </div>

  <!-- 错误详情模态框 -->
  <div class="modal fade" id="errorDetailsModal" tabindex="-1">
    <div class="modal-dialog">
      <div class="modal-content">
        <div class="modal-header">
          <h5 class="modal-title">错误详情</h5>
          <button type="button" class="btn-close" data-bs-dismiss="modal"></button>
        </div>
        <div class="modal-body">
          <pre>{{ selectedErrorDetails }}</pre>
        </div>
      </div>
    </div>
  </div>
</template>

<script lang="ts">
import { defineComponent, ref, onMounted } from 'vue'
import Datatable from "@/components/kt-datatable/KTDataTable.vue"
import ApiService from '@/core/services/ApiService'
import { Modal } from 'bootstrap'
import { ElMessage, ElLoading } from 'element-plus'
import KTIcon from "@/core/helpers/kt-icon/KTIcon.vue";

interface FetchRecord {
  logId: number
  sourceId: number
  fetchTime: string
  status: 'SUCCESS' | 'ERROR'
  articlesFetched?: number
  errorMessage?: string
  executionTimeMs?: number
}

export default defineComponent({
  name: 'RssFetchRecords',
  components: {
    KTIcon,
    ElLoading,
    Datatable
  },
  setup() {
    const tableData = ref<FetchRecord[]>([])
    const search = ref('')
    const selectedStatus = ref('')
    const selectedErrorDetails = ref('')
    const sourcesMap = ref<Map<number, string>>(new Map())

    const pagination = ref({
      page: 1,
      pageSize: 10,
      total: 0
    })

    const tableHeader = ref([
      {columnName: "源名称", columnLabel: "sourceName", sortEnabled: true},
      {columnName: "状态", columnLabel: "status", sortEnabled: true},
      {columnName: "抓取文章数", columnLabel: "articleCount", sortEnabled: true},
      {columnName: "抓取时间", columnLabel: "fetchTime", sortEnabled: true},
      {columnName: "操作", columnLabel: "actions", sortEnabled: false}
    ])

    // 加载RSS源名称映射
    const loadSourcesMap = async () => {
      try {
        const response = await ApiService.query('/rss/sources', {})
        response.data.forEach((source: any) => {
          sourcesMap.value.set(source.sourceId, source.name)
        })
      } catch (error) {
        console.error('加载RSS源失败', error)
      }
    }

    const getSourceName = (sourceId: number) => {
      return sourcesMap.value.get(sourceId) || '未知源'
    }

    const loadFetchRecords = async (page = 1) => {
      try {
        const params = {
          page,
          size: pagination.value.pageSize,
          status: selectedStatus.value || undefined
        }
        const response = await ApiService.query('/rss/fetch-records', { params })

        // 注意这里的数据获取
        tableData.value = response.data.records  // 使用 records 获取数据列表
        pagination.value.total = response.data.total  // 总记录数
        pagination.value.page = page
      } catch (error) {
        console.error('加载抓取记录失败', error)
      }
    }


    const triggerRssFetch = async () => {
      try {
        // 显示加载提示
        const loading = ElLoading.service({
          lock: true,
          text: '正在执行RSS抓取...',
          background: 'rgba(0, 0, 0, 0.7)'
        })

        const response = await ApiService.post('/rss/fetch',{})

        // 关闭加载提示
        loading.close()

        // 显示成功消息
        ElMessage.success({
          message: response.data,
          type: 'success'
        })

        // 刷新列表
        loadFetchRecords()
      }  catch (error) {
        // 显示错误消息
        ElMessage.error({
          message: '抓取失败：',
          type: 'error'
        })
      }
    }

    const showErrorDetails = (record: FetchRecord) => {
      selectedErrorDetails.value = record.errorMessage || '无详细错误信息'
      const modal = new Modal(document.getElementById('errorDetailsModal')!)
      modal.show()
    }

    const filterRecords = () => {
      loadFetchRecords(1)
    }

    const searchRecords = () => {
      // TODO: 实现搜索逻辑，可以根据源名称或错误信息搜索
      if (search.value) {
        tableData.value = tableData.value.filter(record =>
            getSourceName(record.sourceId).includes(search.value) ||
            (record.errorMessage && record.errorMessage.includes(search.value))
        )
      } else {
        loadFetchRecords()
      }
    }

// 统计信息
    const fetchStats = ref({
      totalFetches: 0,
      successRate: 0,
      totalArticlesFetched: 0
    })

    const loadFetchStats = async () => {
      try {
        const response = await ApiService.query('/rss/fetch-stats', {})
        fetchStats.value = response.data
      } catch (error) {
        console.error('获取抓取统计信息失败', error)
      }
    }

    onMounted(() => {
      loadSourcesMap()
      loadFetchRecords()
      loadFetchStats()
    })

    return {
      tableData,
      tableHeader,
      pagination,
      search,
      selectedStatus,
      selectedErrorDetails,
      fetchStats,
      loadFetchRecords,
      triggerRssFetch,
      showErrorDetails,
      filterRecords,
      searchRecords,
      getSourceName,
    }

  }
})
</script>