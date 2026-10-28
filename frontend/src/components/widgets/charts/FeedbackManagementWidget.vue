<template>
  <!-- 编辑反馈弹窗 -->
  <div v-if="showModal" class="modal fade show" style="display: block;" aria-modal="true">
    <div class="modal-dialog">
      <div class="modal-content">
        <div class="modal-header">
          <h5 class="modal-title">编辑反馈</h5>
          <button type="button" class="btn-close" @click="closeModal"></button>
        </div>
        <div class="modal-body">
          <!-- 反馈内容 -->
          <div class="form-group">
            <label for="content">反馈内容</label>
            <textarea
                id="content"
                class="form-control"
                v-model="feedbackToEdit.content"
                rows="4"
            ></textarea>
          </div>
          <!-- 反馈类型 -->
          <div class="form-group">
            <label for="type">反馈类型</label>
            <input
                id="type"
                type="text"
                class="form-control"
                v-model="feedbackToEdit.type"
            />
          </div>
          <!-- 创建时间 (只读) -->
          <div class="form-group">
            <label for="createTime">反馈时间</label>
            <input
                id="createTime"
                type="text"
                class="form-control"
                v-model="feedbackToEdit.createTime"
                disabled
            />
          </div>
        </div>
        <div class="modal-footer">
          <button type="button" class="btn btn-secondary" @click="closeModal">关闭</button>
          <button type="button" class="btn btn-primary" @click="saveFeedback">保存</button>
        </div>
      </div>
    </div>
  </div>


  <!--begin::Feedback Widget-->
  <div class="card" :class="widgetClasses">
    <!--begin::Header-->
    <div class="card-header border-0 pt-5 row">
      <div class="col-7">
      <h3 class="card-title align-items-start flex-column">
        <span class="card-label fw-bold fs-3 mb-1">反馈管理</span>
        <span class="text-muted mt-1 fw-semibold fs-7">Manage your feedback list</span>
      </h3>
      </div>
      <div class="col-2">
        <button class="btn btn-primary" @click="exportFeedback">导出反馈数据</button>
      </div>
      <div class="col-2">
        <button class="btn btn-info" @click="printFeedbackTable">打印反馈内容</button>
      </div>
      <div class="col-1">
        <button class="btn btn-success" @click="showStatistics">统计</button>
      </div>
    </div>
    <!--end::Header-->

    <!--begin::Body-->
    <div class="card-body py-3">
      <!-- Action buttons -->
      <div class="mb-3 px-3 row">


      </div>

      <!-- Statistics -->
      <div v-if="statistics">
        <h5>统计信息</h5>
        <p>反馈总数: {{ statistics.totalFeedbacks }}</p>
      </div>

      <!--begin::Table container-->
      <div class="table-responsive">
        <!--begin::Table-->
        <table class="table table-row-dashed table-row-gray-300 align-middle gs-0 gy-4" ref="feedbackTable">
          <!--begin::Table head-->
          <thead>
          <tr class="fw-bold text-muted">
            <th class="w-25px">
              <div class="form-check form-check-sm form-check-custom form-check-solid">
                <input
                    class="form-check-input"
                    type="checkbox"
                    @change="toggleSelectAll"
                />
              </div>
            </th>
            <th class="min-w-150px">反馈内容</th>
            <th class="min-w-140px">投诉与反馈类型</th>
            <th class="min-w-140px">反馈时间</th>
            <th class="min-w-100px text-end">操作</th>
          </tr>
          </thead>
          <!--end::Table head-->

          <!--begin::Table body-->
          <tbody>
          <template v-for="(feedback, index) in paginatedFeedbackList" :key="index">
            <tr>
              <td>
                <div class="form-check form-check-sm form-check-custom form-check-solid">
                  <!-- 修改了这里，去掉了 value 和 v-model，改为绑定 selectedRows -->
                  <input
                      class="form-check-input widget-9-check"
                      type="checkbox"
                      :checked="checkedRows.includes(index)"
                      @change="toggleSelection(index)"
                  />
                </div>
              </td>

              <td>
                <span class="text-gray-900 fw-bold fs-6">{{ feedback.content }}</span>
              </td>
              <td>
                <span class="text-gray-900 fw-bold fs-6">{{ feedback.type}}</span>
              </td>
              <td>
                <span class="text-muted fw-semibold fs-6">{{ feedback.createTime }}</span>
              </td>

              <td class="text-end">
                <div class="btn btn-icon btn-bg-light btn-active-color-primary btn-sm me-1">
                  <KTIcon
                      icon-name="pencil"
                      icon-class="fs-3"
                      @click="editFeedback(feedback)"
                  />
                </div>
                <div class="btn btn-icon btn-bg-light btn-active-color-primary btn-sm me-1">
                  <KTIcon
                      icon-name="trash"
                      icon-class="fs-3"
                      @click="deleteFeedback(feedback.feedbackId)"
                  />
                </div>
              </td>
            </tr>
          </template>
          </tbody>
          <!--end::Table body-->
        </table>
        <!--end::Table-->
      </div>
      <!--end::Table container-->


      <!-- Pagination -->
      <div class="pagination-container">
        <button :disabled="currentPage === 1" @click="changePage(currentPage - 1)">上一页</button>
        <span>第 {{ currentPage }} 页</span>
        <button :disabled="currentPage * itemsPerPage >= feedbackList.length" @click="changePage(currentPage + 1)">下一页</button>
      </div>
    </div>
    <!--end::Body-->
  </div>
  <!--end::Feedback Widget-->
