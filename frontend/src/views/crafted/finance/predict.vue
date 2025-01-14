<template>
  <div class="modal fade" ref="modalRef" tabindex="-1" aria-hidden="true">
    <div class="modal-dialog">
      <div class="modal-content">
        <div class="modal-header">
          <h5 class="modal-title" v-if="sourceData.yestDirection!==''">昨天你猜这个股票{{sourceData.yestDirection}},猜{{sourceData.yestOk}}了</h5>
          <button type="button" class="btn-close" @click="hide" aria-label="Close"></button>
        </div>
        <div class="modal-header">
          <h5 class="modal-title">猜猜明天这个股票的涨跌</h5>

        </div>
        <div class="modal-body">
          <form @submit.prevent="submit">
            <div class="mb-3">
              <label for="name" class="form-label"></label>
              <select class="form-select"
              v-model="sourceData.direction">
                <option value="" selected>未选择</option>
                <option value="up">涨</option>
                <option value="down">跌</option>
              </select>

            </div>
            <div class="modal-footer">
              <button type="button" class="btn btn-secondary" @click="hide">取消</button>
              <button type="submit" class="btn btn-primary">提交猜测</button>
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
interface predictStock {
  direction:string
  yestDirection:string
  yestOk:string
}

export default defineComponent({
  name: 'PredictModal',
  props: {
    // 可选的初始源数据
    initialSource: {
      type: Object as PropType<predictStock | null>,
      default: null
    }
  },
  emits: ['predict'],
  setup(props, { emit }) {
    // 响应式数据
    const modalRef = ref<HTMLElement | null>(null)
    const modalInstance = ref<Modal | null>(null)
    const isEdit = ref(false)

    // 源数据
    const sourceData = reactive<predictStock>({
      direction: "", yestDirection: "", yestOk: ""
    })
    // if(this.initialSource){
    //   sourceData.value=this.initialSource;
    //   alert(sourceData.value.name)
    // }
    // 初始化模态框

    const initModal = () => {
      if (modalRef.value) {
        modalInstance.value = new Modal(modalRef.value)
      }
    }

    // 显示模态框
    const show = (source?: predictStock) => {
      // 重置或填充数据
      console.log("chatData"+JSON.stringify(source));
      if (source) {
        Object.assign(sourceData, source)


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
      console.log(sourceData.direction);
      try {
        // 发出保存事件
        emit('predict', {
          ...sourceData,
        });

        // 关闭模态框
        hide();
      } catch (error) {
        console.error('Error emitting save event:', error);
      }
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

    }
  }
})
</script>
