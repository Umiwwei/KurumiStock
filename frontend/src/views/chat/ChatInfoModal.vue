<template>
  <div class="modal fade" ref="modalRef" tabindex="-1" aria-hidden="true">
    <div class="modal-dialog">
      <div class="modal-content">
        <div class="modal-header">
          <h5 class="modal-title">添加好友</h5>
          <button type="button" class="btn-close" @click="hide" aria-label="Close"></button>
        </div>
        <div class="modal-body">
          <form @submit.prevent="submit">
            <div class="mb-3">
              <label for="name" class="form-label">好友ID</label>
              <input
                v-model="sourceData.addUserId"
                type="text"
                class="form-control"
                id="name"
                required
              />
            </div>
            <div class="modal-footer">
              <button type="button" class="btn btn-secondary" @click="hide">取消</button>
              <button type="submit" class="btn btn-primary">添加好友</button>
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

// 接口定义
interface AddFriend {
  addUserId:String
}

export default defineComponent({
  name: 'FriendAddModal',
  props: {
    // 可选的初始源数据
    initialSource: {
      type: Object as PropType<AddFriend | null>,
      default: null
    }
  },
  emits: ['save',"delete"],
  setup(props, { emit }) {
    // 响应式数据
    const modalRef = ref<HTMLElement | null>(null)
    const modalInstance = ref<Modal | null>(null)
    const isEdit = ref(false)

    // 源数据
    const sourceData = reactive<AddFriend>({
    })

    const initModal = () => {
      if (modalRef.value) {
        modalInstance.value = new Modal(modalRef.value)
      }
    }

    // 显示模态框
    const show = (source?: AddFriend) => {
      // 重置或填充数据
      console.log("chatData"+JSON.stringify(source));
      if (source) {
        Object.assign(sourceData, source)
        // sourceData.value=source;

      } else {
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
      })
    }

    // 提交表单
    const submit = () => {

      try {
        // 发出保存事件
        emit('save', {
          ...sourceData,
        });

        // 关闭模态框
        hide();
      } catch (error) {
        console.error('Error emitting save event:', error);
      }
    }
    const deleteFriend=()=>{
    emit('delete',{
      ...sourceData,
    })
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
      submit,
      deleteFriend
    }
  }
})
</script>
