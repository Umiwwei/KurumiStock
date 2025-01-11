<script lang="ts">
import {
  defineComponent,
  ref,
  onMounted, type PropType,
} from 'vue'
import { Modal } from 'bootstrap'

// 定义抓取日志接口
interface RssFetchLog {
  id: number
  sourceName: string
  fetchTime: string
  status: 'SUCCESS' | 'FAILED'
  articlesFetched: number
  executionTimeMs: number
  errorMessage?: string
}

export default defineComponent({
  name: 'RssFetchLogDetailModal',
  props: {
    log: {
      type: Object as PropType<RssFetchLog | null>,
      default: null
    }
  },
  setup() {
    const modalRef = ref<HTMLElement | null>(null)
    const modalInstance = ref<Modal | null>(null)

    // 初始化模态框
    const initModal = () => {
      if (modalRef.value) {
        modalInstance.value = new Modal(modalRef.value)
      }
    }

    // 显示模态框
    const show = () => {
      modalInstance.value?.show()
    }

    // 隐藏模态框
    const hide = () => {
      modalInstance.value?.hide()
    }

    // 格式化日期时间
    const formatDateTime = (dateTime: string) => {
      return new Date(dateTime).toLocaleString()
    }

    // 获取状态的样式
    const getStatusClass = (status: 'SUCCESS' | 'FAILED') => {
      return status === 'SUCCESS' ? 'badge-success' : 'badge-danger'
    }

    // 组件挂载时初始化模态框
    onMounted(() => {
      initModal()
    })

    return {
      modalRef,
      show,
      hide,
      formatDateTime,
      getStatusClass
    }
  }
})
</script>

<template>
  <div class="modal fade" ref="modalRef" tabindex="-1" aria-hidden="true">
    <div class="modal-dialog modal-lg">
      <div class="modal-content">
        <div class="modal-header">
          <h5 class="modal-title">抓取日志详情</h5>
          <button type="button" class="btn-close" @click="hide" aria-label="Close"></button>
        </div>
        <div class="modal-body">
          <div v-if="log">
            <div class="row mb-3">
              <div class="col-6">
                <strong>RSS源名称:</strong> {{ log.sourceName }}
              </div>
              <div class="col-6">
                <strong>抓取时间:</strong> {{ formatDateTime(log.fetchTime) }}
              </div>
            </div>
            <div class="row mb-3">
              <div class="col-6">
                <strong>状态:</strong>
                <span :class="getStatusClass(log.status)" class="badge">
                  {{ log.status }}
                </span>
              </div>
              <div class="col-6">
                <strong>抓取文章数:</strong> {{ log.articlesFetched }}
              </div>
            </div>
            <div class="row mb-3">
              <div class="col-12">
                <strong>执行时间:</strong> {{ log.executionTimeMs }} ms
              </div>
            </div>
            <div class="row mb-3">
              <div class="col-12">
                <strong>错误消息:</strong>
                <pre v-if="log.errorMessage" class="text-danger">
                  {{ log.errorMessage }}
                </pre>
                <span v-else>无</span>
              </div>
            </div>
          </div>
        </div>
        <div class="modal-footer">
          <button type="button" class="btn btn-secondary" @click="hide">关闭</button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.modal-body {
  max-height: 500px;
  overflow-y: auto;
}

pre {
  background-color: #f4f4f4;
  padding: 10px;
  border-radius: 4px;
}
</style>
