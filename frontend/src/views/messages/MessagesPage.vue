<template>
  <div class="messenger">
    <!-- 联系人 -->
    <aside
      class="messenger__contacts"
      :class="{ 'is-hidden-mobile': !!active }"
    >
      <div class="messenger__contacts-head">
        <el-input
          v-model="keyword"
          :prefix-icon="Search"
          placeholder="搜索好友"
          clearable
        />
        <el-tooltip content="添加好友">
          <el-button :icon="Plus" circle @click="addOpen = true" />
        </el-tooltip>
      </div>

      <button
        v-if="requests.length"
        type="button"
        class="messenger__requests"
        @click="requestsOpen = true"
      >
        <el-icon><Bell /></el-icon>
        <span>{{ requests.length }} 条好友申请待处理</span>
        <el-icon><ArrowRight /></el-icon>
      </button>

      <el-scrollbar class="messenger__contact-list">
        <div v-if="loadingFriends" class="messenger__hint">加载中…</div>
        <el-empty
          v-else-if="!filteredFriends.length"
          :description="friends.length ? '没有匹配的好友' : '还没有好友'"
          :image-size="70"
        >
          <el-button
            v-if="!friends.length"
            type="primary"
            @click="addOpen = true"
            >添加好友</el-button
          >
        </el-empty>
        <button
          v-for="f in filteredFriends"
          :key="f.friendId"
          type="button"
          class="contact"
          :class="{ 'is-active': active?.friendId === f.friendId }"
          @click="openChat(f)"
        >
          <KcAvatar
            :name="usernameOf(f.friendId)"
            :src="avatarOf(f.friendId)"
            :size="40"
          />
          <div class="contact__text">
            <strong>{{ displayName(f) }}</strong>
            <span>@{{ usernameOf(f.friendId) }}</span>
          </div>
        </button>
      </el-scrollbar>
    </aside>

    <!-- 对话 -->
    <section class="messenger__chat" :class="{ 'is-hidden-mobile': !active }">
      <template v-if="active">
        <header class="chat-head">
          <el-button
            class="chat-head__back"
            :icon="ArrowLeft"
            text
            circle
            @click="active = null"
          />
          <KcAvatar
            :name="usernameOf(active.friendId)"
            :src="avatarOf(active.friendId)"
            :size="38"
          />
          <div class="chat-head__who">
            <strong>{{ displayName(active) }}</strong>
            <span>@{{ usernameOf(active.friendId) }}</span>
          </div>
          <el-tooltip content="刷新消息">
            <el-button
              :icon="Refresh"
              text
              circle
              :loading="loadingMessages"
              @click="loadMessages"
            />
          </el-tooltip>
          <el-dropdown trigger="click" @command="onFriendCommand">
            <el-button :icon="MoreFilled" text circle />
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="rename" :icon="EditPen"
                  >修改备注</el-dropdown-item
                >
                <el-dropdown-item command="delete" :icon="Delete" divided
                  >删除好友</el-dropdown-item
                >
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </header>

        <div ref="scroller" class="chat-body">
          <el-empty
            v-if="!loadingMessages && !messages.length"
            description="还没有消息，打个招呼吧"
            :image-size="70"
          />
          <template v-for="(m, i) in messages" :key="m.id ?? i">
            <div v-if="showDay(i)" class="chat-day">
              {{ formatDate(m.sendTime) }}
            </div>
            <div class="bubble-row" :class="{ 'is-mine': isMine(m) }">
              <div class="bubble">{{ m.message }}</div>
              <span class="bubble-time">{{ timeOf(m.sendTime) }}</span>
            </div>
          </template>
        </div>

        <form class="chat-input" @submit.prevent="send">
          <el-input
            v-model="draft"
            type="textarea"
            :autosize="{ minRows: 1, maxRows: 5 }"
            resize="none"
            maxlength="1000"
            placeholder="输入消息，Enter 发送"
            @keydown.enter.exact.prevent="send"
          />
          <el-button
            type="primary"
            native-type="submit"
            :icon="Promotion"
            :disabled="!draft.trim()"
            >发送</el-button
          >
        </form>
      </template>
      <div v-else class="chat-placeholder">
        <el-icon :size="48"><ChatDotRound /></el-icon>
        <p>选择一位好友开始聊天</p>
      </div>
    </section>

    <!-- 添加好友 -->
    <el-dialog
      v-model="addOpen"
      title="添加好友"
      width="min(520px, 92vw)"
      @open="searchResults = []"
    >
      <form class="add-search" @submit.prevent="searchUsers">
        <el-input
          v-model="searchName"
          placeholder="输入用户名"
          :prefix-icon="Search"
          clearable
        />
        <el-button type="primary" native-type="submit" :loading="searching"
          >搜索</el-button
        >
      </form>
      <ul class="user-results">
        <li v-for="u in searchResults" :key="u.userId">
          <KcAvatar :name="u.username" :src="u.avatarUrl" :size="36" />
          <div class="user-results__text">
            <strong>{{ u.nickname || u.username }}</strong>
            <span>@{{ u.username }}</span>
          </div>
          <el-tag v-if="isFriend(u.userId)" size="small" type="info"
            >已是好友</el-tag
          >
          <el-tag v-else-if="u.userId === myId" size="small" type="info"
            >自己</el-tag
          >
          <el-button
            v-else
            size="small"
            type="primary"
            plain
            :loading="requesting === u.userId"
            @click="sendRequest(u)"
            >申请</el-button
          >
        </li>
      </ul>
      <el-empty
        v-if="searched && !searchResults.length"
        description="没有找到用户"
        :image-size="60"
      />
    </el-dialog>

    <!-- 好友申请 -->
    <el-drawer v-model="requestsOpen" title="好友申请" size="min(420px, 100%)">
      <el-empty
        v-if="!requests.length"
        description="没有待处理的申请"
        :image-size="70"
      />
      <ul class="user-results">
        <li v-for="r in requests" :key="r.userId">
          <KcAvatar
            :name="usernameOf(r.userId)"
            :src="avatarOf(r.userId)"
            :size="36"
          />
          <div class="user-results__text">
            <strong>{{ usernameOf(r.userId) }}</strong>
            <span>请求添加你为好友</span>
          </div>
          <el-button size="small" @click="refuse(r)">拒绝</el-button>
          <el-button size="small" type="primary" @click="accept(r)"
            >同意</el-button
          >
        </li>
      </ul>
    </el-drawer>
  </div>
