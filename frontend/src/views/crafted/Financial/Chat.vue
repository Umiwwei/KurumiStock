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
import axios from 'axios'
import { chat } from "@/utils/openai"
import stockJson from '@/assets/stock.json'
import { marked } from 'marked'
import { useRoute } from 'vue-router'


// 股票基础信息接口
interface StockBase {
  dm: string    // 股票代码
  mc: string    // 股票名称
  jys: string   // 交易所
}

// 股票实时数据接口
interface StockData {
  o: number     // 开盘价
  h: number     // 最高价
  l: number     // 最低价
  p: number     // 当前价
  v: number     // 成交量
  zf: number    // 振幅
  hs: number    // 换手率
  zd: number    // 涨跌幅
  t: string     // 时间
}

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

export default defineComponent({
  name: 'AIStockAssistant',
  setup() {
    const messages = ref<AIMessage[]>([])
    const newMessageText = ref('')
    const stockList = ref<StockBase[]>([])
    const route = useRoute()


    // 加载股票列表
    onMounted(async () => {
      try {
        stockList.value = stockJson

        messages.value.push({
          type: 'in',
          name: 'AI股票助手',
          image: getAssetPath('media/avatars/sakiko.png'),
          time: new Date().toLocaleTimeString(),
          text: '您好！我是您的AI股票助手小祥。可以帮您查询股票信息、提供投资建议、解答金融问题。请问有什么可以帮您？'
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

    // 查找股票基本信息
    const findStockInfo = (stockCode: string): StockBase | undefined => {
      return stockList.value.find(stock => stock.dm === stockCode)
    }

    // 获取股票实时数据
    const fetchStockData = async (stockCode: string): Promise<StockData | null> => {
      try {
        const response = await axios.get(
            `http://api.biyingapi.com/hsrl/ssjy/${stockCode}/7F8065BE-3BDE-4666-B7EA-369692091C23`
        )
        return response.data
      } catch (error) {
        console.error('获取股票数据失败:', error)
        return null
      }
    }

    // AI分析
    const aiStockAnalysis = async (
        stockCode: string,
        stockData: {
          price: number
          open: number
          high: number
          low: number
          turnoverRate: number
          volume: number
        }
    ): Promise<string> => {
      const messages = [
        {
          role: 'system',
          content: '你是一个专业的股票分析师'
        },
        {
          role: 'user',
          content: `请分析股票${stockCode}的数据:
            当前价: ${stockData.price}
            开盘价: ${stockData.open}
            最高价: ${stockData.high}
            最低价: ${stockData.low}
            换手率: ${stockData.turnoverRate}%
            成交量: ${stockData.volume}
            并提供购买建议
            请以纯文本回复
            `
        }
      ]

      return await chat(messages, import.meta.env.VITE_OPENAI_API_KEY)
    }

    // Markdown 渲染方法
    const renderMarkdown = (text: string) => {
      return marked(text, {
        breaks: true, // 转换换行符
        gfm: true,    // 启用 GitHub Flavored Markdown
      })
    }

    // 添加新消息
    const addNewMessage = async () => {
      if (!newMessageText.value.trim()) return

      messages.value.push({
        type: 'out',
        name: '用户',
        image: getAssetPath('media/avatars/anon.png'),
        time: new Date().toLocaleTimeString(),
        text: newMessageText.value
      })

      const userInput = newMessageText.value.trim()
      newMessageText.value = ''


      // 股票代码匹配
      const stockCodeMatch = userInput.match(/\b(\d{6})\b/)

      try {
        if (stockCodeMatch) {
          const stockCode = stockCodeMatch[1]

          // 获取股票基本信息
          const stockBase = findStockInfo(stockCode)
          if (!stockBase) {
            throw new Error('未找到该股票信息')
          }

          // 获取实时行情数据
          const stockData = await fetchStockData(stockCode)
          if (!stockData) {
            throw new Error('获取股票实时数据失败')
          }



          // AI分析
          const analysis = await aiStockAnalysis(stockCode, {
            price: stockData.p,
            open: stockData.o,
            high: stockData.h,
            low: stockData.l,
            turnoverRate: stockData.hs,
            volume: stockData.v
          })

          messages.value.push({
            type: 'in',
            name: 'AI股票助手',
            image: getAssetPath('media/avatars/sakiko.png'),
            time: new Date().toLocaleTimeString(),
            messageType: 'stock',
            stockInfo: {
              code: stockCode,
              name: stockBase.mc,
              price: stockData.p,
              change: stockData.p - stockData.o,
              changePercent: ((stockData.p - stockData.o) / stockData.o) * 100,
              turnoverRate: stockData.hs,
              volume: stockData.v
            },
            text: analysis
          })

        } else {
          // 普通对话处理
          const response = await chat([
            {
              role: 'system',
              content: '你是一个智能的金融助手'
            },
            {
              role: 'user',
              content: userInput
            }
          ], import.meta.env.VITE_OPENAI_API_KEY)

          messages.value.push({
            type: 'in',
            name: 'AI股票助手',
            image: getAssetPath('media/avatars/sakiko.png'),
            time: new Date().toLocaleTimeString(),
            text: response
          })
        }
      } catch (error) {
        messages.value.push({
          type: 'in',
          name: 'AI股票助手',
          image: getAssetPath('media/avatars/sakiko.png'),
          time: new Date().toLocaleTimeString(),
          text: `抱歉，${error instanceof Error ? error.message : '处理请求时发生错误'}`
        })
      }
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
