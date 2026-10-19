<script setup lang="ts">
defineProps<{ productName: string }>()
</script>

<template>
  <div class="placeholder">
    <div class="placeholder-icon">🚧</div>
    <h2>{{ productName }}</h2>
    <p>产品页面占位。Product 体验层优先迭代中，此产品将在后续版本上线。</p>
    <el-button type="primary" @click="$router.push('/')">回到 Product A</el-button>
  </div>
</template>

<style lang="scss" scoped>
.placeholder {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  height: 100%;
  gap: 16px;
  color: #606266;

  .placeholder-icon {
    font-size: 64px;
  }

  h2 {
    margin: 0;
    color: #303133;
  }

  p {
    color: #909399;
  }
}
</style>