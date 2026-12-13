# 冰川液态玻璃 GPU（Glacier Liquid Glass）

基于 `liquid_glass` 着色器家族打造的冰川清透液态玻璃社区版主题，默认采用零 WDA 多显示器壁纸光学透镜（`backdropMode: "wallpaper"`），兼顾亮暗壁纸自适应对比度保护与流畅拖动折射体验。

## 特性概览

- **着色器家族**：`liquid_glass`（`Prep+Blur+Mat+Post`）
- **背景模式**：`wallpaper`（支持在设置或主题 JSON 中按需切换 `live`）
- **核心光学**：Corner Squircle 轮廓、3D 凸面弯月面折射、RGB 边缘色散、Dual Kawase 线性模糊与自适应亮度遮罩
- **排版与趋势**：卡片内置标题栏 + 柔和渐变 `area` 迷你趋势图
