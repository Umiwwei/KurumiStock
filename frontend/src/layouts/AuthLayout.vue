<template>
  <div class="kc-auth">
    <section class="kc-auth__panel">
      <div class="kc-auth__form">
        <router-view />
      </div>
    </section>

    <section class="kc-auth__hero" aria-hidden="true">
      <BrandLogo class="kc-auth__brand" />
      <h2>模拟交易，从看懂行情开始</h2>
      <p>
        行情、新闻、社区和智能助手放在一处，用演示账户安全地练习下单和复盘。
      </p>
      <svg class="kc-auth__chart" viewBox="0 0 320 120">
        <polyline
          points="0,96 32,88 64,92 96,70 128,76 160,52 192,60 224,36 256,44 288,20 320,28"
          fill="none"
          stroke="currentColor"
          stroke-width="4"
          stroke-linecap="round"
          stroke-linejoin="round"
        />
      </svg>
    </section>
  </div>
</template>

<script setup lang="ts">
import BrandLogo from "@/layouts/components/BrandLogo.vue";
</script>

<style scoped lang="scss">
.kc-auth {
  display: flex;
  min-height: 100vh;
  background: var(--kc-surface);

  &__panel {
    flex: 1;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 40px 20px;
  }

  &__form {
    width: 100%;
    max-width: 440px;
  }

  &__hero {
    flex: 1;
    display: flex;
    flex-direction: column;
    justify-content: center;
    padding: 64px;
    color: #fff;
    background: linear-gradient(140deg, #0f5132 0%, #12a142 55%, #17c653 100%);

    h2 {
      margin: 32px 0 12px;
      color: #fff;
      font-size: 30px;
      font-weight: 700;
    }

    p {
      margin: 0;
      max-width: 420px;
      line-height: 1.7;
      opacity: 0.85;
    }
  }

  &__brand {
    color: #fff;

    :deep(rect:first-child) {
      fill: rgba(255, 255, 255, 0.18);
    }
  }

  &__chart {
    margin-top: 48px;
    width: 100%;
    max-width: 420px;
    color: rgba(255, 255, 255, 0.7);
  }
}

@media (max-width: 991px) {
  .kc-auth__hero {
    display: none;
  }
}
</style>
