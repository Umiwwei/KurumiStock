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
        <div class="modal-header collapsible cursor-pointer rotate" data-bs-toggle="collapse" data-bs-target="#kt_collapsible">
          <h5 class="modal-title">搜索用户</h5>
          <div class="card-toolbar rotate-180">
            <i class="ki-duotone ki-up fs-1"></i>
          </div>

        </div>
        <div class="modal-body">
          <div id="kt_collapsible" class="collapse hidden">
          <form @submit.prevent="submit">
            <div class="mb-3">
              <label for="name" class="form-label">用户名字</label>
              <input
                v-model="queryFriendName"
                type="text"
                class="form-control"
                id="name"
                required
              />
            </div>
            <div class="modal-footer">
              <button type="button" class="btn btn-primary" @click="loadQueryData">搜索</button>
            </div>
          </form>
          <Datatable
            :data="tableData"
            :header="tableHeader"
            :pagination="pagination"
            @page-change="loadQueryData">
            <template v-slot:username="{row:record}">
               <span
                 class="badge"
               >
                 {{record.username }}
               </span>
            </template>
            <template v-slot:userId="{row:record}">
               <span
                 class="badge"
               >
                 {{record.userId }}
               </span>
            </template>
            <template v-slot:operate="{row:record}">
              <button class="btn btn-primary" @click="sourceData.addUserId=record.userId;submit()">添加好友</button>
            </template>
          </Datatable>

          </div>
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
import Datatable from "@/components/kt-datatable/KTDataTable.vue";
import { ElLoading, ElMessage } from "element-plus";
import ApiService from "@/core/services/ApiService";

// 接口定义
interface AddFriend {
  addUserId:String
}
interface userInfo{
  name:String
  userId:String

}
export default defineComponent({
  name: 'FriendAddModal',
  components: { Datatable },
  props: {
    // 可选的初始源数据
    initialSource: {
      type: Object as PropType<AddFriend | null>,
      default: null
    }
  },
  emits: ['add',],
  setup(props, { emit }) {
    // 响应式数据
    const modalRef = ref<HTMLElement | null>(null)
    const modalInstance = ref<Modal | null>(null)
    const isEdit = ref(false)
    const queryFriendName=ref()
    const tableHeader = ref([
      {columnName: "用户编号", columnLabel: "userId", sortEnabled: true},
      {columnName: "用户名字", columnLabel: "username", sortEnabled: true},
      {columnName: "操作", columnLabel: "operate", sortEnabled: false},
    ]);
    const pagination = ref({
      page: 1,
      pageSize: 10,
      total: 0
    })
    const tableData = ref<userInfo[]>([]);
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
      console.log("提交")
      try {
        // 发出保存事件
        emit('add', {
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
    const loadQueryData = async (page = 1) => {
      console.log("load");
      tableData.value=[];
      console.log(page);
      console.log(typeof page);
      if(typeof page==='object'){
        page=1;
      }
      console.log(page)
      const loading = ElLoading.service({
        lock: true,
        text: '正在获取数据...',
        background: 'rgba(0, 0, 0, 0.7)'
      })
      try {
        const params = {
          username:queryFriendName.value,
          page:1,
          size:pagination.value.pageSize
        }
        const response = await ApiService.query('/profiles/search', {params})
        console.log(response.data);
        // 注意这里的数据获取
        tableData.value = response.data.records  // 使用 records 获取数据列表
        pagination.value.total = response.data.total  // 总记录数
        pagination.value.page = page;
        // 关闭加载提示
        loading.close()

        // 显示成功消息
        ElMessage.success({
          message: "获取成功",
          type: '成功'
        })
      } catch (error) {
        console.error('获取记录失败', error)
        ElMessage.error({
          message: '抓取失败：',
          type: 'error'
        })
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
      tableData,
      tableHeader,
      pagination,
      queryFriendName,//查询的好友名字的返回
      show,
      hide,
      submit,
      deleteFriend,
      loadQueryData,
    }
  }
})
</script>