</template>

<script setup lang="ts">
import {
  computed,
  nextTick,
  onBeforeUnmount,
  onMounted,
  ref,
  toRaw,
  watch,
} from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import {
  ArrowLeft,
  ArrowRight,
  Bell,
  ChatDotRound,
  Delete,
  EditPen,
  MoreFilled,
  Plus,
  Promotion,
  Refresh,
  Search,
} from "@element-plus/icons-vue";
import ApiService from "@/core/services/ApiService";
import JwtService from "@/core/services/JwtService";
import KcAvatar from "@/components/ui/KcAvatar.vue";
import {
  fetchProfile,
  fetchProfiles,
  type PublicProfile,
} from "@/core/services/ProfileService";
import {
  acceptFriend,
  deleteFriend,
  getFriendRequests,
  getFriends,
  getMessages,
  refuseFriend,
  renameFriend,
  requestFriend,
  sendMessage,
  type ChatMessage,
  type Friend,
  type FriendRequest,
} from "@/api/community";
import { formatDate } from "@/core/helpers/format";

const POLL_MS = 15_000;
const userId = JwtService.getUserId() ?? "";
const myId = Number(userId);

// 消息的 sender 存的是用户名（后端 chat_message 表的约定），用来区分左右
const myUsername = ref("");
const profiles = ref(new Map<number, PublicProfile>());

const friends = ref<Friend[]>([]);
const requests = ref<FriendRequest[]>([]);
const loadingFriends = ref(true);
const keyword = ref("");
const active = ref<Friend | null>(null);

