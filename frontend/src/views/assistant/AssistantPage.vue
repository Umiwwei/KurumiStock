<template>
  <div class="assistant">
    <header class="assistant__head">
      <img :src="assistantAvatar" alt="" class="assistant__avatar" />
      <div class="assistant__who">
        <h2>小祥</h2>
        <span
          class="assistant__state"
          :class="{ 'is-busy': sending || restoring }"
        >
          {{
            restoring
              ? "正在恢复上次的回答…"
              : sending
              ? "正在回答…"
              : "在线 · 操作需你核对并确认"
          }}
        </span>
      </div>
      <!-- 用按钮跳转而不是 router-link 套按钮：<a> 里不能再放 <button> -->
      <el-button :icon="Collection" text class="assistant__memory-link" @click="router.push('/memory')"
        >记忆</el-button
      >
    </header>

    <!-- 首次使用的记忆说明（P3 D4）：确认之前助手不会记任何东西 -->
    <section v-if="showMemoryNotice" class="memory-notice" aria-label="记忆说明">
      <div class="memory-notice__body">
        <h3>小祥会记住你的偏好</h3>
        <p class="memory-notice__lead">
          确认之后，小祥会在每轮回答之后记下以后用得上的偏好和事实，下次对话时参考，回答下方会提示「已记住」。
        </p>
        <MemoryScope />
        <p class="memory-notice__lead">
          记住的内容可以在「<router-link to="/memory">助手记忆</router-link>」页面查看、逐条删除或全部清空，也可以在那里关闭记忆。
        </p>
      </div>
      <div class="memory-notice__actions">
        <el-button type="primary" :loading="memoryNoticeBusy" @click="acknowledgeNotice"
          >知道了，开始记忆</el-button
        >
        <el-button :disabled="memoryNoticeBusy" @click="declineMemory">先不用，关闭记忆</el-button>
      </div>
    </section>

    <div ref="scroller" class="assistant__messages">
      <div
        v-for="(message, index) in messages"
        :key="index"
        class="msg"
        :class="message.type === 'in' ? 'msg--in' : 'msg--out'"
      >
        <img
          v-if="message.type === 'in'"
          :src="message.image"
          alt=""
          class="msg__avatar"
        />
        <KcAvatar v-else :name="userName" :size="34" />
        <div class="msg__bubble">
          <div v-if="message.status" class="msg__status">
            <span class="msg__dots"><i /><i /><i /></span>{{ message.status }}
          </div>
          <!-- 模型输出经过 renderSafeMarkdown：转义原始 HTML、只放行安全链接、不加载图片 -->
          <div
            v-if="message.text"
            class="msg__text"
            v-html="renderMarkdown(message.text)"
          ></div>
          <!-- RAG 来源卡片（P2，D5）：只在 done 带回 citations 时出现；全部用插值渲染，不过 v-html -->
          <div
            v-if="message.citations && message.citations.length"
            class="msg__citations"
          >
            <div class="msg__citations-title">参考来源</div>
            <div
              v-for="(citation, citationIndex) in message.citations"
              :key="`${citation.id}-${citationIndex}`"
              class="msg__citation"
            >
              <span class="msg__citation-index">[{{ citationIndex + 1 }}]</span>
              <span class="msg__citation-title">{{ citation.title }}</span>
              <span
                v-if="typeof citation.score === 'number'"
                class="msg__citation-score"
              >
                {{ citation.score.toFixed(2) }}
              </span>
            </div>
          </div>
          <!-- 「已记住」提示（P3 D3）：done 之后按服务端时间拉取本轮新增或修改的记忆，尽力而为 -->
          <div v-if="message.memories && message.memories.length" class="msg__memories">
            <div class="msg__memories-title">
              已记住：
              <router-link to="/memory">管理记忆</router-link>
            </div>
            <div v-for="memory in message.memories" :key="memory.id" class="msg__memory">
              <span class="msg__memory-text">{{ memoryHintText(memory) }}</span>
              <button type="button" class="msg__memory-delete" @click="forgetMemory(message, memory)">
                删除
              </button>
            </div>
          </div>
        </div>
      </div>

      <div v-if="showSuggestions" class="assistant__suggestions">
        <button
          v-for="s in suggestions"
          :key="s"
          type="button"
          class="assistant__suggestion"
          @click="ask(s)"
        >
          {{ s }}
        </button>
      </div>
    </div>

    <PendingActionCards :refresh="pendingRefresh" />

    <form class="assistant__composer" @submit.prevent="send">
      <el-input
        v-model="newMessageText"
        type="textarea"
        :autosize="{ minRows: 1, maxRows: 6 }"
        resize="none"
        placeholder="问问持仓、行情或新闻，Enter 发送，Shift + Enter 换行"
        maxlength="2000"
        @keydown.enter.exact.prevent="send"
      />
      <!-- 任务进行中（任务接口模式）才显示取消：调 DELETE /v1/tasks/{id}，等服务端补发 cancelled 终态 -->
      <el-button
        v-if="taskId && sending"
        :disabled="cancelling"
        @click="cancelActiveTask"
      >
        {{ cancelling ? "正在取消…" : "停止" }}
      </el-button>
      <el-button
        type="primary"
        native-type="submit"
        :icon="Promotion"
        :disabled="sending || restoring || !newMessageText.trim()"
        >发送</el-button
      >
    </form>
  </div>
