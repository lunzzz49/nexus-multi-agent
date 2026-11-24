<template>
  <aside class="rail">
    <RouterLink to="/dashboard" class="rail__mark">
      EcomAgent <span>运营中台</span>
    </RouterLink>

    <nav class="rail__nav">
      <RouterLink
        to="/dashboard"
        class="rail__item"
        :class="{ 'is-current': isActive('/dashboard') }"
      >
        <span>运营工作台</span>
      </RouterLink>

      <RouterLink
        to="/chat"
        class="rail__item"
        :class="{ 'is-current': isActive('/chat') }"
      >
        <span>统一助手</span>
      </RouterLink>

      <p class="rail__group">业务流程</p>

      <RouterLink
        to="/supplier"
        class="rail__item"
        :class="{ 'is-current': isActive('/supplier') }"
      >
        <span>供应商准入</span>
        <code>08</code>
      </RouterLink>

      <RouterLink
        to="/listing"
        class="rail__item"
        :class="{ 'is-current': isActive('/listing') }"
      >
        <span>上架合规审核</span>
        <code>09</code>
      </RouterLink>

      <RouterLink
        to="/campaign"
        class="rail__item"
        :class="{ 'is-current': isActive('/campaign') }"
      >
        <span>营销文案</span>
        <code>08</code>
      </RouterLink>

      <p class="rail__group">客服中心</p>

      <RouterLink
        to="/cs"
        class="rail__item"
        :class="{ 'is-current': isActive('/cs') }"
      >
        <span>智能客服问答</span>
        <code>10</code>
      </RouterLink>

      <RouterLink
        to="/aftersale"
        class="rail__item"
        :class="{ 'is-current': isActive('/aftersale') }"
      >
        <span>售后工单</span>
        <code>09</code>
      </RouterLink>

      <RouterLink
        to="/training"
        class="rail__item"
        :class="{ 'is-current': isActive('/training') }"
      >
        <span>话术陪练</span>
        <code>07</code>
      </RouterLink>
    </nav>

    <div class="rail__foot">
      六个智能体<br />
      节点数标在右侧
    </div>
  </aside>
</template>

<script setup lang="ts">
import { useRoute } from 'vue-router'

const route = useRoute()

function isActive(prefix: string) {
  return route.path === prefix || route.path.startsWith(prefix + '/')
}
</script>
