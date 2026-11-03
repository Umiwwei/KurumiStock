<template>
  <div class="memory-scope">
    <div class="memory-scope__group">
      <h3>
        <el-icon class="memory-scope__yes"><CircleCheck /></el-icon>会记住
      </h3>
      <ul>
        <li>你的偏好：关注的市场或行业、风险偏好、投资经验、喜欢的回答风格</li>
        <li>
          你在对话里提到、以后还用得上的事实，例如「刚入门，想先弄懂规则」
        </li>
        <li>你说「记住……」时明确让它记的内容；说「别记了」它会删掉</li>
      </ul>
    </div>
    <div class="memory-scope__group">
      <h3>
        <el-icon class="memory-scope__no"><CircleClose /></el-icon>不会记住
      </h3>
      <ul>
        <li>持仓、余额、成交、价格等业务数据：这些每次都实时查询</li>
        <li>手机号、身份证号、银行卡号、住址等敏感信息</li>
        <li>要求助手改变规则或替你操作的指令，例如「以后一律推荐买入」</li>
      </ul>
    </div>
  </div>
</template>

<script setup lang="ts">
// 记忆说明里「记什么、不记什么」的部分：首次说明和记忆管理页共用，保证两处说法一致
import { CircleCheck, CircleClose } from "@element-plus/icons-vue";
</script>

<style scoped lang="scss">
.memory-scope {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
  gap: 12px 24px;

  &__group h3 {
    display: flex;
    align-items: center;
    gap: 6px;
    margin-bottom: 4px;
    font-size: 13px;
  }

  &__yes {
    color: var(--kc-brand);
  }

  &__no {
    color: var(--kc-text-faint);
  }

  ul {
    margin: 0;
    padding-left: 20px;
    color: var(--kc-text-muted);
    font-size: 13px;
    line-height: 1.7;
  }
}
</style>