</template>

<script lang="ts">
import { defineComponent, ref, onMounted, computed } from "vue";
import axios from "axios";
import { useAuthStore} from "@/stores/auth";
import JwtService from "@/core/services/JwtService";

export default defineComponent({
  name: "FeedbackManagement",
  props: {
    widgetClasses: String,
  },
  setup() {
    const checkedRows = ref<Array<number>>([]); // 用来存储勾选项的索引
    const feedbackList = ref<Array<any>>([]);  // 存储反馈列表
    const statistics = ref<any>(null);  // 存储统计信息

    // 分页控制
    const currentPage = ref<number>(1);
    const itemsPerPage = ref(8);
    const showModal = ref(false);
    const feedbackToEdit = ref<any>(null);  // 存储当前编辑的反馈
    // 模拟用户ID
    const userId = JwtService.getUserId();

    // 在组件挂载后获取反馈数据
    onMounted(() => {
      fetchFeedbacks(userId);
    });

    // 获取反馈数据
    const fetchFeedbacks = async (userId: string | null) => {
      try {
        const response = await axios.get(`http://localhost:8080/api/feedback/user/${userId}`);
        feedbackList.value = response.data;
        calculateStatistics(response.data);  // 更新统计信息
      } catch (error) {
        console.error("Error fetching feedbacks:", error);
      }
    };

    // 删除反馈
    const deleteFeedback = async (feedbackId: number) => {
      try {
        await axios.delete(`http://localhost:8080/api/feedback/${feedbackId}`);
        feedbackList.value = feedbackList.value.filter(feedback => feedback.feedbackId !== feedbackId);
      } catch (error) {
        console.error("Error deleting feedback:", error);
      }
    };

    // 导出反馈数据
    const exportFeedback = async () => {
      try {
        const response = await axios.get(`http://localhost:8080/api/feedback/export`);
        alert(response.data);  // 显示导出成功的消息
      } catch (error) {
        console.error("Error exporting feedback data:", error);
      }
    };

    // 统计功能
    const calculateStatistics = (feedbacks: Array<any>) => {
      const totalFeedbacks = feedbacks.length;
      statistics.value = {
        totalFeedbacks,
      };
    };

    const showStatistics = () => {
      calculateStatistics(feedbackList.value);  // 传入 feedbackList 数据来计算统计信息
    };

    // 编辑反馈
    const editFeedback = (feedback: any) => {
      feedbackToEdit.value = { ...feedback };  // 复制选中的反馈内容到 feedbackToEdit
      showModal.value = true;  // 显示弹窗
    };

    // 保存编辑后的反馈
    const saveFeedback = async () => {
      console.log(feedbackToEdit.value);
      if (feedbackToEdit.value) {
        try {
          // 发送 PUT 请求更新反馈内容
          const response = await axios.put(`http://localhost:8080/api/feedback/${feedbackToEdit.value.feedbackId}`, feedbackToEdit.value);

          // 如果返回的状态码为 200，表示更新成功
          if (response.status === 200) {
            // 更新前端列表中的反馈内容
            const index = feedbackList.value.findIndex(f => f.feedbackId === feedbackToEdit.value.feedbackId);
            if (index !== -1) {
              feedbackList.value[index] = { ...feedbackToEdit.value };  // 更新反馈
            }

            // 关闭弹窗
            showModal.value = false;

            // 给出保存成功的提示
            alert('反馈已更新成功');
          }
        } catch (error) {
          console.error("Error saving feedback:", error);
          alert("保存反馈时出错，请稍后再试");
        }
      }
    };

    // 关闭弹窗
    const closeModal = () => {
      showModal.value = false;
    };

    // 全选/全不选
    const toggleSelectAll = () => {
      if (checkedRows.value.length === feedbackList.value.length) {
        checkedRows.value = [];
      } else {
        checkedRows.value = feedbackList.value.map((_, index) => index);
      }
    };

    // 单选勾选项
    const toggleSelection = (index: number) => {
      if (checkedRows.value.includes(index)) {
        checkedRows.value = checkedRows.value.filter(i => i !== index);
      } else {
        checkedRows.value.push(index);
      }
    };

    // 获取已勾选的反馈项
    const selectedFeedbacks = computed(() => {
      return checkedRows.value.map((index) => feedbackList.value[index]);
    });

    // 获取分页后的反馈列表
    const paginatedFeedbackList = computed(() => {
      const start = (currentPage.value - 1) * itemsPerPage.value;
      const end = start + itemsPerPage.value;
      return feedbackList.value.slice(start, end);
    });

    // 打印已勾选的反馈表格
    const printFeedbackTable = () => {
      const selected = selectedFeedbacks.value;
      if (selected.length === 0) {
        alert("请先勾选要打印的反馈内容！");
        return;
      }

      const printWindow = window.open('', '', 'height=600,width=800');

      // 构建反馈数据的表格内容
      let tableContent = `
        <h2>反馈列表</h2>
        <table border="1" style="width: 100%; border-collapse: collapse; text-align: left;">
          <thead>
            <tr>
              <th>反馈ID</th>
              <th>反馈内容</th>
              <th>投诉与反馈类型</th>
              <th>反馈时间</th>
            </tr>
          </thead>
          <tbody>
      `;

      // 填充已勾选反馈数据
      selected.forEach((feedback) => {
        tableContent += `
          <tr>
            <td>${feedback.feedbackId}</td>
            <td>${feedback.content}</td>
            <td>${feedback.type}</td>
            <td>${feedback.createTime}</td>
          </tr>
        `;
      });

      tableContent += `</tbody></table>`;

      // 打开打印窗口并写入 HTML 内容
      if (printWindow) {
        printWindow.document.write('<html><head><title>反馈信息</title></head><body>');
        printWindow.document.write(tableContent);  // 表格内容
        printWindow.document.write('</body></html>');
        printWindow.document.close();
        printWindow.print(); // 打印
      }
    };

    // 改变页码
    const changePage = (page: number) => {
      if (page < 1 || page > Math.ceil(feedbackList.value.length / itemsPerPage.value)) return;
      currentPage.value = page;
    };

    return {
      feedbackList,
      checkedRows,
      deleteFeedback,
      exportFeedback,
      statistics,
      showModal,
      feedbackToEdit,
      editFeedback,
      saveFeedback,
      closeModal,
      toggleSelectAll,
      toggleSelection,
      selectedFeedbacks,
      showStatistics,
      printFeedbackTable,
      itemsPerPage,
      paginatedFeedbackList,
      currentPage,
      changePage,
    };
  },
});
</script>

<style scoped lang="scss">
.feedback-management {
  padding: 20px;

  .mb-3 {
    margin-bottom: 1rem;
  }

  table {
    width: 100%;
    th, td {
      padding: 8px 12px;
      text-align: left;
    }
  }

  .pagination-container {
    display: flex;
    justify-content: center;
    margin-top: 20px;
  }

  .pagination-container button {
    margin: 0 5px;
  }
}
</style>


