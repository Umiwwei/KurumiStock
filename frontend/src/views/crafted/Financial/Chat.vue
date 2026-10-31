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
            <div v-if="message.status" class="message-status">{{ message.status }}</div>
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
          maxlength="2000"
      />
      <button @click="addNewMessage" class="btn btn-primary" :disabled="sending">发送</button>
    </div>
  </div>
</template>

<script lang="ts">
import { ref, defineComponent, onMounted, onBeforeUnmount } from 'vue'
import { getAssetPath } from "@/core/helpers/assets"
import { useRoute } from 'vue-router'
import { streamChat } from '@/core/services/AgentService'
import { renderSafeMarkdown } from '@/core/helpers/safeMarkdown'
import JwtService from '@/core/services/JwtService'
import {
  AGENT_STOP_NOTES,
  AGENT_TOOL_LABELS,
  AGENT_WELCOME,
  agentErrorMessage,
} from '@/core/data/agentMessages'


// AI助手消息类型
interface AIMessage {
  type: 'in' | 'out'
  name: string
  image: string
  time: string
  text: string
  // 回答生成过程中的进度提示（例如「正在查询持仓…」），结束后清空
  status?: string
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

const ASSISTANT_NAME = '小祥'

export default defineComponent({
  name: 'AIStockAssistant',
  setup() {
    const messages = ref<AIMessage[]>([])
    const newMessageText = ref('')
    const sending = ref(false)
    const route = useRoute()
    // 同一个页面里的多轮对话共用一个会话，服务端据此记住上下文
    let conversationId: string | null = null
    let controller: AbortController | null = null

    const assistantMessage = (text: string): AIMessage => ({
      type: 'in',
      name: ASSISTANT_NAME,
      image: getAssetPath('media/avatars/sakiko.png'),
      time: new Date().toLocaleTimeString(),
      text,
    })

    onMounted(() => {
      messages.value.push(assistantMessage(AGENT_WELCOME))
      const initialQuery = route.query.initialQuery as string
      if (initialQuery) {
        newMessageText.value = initialQuery
        addNewMessage()
      }
    })

    onBeforeUnmount(() => controller?.abort())

    // 回答里的文字来自模型（可能夹带新闻、帖子里的内容），用安全的渲染：不输出原始 HTML、不放行危险链接、不加载图片
    const renderMarkdown = (text: string) => renderSafeMarkdown(text)

    const addNewMessage = async () => {
      const text = newMessageText.value.trim()
      if (!text || sending.value) return

      messages.value.push({
        type: 'out',
        name: '用户',
        image: getAssetPath('media/avatars/anon.png'),
        time: new Date().toLocaleTimeString(),
        text,
      })
      newMessageText.value = ''
      messages.value.push(assistantMessage(''))
      // 通过数组取回响应式代理，修改才会刷新界面
      const reply = messages.value[messages.value.length - 1]
      reply.status = '正在思考…'
      sending.value = true
      controller = new AbortController()

      // 逐个 token 改 reply.text 会让整个列表反复重新渲染 Markdown：攒一帧再更新
      let pending = ''
      let frame = 0
      const flush = () => {
        frame = 0
        if (pending) {
          reply.text += pending
          pending = ''
        }
      }

      try {
        await streamChat(text, conversationId, {
          onMeta: (data) => { conversationId = data.conversationId },
          onDelta: (delta) => {
            reply.status = ''
            pending += delta
            if (!frame) frame = requestAnimationFrame(flush)
          },
          onToolCall: (data) => {
            reply.status = `正在${AGENT_TOOL_LABELS[data.name] ?? '查询数据'}…`
          },
          onDone: (data) => {
            flush()
            reply.status = ''
            // 兜底：没有收到任何 delta 时用 done 里的完整回答
            if (!reply.text) reply.text = data.answer
            const note = AGENT_STOP_NOTES[data.stop]
            if (note) reply.text += `\n\n${note}`
          },
          onError: (code) => {
            pending = ''
            reply.status = ''
            reply.text = agentErrorMessage(code)
            if (code === 'unauthenticated') {
              // 和 ApiService 的 401 处理一致：清掉失效的令牌，回到登录页
              JwtService.destroyToken()
              window.localStorage.removeItem('user')
              window.location.assign('/sign-in')
            }
          },
        }, controller.signal)
      } finally {
        if (frame) cancelAnimationFrame(frame)
        flush()
        sending.value = false
        controller = null
      }
    }

    return {
      messages,
      newMessageText,
      sending,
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

.message-status {
  color: #888;
  font-size: 0.9em;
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
