<script lang="ts">

import { ref, defineComponent, reactive } from 'vue'
import { getAssetPath } from "@/core/helpers/assets"
import { ElMessage } from 'element-plus'
import axios from 'axios'
import { chat } from "@/utils/openai"
import apiService from "@/core/services/ApiService";

// 股票信息接口
interface StockInfo {
  stock_number: string
  stock_name: string
  current_price: number
  change: number
  change_percent: number
  industry?: string
  market_cap?: number
}

// AI助手消息类型
interface AIMessage {
type: 'in' | 'out'
name: string
image: string
time: string
text: string
type?: 'text' | 'stock'
stockInfo?: StockInfo
}

export default defineComponent({
name: 'AIStockAssistant',
setup() {
const messages = ref<AIMessage[]>([
{
type: 'in',
name: 'AI股票助手',
image: getAssetPath('media/avatars/sakiko.png'),
time: '刚刚',
text: '您好！我是您的AI股票助手Oblivionis。可以帮您查询股票信息、提供投资建议、解答金融问题。请问有什么可以帮您？',
}
])

const newMessageText = ref('')


// 股票信息获取方法
  const fetchStockInfo = async (stockCode: string): Promise<StockInfo | null> => {
    try {
      // 调用后端股票信息接口
      const response = await apiService.query(`/stock_data/`,{stockCode})

      // 检查返回数据
      if (response.data && response.data.length > 0) {
        // 取第一条记录（假设每个股票只有一条信息）
        const stockInfo = response.data[0]

        return {
          stock_number: stockInfo.stock_number,
          stock_name: stockInfo.stock_name,
          current_price: stockInfo.current_price,
          change: stockInfo.change,
          change_percent: stockInfo.change_percent,
          industry: stockInfo.industry,
          market_cap: stockInfo.market_cap
        }
      } else {
        ElMessage.warning(`未找到股票 ${stockCode} 的信息`)
        return null
      }
    } catch (error) {
      console.error('获取股票信息失败:', error)
      ElMessage.error(`查询股票 ${stockCode} 信息失败`)
      return null
    }
  }

// AI智能分析方法
const aiStockAnalysis = async (stockCode: string): Promise<string> => {
  const messages = [
  {
  role: 'system',
  content: `你是一个专业的股票分析助手。请对股票 ${stockCode} 进行简要但专业的分析。`
  },
  {
  role: 'user',
  content: '提供最近的投资建议和市场洞察'
  }
  ]

  const apiKey = import.meta.env.VITE_OPENAI_API_KEY
  return await chat(messages, apiKey)
  }

  // 添加新消息的方法
  const addNewMessage = async () => {
  if (!newMessageText.value.trim()) return

  // 用户消息
  messages.value.push({
  type: 'out',
  name: '用户',
  image: getAssetPath('media/avatars/anon.png'),
  time: '刚刚',
  text: newMessageText.value
  })

  const userInput = newMessageText.value.trim()
  newMessageText.value = ''

  // 股票代码匹配
  const stockCodeMatch = userInput.match(/\b(\d{6})\b/)

  try {
  if (stockCodeMatch) {
  const stockCode = stockCodeMatch[1]

  // 查询股票信息
  const stockInfo = await fetchStockInfo(stockCode)

  if (stockInfo) {
  // AI分析
  const analysis = await aiStockAnalysis(stockCode)

  messages.value.push({
  type: 'in',
  name: 'AI股票助手',
  image: getAssetPath('media/avatars/sakiko.png'),
  time: '刚刚',
  type: 'stock',
  stockInfo: stockInfo,
  text: analysis
  })
  }
  } else {
  // 普通对话处理
  const conversationMessages = [
  {
  role: 'system',
  content: '你是一个智能的金融助手，擅长回答投资和股市相关问题'
  },
  {
  role: 'user',
  content: userInput
  }
  ]

  const response = await chat(conversationMessages, import.meta.env.VITE_OPENAI_API_KEY)

  messages.value.push({
  type: 'in',
  name: 'AI股票助手',
  image: getAssetPath('media/avatars/sakiko.png'),
  time: '刚刚',
  text: response
  })
  }
  } catch (error) {
  messages.value.push({
  type: 'in',
  name: 'AI股票助手',
  image: getAssetPath('media/avatars/sakiko.png'),
  time: '刚刚',
  text: '抱歉，我暂时无法处理您的请求。请稍后再试。'
  })
  }
  }

  return {
  messages,
  newMessageText,
  addNewMessage
  }
  }
  })
  </script>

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
              <div class="message-text">{{ message.text }}</div>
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
                  {{ message.stockInfo.change.toFixed(2) }}
                  ({{ message.stockInfo.changePercent.toFixed(2) }}%)
                </span>
                </div>
                <div class="stock-details">
                  <p>行业: {{ message.stockInfo.industry }}</p>
                  <p>市值: {{ (message.stockInfo.marketCap / 100000000).toFixed(2) }} 亿</p>
                </div>
              </div>
              <div class="message-text">{{ message.text }}</div>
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
  </style>
