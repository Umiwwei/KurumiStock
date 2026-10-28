<template>
  <div class="ai-stock-assistant">
    <div class="messages-container">
      <div
          v-for="(message, index) in messages"
          :key="index"
          :class="['message', message.type === 'in' ? 'message-in' : 'message-out']"
      >
        <!-- 普通文本消息 -->
        <template v-if="!message.stockInfo">
          <img :src="message.image" class="avatar" />
          <div class="message-content">
            <div class="message-text" v-html="renderMarkdown(message.text)"></div>
          </div>
        </template>

        <!-- 股票信息消息 -->
        <template v-else>
          <img :src="message.image" class="avatar" />
          <div class="message-content">
            <div class="stock-info">
              <h4>{{ message.stockInfo.name }} ({{ message.stockInfo.code }})</h4>
              <div class="stock-price">
                现价: ¥{{ message.stockInfo.price.toFixed(2) }}
                <span :class="message.stockInfo.change > 0 ? 'text-success' : 'text-danger'">
                  {{ message.stockInfo.change > 0 ? '↑' : '↓' }}
                  {{ Math.abs(message.stockInfo.change).toFixed(2) }}
                  ({{ message.stockInfo.changePercent.toFixed(2) }}%)
                </span>
              </div>
              <div class="stock-details">
                <p>换手率: {{ message.stockInfo.turnoverRate.toFixed(2) }}%</p>
                <p>成交量: {{ (message.stockInfo.volume/100).toFixed(0) }}手</p>
              </div>
            </div>
            <div class="message-text" v-html="renderMarkdown(message.text)"></div>
          </div>
        </template>
      </div>
    </div>

    <div class="message-input">
      <input
          v-model="newMessageText"
          @keyup.enter="addNewMessage"
          placeholder="输入股票代码或问题"
          class="form-control"
      />
      <button @click="addNewMessage" class="btn btn-primary">发送</button>
    </div>
  </div>
</template>

<script lang="ts">
import { ref, defineComponent, onMounted } from 'vue'
import { getAssetPath } from "@/core/helpers/assets"
import { ElMessage } from 'element-plus'
import { marked } from 'marked'
import { useRoute } from 'vue-router'


// AI助手消息类型
interface AIMessage {
  type: 'in' | 'out'
  name: string
  image: string
  time: string
  text: string
  messageType?: 'text' | 'stock'
  stockInfo?: {
    code: string
    name: string
    price: number
    change: number
    changePercent: number
    turnoverRate: number
    volume: number
  }
}

const UPGRADE_NOTICE = 'AI 股票助手正在升级，暂时无法回答。行情、交易等功能不受影响。'

export default defineComponent({
  name: 'AIStockAssistant',
  setup() {
    const messages = ref<AIMessage[]>([])
    const newMessageText = ref('')
    const route = useRoute()


    // 加载股票列表
    onMounted(async () => {
      try {
        messages.value.push({
          type: 'in',
          name: 'AI股票助手',
          image: getAssetPath('media/avatars/sakiko.png'),
          time: new Date().toLocaleTimeString(),
          text: UPGRADE_NOTICE
        })
      } catch (error) {
        console.error('加载股票列表失败:', error)
      }

      try{
        const initialQuery = route.query.initialQuery as string
        if (initialQuery) {
          newMessageText.value = initialQuery
          addNewMessage()
        }
      }
      catch(error){
        console.error('调用消息失败:', error)
      }
    })

    // Markdown 渲染方法
    const renderMarkdown = (text: string) => {
      return marked(text, {
        breaks: true, // 转换换行符
        gfm: true,    // 启用 GitHub Flavored Markdown
      })
    }

    // 旧版直接在前端调用第三方模型的实现已移除（Key 会暴露在浏览器里），
    // 新版由后端 Agent 服务提供，上线前统一回复升级提示。
    const addNewMessage = async () => {
      if (!newMessageText.value.trim()) return

      messages.value.push({
        type: 'out',
        name: '用户',
        image: getAssetPath('media/avatars/anon.png'),
        time: new Date().toLocaleTimeString(),
        text: newMessageText.value
      })
      newMessageText.value = ''

      messages.value.push({
        type: 'in',
        name: 'AI股票助手',
        image: getAssetPath('media/avatars/sakiko.png'),
        time: new Date().toLocaleTimeString(),
        text: UPGRADE_NOTICE
      })
    }

    return {
      messages,
      newMessageText,
      addNewMessage,
      renderMarkdown
    }
  }
})
</script>

<style scoped>
.ai-stock-assistant {
  display: flex;
  flex-direction: column;
  height: 100%;
}

.messages-container {
  flex-grow: 1;
  overflow-y: auto;
  padding: 15px;
}

.message {
  display: flex;
  margin-bottom: 15px;
}

.message-in {
  align-self: flex-start;
}

.message-out {
  align-self: flex-end;
  flex-direction: row-reverse;
}

.avatar {
  width: 40px;
  height: 40px;
  border-radius: 50%;
  margin: 0 10px;
}

.message-content {
  max-width: 70%;
  background-color: #f1f1f1;
  padding: 10px;
  border-radius: 10px;
}

.stock-info {
  background-color: #e6f3ff;
  padding: 10px;
  border-radius: 5px;
  margin-bottom: 10px;
}

.message-input {
  display: flex;
  padding: 15px;
}

.message-input input {
  flex-grow: 1;
  margin-right: 10px;
}

.text-success {
  color: #28a745;
}

.text-danger {
  color: #dc3545;
}
.message-text code {
  background-color: #f4f4f4;
  padding: 2px 4px;
  border-radius: 4px;
}

.message-text pre {
  background-color: #f4f4f4;
  padding: 10px;
  border-radius: 4px;
  overflow-x: auto;
}

.message-text blockquote {
  border-left: 4px solid #ccc;
  padding-left: 10px;
  color: #666;
  margin: 0;
}

.message-text h1, .message-text h2, .message-text h3 {
  margin-top: 15px;
  margin-bottom: 10px;
}

.message-text ul, .message-text ol {
  padding-left: 20px;
}
</style>
