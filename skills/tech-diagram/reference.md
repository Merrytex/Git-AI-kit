# Tech Diagram 视觉规范与模板参考手册

本手册记录 `tech-diagram` 技能的完整视觉 Design Tokens、动态连线配置协议与离线导出机制，供生成复杂架构图、泳道图或纯 SVG 时查阅。

---

## 1. Design Tokens（精确色值与排版）

### 字体与层级

| 元素 | 字号 | 字重 | 色值 | 说明 |
| --- | --- | --- | --- | --- |
| 字体栈 | — | — | — | `-apple-system, BlinkMacSystemFont, "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Noto Sans SC", "Inter", "Segoe UI", sans-serif` |
| 主标题 | `22px` | `700` | `#0F172A` | 顶部居中，字距 `0.02em` |
| 副标题 | `12.5px` | `400` | `#64748B` | 主标题下方 `6px`，多项用 ` · ` 分隔 |
| 分组标题栏 | `13px` | `700` | 见色板 | 左对齐，所在标题条内边距 `8px 16px` |
| 泳道表头 | `13px` | `700` | `#1E293B` | `#F1F5F9` 通栏居中 |
| 阶段标签 | `13px` | `700` | `#15803D` | 泳道最左列垂直水平居中 |
| 卡片标题 | `13.5px` | `700` | `#0F172A` | 卡片内居中 |
| 卡片要点 | `11.5px` | `400` | `#475569` | 1–2 行居中，行高 `1.55`，推荐每行使用独立 `<div class="card-line">` |
| 卡片底部胶囊 | `11.5px` | `600` | `#FFFFFF` | 宽度 `100%`，高度 `25px`，圆角 `6px` |
| 连线标签 | `11px` | `500` | `#475569` | 内联标注带 `4px` 白色描边；总线标注用白底圆角胶囊 |
| 右下角注脚 | `11px` | `400` | `#64748B` | 右对齐，置于画布最底部 |

### 语义色板

| 语义角色 | class / token | 容器底色 | 容器标题栏 | 容器边框 | 胶囊填充色 | 高亮卡片底 / 框 |
| --- | --- | --- | --- | --- | --- | --- |
| 共享 / 报表 / 消息 | `tone-slate` | `#F8FAFC` | `#EEF2F7` | `#CBD5E1` | `#334155` | `#F8FAFC` / `#CBD5E1` |
| 管理后台 / 新建体系 | `tone-blue` | `#F0F7FF` | `#DBEAFE` | `#93C5FD` | `#2563EB` | `#EFF6FF` / `#93C5FD` |
| 硬件 / 存量 / PDA | `tone-teal` | `#ECFDF5` | `#C6F6D5` | `#6EE7B7` | `#0F766E` | `#F0FDF9` / `#6EE7B7` |
| 外部同步 / 财务核心 | `tone-green` | `#F0FDF4` | `#DCFCE7` | `#86EFAC` | `#15803D` | `#F0FDF4` / `#86EFAC` |
| 扫描台 / 隔离台账 | `tone-amber` | `#FFFBEB` | `#FEF3C7` | `#FCD34D` | `#B45309` | `#FFFBEB` / `#F59E0B` |
| 通道门 / 强告警 | `tone-red` | `#FEF2F2` | `#FEE2E2` | `#FCA5A5` | `#B91C1C` | `#FEF2F2` / `#FCA5A5` |

---

## 2. 动态连线引擎协议（`DIAGRAM_CONFIG`）

两个 HTML 模板内置同一套零依赖正交连线引擎，页面加载及窗口尺寸变化时自动根据 DOM 真实位置绘制 `<svg id="connector-layer">`：

### `edges`（点对点正交连线）

```js
{
  from: 'card-a',          // 起点元素 id
  to: 'card-b',            // 终点元素 id
  fromSide: 'bottom',      // 'top' | 'bottom' | 'left' | 'right'，支持偏移百分比 'bottom:30'
  toSide: 'top',           // 同上，默认 50% 居中
  type: 'solid',           // 'solid'（主流程）| 'dashed'（后台触发/逆向循环）
  color: '#64748B',        // 可选，默认 #64748B，支持语义色如 #2563EB / #B45309
  label: '按 PO 备货贴标',  // 可选，连线说明文字
  labelStyle: 'inline',    // 'inline'（白描边文字）| 'pill'（白底灰框胶囊）
  labelOffset: { x: 0, y: -8 }, // 可选，微调标签位置
  bend: 0.5,               // 可选，折点比例（0~1），用于垂直/水平中段偏移
  viaX: null,              // 可选，相对画布的固定竖直走廊 X（支持元素锚点如 { el: 'card-a', side: 'right', delta: 18 }）
  viaY: null               // 可选，相对画布的固定水平走廊 Y（支持元素锚点如 { el: 'card-a', side: 'bottom', delta: 20 }）
}
```

