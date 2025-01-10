<template>
  <div class="modal fade" ref="modalRef" tabindex="-1" aria-hidden="true">
    <div class="modal-dialog">
      <div class="modal-content">
        <div class="modal-header">
          <h5 class="modal-title">{{ isEdit ? '编辑' : '添加' }} RSS 源</h5>
          <button type="button" class="btn-close" @click="hide" aria-label="Close"></button>
        </div>
        <div class="modal-body">
          <form @submit.prevent="submit">
            <div class="mb-3">
              <label for="name" class="form-label">名称</label>
              <input
                  v-model="sourceData.name"
                  type="text"
                  class="form-control"
                  id="name"
                  required
              />
            </div>
            <div class="mb-3">
              <label for="url" class="form-label">URL</label>
              <input
                  v-model="sourceData.url"
                  type="url"
                  class="form-control"
                  id="url"
                  required
              />
            </div>
            <div class="mb-3">
              <label for="category" class="form-label">分类</label>
              <input
                  v-model="sourceData.category"
                  type="text"
                  class="form-control"
                  id="category"
              />
            </div>
            <div class="mb-3">
              <label for="isActive" class="form-label">状态</label>
              <select
                  v-model="sourceData.isActive"
                  class="form-select"
                  id="isActive"
                  required
              >
                <option :value="true">启用</option>
                <option :value="false">禁用</option>
              </select>
            </div>
            <div class="modal-footer">
              <button type="button" class="btn btn-secondary" @click="hide">取消</button>
              <button type="submit" class="btn btn-primary">{{ isEdit ? '更新' : '添加' }}</button>
            </div>
          </form>
        </div>
      </div>
    </div>
  </div>
</template>

<script lang="ts">
import {
  defineComponent,
  ref,
  reactive,
  onMounted, type PropType,
} from 'vue'
import { Modal } from 'bootstrap'

// RSS源接口定义
interface RssSource {
  sourceId?: number
  name: string
  url: string
  category?: string
  isActive: boolean
}

export default defineComponent({
  name: 'RssSourceModal',
  props: {
    // 可选的初始源数据
    initialSource: {
      type: Object as PropType<RssSource | null>,
      default: null
    }
  },
  emits: ['save'],
  setup(props, { emit }) {
    // 响应式数据
    const modalRef = ref<HTMLElement | null>(null)
    const modalInstance = ref<Modal | null>(null)
    const isEdit = ref(false)

    // 源数据
    const sourceData = reactive<RssSource>({
      name: '',
      url: '',
      category: '',
      isActive: true
    })

    // 初始化模态框
    const initModal = () => {
      if (modalRef.value) {
        modalInstance.value = new Modal(modalRef.value)
      }
    }

    // 显示模态框
    const show = (source?: RssSource) => {
      // 重置或填充数据
      if (source) {
        // 编辑模式
        isEdit.value = true
        Object.assign(sourceData, source)
      } else {
        // 新增模式
        isEdit.value = false
        resetForm()
      }

      // 显示模态框
      modalInstance.value?.show()
    }

    // 隐藏模态框
    const hide = () => {
      modalInstance.value?.hide()
    }

    // 重置表单
    const resetForm = () => {
      Object.assign(sourceData, {
        name: '',
        url: '',
        category: '',
        isActive: true
      })
    }

    // 提交表单
    const submit = () => {
      // 发出保存事件
      emit('save', {
        ...sourceData,
        sourceId: isEdit.value ? sourceData.sourceId : undefined
      })

      // 关闭模态框
      hide()
    }

    // 组件挂载时初始化模态框
    onMounted(() => {
      initModal()
    })

    return {
      modalRef,
      sourceData,
      isEdit,
      show,
      hide,
      submit
    }
  }
})
</script>
