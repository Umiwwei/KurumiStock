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
      <!-- 任务进行中（任务接口模式）才显示取消：调 DELETE /v1/tasks/{id}，等服务端补发 cancelled 终态 -->
      <button
          v-if="taskId && sending"
          @click="cancelActiveTask"
          class="btn btn-secondary cancel-button"
          :disabled="cancelling"
      >{{ cancelling ? '正在取消…' : '取消' }}</button>
      <button @click="addNewMessage" class="btn btn-primary" :disabled="sending">发送</button>
    </div>
  </div>
</template>

<script lang="ts">
import { ref, defineComponent, onMounted, onBeforeUnmount } from 'vue'
import { getAssetPath } from "@/core/helpers/assets"
import { useRoute } from 'vue-router'
import {
  AgentServiceError,
  cancelTask,
  createTask,
  getTask,
  listTasks,
  streamChat,
  streamTaskEvents,
} from '@/core/services/AgentService'
import type {
  AgentTaskDetail,
  AgentTaskProgress,
  AgentTaskSnapshot,
  AgentTaskStreamResult,
} from '@/core/services/AgentService'
import { renderSafeMarkdown } from '@/core/helpers/safeMarkdown'
import JwtService from '@/core/services/JwtService'
import {
  AGENT_STOP_NOTES,
  AGENT_TASK_END_NOTES,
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

// sessionStorage 里记的「当前未完成任务」，刷新页面后据此重连/恢复
interface StoredTask {
  taskId: string
  conversationId: string
}

// 增量写入回答的工具：逐个 token 改 reply.text 会让整个列表反复重新渲染 Markdown，攒一帧再更新
interface ReplyWriter {
  append: (delta: string) => void
  // 把攒下的文字立刻写进去（结束/切换事件时调用）
  settle: () => void
  // 丢弃攒下但还没写进去的文字（snapshot 会给出权威内容，不能再追加）
  discard: () => void
}

const ASSISTANT_NAME = '小祥'
const THINKING_STATUS = '正在思考…'
// 未完成任务按用户隔离存放在 sessionStorage（同一标签页刷新后仍在，换账号不会互相恢复）
const TASK_STORAGE_PREFIX = 'kurumi.agent.task'
// 断线自动重连：最多 3 次，间隔 1s / 2s / 4s（指数退避）
const RECONNECT_DELAYS_MS = [1000, 2000, 4000]
// 取消后等终态事件的上限：超过就主动断开事件流，避免界面一直停在「正在取消…」
const CANCEL_TIMEOUT_MS = 10000

export default defineComponent({
  name: 'AIStockAssistant',
  setup() {
    const messages = ref<AIMessage[]>([])
    const newMessageText = ref('')
    const sending = ref(false)
    const cancelling = ref(false)
    // 当前任务的 id：非空说明走的是任务接口（界面据此显示「取消」按钮）
    const taskId = ref<string | null>(null)
    const route = useRoute()
    // 同一个页面里的多轮对话共用一个会话，服务端据此记住上下文
    let conversationId: string | null = null
    let controller: AbortController | null = null
    // 正在进行的回答对应的消息（取消时用来更新状态）
    let activeReply: AIMessage | null = null
    let cancelTimer = 0

    const assistantMessage = (text: string): AIMessage => ({
      type: 'in',
      name: ASSISTANT_NAME,
      image: getAssetPath('media/avatars/sakiko.png'),
      time: new Date().toLocaleTimeString(),
      text,
    })

    const makeReplyWriter = (reply: AIMessage): ReplyWriter => {
      let pending = ''
      let frame = 0
      const flush = () => {
        frame = 0
        if (pending) {
          reply.text += pending
          pending = ''
        }
      }
      return {
        append: (delta: string) => {
          pending += delta
          if (!frame) frame = requestAnimationFrame(flush)
        },
        settle: () => {
          if (frame) cancelAnimationFrame(frame)
          flush()
        },
        discard: () => {
          if (frame) cancelAnimationFrame(frame)
          frame = 0
          pending = ''
        },
      }
    }

    // ---- 未完成任务的持久化（刷新恢复） ----

    const storageKey = (): string =>
      `${TASK_STORAGE_PREFIX}.${JwtService.getUserId() ?? 'anonymous'}`

    const saveStoredTask = (taskIdValue: string, conversationIdValue: string): void => {
      try {
        window.sessionStorage.setItem(
          storageKey(),
          JSON.stringify({ taskId: taskIdValue, conversationId: conversationIdValue }),
        )
      } catch {
        // sessionStorage 不可用（隐私模式/配额）时只是不能刷新恢复，不影响问答
      }
    }

    const loadStoredTask = (): StoredTask | null => {
      try {
        const raw = window.sessionStorage.getItem(storageKey())
        if (!raw) return null
        const parsed = JSON.parse(raw)
        if (
          parsed &&
          typeof parsed.taskId === 'string' &&
          typeof parsed.conversationId === 'string' &&
          parsed.taskId &&
          parsed.conversationId
        ) {
          return { taskId: parsed.taskId, conversationId: parsed.conversationId }
        }
      } catch {
        // 无效 JSON 当作没有记录
      }
      return null
    }

    const clearStoredTask = (): void => {
      try {
        window.sessionStorage.removeItem(storageKey())
      } catch {
        // 忽略
      }
    }

    // ---- 错误文案 ----

    const redirectToSignIn = (): void => {
      // 和 ApiService 的 401 处理一致：清掉失效的令牌，回到登录页
      JwtService.destroyToken()
      window.localStorage.removeItem('user')
      window.location.assign('/sign-in')
    }

    const showTaskError = (code: string, reply: AIMessage, writer: ReplyWriter): void => {
      writer.discard()
      reply.status = ''
      reply.text = agentErrorMessage(code)
      if (code === 'unauthenticated' || code === 'auth_expired') redirectToSignIn()
      if (code === 'task_not_found' || code === 'tasks_disabled') clearStoredTask()
    }

    // 流里的 error 终态：取消/服务重启不是故障，保留已生成内容再补一句说明
    const handleTerminalError = (code: string, reply: AIMessage, writer: ReplyWriter): void => {
      if (code === 'cancelled' || code === 'interrupted') {
        writer.settle()
        reply.status = ''
        const note = AGENT_TASK_END_NOTES[code]
        reply.text = reply.text ? `${reply.text}\n\n${note}` : agentErrorMessage(code)
        return
      }
      showTaskError(code, reply, writer)
    }

    // 重连次数用完：任务还在服务端跑，保留 sessionStorage，刷新页面可以继续接收
    const showLostConnection = (reply: AIMessage, writer: ReplyWriter): void => {
      writer.settle()
      reply.status = ''
      reply.text = reply.text
        ? `${reply.text}\n\n（连接中断，以上是已生成的内容。刷新页面可以继续接收。）`
        : agentErrorMessage('network')
    }

    // progress 事件（任务接口）：「第 N 步 / 已调用工具次数」
    const progressText = (data: AgentTaskProgress): string => {
      const parts: string[] = []
      if (typeof data.step === 'number') parts.push(`第 ${data.step + 1} 步`)
      if (typeof data.toolCalls === 'number' && data.toolCalls > 0) {
        parts.push(`已调用工具 ${data.toolCalls} 次`)
      }
      return parts.length ? `正在处理（${parts.join(' · ')}）…` : THINKING_STATUS
    }

    // ---- 任务事件流 ----

    // 刷新/重连：
    // snapshot.partialAnswer 是服务端已生成内容的权威值，直接用覆盖本地文本；
    // streamTaskEvents 会跳过 seq <= snapshot.lastEventSeq 的回放事件，已显示过的内容不会被重复追加。
    const applySnapshot = (snapshot: AgentTaskSnapshot, reply: AIMessage, writer: ReplyWriter): void => {
      writer.discard()
      reply.text = snapshot.partialAnswer ?? ''
      reply.status =
        snapshot.status === 'queued' || snapshot.status === 'running' ? THINKING_STATUS : ''
      taskId.value = snapshot.taskId
      conversationId = snapshot.conversationId
      saveStoredTask(snapshot.taskId, snapshot.conversationId)
    }

    // 只有 snapshot 是终态、没收到终态事件（任务在断线期间结束）时，用任务详情补全回答和终态文案
    const applyTerminalDetail = (detail: AgentTaskDetail, reply: AIMessage, writer: ReplyWriter): void => {
      conversationId = detail.conversationId
      writer.discard()
      reply.status = ''
      if (detail.status === 'completed') {
        reply.text = detail.answer || reply.text
        const note = detail.stop ? AGENT_STOP_NOTES[detail.stop] : undefined
        if (note) reply.text += `\n\n${note}`
        return
      }
      if (detail.errorCode) {
        handleTerminalError(detail.errorCode, reply, writer)
        return
      }
      reply.text = reply.text || agentErrorMessage(detail.status)
    }

    const restoreTerminalTask = async (taskIdValue: string, reply: AIMessage, writer: ReplyWriter): Promise<void> => {
      try {
        applyTerminalDetail(await getTask(taskIdValue), reply, writer)
      } catch (err) {
        if (err instanceof AgentServiceError) showTaskError(err.code, reply, writer)
      }
    }

    // 指数退避等待；组件卸载（signal.abort）时立刻返回
    const sleep = (ms: number, signal: AbortSignal): Promise<void> =>
      new Promise((resolve) => {
        const timer = window.setTimeout(finish, ms)
        function finish() {
          window.clearTimeout(timer)
          signal.removeEventListener('abort', finish)
          resolve()
        }
        signal.addEventListener('abort', finish)
      })

    type TaskStreamOutcome = 'terminal' | 'aborted' | 'lost'

    /**
     * 消费任务事件流；断线（网络错误/流被提前关闭）时用已收到的 seq 作为 Last-Event-ID 自动重连。
     * 重连去重：每次（重）连接都先收 snapshot，applySnapshot 用服务端权威内容覆盖本地文本；
     * streamTaskEvents 跳过 seq <= snapshot.lastEventSeq 的回放事件，所以不会重复追加已显示内容。
     * 返回 terminal（拿到终态）/ aborted（主动断开）/ lost（重连次数用完，任务可能还在服务端跑）。
     */
    const consumeTask = async (
      taskIdValue: string,
      reply: AIMessage,
      after: number,
      signal: AbortSignal,
      writer: ReplyWriter,
    ): Promise<TaskStreamOutcome> => {
      let seq = after
      let reconnects = 0
      for (;;) {
        let result: AgentTaskStreamResult
        try {
          result = await streamTaskEvents(taskIdValue, {
            after: seq,
            signal,
            onSnapshot: (snapshot) => applySnapshot(snapshot, reply, writer),
            handlers: {
              onMeta: (data) => {
                conversationId = data.conversationId
                saveStoredTask(taskIdValue, data.conversationId)
              },
              onProgress: (data) => {
                reply.status = progressText(data)
              },
              onDelta: (delta) => {
                reply.status = ''
                writer.append(delta)
              },
              onToolCall: (data) => {
                reply.status = `正在${AGENT_TOOL_LABELS[data.name] ?? '查询数据'}…`
              },
              onDone: (data) => {
                writer.settle()
                reply.status = ''
                // 兜底：没有收到任何 delta 时用 done 里的完整回答
                if (!reply.text) reply.text = data.answer
                const note = AGENT_STOP_NOTES[data.stop]
                if (note) reply.text += `\n\n${note}`
              },
              onError: (code) => handleTerminalError(code, reply, writer),
            },
          })
        } catch (err) {
          if (signal.aborted) return 'aborted'
          if (!(err instanceof AgentServiceError)) throw err
          if (err.code === 'aborted') return 'aborted'
          if (err.code === 'network' && reconnects < RECONNECT_DELAYS_MS.length) {
            // 网络断开不是终态：任务在服务端继续执行，带上已收到的 seq 重连
            reconnects += 1
            seq = Math.max(seq, err.lastEventSeq)
            reply.status = `连接中断，正在重连（${reconnects}/${RECONNECT_DELAYS_MS.length}）…`
            await sleep(RECONNECT_DELAYS_MS[reconnects - 1], signal)
            if (signal.aborted) return 'aborted'
            continue
          }
          if (err.code === 'network') {
            showLostConnection(reply, writer)
            return 'lost'
          }
          // 其他建流失败（429 too_many_streams / 404 等）：任务可能还在服务端跑，
          // 保留 sessionStorage；task_not_found / tasks_disabled 由 showTaskError 清掉
          showTaskError(err.code, reply, writer)
          return 'lost'
        }

        seq = result.lastEventSeq
        if (result.aborted) return 'aborted'
        if (result.terminal) {
          // snapshot 显示已终态但没收到终态事件（断线期间结束）：再取一次任务详情补全文案
          if (!result.terminalEvent) await restoreTerminalTask(taskIdValue, reply, writer)
          return 'terminal'
        }
        // 流被服务端正常关闭却没有终态事件：按断线处理，带 Last-Event-ID 继续重连
        reconnects += 1
        if (reconnects > RECONNECT_DELAYS_MS.length) {
          showLostConnection(reply, writer)
          return 'lost'
        }
        reply.status = `连接中断，正在重连（${reconnects}/${RECONNECT_DELAYS_MS.length}）…`
        await sleep(RECONNECT_DELAYS_MS[reconnects - 1], signal)
        if (signal.aborted) return 'aborted'
      }
    }

    // ---- 发送消息 ----

    // 每次提问生成一个幂等键：重复提交/网络重试时后端返回同一个任务，不会执行两次
    const newIdempotencyKey = (): string => {
      try {
        if (window.crypto && typeof window.crypto.randomUUID === 'function') {
          return window.crypto.randomUUID()
        }
      } catch {
        // 非安全上下文没有 randomUUID
      }
      return `${Date.now().toString(16)}-${Math.random().toString(16).slice(2)}`
    }

    // 回退路径：后端没开任务接口（tasks_disabled）时，保持和改造前一致的 /v1/chat 流式对话
    const streamChatFallback = async (
      text: string,
      reply: AIMessage,
      signal: AbortSignal,
      writer: ReplyWriter,
    ): Promise<void> => {
      await streamChat(text, conversationId, {
        onMeta: (data) => {
          conversationId = data.conversationId
        },
        onDelta: (delta) => {
          reply.status = ''
          writer.append(delta)
        },
        onToolCall: (data) => {
          reply.status = `正在${AGENT_TOOL_LABELS[data.name] ?? '查询数据'}…`
        },
        onDone: (data) => {
          writer.settle()
          reply.status = ''
          // 兜底：没有收到任何 delta 时用 done 里的完整回答
          if (!reply.text) reply.text = data.answer
          const note = AGENT_STOP_NOTES[data.stop]
          if (note) reply.text += `\n\n${note}`
        },
        onError: (code) => {
          showTaskError(code, reply, writer)
        },
      }, signal)
    }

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
      reply.status = THINKING_STATUS
      activeReply = reply
      sending.value = true
      cancelling.value = false
      controller = new AbortController()
      const signal = controller.signal
      const writer = makeReplyWriter(reply)

      try {
        let created
        try {
          created = await createTask(text, conversationId, {
            idempotencyKey: newIdempotencyKey(),
            signal,
          })
        } catch (err) {
          if (signal.aborted) return
          if (!(err instanceof AgentServiceError)) throw err
          if (err.code === 'tasks_disabled') {
            // 灰度开关关闭：自动回退到现有的 /v1/chat，行为与改造前完全一致
            clearStoredTask()
            await streamChatFallback(text, reply, signal, writer)
            return
          }
          showTaskError(err.code, reply, writer)
          return
        }
        conversationId = created.conversationId
        taskId.value = created.taskId
        saveStoredTask(created.taskId, created.conversationId)
        const outcome = await consumeTask(created.taskId, reply, 0, signal, writer)
        if (outcome === 'terminal') clearStoredTask()
      } finally {
        writer.settle()
        reply.status = ''
        sending.value = false
        cancelling.value = false
        taskId.value = null
        if (activeReply === reply) activeReply = null
        if (cancelTimer) {
          window.clearTimeout(cancelTimer)
          cancelTimer = 0
        }
        controller = null
      }
    }

    // ---- 取消 ----

    const cancelActiveTask = async () => {
      const currentTaskId = taskId.value
      if (!currentTaskId || cancelling.value) return
      cancelling.value = true
      if (activeReply) activeReply.status = '正在取消…'
      try {
        // 202 已受理；200/409 说明任务已经结束，事件流里的终态事件会负责收尾
        await cancelTask(currentTaskId)
      } catch (err) {
        // 取消失败（例如网络断）：只把错误提示放在状态行，保留已经生成的回答
        cancelling.value = false
        if (err instanceof AgentServiceError && activeReply) {
          activeReply.status = err.code === 'task_not_cancellable' ? '' : agentErrorMessage(err.code)
        }
        return
      }
      // 兜底：正常情况下服务端很快补发 error(cancelled)；迟迟没有终态就主动断流，避免界面停在「正在取消…」
      cancelTimer = window.setTimeout(() => controller?.abort(), CANCEL_TIMEOUT_MS)
    }

    // ---- 刷新恢复 ----

    // 后台消费恢复出来的任务事件流（不阻塞 onMounted）
    const resumeTaskInBackground = (taskIdValue: string, after: number): void => {
      messages.value.push(assistantMessage(''))
      const reply = messages.value[messages.value.length - 1]
      reply.status = '正在恢复未完成的回答…'
      activeReply = reply
      taskId.value = taskIdValue
      sending.value = true
      cancelling.value = false
      controller = new AbortController()
      const signal = controller.signal
      const writer = makeReplyWriter(reply)
      const run = async () => {
        try {
          const outcome = await consumeTask(taskIdValue, reply, after, signal, writer)
          if (outcome === 'terminal') clearStoredTask()
        } catch {
          // consumeTask 内部处理可预期的错误；这里只防未捕获异常
        } finally {
          writer.settle()
          reply.status = ''
          sending.value = false
          cancelling.value = false
          taskId.value = null
          if (activeReply === reply) activeReply = null
          if (cancelTimer) {
            window.clearTimeout(cancelTimer)
            cancelTimer = 0
          }
          controller = null
        }
      }
      void run()
    }

    /**
     * 刷新恢复：sessionStorage 里记着本用户上次未完成的任务。
     * 先查 active 列表确认任务还在跑 → 用事件流重连（from 0，先收 snapshot 恢复已生成内容）；
     * 否则读任务详情：还在跑（列表分页竞态）就从 lastEventSeq 重连，已终态就把最后的回答补回界面；
     * tasks_disabled / task_not_found / 网络不可用 → 清掉记录，当作没有可恢复的任务。
     */
    const restoreTaskOnMount = async (): Promise<boolean> => {
      const stored = loadStoredTask()
      if (!stored) return false

      try {
        const page = await listTasks('active')
        const active =
          page.items.find((item) => item.taskId === stored.taskId) ||
          page.items.find((item) => item.conversationId === stored.conversationId)
        if (active) {
          conversationId = active.conversationId
          saveStoredTask(active.taskId, active.conversationId)
          // 刷新后不知道已经收到哪个 seq：从 0 重连，snapshot.partialAnswer 恢复已生成内容（去重见 applySnapshot）
          resumeTaskInBackground(active.taskId, 0)
          return true
        }

        const detail = await getTask(stored.taskId)
        conversationId = detail.conversationId
        if (detail.status === 'queued' || detail.status === 'running') {
          saveStoredTask(detail.taskId, detail.conversationId)
          resumeTaskInBackground(detail.taskId, detail.lastEventSeq)
          return true
        }
        // 任务在离开页面期间已经结束：把最后回答/终态文案补回界面
        messages.value.push(assistantMessage(''))
        const reply = messages.value[messages.value.length - 1]
        applyTerminalDetail(detail, reply, makeReplyWriter(reply))
        clearStoredTask()
        return true
      } catch (err) {
        // tasks_disabled / task_not_found：记录已经没有意义，清掉；
        // 网络不可用等临时错误保留记录，下次刷新页面还能恢复
        if (
          err instanceof AgentServiceError &&
          (err.code === 'tasks_disabled' || err.code === 'task_not_found')
        ) {
          clearStoredTask()
        }
        return false
      }
    }

    onMounted(async () => {
      let restored = false
      try {
        restored = await restoreTaskOnMount()
      } catch {
        restored = false
      }
      if (restored) return
      messages.value.push(assistantMessage(AGENT_WELCOME))
      const initialQuery = route.query.initialQuery as string
      if (initialQuery) {
        newMessageText.value = initialQuery
        void addNewMessage()
      }
    })

    onBeforeUnmount(() => {
      // 离开页面只断开连接：任务在服务端继续执行，sessionStorage 保留，刷新后还能恢复
      controller?.abort()
      if (cancelTimer) {
        window.clearTimeout(cancelTimer)
        cancelTimer = 0
      }
    })

    // 回答里的文字来自模型（可能夹带新闻、帖子里的内容），用安全的渲染：不输出原始 HTML、不放行危险链接、不加载图片
    const renderMarkdown = (text: string) => renderSafeMarkdown(text)

    return {
      messages,
      newMessageText,
      sending,
      cancelling,
      taskId,
      addNewMessage,
      cancelActiveTask,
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

.message-input .cancel-button {
  margin-right: 8px;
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
