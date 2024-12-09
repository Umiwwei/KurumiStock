<script lang="ts">
import { defineComponent, ref, nextTick } from 'vue';
import axios from 'axios';
import { ElMessage } from 'element-plus';  // 引入 ElMessage

export default defineComponent({
  name: 'Feedback',
  setup() {
    const feedbackType = ref('survey'); // 默认选择反馈
    const content = ref('');
    const dialogVisible = ref(false); // 弹窗显示状态
    const dialogMessage = ref(''); // 弹窗消息

    // 提交反馈或投诉
    const submitFeedback = async () => {
      if (!content.value) {
        // 如果内容为空，显示错误提示
        ElMessage.error('内容不能为空！');  // 使用 ElMessage 显示错误信息
        return;
      }

      try {
        const response = await axios.post('http://localhost:8080/api/feedback/', {
          userId: 1, // 假设用户ID为1，实际应用中需要从登录信息中获取
          type: feedbackType.value,
          content: content.value,
        });

        console.log('Response:', response);  // 打印响应

        if (response.status === 200) {
          // 提交成功，使用 ElMessage 显示成功信息
          ElMessage.success('提交成功！');
          content.value = ''; // 清空内容框
        }
      } catch (error) {
        console.error('Error:', error);
        // 提交失败，使用 ElMessage 显示错误信息
        ElMessage.error('提交失败，请稍后再试！');
      }
    };

    // 处理选择反馈类型的变化
    const handleFeedbackTypeChange = (value: string) => {
      console.log('选择的反馈类型:', value);
    };

    return {
      feedbackType,
      content,
      dialogVisible,
      dialogMessage,
      submitFeedback,
      handleFeedbackTypeChange,
    };
  },
});
</script>

<template>
  <div class="feedback-page">
    <div class="form-container">
      <h2>反馈/投诉</h2>
      <!-- 选择反馈类型 -->
      <el-radio-group v-model="feedbackType" @change="handleFeedbackTypeChange">
        <el-radio label="survey">反馈</el-radio>
        <el-radio label="complaint">投诉</el-radio>
      </el-radio-group>

      <!-- 反馈/投诉内容 -->
      <el-input
          type="textarea"
          placeholder="请输入您的反馈或投诉内容"
          v-model="content"
          :rows="4"
          class="content-input"
      ></el-input>

      <!-- 提交按钮 -->
      <el-button type="primary" @click="submitFeedback">提交</el-button>
    </div>
  </div>
</template>

<style scoped lang="scss">
.feedback-page {
  display: flex;
  justify-content: center;
  align-items: center;
  height: 100vh;
  background-color: #f4f6f9;

  .form-container {
    background-color: #fff;
    padding: 20px;
    border-radius: 8px;
    box-shadow: 0 4px 10px rgba(0, 0, 0, 0.1);
    width: 400px;
    .content-input {
      margin-bottom: 20px;
    }
    h2 {
      text-align: center;
      margin-bottom: 20px;
    }
    .el-button {
      width: 100%;
    }
  }
}
</style>