const messages = ref<ChatMessage[]>([]);
const loadingMessages = ref(false);
const draft = ref("");
const scroller = ref<HTMLElement | null>(null);

const usernameOf = (id: number) =>
  profiles.value.get(id)?.username ?? `用户${id}`;
const avatarOf = (id: number) => profiles.value.get(id)?.avatarUrl || undefined;
const displayName = (f: Friend) =>
  f.friendNickName && f.friendNickName !== "无"
    ? f.friendNickName
    : usernameOf(f.friendId);
const isFriend = (id: number) => friends.value.some((f) => f.friendId === id);
const isMine = (m: ChatMessage) => m.sender === myUsername.value;

const filteredFriends = computed(() => {
  const k = keyword.value.trim().toLowerCase();
  if (!k) return friends.value;
  return friends.value.filter(
    (f) =>
      displayName(f).toLowerCase().includes(k) ||
      usernameOf(f.friendId).toLowerCase().includes(k)
  );
});

async function loadProfiles(ids: number[]) {
  const missing = [...new Set(ids)].filter((id) => !profiles.value.has(id));
  if (!missing.length) return;
  try {
    const list = await fetchProfiles(missing);
    const next = new Map(profiles.value);
    list.forEach((p) => next.set(p.userId, p));
    profiles.value = next;
  } catch {
    // 拿不到资料时显示「用户 + ID」
  }
}

async function loadFriends() {
  try {
    friends.value = await getFriends(userId);
    await loadProfiles(friends.value.map((f) => f.friendId));
  } catch {
    ElMessage.error("加载好友失败");
  } finally {
    loadingFriends.value = false;
  }
}

async function loadRequests() {
  try {
    requests.value = await getFriendRequests(userId);
    await loadProfiles(requests.value.map((r) => r.userId));
  } catch {
    // 申请列表失败不影响聊天
  }
}

// ---------- 对话 ----------

const timeOf = (t: string) => (t ?? "").replace("T", " ").slice(11, 16);
const showDay = (i: number) =>
  i === 0 ||
  formatDate(messages.value[i].sendTime) !==
    formatDate(messages.value[i - 1].sendTime);

function scrollToBottom() {
  nextTick(() => {
    if (scroller.value) scroller.value.scrollTop = scroller.value.scrollHeight;
  });
}

// 已经显示、还在等服务端确认的消息
const sending = new Set<ChatMessage>();

async function loadMessages() {
  if (!active.value) return;
  const windowId = active.value.messageWindow;
  loadingMessages.value = true;
  try {
    const list = await getMessages(windowId);
    // 切换了好友就丢弃旧请求的结果
    if (active.value?.messageWindow !== windowId) return;
    // 轮询可能在刚发出的消息落库前就返回了，还没确认的消息先留在列表末尾
    const unsent = [...sending].filter((m) => m.windowId === windowId);
    const merged = [...list, ...unsent];
    const grew = merged.length !== messages.value.length;
    messages.value = merged;
    if (grew) scrollToBottom();
  } catch {
    ElMessage.error("加载消息失败");
  } finally {
    loadingMessages.value = false;
  }
}

function openChat(f: Friend) {
  active.value = f;
  messages.value = [];
  loadMessages();
}

function pad(n: number) {
  return String(n).padStart(2, "0");
}
function nowText() {
  const d = new Date();
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(
    d.getHours()
  )}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

async function send() {
  const text = draft.value.trim();
  if (!text || !active.value) return;
  const msg: ChatMessage = {
    windowId: active.value.messageWindow,
    sender: myUsername.value,
    message: text,
    sendTime: nowText(),
  };
  draft.value = "";
  sending.add(msg);
  messages.value.push(msg);
  scrollToBottom();
  try {
    await sendMessage(msg);
  } catch {
    // 列表里拿到的是响应式代理，要和原对象比较
    messages.value = messages.value.filter((m) => toRaw(m) !== msg);
    draft.value = text;
    ElMessage.error("发送失败");
  } finally {
    sending.delete(msg);
  }
}

