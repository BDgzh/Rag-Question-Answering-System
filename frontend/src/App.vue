<template>
  <!-- P0 骨架布局：左侧导航 + 右侧内容区 -->
  <el-container class="layout">
    <el-aside width="200px" class="aside">
      <div class="logo">RAG 知识库</div>
      <el-menu router :default-active="$route.path" class="menu">
        <el-menu-item index="/">工作台</el-menu-item>
        <el-menu-item index="/kbs">知识库</el-menu-item>
        <el-menu-item index="/chat">AI 问答</el-menu-item>
        <el-menu-item index="/settings">设置</el-menu-item>
      </el-menu>
    </el-aside>
    <el-main class="main">
      <router-view />
    </el-main>
  </el-container>
</template>

<script setup>
</script>

<style>
html, body, #app { height: 100%; margin: 0; }
.layout { height: 100%; }
.aside { border-right: 1px solid #e4e7ed; }
.logo { font-weight: 600; padding: 20px 16px; font-size: 16px; }
.menu { border-right: none; }
.main { background: #f5f7fa; }
</style>
