<template>
  <div class="modal fade" ref="modalRef" tabindex="-1" aria-hidden="true">
    <div class="modal-dialog">
      <div class="modal-content">
        <div class="modal-header">
          <h5 class="modal-title">{{ isEdit ? '编辑' : '添加' }} 事项细节</h5>
          <button type="button" class="btn-close" @click="hide" aria-label="Close"></button>
        </div>
        <div class="modal-body">
          <form @submit.prevent="submit">
            <div class="mb-3">
              <label for="title" class="form-label">标题</label>
              <input
                v-model="projectData.title"
                type="text"
                class="form-control"
                id="title"
                required
              />
            </div>
            <div class="mb-3">
              <label for="content" class="form-label">内容</label>
              <input
                v-model="projectData.content"
                type="text"
                class="form-control"
                id="content"
                required
              />
            </div>
            <div class="mb-3">
              <label for="type" class="form-label">类型</label>
              <input
                v-model="projectData.type"
                type="text"
                class="form-control"
                id="type"
              />
            </div>
            <div class="mb-3">
              <label for="LimitTime" class="form-label">截止时间</label>
              <input
                v-model="formattedLimitTime"
                type="text"
                class="form-control"
                id="LimitTime"
              />
            </div>
            <div class="mb-3">
              <label for="BeginTime" class="form-label">开始时间</label>
              <input
                v-model="formattedBeginTime"
                type="text"
                class="form-control"
                id="BeginTime"
              />
            </div>
            <div class="mb-3">
              <label for="EndTime" class="form-label">结束时间</label>
              <input
                v-model="formattedEndTime"
                type="text"
                class="form-control"
                id="EndTime"
              />
            </div>
            <div class="mb-3">
              <label for="creator" class="form-label">创建者</label>
              <input
                v-model="projectData.creator"
                type="text"
                class="form-control"
                id="creator"
                required
              />
            </div>
            <div class="mb-3">
              <label for="isActive" class="form-label">状态</label>
              <select
                v-model="projectData.status"
                class="form-select"
                id="isActive"
                required
              >
                <option :value="true">等待</option>
                <option :value="false">完成</option>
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
  onMounted, type PropType, computed
} from "vue";
import { Modal } from 'bootstrap'

// 接口定义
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

export default defineComponent({
  name: 'TodoModel',
  props: {
    // 可选的初始源数据
    initialSource: {
      type: Object as PropType<ProjectTodoList | null>,
      default: null
    }
  },
  emits: ['save'],
  setup(props, { emit }) {
    // 响应式数据
    const modalRef = ref<HTMLElement | null>(null)
    const modalInstance = ref<Modal | null>(null)
    const isEdit = ref(false)

    // 数据
    const projectData = reactive<ProjectTodoList>({
      id: 0, // 初始化为 0，或根据需求设置默认值
      parent_Id: "",
      object_Id: "",
      title: "",
      content: null,
      type: null,
      limit_Time: null,
      end_Tag: 0,
      begin_Time: null,
      end_Time: null,
      status: "waiting", // 设置默认状态为 'waiting'
      creator: "",
      creator_Id: null,
      create_Time: null,
    })

    const formatDate = (dateStr: Date | null): string => {
      if (!dateStr) return ""; // 如果日期为空，返回空字符串
      const date = new Date(dateStr);
      return date.toLocaleDateString('en-CA'); // 返回格式化后的日期，格式为 yyyy-MM-dd
    };


    // 初始化模态框
    const initModal = () => {
      if (modalRef.value) {
        modalInstance.value = new Modal(modalRef.value)
      }
    }
    //格式化时间
    const formattedLimitTime = computed({
      get: () => formatDate(projectData.limit_Time), // 显示格式化的日期
      set: (val: string) => {
        projectData.limit_Time = val ? new Date(val): null; // 保存时解析为标准格式
      },
    });

    const formattedBeginTime = computed({
      get: () => formatDate(projectData.begin_Time),
      set: (val: string) => {
        projectData.begin_Time = val ? new Date(val) : null;
      },
    });

    const formattedEndTime = computed({
      get: () => formatDate(projectData.end_Time),
      set: (val: string) => {
        projectData.end_Time = val ? new Date(val) : null;
      },
    });


    // 显示模态框
    const show = (todoList?: ProjectTodoList) => {
      // 重置或填充数据
      if (todoList) {
        // 编辑模式
        isEdit.value = true
        Object.assign(projectData, todoList)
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
      Object.assign(projectData, {
        id: 0, // 初始化为 0，或根据需求设置默认值
        parent_Id: "",
        object_Id: "",
        title: "",
        content: null,
        type: null,
        limit_Time: null,
        end_Tag: 0,
        begin_Time: null,
        end_Time: null,
        status: "waiting", // 设置默认状态为 'waiting'
        creator: "",
        creator_Id: null,
        create_Time: null,
      })
    }

    // 提交表单
    const submit = () => {
      // 发出保存事件
      emit('save', {
        ...projectData,
        id: isEdit.value ? projectData.id : undefined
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
      projectData,
      isEdit,
      show,
      hide,
      submit,
      formatDate,
      formattedBeginTime,
      formattedEndTime,
      formattedLimitTime
    }
  }
})
</script>
