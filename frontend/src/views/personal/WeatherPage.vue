<template>
  <div class="kc-page">
    <form class="weather-search" @submit.prevent="search">
      <el-input
        v-model="city"
        :prefix-icon="Location"
        placeholder="城市，例如 北京"
        clearable
      />
      <el-date-picker
        v-model="date"
        type="date"
        value-format="YYYY-MM-DD"
        placeholder="日期（可选）"
      />
      <el-button
        type="primary"
        native-type="submit"
        :icon="Search"
        :loading="loading"
        >查询</el-button
      >
    </form>

    <div v-loading="loading" class="weather-body">
      <el-empty
        v-if="!loading && !list.length"
        :description="searched ? '没有找到天气数据' : '输入城市查询天气'"
      />

      <template v-else>
        <section v-if="hero" class="weather-hero">
          <div class="weather-hero__main">
            <span class="weather-hero__city">{{ hero.cityName }}</span>
            <span class="weather-hero__date">{{ dayLabel(hero.date) }}</span>
            <div class="weather-hero__temp">
              <el-icon :size="56"
                ><component :is="iconOf(hero.weatherType)"
              /></el-icon>
              <span>{{ tempRange(hero) }}</span>
            </div>
            <span class="weather-hero__type">{{
              hero.weatherType || "—"
            }}</span>
            <p v-if="hero.notice" class="weather-hero__notice">
              {{ hero.notice }}
            </p>
          </div>
          <dl class="weather-hero__facts">
            <div>
              <dt>湿度</dt>
              <dd>{{ hero.humidity || "—" }}</dd>
            </div>
            <div>
              <dt>风向风力</dt>
              <dd>
                {{
                  [hero.windDirection, hero.windLevel]
                    .filter(Boolean)
                    .join(" ") || "—"
                }}
              </dd>
            </div>
            <div>
              <dt>空气质量</dt>
              <dd>
                {{ hero.airQuality || "—" }}
                <small v-if="hero.aqi != null">AQI {{ hero.aqi }}</small>
              </dd>
            </div>
            <div>
              <dt>PM2.5</dt>
              <dd>{{ hero.pm25 ?? "—" }}</dd>
            </div>
            <div>
              <dt>日出</dt>
              <dd>{{ hero.sunrise || "—" }}</dd>
            </div>
            <div>
              <dt>日落</dt>
              <dd>{{ hero.sunset || "—" }}</dd>
            </div>
          </dl>
        </section>

        <div class="weather-days">
          <div
            v-for="w in others"
            :key="w.id"
            class="weather-day"
            :class="{ 'is-active': hero?.id === w.id }"
            @click="heroId = w.id"
          >
            <span class="weather-day__date">{{ dayLabel(w.date) }}</span>
            <span class="kc-faint">{{ w.cityName }}</span>
            <el-icon :size="30"
              ><component :is="iconOf(w.weatherType)"
            /></el-icon>
            <strong>{{ tempRange(w) }}</strong>
            <span class="kc-muted">{{ w.weatherType || "—" }}</span>
            <el-button
              v-if="isAdmin"
              class="weather-day__delete"
              :icon="Delete"
              text
              circle
              size="small"
              aria-label="删除这条记录"
              @click.stop="remove(w)"
            />
          </div>
        </div>
      </template>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, type Component } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import {
  Cloudy,
  Delete,
  Drizzling,
  Lightning,
  Location,
  MostlyCloudy,
  PartlyCloudy,
  Pouring,
  Search,
  Sunny,
} from "@element-plus/icons-vue";
import { useAuthStore } from "@/stores/auth";
import { deleteWeather, queryWeather, type Weather } from "@/api/personal";

const isAdmin = computed(() => !!useAuthStore().user.admin);
// 默认不带城市：只查已有记录。带城市查询时后端会先去外部接口刷新该城市的数据
const city = ref("");
const date = ref("");
const list = ref<Weather[]>([]);
const loading = ref(false);
const searched = ref(false);
const heroId = ref<number | null>(null);

const today = () => new Date().toLocaleDateString("en-CA");
const dayOf = (d: string) => (d ?? "").slice(0, 10);
const sorted = computed(() =>
  [...list.value].sort((a, b) => dayOf(a.date).localeCompare(dayOf(b.date)))
);
const hero = computed(
  () =>
    sorted.value.find((w) => w.id === heroId.value) ??
    sorted.value.find((w) => dayOf(w.date) === today()) ??
    sorted.value[0]
);
const others = computed(() => sorted.value);