</template>

<script lang="ts">
import { ref, computed, defineComponent, nextTick, onMounted, onBeforeUnmount, watch } from 'vue'
import { Collection, Promotion } from '@element-plus/icons-vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import KcAvatar from '@/components/ui/KcAvatar.vue'
import MemoryScope from '@/views/assistant/MemoryScope.vue'
import PendingActionCards from '@/views/assistant/PendingActionCards.vue'
import {
  acknowledgeMemoryNotice,
  deleteMemory,
  getMemorySettings,
  listMemories,
  memoryLabel,
  updateMemorySettings,
  type MemoryItem,
  type MemorySettings,
} from '@/api/memory'
import { useAuthStore } from '@/stores/auth'
import { getAssetPath } from "@/core/helpers/assets"
import { useRoute, useRouter } from 'vue-router'
import {
  AgentServiceError,
  cancelTask,
  createTask,
  getTask,
  listTasks,
  reportFirstDelta,
  streamChat,
  streamTaskEvents,
} from '@/core/services/AgentService'
import type {
  AgentCitation,
  AgentTaskCreated,
  AgentTaskDetail,
  AgentTaskProgress,
  AgentTaskSnapshot,
  AgentTaskStreamResult,
} from '@/core/services/AgentService'
import { RECOVERY_NOTICE } from '@/core/services/agent-task-events.mjs'
import { renderSafeMarkdown } from '@/core/helpers/safeMarkdown'
import JwtService from '@/core/services/JwtService'
import {
  AGENT_STOP_NOTES,
  AGENT_SUGGESTIONS,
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
  // RAG 回答的来源（P2，D5）：done.citations 原样保存，渲染成回答下方的来源卡片；没有引用时为空
  citations?: AgentCitation[]
  // 这一轮记下的长期记忆（P3 D3）：done 之后异步拉到才有，渲染成回答下方的「已记住」
  memories?: MemoryItem[]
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
const RESTORING_STATUS = '正在恢复未完成的回答…'
const CANCELLING_STATUS = '正在取消…'
// 未完成任务按用户隔离存放在 sessionStorage（同一标签页刷新后仍在，换账号不会互相恢复）
const TASK_STORAGE_PREFIX = 'kurumi.agent.task'
// 断线自动重连：最多 3 次，间隔 1s / 2s / 4s（指数退避）
const RECONNECT_DELAYS_MS = [1000, 2000, 4000]
// 取消后等终态事件的上限：超过就主动断开事件流，避免界面一直停在「正在取消…」
const CANCEL_TIMEOUT_MS = 10000
// 刷新恢复请求（listTasks/getTask）的上限：agent 服务不可达时不能一直禁用发送
const RESTORE_TIMEOUT_MS = 15000
// 「已记住」提示：记忆在 done 之后才异步抽取，等 3 秒拉一次，没有就再重试 2 次（D3）
const MEMORY_POLL_DELAY_MS = 3000
const MEMORY_POLL_RETRIES = 2

export default defineComponent({
  name: 'AIStockAssistant',
  components: { KcAvatar, MemoryScope, PendingActionCards },
  setup() {
    const messages = ref<AIMessage[]>([])
    const newMessageText = ref('')
    const sending = ref(false)
    const pendingRefresh = ref(0)
    watch(sending, busy => { if (!busy) pendingRefresh.value++ })
    // 用户发出这条消息的时刻；收到首个 delta 后清空。恢复上次的任务时不算：那不是这次等待的时间
    let firstDeltaStartedAt: number | null = null
    const markFirstDelta = () => {
      if (firstDeltaStartedAt === null) return
      reportFirstDelta(performance.now() - firstDeltaStartedAt)
      firstDeltaStartedAt = null
    }
    const cancelling = ref(false)
    // 刷新恢复进行中：期间禁止发送，否则用户的新消息会和恢复出来的事件流并发，
    // 两个 consumeTask 同时改 controller/activeReply/taskId（取消按钮甚至可能取消错任务）
    const restoring = ref(false)
    // 当前任务的 id：非空说明走的是任务接口（界面据此显示「取消」按钮）
    const taskId = ref<string | null>(null)
    const route = useRoute()
    const router = useRouter()
    // 同一个页面里的多轮对话共用一个会话，服务端据此记住上下文
    let conversationId: string | null = null
    let controller: AbortController | null = null
    // 正在进行的回答对应的消息（取消时用来更新状态）
    let activeReply: AIMessage | null = null
    let cancelTimer = 0
    // 组件生命周期：卸载后中止恢复请求/事件流，避免页面外继续跑
    const lifecycle = new AbortController()
    let disposed = false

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

    // 有没有要恢复的任务在 setup 阶段就能确定：从首帧起就禁用发送，堵住 onMounted 前的点击窗口
    restoring.value = loadStoredTask() !== null

    // ---- 错误文案 ----

    const redirectToSignIn = (): void => {
      // 和 ApiService 的 401 处理一致：清掉失效的令牌，回到登录页
      JwtService.destroyToken()
      window.localStorage.removeItem('user')
      window.location.assign('/sign-in')
    }

    // 取消期间不让 progress/delta/snapshot 把状态行从「正在取消…」改回去
    const setReplyStatus = (reply: AIMessage, text: string): void => {
      if (!cancelling.value) reply.status = text
    }

    // 任务路径的错误提示：已经生成过内容时保留，只在末尾追加说明
    // （task_timeout / task_budget_exhausted 这类「回答没写完」的错误不该把内容整体替换掉）
    const showTaskError = (code: string, reply: AIMessage, writer: ReplyWriter): void => {
      writer.settle()
      reply.status = ''
      const message = agentErrorMessage(code)
      reply.text = reply.text ? `${reply.text}\n\n${message}` : message
      if (code === 'unauthenticated' || code === 'auth_expired') redirectToSignIn()
      if (code === 'task_not_found' || code === 'tasks_disabled') clearStoredTask()
    }

    // 回退路径（/v1/chat）保持改造前的错误展示：直接用错误文案替换回答
    const showChatError = (code: string, reply: AIMessage, writer: ReplyWriter): void => {
      writer.discard()
      reply.status = ''
      reply.text = agentErrorMessage(code)
      if (code === 'unauthenticated' || code === 'auth_expired') redirectToSignIn()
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

    // 取消兜底超时后主动断流（等不到 cancelled 终态事件）时的收尾说明
    const appendCancelPendingNote = (reply: AIMessage, writer: ReplyWriter): void => {
      writer.settle()
      reply.status = ''
      const note = '（已请求取消，服务端可能还在收尾；刷新页面可以查看最终状态。）'
      reply.text = reply.text ? `${reply.text}\n\n${note}` : agentErrorMessage('cancelled')
    }

    // progress 事件（任务接口）：「第 N 步 · 已调用工具 M 次」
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
      taskId.value = snapshot.taskId
      conversationId = snapshot.conversationId
      saveStoredTask(snapshot.taskId, snapshot.conversationId)
      if (snapshot.status === 'queued' || snapshot.status === 'running') {
        // 用 snapshot 里的工具调用次数恢复进度提示，重连后不用等下一次 progress 事件
        const toolCount = Array.isArray(snapshot.toolCalls) ? snapshot.toolCalls.length : 0
        setReplyStatus(reply, toolCount > 0 ? `正在处理（已调用工具 ${toolCount} 次）…` : THINKING_STATUS)
      } else {
        setReplyStatus(reply, '')
      }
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

    // 返回是否成功读到任务详情（调用方据此决定是否还要显示 task_not_found）
    const restoreTerminalTask = async (
      taskIdValue: string,
      reply: AIMessage,
      writer: ReplyWriter,
      signal?: AbortSignal,
    ): Promise<boolean> => {
      try {
        applyTerminalDetail(await getTask(taskIdValue, { signal }), reply, writer)
        return true
      } catch (err) {
        if (err instanceof AgentServiceError && err.code === 'aborted') return false
        if (err instanceof AgentServiceError) showTaskError(err.code, reply, writer)
        return false
      }
    }

    // 指数退避等待；signal 已经 abort 时立刻返回，组件卸载/取消不用再等满延迟
    const sleep = (ms: number, signal: AbortSignal): Promise<void> => {
      if (signal.aborted) return Promise.resolve()
      return new Promise((resolve) => {
        const timer = window.setTimeout(finish, ms)
        function finish() {
          window.clearTimeout(timer)
          signal.removeEventListener('abort', finish)
          resolve()
        }
        signal.addEventListener('abort', finish)
      })
    }

    // 把任务自己的 controller 和组件生命周期 signal 合成一个（AbortSignal.any 在目标浏览器里不一定有）
    const combineSignals = (signals: AbortSignal[]): { signal: AbortSignal; dispose: () => void } => {
      const combined = new AbortController()
      const onAbort = () => combined.abort()
      for (const signal of signals) {
        if (signal.aborted) {
          combined.abort()
          break
        }
        signal.addEventListener('abort', onAbort)
      }
      return {
        signal: combined.signal,
        dispose: () => {
          for (const signal of signals) signal.removeEventListener('abort', onAbort)
        },
      }
    }

    type TaskStreamOutcome = 'terminal' | 'aborted' | 'lost'

    /**
     * 消费任务事件流；断线（网络错误）时用已收到的 seq 作为 Last-Event-ID 自动重连。
     * 重连去重：每次（重）连接都先收 snapshot，applySnapshot 用服务端权威内容覆盖本地文本；
     * streamTaskEvents 跳过 seq <= snapshot.lastEventSeq 的回放事件，所以不会重复追加已显示内容。
     * 返回 terminal（拿到终态）/ aborted（主动断开）/ lost（重连次数用完，任务可能还在服务端跑）。
     * 不会抛异常：可预期的错误都在这里转成文案。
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
      // 服务重启后任务被恢复（ADR 0029 F2）：到第一段新内容出现之前，状态栏一直提示，不被 progress 冲掉
      let recovered = false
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
                setReplyStatus(reply, recovered ? RECOVERY_NOTICE : progressText(data))
              },
              onRecovered: () => {
                recovered = true
                setReplyStatus(reply, RECOVERY_NOTICE)
              },
              // 重启前推送过的部分回答作废：清空已显示的文字，之后的 delta 从空开始累积（最终回答以 done 为准）
              onAnswerReset: () => {
                writer.discard()
                reply.text = ''
                recovered = true
                setReplyStatus(reply, RECOVERY_NOTICE)
              },
              onDelta: (delta) => {
                markFirstDelta()
                recovered = false
                setReplyStatus(reply, '')
                writer.append(delta)
              },
              onToolCall: (data) => {
                setReplyStatus(reply, `正在${AGENT_TOOL_LABELS[data.name] ?? '查询数据'}…`)
              },
              onDone: (data) => {
                writer.settle()
                reply.status = ''
                // 兜底：没有收到任何 delta 时用 done 里的完整回答
                if (!reply.text) reply.text = data.answer
                // RAG（P2）：done.citations 是可选字段，没有时保持 undefined（界面不出现来源卡片）
                if (data.citations?.length) reply.citations = data.citations
                const note = AGENT_STOP_NOTES[data.stop]
                if (note) reply.text += `\n\n${note}`
                void collectMemories(reply)
              },
              onError: (code) => handleTerminalError(code, reply, writer),
            },
          })
        } catch (err) {
          if (signal.aborted) return 'aborted'
          if (!(err instanceof AgentServiceError)) {
            // handlers/渲染回调抛错不是网络问题：不重连，按内部错误提示
            showTaskError('internal', reply, writer)
            return 'terminal'
          }
          if (err.code === 'aborted') return 'aborted'
          if (err.code === 'task_not_found') {
            // 任务恰好在 active 列表/建流之间结束（或已过期）：先试一次详情，能读到就恢复最终回答
            if (await restoreTerminalTask(taskIdValue, reply, writer, signal)) return 'terminal'
            showTaskError('task_not_found', reply, writer)
            return 'lost'
          }
          if (err.code === 'network' && reconnects < RECONNECT_DELAYS_MS.length) {
            // 网络断开不是终态：任务在服务端继续执行，带上已收到的 seq 重连
            reconnects += 1
            seq = Math.max(seq, err.lastEventSeq)
            setReplyStatus(reply, `连接中断，正在重连（${reconnects}/${RECONNECT_DELAYS_MS.length}）…`)
            await sleep(RECONNECT_DELAYS_MS[reconnects - 1], signal)
            if (signal.aborted) return 'aborted'
            continue
          }
          if (err.code === 'network') {
            showLostConnection(reply, writer)
            return 'lost'
          }
          // 其他建流失败（429 too_many_streams / 500 等）：任务可能还在服务端跑，保留 sessionStorage；
          // task_not_found / tasks_disabled 由 showTaskError 清掉
          showTaskError(err.code, reply, writer)
          return 'lost'
        }

        if (result.aborted) return 'aborted'
        // 正常返回时 streamTaskEvents 保证 terminal=true：
        // 「连接关闭但没有终态」已在那边转成 network 异常，所以这里不需要第二条重连路径
        if (!result.terminalEvent) await restoreTerminalTask(taskIdValue, reply, writer, signal)
        return 'terminal'
      }
    }

    // ---- 长期记忆（P3）：首次说明、「已记住」提示 ----

    // 拉不到设置（接口不可用）时为 null：不显示说明，也不拉取「已记住」
    const memorySettings = ref<MemorySettings | null>(null)
    const memoryNoticeBusy = ref(false)
    const showMemoryNotice = computed(
      () => !!memorySettings.value?.enabled && !memorySettings.value.noticeAcknowledgedAt,
    )
    // 只有开启且确认过说明时 Agent 才会抽取，其他情况不用拉
    const memoryActive = (): boolean =>
      !!memorySettings.value?.enabled && !!memorySettings.value.noticeAcknowledgedAt
    // 下一次拉取的 updatedSince：总是上一次列表响应里的 serverTime（数据库时钟），不用浏览器时钟
    let memoryCursor: string | null = null
    // 已经提示过的「id@updatedAt」：拉取区间首尾相接（含边界），同一条不重复提示
    const shownMemories = new Set<string>()
    // 同一时刻只有一轮在拉：上一轮还在等的时候新一轮 done 了，就停掉上一轮，免得两轮交替改 memoryCursor
    let memoryPoll: AbortController | null = null

    const loadMemoryState = async (): Promise<void> => {
      try {
        memorySettings.value = await getMemorySettings()
        if (memoryActive()) memoryCursor = (await listMemories(undefined, lifecycle.signal)).serverTime
      } catch {
        // 记忆接口不可用不影响对话：不显示说明，也不提示「已记住」
      }
    }

    const acknowledgeNotice = async (): Promise<void> => {
      memoryNoticeBusy.value = true
      try {
        memorySettings.value = await acknowledgeMemoryNotice()
        // 从确认这一刻起才会记，取一次服务端时间作为起点
        memoryCursor = (await listMemories(undefined, lifecycle.signal)).serverTime
      } catch {
        if (!memorySettings.value?.noticeAcknowledgedAt) ElMessage.error('保存失败，请重试')
      } finally {
        memoryNoticeBusy.value = false
      }
    }

    // 还没确认过说明，所以不会有已记住的内容，直接关闭即可，不用问保留还是删除
    const declineMemory = async (): Promise<void> => {
      memoryNoticeBusy.value = true
      try {
        memorySettings.value = await updateMemorySettings(false)
        ElMessage.success('已关闭记忆，可以在「助手记忆」页面重新开启')
      } catch {
        ElMessage.error('关闭失败，请重试')
      } finally {
        memoryNoticeBusy.value = false
      }
    }

    // 这一轮之后拉取新增或修改的记忆，挂到回答下方；全程不抛异常，失败就不提示
    const collectMemories = async (reply: AIMessage): Promise<void> => {
      if (!memoryActive()) return
      memoryPoll?.abort()
      const poll = new AbortController()
      memoryPoll = poll
      const combined = combineSignals([poll.signal, lifecycle.signal])
      const signal = combined.signal
      try {
        // 打开页面时没拿到起点：现在取一次。这一轮的抽取在 done 之后才开始，所以不会漏掉
        if (!memoryCursor) memoryCursor = (await listMemories(undefined, signal)).serverTime
        for (let attempt = 0; attempt <= MEMORY_POLL_RETRIES; attempt += 1) {
          await sleep(MEMORY_POLL_DELAY_MS, signal)
          if (signal.aborted) return
          const page = await listMemories(memoryCursor ?? undefined, signal)
          memoryCursor = page.serverTime
          const fresh = page.items.filter((m) => !shownMemories.has(`${m.id}@${m.updatedAt}`))
          if (fresh.length) {
            fresh.forEach((m) => shownMemories.add(`${m.id}@${m.updatedAt}`))
            reply.memories = [...(reply.memories ?? []), ...fresh]
            return
          }
        }
      } catch {
        // 拉不到不影响对话，管理页照样能看到
      } finally {
        combined.dispose()
        if (memoryPoll === poll) memoryPoll = null
      }
    }

    const memoryHintText = (memory: MemoryItem): string =>
      memory.kind === 'profile' ? `${memoryLabel(memory)}：${memory.content}` : memory.content

    const forgetMemory = async (message: AIMessage, memory: MemoryItem): Promise<void> => {
      const ok = await ElMessageBox.confirm(`删除「${memory.content}」？删除后不能恢复。`, '删除记忆', {
        type: 'warning',
        confirmButtonText: '删除',
        cancelButtonText: '取消',
      }).catch(() => false)
      if (!ok) return
      try {
        await deleteMemory(memory.id)
      } catch (err) {
        // 404：已经删掉了（例如在管理页），照样从提示里去掉
        if ((err as { response?: { status?: number } }).response?.status !== 404) {
          ElMessage.error('删除失败')
          return
        }
      }
      message.memories = (message.memories ?? []).filter((m) => m.id !== memory.id)
      ElMessage.success('已删除')
    }

    // ---- 发送消息 ----

    // 幂等键必须是随机的：优先 crypto.randomUUID，退化到 getRandomValues，最后才用时间 + Math.random
    const newIdempotencyKey = (): string => {
      try {
        if (window.crypto && typeof window.crypto.randomUUID === 'function') {
          return window.crypto.randomUUID()
        }
      } catch {
        // 非安全上下文没有 randomUUID
      }
      try {
        const bytes = new Uint8Array(16)
        window.crypto.getRandomValues(bytes)
        return Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('')
      } catch {
        // 极端环境没有 crypto
      }
      return `${Date.now().toString(16)}-${Math.random().toString(16).slice(2)}`
    }

    // createTask 网络失败重试一次：请求可能已到达服务端、只是响应丢了，
    // 复用同一个幂等键，服务端会返回同一个任务（不会重复执行）
    const createTaskWithRetry = async (
      text: string,
      conversationIdValue: string | null,
      idempotencyKey: string,
      signal: AbortSignal,
    ): Promise<AgentTaskCreated> => {
      try {
        return await createTask(text, conversationIdValue, { idempotencyKey, signal })
      } catch (err) {
        if (!(err instanceof AgentServiceError) || err.code !== 'network' || signal.aborted) throw err
        return createTask(text, conversationIdValue, { idempotencyKey, signal })
      }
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
          markFirstDelta()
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
          // RAG（P2）：done.citations 是可选字段，没有时保持 undefined（界面不出现来源卡片）
          if (data.citations?.length) reply.citations = data.citations
          const note = AGENT_STOP_NOTES[data.stop]
          if (note) reply.text += `\n\n${note}`
          void collectMemories(reply)
        },
        onError: (code) => {
          showChatError(code, reply, writer)
        },
      }, signal)
    }

    const addNewMessage = async () => {
      const text = newMessageText.value.trim()
      if (!text || sending.value || restoring.value) return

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
      firstDeltaStartedAt = performance.now()
      sending.value = true
      cancelling.value = false
      controller = new AbortController()
      const signal = controller.signal
      const writer = makeReplyWriter(reply)

      try {
        let created: AgentTaskCreated
        try {
          created = await createTaskWithRetry(text, conversationId, newIdempotencyKey(), signal)
        } catch (err) {
          if (signal.aborted) return
          if (!(err instanceof AgentServiceError)) throw err
          if (err.code === 'tasks_disabled') {
            // 灰度开关关闭：自动回退到现有的 /v1/chat，行为与改造前完全一致。
            // 不清理 sessionStorage：里面可能是另一个更早的未完成任务，不该因为这次回退被删掉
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
        if (outcome === 'terminal') {
          clearStoredTask()
        } else if (outcome === 'aborted' && cancelling.value) {
          // 取消兜底超时后主动断流：给用户一句说明，内容保留
          appendCancelPendingNote(reply, writer)
        }
      } finally {
        // 一个字都没收到就失败或取消时清空，免得之后恢复任务时被当成这次的等待时间
        firstDeltaStartedAt = null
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
      if (activeReply) activeReply.status = CANCELLING_STATUS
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

    // 后台消费恢复出来的任务事件流（不阻塞 onMounted）；返回是否成功启动
    const resumeTaskInBackground = (taskIdValue: string, after: number): boolean => {
      // 卸载竞态：恢复请求返回时组件可能已经不在了，不要再启动无法取消的事件流
      if (disposed || lifecycle.signal.aborted) return false
      messages.value.push(assistantMessage(''))
      const reply = messages.value[messages.value.length - 1]
      reply.status = RESTORING_STATUS
      activeReply = reply
      taskId.value = taskIdValue
      sending.value = true
      cancelling.value = false
      controller = new AbortController()
      // 任务自己的 controller（取消按钮/卸载）和组件生命周期 signal 任一触发都中止事件流
      const combined = combineSignals([controller.signal, lifecycle.signal])
      const writer = makeReplyWriter(reply)
      const run = async () => {
        try {
          const outcome = await consumeTask(taskIdValue, reply, after, combined.signal, writer)
          if (outcome === 'terminal') {
            clearStoredTask()
          } else if (outcome === 'aborted' && cancelling.value) {
            appendCancelPendingNote(reply, writer)
          }
        } catch {
          // consumeTask 内部处理可预期的错误；这里只防未捕获异常
        } finally {
          combined.dispose()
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
      return true
    }

    /**
     * 刷新恢复：sessionStorage 里记着本用户上次未完成的任务。
     * 先查 active 列表确认任务还在跑 → 用事件流重连（snapshot.partialAnswer 恢复已生成内容）；
     * 否则读任务详情：还在跑（列表分页竞态）就从 lastEventSeq 重连，已终态就把最后的回答补回界面；
     * tasks_disabled / task_not_found → 清掉记录；登录过期 → 回登录页；其他错误保留记录下次再试。
     */
    const restoreTaskOnMount = async (): Promise<boolean> => {
      const stored = loadStoredTask()
      if (!stored) return false
      const restore = new AbortController()
      const combined = combineSignals([restore.signal, lifecycle.signal])
      const signal = combined.signal
      const timeout = window.setTimeout(() => restore.abort(), RESTORE_TIMEOUT_MS)

      try {
        const page = await listTasks('active', { signal })
        if (disposed || signal.aborted) return false
        const active =
          page.items.find((item) => item.taskId === stored.taskId) ||
          page.items.find((item) => item.conversationId === stored.conversationId)
        if (active) {
          conversationId = active.conversationId
          saveStoredTask(active.taskId, active.conversationId)
          // 用列表里的 lastEventSeq 作为 after：snapshot.partialAnswer 负责回填内容，
          // 不需要让服务端从任务开始回放全部历史事件
          return resumeTaskInBackground(active.taskId, active.lastEventSeq)
        }

        const detail = await getTask(stored.taskId, { signal })
        if (disposed || signal.aborted) return false
        conversationId = detail.conversationId
        if (detail.status === 'queued' || detail.status === 'running') {
          saveStoredTask(detail.taskId, detail.conversationId)
          return resumeTaskInBackground(detail.taskId, detail.lastEventSeq)
        }
        // 任务在离开页面期间已经结束：把最后回答/终态文案补回界面
        messages.value.push(assistantMessage(''))
        const reply = messages.value[messages.value.length - 1]
        applyTerminalDetail(detail, reply, makeReplyWriter(reply))
        clearStoredTask()
        return true
      } catch (err) {
        if (disposed || signal.aborted) return false
        if (err instanceof AgentServiceError) {
          if (err.code === 'tasks_disabled' || err.code === 'task_not_found') clearStoredTask()
          if (err.code === 'unauthenticated' || err.code === 'auth_expired') redirectToSignIn()
        }
        return false
      } finally {
        window.clearTimeout(timeout)
        combined.dispose()
      }
    }

    onMounted(async () => {
      // 和刷新恢复并行：记忆接口慢或不可用都不耽误对话
      void loadMemoryState()
      let restored = false
      try {
        restored = await restoreTaskOnMount()
      } catch {
        restored = false
      } finally {
        // 恢复流程（含 listTasks/getTask 的网络往返）结束，允许用户发送
        restoring.value = false
      }
      const initialQuery = route.query.initialQuery as string
      if (restored) {
        // 恢复期间带来的 initialQuery 不能静默丢掉：填进输入框，由用户决定是否发送
        if (initialQuery) newMessageText.value = initialQuery
        return
      }
      messages.value.push(assistantMessage(AGENT_WELCOME))
      if (initialQuery) {
        newMessageText.value = initialQuery
        void addNewMessage()
      }
    })

    onBeforeUnmount(() => {
      // 标记卸载：恢复请求/事件流在 await 返回后不再启动；任务在服务端继续执行，sessionStorage 保留
      disposed = true
      lifecycle.abort()
      controller?.abort()
      if (cancelTimer) {
        window.clearTimeout(cancelTimer)
        cancelTimer = 0
      }
    })

    // 回答里的文字来自模型（可能夹带新闻、帖子里的内容），用安全的渲染：不输出原始 HTML、不放行危险链接、不加载图片
    const renderMarkdown = (text: string) => renderSafeMarkdown(text)

    // 新消息和流式输出时滚到底部；用户往上翻看历史时不打扰
    const scroller = ref<HTMLElement | null>(null)
    let stickToBottom = true
    const onScroll = () => {
      const el = scroller.value
      if (el) stickToBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 80
    }
    watch(
      // 「已记住」在回答结束几秒后才出现，也要滚到能看见
      () => messages.value.map((m) => `${m.text.length}${m.status ?? ''}:${m.memories?.length ?? 0}`).join('|'),
      async () => {
        await nextTick()
        const el = scroller.value
        if (el && stickToBottom) el.scrollTop = el.scrollHeight
      }
    )
    onMounted(() => scroller.value?.addEventListener('scroll', onScroll, { passive: true }))
    onBeforeUnmount(() => scroller.value?.removeEventListener('scroll', onScroll))

    const auth = useAuthStore()
    const userName = computed(() => auth.user.name || '我')
    // 只有欢迎语、还没开始对话时给示例问题
    const showSuggestions = computed(
      () => !sending.value && !restoring.value && messages.value.every((m) => m.type === 'in' && !m.status)
    )
    // 自己发消息时总要看到它，即使之前往上翻过历史
    const send = () => {
      stickToBottom = true
      void addNewMessage()
    }
    const ask = (text: string) => {
      newMessageText.value = text
      send()
    }

    return {
      messages,
      pendingRefresh,
      newMessageText,
      sending,
      restoring,
      cancelling,
      taskId,
      addNewMessage,
      send,
      cancelActiveTask,
      renderMarkdown,
      scroller,
      userName,
      showSuggestions,
      ask,
      showMemoryNotice,
      memoryNoticeBusy,
      acknowledgeNotice,
      declineMemory,
      memoryHintText,
      forgetMemory,
      Collection,
      router,
      suggestions: AGENT_SUGGESTIONS,
      assistantAvatar: getAssetPath('media/avatars/sakiko.png'),
      Promotion,
    }
  }
})
</script>

<style scoped lang="scss">
.assistant {
  display: flex;
  flex-direction: column;
  height: calc(100vh - var(--kc-header-height) - 48px - 50px);
  min-height: 480px;
  background: var(--kc-surface);
  border: 1px solid var(--kc-border);
  border-radius: var(--kc-radius);
  box-shadow: var(--kc-shadow);
  overflow: hidden;

  &__head {
    display: flex;
    align-items: center;
    gap: 12px;
    padding: 14px 20px;
    border-bottom: 1px solid var(--kc-border);
  }

  &__avatar {
    width: 40px;
    height: 40px;
    border-radius: 50%;
    object-fit: cover;
  }

  &__who h2 {
    font-size: 15px;
  }

  &__state {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    font-size: 12px;
    color: var(--kc-text-muted);

    &::before {
      content: "";
      width: 7px;
      height: 7px;
      border-radius: 50%;
      background: var(--kc-brand);
    }

    &.is-busy::before {
      background: var(--kc-warning);
    }
  }

  &__memory-link {
    margin-left: auto;
  }

  &__messages {
    flex: 1;
    min-height: 0;
    overflow-y: auto;
    padding: 24px 20px;
    background: var(--kc-surface-muted);
  }

  &__suggestions {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    margin: 4px 0 0 46px;
  }

  &__suggestion {
    padding: 8px 14px;
    border: 1px solid var(--kc-border-strong);
    border-radius: 18px;
    background: var(--kc-surface);
    color: var(--kc-text);
    font: inherit;
    font-size: 13px;
    cursor: pointer;
    transition: border-color 0.15s, color 0.15s;

    &:hover {
      border-color: var(--kc-brand);
      color: var(--kc-brand);
    }
  }

  &__composer {
    display: flex;
    align-items: flex-end;
    gap: 8px;
    padding: 14px 20px;
    border-top: 1px solid var(--kc-border);

    .el-button {
      margin: 0;
      height: 36px;
    }

    :deep(.el-textarea__inner) {
      padding: 8px 12px;
      line-height: 20px;
      box-shadow: 0 0 0 1px var(--kc-border-strong) inset;
    }
  }
}

.msg {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  margin-bottom: 18px;

  &--out {
    flex-direction: row-reverse;
  }

  &__avatar {
    width: 34px;
    height: 34px;
    border-radius: 50%;
    object-fit: cover;
    flex-shrink: 0;
  }

  &__bubble {
    max-width: min(720px, 78%);
    padding: 10px 14px;
    border-radius: 4px 14px 14px 14px;
    background: var(--kc-surface);
    border: 1px solid var(--kc-border);
    line-height: 1.65;
    overflow-wrap: anywhere;
  }

  &--out &__bubble {
    border-radius: 14px 4px 14px 14px;
    background: var(--kc-brand);
    border-color: var(--kc-brand);
    color: #fff;
  }

  &__status {
    display: flex;
    align-items: center;
    gap: 8px;
    font-size: 13px;
    color: var(--kc-text-muted);
  }

  &__status + &__text {
    margin-top: 6px;
  }

  &__dots {
    display: inline-flex;
    gap: 3px;

    i {
      width: 5px;
      height: 5px;
      border-radius: 50%;
      background: var(--kc-brand);
      animation: kc-dot 1s infinite ease-in-out;

      &:nth-child(2) {
        animation-delay: 0.15s;
      }

      &:nth-child(3) {
        animation-delay: 0.3s;
      }
    }
  }

  // Markdown 渲染出来的内容
  &__text {
    :deep(p) {
      margin: 0 0 8px;

      &:last-child {
        margin-bottom: 0;
      }
    }

    :deep(ul),
    :deep(ol) {
      margin: 4px 0 8px;
      padding-left: 20px;
    }

    :deep(h1),
    :deep(h2),
    :deep(h3) {
      margin: 12px 0 6px;
      font-size: 15px;
      color: inherit;
    }

    :deep(code) {
      padding: 1px 5px;
      border-radius: 4px;
      background: var(--kc-surface-hover);
      font-size: 0.92em;
    }

    :deep(pre) {
      padding: 10px 12px;
      border-radius: var(--kc-radius-sm);
      background: var(--kc-surface-hover);
      overflow-x: auto;

      code {
        padding: 0;
        background: none;
      }
    }

    :deep(blockquote) {
      margin: 6px 0;
      padding-left: 10px;
      border-left: 3px solid var(--kc-border-strong);
      color: var(--kc-text-muted);
    }

    :deep(table) {
      border-collapse: collapse;
      margin: 6px 0;
      font-size: 13px;
    }

    :deep(th),
    :deep(td) {
      padding: 4px 10px;
      border: 1px solid var(--kc-border);
    }
  }

  &--out &__text :deep(a) {
    color: #fff;
    text-decoration: underline;
  }

  &__citations {
    margin-top: 10px;
    padding-top: 8px;
    border-top: 1px dashed var(--kc-border-strong);
    font-size: 12px;
    color: var(--kc-text-muted);
  }

  &__citations-title {
    margin-bottom: 4px;
    font-weight: 600;
  }

  &__citation {
    display: flex;
    align-items: baseline;
    gap: 6px;
  }

  &__citation-index,
  &__citation-score {
    flex-shrink: 0;
    color: var(--kc-text-faint);
  }

  &__citation-title {
    flex: 1;
  }
}

.msg__memories {
  margin-top: 10px;
  padding-top: 8px;
  border-top: 1px dashed var(--kc-border-strong);
  font-size: 12px;
  color: var(--kc-text-muted);
}

.msg__memories-title {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 4px;
  font-weight: 600;

  a {
    font-weight: 400;
  }
}

.msg__memory {
  display: flex;
  align-items: baseline;
  gap: 8px;
}

.msg__memory-text {
  flex: 1;
}

.msg__memory-delete {
  flex-shrink: 0;
  padding: 0;
  border: 0;
  background: none;
  color: var(--kc-text-faint);
  font: inherit;
  cursor: pointer;

  &:hover {
    color: var(--kc-danger);
  }
}

// 说明正文太长时只滚动正文，确认按钮始终看得到
.memory-notice {
  display: flex;
  flex-direction: column;
  gap: 10px;
  flex-shrink: 0;
  max-height: 55%;
  padding: 14px 20px;
  border-bottom: 1px solid var(--kc-border);
  background: var(--kc-brand-soft);

  &__body {
    display: grid;
    gap: 8px;
    min-height: 0;
    overflow-y: auto;

    h3 {
      font-size: 14px;
    }
  }

  &__lead {
    font-size: 13px;
    color: var(--kc-text-muted);
    line-height: 1.7;
  }

  &__actions {
    display: flex;
    flex-wrap: wrap;
    flex-shrink: 0;
    gap: 8px;

    .el-button {
      margin: 0;
    }
  }
}

@keyframes kc-dot {
  0%,
  80%,
  100% {
    opacity: 0.3;
    transform: translateY(0);
  }
  40% {
    opacity: 1;
    transform: translateY(-3px);
  }
}

@media (max-width: 767px) {
  .assistant {
    height: calc(100vh - var(--kc-header-height) - 32px - 50px);

    &__messages {
      padding: 16px 12px;
    }

    &__suggestions {
      margin-left: 0;
    }

    &__composer {
      padding: 12px;
    }
  }

  .msg__bubble {
    max-width: 85%;
  }
}
</style>