async function onFriendCommand(cmd: string) {
  const f = active.value;
  if (!f) return;
  if (cmd === "rename") {
    const res = await ElMessageBox.prompt("给好友设置一个备注名", "修改备注", {
      inputValue:
        f.friendNickName && f.friendNickName !== "无" ? f.friendNickName : "",
      inputValidator: (v) => (v ?? "").trim().length <= 20 || "不超过 20 个字",
      confirmButtonText: "保存",
      cancelButtonText: "取消",
    }).catch(() => null);
    if (!res) return;
    try {
      await renameFriend(userId, f.friendId, res.value.trim());
      f.friendNickName = res.value.trim();
      ElMessage.success("备注已更新");
    } catch {
      ElMessage.error("修改失败");
    }
  } else if (cmd === "delete") {
    const ok = await ElMessageBox.confirm(
      `删除好友「${displayName(f)}」？聊天记录将无法再查看。`,
      "删除好友",
      {
        type: "warning",
        confirmButtonText: "删除",
        cancelButtonText: "取消",
      }
    ).catch(() => false);
    if (!ok) return;
    try {
      await deleteFriend(userId, f.friendId);
      friends.value = friends.value.filter((x) => x.friendId !== f.friendId);
      active.value = null;
      ElMessage.success("已删除");
    } catch {
      ElMessage.error("删除失败");
    }
  }
}

// ---------- 加好友、处理申请 ----------

const addOpen = ref(false);
const requestsOpen = ref(false);
const searchName = ref("");
const searching = ref(false);
const searched = ref(false);
const searchResults = ref<PublicProfile[]>([]);
const requesting = ref<number | null>(null);

async function searchUsers() {
  const name = searchName.value.trim();
  if (!name) return;
  searching.value = true;
  try {
    const { data } = await ApiService.query("/profiles/search", {
      params: { username: name, page: 1, size: 20 },
    });
    searchResults.value = data.records ?? [];
    searched.value = true;
  } catch {
    ElMessage.error("搜索失败");
  } finally {
    searching.value = false;
  }
}

async function sendRequest(u: PublicProfile) {
  requesting.value = u.userId;
  try {
    await requestFriend(userId, u.userId);
    ElMessage.success(`已向 ${u.username} 发送好友申请`);
  } catch {
    ElMessage.error("申请失败");
  } finally {
    requesting.value = null;
  }
}

async function accept(r: FriendRequest) {
  try {
    await acceptFriend(r.userId, userId);
    requests.value = requests.value.filter((x) => x.userId !== r.userId);
    ElMessage.success("已添加好友");
    await loadFriends();
  } catch {
    ElMessage.error("操作失败");
  }
}

async function refuse(r: FriendRequest) {
  try {
    await refuseFriend(r.userId, userId);
    requests.value = requests.value.filter((x) => x.userId !== r.userId);
  } catch {
    ElMessage.error("操作失败");
  }
}

// ---------- 生命周期 ----------

let timer = 0;
watch(requestsOpen, (open) => open && loadRequests());

onMounted(async () => {
  try {
    myUsername.value = (await fetchProfile(userId)).username;
  } catch {
    myUsername.value = "";
  }
  loadFriends();
  loadRequests();
  // 没有推送通道，打开对话时定时拉新消息
  timer = window.setInterval(() => {
    if (active.value && !document.hidden) loadMessages();
  }, POLL_MS);
});
onBeforeUnmount(() => window.clearInterval(timer));
</script>