### `buses`（分层总线，适用于架构图层间汇总/分发）

```js
{
  sources: [
    { el: 'track-a', side: 'bottom', offset: 50 },
    { el: 'track-b', side: 'bottom', offset: 50 }
  ],
  targets: [
    { el: 'tier-3', side: 'top', offset: 25 },
    { el: 'tier-3', side: 'top', offset: 75 }
  ],
  label: '统一数据聚合与历史时间点快照总线', // 居中显示为白底圆角胶囊
  color: '#64748B',
  busY: null // 可选，默认自动取 sources 最大 Y 与 targets 最小 Y 的中点
}
```

### `steps` & `groups`（时序交互图专用，`templates/sequence.html`）

```js
{
  participants: ['p-client', 'p-oms', 'p-inv', 'p-pay', 'p-mq'],
  rowHeight: 54,
  groups: [
    { title: '阶段一：下单预占', startRow: 0, endRow: 3, fill: '#F8FAFC', stroke: '#CBD5E1', badgeFill: '#334155' }
  ],
  steps: [
    { from: 'p-client', to: 'p-oms', label: 'POST /orders 提交下单', type: 'solid', color: '#2563EB' },
    { from: 'p-oms', to: 'p-oms', label: '验签 + 幂等判重（自调用环）', type: 'solid', color: '#2563EB' }
  ]
}
```

### 走线避让建议

1. **同列上下相邻卡片**：直接使用 `fromSide: 'bottom', toSide: 'top'`，走直线。
2. **跨泳道同行直连**：直接使用 `fromSide: 'right', toSide: 'left'`（或反方向）。
3. **跨多行/跨多列长距离连线**：利用 `viaX` 或 `viaY` 指定卡片间隙走廊（例如 `{ el: 'col-anchor', side: 'right', delta: 16 }`），确保折线沿空白通道走，不穿过中间卡片。
4. **往返双线**：两条线通过 `fromSide: 'right:35'` 与 `fromSide: 'right:65'` 或不同 `viaY` 错开至少 `12px`。
5. **多卡片同单元格上下对齐（泳道图）**：当同一行存在垂直堆叠的 `.cell-stack`（上下 2 张卡片）时，给同行的相邻单元格显式加 `valign-top` 或 `valign-bottom`，确保横向箭头平直无折角、且不穿过下方卡片。
6. **无头浏览器直出 PNG**：模板支持 URL 参数 `?export=1` 自动隐藏导出工具栏并去阴影留白，可直接用 Chrome `--headless=new --force-device-scale-factor=2 --screenshot` 截取 2× 高清 PNG。

---

## 3. 离线纯 SVG 与 2× PNG 导出原理

模板右上角提供 `.export-toolbar`（打印和导出时自动排除）：

- **导出纯 SVG**：遍历 `#diagram-canvas` 内的背景、分层容器、标题栏（使用 `<clipPath>` 保留顶部圆角）、虚线网格、白底卡片、多行文本（按每个 `.card-line` / 文本元素真实坐标输出 `<text>`）、底部胶囊以及 `#connector-layer` 的全部 `<path>` / `<marker>`，拼装为完全独立的标准 `.svg` 文件，无 `<foreignObject>`，可直接拖入 Figma、Sketch、PowerPoint、飞书文档或浏览器二次编辑。
- **导出 PNG (2×)**：将上述纯 SVG 转为 `Blob URL` 绘制到 `2×` 分辨率离屏 `<canvas>`（填充纯白底色），下载高清 `.png`，全程离线且无浏览器跨域画布污染问题。
- **打印 / 存 PDF**：调用 `window.print()`，配合 `@media print` 隐藏工具栏并保留背景色（`print-color-adjust: exact`）。

---

## 4. 纯 SVG 直出规范（当用户明确要求仅产出 `.svg` 时）

若不通过 HTML，直接手写 `.svg` 文件时需严格遵守：

1. 根元素设置 `xmlns="http://www.w3.org/2000/svg"`、明确的 `width` / `height` / `viewBox` 及最底层 `<rect width="100%" height="100%" fill="#FFFFFF" />`。
2. 在 `<defs>` 中统一定义：
   - 卡片轻投影滤镜 `feDropShadow`（`dx="0" dy="2" stdDeviation="3" flood-color="#0F172A" flood-opacity="0.05"`）；
   - 紧凑箭头 `<marker id="arrow" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto-start-reverse"><path d="M 1 1.5 L 9 5 L 1 8.5 z" fill="#64748B" /></marker>`。
3. 文本宽度预留：中文按 `字号 × 1.08`，ASCII 按 `字号 × 0.62`，左右各留至少 `14px` 内边距；每条文本独立 `<text>`，居中统一设 `text-anchor="middle"`。
4. 连线标签加白描边：`paint-order="stroke" stroke="#FFFFFF" stroke-width="4" stroke-linejoin="round"`。