function dayLabel(d: string) {
  const day = dayOf(d);
  if (day === today()) return `今天 ${day.slice(5)}`;
  const w = new Date(day).toLocaleDateString("zh-CN", { weekday: "short" });
  return `${day.slice(5)} ${w}`;
}

const tempRange = (w: Weather) =>
  [w.temperatureLow, w.temperatureHigh].filter(Boolean).join(" ~ ") || "—";

// 天气描述 → 图标，没有匹配的用多云
function iconOf(type?: string): Component {
  const t = type ?? "";
  if (/雷/.test(t)) return Lightning;
  if (/暴雨|大雨|中雨/.test(t)) return Pouring;
  if (/雨|雪/.test(t)) return Drizzling;
  if (/雾|霾|沙|尘/.test(t)) return Cloudy;
  if (/晴/.test(t) && /云/.test(t)) return PartlyCloudy;
  if (/晴/.test(t)) return Sunny;
  if (/阴/.test(t)) return Cloudy;
  return MostlyCloudy;
}

// 后端按「城市名 + 市」存，输入「北京市」「北京」都能查到
async function search() {
  loading.value = true;
  heroId.value = null;
  try {
    list.value = await queryWeather(city.value.trim(), date.value);
    searched.value = true;
  } catch {
    ElMessage.error("查询失败");
  } finally {
    loading.value = false;
  }
}

async function remove(w: Weather) {
  const ok = await ElMessageBox.confirm(
    `删除 ${w.cityName} ${dayOf(w.date)} 的天气记录？`,
    "删除记录",
    {
      type: "warning",
      confirmButtonText: "删除",
      cancelButtonText: "取消",
    }
  ).catch(() => false);
  if (!ok) return;
  try {
    list.value = await deleteWeather(w.id, city.value.trim(), date.value);
    ElMessage.success("已删除");
  } catch {
    ElMessage.error("删除失败");
  }
}

onMounted(search);
</script>

<style scoped lang="scss">
.weather-search {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;

  .el-input {
    width: 240px;
  }
}

.weather-body {
  display: flex;
  flex-direction: column;
  gap: var(--kc-gap);
  min-height: 200px;
}

.weather-hero {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1.2fr);
  gap: 24px;
  padding: 28px;
  border-radius: var(--kc-radius);
  color: #fff;
  background: radial-gradient(
      circle at 15% 15%,
      rgba(255, 255, 255, 0.25),
      transparent 45%
    ),
    linear-gradient(135deg, #1b84ff 0%, #4ea3ff 55%, #17c653 140%);

  &__main {
    display: flex;
    flex-direction: column;
    gap: 4px;
  }

  &__city {
    font-size: 20px;
    font-weight: 700;
  }

  &__date {
    opacity: 0.85;
  }

  &__temp {
    display: flex;
    align-items: center;
    gap: 14px;
    margin: 12px 0 4px;
    font-size: 34px;
    font-weight: 700;
  }

  &__type {
    font-size: 16px;
  }

  &__notice {
    margin-top: 10px;
    opacity: 0.9;
    font-size: 13px;
  }

  &__facts {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 12px;
    margin: 0;
    align-content: center;

    div {
      padding: 12px 14px;
      border-radius: var(--kc-radius-sm);
      background: rgba(255, 255, 255, 0.16);
    }

    dt {
      font-size: 12px;
      opacity: 0.8;
    }

    dd {
      margin: 4px 0 0;
      font-weight: 600;

      small {
        margin-left: 4px;
        font-weight: 400;
        opacity: 0.8;
      }
    }
  }
}

.weather-days {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(150px, 1fr));
  gap: 12px;
}

.weather-day {
  position: relative;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
  padding: 16px 12px;
  background: var(--kc-surface);
  border: 1px solid var(--kc-border);
  border-radius: var(--kc-radius);
  cursor: pointer;
  font-size: 13px;

  .el-icon {
    margin: 4px 0;
    color: var(--kc-info);
  }

  &:hover,
  &.is-active {
    border-color: var(--kc-info);
  }

  &__date {
    font-weight: 600;
  }

  &__delete {
    position: absolute;
    top: 6px;
    right: 6px;
  }
}

@media (max-width: 767px) {
  .weather-search .el-input {
    width: 100%;
  }

  .weather-hero {
    grid-template-columns: minmax(0, 1fr);
    padding: 20px;

    &__facts {
      grid-template-columns: repeat(2, minmax(0, 1fr));
    }
  }
}
</style>
