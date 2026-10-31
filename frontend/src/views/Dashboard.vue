<template>
  <div class="dashboard">
    <div class="user-list">
      <h2>用户列表</h2>
      <ul>
        <li
            v-for="user in users"
            :key="user.userId"
            @click="selectUser(user)"
            :class="{ selected: selectedUserId === user.userId }"
        >
          {{ user.username }} (ID: {{ user.userId }})
        </li>
      </ul>
    </div>

    <div class="info-panel">
      <h2>用户详细信息</h2>
      <div v-if="selectedUser" class="user-info">
        <p>用户名: {{ selectedUser.username }}</p>
        <p>邮箱: {{ selectedUser.email }}</p>
        <p>密码: {{ selectedUser.password }}</p>
        <p>昵称: {{ selectedUser.nickname }}</p>
        <p>头像: <img :src="selectedUser.avatarUrl" alt="Avatar" width="50" /></p>
        <p class="balance">用户余额: <span>{{ userBalance }}</span></p>
      </div>

      <h2>持仓信息</h2>
      <div class="bar-chart">
        <apexchart type="bar" :options="barChartOptions" :series="barChartData"></apexchart>
      </div>

      <h2>交易记录</h2>
      <ul>
        <li v-for="record in tradeRecords" :key="record.tradeId">
          {{ record.symbol }}: {{ record.tradeType }} {{ record.quantity }} @ {{ record.price }} (状态: {{ record.status }})
        </li>
      </ul>
    </div>
  </div>
</template>

<script>
import axios from 'axios';
import JwtService from '@/core/services/JwtService';
import { useAuthStore } from '@/stores/auth';
import { defineComponent, ref } from 'vue';
import VueApexCharts from 'vue3-apexcharts';

export default defineComponent({
  components: {
    apexchart: VueApexCharts,
  },
  data() {
    return {
      users: [],
      selectedUserId: null,
      selectedUser: null,
      userBalance: 0, // 用户余额
      positions: [],
      tradeRecords: [],
      barChartData: [],
      barChartOptions: {
        chart: {
          type: 'bar',
          height: 350,
        },
        xaxis: {
          categories: [],
        },
        title: {
          text: '持仓信息柱状图',
          align: 'center',
        },
        plotOptions: {
          bar: {
            horizontal: false,
            endingShape: 'rounded',
            columnWidth: '55%',
          },
        },
        dataLabels: {
          enabled: true,
        },
        yaxis: {
          title: {
            text: '持仓数量',
          },
        },
      },
    };
  },
  methods: {
    async fetchUsers() {
      try {
        // 全部用户列表只给管理员；普通用户只取自己的资料（/users/{本人 ID}），并直接选中
        if (useAuthStore().user?.admin) {
          const response = await axios.get('/api/v1/user-management');
          this.users = response.data;
        } else {
          const response = await axios.get(`/users/${JwtService.getUserId()}`);
          this.users = [response.data];
          this.selectUser(response.data);
        }
      } catch (error) {
        console.error('获取用户信息时出错:', error);
      }
    },
    async fetchUserAssets(userId) {
      try {
        const response = await axios.get(`/assets/${userId}`);
        this.userBalance = response.data.accountBalance;
      } catch (error) {
        console.error('获取用户资产时出错:', error);
      }
    },
    async fetchPositions(userId) {
      try {
        const response = await axios.get(`/api/user_positions/user/${userId}`);
        this.positions = response.data;
        this.updateBarChartData();
      } catch (error) {
        console.error('获取持仓信息时出错:', error);
      }
    },
    async fetchTradeRecords(userId) {
      try {
        const response = await axios.get(`/api/trade-records/user/${userId}`);
        this.tradeRecords = response.data;
      } catch (error) {
        console.error('获取交易记录时出错:', error);
      }
    },
    selectUser(user) {
      this.selectedUserId = user.userId;
      this.selectedUser = user; // 直接使用选中的用户信息
      this.fetchUserAssets(user.userId); // 获取用户余额
      this.fetchPositions(user.userId);
      this.fetchTradeRecords(user.userId);
    },
    updateBarChartData() {
      this.barChartData = [{
        name: '持仓数量',
        data: this.positions.map(position => position.quantity),
      }];
      this.barChartOptions.xaxis.categories = this.positions.map(position => position.symbol);
    },
  },
  created() {
    this.fetchUsers();
  },
});
</script>

<style scoped>
.dashboard {
  display: flex;
  max-width: 1200px;
  margin: auto;
  padding: 20px;
  background-color: #003366; /* 深蓝色背景 */
  color: white; /* 所有字体为白色 */
}

.user-list {
  flex: 1;
  padding: 10px;
  border-right: 1px solid #ccc;
  background-color: #002244; /* 更深的蓝色背景 */
}

.info-panel {
  flex: 2;
  padding: 10px;
}

h1, h2, p {
  color: white; /* 所有标题和段落为白色 */
}

.user-info .balance {
  font-size: 24px; /* 增大字体 */
  color: yellow; /* 余额字体为黄色 */
}

.user-list ul {
  list-style-type: none;
  padding: 0;
}

.user-list li {
  padding: 10px;
  cursor: pointer;
}

.user-list li.selected {
  background-color: #004f6c;
}

.bar-chart {
  margin-top: 20px;
}
</style>