<style scoped lang="scss">
.messenger {
  display: grid;
  grid-template-columns: 300px minmax(0, 1fr);
  height: calc(100vh - var(--kc-header-height) - 48px - 50px);
  min-height: 480px;
  background: var(--kc-surface);
  border: 1px solid var(--kc-border);
  border-radius: var(--kc-radius);
  box-shadow: var(--kc-shadow);
  overflow: hidden;

  &__contacts {
    display: flex;
    flex-direction: column;
    min-height: 0;
    border-right: 1px solid var(--kc-border);
  }

  &__contacts-head {
    display: flex;
    gap: 8px;
    padding: 14px;
    border-bottom: 1px solid var(--kc-border);
  }

  &__requests {
    display: flex;
    align-items: center;
    gap: 8px;
    margin: 10px 12px 0;
    padding: 10px 12px;
    border: none;
    border-radius: var(--kc-radius-sm);
    background: var(--kc-warning-soft);
    color: var(--kc-text);
    font: inherit;
    font-size: 13px;
    cursor: pointer;

    span {
      flex: 1;
      text-align: left;
    }

    .el-icon:first-child {
      color: var(--kc-warning);
    }
  }

  &__contact-list {
    flex: 1;
    min-height: 0;
    padding: 8px;
  }

  &__hint {
    padding: 20px;
    text-align: center;
    color: var(--kc-text-faint);
  }

  &__chat {
    display: flex;
    flex-direction: column;
    min-height: 0;
  }
}

.contact {
  display: flex;
  align-items: center;
  gap: 12px;
  width: 100%;
  padding: 10px;
  border: none;
  border-radius: var(--kc-radius-sm);
  background: transparent;
  color: inherit;
  font: inherit;
  text-align: left;
  cursor: pointer;

  &:hover {
    background: var(--kc-surface-hover);
  }

  &.is-active {
    background: var(--kc-brand-soft);
  }

  &__text {
    display: flex;
    flex-direction: column;
    min-width: 0;

    strong {
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }

    span {
      font-size: 12px;
      color: var(--kc-text-faint);
    }
  }
}

.chat-head {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 12px 16px;
  border-bottom: 1px solid var(--kc-border);

  &__back {
    display: none;
  }

  &__who {
    flex: 1;
    display: flex;
    flex-direction: column;
    min-width: 0;

    span {
      font-size: 12px;
      color: var(--kc-text-faint);
    }
  }
}

.chat-body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 20px;
  background: var(--kc-surface-muted);
}

.chat-day {
  margin: 8px 0 14px;
  text-align: center;
  font-size: 12px;
  color: var(--kc-text-faint);
}

.bubble-row {
  display: flex;
  align-items: flex-end;
  gap: 8px;
  margin-bottom: 10px;

  &.is-mine {
    flex-direction: row-reverse;
  }
}

.bubble {
  max-width: min(560px, 75%);
  padding: 9px 14px;
  border-radius: 4px 14px 14px 14px;
  background: var(--kc-surface);
  border: 1px solid var(--kc-border);
  line-height: 1.6;
  white-space: pre-wrap;
  overflow-wrap: anywhere;

  .is-mine & {
    border-radius: 14px 4px 14px 14px;
    background: var(--kc-brand);
    border-color: var(--kc-brand);
    color: #fff;
  }
}

.bubble-time {
  font-size: 11px;
  color: var(--kc-text-faint);
}

.chat-input {
  display: flex;
  align-items: flex-end;
  gap: 8px;
  padding: 12px 16px;
  border-top: 1px solid var(--kc-border);

  .el-button {
    height: 36px;
  }
}

.chat-placeholder {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 12px;
  color: var(--kc-text-faint);
}

.add-search {
  display: flex;
  gap: 8px;
  margin-bottom: 12px;
}

.user-results {
  list-style: none;
  margin: 0;
  padding: 0;

  li {
    display: flex;
    align-items: center;
    gap: 12px;
    padding: 10px 0;
    border-bottom: 1px solid var(--kc-border);

    .el-button + .el-button {
      margin-left: 0;
    }
  }

  &__text {
    flex: 1;
    display: flex;
    flex-direction: column;
    min-width: 0;

    span {
      font-size: 12px;
      color: var(--kc-text-faint);
    }
  }
}

@media (max-width: 767px) {
  .messenger {
    grid-template-columns: minmax(0, 1fr);
    height: calc(100vh - var(--kc-header-height) - 32px - 50px);
  }

  .is-hidden-mobile {
    display: none;
  }

  .chat-head__back {
    display: inline-flex;
  }
}
</style>
