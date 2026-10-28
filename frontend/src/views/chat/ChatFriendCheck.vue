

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
            placeholder="搜索好友名字"
          />
        </div>
      </div>
      <div class="card-toolbar">
        <div class="d-flex justify-content-end">
          <button class="btn btn-primary" @click="loadCheckList">刷新</button>
        </div>
      </div>
    </div>
    <div class="card-body pt-0">
      <Datatable
        @on-sort="sort"
        :data="tableData"
        :header="tableHeader"
      >
        <template v-slot:username="{ row: record }">
                    <span
                      class="badge">
            {{record.username}}

          </span>
        </template>
        <template v-slot:userId="{ row: record }">
          <span
          class="badge">
            {{record.userId}}

          </span>
        </template>

        <template v-slot:actions="{ row: source }">
          <div class="d-flex">
            <button
              class="btn btn-sm btn-light btn-active-primary me-2"
              @click="ack(source.userId)"
            >
              同意
            </button>
            <button
              class="btn btn-sm btn-light btn-active-danger"
              @click="refuse(source.userId)"
            >
              拒绝
            </button>
          </div>
        </template>
      </Datatable>
    </div>
  </div>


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
          <h5 class="modal-title">确认拒绝</h5>
          <button
            type="button"
            class="btn-close"
            data-bs-dismiss="modal"
            aria-label="Close"
          ></button>
        </div>
        <div class="modal-body">
          确定拒绝用户的好友请求吗？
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
           拒绝
          </button>
        </div>
      </div>
    </div>
  </div>
</template>
<script lang="ts">

import Datatable from "@/components/kt-datatable/KTDataTable.vue";
import { defineComponent, onMounted, ref } from "vue";
import JwtService from "@/core/services/JwtService";
import ApiService from "@/core/services/ApiService";
import { Modal } from "bootstrap";
import { ElMessage } from "element-plus";
// 定义表头接口
interface TableHeader {
  columnName: string
  columnLabel: string
  sortEnabled: boolean
}
interface  checkInfo{
  username:string
  userId:string
}
export default defineComponent({
  name: 'FriendCheck',
  components: {
    Datatable,
  },
  setup() {
// // 响应式数据
    const tableData = ref<[checkInfo]>([])
    const search = ref<string>('')
    const userToDelete=ref<string|null>()
    // 表头配置
    const tableHeader = ref<TableHeader[]>([
      {
        columnName: "用户名字",
        columnLabel: "username",
        sortEnabled: true,
      },
      {
        columnName: "U用户id",
        columnLabel: "userId",
        sortEnabled: true,
      },
      {
        columnName: "操作",
        columnLabel: "actions",
        sortEnabled: false,
      }
    ])
    const handledata = async (item) => {
      try {
        const response = await ApiService.query('/profiles/' + item.userId, {});
        console.log(response);
        item.username = response.data.username;
      } catch (error) {
        console.error('Error fetching username:', error);
      }
    };

// 加载RSS源列表
    const loadCheckList = async () => {
      try {
        let params = {
          userId: JwtService.getUserId()
        };
        const response = await ApiService.query('/chat/get_unchecked', { params });
        console.log(response);

        // 使用 for...of 确保每次异步操作完成后再进行下一次操作
        for (let item of response.data) {
          await handledata(item); // 等待每次异步操作完成
        }

        // 更新 tableData 在所有数据都处理完之后
        tableData.value = response.data;
      } catch (error) {
        console.error('加载list失败', error);
      }
    };
    const refuse=(userId)=>{
      userToDelete.value = userId
      // 使用Bootstrap Modal

      const deleteModal = new Modal(document.getElementById('deleteConfirmModal')!)
      deleteModal.show()
    }
    const ack=async (userId)=>{
      try {
        // 调用接受接口
        let data={}
        data.userId=userId;
        data.friendId=JwtService.getUserId()
        await ApiService.post("/chat/ack_check",data)
        ElMessage.success("成功!");
        // 从本地数据中移除
        tableData.value = tableData.value.filter(
          record => record.userId !== userId
        )}
      catch (error) {
        console.error('同意失败', error)
      }

    }
    // 确认删除
    const confirmDelete = async () => {
      if (!userToDelete.value) return
      try {
        // 调用删除接口
        let data={}
        data.userId=userToDelete.value;
        data.friendId=JwtService.getUserId()
        await ApiService.post("/chat/refuse_check",data)

        // 从本地数据中移除
        tableData.value = tableData.value.filter(
          record => record.userId !== userToDelete.value
        )

        console.info('拒绝好友申请')

        // 关闭模态框
        const deleteModal = Modal.getInstance(document.getElementById('deleteConfirmModal')!)
        deleteModal?.hide()

        // 重置要删除的源
        userToDelete.value = null
      } catch (error) {
        console.error('拒绝失败', error)
      }
    }

    // 组件挂载时加载数据
    onMounted(() => {
      loadCheckList()
    })
    return {
      tableData,
      tableHeader,
      loadCheckList,
      refuse,
      ack,
      confirmDelete
    }
  }

  })
</script>
<style scoped lang="scss">

</style>